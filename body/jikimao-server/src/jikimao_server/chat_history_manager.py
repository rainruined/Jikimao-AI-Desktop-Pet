"""Per-role conversation history with immutable legacy JSON and append-only inserts.

A session is imported from a legacy file only on its first mutation. The transaction
also masks the old filename, so deletion or renaming cannot make a stale copy live
again. Export is opt-in and never writes over an existing file.
"""
from contextlib import closing, contextmanager
from datetime import date, datetime
from functools import wraps
from itertools import islice
import json
import re
import sqlite3
from typing import Callable, Literal, Optional, TypedDict
import unicodedata
import uuid

from loguru import logger

from . import history_search
from .desktop_controls.policy import _SECRET
from .memory_scope import history_dir


class HistoryMessage(TypedDict):
    role: Literal["human", "ai", "system"]
    timestamp: str
    content: str
    name: Optional[str]
    avatar: Optional[str]


_SCHEMA = (
    "CREATE TABLE owner (role TEXT PRIMARY KEY) WITHOUT ROWID",
    "CREATE TABLE sessions (sid INTEGER PRIMARY KEY, uid TEXT NOT NULL UNIQUE, meta TEXT NOT NULL)",
    "CREATE TABLE hidden (uid TEXT PRIMARY KEY) WITHOUT ROWID",
    """CREATE TABLE messages (
        mid INTEGER PRIMARY KEY AUTOINCREMENT,
        sid INTEGER NOT NULL REFERENCES sessions(sid) ON DELETE CASCADE,
        stamp TEXT, role TEXT NOT NULL, body TEXT, attrs TEXT, folded TEXT
    )""",
    "CREATE INDEX by_session ON messages(sid, mid)",
    "CREATE INDEX by_time ON messages(stamp)",
)
_INSERT = "INSERT INTO messages(sid,stamp,role,body,attrs,folded) VALUES (?,?,?,?,?,?)"
_ROLES = ("human", "ai", "system")
_RESERVED = re.compile(r"(?:CON|NUL|PRN|AUX|COM[1-9]|LPT[1-9])(?:\.|$)", re.I)


class _InvalidHistory(Exception):
    pass


class HistoryUnavailable(RuntimeError):
    """The daily checkpoint must not advance past an unreadable database."""


def _safe(default):
    """On unreadable storage do not overwrite or fall back to stale JSON."""
    def wrap(func):
        @wraps(func)
        def guarded(*args, **kwargs):
            try:
                return func(*args, **kwargs)
            except (OSError, sqlite3.Error, _InvalidHistory, UnicodeError, json.JSONDecodeError) as exc:
                logger.warning("History {} failed ({})", func.__name__, type(exc).__name__)
                if default is None:
                    raise HistoryUnavailable("Conversation history unavailable") from None
                return default()
        return guarded
    return wrap


def _validate_uid(uid):
    if (not isinstance(uid, str) or not uid or len(uid) > 250
            or uid != uid.strip() or uid.endswith(".")
            or _RESERVED.match(uid) or re.search(r'[\x00-\x1f<>:"/\\|?*]', uid)):
        raise ValueError("Invalid history component")


def _directory(role):
    folder = history_dir(role)
    if folder.exists():
        actual = folder.resolve()
        if actual.name != role or actual.parent != folder.parent.resolve():
            raise _InvalidHistory("Invalid role directory")
    return folder


@contextmanager
def _database(role, *, write=False, timeout=3):
    directory = _directory(role)
    path = directory / "history.sqlite3"
    if path.is_symlink():
        raise _InvalidHistory("Invalid history database")
    if not write and not path.exists():
        yield None, directory
        return
    if write:
        directory.mkdir(exist_ok=True, parents=True)
    target = path if write else path.absolute().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(target, uri=not write, isolation_level=None, timeout=timeout)) as db:
        db.row_factory = sqlite3.Row
        if write:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("PRAGMA synchronous=FULL")
        with db:
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version == 0 and write:
                if db.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone():
                    raise _InvalidHistory("Unexpected database")
                for statement in _SCHEMA:
                    db.execute(statement)
                db.execute("INSERT INTO owner VALUES (?)", (role,))
                history_search.initialize(db)
                # A malformed first legacy chat must not roll back the schema and
                # leave an unreadable, empty file hiding all the other JSON chats.
                db.commit()
                db.execute("BEGIN IMMEDIATE")
            elif version not in (1, 2) or not db.execute("SELECT 1 FROM owner WHERE role=?", (role,)).fetchone():
                raise _InvalidHistory("Unexpected history version or role")
            elif write and version == 2 and not history_search.AVAILABLE:
                # Another Python installation may lack FTS5. Never use stale
                # candidates once a write has occurred without index support.
                db.execute("PRAGMA user_version=1")
            yield db, directory


