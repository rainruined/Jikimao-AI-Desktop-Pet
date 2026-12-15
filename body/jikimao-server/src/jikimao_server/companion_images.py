"""Owner-requested pictures for the current character, independent of the chat history."""
import asyncio
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import time
from uuid import uuid4

import httpx

from .backend_api import BackendRoute
from .memory_scope import DEFAULT_ROLE, current_role
from .model_policy import DEFAULT_PROXY, GEMINI_API, normalize_endpoint


GALLERY_DIR = Path(__file__).resolve().parents[2] / "generated-images"
DEFAULT_IMAGE_MODEL = "gemini-3.1-flash-image"
_MAX_IMAGE = 20 * 1024 * 1024
_MAX_RESPONSE = 32 * 1024 * 1024
# Preserve legacy timestamp-only files for the original character. New names
# carry an opaque role tag and a random component, also avoiding second collisions.
_NAME = re.compile(r"[0-9]{8}_[0-9]{6}(?:_([a-f0-9]{24})_[a-f0-9]{32})?\.(?:png|jpe?g|webp)")


class ImageError(ValueError):
    """Safe for display. Do not forward remote messages, prompts, keys or paths."""


def _tag(role: str) -> str:
    return hashlib.sha256(role.encode("utf-8")).hexdigest()[:24]


def _owned(match: re.Match, role: str) -> bool:
    return match[1] == _tag(role) if match[1] else role == DEFAULT_ROLE


def gallery_files(role: str | None = None) -> list[Path]:
    """Most recent first. Ignore unfinished files and links."""
    if role is None:
        role = current_role()
    files = []
    try:
        for file in GALLERY_DIR.iterdir():
            match = _NAME.fullmatch(file.name)
            if match and _owned(match, role) and not file.is_symlink() and file.is_file():
                try:
                    files.append((file.stat().st_mtime_ns, file))
                except FileNotFoundError:
                    continue
    except FileNotFoundError:
        return []
    except OSError:
        raise ImageError("无法读取当前角色的图库。") from None
    return [file for _, file in sorted(files, reverse=True)]


def latest_image_name(role: str | None = None) -> str | None:
    files = gallery_files(role)
    return files[0].name if files else None


def image_name_from_result(content: str, role: str | None = None) -> str | None:
    """Only push an existing image belonging to this role."""
    if role is None:
        role = current_role()
    match = _NAME.search(str(content))
    if match and _owned(match, role):
        file = GALLERY_DIR / match[0]
        if not file.is_symlink() and file.is_file():
            return file.name
    return None


def show_last_image() -> str:
    name = latest_image_name()
    if not name:
        raise ImageError("我还没画过图，图库里暂时没有图片。")
    return f"这是我上次画的图，文件名 {name}。"


def _request(prompt, base_url, api_key, model):
    endpoint = normalize_endpoint(base_url)
    key = (api_key or "").strip()
    model = (model or "").strip() or DEFAULT_IMAGE_MODEL
    if not prompt or len(prompt) > 8000:
        raise ImageError("请提供 1 至 8000 字的画面描述。")
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}", model):
        raise ImageError("请检查生图模型名称。")
    if endpoint == GEMINI_API:
        if not key:
            raise ImageError("请先在设置中填写 Gemini API 密钥。")
        url = f"{endpoint.removesuffix('/openai')}/models/{model}:generateContent"
        body = {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {"responseModalities": ["TEXT", "IMAGE"]},
        }
    elif endpoint in (DEFAULT_PROXY, "http://localhost:8317/v1"):
        url = endpoint + "/chat/completions"
        body = {"model": model, "messages": [{"role": "user", "content": prompt}]}
    else:
        raise ImageError("当前接口尚未接入生图功能。请切换到 Gemini 直连或原版 CLIProxy 入口。")
    return BackendRoute(url, model, "", key), body


