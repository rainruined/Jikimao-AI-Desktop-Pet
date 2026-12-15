# -*- coding: utf-8 -*-
"""极其猫新版前端专用轻量 REST API（/api/jkm/*）。

全部只监听本机 127.0.0.1，用于支持独立开源前端：
- Live2D 皮套列表、表情信息读取、即时切换皮套、保存缩放/位置参数
- 连续对话流读取 & 生图图廊列表
- 开放式 LLM API 导入与热切换（base_url / api_key / model / temperature）
- VOICEVOX 声线查询与切换
"""

import json
import asyncio
import os
from pathlib import Path
from urllib.parse import urlsplit
from typing import Any, Dict, List, Optional

import httpx
import yaml
from fastapi import APIRouter, HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from loguru import logger
from pydantic import BaseModel, Field, FiniteFloat, StrictBool

from .chat_history_manager import get_recent_history, get_history_list
from .background_settings import BackgroundOptions, panel_state, save_preferences
from . import skin_library as skins
from .service_context import ServiceContext
from .owner_identity import OwnerIdentity, read_identity, save_identity
from .conversation_language import ConversationLanguage, read_language, save_language

BACKEND_ROOT = Path(__file__).resolve().parents[2]
MODEL_DICT_PATH = BACKEND_ROOT / "model_dict.json"
CONF_YAML_PATH = BACKEND_ROOT / "conf.yaml"


class ModelTransformReq(BaseModel):
    name: str
    kScale: float
    initialXshift: float = 0.0
    initialYshift: float = 0.0


class SwitchModelReq(BaseModel):
    name: str
    persist: bool = False


class _ConnectionRoute(APIRoute):
    """Suppress the original form in FastAPI's validation error responses."""

    def get_route_handler(self):
        validate_and_call = super().get_route_handler()

        async def handle(request):
            try:
                return await validate_and_call(request)
            except RequestValidationError:
                raise HTTPException(422, "请检查连接设置中的必填项和确认选项。") from None

        return handle


class LocalModelsReq(BaseModel):
    base_url: str
    api_key: Optional[str] = Field(default=None, repr=False)


class LLMConfigReq(LocalModelsReq):
    model: str
    cliproxy_acknowledged: StrictBool = False
    local_model: StrictBool = False
    use_for_background: StrictBool = False
    temperature: Optional[FiniteFloat] = None


class VoiceSpeakerReq(BaseModel):
    speaker: int


def _load_model_dict() -> List[Dict[str, Any]]:
    if not MODEL_DICT_PATH.exists():
        return []
    return json.loads(MODEL_DICT_PATH.read_text(encoding="utf-8"))


def _available_models():
    # A manifest may mention other skins not installed in a local preview.
    if os.getenv("JIKIMAO_DEV_PREVIEW") != "1":
        return _load_model_dict()
    return [m for m in _load_model_dict()
            if skins.is_orbit(m) or (BACKEND_ROOT / str(m.get("url", "")).lstrip("/")).is_file()]


def _save_model_dict(items: List[Dict[str, Any]]) -> None:
    from .skin_library import save
    save(items)


def _read_model_expressions(model_url: str) -> List[Dict[str, Any]]:
    if model_url == skins.ORBIT_URL:
        return skins.orbit_model()["expressions"]
    rel = (model_url or "").lstrip("/")
    p = BACKEND_ROOT / rel
    if not p.exists():
        return []
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        exps = (data.get("FileReferences") or {}).get("Expressions") or []
        return [{"index": i, "name": e.get("Name", f"expr_{i}")} for i, e in enumerate(exps)]
    except Exception:  # noqa: BLE001
        return []


def _mask_key(key: str) -> str:
    return "已配置" if key else ""


