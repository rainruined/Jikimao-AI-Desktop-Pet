"""Read only the active character's local, filtered watch excerpts on the desktop."""
import asyncio

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import JSONResponse

from .memory_scope import bind_role
from .diary_notes import Note, read_notes, save_note


def watch_calendar_routes(cache):
    router = APIRouter(prefix="/api/jkm/watch", tags=["watch"])

    @router.get("/calendar")
    async def calendar(start: str = Query(max_length=10), end: str = Query(max_length=10)):
        # A standalone web client must not be able to request personal notes.
        # Only DesktopSession-protected builds provide the studio context.
        if getattr(cache, "studio", None) is None:
            raise HTTPException(403, "请从桌宠打开日记。")
        role = cache.character_config.conf_uid

        def read():
            from .watch_calendar import browse_watch_days
            with bind_role(role):
                return browse_watch_days(start, end, limit=200)
        try:
            result = await asyncio.to_thread(read)
        except ValueError:
            raise HTTPException(400, "请选择有效的本地日期范围。") from None
        except Exception:
            raise HTTPException(503, "这段记录暂时读不到。") from None
        if role != cache.character_config.conf_uid:
            raise HTTPException(409, "角色已切换，请重新打开日记。")
        return JSONResponse(result, headers={"Cache-Control": "private, no-store"})

    @router.get("/diary")
    async def diary(month: str = Query(pattern=r"^[0-9]{4}-(?:0[1-9]|1[0-2])$")):
        if getattr(cache, "studio", None) is None:
            raise HTTPException(403, "请从桌宠打开日记。")
        role = cache.character_config.conf_uid
        try:
            with bind_role(role):
                notes = await asyncio.to_thread(read_notes, month)
        except Exception:
            raise HTTPException(503, "暂时读不到随记。") from None
        if role != cache.character_config.conf_uid:
            raise HTTPException(409, "角色已切换，请重新打开日记。")
        return JSONResponse({"role": role, "notes": notes}, headers={"Cache-Control": "private, no-store"})

    @router.post("/diary")
    async def edit_diary(note: Note):
        if getattr(cache, "studio", None) is None:
            raise HTTPException(403, "请从桌宠打开日记。")
        try:
            result = await asyncio.to_thread(save_note, note, cache)
        except HTTPException:
            raise
        except Exception:
            raise HTTPException(503, "随记未保存，请检查本机目录。") from None
        if note.role != cache.character_config.conf_uid:
            raise HTTPException(409, "角色已切换，请重新打开日记。")
        return JSONResponse(result, headers={"Cache-Control": "private, no-store"})

    return router
