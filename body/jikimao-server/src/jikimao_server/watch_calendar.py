"""Bounded read-only calendar over this role's selected viewing excerpts."""
from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass, field, replace
from datetime import date, datetime, time, timedelta
import heapq
import json
import math
import re
import sqlite3

from loguru import logger

from . import watch_archive as archive, watch_continuity, watch_portraits
from .companion_time import day_bounds, local_date
from .memory_scope import memory_dir

READ_LIMIT = 384
TEXT_LIMIT = 32768
LEGACY_BYTES = 192 * 1024
_NEIGHBORS = 48
_STAMP = re.compile(r"^\[(\d{2}):(\d{2})\]\s*")
_PREVIEW = re.compile(r"次回予告|预告|下一[集话話]|后续剧透|ネタバレ|弹幕|网评|网友|评论区|网上说|外部资料")


def clock(now=None, tz=None):
    if isinstance(now, datetime):
        tz = tz or now.tzinfo
        if not now.tzinfo:
            now = now.replace(tzinfo=tz)
        now = now.timestamp()
    return (float(now) if now is not None else datetime.now(tz).timestamp()), tz


def _safe(text):
    from .jikimao_anime_memory import private_screen
    return (isinstance(text, str) and 0 < len(text) <= 480 and bool(text.strip())
            and not watch_continuity.unsafe(text) and not private_screen(text) and not _PREVIEW.search(text)
            and not watch_portraits._UNSAFE.search(watch_continuity.compact(text)))


@dataclass(frozen=True)
class Line:
    kind: str
    number: int
    text: str
    at: float | None
    actor: str = ""
    alias: str = ""
    alias_id: int | None = None
    bet: bool = False
    settles: tuple[str, int] | None = None


@dataclass(frozen=True)
class Segment:
    sid: str
    run: str
    title: str
    episode: int | None
    started: float
    ended: float | None
    source: str
    day_only: bool
    lines: tuple[Line, ...]
    # The effective half-open extent may include a final timed line exactly
    # at the recorded end. A missing end never implies a full day of viewing.
    until: float

    @property
    def key(self):
        return archive._season_keys(archive.title_key(self.title))[0]

    def within(self, start, end, *, partial=False):
        if self.started >= end or self.until <= start or (partial and self.day_only):
            return None
        entire = self.started >= start and self.until <= end
        # Never spread an untimed quote across both sides of a midnight cut.
        lines = tuple(line for line in self.lines if (
            entire if line.at is None else start <= line.at < end))
        owner_ids = {line.number for line in lines if line.kind == "owner"}
        visible = tuple(replace(line, alias="") if line.alias and line.alias_id not in owner_ids
                        else line for line in lines)
        return replace(self, lines=visible)


@dataclass
class Page:
    rows: list[Segment] = field(default_factory=list)
    truncated: bool = False
    available: bool = True
    older: date | None = None
    newer: date | None = None


def _legacy_stamp(start, text, tz):
    """Only recover an old [HH:MM] observation with a plausible local clock."""
    m = _STAMP.match(text)
    if not m:
        return None
    hour, minute = map(int, m.groups())
    if hour > 23 or minute > 59:
        return None
    d = local_date(start, tz=tz)
    for day in (d, d + timedelta(days=1)):
        stamp = datetime.combine(day, time(hour, minute), tzinfo=tz).timestamp()
        if start - 60 < stamp <= start + 12 * 3600:
            return max(start, stamp)
    return None


def _stamp(item, start, tz, *, scene=False):
    if "at" in item:
        at = item.get("at")
        if type(at) in (int, float) and start <= at <= start + archive.MAX_SEGMENT_SECONDS:
            return at
        raise ValueError("Invalid excerpt timestamp")
    return _legacy_stamp(start, item.get("text", ""), tz) if scene else None


