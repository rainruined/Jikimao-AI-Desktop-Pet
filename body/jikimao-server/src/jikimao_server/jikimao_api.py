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
from copy import copy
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
from .conversation_language import ConversationLanguage, default_language, read_language, save_language
from .memory_scope import DEFAULT_ROLE, bind_role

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
    role_id: Optional[str] = Field(default=None, max_length=120)


class _ConnectionRoute(APIRoute):
    """Suppress the original form in FastAPI's validation error responses."""

    def get_route_handler(self):
        validate_and_call = super().get_route_handler()

        async def handle(request):
            try:
                response = await validate_and_call(request)
                response.headers["Cache-Control"] = "no-store"
                return response
            except RequestValidationError:
                raise HTTPException(422, "请检查连接设置中的必填项和确认选项。") from None

        return handle


class LocalModelsReq(BaseModel):
    base_url: str
    role_id: Optional[str] = Field(default=None, max_length=120)
    active_role_id: Optional[str] = Field(default=None, max_length=120)
    connection_revision: Optional[str] = Field(default=None, max_length=64)
    api_key: Optional[str] = Field(default=None, repr=False)


class LLMConfigReq(LocalModelsReq):
    model: str
    grok_dual: StrictBool = True
    grok_voice: StrictBool = False
    remember_key: StrictBool = False
    cliproxy_acknowledged: StrictBool = False
    local_model: StrictBool = False
    use_for_background: StrictBool = False
    temperature: Optional[FiniteFloat] = None


class VoiceSpeakerReq(BaseModel):
    speaker: int


