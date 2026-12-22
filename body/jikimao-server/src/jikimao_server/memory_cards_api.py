"""A desktop-only view of the active role's facts. Never expose the raw Markdown."""
import asyncio
import json
import os
from pathlib import Path
import re
import stat
import tempfile
import unicodedata
from typing import Literal

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from . import jikimao_memory as memory
from .chat_history_manager import _owner_entry, contains_secret
from .desktop_session import DesktopSession
from .memory_scope import bind_role, facts_path, validate_role, write_lock

_TIERS = ("core", "profile", "recent")
_MAX_FILE = 4 * 1024 * 1024
_MAX_PER_TIER = 100
_MAX_VISIBLE = 360
_PRIVATE = re.compile(
    r"过滤旧话|忘记\s*=|(?:^|[\[【<])\s*(?:private|hidden|secret|隐私|私密|私人备注|仅自己可见|归档)(?:$|[ :\]】>])"
    r"|(?:^|[\[【<])\s*/?(?:system|assistant|developer|tool|tool_calls?|function_calls?|user|human|silent|"
    r"analysis|reasoning|think(?:ing)?)\s*(?:$|[:\]】>])"
    r"|<\||\|>|<!--|-->|\[z_|【(?:主人上一条发言|桌宠上一条回复|角色核心|系统提示词)】"
    r"|^(?:主人|用户|极其猫|当前角色|桌宠|ai)\s*:| / 归档\s"
    r"|(?:\bfile:|[a-z]:\\|(?<![a-z])[a-z]:/|\\\\|(?:^|[\s:])(?:~/|/[^\s/]+/))"
)