def _json(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _new_meta():
    return {"role": "metadata", "timestamp": datetime.now().isoformat(timespec="seconds")}


def _legacy(path):
    if path.is_symlink():
        raise _InvalidHistory("Legacy symlink refused")
    if not path.exists() or path.resolve().name != path.name:
        return None
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(data, list) or any(not isinstance(item, dict) for item in data):
        raise _InvalidHistory("Invalid legacy document")
    meta = data.pop(0) if data and data[0].get("role") == "metadata" else {}
    for msg in data:
        msg.pop("_mid", None)  # A legacy attribute cannot identify a SQLite row.
        if msg.get("role") not in _ROLES or not isinstance(msg.get("content"), str):
            raise _InvalidHistory("Invalid legacy message")
        if "timestamp" in msg and not isinstance(msg["timestamp"], str):
            raise _InvalidHistory("Invalid legacy timestamp")
    return meta, data


def _lookup(db, folder, uid):
    """Return (session id, metadata, legacy records) or None for a missing session."""
    if db is not None:
        row = db.execute("SELECT sid, meta FROM sessions WHERE uid=?", (uid,)).fetchone()
        if row:
            return row["sid"], json.loads(row["meta"]), None
        if db.execute("SELECT 1 FROM hidden WHERE uid=?", (uid,)).fetchone():
            return None
    old = _legacy(folder / (uid + ".json"))
    return (None, *old) if old else None


def _legacy_paths(db, folder):
    # Capture filenames in the same snapshot as the session rows. Parsing old
    # transcripts is deliberately outside the transaction so writers can commit.
    masked = ({r[0] for r in db.execute("SELECT uid FROM sessions UNION ALL SELECT uid FROM hidden")}
              if db is not None else set())
    return [path for path in sorted(folder.glob("*.json")) if path.stem not in masked]


def _read_legacy(paths):
    for path in paths:
        uid = path.stem
        try:
            _validate_uid(uid)
            old = _legacy(path)
        except (OSError, ValueError, _InvalidHistory) as exc:
            logger.warning("Skipping unreadable legacy chat ({})", type(exc).__name__)
            continue
        if old:
            yield uid, old[1]


def _fold(text):
    return unicodedata.normalize("NFKC", text).casefold()


_INVISIBLE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff]")
_SPOKEN_SPACE = re.compile(r"(?<=[一-鿿ぁ-ヿ가-힣]) (?=[一-鿿ぁ-ヿ가-힣])")
_MEMORY_SECRET = re.compile(
    r"私[钥鑰]|秘[钥鑰]|密[碼鑰]|驗證碼|一次性代碼|动态口令|動態口令|"
    r"パスワード|暗証番号|秘密鍵|비밀\s*번호|인증\s*(?:번호|코드)|암호|"
    r"(?<![a-z])(?:verification[ _-]?code|otp|passcode)(?![a-z])|"
    r"""(?:token|client[ _-]?secret|令牌|权杖|權杖|トークン|토큰)['"]?\s*(?:[:=]|是|为|為|\bis\b)"""
)


def contains_secret(text: str) -> bool:
    """Exclude credential-like text from model recall without rewriting the local transcript."""
    folded = " ".join(_INVISIBLE.sub("", _fold(text)).split())
    if " " in folded:
        folded = _SPOKEN_SPACE.sub("", folded)
    return bool(_SECRET.search(folded) or _MEMORY_SECRET.search(folded))


def _searchable(role, body):
    # NULL excludes system messages and blank turns from both recent/retrieval
    # windows. Empty string reuses the original column instead of duplicating it.
    if role not in ("human", "ai") or not body.strip():
        return None
    folded = _fold(body)
    return folded if folded != body else ""


