"""Preserve a few observed decisions alongside the model's favourite scenes.

New sessions store extra source IDs and verbatim observations in excerpts. Old
archives are read once on role initialisation. Their derived selections stay
in memory only, and are matched against the exact same session on each read.
"""
from collections import Counter, OrderedDict
from contextlib import closing
from hashlib import sha256
import json
import re
import sqlite3
import threading
import time

from .memory_scope import current_role, memory_dir
from . import watch_continuity, watch_portraits, watch_timing
from .script_fold import fold

_STAMP = re.compile(r"^\[(?:[01]\d|2[0-3]):[0-5]\d\]\s+")
_MOMENT = re.compile(
    r"害怕|恐惧|勇敢|真诚|后悔|羞愧|放下|内心|恍然|崩溃|担心|释怀|原谅|真心|信任|信赖|鼓起勇气|决心|难过|放下|愧疚|后悔|内疚|不再|站出来|保护|坦白|"
    r"和解|辩解|独自|帮忙|承诺|相信|留下|遗憾|犹豫|下定决心|释然|不愿|努力|"
    r"悔し|勇気|怖が|信じ|認め|本音|諦め|守る|守っ|立ち向か")
_MAX_EXTRA = 3
_MAX_OLD = 32
_prior = OrderedDict()
_guard = threading.Lock()


def importance(text):
    normalized = fold(_STAMP.sub("", text))
    return watch_continuity._score(normalized) + 5 * bool(_MOMENT.search(normalized))


def _select(notes, scenes, excluded):
    from .watch_calendar import _safe
    from .jikimao_anime_memory import _NON_STORY
    if not isinstance(notes, (list, tuple)) or not 4 <= len(notes) <= 4096:
        return []
    if not isinstance(scenes, list) or not 1 <= len(scenes) <= 3:
        return []
    used, known = set(), []
    for scene in scenes:
        num = scene.get("id") if isinstance(scene, dict) else None
        if type(num) is not int or not 1 <= num <= len(notes):
            return []
        line = notes[num - 1]
        if (not isinstance(line, str) or scene.get("text") != line or not _safe(line)
                or excluded(line)):
            return []
        used.add(num)
        known.append(watch_timing.topic(_STAMP.sub("", line)))
    ranked = []
    stride = max(1, (len(notes) + 319) // 320)
    for i in range(0, len(notes), stride):
        line = notes[i]
        if (i + 1 in used or not isinstance(line, str) or not _STAMP.match(line)
                or not 12 <= len(line) <= 160 or not _safe(line)
                or watch_portraits.unreliable(line) or _NON_STORY.search(line) or excluded(line)):
            continue
        score = importance(line)
        if score < 1:
            continue
        text = watch_timing.topic(_STAMP.sub("", line))
        if text:
            ranked.append((score, i+1, text))
    chosen = []
    # Prefer different parts of the story over repetitions of the same line.
    while ranked and len(chosen) < _MAX_EXTRA:
        previous = [*used, *(n for _, n in chosen)]
        def priority(item):
            distance = min(abs(item[1] - old) for old in previous)
            return (item[0] + min(3, 14*distance/len(notes)), distance, item[1])
        best = max(ranked, key=priority)
        ranked.remove(best)
        _, num, text = best
        if not any(watch_timing.similar(text, old) for old in known):
            chosen.append((text, num))
            known.append(text)
    return [{"id": n, "text": notes[n-1]} for n in sorted(n for _, n in chosen)]


def attach(details, notes, title, excluded):
    """A failure to derive extra scenes must never prevent the main archive write."""
    if not isinstance(details, dict) or not title:
        return details
    try:
        from .watch_calendar import _safe
        if not _safe(title) or excluded(title) or not watch_portraits.series_key(title):
            return details
        extra = _select(notes, details.get("scenes"), excluded)
        if extra and len(json.dumps(details, ensure_ascii=False)) < 14500:
            return {**details, "moments": extra}
    except (TypeError, ValueError, OSError, RecursionError):
        pass
    return details


def _scope():
    return current_role(), str(memory_dir().absolute())


def _fingerprint(sid, title, started, episode, raw):
    return sid, title, started, episode, sha256(raw.encode("utf-8")).digest()


def prepare_old():
    """Read a small recent tail in a worker, independent of the network and the chat path."""
    from .jikimao_memory import exclusion_filter
    try:
        scope = _scope()
        with _guard:
            _prior.pop(scope, None)
        path = (memory_dir() / "watch.sqlite3").absolute()
        if not path.is_file() or path.is_symlink():
            return 0
        seen, budget = {}, 0
        excluded = exclusion_filter()
        now = time.time()
        # Resolve lazy imports before starting the SQLite read budget.
        from . import watch_calendar, jikimao_anime_memory  # noqa: F401
        until = time.monotonic() + .18
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=.04)) as db:
            db.set_progress_handler(lambda: time.monotonic() > until, 1000)
            rows = db.execute(
                "SELECT id,title,started,episode,excerpts,notes FROM sessions WHERE started>0 AND started<=? "
                "AND length(excerpts)<=16384 AND instr(excerpts, '\"_viewing\"')=0 "
                "AND instr(excerpts, '\"moments\"')=0 AND length(notes)<=65536 ORDER BY started DESC LIMIT ?",
                (now, _MAX_OLD))
            for sid, title, started, episode, raw, observations in rows:
                if time.monotonic() > until or budget >= 512 * 1024:
                    break
                if (not isinstance(sid, str) or not isinstance(title, str) or not isinstance(raw, str)
                        or not isinstance(observations, str) or len(sid) > 64):
                    continue
                budget += len(raw) + len(observations)
                try:
                    data = json.loads(raw)
                    if not isinstance(data, dict) or "moments" in data or "_viewing" in data:
                        continue
                    enriched = attach(data, json.loads(observations), title, excluded)
                    if enriched.get("moments"):
                        seen[_fingerprint(sid, title, started, episode, raw)] = enriched["moments"]
                except (ValueError, RecursionError, UnicodeError):
                    continue
        if seen:
            with _guard:
                _prior[scope] = seen
                while len(_prior) > 4:
                    _prior.popitem(last=False)
        return len(seen)
    except (OSError, sqlite3.Error, TypeError, ValueError, RecursionError):
        return 0


