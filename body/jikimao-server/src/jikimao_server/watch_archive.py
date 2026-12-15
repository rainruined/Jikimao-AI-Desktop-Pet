"""每场独立存储。完整观察文本只用于溯源，检索只读按作品、时间索引的短摘录。"""

import datetime
import json
import re
import sqlite3
import time
import unicodedata
from contextlib import closing
from functools import lru_cache
from itertools import islice
from uuid import uuid4

from loguru import logger

from .memory_scope import memory_dir


def title_key(title: str) -> str:
    return re.sub(r"[\s《》「」『』【】\[\]()（）\-_:：·・.]+", "",
                  unicodedata.normalize("NFKC", title).casefold())


_CN_NUM = r"[一二三四五六七八九]?十[一二三四五六七八九]?|[一二三四五六七八九]"
_TITLE = re.compile(r"《[^》]+》|『[^』]+』|「[^」]+」")
# Python 的 Unicode 单词边界会漏掉紧邻汉字或假名的 E01。这里保留 S02，
# 让季号在去除集号后仍可用于区分作品。
_EPISODE = re.compile(
    rf"第\s*(\d{{1,4}}|{_CN_NUM})\s*[话話集回]"
    r"|(?<![a-z0-9全共第])(\d{1,4})\s*[话話集]"
    r"|(?:(?<![a-z0-9])|(?<=s\d)|(?<=s\d\d))ep?\.?\s*(\d{1,4})(?![a-z0-9])"
    r"|(?: - |\[)(\d{1,3})(?=\]|\s|\.|$)", re.I,
)
_SEASON = re.compile(
    rf"(?:s(?:eason)?\s*(\d{{1,2}})(?!\d)|第\s*(\d{{1,2}}|{_CN_NUM})\s*[季期]"
    r"|(?<!\d)(\d{1,2})\s*[季期]"
    rf"|シーズン\s*(\d{{1,2}}|{_CN_NUM})(?!\d))", re.I,
)
_MOVIE_PREFIXES = ("剧场版", "劇場版", "电影版", "映画版")
_EDITION = re.compile(
    r"(?:外[传傳伝]|番外|[前后後][传傳]|後日談)(?:篇|编|編)?|(?:特[别別]|续|続|总集|総集)(?:篇|编|編)"
    r"|剧场版|劇場版|电影版|映画版|スピンオフ|ova|oad|[0-9]{1,2}(?=第|$)", re.I,
)
_QUALIFIER_JOIN = re.compile(rf"[的の](?={_SEASON.pattern}|{_EDITION.pattern})", re.I)
_DATE = re.compile(r"(?<!\d)(\d{4})[-年/](\d{1,2})[-月/](\d{1,2})(?!\d)日?")


def _number(match):
    value = next(g for g in match.groups() if g)
    if value.isdecimal():
        return int(value)
    digits = "零一二三四五六七八九"
    tens, sep, units = value.partition("十")
    if sep:
        return 10 * digits.index(tens or "一") + digits.index(units or "零")
    return digits.index(tens)


def episode_number(text: str):
    match = _EPISODE.search(unicodedata.normalize("NFKC", text))
    return (_number(match) or None) if match else None


def _outside_title(query):
    return _TITLE.sub(" ", unicodedata.normalize("NFKC", query))


def _episodes(query):
    # 保留明确的第 0 集限制，不能因未收录第 0 集就放开整个剧集范围。
    return list(dict.fromkeys(_number(m) for m in _EPISODE.finditer(_outside_title(query))))[:12]


def _date(query):
    match = _DATE.search(_outside_title(query))
    return "{:04d}-{:02d}-{:02d}".format(*map(int, match.groups())) if match else ""


def _season_keys(key):
    """只认季号的等价写法，不猜测绰号，不合并无季号的作品。不改旧库中的键。"""
    season = _SEASON.search(key)
    if not season or season.end() != len(key) or not season.start():
        return (key,)
    base = key[:season.start()]
    n = _number(season)
    if not n:
        return (key,)
    digits = "零一二三四五六七八九"
    tens, units = divmod(n, 10)
    cn = (digits[tens] if tens > 1 else "") + ("十" if tens else "") + (digits[units] if units else "")
    suffixes = (
        f"s{n:02}", f"s{n}", f"season{n}", f"season{n:02}", f"シーズン{n}", f"シーズン{cn}",
        f"第{n}季", f"第{cn}季", f"第{n}期", f"第{cn}期", f"第{n:02}季", f"第{n:02}期",
        f"{n}季", f"{n}期", f"{n:02}季", f"{n:02}期",
    )
    return tuple(dict.fromkeys([base + suffix for suffix in suffixes] + [key]))