class _Card(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    role_id: str = Field(min_length=1, max_length=120)
    tier: Literal["core", "profile", "recent"]
    text: str = Field(min_length=1, max_length=240, repr=False)


class _ArchiveCard(_Card):
    text: str = Field(min_length=1, max_length=_MAX_VISIBLE, repr=False)


def _private(text):
    return (any(unicodedata.category(c) in ("Cc", "Cf", "Cs", "Zl", "Zp") for c in text)
            or contains_secret(text)
            or _PRIVATE.search(unicodedata.normalize("NFKC", text).strip().casefold()) is not None)


def _hidden(tag, text):
    # A legacy speaker tag or a guest's voice marker is never an owner fact.
    return (_private(tag) or _private(text) or
            not _owner_entry({"role": "human", "speaker": tag, "content": text}))


def _raw(path):
    # Bound an accidentally replaced file before the memory parser sees it.
    if path.is_symlink():
        raise OSError
    try:
        info = path.stat()
    except FileNotFoundError:
        return b""
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > _MAX_FILE:
        raise OSError
    with path.open("rb") as stream:
        source = stream.read(_MAX_FILE + 1)
    if len(source) > _MAX_FILE:
        raise OSError
    return source


def _snapshot(path):
    source = _raw(path)
    data = memory.load_sections()
    if source != _raw(path):
        raise OSError
    archive = memory._ArchiveFilter(data)
    # Short old facts are unsuitable as substring filters, but the editor
    # should still suppress their exact duplicates.
    short = {k for _, row in data["archive"] if 0 < len(k := memory._forget_key(row)) < 3}

    def excluded(text):
        return archive.excludes(text) or (bool(short) and memory._forget_key(text) in short)
    return source, data, excluded


def _layout(source):
    # Legacy flat lists count as profile rows. Unrecognized headings,
    # comments and fenced notes are personal Markdown outside this view.
    visible, slots = {}, {}
    tier = "profile"
    block = None
    for index, raw in enumerate(source.decode("utf-8").splitlines(), 1):
        line = raw.strip()
        heading = memory._HEADING.match(line)
        if heading:
            # The old parser sees headings even inside a quoted example.
            # Stay fail-closed until a real section starts again.
            tier = None
        if block:
            if ((block == "-->" and block in line)
                    or (line.startswith(block) and not line.strip(block[0]))):
                block = None
            continue
        if "<!--" in line:
            if "-->" not in line:
                block = "-->"
            continue
        if line.startswith(("\x60\x60\x60", "~~~")):
            block = line[:len(line) - len(line.lstrip(line[0]))]
            continue
        if heading:
            tier = memory._HEADING_TO_KEY.get(heading[1].strip())
            if tier is not None:
                slots[tier] = index
        elif line.lstrip("\ufeff").startswith("#"):
            # A title copied into the archive must not reopen the profile.
            if index != 1 or line.lstrip("\ufeff") != "# 主人的事":
                tier = None
        elif tier is not None and (match := memory._LINE.match(line)):
            if tier in _TIERS:
                visible[tier, (match[1] or "").strip(), match[2].strip()] = index
            if tier in slots:
                slots[tier] = index
    return visible, slots if not block else None


def _project(data, visible, excluded):
    cards, seen, truncated = [], set(), False
    for tier in _TIERS:
        count = 0
        for tag, text in reversed(data[tier]):
            if (tier, tag, text) not in visible or _hidden(tag, text) or excluded(text):
                continue
            if len(text) > _MAX_VISIBLE:
                truncated = True
                continue
            key = memory._forget_key(text)
            if not key or key in seen:
                continue
            if count >= _MAX_PER_TIER:
                truncated = True
                break
            cards.append((tier, tag, text))
            seen.add(key)
            count += 1
    return cards, truncated


def _cards(role_id):
    with bind_role(role_id):
        source, data, excluded = _snapshot(facts_path())
    visible, _ = _layout(source)
    rows, truncated = _project(data, visible, excluded)
    return {"role_id": role_id, "truncated": truncated,
            "cards": [{"tier": tier, "text": text} for tier, _, text in rows]}


def _splice(source, position, tier, *, row="", move_from=None):
    # save_sections reconstructs the whole document from recognized bullets.
    # Splice just this one fact so personal headings, notes, old tags and line
    # endings survive. Keep an old flat document readable as profile memory.
    body = source.decode("utf-8")
    lines = body.splitlines(keepends=True)
    newline = "\r\n" if "\r\n" in body else "\n"
    def continuation(index):
        return index < len(lines) and lines[index].strip() and not lines[index].startswith(("-", "#"))

    if move_from is not None:
        # Move the exact original line. Leave ambiguous multi-line notes in
        # place, including a list item with an indented continuation.
        if not lines[move_from - 1].startswith("-") or continuation(move_from):
            raise _Conflict
        row = lines.pop(move_from - 1)
        if position is not None and position >= move_from:
            position -= 1
    # A new section is safer than splitting a handwritten paragraph.
    if position is None or continuation(position):
        if lines and not lines[-1].endswith(("\n", "\r")):
            lines.append(newline)
        if lines:
            lines.append(newline)
        lines.extend((dict(memory.SECTIONS)[tier], newline))
        position = len(lines)
    elif not lines[position - 1].endswith(("\n", "\r")):
        lines.insert(position, newline)
        position += 1
    lines.insert(position, row if row.endswith(("\n", "\r")) else row + newline)
    return "".join(lines).encode("utf-8")


class _Changed(Exception):
    pass


class _Invalid(Exception):
    pass


class _Conflict(Exception):
    pass


def _archive(card, source, visible, slots, data, excluded):
    # Never use archive_matching: that tool takes a keyword, not a card.
    # Re-create the exact current GET view under the lock, including its cap.
    rows, _ = _project(data, visible, excluded)
    target = next((row for row in rows if row[0] == card.tier and row[2] == card.text), None)
    if not target:
        raise _Conflict
    # The existing archive also suppresses matching old transcript excerpts.
    # Reject short phrases that wouldn't be protected, duplicates and any
    # match that could hide another fact, even one outside the displayed set.
    protection = memory._ArchiveFilter({"archive": [target[1:]]})
    if not protection.excludes(card.text) or sum(
        protection.excludes(text) for tier in _TIERS for _, text in data[tier]
    ) != 1:
        raise _Conflict
    updated = _splice(source, slots.get("archive"), "archive", move_from=visible[target])
    after, positions = _layout(updated)
    if not positions or "archive" not in positions or after.keys() != visible.keys() - {target}:
        raise _Conflict
    return updated


def _check(cache, studio, role_id):
    if (cache.studio is not studio or studio.active != role_id
            or cache.character_config.conf_uid != role_id):
        raise _Changed


def _replace(path, source, updated, cache, studio, role_id):
    # A text-mode Windows write would double the carriage returns already
    # present in the user's document. Preserve all existing bytes exactly.
    if len(updated) > _MAX_FILE:
        raise OSError
    temp = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".jkm-", delete=False) as stream:
            temp = Path(stream.name)
            stream.write(updated)
            stream.flush()
            os.fsync(stream.fileno())
        if _raw(path) != source:
            raise OSError
        _check(cache, studio, role_id)
        os.replace(temp, path)
        memory._cached_sections.cache_clear()
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def _save(cache, studio, card):
    with bind_role(card.role_id):
        path = facts_path()
        with write_lock(path):
            _check(cache, studio, card.role_id)
            source, data, excluded = _snapshot(path)
            visible, slots = _layout(source)
            if slots is None:
                raise OSError
            if isinstance(card, _ArchiveCard):
                result = _archive(card, source, visible, slots, data, excluded)
                _replace(path, source, result, cache, studio, card.role_id)
                return {"role_id": card.role_id, "archived": True, "tier": card.tier}
            fact = card.text.strip()
            key = memory._forget_key(fact)
            if excluded(fact):
                raise _Invalid
            # The tool may promote a duplicate to core. An Add button must
            # never move another entry, even if the user picked a new tier.
            for tier in _TIERS:
                for tag, row in data[tier]:
                    if memory._forget_key(row) == key:
                        if _hidden(tag, row) or (tier, tag, row) not in visible:
                            raise _Invalid
                        return {"role_id": card.role_id, "added": False, "tier": tier}

            added, _ = memory._insert(data, fact, card.tier)
            if not added:
                raise _Invalid
            stamp, value = data[card.tier][-1]
            # Only initialize an empty document with the canonical four tiers.
            if source:
                result = _splice(source, slots.get(card.tier), card.tier, row=f"- [{stamp}] {value}")
                _replace(path, source, result, cache, studio, card.role_id)
            else:
                if _raw(path):
                    raise OSError
                _check(cache, studio, card.role_id)
                memory.save_sections(data)
            return {"role_id": card.role_id, "added": True, "tier": card.tier}


