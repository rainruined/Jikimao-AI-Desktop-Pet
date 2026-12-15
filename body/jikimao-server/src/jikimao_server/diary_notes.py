"""Private daily notes. Keep them outside model prompts, history and watch summaries."""
from datetime import date
import json
import re

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from .memory_scope import atomic_write, bind_role, memory_dir, write_lock


class Note(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    role: str = Field(min_length=1, max_length=128)
    day: str = Field(pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
    text: str = Field(max_length=2000)
    previous: str = Field(max_length=2000)


def _path(month):
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}", month):
        raise ValueError
    folder = memory_dir() / "diary"
    path = folder / (month + ".local.json")
    if folder.is_symlink() or path.is_symlink() or path.resolve().parent.parent != memory_dir().resolve():
        raise OSError("invalid diary location")
    return path


def read_notes(month):
    path = _path(month)
    try:
        raw = path.read_text("utf-8")
    except FileNotFoundError:
        return {}
    notes = json.loads(raw)
    if not isinstance(notes, dict) or any(
        not d.startswith(month + "-") or date.fromisoformat(d).isoformat() != d
        or not isinstance(text, str) or len(text) > 2000 for d, text in notes.items()
    ):
        raise ValueError
    return notes


def save_note(note: Note, cache):
    try:
        day = date.fromisoformat(note.day)
        if day > date.today() or day.year < 1971 or "\x00" in note.text:
            raise ValueError
    except ValueError:
        raise HTTPException(400, "请选择今天或之前的有效日期。") from None
    role = cache.character_config.conf_uid
    if role != note.role:
        raise HTTPException(409, "当前角色已切换，请重新打开日记。")
    with bind_role(role):
        month = note.day[:7]
        path = _path(month)
        with write_lock(path):
            notes = read_notes(month)
            if notes.get(note.day, "") != note.previous or role != cache.character_config.conf_uid:
                raise HTTPException(409, "日记已更新，请刷新后再修改。")
            if note.text.strip():
                notes[note.day] = note.text.strip()
            else:
                notes.pop(note.day, None)
            atomic_write(path, json.dumps(notes, ensure_ascii=False, indent=2))
            return {"day": note.day, "text": notes.get(note.day, "")}