def _values(sid, msg):
    body, role = msg["content"], msg["role"]
    attrs = {k: v for k, v in msg.items() if k not in {"timestamp", "role", "content"}}
    return (sid, msg.get("timestamp"), role, body, _json(attrs) if attrs else None, _searchable(role, body))


def _message(row, *, include_id=False):
    msg = json.loads(row["attrs"]) if row["attrs"] else {}
    if include_id:
        msg["_mid"] = row["mid"]
    msg.update(role=row["role"], content=row["body"])
    if row["stamp"] is not None:
        msg["timestamp"] = row["stamp"]
    return msg


def _insert_session(db, uid, meta):
    return db.execute("INSERT INTO sessions(uid,meta) VALUES (?,?)", (uid, _json(meta))).lastrowid


def _session_for_update(db, folder, uid, *, create=False):
    found = _lookup(db, folder, uid)
    if not found:
        if not create or db.execute("SELECT 1 FROM hidden WHERE uid=?", (uid,)).fetchone():
            return None
        return _insert_session(db, uid, _new_meta())
    sid, meta, records = found
    if sid is None:
        # Another writer cannot import the same file between the lookup and insert.
        sid = _insert_session(db, uid, meta)
        db.executemany(_INSERT, (_values(sid, item) for item in records))
        history_search.update_session(db, sid)
        db.execute("INSERT INTO hidden VALUES (?)", (uid,))
    return sid


@_safe(str)
def create_new_history(conf_uid: str) -> str:
    if not conf_uid:
        return ""
    uid = f"{datetime.now():%Y-%m-%d_%H-%M-%S}_{uuid.uuid4().hex}"
    with _database(conf_uid, write=True) as (db, folder):
        _insert_session(db, uid, _new_meta())
    return uid


@_safe(str)
def resume_history(conf_uid: str) -> str:
    """Join a role's latest conversation, including a concurrent first connection."""
    if not conf_uid:
        return ""
    histories = get_history_list(conf_uid)
    if histories:
        return histories[0]["uid"]
    # get_history_list deliberately omits empty conversations. Serialize the
    # first join so opening two windows before saying hello cannot fork one.
    with _database(conf_uid, write=True) as (db, folder):
        row = db.execute("SELECT uid FROM sessions ORDER BY sid DESC LIMIT 1").fetchone()
        if row:
            return row["uid"]
        uid = f"{datetime.now():%Y-%m-%d_%H-%M-%S}_{uuid.uuid4().hex}"
        _insert_session(db, uid, _new_meta())
    return uid


@_safe(lambda: None)
def store_message(conf_uid: str, history_uid: str, role: Literal["human", "ai", "system"],
                  content: str, name: str | None = None, avatar: str | None = None,
                  *, watch_clip: bool = False) -> int | None:
    """Return the immutable row id so delayed ASR can target this exact utterance."""
    if not conf_uid or not history_uid:
        return
    _validate_uid(history_uid)
    if role not in _ROLES or not isinstance(content, str):
        raise ValueError("Invalid message")
    item = {"role": role, "content": content, "timestamp": datetime.now().isoformat(timespec="seconds")}
    if name is not None:
        item["name"] = name
    if avatar is not None:
        item["avatar"] = avatar
    if watch_clip:
        # Keep the original searchable for explicit transcript requests. No
        # schema change or retroactive classification of the user's history.
        item["watch_clip"] = True
    with _database(conf_uid, write=True) as (db, folder):
        sid = _session_for_update(db, folder, history_uid, create=True)
        if sid is not None:
            values = _values(sid, item)
            mid = db.execute(_INSERT, values).lastrowid
            history_search.insert(db, mid, content, values[-1])
            return mid


@_safe(dict)
def get_metadata(conf_uid: str, history_uid: str) -> dict:
    if not conf_uid or not history_uid:
        return {}
    _validate_uid(history_uid)
    with _database(conf_uid) as (db, folder):
        found = _lookup(db, folder, history_uid)
        return found[1] if found else {}


