"""Authenticated desktop operations for the character studio."""
import asyncio
import json
from zipfile import BadZipFile

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from . import live2d_import, skin_library as skins
from .role_studio import KEEP_DELETED_DAYS, Profile
from .memory_scope import bind_role, validate_role
from .owner_identity import default_address, read_identity


class Source(BaseModel):
    path: str = Field(min_length=1, max_length=2048)


class SaveRequest(BaseModel):
    profile: Profile
    activate: bool


class Binding(BaseModel):
    model: str
    label: str = Field(min_length=1, max_length=48)
    emotions: dict[str, int]
    touch: dict[str, str]


def _switch_ids(fields):
    # Reject duplicate keys as well as unknown fields. A quick switch never
    # accepts a profile, model path, connection settings or other client data.
    if len(fields) != 2 or {key for key, _ in fields} != {"role_id", "active_role_id"}:
        raise ValueError
    return {key: validate_role(value) for key, value in fields}


async def _switch_fields(request):
    # Keep malformed inputs out of validation responses, including an
    # accidental paste of the full connection or persona form.
    if request.headers.get("content-type", "").partition(";")[0].strip().lower() != "application/json":
        raise HTTPException(415, "请用 JSON 提交角色标识。")
    try:
        fields = json.loads(await request.body(), object_pairs_hook=_switch_ids)
        if not isinstance(fields, dict):
            raise ValueError
    except (ValueError, RecursionError):
        raise HTTPException(422, "请检查角色标识。") from None
    return fields


def _switch_profile(manager, uid, entries):
    # catalog() omits temporarily missing outfits and may substitute another
    # selection. Never persist this filtered view over an existing profile.
    visible = manager.catalog(entries)[uid]
    saved = manager.profiles.get(uid)
    if not visible.selected or (saved and saved.selected != visible.selected):
        raise ValueError
    role = saved or visible  # The built-in character may not have a saved row yet.
    if role.id != uid or (uid != manager.owner and not (role.name.strip() and role.persona.strip())):
        raise ValueError

    # Require an unambiguous entry and check runtime assets before switching
    # the active identity. No renderer is running for the destination yet.
    item, = (item for item in entries if item["name"] == role.selected)
    if not isinstance(item.get("emotionMap"), dict):
        raise ValueError
    if not skins.is_orbit(item):
        skins.check_artwork(skins.manifest_path(skins.SERVER, item))
    return role.model_copy(deep=True)


def describe(item):
    item = skins.with_outfit(item)
    if skins.is_orbit(item):
        model = skins.orbit_model()
        # The preview accepts both this display name and the original motion ID.
        motions = ["打招呼" if group == "挥爪" else group for group in model["motionGroups"]]
        return {**model, **item, "motions": motions, "label": model["outfit"]["label"]}
    refs = skins.read(skins.manifest_path(skins.SERVER, item))["FileReferences"]
    names = [{"index": i, "name": exp.get("Name") or f"表情 {i + 1}"}
             for i, exp in enumerate(refs.get("Expressions", []))]
    groups = [name for name, motions in refs.get("Motions", {}).items() if motions]
    return {**item, "expressions": names, "motions": groups,
            "label": item.get("label") or item.get("outfit", {}).get("label") or item["name"]}


def bind(req, items):
    item = next((m for m in items if m["name"] == req.model and m.get("imported")), None)
    if not item or not req.label.strip():
        raise ValueError("请选择导入的立绘并填写名称。")
    model = describe(item)
    if any(tag not in live2d_import.ALIASES or not 0 <= i < len(model["expressions"])
           for tag, i in req.emotions.items()):
        raise ValueError("表情编号无效。")
    if set(req.touch) != {"head", "body"} or any(g and g not in model["motions"] for g in req.touch.values()):
        raise ValueError("触摸动作无效。")
    # The editor controls the common moods only. Keep authored expression
    # tags on the rig without letting submitted data invent new tags.
    extra = {tag: index for tag, index in item.get("emotionMap", {}).items()
             if tag not in live2d_import.ALIASES and type(index) is int
             and 0 <= index < len(model["expressions"])}
    item.update(label=req.label.strip(), emotionMap={**extra, **req.emotions}, touch=req.touch)
    skins.save(items)
    return describe(item)