def _unique(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError
    return data


async def _payload(request, model):
    if request.headers.get("content-type", "").split(";", 1)[0].strip().lower() != "application/json":
        raise ValueError
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > 8192:
            raise ValueError
        raw.extend(chunk)
    card = model.model_validate(json.loads(raw.decode("utf-8"), object_pairs_hook=_unique))
    if _hidden("", card.text) or not memory._norm(card.text):
        raise ValueError
    if model is _Card and card.text.strip().startswith(("-", "#", "~~~", "\x60\x60\x60")):
        raise ValueError
    return card


def _reply(data, status=200):
    return JSONResponse(data, status_code=status, headers={"Cache-Control": "private, no-store"})


def memory_card_routes(cache):
    router = APIRouter(prefix="/api/jkm/memory", tags=["memory"])

    async def commit(studio, card):
        # Role activation uses this same lock. Keep it until the worker has
        # finished, even when the renderer closes the panel during the write.
        async with studio.lock:
            _check(cache, studio, card.role_id)
            return await asyncio.to_thread(_save, cache, studio, card)

    async def handle(request, model):
        studio = getattr(cache, "studio", None)
        if studio is None or not any(m.cls is DesktopSession for m in request.app.user_middleware):
            return _reply({"detail": "desktop_only"}, 403)
        # Never include a rejected form, an archive clue or a filename in
        # validation failures. The client localizes status codes only.
        try:
            if request.method == "POST":
                if request.query_params:
                    raise ValueError
                card = await _payload(request, model)
                role_id = validate_role(card.role_id)
            else:
                if len(request.query_params.multi_items()) != 1:
                    raise ValueError
                role_id = validate_role(request.query_params.get("role_id"))
        except (ValueError, RecursionError):
            return _reply({"detail": "invalid_card"}, 400)
        try:
            _check(cache, studio, role_id)
            if request.method == "POST":
                result = await asyncio.shield(commit(studio, card))
            else:
                result = await asyncio.to_thread(_cards, role_id)
            _check(cache, studio, role_id)
            return _reply(result)
        except _Changed:
            return _reply({"detail": "role_changed"}, 409)
        except _Conflict:
            return _reply({"detail": "card_conflict"}, 409)
        except _Invalid:
            return _reply({"detail": "invalid_card"}, 400)
        except Exception:
            return _reply({"detail": "unavailable"}, 503)

    @router.get("/cards")
    @router.post("/cards")
    async def cards(request: Request):
        return await handle(request, _Card)

    @router.post("/cards/archive")
    async def archive(request: Request):
        return await handle(request, _ArchiveCard)

    return router
