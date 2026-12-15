"""Resolve a local work title without editing old keys or exposing unfiltered records."""
from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass
import math
import re
import sqlite3
import time

from . import watch_archive as archive
from .memory_scope import memory_dir

from .script_fold import fold

_HONORIFIC = re.compile(r"(?<=[一-鿿])(?:同学|同學|老师|老師|前辈|前輩|君|くん|さん|ちゃん)$")
_GENERIC = frozenset("这部作品 动画电影 电视动画 日本动画 我们一起 男女主角 那部动画 上次看的 印象深刻".split())
_MAX_TITLES = 1024


def topic_forms(topic: str) -> tuple[str, ...]:
    main = fold(topic)
    short = _HONORIFIC.sub("", main)
    if len(short) >= 2 and short != main:
        return main, short
    return (main,) if main else ()


@dataclass(frozen=True)
class TitleMatch:
    key: str | None = None
    ambiguous: bool = False
    matched: bool = False
    mention: str = ""


def _catalog(now):
    """A covering index only. On failure or overflow never guess a unique match."""
    try:
        path = (memory_dir() / "watch.sqlite3").absolute()
        if not path.is_file() or path.is_symlink() or not math.isfinite(now):
            return ()
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=.04)) as db:
            deadline = time.monotonic() + .035
            remaining = iter(range(420))
            db.set_progress_handler(lambda: time.monotonic() > deadline or next(remaining, None) is None, 1000)
            # Do not read notes or excerpts and never retain a cross-role cache.
            rows = db.execute(
                "SELECT DISTINCT title_key FROM sessions WHERE title_key > '' AND started<=? "
                "AND length(title_key)<=192 ORDER BY title_key LIMIT ?", (now, _MAX_TITLES + 1)
            ).fetchall()
            if len(rows) <= _MAX_TITLES:
                return tuple(r[0] for r in rows if isinstance(r[0], str))
    except (OSError, ValueError, sqlite3.Error, OverflowError):
        pass
    return ()


def _form(key):
    canonical = fold(archive._season_keys(key)[0])
    version = archive._SEASON.search(canonical)
    if version and version.end() == len(canonical):
        return canonical[:version.start()], version[0]
    return canonical, ""


def _unique(keys, original, mention):
    by_work = {archive._season_keys(key)[0]: key for key in keys}
    if len(by_work) == 1:
        return TitleMatch(next(iter(by_work.values())), matched=True, mention=mention)
    return TitleMatch(original, ambiguous=len(by_work) > 1)


def _lookup(key, *, now, short, mention=""):
    original = None if mention else key
    if not key or len(key) > 192:
        return TitleMatch(original)
    words, season = _form(key)
    # No broad substring search for ordinary words, numbers or editions.
    short = (short and len(words) >= 4 and words not in _GENERIC and
             bool(re.fullmatch(r"[一-鿿ぁ-ヿ]+", words)) and not archive._EDITION.search(words))
    from .jikimao_memory import exclusion_filter
    try:
        excluded = exclusion_filter()
    except (OSError, UnicodeError):
        return TitleMatch(original)
    if excluded(key):
        return TitleMatch(original)
    exact, variants, partial = [], [], []
    aliases = archive._season_keys(key)
    for other in _catalog(now):
        if excluded(other):
            continue
        if other in aliases:
            exact.append(other)
            continue
        title, qualifier = _form(other)
        if qualifier != season:
            continue
        if words == title:
            variants.append(other)
        elif (short and not archive._EDITION.search(title) and not archive._SEASON.search(title)
              and (title.endswith(words) or title.startswith(words))):
            partial.append(other)
    return _unique(exact or variants or partial, original, mention)


def equivalent_key(key: str, *, now) -> str:
    """Automatic continuation must never use a short or fuzzy title."""
    match = _lookup(key, now=now, short=False)
    return match.key or key


def resolve_title(query: str, *, now, topic: str = "") -> TitleMatch:
    """Only explicit recall may use a unique four-character CJK prefix or suffix."""
    if not isinstance(query, str) or not query or len(query) > 512:
        return TitleMatch()
    if archive._several_titles(query):
        return TitleMatch(ambiguous=True)
    named = archive._named_key(query)
    if named is not None:
        return _lookup(named, now=now, short=True)
    if not topic or len(topic) < 2 or len(topic) > 80:
        return TitleMatch()
    bare = archive.title_key(topic)
    clean = archive._EPISODE.sub("", query)
    # A parser may already have stripped a season/film label from the topic.
    # In that case only existing full-title matching should take over.
    if archive._SEASON.search(clean) or archive._EDITION.search(clean):
        return TitleMatch()
    if bare not in archive.title_key(query):
        return TitleMatch()
    return _lookup(bare, now=now, short=True, mention=topic)