def studio_routes(cache, available):
    router = APIRouter(prefix="/studio")

    def studio():
        manager = getattr(cache, "studio", None)
        if manager is None:
            raise HTTPException(403, "请通过本机 API 桌面版打开角色工坊。")
        return manager

    def confirm_desktop(manager, fields):
        # The window that asked may still show a character who has left since.
        live = getattr(getattr(cache, "character_config", None), "conf_uid", None)
        if manager.active != fields["active_role_id"] or live != manager.active:
            raise HTTPException(409, "角色已切换，请刷新后重试。")

    def roster(manager):
        return {"active": manager.active, "owner": manager.owner, "keep_days": KEEP_DELETED_DAYS,
                "deleted": manager.deleted_roles()}

    @router.get("")
    async def catalog():
        manager = studio()
        items = available()
        roles = manager.catalog(items)
        owner = read_identity()
        # The editor can inspect an inactive character. Resolve the placeholder
        # for an empty override using that character's own language.
        addresses = {}
        for uid in roles:
            with bind_role(uid):
                addresses[uid] = default_address(owner)
        return {"active": manager.active, "owner": manager.owner,
                "default_persona": manager.default_persona, "default_address": addresses.get(manager.active, ""),
                "default_addresses": addresses, "roles": list(roles.values()),
                "models": [describe(item) for item in items]}

    @router.post("/import")
    async def install(req: Source):
        manager = studio()
        async with manager.lock:
            try:
                result = await asyncio.to_thread(live2d_import.install, req.path)
                item = next(m for m in available() if m["name"] == result["model"])
                return {**result, "item": describe(item)}
            except (KeyError, FileNotFoundError):
                raise HTTPException(400, "缺少模型清单中的资源，请保留原目录结构。") from None
            except (UnicodeError, BadZipFile, OSError, TypeError, AttributeError, RuntimeError, json.JSONDecodeError):
                raise HTTPException(400, "无法读取模型，请检查导出格式、文件完整性和权限。") from None
            except ValueError as exc:
                raise HTTPException(400, str(exc)) from None

    @router.post("/bindings")
    async def bindings(req: Binding):
        manager = studio()
        async with manager.lock:
            try:
                return bind(req, skins.read(skins.MANIFEST))
            except ValueError as exc:
                raise HTTPException(400, str(exc)) from None

    @router.post("/switch")
    async def switch(request: Request, response: Response):
        manager = studio()
        fields = await _switch_fields(request)
        response.headers["Cache-Control"] = "no-store"
        uid = fields["role_id"]
        async with manager.lock:
            confirm_desktop(manager, fields)
            if uid == manager.active:
                return {"active": uid}
            if uid != manager.owner and uid not in manager.profiles:
                raise HTTPException(404, "找不到这个角色，请刷新后重试。")
            try:
                role = await asyncio.to_thread(lambda: _switch_profile(manager, uid, available()))
            except (ValueError, OSError, KeyError, TypeError, AttributeError, RuntimeError):
                raise HTTPException(400, "角色或立绘不可用，请在角色工坊检查。") from None
            try:
                await manager.activate(cache, role)
            except Exception:
                raise HTTPException(500, "角色切换失败，请刷新后重试。") from None
            return {"active": uid}

    @router.get("/roster")
    async def list_roster(response: Response):
        """Who may be deleted, and who can still come back. Never any persona or connection."""
        response.headers["Cache-Control"] = "no-store"
        return roster(studio())

    @router.post("/delete")
    async def delete(request: Request, response: Response):
        manager = studio()
        fields = await _switch_fields(request)
        response.headers["Cache-Control"] = "no-store"
        uid = fields["role_id"]
        async with manager.lock:
            confirm_desktop(manager, fields)
            if uid != manager.owner and uid not in manager.profiles:
                raise HTTPException(404, "找不到这个角色，请刷新后重试。")
            if not manager.can_delete(uid):
                raise HTTPException(400, "这个角色不能删除。")
            if uid != manager.active:
                try:
                    manager.delete(uid)
                except OSError:
                    raise HTTPException(500, "没能删除角色，请稍后再试。") from None
                return roster(manager)
            # Nobody may be left without a character. The original one takes over first.
            try:
                home = await asyncio.to_thread(lambda: _switch_profile(manager, manager.owner, available()))
            except (ValueError, OSError, KeyError, TypeError, AttributeError, RuntimeError):
                raise HTTPException(400, "角色或立绘不可用，请在角色工坊检查。") from None
            try:
                await manager.activate(cache, home, deleting=uid)
            except Exception:
                raise HTTPException(500, "没能删除角色，请稍后再试。") from None
            return roster(manager)

    @router.post("/restore")
    async def restore(request: Request, response: Response):
        manager = studio()
        fields = await _switch_fields(request)
        response.headers["Cache-Control"] = "no-store"
        async with manager.lock:
            confirm_desktop(manager, fields)
            if fields["role_id"] not in manager.deleted:
                raise HTTPException(404, "找不到这个角色，请刷新后重试。")
            try:
                role = manager.restore(fields["role_id"])
            except OSError:
                raise HTTPException(500, "没能恢复角色，请稍后再试。") from None
            return {**roster(manager), "name": role.name}

    @router.post("/erase")
    async def erase(request: Request, response: Response):
        manager = studio()
        fields = await _switch_fields(request)
        response.headers["Cache-Control"] = "no-store"
        async with manager.lock:
            confirm_desktop(manager, fields)
            if fields["role_id"] not in manager.deleted:
                raise HTTPException(404, "找不到这个角色，请刷新后重试。")
            try:
                await asyncio.to_thread(manager.erase, fields["role_id"])
            except (ValueError, OSError):
                raise HTTPException(409, "文件正在使用，请稍后再试。") from None
            return roster(manager)

    @router.post("/save")
    async def save(req: SaveRequest):
        manager = studio()
        async with manager.lock:
            try:
                role = manager.validate(req.profile, available())
            except (ValueError, OSError) as exc:
                raise HTTPException(400, str(exc) if isinstance(exc, ValueError) else "立绘文件不可用。") from None
            if req.activate:
                await manager.activate(cache, role)
            elif role.id != manager.active:
                manager.persist(role, manager.active)
            else:
                raise HTTPException(409, "当前角色请使用保存并应用。")
            return role

    return router