@_safe(bool)
def update_metadate(conf_uid: str, history_uid: str, metadata: dict) -> bool:
    """Keep the original misspelled method name used by Hume AI."""
    if not conf_uid or not history_uid or not isinstance(metadata, dict):
        return False
    _validate_uid(history_uid)
    with _database(conf_uid, write=True) as (db, folder):
        sid = _session_for_update(db, folder, history_uid)
        if sid is None:
            return False
        meta = json.loads(db.execute("SELECT meta FROM sessions WHERE sid=?", (sid,)).fetchone()[0]) or _new_meta()
        meta.update(metadata, role="metadata")
        db.execute("UPDATE sessions SET meta=? WHERE sid=?", (_json(meta), sid))
        return True


def _entire_history(role, uid, with_metadata=False):
    if not role or not uid:
        return []
    _validate_uid(uid)
    with _database(role) as (db, folder):
        found = _lookup(db, folder, uid)
        if not found:
            return []
        sid, meta, records = found
        if sid is not None:
            records = [_message(row) for row in db.execute("SELECT * FROM messages WHERE sid=? ORDER BY mid", (sid,))]
        if with_metadata and meta:
            records.insert(0, meta)
        return records


@_safe(list)
def get_history(conf_uid: str, history_uid: str) -> list[HistoryMessage]:
    return _entire_history(conf_uid, history_uid)


def export_history_json(conf_uid: str, history_uid: str) -> str:
    """Return a consistent old-format snapshot. Never write or log its contents."""
    return json.dumps(_entire_history(conf_uid, history_uid, with_metadata=True), ensure_ascii=False, indent=2)


def _turn_sql(keep_user_boundaries):
    # An empty human turn still separates two speakers and their answers.
    return "(folded IS NOT NULL OR role='human')" if keep_user_boundaries else "folded IS NOT NULL"


def _turn_visible(msg, keep_user_boundaries):
    return msg["role"] in ("human", "ai") and (
        (keep_user_boundaries and msg["role"] == "human") or bool(msg["content"].strip())
    )


@_safe(list)
def get_recent_history(conf_uid: str, history_uid: str, limit=24, *,
                       before_id: int | None = None, include_ids: bool = False,
                       keep_user_boundaries: bool = False) -> list[HistoryMessage]:
    """Return human/ai turns, oldest first. Empty human turns are opt-in. Zero or None means all.

    SQLite supports a strict upper row-id bound and opt-in _mid values. Unmigrated
    JSON has no stable row ids, so both options are inert for those sessions.
    """
    if not conf_uid or not history_uid:
        return []
    if before_id is not None and (type(before_id) is not int or not 0 < before_id < 2**63):
        return []
    _validate_uid(history_uid)
    with _database(conf_uid) as (db, folder):
        found = _lookup(db, folder, history_uid)
        if not found:
            return []
        sid, _, records = found
        if sid is None:
            records = [m for m in records if _turn_visible(m, keep_user_boundaries)]
            return records[-limit:] if limit and limit > 0 else records
        sql = "SELECT * FROM messages WHERE sid=? AND " + _turn_sql(keep_user_boundaries)
        args = [sid]
        if before_id is not None:
            sql += " AND mid<?"
            args.append(before_id)
        args.append(limit if limit and limit > 0 else -1)
        rows = db.execute(sql + " ORDER BY mid DESC LIMIT ?", args)
        return [_message(row, include_id=include_ids) for row in rows][::-1]


@_safe(list)
def recent_interactions(conf_uid: str, *, ref=None):
    """Bounded cross-session read for local habits, keeping turn boundaries.

    No legacy scans or history migration on the response path. Keep the
    session ID out of message attributes where it could be overwritten.
    """
    if ref is not None and (not isinstance(ref, (list, tuple)) or len(ref) != 3
                            or ref[0] != conf_uid or not isinstance(ref[1], str)
                            or type(ref[2]) is not int or not 0 < ref[2] < 2**63):
        return []
    with _database(conf_uid, timeout=.05) as (db, _):
        if db is None:
            return []
        if ref is not None and _owner_session(db, *ref[1:]) is None:
            return []
        # Do not omit long or system turns. Empty placeholders prevent pairing
        # someone's question with the answer to a different question.
        rows = db.execute(
            "SELECT sid, stamp, role, CASE WHEN length(body)<=480 THEN body ELSE '' END AS body, attrs "
            "FROM messages WHERE mid<? ORDER BY mid DESC LIMIT 384",
            (ref[2] if ref is not None else 2**63 - 1,),
        )
        return [(row["sid"], _message(row)) for row in rows][::-1]


