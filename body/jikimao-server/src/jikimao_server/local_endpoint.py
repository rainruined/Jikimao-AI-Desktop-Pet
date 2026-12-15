"""Loopback-only OpenAI-compatible model discovery. No implicit network probes."""

import asyncio
from ipaddress import ip_address
import json
import re
from urllib.parse import urlsplit

import httpx

from .model_policy import normalize_endpoint

_LOCAL_URL = re.compile(
    r"https?://(?:localhost|127\.0\.0\.1|\[::1\]):[0-9]{1,5}(?:/[a-zA-Z0-9_.~-]+)*"
)


def local_endpoint(value: str) -> str:
    endpoint = normalize_endpoint(value)
    if len(endpoint) > 2048 or not _LOCAL_URL.fullmatch(endpoint):
        raise ValueError("本机模型需要回环地址和端口，例如 http://127.0.0.1:11434/v1")
    parts = urlsplit(endpoint)
    if parts.port == 8317:
        raise ValueError("8317 是 CLIProxy 端口，请先阅读「CLIProxy」风险说明")
    # Avoid resolving 'localhost' through an OS or network proxy.
    host = "[::1]" if parts.hostname == "::1" else "127.0.0.1"
    path = parts.path.removesuffix("/chat/completions").removesuffix("/models") or "/v1"
    return f"{parts.scheme}://{host}:{parts.port}{path}"


def is_loopback(url: str) -> bool:
    host = (urlsplit(str(url)).hostname or "").rstrip(".")
    if host == "localhost":
        return True
    try:
        address = ip_address(host)
    except ValueError:
        return False
    return (getattr(address, "ipv4_mapped", None) or address).is_loopback


def local_model_id(value: str) -> str:
    value = value.strip()
    if not value or len(value) > 512 or not value.isprintable():
        raise ValueError("请填写本机服务中的模型名称")
    return value


def local_key(key: str) -> str:
    if key and (not key.isascii() or not key.isprintable()):
        raise ValueError("请检查本机服务的密钥格式")
    return key


async def discover_models(base_url: str, key: str) -> list[str]:
    url = local_endpoint(base_url) + "/models"
    headers = {"Authorization": "Bearer " + local_key(key)} if key else {}

    async def read_catalog():
        async with httpx.AsyncClient(timeout=4.0, trust_env=False, follow_redirects=False) as client:
            async with client.stream("GET", url, headers=headers) as response:
                response.raise_for_status()
                raw = bytearray()
                async for chunk in response.aiter_bytes():
                    if len(raw) + len(chunk) > 1024 * 1024:
                        raise ValueError("模型清单过大，请手动填写模型名")
                    raw.extend(chunk)
        return json.loads(raw)

    catalog = await asyncio.wait_for(read_catalog(), timeout=6.0)
    rows = catalog.get("data") if isinstance(catalog, dict) else None
    if not isinstance(rows, list):
        raise ValueError("服务没有返回兼容的模型清单")
    names = {}
    for row in rows:
        if isinstance(row, dict) and isinstance(row.get("id"), str):
            try:
                names[local_model_id(row["id"])] = None
            except ValueError:
                continue
            if len(names) >= 256:
                break
    return list(names)
