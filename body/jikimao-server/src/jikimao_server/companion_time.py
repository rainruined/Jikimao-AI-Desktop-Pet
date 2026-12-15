"""Local calendar math and short, evidence-based clock hints. No service or device calls."""
from calendar import monthrange
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, tzinfo
import re
import unicodedata


@dataclass(frozen=True)
class TimeWindow:
    """Half-open Unix seconds. A calendar end may be in the future."""
    start_ts: float
    end_ts: float
    label: str
    kind: str
    part: str = ""


def _clock(now, tz):
    # Keep tz=None for OS-local calendar arithmetic. The offset returned by
    # astimezone() for today might be wrong at an earlier DST boundary.
    if isinstance(now, datetime):
        if tz is None and now.tzinfo and now.utcoffset() is not None:
            tz = now.tzinfo
        if now.tzinfo is None:
            now = now.replace(tzinfo=tz)
        now = now.timestamp()
    local = datetime.now(tz) if now is None else datetime.fromtimestamp(now, tz)
    return (local if tz is not None else local.astimezone()), tz


def local_date(ts: float, *, tz: tzinfo | None = None) -> date:
    return datetime.fromtimestamp(ts, tz).date()


def _at(day, hour, tz):
    return datetime.combine(day + timedelta(days=hour // 24), time(hour % 24), tzinfo=tz).timestamp()


def day_bounds(day: date, *, tz: tzinfo | None = None) -> tuple[float, float]:
    """Midnight to next midnight in local time, not necessarily 86,400 seconds."""
    return _at(day, 0, tz), _at(day, 24, tz)


def history_timestamp(stamp, *, tz=None):
    """Legacy naive ISO strings are local wall time. Honor any explicit offset."""
    if not isinstance(stamp, str) or not 16 <= len(stamp) <= 40:
        return None
    try:
        parsed = datetime.fromisoformat(stamp.removesuffix("Z") + ("+00:00" if stamp.endswith("Z") else ""))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=tz)
        value = parsed.timestamp()
        # Nonexistent local times in a spring-forward gap cannot be evidence.
        if datetime.fromtimestamp(value, parsed.tzinfo).replace(tzinfo=None) != parsed.replace(tzinfo=None):
            return None
        return value
    except (ValueError, OverflowError, OSError, TypeError):
        return None


_ONE = timedelta(days=1)
_WEEK = timedelta(days=7)
_NUMBER = r"(?:[0-9]{1,2}|[一二两兩三四五六七八九十]{1,3})"
_ROLLING = {"几": 3, "幾": 3, "数": 3, "數": 3, "few": 3, "one": 1, "two": 2, "three": 3}
_DIGITS = {s: n for n, s in enumerate("零一二三四五六七八九")}
_DIGITS.update({"两": 2, "兩": 2})


def _number(text):
    if text.isascii():
        return int(text)
    if "十" in text:
        tens, _, units = text.partition("十")
        return (1 if not tens else _DIGITS[tens]) * 10 + (_DIGITS[units] if units else 0)
    return _DIGITS[text]


_DAYS = {
    -3: "大前天 一昨昨日",
    -2: "前天 前天儿 一昨日 おととい おとつい day-before-yesterday",
    -1: "昨天 昨天儿 昨日 昨儿 きのう yesterday",
    0: "今天 今日 今儿 きょう today",
    1: "明天 明日 あした tomorrow",
    2: "后天 明後日 あさって day-after-tomorrow",
}
_RELATIVE = {key.replace("-", " "): n for n, words in _DAYS.items() for key in words.split()}
_SHORT = {
    "前晚": (-2, "night"), "一昨晩": (-2, "night"), "一昨夜": (-2, "night"),
    "昨晚": (-1, "night"), "昨夜": (-1, "night"), "昨晩": (-1, "night"), "ゆうべ": (-1, "night"),
    "last night": (-1, "night"), "昨早": (-1, "morning"),
    "今早": (0, "morning"), "今晨": (0, "morning"), "今朝": (0, "morning"),
    "今晚": (0, "evening"), "今晩": (0, "evening"), "今夜": (0, "night"), "tonight": (0, "night"),
    "this morning": (0, "morning"), "this afternoon": (0, "afternoon"), "this evening": (0, "evening"),
}
_PARTS = {
    "dawn": (0, 6, "凌晨 未明 明け方"),
    "morning": (6, 12, "早上 早晨 早间 上午 午前 朝 morning"),
    "noon": (11, 14, "中午 正午 昼 noon"),
    "afternoon": (12, 18, "下午 午後 afternoon"),
    "dusk": (17, 19, "傍晚 夕方"),
    "evening": (18, 24, "晚上 晚间 晚 晩 evening"),
    "night": (18, 28, "夜里 夜間 夜 night"),
    "late": (22, 28, "深夜 半夜 夜中 真夜中"),
}
_PART = {word: key for key, (_, _, words) in _PARTS.items() for word in words.split()}
_WEEKDAY = {word: i for i, words in enumerate((
    "一 1 月 monday", "二 2 火 tuesday", "三 3 水 wednesday",
    "四 4 木 thursday", "五 5 金 friday", "六 6 土 saturday", "日 天 7 sunday",
)) for word in words.split()}
_WEEKDAY_EN = r"(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday)"


def _choice(keys):
    return "(?:" + "|".join(re.escape(k) for k in sorted(keys, key=len, reverse=True)) + ")"


# Parse whole calendar expressions, longest first. This preserves the day in
# "上星期三" and the month in "上个月十五号" rather than broadening their scope.
_WHEN = re.compile(
    rf"(?P<absolute>(?P<year>[12][0-9]{{3}})[-/.](?P<month>\d{{1,2}})[-/.](?P<day>\d{{1,2}})(?!\d))"
    rf"|(?P<ymd>(?:(?P<yr>[12][0-9]{{3}})年)?(?P<mo>{_NUMBER})月(?P<dd>{_NUMBER})[日号])"
    rf"|(?P<short>{_choice(_SHORT)})(?![a-z])"
    rf"|(?P<relative>{_choice(_RELATIVE)})(?![a-z])"
    rf"|(?P<ago>{_NUMBER})(?:天|日)(?:之)?前|(?P<ago_en>\b\d{{1,2}}) days? ago\b"
    rf"|(?P<nrecent>(?:近|过去|最近这?|这|直近|過去|ここ|この)(?:的|の)?"
    rf"(?P<num>{_NUMBER}|[几幾数數])[个個]?(?P<unit>星期|礼拜|週間|周|週|天|日|[ヶヵ箇かカ]?月)(?:間|以来|之内)?)"
    r"|(?P<enrecent>\b(?:last|past|recent) (?P<num_en>\d{1,2}|one|two|three|few) (?P<unit_en>days?|weeks?|months?)\b)"
    r"|(?P<past_month>\bpast month\b)"
    r"|(?P<recent>最近(?:的|の)?(?:一阵子?|一段时间|这阵子?|しばらく)|"
    r"这阵子?|前几天|这段时间|ここしばらく|\b(?:recently|lately)\b|最近)"
    rf"|(?P<months>上上个?月|上(?:一个|个)?月|这个?月|本月|先々月|先月|今月|\bmonth before last\b|\blast month\b|\bthis month\b)"
    rf"(?:(?:的|の)?(?P<monthday>{_NUMBER})[日号])?"
    r"|(?P<weeks>(?P<weeklead>上上个?|上个?|这[个]?|本|下个?)?(?:星期|礼拜|周)(?P<weekday>一(?!起|块|同|緒)|[二三四五六日天1-7末])?)"
    r"|(?P<jpweek>先々週|先週|今週|来週|前の週|前々週|週末)(?:の?(?P<jpday>[月火水木金土日]曜(?:日)?|週末|末))?"
    r"|(?P<jpweekday>[月火水木金土日]曜(?:日)?)"
    rf"|(?P<enweek>\b(?:week before last|(?:(?P<enlead>last|this|next|previous) )?"
    rf"(?:weekend|week(?: (?:on )?{_WEEKDAY_EN})?|{_WEEKDAY_EN}))\b)",
    re.I,
)
_DAY_PART = re.compile(rf"\s*(?:的|の|at |in the )?(?P<word>{_choice(_PART)})(?![a-z])", re.I)
_SCOPE = re.compile(r"(?<=[\u3040-\u30ff\u3400-\u9fff0-9])\s+(?=[\u3040-\u30ff\u3400-\u9fff0-9])")


def _month(day, shift):
    years, month = divmod(day.month - 1 + shift, 12)
    return date(day.year + years, month + 1, 1)


def _calendar(match, today):
    """Return local [first, after) dates, calendar kind and optional preset hour range."""
    g = match.groupdict()
    if g["absolute"] or g["ymd"]:
        year = int(g["year"] or g["yr"] or today.year)
        start = date(year, _number(g["month"] or g["mo"]), _number(g["day"] or g["dd"]))
        if not (g["year"] or g["yr"]) and start > today:
            start = start.replace(year=year - 1)
        return start, start + _ONE, "day", ""
    if g["relative"] or g["short"] or g["ago"] or g["ago_en"]:
        part = ""
        if g["short"]:
            days, part = _SHORT[g["short"]]
        elif g["relative"]:
            days = _RELATIVE[g["relative"]]
        else:
            days = -_number(g["ago"] or g["ago_en"])
        start = today + days * _ONE
        return start, start + _ONE, "day", part
    if g["nrecent"] or g["enrecent"] or g["recent"] or g["past_month"]:
        end = today if g["recent"] == "前几天" else today + _ONE
        if g["recent"]:
            count = 3 if g["recent"] == "前几天" else 14
        else:
            amount = g["num"] or g["num_en"] or "one"
            count = _ROLLING.get(amount) or _number(amount)
            unit = g["unit"] or g["unit_en"] or "month"
            if unit.endswith("月") or unit.startswith("month"):
                if not 1 <= count <= 3:
                    raise ValueError("unsupported month span")
                # Count backwards from the exclusive end so today is included
                # consistently with rolling day/week requests. Clamp at month end.
                base = _month(end, -count)
                last = monthrange(base.year, base.month)[1]
                return base.replace(day=min(end.day, last)), end, "recent", ""
            if unit not in {"天", "日", "day", "days"}:
                count *= 7
        if not 1 <= count <= 93:
            raise ValueError("unsupported duration")
        return end - count * _ONE, end, "recent", ""
    if g["months"]:
        shift = -2 if g["months"].startswith(("上上", "先々", "month before")) else (
            -1 if g["months"].startswith(("上", "先", "last")) else 0)
        first = _month(today, shift)
        if g["monthday"]:
            start = first.replace(day=_number(g["monthday"]))
            return start, start + _ONE, "day", ""
        return first, _month(first, 1), "month", ""

    day = g["weekday"] or g["jpday"] or g["jpweekday"] or ""
    lead = g["weeklead"] or g["jpweek"] or g["enlead"] or ""
    if g["enweek"]:
        word = g["enweek"].split()[-1]
        day = "末" if word == "weekend" else word if word in _WEEKDAY else ""
        if g["enweek"] == "week before last":
            lead = "上上"
    if g["jpweek"] == "週末":
        lead, day = "", "末"
    if not lead and not day:
        raise ValueError("unqualified week")
    shift = (-2 if lead.startswith(("上上", "先々", "前々")) else
             -1 if lead.startswith(("上", "先", "前", "last", "previous")) else
             1 if lead.startswith(("下", "来", "next")) else 0)
    monday = today - timedelta(days=today.weekday()) + shift * _WEEK
    if not day:
        return monday, monday + _WEEK, "week", ""
    weekend = day in ("末", "週末")
    offset = 5 if weekend else _WEEKDAY[day if day.isascii() else day[0]]
    start = monday + offset * _ONE
    if not lead and start > today:
        start -= _WEEK
    return start, start + (2 if weekend else 1) * _ONE, "weekend" if weekend else "day", ""


def _clean(text):
    return _SCOPE.sub("", " ".join(unicodedata.normalize("NFKC", text[:512]).casefold().split()))


def _parse(clean, today, tz):
    found = []
    for m in _WHEN.finditer(clean):
        # A standalone 周 (including the family name) or "week" gives no date.
        if m[0] in ("周", "星期", "礼拜", "week"):
            continue
        if m["relative"] and m[0].isascii() and m.start() and clean[m.start()-1].isalpha():
            continue
        first, after, kind, part = _calendar(m, today)
        end = m.end()
        if kind == "day" and not part and (word := _DAY_PART.match(clean, end)):
            part = _PART[word["word"]]
            end = word.end()
        if part:
            start_hr, end_hr, _ = _PARTS[part]
            start_ts, end_ts = _at(first, start_hr, tz), _at(first, end_hr, tz)
        else:
            start_ts, end_ts = _at(first, 0, tz), _at(after, 0, tz)
        window = TimeWindow(start_ts, end_ts, clean[m.start():end].strip(), kind, part)
        if found:
            prior, pos, stop = found[0]
            if len(found) > 1 or start_ts < prior.start_ts or not re.fullmatch(
                    r"\s*(?:至|到|から|through|to|[-~–])\s*", clean[stop:m.start()]):
                return None
            window = TimeWindow(prior.start_ts, end_ts, clean[pos:end], "recent")
        found.append((window, m.start(), end))
    return found[-1][0] if found else None


def parse_time_window(text: str, *, now: float | datetime | None = None,
                      tz: tzinfo | None = None) -> TimeWindow | None:
    """Resolve an explicit local date or interval. Never broadens an invalid or ambiguous date."""
    if not isinstance(text, str) or not text:
        return None
    try:
        current, zone = _clock(now, tz)
        return _parse(_clean(text), current.date(), zone)
    except (KeyError, ValueError, OverflowError, OSError):
        return None


# The date parser is shared with the watch archive. Only explicit, owner-authored
# questions about conversation grant the separate chat-history lookup.
_NO_RECALL = re.compile(
    r"(?:别|不(?:要|用|许|准)|禁止|无需).{0,9}(?:翻|查|搜|提|找|回忆|引用|回想|复述|检索|回答)|"
    r"忘掉|忘记|删掉|删除|不再提|查天气|天气预报|(?:提醒|到时叫)我|"
    r"翻译|假如|假设|模拟|举例|(?:(?<!其)他|她|它|别人|访客|其他人|你们|老师|朋友)(?:们)?.{0,6}(?:说|问|聊|谈|告诉)|"
    r"彼女?が(?:言|話)|翻訳|\b(?:he|she|they|translate|pretend|suppose)\b|"
    r"忘れて|消して|ないで|調べない|思い出さない|リマインド|"
    r"\b(?:do not|don['’]t|forget|delete|remind me|never|weather forecast)\b", re.I,
)
_TRANSCRIPT = re.compile(
    r"聊天记录|会话记录|对话记录|翻.{0,6}(?:聊天|对话)|原话|逐字|复述|会話履歴|チャット履歴|発言を引用|"
    r"\b(?:chat history|conversation history|old messages|exact words|quote (?:me|my))\b", re.I,
)
_VIEWING = re.compile(
    r"(?:一起|我们|我俩|你陪我|和我|咱俩)?(?:追|看|播)(?:过|完|到|了|的|得|什么|哪|啥|番|电影|动画|剧)|"
    r"一起看|同看|追番|观影|我对.{1,24}怎么看|何を(?:見|観)|(?:一緒に|アニメを?)(?:見|観)|"
    r"\b(?:watched|watching|did (?:we|i) watch|which episode)\b", re.I,
)
_TALK = re.compile(
    r"(?:我们|我俩|咱们|咱俩|我跟你|我和你|我对你|我|跟你|和你|跟我|和我).{0,14}(?:说|问|提(?:过|起|到|了)|聊|讲|谈|发给|告诉|讨论)|"
    r"(?:聊|谈|讨论)(?:天|什么|到|过|了|的|啥)|(?:说|问|讲|提|聊)(?:过|了|到)(?:些|过)?(?:什么|啥)|"
    r"(?:说|提|聊)(?:过|到|起).{0,20}(?:什么|哪|怎么|来着)|你(?:是)?(?:怎么)?(?:回答|回复|问我|跟我说)|"
    r"聊天|会话|对话|話し|話をした|話題|喋っ|話した|言っ|聞い|会話|チャット|やりとり|発言|"
    r"\b(?:talk(?:ed|ing)?|say|said|ask(?:ed)?|discuss(?:ed)?|chat(?:ted|s)?|mention(?:ed)?|"
    r"tell you|told you|messages?|conversations?)\b", re.I,
)
_ASK = re.compile(
    r"[?？]|吗|什么|啥|怎么|谁|几号|哪|么|多少|来着|还记得|记不记|"
    r"翻翻?|检索|回看|查找|查查|搜搜|搜一下|回顾|搜索|回想|找找|帮我找|查一下|找一下|复述|总结|回忆|告诉我.{0,12}(?:聊|说的)|"
    r"何|なに|どこ|どれ|どう|だっけ|覚え|教えて|思い出して|振り返|まとめて|"
    r"\b(?:what|who|where|when|did i|did we|do you remember|recall|find|search|look up|summari[sz]e)\b", re.I,
)


# A mention of a conversation can be about someone else's chat, a news item
# or a proposal for what to discuss next. It grants no transcript access.
_OUTSIDE = re.compile(
    r"(?:微信|qq群|群聊|群里|群組|短信|邮件|私信|直播间|社交平台|会社|職場|グループ|discord|slack|whatsapp)"
    r".{0,12}(?:聊天|会话|对话|聊|说|チャット|会話|chat|messages?)|"
    r"(?:新闻|记者|市长|总统|网友|大家|他们|她们|老师|朋友|同事|角色|主播|博主|媒体|报道|网上|弹幕|评论区)"
    r".{0,8}(?:说|聊|问|讨论|讲|谈|提到)|"
    r"(?:ニュース|新聞|記者|先生|友達|みんな|彼ら|登場人物).{0,12}(?:発言|言|話|会話)|"
    r"\b(?:they|the [a-z]+|our friends?|my friends?|everyone|people|others|news)\s+"
    r"(?:say|said|mention|ask|discuss|talk|chat)|\b(?:group chat|social media|press conference)\b", re.I,
)
_PLAN = re.compile(
    r"明天|后天|下(?:个)?(?:周|星期|礼拜|月)|明日|あした|来週|来月|"
    r"我想(?:跟你|和你)?(?:问|说|聊)|请问|问一下|接下来.{0,6}聊|要不要聊|打算聊|想聊|可以聊|"
    r"(?:今天|今晚|这周|本周|这个月).{0,8}(?:聊聊|聊点|聊些|聊什么|聊啥|要聊)|"
    r"話そう|何を話す|話しましょう|"
    r"\b(?:tomorrow|next (?:week|month)|should we|can we|shall we|want to|will we|let['’]s)\b", re.I,
)


def _date_words(clean):
    return any(m[0] not in ("周", "星期", "礼拜", "week") for m in _WHEN.finditer(clean))


def skip_undated_recall(text):
    """A dated request that failed its own checks must not retry across all time."""
    return _date_words(_clean(text))


def dated_history_request(text: str) -> bool:
    """A time-qualified request for chat evidence, not a plan or a viewing question."""
    if not isinstance(text, str) or len(text) > 512:
        return False
    clean = _clean(text)
    if not _ASK.search(clean) or _NO_RECALL.search(clean):
        return False
    if _OUTSIDE.search(clean) or _PLAN.search(clean) or re.fullmatch(r'[「『“"].*[」』”"][。.!?]*', clean):
        return False
    if not _TRANSCRIPT.search(clean):
        if not _TALK.search(clean) or _VIEWING.search(clean):
            return False
        if _ELAPSED.search(clean) and re.search(r"最近一次|多久|多长时间|几天没|いつぶり|how long", clean):
            return False
    # An invalid or ambiguous date still must not fall back to undated quotes.
    return _date_words(clean)


_ELAPSED = re.compile(
    r"(?:多久|几天|多长时间|多少天|几个小时)(?:没再?|没有|不曾)(?:和你|跟你|跟我|跟咱)?(?:说|聊|见|来|联系)|"
    r"(?:上次|上回|上一次|最后一次|最近一次).{0,10}(?:聊天|说话|发言|找你|联系)|"
    r"(?:距|隔|过了|没聊).{0,10}(?:多久|多长|几天|多久没)|"
    r"何日ぶり|いつぶり|どのくらいぶり|最後に話|前に話したのは|"
    r"\b(?:how long since|how long (?:has it been|ago)|last time we (?:spoke|talked|chatted)|when did we last)\b", re.I,
)


def _period(hour):
    if hour < 5:
        return "凌晨"
    if hour < 9:
        return "早晨"
    if hour < 11:
        return "上午"
    if hour < 14:
        return "中午"
    if hour < 18:
        return "下午"
    if hour < 22:
        return "晚上"
    return "深夜"


def _weekday(day):
    return "周" + "一二三四五六日"[day.weekday()]


def _duration(seconds):
    if seconds < 60:
        return "不到1分钟"
    days, remainder = divmod(int(seconds) // 60, 1440)
    hours, minutes = divmod(remainder, 60)
    return "约" + "".join(f"{n}{u}" for n, u in ((days, "天"), (hours, "小时"), (minutes, "分钟")) if n)


def _window_text(window, zone):
    start = datetime.fromtimestamp(window.start_ts, zone)
    last = datetime.fromtimestamp(window.end_ts - 1, zone)
    if window.part:
        end = datetime.fromtimestamp(window.end_ts, zone)
        return f"{start:%Y-%m-%d %H:%M} 至 {end:%Y-%m-%d %H:%M}前"
    if start.date() == last.date():
        return f"{start:%Y-%m-%d} {_weekday(start)}"
    return f"{start:%Y-%m-%d} 至 {last:%Y-%m-%d}"


def _gap_note(query, current, zone, ref, scope):
    """A past message is evidence of a turn, not presence, absence or continuous attention."""
    from .chat_history_manager import previous_owner_time
    from .jikimao_memory import exclusion_filter
    from .memory_scope import current_role

    explicit = _ELAPSED.search(query[:512])
    missing = "本会话缺少可核对的上次发言时间，不猜间隔。" if explicit else ""
    if (not isinstance(ref, (tuple, list)) or len(ref) != 3 or ref[0] != current_role()
            or not isinstance(ref[1], str) or not ref[1] or (scope and tuple(scope) != tuple(ref[:2]))):
        return missing
    try:
        excluded = exclusion_filter()
        if excluded(query):
            return ""
        stamp = previous_owner_time(*ref, excluded=excluded, tz=zone)
    except (OSError, ValueError, TypeError, RecursionError):
        return missing
    if stamp is None or stamp > current.timestamp():
        return missing
    last = datetime.fromtimestamp(stamp, zone)
    delta = current.timestamp() - stamp
    midnight = current.date() != last.date()
    if not explicit and not midnight and delta < 1800:
        return ""
    changed = "，已跨日" if midnight else ""
    return f"本会话上一条本人发言在{last:%Y-%m-%d %H:%M}{changed}，相隔{_duration(delta)}。"


def time_context(query: str = "", *, ref=None, scope=None, allow_history=True, now=None, tz=None) -> str:
    """Short model-only context. Auto turns and strangers need only the local clock."""
    current, zone = _clock(now, tz)
    offset = current.strftime("%z")
    text = f"\n【本机时间】{current:%Y-%m-%d} {_weekday(current)} {current:%H:%M} {_period(current.hour)} UTC{offset[:3]}:{offset[3:5]}。"
    if allow_history and isinstance(query, str) and query:
        window = parse_time_window(query, now=current.timestamp(), tz=zone)
        if window and window.label not in ("今天", "今日", "today") and (
                window.kind != "recent" or dated_history_request(query)):
            text += f"「{window.label}」按{_window_text(window, zone)}理解。"
        if ref is not None or _ELAPSED.search(query[:512]):
            text += _gap_note(query, current, zone, ref, scope)
    return text + "仅在相关时自然提及。不据此推测主人行踪、彼此见面或等待。"