def _owner_entry(row):
    """Shared by the clock and dated evidence. Never pair an unknown speaker with the owner."""
    body = row.get("content")
    if row.get("role") != "human" or not isinstance(body, str) or not body.strip():
        return False
    for label in (row.get("name"), row.get("speaker")):
        if label is not None and (not isinstance(label, str) or _INVISIBLE.sub("", _fold(label)).strip()
                                  in {"别人", "別人", "访客", "訪客", "陌生人", "stranger", "guest"}):
            return False
    prefix = re.sub(r"\s+", "", _INVISIBLE.sub("", _fold(body.lstrip()[:64])))
    return not prefix.startswith(("(別人の声)", "(别人的声音)", "(别人声音)", "(別人的聲音)", "(別人聲音)", "(stranger)"))


def _owner_quote(row):
    return (_owner_entry(row) and 2 <= len(row["content"].strip()) <= 360
            and not contains_secret(row["content"]))


def _owner_session(db, history_uid, before_id):
    if db is None or type(before_id) is not int or not 0 < before_id < 2**63:
        return None
    row = db.execute(
        "SELECT m.* FROM messages m JOIN sessions s USING(sid) "
        "WHERE s.uid=? AND m.mid=? AND m.role='human' AND m.folded IS NOT NULL", (history_uid, before_id),
    ).fetchone()
    if row and _owner_entry(_message(row)):
        return row["sid"]
    return None


@_safe(list)
def recent_time_questions(conf_uid, history_uid, before_id, *, now, seconds, excluded):
    """At most three adjacent prompts before the current owner row. Stop at any gap."""
    from .companion_time import history_timestamp
    from .memory_scope import current_role

    if conf_uid != current_role() or not history_uid:
        return []
    result = []
    newest = now
    with _database(conf_uid, timeout=.05) as (db, _):
        sid = _owner_session(db, history_uid, before_id)
        if sid is None:
            return []
        rows = db.execute(
            "SELECT stamp,role,CASE WHEN length(body)<=384 THEN body ELSE NULL END AS body,attrs "
            "FROM messages WHERE sid=? AND mid<? AND role='human' ORDER BY mid DESC LIMIT 3",
            (sid, before_id),
        )
        for raw in rows:
            if raw["body"] is None:
                break
            row = _message(raw)
            stamp = history_timestamp(row.get("timestamp"))
            if (not _owner_entry(row) or contains_secret(row["content"]) or excluded(row["content"]) or stamp is None
                    or not now - seconds <= stamp <= newest):
                break
            result.append((row["content"], stamp))
            newest = stamp
    return result


@_safe(lambda: None)
def previous_owner_time(conf_uid, history_uid, before_id, *, excluded, tz=None):
    """Current session only. A hidden or invalid previous timestamp cannot become a longer gap."""
    from .companion_time import history_timestamp
    from .memory_scope import current_role

    if conf_uid != current_role() or not history_uid:
        return None
    with _database(conf_uid, timeout=.05) as (db, _):
        sid = _owner_session(db, history_uid, before_id)
        if sid is None:
            return None
        rows = db.execute(
            "SELECT stamp,role,CASE WHEN length(body)<=4096 THEN body ELSE NULL END AS body,attrs "
            "FROM messages WHERE sid=? AND mid<? AND role='human' AND folded IS NOT NULL "
            "ORDER BY mid DESC LIMIT 12", (sid, before_id),
        )
        for raw in rows:
            if raw["body"] is None:
                return None
            row = _message(raw)
            if _owner_entry(row):
                return None if excluded(row["content"]) else history_timestamp(row.get("timestamp"), tz=tz)
    return None