def _several_titles(text):
    # 旧日记和未由调用方拆分的问题不能把乙作品的集数套到甲作品上。
    titles = re.findall(r"《[^》]+》|『[^』]+』", text) or re.findall(r"「[^」]+」", text)
    return len(set(titles)) > 1


def _named_key(query):
    normalized = unicodedata.normalize("NFKC", query)
    named = _TITLE.search(normalized)
    if not named:
        return None
    # 限定词常写在书名号外。保留原写法，不能把未收录的外传降级成正篇。
    key = title_key(named[0][1:-1])
    if not key:
        return ""
    prefix = normalized[:named.start()].rstrip()
    if prefix.endswith(_MOVIE_PREFIXES):
        key = title_key(prefix[-3:]) + key
    tail = normalized[named.end():].lstrip()
    tail = re.sub(r"^[的の]\s*", "", tail)
    for _ in range(2):
        qualifier = _SEASON.match(tail) or _EDITION.match(tail)
        if not qualifier:
            break
        key += title_key(qualifier[0])
        tail = tail[qualifier.end():].lstrip()
    return key


def _mentioned(key, query):
    normalized = title_key(query)
    if not key:
        return False
    if normalized == key:
        return True
    if len(key) == 1 and not (_WATCH.search(query) or _EPISODE.search(query)):
        return False
    aliases = _season_keys(key)
    stem = _SEASON.sub("", key) if len(aliases) > 1 else key
    text = _EPISODE.sub(" ", unicodedata.normalize("NFKC", query).casefold())
    normalized = _QUALIFIER_JOIN.sub("", title_key(text))
    if stem.isascii() and stem.isalnum():
        # AI 不能命中 OpenAI，IT 也不能命中 Git。
        words = re.findall(r"[a-z0-9]+", text)
        # 英文片名本身可以包含多词、空格或连字符。
        choices = {*aliases, stem}
        if not any("".join(words[i:j]) in choices for i in range(len(words))
                   for j in range(i + 1, min(i + len(key), len(words)) + 1)):
            return False
    for alias in aliases:
        index = normalized.find(alias)
        if index >= 0:
            tail = normalized[index + len(alias):].lstrip("的の")
            if _SEASON.match(tail) or _EDITION.match(tail):
                continue
            if normalized[:index].endswith(_MOVIE_PREFIXES):
                continue
            if not (alias[-1].isdigit() and tail[:1].isdigit()):
                return True
    return False


def _title_filter(key):
    aliases = _season_keys(key)
    return " AND title_key IN (" + ",".join("?" for _ in aliases) + ")", aliases


def _indices(obj, field, count, limit):
    values = obj.get(field)
    if not isinstance(values, list):
        return []
    return list(dict.fromkeys(i for i in values if type(i) is int and 1 <= i <= count))[:limit]


def excerpts(obj, notes, dialogue):
    """只接收模型挑选的编号。发言者、台词、名场面直接取自本场原始记录。"""
    ids = _indices(obj, "scenes", len(notes), 3) or [len(notes)]
    result = {"scenes": [{"id": i, "text": notes[i - 1]} for i in sorted(ids)]}
    for key, speaker in (("user", "user"), ("assistant", "assistant"), ("bets", None)):
        result[key] = []
        for i in _indices(obj, key, len(dialogue), 4):
            source, text = dialogue[i - 1]
            if source in ("user", "assistant") and (speaker is None or source == speaker):
                result[key].append({"id": i, "speaker": source, "text": text[:160]})
    return result