def _lines(details, start, tz):
    scenes = {}
    for item in details.get("scenes", ())[:6]:
        text, number = item.get("text"), item["id"]
        if number > 0 and _safe(text) and not item.get("speaker"):
            line = _STAMP.sub("", text).strip()
            if line and not watch_portraits.unreliable(line):
                scenes[number] = Line("scenes", number, line, _stamp(item, start, tz, scene=True))
    # Only carry names and owner nicknames revalidated against the original
    # speaker and observation. A portrait may reference another selected shot.
    portraits = {item["id"]: item for item in details.get("portraits", ())[:3]}
    for actor in watch_portraits._stored(details):
        num = actor["id"]
        if not _safe(actor["evidence"]):
            continue
        if num not in scenes:
            raw = portraits.get(num, {})
            stamp = _stamp(raw, start, tz) or _legacy_stamp(start, actor["evidence"], tz)
            scenes[num] = Line("scenes", num, _STAMP.sub("", actor["evidence"]), stamp)
        scenes[num] = replace(scenes[num], actor=actor["name"], alias=actor.get("nickname", ""),
                              alias_id=actor.get("user_id"))
    yield from sorted(scenes.values(), key=lambda value: value.number)

    bets = {item["id"] for item in details.get("bets", ())[:4]}
    # The archive filter has already verified that the source bet is visible.
    settled = {item["id"]: item for item in details.get("settlements", ())[:4]
               if item.get("speaker") == "user" and _safe(item.get("text"))
               and archive._CONFIRMED.search(item["text"]) and not archive._UNCERTAIN.search(item["text"])}
    shown = set()
    for kind, speaker in (("owner", "user"), ("assistant", "assistant")):
        items = archive._items(details, speaker)[:8]
        if speaker == "user":
            items.extend(settled.values())
        for item in items:
            n, text = item["id"], item.get("text")
            if n <= 0 or item.get("speaker") != speaker or n in shown or not _safe(text):
                continue
            shown.add(n)
            event = settled.get(n)
            ref = None
            if speaker == "user" and event and event["text"] == text:
                ref = event["session"], event["bet"]
            yield Line(kind, n, text.strip(), _stamp(item, start, tz), bet=n in bets, settles=ref)