@_safe(list)
def dated_owner_history(conf_uid, history_uid, *, since, until, excluded, terms=(), before_id=None,
                        across_sessions=False, tz=None, oldest=False):
    """Small owner-only sample in [since,until). The caller supplies an explicit calendar request.

    SQLite first seeks the stamp index. Pad only for imported ISO offsets, then
    verify instants exactly. Never enumerate legacy files or migrate a session.
    """
    from datetime import timedelta
    from time import monotonic
    from .companion_time import history_timestamp, local_date
    from .memory_scope import current_role

    if conf_uid != current_role() or not history_uid or not (0 < until - since <= 95 * 86400):
        return []
    try:
        _validate_uid(history_uid)
    except ValueError:
        return []
    keys = list(dict.fromkeys(_fold(t) for t in terms if isinstance(t, str) and 2 <= len(t) <= 64))[:8]
    start = local_date(since, tz=tz) - timedelta(days=2)
    stop = local_date(until, tz=tz) + timedelta(days=3)
    deadline = monotonic() + .25
    with _database(conf_uid, timeout=.08) as (db, folder):
        if before_id is None:
            if across_sessions:
                return []
            found = _lookup(db, folder, history_uid)
            if not found:
                return []
            sid, _, legacy = found
        else:
            sid = _owner_session(db, history_uid, before_id)
            if sid is None:
                return []

        def in_calendar(raw):
            stamp = history_timestamp(raw, tz=tz)
            return stamp is not None and since <= stamp < until

        if sid is None:
            batches = (iter(legacy) if oldest else reversed(legacy),)
        else:
            db.set_progress_handler(lambda: int(monotonic() > deadline), 10000)
            db.create_function("in_calendar", 1, in_calendar, deterministic=True)
            batches = history_search.dated_batches(
                db, None if across_sessions else sid, start, stop, keys, before_id=before_id, oldest=oldest,
            )
        # Limit per-day samples *after* checking times and ownership. The padded
        # prefix/suffix is only for imported ISO offsets, never part of a sample.
        by_day = {}
        keep = 32 if keys else 12
        for batch in batches:
            accepted = 0
            for index, raw in enumerate(batch):
                if index % 64 == 0 and monotonic() > deadline:
                    break
                row = _message(raw) if sid is not None else raw
                text = row.get("content")
                if not _owner_quote(row):
                    continue
                stamp = history_timestamp(row.get("timestamp"), tz=tz)
                if stamp is None or not since <= stamp < until:
                    continue
                folded = _fold(text) if keys else ""
                hits = sum(term in folded for term in keys)
                if (keys and not hits) or excluded(text):
                    continue
                day = local_date(stamp, tz=tz)
                selected = by_day.setdefault(day, [])
                selected.append((hits, stamp, row))
                if len(selected) > keep:
                    selected.sort(key=lambda item: (-item[0], item[1] if oldest else -item[1]))
                    selected.pop()
                accepted += 1
                if sid is not None and accepted >= keep:
                    break
            if monotonic() > deadline:
                break
        ordered = sorted((item for group in by_day.values() for item in group),
                         key=lambda item: (-item[0], item[1] if oldest else -item[1]))
        if keys:
            return [row for _, _, row in ordered[:128]]
        used, firsts, rest = set(), [], []
        for _, stamp, row in ordered:
            day = local_date(stamp, tz=tz)
            (rest if day in used else firsts).append(row)
            used.add(day)
        return (firsts + rest)[:128]