def visible_excerpts(details, excluded, *, prior_bets=None):
    """Filter one session without changing stored ids, source data or other sessions.

    Scenes and portraits use observation ids. Quotes, bets, results and nickname
    sources use dialogue ids. The two numbering systems overlap by design.
    """
    if not isinstance(details, dict):
        return {}

    def entries(field):
        items = details.get(field)
        if not isinstance(items, list):
            return []
        return [item for item in items if isinstance(item, dict) and type(item.get("id")) is int]

    visible = {}
    hidden_scenes = set()
    if "scenes" in details:
        scenes = entries("scenes")
        hidden_scenes = {s["id"] for s in scenes if not isinstance(s.get("text"), str) or excluded(s["text"])}
        visible["scenes"] = [s for s in scenes if s["id"] not in hidden_scenes]

    hidden, owners = set(), set()
    for field in ("user", "assistant", "bets", "settlements"):
        if field not in details:
            continue
        visible[field] = entries(field)
        for item in visible[field]:
            if field == "user" or item.get("speaker") == "user":
                owners.add(item["id"])
            if not isinstance(item.get("text"), str) or excluded(item["text"]):
                hidden.add(item["id"])
            elif field == "settlements" and prior_bets is not None:
                # A later admission may have no words in common with the wager.
                if (not isinstance(item.get("session"), str) or type(item.get("bet")) is not int
                        or item["bet"] not in prior_bets(item["session"])):
                    hidden.add(item["id"])

    portraits = entries("portraits")
    for item in portraits:
        cues = item.get("cues")
        if (not isinstance(cues, list) or any(not isinstance(v, str) or excluded(v)
                for v in (item.get("name"), item.get("evidence"), *cues))):
            hidden_scenes.add(item["id"])
        uid, alias = item.get("user_id"), item.get("nickname")
        if type(uid) is int:
            owners.add(uid)
            if item["id"] in hidden_scenes or (isinstance(alias, str) and excluded(alias)):
                hidden.add(uid)

    # A reply immediately following an excluded owner turn may be a paraphrase.
    replies = {i + 1 for i in hidden & owners}
    for field in ("user", "assistant", "bets", "settlements"):
        if field in visible:
            visible[field] = [item for item in visible[field] if item["id"] not in hidden
                              and not (item["id"] in replies and
                                       (field == "assistant" or item.get("speaker") == "assistant"))]
    if "bets" in visible:
        # Only _outcomes may attach a result after checking its source and cutoff.
        # Do not trust a previously rendered result embedded in an old export.
        visible["bets"] = [{k: v for k, v in b.items() if k != "result"} for b in visible["bets"]]
    if "portraits" in details:
        # An absent key enables the old scene parser. Keep an explicit empty
        # list when the original had portraits but none is still permissible.
        visible["portraits"] = []
        sources = {u["id"] for u in visible.get("user", ()) if u.get("speaker") == "user"}
        for item in portraits:
            if item["id"] in hidden_scenes:
                continue
            if type(item.get("user_id")) is not int or item["user_id"] not in sources:
                item = {k: v for k, v in item.items() if k not in ("user_id", "nickname")}
            visible["portraits"].append(item)
    return visible


# Compact timing stays with the existing selected excerpts. Old databases and
# export readers can still use the same eight columns and immutable source IDs.
MAX_SEGMENT_SECONDS = 48 * 3600


def _timed_excerpts(details, started, *, ended, watch_id, short, day_only, note_times, dialogue_times):
    meta = {}
    if isinstance(ended, (int, float)) and started <= ended <= started + MAX_SEGMENT_SECONDS:
        meta["end"] = ended
    if watch_id and re.fullmatch(r"[0-9a-f]{32}", watch_id):
        meta["watch"] = watch_id
    if short:
        meta["short"] = True
    if day_only:
        meta["dayOnly"] = True
    if not (meta or note_times or dialogue_times):
        return details
    timed = {**details, "_viewing": meta}
    for field in ("scenes", "portraits", "moments", "user", "assistant", "bets", "settlements"):
        stamps = note_times if field in ("scenes", "portraits", "moments") else dialogue_times
        if not stamps or not isinstance(details.get(field), list):
            continue
        timed[field] = []
        for item in details[field]:
            index = item.get("id") if isinstance(item, dict) else None
            if type(index) is int and 1 <= index <= len(stamps):
                stamp = stamps[index - 1]
                if isinstance(stamp, (int, float)) and started <= stamp <= meta.get("end", started + MAX_SEGMENT_SECONDS):
                    item = {**item, "at": stamp}
            timed[field].append(item)
    return timed