def init_jikimao_api_routes(default_context_cache: ServiceContext) -> APIRouter:
    router = APIRouter(prefix="/api/jkm", tags=["jikimao"])
    connections = APIRouter(route_class=_ConnectionRoute)
    from .tts.voice_router import voice_routes, VoiceRouter
    router.include_router(voice_routes(default_context_cache))
    from .tool_policy import tool_routes
    router.include_router(tool_routes())

    from .studio_api import studio_routes
    router.include_router(studio_routes(default_context_cache, _available_models))

    def wardrobe():
        studio = getattr(default_context_cache, "studio", None)
        items = _available_models()
        return studio.wardrobe(items) if studio else [skins.with_outfit(m) for m in items]

    @router.get("/models")
    async def list_models():
        items = wardrobe()
        current_name = getattr(default_context_cache.character_config, "live2d_model_name", "")
        result = []
        for m in items:
            result.append(
                {
                    **m,
                    "expressions": _read_model_expressions(m.get("url", "")),
                    "active": m.get("name") == current_name,
                }
            )
        return {"current": current_name, "models": result}

    @router.post("/model-transform")
    async def save_model_transform(req: ModelTransformReq):
        studio = getattr(default_context_cache, "studio", None)
        if studio and studio.lock.locked():
            raise HTTPException(409, "角色工坊正在保存，请稍后重试。")
        items = _load_model_dict()
        target = None
        for m in items:
            if m.get("name") == req.name:
                m["kScale"] = round(float(req.kScale), 4)
                m["initialXshift"] = round(float(req.initialXshift), 1)
                m["initialYshift"] = round(float(req.initialYshift), 1)
                target = m
                break
        if target is None:
            raise HTTPException(status_code=404, detail=f"Model not found: {req.name}")
        _save_model_dict(items)
        if (
            default_context_cache.live2d_model
            and default_context_cache.live2d_model.model_info.get("name") == req.name
        ):
            default_context_cache.live2d_model.model_info.update(
                {
                    "kScale": target["kScale"],
                    "initialXshift": target["initialXshift"],
                    "initialYshift": target["initialYshift"],
                }
            )
        return {"ok": True, "model": target}

    @router.post("/switch-model")
    async def switch_model(req: SwitchModelReq):
        studio = getattr(default_context_cache, "studio", None)
        if studio and studio.lock.locked():
            raise HTTPException(409, "角色工坊正在保存，请稍后重试。")
        items = wardrobe()
        target = next((m for m in items if m.get("name") == req.name), None)
        if not target:
            raise HTTPException(status_code=404, detail=f"Model not found: {req.name}")
        try:
            default_context_cache.init_live2d(req.name)
            default_context_cache.character_config.live2d_model_name = req.name
        except Exception as e:  # noqa: BLE001
            raise HTTPException(status_code=500, detail=str(e)) from e

        if req.persist and studio:
            studio.select(req.name, _available_models())
        elif req.persist and os.getenv("JIKIMAO_DEV_PREVIEW") == "1":
            from .skin_library import select
            select(req.name)
        elif req.persist and CONF_YAML_PATH.exists():
            try:
                raw = CONF_YAML_PATH.read_text(encoding="utf-8")
                import re
                raw = re.sub(
                    r"^(\s*live2d_model_name:\s*)['\"]?[^'\"\n#]+['\"]?",
                    rf"\1'{req.name}'",
                    raw,
                    count=1,
                    flags=re.M,
                )
                CONF_YAML_PATH.write_text(raw, encoding="utf-8")
            except Exception as e:  # noqa: BLE001
                logger.warning(f"持久化 live2d_model_name 失败: {e}")

        return {
            "ok": True,
            "model_info": default_context_cache.live2d_model.model_info,
            "expressions": _read_model_expressions(target.get("url", "")),
        }

    @router.get("/gallery")
    def list_gallery(limit: int = 60):
        from .companion_images import gallery_files, ImageError
        role = default_context_cache.character_config.conf_uid
        try:
            images = []
            for path in gallery_files(role)[:max(1, min(limit, 200))]:
                try:
                    stat = path.stat()
                except FileNotFoundError:
                    continue
                images.append({
                    "name": path.name,
                    "url": f"/generated-images/{path.name}",
                    "mtime": stat.st_mtime,
                    "size_kb": round(stat.st_size / 1024.0, 1),
                })
            return {"images": images}
        except (ImageError, OSError):
            raise HTTPException(503, "当前角色的图库暂时不可用") from None

    @router.get("/recent-messages")
    async def recent_messages(limit: int = 60):
        conf_uid = getattr(default_context_cache.character_config, "conf_uid", "")
        if not conf_uid:
            return {"messages": []}
        histories = await asyncio.to_thread(get_history_list, conf_uid)
        if not histories:
            return {"messages": []}
        latest_uid = histories[0]["uid"]
        msgs = await asyncio.to_thread(get_recent_history, conf_uid, latest_uid, limit=max(1, min(limit, 200)))
        studio = getattr(default_context_cache, "studio", None)
        if studio and conf_uid == studio.owner:
            display = default_context_cache.character_config.character_name
            msgs = [{**msg, "name": display}
                    if msg["role"] == "ai" and skins.owner_name(msg.get("name")) == skins.OWNER_NAME else msg
                    for msg in msgs]
        return {"history_uid": latest_uid, "messages": msgs}

    @router.get("/owner-identity")
    def get_owner_identity():
        return read_identity()

    @router.post("/owner-identity")
    def set_owner_identity(identity: OwnerIdentity):
        try:
            return save_identity(identity)
        except (OSError, TimeoutError) as exc:
            raise HTTPException(status_code=500, detail="无法保存共享称呼") from exc

    @router.get("/conversation-language")
    def get_conversation_language():
        return read_language()

    @router.post("/conversation-language")
    def set_conversation_language(value: ConversationLanguage):
        try:
            return save_language(value)
        except (OSError, TimeoutError) as exc:
            raise HTTPException(status_code=500, detail="无法保存对话语言") from exc

    @router.get("/background")
    def background():
        return panel_state()

    @router.post("/background")
    def update_background(options: BackgroundOptions):
        try:
            save_preferences(options)
        except OSError as exc:
            raise HTTPException(status_code=500, detail="无法保存本地后台设置") from exc
        return panel_state()

    @router.get("/performance")
    def get_performance():
        from .performance import snapshot
        return snapshot()

    @router.get("/usage")
    def get_usage():
        """Local counts only. This does not query the provider or expose credentials."""
        from .task_budget import snapshot
        return snapshot()

    def local_settings(cfg, req):
        from .backend_api import local_model_active, updated_config_key
        from .local_endpoint import local_endpoint, local_key

        try:
            base = local_endpoint(req.base_url)
            # A key from a cloud or proxy profile must never be copied into
            # discovery or a chat request, including by a stale form.
            previous = cfg.llm_api_key or ""
            same = local_model_active() and cfg.base_url == base
            supplied = (req.api_key or "").strip()
            if supplied == "已配置" or (not same and supplied and supplied == previous.strip()):
                supplied = ""
            key = updated_config_key(cfg.base_url, previous if same else "", base, supplied)
            return base, local_key(key)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None

    @connections.post("/local-models")
    async def list_local_models(req: LocalModelsReq):
        from .local_endpoint import discover_models
        cfg = default_context_cache.character_config.agent_config.llm_configs.openai_compatible_llm
        base_url, key = local_settings(cfg, req)
        try:
            models = await discover_models(base_url, key)
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code in (401, 403):
                raise HTTPException(400, "请检查本机服务的密钥") from None
            raise HTTPException(502, "无法读取本机模型列表，也可以手动填写模型名") from None
        except (httpx.HTTPError, asyncio.TimeoutError, ValueError, RecursionError):
            raise HTTPException(502, "请确认本机模型服务已启动且地址正确，也可以手动填写模型名") from None
        return {"base_url": base_url, "models": models}

    @connections.get("/llm-config")
    async def get_llm_config():
        from .backend_api import local_model_active, selected_for_background
        cfg = default_context_cache.character_config.agent_config.llm_configs.openai_compatible_llm
        return {
            "provider": "openai_compatible_llm",
            "use_for_background": selected_for_background(),
            "local_model": local_model_active(),
            "base_url": getattr(cfg, "base_url", ""),
            "model": getattr(cfg, "model", ""),
            "temperature": getattr(cfg, "temperature", 0.8),
            "api_key_masked": _mask_key(getattr(cfg, "llm_api_key", "")),
        }

    @connections.post("/llm-config")
    async def update_llm_config(req: LLMConfigReq):
        from .backend_api import configure_backend, foreground_auth, local_model_active, updated_config_key
        from .model_policy import DEFAULT_PROXY, GEMINI_API, XAI_API, normalize_endpoint
        from .local_endpoint import is_loopback, local_model_id

        cfg = default_context_cache.character_config.agent_config.llm_configs.openai_compatible_llm
        portable = os.getenv("JIKIMAO_PORTABLE") == "1"
        if req.cliproxy_acknowledged and (req.local_model or normalize_endpoint(req.base_url) != DEFAULT_PROXY):
            raise HTTPException(400, "CLIProxy 风险确认仅适用于指定的本机代理地址。")
        if req.local_model:
            base_url, new_key = local_settings(cfg, req)
            try:
                model = local_model_id(req.model)
            except ValueError as exc:
                raise HTTPException(400, str(exc)) from None
        else:
            base_url = normalize_endpoint(req.base_url)
            model = req.model.strip()
            if not base_url or len(base_url) > 2048 or not model or len(model) > 512 or not model.isprintable():
                raise HTTPException(400, "请检查接口地址和模型名。")
            service = urlsplit(base_url)
            if service.port == 8317:
                if base_url != DEFAULT_PROXY or not req.cliproxy_acknowledged:
                    raise HTTPException(400, "请在 CLIProxy 选项中确认本机地址和代理风险。")
                if req.use_for_background:
                    raise HTTPException(400, "CLIProxy 模式不接受后台任务。")
            elif portable and (service.scheme != "https" or is_loopback(base_url)):
                raise HTTPException(400, "云端 API 需要 HTTPS 地址。本机模型和 CLIProxy 有各自的入口。")
            previous = "" if local_model_active() else cfg.llm_api_key
            new_key = updated_config_key(cfg.base_url, previous, base_url, req.api_key)
            if new_key and (not new_key.isascii() or not new_key.isprintable()):
                raise HTTPException(400, "请检查密钥格式。")
            if ((base_url in (GEMINI_API, XAI_API) or (portable and base_url != DEFAULT_PROXY))
                    and not foreground_auth(base_url, new_key)["api_key"]):
                raise HTTPException(400, "直连服务需要 API 密钥。")
        llm = getattr(default_context_cache.agent_engine, "_llm", None)
        new_client, retiring = None, None
        if llm is not None and hasattr(llm, "client"):
            from .agent.stateless_llm.openai_compatible_llm import new_client as create_client
            new_client = (create_client(base_url, new_key, local_model=True)
                          if req.local_model else create_client(base_url, new_key))

        cfg.local_model = req.local_model
        cfg.local_background = req.local_model and req.use_for_background
        cfg.llm_api_key = new_key
        cfg.base_url = base_url
        cfg.model = model
        if req.temperature is not None:
            cfg.temperature = float(req.temperature)

        # 热更新正在运行的 LLM 客户端（不用重启后端）
        if new_client is not None:
            llm.local_model = req.local_model
            llm.base_url = cfg.base_url
            llm.model = cfg.model
            llm.temperature = cfg.temperature
            if hasattr(llm, "replace_client"):
                retiring = llm.replace_client(new_client)
            else:
                llm.client = new_client
                llm.support_tools = True

        if (req.local_model or local_model_active()) and hasattr(default_context_cache.agent_engine, "prompt_mode_flag"):
            default_context_cache.agent_engine.prompt_mode_flag = False
        configure_backend(cfg.base_url, cfg.llm_api_key, cfg.model,
                          background=req.use_for_background, local_model=req.local_model,
                          foreground_only=base_url == DEFAULT_PROXY)
        owner = getattr(default_context_cache.character_config, "conf_uid", "")
        if owner and req.use_for_background:
            from .memory_scope import bind_role
            from .jikimao_memory import start_daily_summary
            with bind_role(owner):
                start_daily_summary()
        # 同步写回 conf.yaml
        if (CONF_YAML_PATH.exists() and os.getenv("JIKIMAO_DEV_PREVIEW") != "1"
                and os.getenv("JIKIMAO_PORTABLE") != "1"):
            try:
                doc = yaml.safe_load(CONF_YAML_PATH.read_text(encoding="utf-8"))
                oc = (
                    doc.get("character_config", {})
                    .get("agent_config", {})
                    .get("llm_configs", {})
                    .get("openai_compatible_llm", {})
                )
                if isinstance(oc, dict):
                    oc["base_url"] = cfg.base_url
                    oc["model"] = cfg.model
                    oc["temperature"] = cfg.temperature
                    oc["llm_api_key"] = cfg.llm_api_key
                    oc["local_model"] = cfg.local_model
                    oc["local_background"] = cfg.local_background
                    CONF_YAML_PATH.write_text(
                        yaml.safe_dump(doc, allow_unicode=True, sort_keys=False),
                        encoding="utf-8",
                    )
            except Exception as e:  # noqa: BLE001
                logger.warning("写回 conf.yaml 失败 ({})", type(e).__name__)

        logger.info("聊天模型设置已应用")
        if retiring is not None:
            await retiring.close_if_idle()
        return {
            "ok": True,
            "use_for_background": req.use_for_background,
            "local_model": req.local_model,
            "base_url": cfg.base_url,
            "model": cfg.model,
            "temperature": cfg.temperature,
            "api_key_masked": _mask_key(cfg.llm_api_key),
        }

    router.include_router(connections)

    @router.get("/voice-speakers")
    async def list_voice_speakers():
        tts_cfg = getattr(default_context_cache.character_config.tts_config, "voicevox_tts", None)
        base_url = getattr(tts_cfg, "base_url", "http://127.0.0.1:50021") if tts_cfg else "http://127.0.0.1:50021"
        current = getattr(tts_cfg, "speaker", 58) if tts_cfg else 58
        speakers = []
        try:
            async with httpx.AsyncClient(timeout=3.0) as client:
                resp = await client.get(f"{base_url.rstrip('/')}/speakers")
                if resp.status_code == 200:
                    for sp in resp.json():
                        name = sp.get("name", "")
                        for st in sp.get("styles") or []:
                            speakers.append({"id": st.get("id"), "label": f"{name} ({st.get('name', '')})"})
        except Exception:  # noqa: BLE001
            pass
        return {"current": current, "speakers": speakers}

    @router.post("/voice-speaker")
    async def set_voice_speaker(req: VoiceSpeakerReq):
        tts = default_context_cache.tts_engine
        if isinstance(tts, VoiceRouter):
            try:
                choice = tts.default.model_copy(update={"voice":str(req.speaker)})
                await tts.apply(choice)
            except Exception:
                raise HTTPException(503, "该声线暂不可用") from None
        elif hasattr(tts, "speaker"):
            tts.speaker = int(req.speaker)
        tts_cfg = getattr(default_context_cache.character_config.tts_config, "voicevox_tts", None)
        if tts_cfg and hasattr(tts_cfg, "speaker"):
            tts_cfg.speaker = int(req.speaker)
        return {"ok": True, "speaker": int(req.speaker)}

    from .voice_enrollment import enrollment_routes
    router.include_router(enrollment_routes())
    return router