@_safe(list)
def get_matching_history(conf_uid: str, history_uid: str, terms, limit=80,
                         before_recent=24, *, before_id: int | None = None, oldest=False,
                         human_only=False, owner_quotes=False, across_sessions=False) -> list[HistoryMessage]:
    """Search this session for literal terms, newest first unless oldest=True. On SQLite, bound the
    window by before_id first, then skip its newest before_recent eligible turns.
    owner_quotes additionally prefers stronger evidence in long, noisy conversations.
    across_sessions only expands explicit owner quotes to other SQLite chats of
    this role. Never scan every unconverted JSON file in the response path.
    """
    if across_sessions and (not owner_quotes or before_recent != 0 or before_id is None):
        return []
    if not conf_uid or not history_uid or not terms or limit <= 0:
        return []
    if before_id is not None and (type(before_id) is not int or not 0 < before_id < 2**63):
        return []
    _validate_uid(history_uid)
    keys = []
    for term in (terms,) if isinstance(terms, str) else terms:
        if isinstance(term, str):
            key = _fold(term.strip())
            if len(key) >= 2 and key not in keys:
                keys.append(key)
            if len(keys) == 8:
                break
    if not keys:
        return []
    offset = max(0, before_recent)
    with _database(conf_uid) as (db, folder):
        found = _lookup(db, folder, history_uid)
        if not found:
            return []
        sid, _, records = found
        if owner_quotes and before_id is not None and (sid is None or _owner_session(db, history_uid, before_id) != sid):
            return []
        if sid is None:
            eligible = [row for row in records if row["role"] in ("human", "ai") and row["content"].strip()]
            if offset:
                eligible = eligible[:-offset]
            buckets = [[] for _ in keys]
            for msg in eligible if oldest else reversed(eligible):
                if (human_only or owner_quotes) and msg["role"] != "human":
                    continue
                if owner_quotes and not _owner_quote(msg):
                    continue
                content = _fold(msg["content"])
                count = (sum(term in content for term in keys) if owner_quotes else
                         int(any(term in content for term in keys)))
                if count and len(buckets[count - 1]) < limit:
                    buckets[count - 1].append(msg)
                    if len(buckets[-1] if owner_quotes else buckets[0]) >= limit:
                        break
            return [row for bucket in reversed(buckets) for row in bucket][:limit]

        def fetch(min_hits=1):
            # SQL only strips common labels. Apply the quote limit after decoding
            # the actual speaker so a page of guest replies cannot bury an owner.
            rows = history_search.matching_rows(
                db, None if across_sessions else sid, keys, offset, -1 if owner_quotes else limit,
                before_id=before_id, oldest=oldest,
                human_only=human_only, min_hits=min_hits, owner_quotes=owner_quotes,
            )
            if owner_quotes:
                rows = islice((row for row in rows if _owner_quote(_message(row))), limit)
            return list(rows)

        rows = fetch()
        if owner_quotes and len(keys) > 1 and len(rows) == limit:
            # Recency alone can fill the candidate window with repeated mentions
            # of one name. Look further only for rows beating the strongest hit.
            best = max(sum(key in (r["folded"] or r["body"]) for key in keys) for r in rows)
            if best < len(keys):
                rows = (fetch(best + 1) + rows)[:limit]
        return [_message(row) for row in rows]


def _in_range(msg, since, until):
    try:
        return since <= datetime.fromisoformat(msg["timestamp"]).date() < until
    except (KeyError, TypeError, ValueError):
        return False


@_safe(None)
def get_history_between(conf_uid: str, since: date, until: date, *,
                        keep: Callable[[int | str, HistoryMessage], bool] | None = None) -> list[HistoryMessage]:
    """Read [since, until), optionally filtering each session's turns in time order.

    Use trusted SQLite row keys (int) or legacy file stems (str) only within this
    read. They cannot collide or be overridden by fields from a legacy message.
    """
    if not conf_uid or since >= until:
        return []
    # A stateful daily-summary filter must see empty human turns as boundaries.
    boundaries = keep is not None
    with _database(conf_uid) as (db, folder):
        messages = []
        if db is not None:
            rows = db.execute(
                f"SELECT * FROM messages WHERE {_turn_sql(boundaries)} AND stamp>=? AND stamp<? ORDER BY stamp,mid",
                (since.isoformat(), until.isoformat()),
            )
            messages.extend((row["sid"], _message(row)) for row in rows)
        paths = _legacy_paths(db, folder)
    messages = [item for item in messages if _in_range(item[1], since, until)]
    for uid, records in _read_legacy(paths):
        messages.extend((uid, m) for m in records if _turn_visible(m, boundaries)
                        and _in_range(m, since, until))
    messages.sort(key=lambda item: item[1]["timestamp"])
    return [msg for session, msg in messages if keep is None or keep(session, msg)]