async def _fetch(route: BackendRoute, body: dict) -> bytearray:
    # No retries or redirects. Re-submitting an ambiguous request could cost another image.
    raw = bytearray()
    async with httpx.AsyncClient(timeout=180, follow_redirects=False, trust_env=False) as client:
        async with client.stream("POST", route.url, headers=route.headers, json=body) as response:
            if response.status_code == 429:
                raise ImageError("生图已限流，请检查额度或稍后再试。")
            if response.status_code in (401, 403):
                raise ImageError("生图权限不足，请检查密钥和模型权限。")
            if not response.is_success:
                raise ImageError(f"生图请求失败（HTTP {response.status_code}），请检查所选模型与接口。")
            async for chunk in response.aiter_bytes(chunk_size=65536):
                if len(raw) + len(chunk) > _MAX_RESPONSE:
                    raise ImageError("生图响应过大，请尝试更小的图片。")
                raw.extend(chunk)
    return raw


def _inline_image(result: dict, native: bool) -> tuple[str, str]:
    if native:
        for candidate in result.get("candidates", []):
            for part in candidate.get("content", {}).get("parts", []):
                blob = part.get("inlineData") or part.get("inline_data")
                if blob and not part.get("thought"):
                    return blob.get("mimeType") or blob.get("mime_type"), blob["data"]
    else:
        for choice in result.get("choices", []):
            for image in choice.get("message", {}).get("images", []):
                url = image["image_url"]["url"]
                prefix, sep, encoded = url.partition(";base64,")
                if sep and prefix.startswith("data:"):
                    return prefix[5:], encoded
                raise ImageError("生图服务没有返回内嵌图片，未下载外部链接。")
    raise ImageError("模型没有返回图片，请检查生图模型或调整描述。")


def _save(raw: bytearray, native: bool, role: str, meter=None) -> str:
    try:
        response = json.loads(raw)
        if meter and isinstance(response, dict):
            meter.usage(response.get("usageMetadata") or response.get("usage"))
        mime, encoded = _inline_image(response, native)
        if not isinstance(encoded, str) or len(encoded) > 4 * ((_MAX_IMAGE + 2) // 3):
            raise ImageError("生图数据无效或过大。")
        data = base64.b64decode(encoded, validate=True)
    except ImageError:
        raise
    except (ValueError, KeyError, AttributeError, TypeError, RecursionError):
        raise ImageError("无法解析生图服务返回的图片。") from None
    # Identify binary output independently of the provider's claimed MIME type.
    if len(data) > _MAX_IMAGE:
        raise ImageError("图片文件过大。")
    if (mime == "image/png" and data.startswith(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR")
            and b"IDAT" in data and data.endswith(b"\x00\x00\x00\x00IEND\xaeB\x60\x82")):
        suffix = "png"
    elif (mime in ("image/jpeg", "image/jpg") and data.startswith(b"\xff\xd8\xff")
          and b"\xff\xda" in data and data.endswith(b"\xff\xd9")):
        suffix = "jpg"
    else:
        raise ImageError("生图服务未返回有效的 PNG 或 JPEG 图片。")

    name = f"{time.strftime('%Y%m%d_%H%M%S')}_{_tag(role)}_{uuid4().hex}.{suffix}"
    tmp = None
    try:
        GALLERY_DIR.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=GALLERY_DIR, delete=False) as f:
            tmp = Path(f.name)
            f.write(data)
        os.replace(tmp, GALLERY_DIR / name)
    except OSError:
        if tmp:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
        raise ImageError("图片未能保存，请检查图库目录和磁盘空间。") from None
    return f"画好啦，已保存到图库，文件名 {name}。"


async def generate_image(prompt: str, *, base_url: str, api_key: str, model: str = "") -> str:
    """Send only this description to the selected provider; never infer a different one."""
    route, body = _request((prompt or "").strip(), base_url, api_key, model)
    from .performance import Measurement
    meter = Measurement("image")
    meter.attempt(route.model)
    try:
        raw = await asyncio.wait_for(_fetch(route, body), timeout=180)
        result = await asyncio.to_thread(_save, raw, "contents" in body, current_role(), meter)
        meter.finish(True)
        return result
    except (httpx.TimeoutException, asyncio.TimeoutError):
        raise ImageError("生图等待超时，请稍后查看服务状态。") from None
    except (httpx.HTTPError, OSError, UnicodeError):
        raise ImageError("连接当前生图服务失败，请检查网络与接口。") from None
    finally:
        meter.finish(False)