def _decode(row, excluded, read, tz):
    sid, started, stored_day, title, episode, raw = row
    if (not isinstance(sid, str) or not isinstance(title, str) or len(title) > 80
            or not isinstance(raw, str) or len(raw) > TEXT_LIMIT
            or type(started) not in (float, int) or not math.isfinite(started)
            or excluded(title) or (title and (not _safe(title) or "/" in title))):
        return None
    if type(episode) is not int or not 0 < episode < 10000:
        episode = None
    data = json.loads(raw)
    if not isinstance(data, dict):
        return None
    meta = data.get("_viewing", {})
    if not isinstance(meta, dict):
        meta = {}
    day_only = meta.get("dayOnly") is True
    # Old hand-dated imports sometimes have their insertion time in started.
    # A date-only source never supplies an evening, duration or exact order.
    if isinstance(stored_day, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", stored_day):
        day = date.fromisoformat(stored_day)
        if day_only or (not meta and day != date.fromtimestamp(started)):
            started = day_bounds(day, tz=tz)[0]
            day_only = True
    ended = meta.get("end")
    if (day_only or type(ended) not in (int, float)
            or not started <= ended <= started + archive.MAX_SEGMENT_SECONDS):
        ended = None
    details = read(data)
    if not day_only and title:
        from .watch_moments import supplement
        details = supplement(details, data, sid=sid, title=title, started=started,
                             episode=episode, raw=raw, excluded=excluded, tz=tz)
    lines = tuple(_lines(details, started, tz))
    if not lines and (not title or (not any(details.values()) and any(
            data.get(key) for key in ("scenes", "user", "assistant", "portraits", "bets")))):
        return None
    last = max([started, *(line.at for line in lines if line.at is not None)])
    until = max(ended or started, last + .001)
    run = meta.get("watch")
    if not isinstance(run, str) or not re.fullmatch(r"[a-f0-9]{32}", run):
        run = sid
    return Segment(sid, run, title, episode, started, ended, "short" if meta.get("short") is True else "archive",
                   day_only, lines, until)


def _diary(excluded, tz, page):
    """Read a bounded tail of the original markdown without rewriting it."""
    from . import jikimao_anime_memory as anime

    path = anime._file("JIKIMAO_ANIME_MEMORY_FILE", "一起看过的番.md")
    if not path.is_file() or path.is_symlink():
        return
    with path.open("rb") as stream:
        offset = max(0, stream.seek(0, 2) - LEGACY_BYTES)
        stream.seek(offset)
        chunks = stream.read(LEGACY_BYTES).splitlines()
    if offset or len(chunks) > 512:
        page.truncated = True
    for n, chunk in enumerate(reversed(chunks[1 if offset else 0:][-512:])):
        if len(chunk) > 2048:
            continue
        try:
            text = chunk.decode("utf-8-sig")
            m = anime._LINE_RE.fullmatch(text)
            if not m or not m[1] or excluded(text) or not _safe(m[2]) or archive._several_titles(m[2]):
                continue
            day = date.fromisoformat(archive._date(m[1]))
            started = day_bounds(day, tz=tz)[0]
            title_match = archive._TITLE.search(m[2])
            title = title_match[0][1:-1] if title_match else ""
            if title and (not watch_portraits.series_key(title) or excluded(title)):
                continue
            if title and (key := archive._named_key(m[2])) != archive.title_key(title):
                title = key or ""
            episodes = archive._episodes(m[2])
            episode = episodes[0] if len(episodes) == 1 and episodes[0] > 0 else None
            sid = f"diary-{n}"
            yield Segment(sid, sid, title, episode, started, None, "legacy", True,
                          (Line("scenes", 1, m[2][:240], None),), started + .001)
        except (ValueError, UnicodeError, OverflowError, OSError):
            continue


def _fetch(db, lower, upper, *, key="", ascending=False, limit=READ_LIMIT, before_episode=None,
           overlap=False):
    args = [upper]
    sql = """SELECT rowid,id,started,day,substr(title,1,81),episode,substr(excerpts,1,32769)
             FROM sessions WHERE started < ?"""
    if lower is not None:
        sql += " AND started >= ?"
        args.append(lower)
    if overlap:
        # Old clock-only observations can reach at most 12 h past the start.
        # Do not spend the in-window limit on unrelated earlier showings.
        sql += """ AND CASE WHEN json_valid(substr(excerpts,1,32769)) THEN
                      COALESCE(json_extract(substr(excerpts,1,32769), '$._viewing.end') >= ?, started >= ?)
                      ELSE 0 END"""
        args.extend([upper, upper - 12*3600])
    if before_episode is not None:
        sql += " AND episode > 0 AND episode < ?"
        args.append(before_episode)
    if key:
        sql += " AND title_key=?"
    order = "ASC" if ascending else "DESC"
    sql += f" ORDER BY started {order}, rowid {order} LIMIT ?"
    if key:
        # IN over several spelling variants forces SQLite to sort all episodes.
        # Merge individually indexed cursors lazily instead.
        streams = [db.execute(sql, [*args, alias, limit+1]) for alias in archive._season_keys(key)]
        rows = heapq.merge(*streams, key=lambda row: (row[2], row[0]), reverse=not ascending)
    else:
        rows = db.execute(sql, [*args, limit+1])
    return (row[1:] for row in rows)


def read_page(start, end, *, now, tz=None, key="", before_episode=None, partial=False,
              limit=READ_LIMIT, neighbors=False, diary=True):
    """One role snapshot. Bound candidate rows, bytes, linked bets and SQLite work."""
    from .jikimao_memory import exclusion_filter

    page = Page()
    ceiling = min(end, now + .001)
    seen = set()

    def add(row):
        if not row or row.sid in seen or row.started > now or (key and row.key not in archive._season_keys(key)):
            return
        seen.add(row.sid)
        if neighbors and row.started < start:
            stamp = min(start, row.until, now + .001) - .001
            d = local_date(stamp, tz=tz)
            page.older = d if not page.older else max(page.older, d)
        if neighbors and end <= now and row.until > end:
            d = local_date(max(end, row.started), tz=tz)
            page.newer = d if not page.newer else min(page.newer, d)
        if ceiling > start and (active := row.within(start, ceiling, partial=partial)):
            page.rows.append(active)

    try:
        path = (memory_dir() / "watch.sqlite3").absolute()
        if path.is_symlink():
            return Page(available=False)
        if path.is_file():
            with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=.06)) as db:
                ops = iter(range(250))
                db.set_progress_handler(lambda: next(ops, None) is None, 1000)
                db.execute("PRAGMA query_only=ON")
                db.execute("BEGIN")
                excluded, read = archive._read_filter(db, link_budget=32)

                def collect(cursor, count, *, mark=False):
                    for i, raw in enumerate(cursor):
                        if i >= count:
                            if mark:
                                page.truncated = True
                            break
                        if raw[0] in seen:
                            continue
                        try:
                            add(_decode(raw, excluded, read, tz))
                        except (ValueError, KeyError, OverflowError, OSError, TypeError, RecursionError):
                            continue

                low = None if start == -math.inf else start - archive.MAX_SEGMENT_SECONDS
                if start < ceiling:
                    collect(_fetch(db, start if low is not None else None, ceiling, key=key,
                                   limit=limit, before_episode=before_episode), limit, mark=True)
                    if low is not None:
                        collect(_fetch(db, low, start, key=key, limit=_NEIGHBORS, overlap=True,
                                       before_episode=before_episode), _NEIGHBORS, mark=True)
                    # Old imports could carry a manual date and a later insert
                    # timestamp. Never scan a pre-index database for this repair.
                    if low is not None and db.execute(
                            "SELECT 1 FROM sqlite_master WHERE type='index' AND name='by_day'").fetchone():
                        first = local_date(start, tz=tz).isoformat()
                        last = local_date(ceiling - .001, tz=tz).isoformat()
                        collect(db.execute("""SELECT id,started,day,substr(title,1,81),episode,substr(excerpts,1,32769)
                            FROM sessions INDEXED BY by_day WHERE day BETWEEN ? AND ?
                            AND (started < ? OR started >= ?) AND started <= ?
                            ORDER BY day DESC LIMIT 33""",
                            (first, last, low, ceiling, now)), 32, mark=True)
                    elif low is not None and ceiling <= now:
                        # A database predating by_day can still recover recent
                        # backdated imports via by_time or by_title, read only.
                        collect(_fetch(db, ceiling, now + .001, key=key,
                                       before_episode=before_episode, limit=32), 32)
                if neighbors:
                    collect(_fetch(db, None, min(start, now + .001), limit=_NEIGHBORS), _NEIGHBORS)
                    if end <= now:
                        collect(_fetch(db, end, now + .001, ascending=True, limit=_NEIGHBORS), _NEIGHBORS)
        else:
            excluded = exclusion_filter()
        if diary and before_episode is None:
            for legacy in _diary(excluded, tz, page):
                add(legacy)
    except (OSError, sqlite3.Error, UnicodeError, ValueError, OverflowError) as exc:
        logger.debug("追番日历暂时不可用 ({})", type(exc).__name__)
        return Page(available=False)
    page.rows.sort(key=lambda row: row.started, reverse=True)
    if len(page.rows) > limit:
        page.rows = page.rows[:limit]
        page.truncated = True
    return page