def supplement(details, data, *, sid, title, started, episode, raw, excluded, tz=None):
    """Reapply the live exclusion policy. Never bring back a filtered selection."""
    extra = data.get("moments")
    if extra is None and "_viewing" not in data:
        with _guard:
            old = _prior.get(_scope())
        if old:
            extra = old.get(_fingerprint(sid, title, started, episode, raw))
    if not isinstance(extra, list) or len(extra) > _MAX_EXTRA:
        return details
    scenes = details.get("scenes")
    if not scenes or len(scenes) != len(data.get("scenes", ())):
        return details
    from .jikimao_anime_memory import _NON_STORY
    from .watch_calendar import _safe, _stamp
    ids = Counter(s["id"] for s in extra if isinstance(s, dict) and type(s.get("id")) is int)
    kept = []
    for s in extra:
        if not isinstance(s, dict) or type(s.get("id")) is not int:
            continue
        line, num = s.get("text"), s["id"]
        if not (1 <= num <= 4096 and ids[num] == 1 and not s.get("speaker")
                and isinstance(line, str) and 12 <= len(line) <= 160 and _STAMP.match(line)
                and _safe(line) and not _NON_STORY.search(line) and not watch_portraits.unreliable(line)
                and not excluded(line) and all(num != old.get("id") for old in scenes)):
            continue
        try:
            at = _stamp(s, started, tz, scene=True)
        except (ValueError, OverflowError, OSError, TypeError):
            continue
        if at is None:
            continue
        meta = data.get("_viewing")
        if isinstance(meta, dict) and isinstance(meta.get("end"), (float, int)) and at > meta["end"]:
            continue
        kept.append({"id": num, "text": line, "at": at})
    return {**details, "scenes": [*scenes, *kept]} if kept else details