class ConversationLanguageReq(ConversationLanguage):
    role_id: Optional[str] = Field(default=None, max_length=120)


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
    router.include_router(tool_routes(default_context_cache))

    from .studio_api import studio_routes
    router.include_router(studio_routes(default_context_cache, _available_models))

    def wardrobe(items):
        studio = getattr(default_context_cache, "studio", None)
        return studio.wardrobe(items) if studio else [skins.with_outfit(m) for m in items]

    def wardrobe_owner(role_id: str | None, *, writing=False):
        studio = getattr(default_context_cache, "studio", None)
        uid = getattr(default_context_cache.character_config, "conf_uid", "") or DEFAULT_ROLE
        if ((role_id is not None and role_id != uid) or
                (studio is not None and (studio.lock.locked() or studio.active != uid
                                         or (writing and not role_id)))):
            raise HTTPException(409, "角色已切换，请重新读取立绘列表。")
        return uid

    @router.get("/models")
    async def list_models(role_id: str | None = None):
        uid = wardrobe_owner(role_id)
        items = wardrobe(_available_models())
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
        return {"role_id": uid, "current": current_name, "models": result}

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
        # Keep validation through selection synchronous with studio activation.
        uid = wardrobe_owner(req.role_id, writing=True)
        studio = getattr(default_context_cache, "studio", None)
        try:
            available = _available_models()
            matching = [item for item in wardrobe(available) if item.get("name") == req.name]
            if not matching:
                raise HTTPException(404, "当前角色没有这套立绘，请重新打开衣橱。")
            target, = matching
            if studio and not skins.is_orbit(target):
                skins.check_artwork(skins.manifest_path(skins.SERVER, target))
            staged = copy(default_context_cache)
            staged.character_config = copy(default_context_cache.character_config)
            staged.init_live2d(req.name)
            if staged.live2d_model.model_info.get("name") != req.name:
                raise ValueError
        except (OSError, ValueError, KeyError, TypeError, AttributeError, RuntimeError):
            raise HTTPException(400, "这套立绘的模型或贴图不完整，请检查立绘文件后重试。") from None

        try:
            if req.persist and studio:
                studio.select(req.name, available)
            elif req.persist and os.getenv("JIKIMAO_DEV_PREVIEW") == "1":
                skins.select(req.name)
            elif req.persist and CONF_YAML_PATH.exists():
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
        except (OSError, ValueError, KeyError, RuntimeError):
            raise HTTPException(500, "没能保存换装，已保留原来的立绘。请检查安装目录是否可写，稍后再试。") from None

        default_context_cache.live2d_model = staged.live2d_model
        default_context_cache.character_config.live2d_model_name = req.name
        return {
            "ok": True,
            "role_id": uid,
            "model_info": default_context_cache.live2d_model.model_info,
            "expressions": _read_model_expressions(target.get("url", "")),
        }

    def feed_owner(role_id: str | None):
        studio = getattr(default_context_cache, "studio", None)
        uid = getattr(default_context_cache.character_config, "conf_uid", "") or ""
        if ((role_id is not None and role_id != uid)
                or (studio is not None and (studio.lock.locked() or studio.active != uid))):
            raise HTTPException(409, "角色已切换，请重新读取当前角色的记录。")
        return uid

    @router.get("/gallery")
    def list_gallery(limit: int = 60, role_id: str | None = None):
        from .companion_images import gallery_files, ImageError
        role = feed_owner(role_id)
        if not role:
            return {"role_id": role, "images": []}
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
            feed_owner(role)
            return {"role_id": role, "images": images}
        except (ImageError, OSError):
            raise HTTPException(503, "当前角色的图库暂时不可用") from None

    @router.get("/recent-messages")
    async def recent_messages(limit: int = 60, role_id: str | None = None):
        conf_uid = feed_owner(role_id)
        if not conf_uid:
            return {"role_id": conf_uid, "messages": []}
        histories = await asyncio.to_thread(get_history_list, conf_uid)
        feed_owner(conf_uid)
        if not histories:
            return {"role_id": conf_uid, "messages": []}
        latest_uid = histories[0]["uid"]
        msgs = await asyncio.to_thread(get_recent_history, conf_uid, latest_uid, limit=max(1, min(limit, 200)))
        feed_owner(conf_uid)
        studio = getattr(default_context_cache, "studio", None)
        if studio and conf_uid == studio.owner:
            display = default_context_cache.character_config.character_name
            msgs = [{**msg, "name": display}
                    if msg["role"] == "ai" and skins.owner_name(msg.get("name")) == skins.OWNER_NAME else msg
                    for msg in msgs]
        return {"role_id": conf_uid, "history_uid": latest_uid, "messages": msgs}

    @router.get("/owner-identity")
    def get_owner_identity():
        return read_identity()

    @router.post("/owner-identity")
    def set_owner_identity(identity: OwnerIdentity):
        try:
            return save_identity(identity)
        except (OSError, TimeoutError) as exc:
            raise HTTPException(status_code=500, detail="无法保存共享称呼") from exc

    async def reply_language(value: ConversationLanguageReq | None = None, role_id: str | None = None):
        studio = getattr(default_context_cache, "studio", None)

        def active_id(*, committing=False):
            char = getattr(default_context_cache, "character_config", None)
            uid = getattr(char, "conf_uid", DEFAULT_ROLE)
            if studio is not None and ((not committing and studio.lock.locked()) or studio.active != uid):
                raise HTTPException(409, "角色已切换，请重新读取回复语言。")
            return uid

        role = active_id()
        if ((role_id is not None and role_id != role)
                or (value is not None and (studio is not None or value.role_id is not None)
                    and value.role_id != role)):
            raise HTTPException(409, "角色已切换，请重新读取回复语言。")
        try:
            with bind_role(role):
                preset = default_language() if getattr(studio, "install_language", None) else None
                if value is None:
                    result = await asyncio.to_thread(read_language)
                elif studio is not None:
                    async with studio.lock:
                        if active_id(committing=True) != role:
                            raise HTTPException(409, "角色已切换，请重新读取回复语言。")
                        result = await asyncio.to_thread(save_language, ConversationLanguage(language=value.language))
                        # Follow explicit speaker changes only while using the
                        # installer's automatic voice. Manual voice choices stay put.
                        engine = getattr(default_context_cache, "tts_engine", None)
                        if getattr(engine, "builtin_default", False) and engine.role_id == role:
                            engine.follow_language(result.language)
                else:
                    result = await asyncio.to_thread(save_language, ConversationLanguage(language=value.language))
        except (OSError, TimeoutError) as exc:
            raise HTTPException(status_code=500, detail="无法保存对话语言") from exc
        if active_id() != role:
            raise HTTPException(409, "角色已切换，请重新读取回复语言。")
        if studio is not None or role_id is not None:
            response = {"language": result.language, "role_id": role}
            if preset is not None:
                response["default_language"] = preset
            return response
        return result

    @router.get("/conversation-language")
    async def get_conversation_language(role_id: str | None = None):
        return await reply_language(role_id=role_id)

    @router.post("/conversation-language")
    async def set_conversation_language(value: ConversationLanguageReq, role_id: str | None = None):
        return await reply_language(value, role_id)

    async def role_panel(read, role_id, *, options=None):
        from .backend_api import active_role_id

        studio = getattr(default_context_cache, "studio", None)
        uid = active_role_id()
        changed = "角色已切换，请重新读取陪伴设置。"
        if role_id is not None and role_id != uid:
            raise HTTPException(409, changed)
        if studio is not None and (studio.lock.locked() or studio.active != uid
                                   or default_context_cache.character_config.conf_uid != uid
                                   or (options is not None and role_id != uid)):
            raise HTTPException(409, changed)

        def fetch():
            with bind_role(uid):
                if options is not None:
                    save_preferences(options)
                data = read()
                return {**data, "role_id": uid} if studio is not None or role_id is not None else data

        try:
            if studio is not None and options is not None:
                # Do not let an edit applying to the old role cross activation.
                async with studio.lock:
                    if studio.active != uid or active_role_id() != uid:
                        raise HTTPException(409, changed)
                    return await asyncio.to_thread(fetch)
            result = await asyncio.to_thread(fetch)
            if studio is not None and (studio.active != uid or active_role_id() != uid):
                raise HTTPException(409, changed)
            return result
        except ValueError as exc:
            raise HTTPException(409, changed) from exc
        except (OSError, TimeoutError) as exc:
            raise HTTPException(500, "无法读写本地陪伴设置") from exc

    @router.get("/background")
    async def background(role_id: str | None = None):
        return await role_panel(panel_state, role_id)

    @router.post("/background")
    async def update_background(options: BackgroundOptions, role_id: str | None = None):
        return await role_panel(panel_state, role_id, options=options)

    @router.get("/performance")
    async def get_performance(role_id: str | None = None):
        from .performance import snapshot
        return await role_panel(snapshot, role_id)

    @router.get("/usage")
    async def get_usage(role_id: str | None = None):
        """Local counts only. This does not query the provider or expose credentials."""
        from .task_budget import snapshot
        return await role_panel(snapshot, role_id)

    def connection_names(studio):
        # No gallery, persona, endpoint or key access is needed for the switcher.
        names = {}
        if getattr(studio, "owner", None):
            names[studio.owner] = getattr(studio, "owner_name", studio.owner)
        for uid, profile in getattr(studio, "profiles", {}).items():
            names.setdefault(uid, profile.name)
        char = default_context_cache.character_config
        names[studio.active] = getattr(char, "character_name", "") or names.get(studio.active, studio.active)
        return names

    def connection_owner(role_id=None, *, req=None):
        studio = getattr(default_context_cache, "studio", None)
        char = default_context_cache.character_config
        changed = "角色已切换，请重新打开此角色的连接设置。"
        if req is not None:
            role_id = req.role_id
        if studio is None:
            if role_id is not None or (req and (req.active_role_id or req.connection_revision)):
                raise HTTPException(409, changed)
            return None, None
        active = studio.active
        uid = active if req is None and role_id is None else role_id
        if studio.lock.locked() or active != char.conf_uid or uid not in connection_names(studio):
            raise HTTPException(409, changed)
        if req is not None:
            # Older clients can only edit the current role. New forms must match
            # both the desktop selection and the selected role's connection version.
            guarded = uid != active or not {"active_role_id", "connection_revision"}.isdisjoint(req.model_fields_set)
            if guarded and (req.active_role_id != active or
                            req.connection_revision != studio.connections.revision(uid)):
                raise HTTPException(409, changed)
        return studio, uid

    def connection_target(role_id=None, *, req=None):
        from .role_connections import llm_config
        studio, uid = connection_owner(role_id, req=req)
        if studio is None or uid == studio.active:
            cfg = llm_config(default_context_cache.character_config)
        else:
            cfg = studio.connections.detached(uid)
        if cfg is None:
            raise HTTPException(409, "角色已切换，请重新打开此角色的连接设置。")
        return studio, uid, cfg

    def local_settings(cfg, req):
        from .backend_api import updated_config_key
        from .local_endpoint import local_endpoint, local_key

        try:
            base = local_endpoint(req.base_url)
            # A key from a cloud or proxy profile must never be copied into
            # discovery or a chat request, including by a stale form.
            previous = cfg.llm_api_key or ""
            same = getattr(cfg, "local_model", False) and cfg.base_url == base
            supplied = (req.api_key or "").strip()
            if supplied == "已配置" or (not same and supplied and supplied == previous.strip()):
                supplied = ""
            key = updated_config_key(cfg.base_url, previous if same else "", base, supplied)
            if same and getattr(cfg, "connection_blocked", "") == "key" and not key:
                raise ValueError("请检查本机服务的密钥")
            return base, local_key(key)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None

    @connections.post("/local-models")
    async def list_local_models(req: LocalModelsReq):
        from .local_endpoint import discover_models
        studio, uid, cfg = connection_target(req=req)
        revision = studio.connections.revision(uid) if studio else None
        base_url, key = local_settings(cfg, req)
        try:
            models = await discover_models(base_url, key)
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code in (401, 403):
                raise HTTPException(400, "请检查本机服务的密钥") from None
            raise HTTPException(502, "无法读取本机模型列表，也可以手动填写模型名") from None
        except (httpx.HTTPError, asyncio.TimeoutError, ValueError, RecursionError):
            raise HTTPException(502, "请确认本机模型服务已启动且地址正确，也可以手动填写模型名") from None
        connection_owner(req=req)
        if studio and revision != studio.connections.revision(uid):
            raise HTTPException(409, "角色已切换，请重新打开此角色的连接设置。")
        return {"base_url": base_url, "models": models}

    def approved_grok_voice(cfg):
        from .model_policy import XAI_API, normalize_endpoint
        return (getattr(cfg, "grok_voice", False) is True and not getattr(cfg, "local_model", False)
                and normalize_endpoint(getattr(cfg, "base_url", "")) == XAI_API)

    def connection_info(studio, uid, cfg):
        from .backend_api import foreground_ready, local_model_active, selected_for_background
        from .model_policy import DEFAULT_PROXY, direct_grok
        from .role_vault import available

        def dual_enabled(entry):
            return (not getattr(entry, "local_model", False)
                    and direct_grok(getattr(entry, "base_url", ""), getattr(entry, "model", ""))
                    and getattr(entry, "grok_dual", True) is True)

        live = studio is None or uid == studio.active
        info = {
            "provider": "openai_compatible_llm",
            "use_for_background": selected_for_background() if live else studio.connections.background_enabled(uid, cfg),
            "local_model": local_model_active() if live else cfg.local_model,
            "base_url": getattr(cfg, "base_url", ""),
            "model": getattr(cfg, "model", ""),
            "grok_dual": dual_enabled(cfg),
            "grok_voice": approved_grok_voice(cfg),
            "temperature": getattr(cfg, "temperature", 0.8),
            "api_key_masked": _mask_key(getattr(cfg, "llm_api_key", "")),
        }
        if studio is not None:
            from .role_connections import llm_config
            row = studio.connections.entry(uid)
            active_ready = foreground_ready()
            ready = active_ready if live else bool(cfg.local_model or cfg.llm_api_key or cfg.base_url == DEFAULT_PROXY)
            names = connection_names(studio)
            roles = []
            owner = getattr(studio, "owner", getattr(studio.connections, "owner", None))
            for role_id, name in names.items():
                entry = studio.connections.entry(role_id)
                # New roles use an inert, blocked client until configured. Its
                # placeholder model must never appear as a saved connection.
                if role_id == studio.active and (entry is not None or role_id == owner):
                    entry = llm_config(default_context_cache.character_config)
                elif entry is None and role_id == owner:
                    entry = getattr(studio.connections, "original", None)
                model = getattr(entry, "model", "")
                if role_id == studio.active:
                    pending = not active_ready
                elif role_id == uid:
                    pending = bool(cfg.connection_blocked) or not ready
                else:
                    pending = studio.connections.needs_setup(role_id)
                roles.append({"id": role_id, "name": name, "model": model, "grok_dual": dual_enabled(entry),
                              "needs_setup": studio.connections.invalid or not model.strip() or pending})
            if uid != owner and row is None:
                info.update(model="", grok_dual=False, grok_voice=False)
            info.update(
                role_id=uid, role_name=names[uid], connection_roles=roles,
                active_role_id=studio.active, connection_revision=studio.connections.revision(uid),
                key_storage=studio.connections.key_storage(uid, cfg),
                invalid_connection=studio.connections.invalid,
                can_remember_key=available(), remember_key=bool(row and row.protected_key),
                needs_proxy_ack=cfg.connection_blocked == "proxy",
                needs_key=cfg.connection_blocked == "key" or (not cfg.connection_blocked and not ready),
            )
        return info

    @connections.get("/llm-config")
    async def get_llm_config(role_id: str | None = None):
        return connection_info(*connection_target(role_id))

    @connections.post("/llm-config")
    async def update_llm_config(req: LLMConfigReq):
        from .backend_api import configure_backend, foreground_auth, local_model_active, updated_config_key
        from .model_policy import DEFAULT_PROXY, GEMINI_API, XAI_API, direct_grok, normalize_endpoint
        from .local_endpoint import is_loopback, local_model_id

        studio, uid, cfg = connection_target(req=req)
        live = studio is None or uid == studio.active
        portable = os.getenv("JIKIMAO_PORTABLE") == "1" or studio is not None
        if req.remember_key and studio is None:
            raise HTTPException(400, "此服务不支持保存角色密钥。")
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
                if req.remember_key:
                    raise HTTPException(400, "CLIProxy 仅在本次启动生效。")
                if req.use_for_background:
                    raise HTTPException(400, "CLIProxy 模式不接受后台任务。")
            elif portable and (service.scheme != "https" or is_loopback(base_url)):
                raise HTTPException(400, "云端 API 需要 HTTPS 地址。本机模型和 CLIProxy 有各自的入口。")
            previous = "" if getattr(cfg, "local_model", False) else cfg.llm_api_key
            new_key = updated_config_key(cfg.base_url, previous, base_url, req.api_key)
            if new_key and (not new_key.isascii() or not new_key.isprintable()):
                raise HTTPException(400, "请检查密钥格式。")
            if ((base_url in (GEMINI_API, XAI_API) or (portable and base_url != DEFAULT_PROXY))
                    and not foreground_auth(base_url, new_key, environ={} if studio else None)["api_key"]):
                raise HTTPException(400, "直连服务需要 API 密钥。")
        grok_dual = not req.local_model and direct_grok(base_url, model) and req.grok_dual
        if (grok_dual and "grok_dual" not in req.model_fields_set
                and not getattr(cfg, "local_model", False) and direct_grok(cfg.base_url, cfg.model)):
            # Older forms may update a key or change aliases without a toggle.
            grok_dual = getattr(cfg, "grok_dual", True) is True
        # Voice is a separate opt-in. An older form can preserve an approval
        # only on this role's existing direct xAI connection.
        grok_voice = not req.local_model and base_url == XAI_API and (
            req.grok_voice if "grok_voice" in req.model_fields_set else approved_grok_voice(cfg)
        )
        agent = getattr(default_context_cache, "agent_engine", None) if live else None
        llm = getattr(agent, "_llm", None)
        new_client, retiring = None, None
        if llm is not None and hasattr(llm, "client"):
            from .agent.stateless_llm.openai_compatible_llm import new_client as create_client
            new_client = create_client(base_url, new_key, local_model=req.local_model, role_scoped=bool(studio))

        # No await between validating the role and committing the change. A failed
        # vault write must leave the previous live client and backend intact.
        if studio:
            from .role_connections import ConnectionChanged
            staged = cfg.model_copy(update={
                "base_url": base_url, "model": model, "llm_api_key": new_key, "local_model": req.local_model,
                "grok_dual": grok_dual,
                "grok_voice": grok_voice,
                "local_background": req.local_model and req.use_for_background,
                "temperature": cfg.temperature if req.temperature is None else float(req.temperature),
            })
            remember = req.remember_key
            if ("remember_key" not in req.model_fields_set and base_url == cfg.base_url
                    and new_key == cfg.llm_api_key and studio.connections.key_storage(uid, cfg) == "protected"):
                remember = True
            try:
                # An inactive bundled character may not have been switched to yet.
                # Persist its identity before its connection can outlive this session.
                if not live:
                    studio.persist_starter(uid)
                studio.connections.remember(uid, staged, background=req.use_for_background, remember_key=remember)
            except (OSError, ValueError, RecursionError) as exc:
                if new_client is not None:
                    await new_client.close()
                if isinstance(exc, ConnectionChanged):
                    raise HTTPException(409, "此角色的连接已由其他实例更新，请重启后再试。") from None
                raise HTTPException(400, "无法保存此角色的连接，请检查本机文件或密钥保护设置。") from None
            if not live:
                return {"ok": True, **connection_info(studio, uid, staged)}
            cfg.role_scoped = True
            cfg.connection_blocked = ""
            cfg.organization_id = cfg.project_id = None

        cfg.local_model = req.local_model
        cfg.grok_dual = grok_dual
        cfg.grok_voice = grok_voice
        cfg.local_background = req.local_model and req.use_for_background
        cfg.llm_api_key = new_key
        cfg.base_url = base_url
        cfg.model = model
        if req.temperature is not None:
            cfg.temperature = float(req.temperature)

        # 热更新正在运行的 LLM 客户端（不用重启后端）
        if new_client is not None:
            llm.local_model = req.local_model
            llm.grok_dual = grok_dual
            llm.grok_voice = grok_voice
            llm.connection_blocked = ""
            llm.base_url = cfg.base_url
            llm.model = cfg.model
            llm.temperature = cfg.temperature
            if hasattr(llm, "replace_client"):
                retiring = llm.replace_client(new_client)
            else:
                llm.client = new_client
                llm.support_tools = True

        if (req.local_model or local_model_active()) and hasattr(agent, "prompt_mode_flag"):
            agent.prompt_mode_flag = False
        if studio:
            studio.connections.activate(default_context_cache.character_config)
        else:
            configure_backend(cfg.base_url, cfg.llm_api_key, cfg.model,
                              background=req.use_for_background, local_model=req.local_model,
                              foreground_only=base_url == DEFAULT_PROXY)
        owner = getattr(default_context_cache.character_config, "conf_uid", "")
        if owner and req.use_for_background:
            from .jikimao_memory import start_daily_summary
            with bind_role(owner):
                start_daily_summary()
        # 同步写回 conf.yaml
        if (not studio and CONF_YAML_PATH.exists() and os.getenv("JIKIMAO_DEV_PREVIEW") != "1"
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
                    if direct_grok(cfg.base_url, cfg.model):
                        oc["grok_dual"] = cfg.grok_dual
                    else:
                        oc.pop("grok_dual", None)
                    if cfg.grok_voice:
                        oc["grok_voice"] = True
                    else:
                        oc.pop("grok_voice", None)
                    oc["local_background"] = cfg.local_background
                    CONF_YAML_PATH.write_text(
                        yaml.safe_dump(doc, allow_unicode=True, sort_keys=False),
                        encoding="utf-8",
                    )
            except Exception as e:  # noqa: BLE001
                logger.warning("写回 conf.yaml 失败 ({})", type(e).__name__)

        logger.info("聊天模型设置已应用")
        updated = {"ok": True, **connection_info(studio, uid, cfg)}
        if retiring is not None:
            await retiring.close_if_idle()
        return updated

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
        # The legacy endpoint has no role binding and cannot safely update a
        # character studio session. Its clients can use /voice with a role ID.
        if getattr(default_context_cache, "studio", None) is not None:
            raise HTTPException(409, "当前角色已切换，请重新选择声线。")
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