def _display(row, low, high, tz, now):
    def hm(stamp):
        return datetime.fromtimestamp(stamp, tz).strftime("%H:%M")

    earlier = row.started < low
    later = row.until > high and high <= now
    return {
        "title": row.title, "episode": row.episode, "source": row.source,
        "start": None if earlier or row.day_only else hm(row.started),
        "end": hm(row.ended) if row.ended and row.ended <= now and not later else None,
        "continuesFromPrevious": earlier, "continuesNext": later,
        **{k: list(dict.fromkeys(line.text for line in row.lines if line.kind == k))[:4]
           for k in ("scenes", "owner", "assistant")},
    }


def _date_input(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise ValueError("Expected YYYY-MM-DD")
    day = date.fromisoformat(value)
    if not 1971 <= day.year <= 9998:
        raise ValueError("Date out of range")
    return day


def browse_watch_days(start_day: str, end_day: str, *, limit=80, now=None, tz=None) -> dict:
    """Inclusive local dates. Only filtered public fields leave this function."""
    first, last = _date_input(start_day), _date_input(end_day)
    if not 0 <= (last - first).days < 93 or type(limit) is not int or not 1 <= limit <= 200:
        raise ValueError("Invalid watch calendar range or size")
    now, tz = clock(now, tz)
    lo, hi = day_bounds(first, tz=tz)[0], day_bounds(last, tz=tz)[1]
    page = read_page(lo, hi, now=now, tz=tz, neighbors=True)
    result = {
        "startDay": start_day, "endDay": end_day, "available": page.available,
        "truncated": page.truncated, "days": [],
        "olderDay": page.older.isoformat() if page.older else None,
        "newerDay": page.newer.isoformat() if page.newer else None,
    }
    buckets = {}
    for row in page.rows:
        day = max(first, local_date(row.started, tz=tz))
        while day <= last:
            low, high = day_bounds(day, tz=tz)
            if low >= row.until or low > now:
                break
            item = row.within(low, min(now + .001, high))
            if item:
                buckets.setdefault(day, []).append(_display(item, low, high, tz, now))
            day += timedelta(days=1)
    for day in sorted(buckets, reverse=True):
        items = buckets[day]
        if not limit:
            result["truncated"] = True
            break
        if len(items) > limit:
            result["truncated"] = True
        result["days"].append({"day": day.isoformat(), "count": len(items), "items": items[:limit]})
        limit -= min(limit, len(items))
    return result