def record(title, episode, details, notes, *, started=None, date=None, ended=None,
           watch_id="", short=False, segment_id="", note_times=(), dialogue_times=()):
    path = memory_dir() / "watch.sqlite3"
    path.parent.mkdir(parents=True, exist_ok=True)
    day_only = False
    if date and started is None:
        try:
            started = datetime.datetime.combine(datetime.date.fromisoformat(date), datetime.time()).timestamp()
            day_only = True
        except (ValueError, TypeError, OSError, OverflowError):
            pass
    started = time.time() if started is None else started
    date = date or datetime.date.fromtimestamp(started).isoformat()
    if watch_id and not short and not day_only and notes:
        from .jikimao_memory import exclusion_filter
        from .watch_moments import attach
        try:
            details = attach(details, notes, title, exclusion_filter())
        except (OSError, ValueError):
            pass
    details = _timed_excerpts(details, started, ended=ended, watch_id=watch_id, short=short,
                              day_only=day_only, note_times=note_times, dialogue_times=dialogue_times)
    sid = segment_id or uuid4().hex
    if not re.fullmatch(r"[0-9a-f]{32}", sid):
        raise ValueError("Invalid viewing segment")
    with closing(sqlite3.connect(path, timeout=.08 if short else 5.)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS sessions (
            id TEXT PRIMARY KEY, started REAL, day TEXT, title TEXT, title_key TEXT,
            episode INTEGER, excerpts TEXT, notes TEXT)""")
        db.execute("CREATE INDEX IF NOT EXISTS by_title ON sessions(title_key, started DESC)")
        db.execute("CREATE INDEX IF NOT EXISTS by_time ON sessions(started DESC)")
        db.execute("CREATE INDEX IF NOT EXISTS by_day ON sessions(day, started DESC)")
        # A crash-safe local fragment and the final selection occupy one row.
        # A late observer can neither downgrade a final record nor rewind a cut.
        db.execute("""INSERT INTO sessions VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                      ON CONFLICT(id) DO UPDATE SET started=excluded.started, day=excluded.day,
                      title=excluded.title, title_key=excluded.title_key, episode=excluded.episode,
                      excerpts=excluded.excerpts, notes=excluded.notes
                      WHERE json_extract(sessions.excerpts, '$._viewing.short')=1
                      AND (json_extract(excluded.excerpts, '$._viewing.short') IS NULL
                           OR json_extract(excluded.excerpts, '$._viewing.end') >=
                              json_extract(sessions.excerpts, '$._viewing.end'))""",
                   (sid, started, date, title, title_key(title), episode,
                    json.dumps(details, ensure_ascii=False), json.dumps(notes, ensure_ascii=False)))


def discard_fragment(segment_id):
    """Only an explicit non-media verdict can withdraw a provisional row."""
    path = memory_dir() / "watch.sqlite3"
    if segment_id and path.is_file():
        with closing(sqlite3.connect(path, timeout=.1)) as db, db:
            db.execute("DELETE FROM sessions WHERE id=? AND json_extract(excerpts, '$._viewing.short')=1",
                       (segment_id,))


_BETS = re.compile(r"赌约|打(?:的|过)?赌|赌过|押谁|赌谁|预测|猜(?:对|错|中|的|过)|约定|兑现|揭晓|賭け|押した|予想|約束")
_BET_BY = re.compile(
    r"(我|你|私|僕|ぼく|俺|わたし|君|きみ|あなた)"
    r"(?:当时|那时|那天|上次|之前|当初|前回|あの時|その時)?"
    r"(?:的|是|は|が|の)?(?:怎么|どう|何と|誰に)?(?:预测|押|赌|猜|予想|賭け)"
)
_BOTH = re.compile(r"我和你|你和我|我们俩|咱俩|(?:私|僕|俺)と(?:君|あなた)|(?:君|あなた)と(?:私|僕|俺)")
_SCENES = re.compile(r"名[场場]面|名シーン|あの(?:場面|シーン)|那(?:个|一)?幕|高光|名台词|那段剧情")
_WATCH = re.compile(r"追番|上次看|一起看|哪一集|看到哪|前回[見観]|一緒に[見観]|何話")
_UNNAMED = re.compile(r"赌约|打(?:的|过)?赌|赌过|上次.*(?:赌|约定|预测)|名[场場]面|名シーン|賭け")
_OWNER = re.compile(r"我(?:当时|那时|上次)?(?:怎么说|说了|说过|的看法|的评价|的反应)"
                    r"|(?:私|僕|ぼく|俺|わたし)(?:が|は|の)?(?:何て言|なんて言|何と言|言った|感想|反応)")
_PET = re.compile(r"你(?:当时|那时|上次)?(?:怎么说|说了|说过|的看法|的评价|的反应)"
                  r"|(?:君|きみ|あなた)(?:が|は|の)?(?:何て言|なんて言|何と言|言った|感想|反応)")
_PROGRESS = re.compile(
    r"(?:看|追)到(?:哪|第几)|看(?:过|了)几集|观看进度|追番进度|何話まで|どこまで[見観]"
    r"|看(?:过|了|的)?(?:什么|哪一?部)(?:番|动画)|看的(?:番|动画)?叫什么"
    r"|(?:不要|别|不许|禁止|避免|无|不)(?:给我|再|提前)?剧透|ネタバレ(?:は|を)?(?:なし|無し|禁止|しない|抜き|厳禁)"
)


def progress_only(query: str) -> bool:
    return bool(_PROGRESS.search(_outside_title(query)))


def _bet_speaker(query):
    query = _outside_title(query)
    if _BOTH.search(query):
        return None
    speakers = {"user" if m[1] in ("我", "私", "僕", "ぼく", "俺", "わたし") else "assistant"
                for m in _BET_BY.finditer(query)}
    return speakers.pop() if len(speakers) == 1 else None


def _unnamed_request(query):
    """只有确实在问观看记录本身时才跨作品检索。残留未知番名时留白。"""
    if not (_WATCH.search(query) or _UNNAMED.search(query)):
        return False
    text = _DATE.sub(" ", _EPISODE.sub(" ", _outside_title(query)))
    for cue in (_BETS, _SCENES):
        text = cue.sub(" ", text)
    text = re.sub(
        r"还记得|记得|能不能|说说|讲讲|有没有|叫什么名字|哪些|什么|哪一?部|哪一?集|番剧|动画|番|追番|"
        r"一起|我们|咱们|你和我|我和你|我俩|咱俩|我|你|上次|当时|以前|之前|最近|昨天|今天|"
        r"看到哪|看过|看到|看|最喜欢|的|了|吗|呢|是|有|过|在|前回|一緒に|見た|観た|何話|まで|の|を|か|は|た|覚えてる",
        "", text,
    )
    return not re.search(r"\w", text)


_CONFIRMED = re.compile(
    r"猜[对中错]了|猜得[对错]|赌[赢输对错]了|[我你]赢了|[我你]输了|[我你]认输|"
    r"押[对中错]了|预测[对错]了|(?:已(?:经)?|终于|现在)兑现|兑现了|说到做到|"
    r"当たった|外れた|負けた|勝った|約束を守った"
)
_UNCERTAIN = re.compile(
    r"[?？]|如果|要是|是不是|不是|没有|还没|不算|没(?:有)?猜|可能|也许|应该|"
    r"好像|或许|假如|算不算|会不会|难道|吗|嘛|だろう|かも|もし"
)


def settlement_candidates(sampled_dialogue):
    """只接受主人明确提到结果的原话。模型没有权限自行宣布胜负。"""
    return {
        index: text[:160] for index, (speaker, text) in sampled_dialogue
        if speaker == "user" and _CONFIRMED.search(text[:160]) and not _UNCERTAIN.search(text)
    }


def link_settlements(details, links, pending, candidates):
    """模型只能关联本次提供的两个编号。状态留在后一次观看记录内，旧记录不动。"""
    if not isinstance(links, list):
        return
    seen, used = set(), set()
    for link in links[:4]:
        if not isinstance(link, dict):
            continue
        ref, line = link.get("prior"), link.get("user")
        if (type(ref) is not int or not 1 <= ref <= len(pending)
                or type(line) is not int or line not in candidates or ref in seen or line in used):
            continue
        prior = pending[ref - 1]
        details.setdefault("settlements", []).append({
            "session": prior["session"], "bet": prior["id"], "id": line,
            "speaker": "user", "text": candidates[line],
        })
        seen.add(ref)
        used.add(line)
    if used:
        details["bets"] = [item for item in details["bets"] if item["id"] not in used]


def _read_filter(db, *, link_budget=None):
    # One current-role snapshot per read. Never retain decisions across edits.
    from .jikimao_memory import exclusion_filter

    excluded = exclusion_filter()
    visiting = set()

    @lru_cache(maxsize=64)
    def prior_bets(sid):
        # A reply to a settlement can itself be a bet. Follow its sources too,
        # stopping at a broken or circular link in an old archive.
        nonlocal link_budget
        if sid in visiting or len(visiting) >= 12:
            return ()
        if link_budget is not None:
            if link_budget <= 0:
                return ()
            link_budget -= 1
        row = db.execute("SELECT title,excerpts FROM sessions WHERE id=? AND length(excerpts)<=32768 AND json_valid(excerpts)", (sid,)).fetchone()
        if not row or excluded(row[0]):
            return ()
        visiting.add(sid)
        try:
            prior = read(row[1])
            return tuple(item["id"] for item in prior.get("bets", ()))
        finally:
            visiting.remove(sid)

    def read(raw):
        return visible_excerpts(raw if isinstance(raw, dict) else json.loads(raw), excluded, prior_bets=prior_bets)

    return excluded, read


def _outcomes(db, key, cutoff, started_before, as_of, excluded, read):
    """按发生集数还原可见的结果，不能用未来的结果改写重看时的旧预测。"""
    sql = """SELECT title_key, episode, started, title, excerpts FROM sessions
             WHERE episode IS NOT NULL AND json_valid(excerpts)
               AND json_array_length(excerpts, '$.settlements') > 0"""
    args = []
    if key:
        condition, aliases = _title_filter(key)
        sql += condition
        args.extend(aliases)
    if cutoff is not None:
        sql += " AND episode < ?"
        args.append(cutoff)
    if started_before is not None:
        sql += " AND started < ?"
        args.append(started_before)
    if as_of:
        sql += " AND day <= ?"
        args.append(as_of)
    outcomes = {}
    for work, ep, started, title, raw in db.execute(sql + " ORDER BY started", args):
        visible = () if excluded(title) else read(raw).get("settlements", ())
        for event in json.loads(raw)["settlements"]:
            if (isinstance(event, dict) and event.get("speaker") == "user"
                    and isinstance(event.get("session"), str) and type(event.get("bet")) is int):
                identifier = _season_keys(work)[0], event["session"], event["bet"]
                # A forgotten result is not a new open wager for the next summary.
                outcomes.setdefault(identifier, (ep, started, event if event in visible else None))
    return outcomes


def _keywords(query, key):
    """仅在摘录中匹配连续的两个字，避免把整场观察或未入选的聊天塞回上下文。"""
    query = _DATE.sub(" ", _EPISODE.sub(" ", unicodedata.normalize("NFKC", query)))
    query = _QUALIFIER_JOIN.sub("", title_key(query))
    if key:
        for alias in sorted(_season_keys(key), key=len, reverse=True):
            if alias in query:
                query = query.replace(alias, "")
                break
    query = re.sub(
        r"还记得|是什么|说过什么|当时|上次|我们|有哪些|有什么|哪个|最喜欢|能不能|讲讲|回忆一下|"
        r"记得|那些|哪些|里面|最经典|最难忘|给我|帮我|你最|哪段|有没有|分享一下|说说|告诉我|"
        r"覚えて(?:い)?る|教えて|どんな|あった|あの時|その時|前回|思い出して",
        " ", query,
    )
    for cue in (_BETS, _SCENES, _WATCH, _OWNER, _PET):
        query = cue.sub(" ", query)
    return {word[i:i + 2] for word in re.findall(r"\w{2,}", query[:160]) for i in range(len(word) - 1)}


def _focus(query):
    query = _outside_title(query)
    if _BETS.search(query) or _BET_BY.search(query):
        return "bets"
    if _SCENES.search(query):
        return "scenes"
    if _OWNER.search(query):
        return "user"
    if _PET.search(query):
        return "assistant"
    return ""


_DIARY_REQUEST = re.compile(
    r"(?:请|帮我|给我|麻烦你)?(?:翻翻|翻一下|看看|看一看|找找|回顾一下|回顾|读读|查一下|打开)?"
    r"(?:我们|咱们|我俩|咱俩)?的?(?:以前|之前|从前|过去|原来|旧|最近)?的?"
    r"(?:追番|观影|看番)(?:旧)?日记(?:里写了什么|里记了什么|写了什么|吧|呢|好吗)?[。！？!?～~]*"
)


def matches_legacy(day, text, query):
    """旧日记缺少发言者与观察来源，不拿它回答指定来源的问题。"""
    if not query:
        return True
    key = title_key(query)
    if not key or _focus(query) or _PROGRESS.search(_outside_title(query)):
        return False
    if (target_date := _date(query)) and target_date != (_date(day) or day):
        return False
    # Untitled legacy diary notes are still accessible by an explicit request
    # for the diary. Do not infer a work, episode, or speaker for those notes.
    if len(_DATE.findall(query)) <= 1 and _DIARY_REQUEST.fullmatch(re.sub(r"\s+", "", _DATE.sub("", query))):
        return True
    if targets := _episodes(query):
        episodes = _episodes(text)
        if not episodes or not set(episodes).issubset(targets):
            return False
    if _several_titles(text) or _several_titles(query):
        return False
    stored = _named_key(text)
    named = _named_key(query)
    if named is not None:
        return stored in _season_keys(named)
    if stored:
        return _mentioned(stored, query)
    return len(key) >= 2 and key in title_key(text)


def _items(details, key):
    items = list(details.get(key, ()))
    if key in ("user", "assistant"):
        existing = {item["id"] for item in items}
        items.extend(b for b in details.get("bets", ()) if b["speaker"] == key and b["id"] not in existing)
    return items


def _rows(db, key, *, query="", before_episode=None, started_before=None, pending=False, recent_link=None):
    """按题材、剧集边界和摘录线索筛选，最后才限制返回条数。"""
    targets = _episodes(query)
    day_filter = _date(query)
    cutoff = before_episode
    if targets:
        end = max(targets) + 1
        cutoff = min(end, cutoff) if cutoff is not None else end
    sql = """SELECT id,started,day,title,episode,excerpts FROM sessions
             WHERE json_valid(excerpts)"""
    args = []
    if key:
        condition, aliases = _title_filter(key)
        sql += condition
        args.extend(aliases)
    if cutoff is not None:
        sql += " AND episode < ?"
        args.append(cutoff)
    if targets:
        sql += " AND episode IN (" + ",".join("?" for _ in targets) + ")"
        args.extend(targets)
    if day_filter:
        sql += " AND day=?"
        args.append(day_filter)
    if started_before is not None:
        sql += " AND started < ?"
        args.append(started_before)
    excluded, read = _read_filter(db)
    progress = progress_only(query)
    focus = "bets" if pending else _focus(query)
    if progress:
        focus = ""
    speaker = _bet_speaker(query) if focus == "bets" else None
    if focus in ("user", "assistant"):
        sql += """ AND (json_array_length(excerpts, ?) > 0 OR EXISTS (
                   SELECT 1 FROM json_each(excerpts, '$.bets') AS b
                   WHERE json_extract(b.value, '$.speaker')=?))"""
        args.extend(("$." + focus, focus))
    elif focus:
        sql += " AND json_array_length(excerpts, ?) > 0"
        args.append("$." + focus)
    tokens = set() if progress else _keywords(query, key)
    order = "started DESC, rowid DESC"
    if recent_link:
        order = "(id=?) DESC, " + order
        args.append(recent_link["session"])
    if tokens:
        def score(raw):
            obj = read(raw)
            fields = [focus] if focus else ("scenes", "user", "assistant", "bets")
            text = "\n".join(title_key(item["text"]) for field in fields for item in _items(obj, field))
            return sum(token in text for token in tokens)

        db.create_function("relevance", 1, score)
        order = "relevance(excerpts) DESC, " + order

    outcomes = None
    for sid, started, day, title, ep, raw in db.execute(sql + " ORDER BY " + order, args):
        if excluded(title):
            continue
        data = json.loads(raw)
        if not isinstance(data, dict):
            continue
        meta = data.get("_viewing")
        is_short = isinstance(meta, dict) and meta.get("short") is True
        if progress:
            yield sid, (day, title, ep, {"_short": True} if is_short else {})
            continue
        details = read(data)
        if not any(details.values()) or (focus and not _items(details, focus)):
            continue
        if speaker:
            details["bets"] = [b for b in details["bets"] if b["speaker"] == speaker]
            if not details["bets"]:
                continue
        if focus == "scenes" and tokens:
            # 过半线索不符就留白，不能仅凭一处同名角色声称看过指定场面。
            details["scenes"] = [
                item for item in details["scenes"]
                if 2 * sum(t in title_key(item["text"]) for t in tokens) >= len(tokens)
            ]
            if not details["scenes"]:
                continue
        settled = set()
        if details.get("bets") and ep:
            if outcomes is None:
                outcomes = _outcomes(db, key, cutoff, started_before, day_filter, excluded, read)
            for bet in details["bets"]:
                result = outcomes.get((_season_keys(title_key(title))[0], sid, bet["id"]))
                if result and result[0] > ep and result[1] > started and (not targets or result[0] in targets):
                    settled.add(bet["id"])
                    if result[2] is not None:
                        bet["result"] = {"episode": result[0], "id": result[2]["id"], "text": result[2]["text"]}
        if pending:
            if recent_link and sid == recent_link["session"]:
                # 上一集刚揭晓时优先把原来的预测和结果放在一起。
                details["bets"].sort(key=lambda b: b["id"] != recent_link["bet"])
            else:
                details = {"bets": [b for b in details["bets"] if b["id"] not in settled]}
                if not details["bets"]:
                    continue
        if is_short:
            details["_short"] = True
        yield sid, (day, title, ep, details)


def pending_bets(title, episode, started):
    """供本次结算选择的最多四条旧发言，不把内部场次标识发给上游。"""
    key = title_key(title)
    path = memory_dir() / "watch.sqlite3"
    if not (key and episode and path.is_file()):
        return []
    pending = []
    try:
        with closing(sqlite3.connect(path, timeout=0.15)) as db:
            for sid, (_, _, ep, details) in _rows(
                db, key, before_episode=episode, started_before=started, pending=True,
            ):
                for item in details["bets"]:
                    pending.append({**item, "session": sid, "episode": ep})
                    if len(pending) == 4:
                        return pending
    except (OSError, sqlite3.Error, ValueError, TypeError, KeyError, RecursionError) as exc:
        logger.warning("旧预测读取失败 {}", type(exc).__name__)
        return []
    return pending


def history(query="", *, title="", before_episode=None):
    """显式番名优先，续看时给更早但尚无结果的预测保留一个位置。"""
    path = memory_dir() / "watch.sqlite3"
    if not path.is_file():
        return []
    try:
        with closing(sqlite3.connect(path, timeout=0.15)) as db:
            named = _named_key(query)
            key = title_key(title) if title else named or ""
            if (title or named is not None) and not key:
                return []
            if _several_titles(query) or (title and named and named not in _season_keys(key)):
                return []
            if not key and query:
                titles = db.execute("SELECT DISTINCT title_key FROM sessions ORDER BY length(title_key) DESC")
                key = next((k for k, in titles if _mentioned(k, query)), "")
                if not key and not _unnamed_request(query):
                    return []
            found = dict(islice(_rows(db, key, query=query, before_episode=before_episode), 12))
            if found and key and before_episode and not query:
                recent = next(iter(found.values()))[-1]
                recent_link = next(iter(recent.get("settlements", ())), None)
                prior = next(_rows(db, key, before_episode=before_episode,
                                   pending=True, recent_link=recent_link), None)
                if prior and prior[0] != next(iter(found), None):
                    found.pop(prior[0], None)
                    rows = list(found.values())
                    rows.insert(1, prior[1])
                    return rows[:12]
            return list(found.values())
    except (OSError, sqlite3.Error, ValueError, TypeError, KeyError, RecursionError) as exc:
        logger.warning("追番档案读取失败 {}", type(exc).__name__)
        return []


def render(row, *, progress_only=False, query="", compact=False):
    day, title, episode, details = row
    line = f"[{day}] 《{title or '未识别作品'}》"
    if episode:
        line += f" 第{episode}集"
    if details.get("_short"):
        line += "（本地片段）"
    if progress_only or _PROGRESS.search(_outside_title(query)):
        return line
    parts = [line]
    focus = _focus(query)
    tokens = _keywords(query, title_key(title))
    shown = set()
    for key, label in (("bets", "赌约或预测"), ("user", "主人"), ("assistant", "我"), ("scenes", "画面")):
        if focus and key != focus:
            continue
        items = _items(details, key)
        if tokens:
            items = sorted(items, key=lambda x: -sum(t in title_key(x["text"]) for t in tokens))
        limit = 4 if focus else 3 if key == "scenes" else 2
        for item in items[:limit]:
            source = "观察" if key == "scenes" else "发言"
            identity = (source, item["id"])
            if identity in shown:
                continue
            shown.add(identity)
            if key == "bets":
                who = "主人" if item["speaker"] == "user" else "我"
                result = item.get("result")
                state = "主人提到结果" if result else "尚无确认"
                quote = f"{label}（{state}）{who}#{item['id']}「{item['text'][:100]}」"
                if result:
                    quote += f" 第{result['episode']}集主人#{result['id']}「{result['text'][:100]}」"
                parts.append(quote)
            else:
                parts.append(f"{label}#{item['id']}「{item['text'][:100]}」")
    if compact:
        # 给第二条旧约留出空间，不从半句引文中间截断。
        while len(parts) > 2 and len(" ".join(parts)) > 520:
            parts.pop()
    return " ".join(parts)
