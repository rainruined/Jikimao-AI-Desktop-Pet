"""Authenticated desktop operations for the character studio."""
import asyncio
import json
from zipfile import BadZipFile

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from . import live2d_import, skin_library as skins
from .role_studio import Profile
from .owner_identity import default_address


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
    item.update(label=req.label.strip(), emotionMap=req.emotions, touch=req.touch)
    skins.save(items)
    return describe(item)


def studio_routes(cache, available):
    router = APIRouter(prefix="/studio")

    def studio():
        manager = getattr(cache, "studio", None)
        if manager is None:
            raise HTTPException(403, "请通过本机 API 桌面版打开角色工坊。")
        return manager

    @router.get("")
    async def catalog():
        manager = studio()
        items = available()
        return {"active": manager.active, "owner": manager.owner,
                "default_persona": manager.default_persona, "default_address": default_address(),
                "roles": list(manager.catalog(items).values()),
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