@_safe(list)
def get_history_list(conf_uid: str) -> list[dict]:
    """One indexed lookup per session. Reading this list never deletes empty chats."""
    if not conf_uid:
        return []
    summaries = []
    with _database(conf_uid) as (db, folder):
        if db is not None:
            rows = db.execute("""
                SELECT s.uid,m.* FROM sessions s JOIN messages m
                ON m.mid=(SELECT mid FROM messages WHERE sid=s.sid ORDER BY mid DESC LIMIT 1)
                ORDER BY m.mid DESC
            """)
            for row in rows:
                summaries.append({"uid": row["uid"], "latest_message": _message(row), "timestamp": row["stamp"]})
        paths = _legacy_paths(db, folder)
    for uid, records in _read_legacy(paths):
        if records:
            summaries.append({"uid": uid, "latest_message": records[-1], "timestamp": records[-1].get("timestamp")})
    return sorted(summaries, key=lambda item: item["timestamp"] or "", reverse=True)


@_safe(bool)
def _edit_recent(conf_uid, uid, role, expected, replacement, lookback, message_id=None):
    if not conf_uid or not uid or (message_id is None and lookback < 1):
        return False
    if message_id is not None and (type(message_id) is not int or not 0 < message_id < 2**63):
        return False
    _validate_uid(uid)
    with _database(conf_uid, write=True) as (db, folder):
        sid = _session_for_update(db, folder, uid)
        if sid is None:
            return False
        if message_id is not None:
            rows = db.execute("SELECT mid,role,body,folded FROM messages WHERE sid=? AND mid=?", (sid, message_id))
        else:
            rows = db.execute("SELECT mid,role,body,folded FROM messages WHERE sid=? ORDER BY mid DESC LIMIT ?", (sid, lookback))
        for row in rows:
            if row["role"] != role or (expected is not None and row["body"] != expected):
                continue
            history_search.remove(db, row)
            if replacement is None:
                db.execute("DELETE FROM messages WHERE mid=?", (row["mid"],))
            else:
                folded = _searchable(role, replacement)
                db.execute("UPDATE messages SET body=?,folded=? WHERE mid=?", (replacement, folded, row["mid"]))
                history_search.insert(db, row["mid"], replacement, folded)
            return True
        return False


def modify_latest_message(conf_uid, history_uid, role, new_content) -> bool:
    return isinstance(new_content, str) and _edit_recent(conf_uid, history_uid, role, None, new_content, 1)


def replace_recent_message(conf_uid, history_uid, role, old_content, new_content,
                           max_lookback=8, *, message_id: int | None = None) -> bool:
    if not isinstance(old_content, str) or not isinstance(new_content, str) or not new_content:
        return False
    return _edit_recent(conf_uid, history_uid, role, old_content, new_content, max_lookback, message_id)


def pop_recent_message(conf_uid, history_uid, role, content,
                       max_lookback=4, *, message_id: int | None = None) -> bool:
    return isinstance(content, str) and _edit_recent(
        conf_uid, history_uid, role, content, None, max_lookback, message_id
    )


@_safe(bool)
def delete_history(conf_uid: str, history_uid: str) -> bool:
    if not conf_uid or not history_uid:
        return False
    _validate_uid(history_uid)
    with _database(conf_uid, write=True) as (db, folder):
        found = _lookup(db, folder, history_uid)
        if not found:
            return False
        if found[0] is not None:
            history_search.update_session(db, found[0], delete=True)
            db.execute("DELETE FROM sessions WHERE sid=?", (found[0],))
        # A late transcription, interrupt or old JSON must not revive a deleted session.
        db.execute("INSERT OR IGNORE INTO hidden VALUES (?)", (history_uid,))
        return True


@_safe(bool)
def rename_history_file(conf_uid: str, old_history_uid: str, new_history_uid: str) -> bool:
    if not conf_uid or not old_history_uid or not new_history_uid:
        return False
    _validate_uid(old_history_uid)
    _validate_uid(new_history_uid)
    with _database(conf_uid, write=True) as (db, folder):
        if (_lookup(db, folder, new_history_uid)
                or (folder / (new_history_uid + ".json")).exists()):
            return False
        sid = _session_for_update(db, folder, old_history_uid)
        if sid is None:
            return False
        db.execute("INSERT OR IGNORE INTO hidden VALUES (?)", (old_history_uid,))
        db.execute("UPDATE sessions SET uid=? WHERE sid=?", (new_history_uid, sid))
        return True
