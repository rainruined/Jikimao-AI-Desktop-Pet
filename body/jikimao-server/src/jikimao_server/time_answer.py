"""Strict, single-question clock replies for Japanese speech and Chinese captions."""
from datetime import timedelta
import re
import unicodedata

from .companion_time import _clock


_OFFSETS = {
    -2: ("前天", "一昨日", "おととい", "the day before yesterday"),
    -1: ("昨天", "昨日", "きのう", "yesterday"),
    0: ("今天", "今日", "きょう", "today", "现在", "今儿", "今", "it"),
    1: ("明天", "明日", "あした", "あす", "tomorrow"),
    2: ("后天", "明後日", "あさって", "the day after tomorrow"),
}
_SHIFT = {word: n for n, group in _OFFSETS.items() for word in group}

_TRADITIONAL = str.maketrans("現幾點鐘號週報時", "现几点钟号周报时")
_CJK_LEAD = re.compile(
    r"^(?:(?:极其猫|小猫|猫猫|ねえ|ねぇ|あの|すみません)[、,]?)?"
    r"(?:(?:请问|请你?告诉我|麻烦你告诉我|告诉我|能不能告诉我|可以告诉我|帮我看一下|帮我看下)[、,]?)?"
)
_TIME = re.compile(
    r"(?:(?:现在|这会儿|本地现在|现在本地),?(?:是)?几点(?:钟|几分(?:几秒)?)?了?|"
    r"几点(?:钟)?了|现在的?时间(?:是?多少|是?几点)?|现在是什么时间|报个时|报一下时间)(?:呀|啊|啦|呢|吗|喵)?"
    r"|(?:今|いま|現在)(?:は|って)?[、,]?(?:何時(?:何分(?:何秒)?)?|なんじ(?:なんぷん(?:なんびょう)?)?)"
    r"(?:ですか|なの|だっけ|かな|か|かにゃ)?"
    r"|(?:今|いま|現在)の(?:時間|時刻)(?:は|を教えて(?:ください)?|を教えてくれる)?"
)
_ZH_DATE = re.compile(
    r"(?P<when>前天|昨天|今天|今儿|今日|明天|后天|现在)?(?:是|的)?"
    r"(?:(?P<weekday>星期几|周几|礼拜几)|几月几[日号]|几号|几日|什么日期|日期(?:是什么|是几号)?)"
    r"(?:了|呀|啊|啦|呢|吗|来着|喵){0,2}"
)
_JA_DATE = re.compile(
    r"(?P<when>一昨日|おととい|昨日|きのう|今日|きょう|今|明日|あした|あす|明後日|あさって)(?:は|って|の)?[、,]?"
    r"(?:(?P<weekday>何曜日|何曜|なんようび)|何月何日|何日|なんがつなんにち|なんにち|日付)"
    r"(?:ですか|でしたか|だったっけ|だっけ|かな|なの|は|を教えて(?:ください)?|か)?"
)
_EN_LEAD = re.compile(r"^(?:(?:can|could|would) you (?:please )?)?(?:please )?(?:tell me )?")
_KO_DAYS = {"그저께": -2, "어제": -1, "오늘": 0, "내일": 1, "모레": 2}
_KO_TIME = re.compile(
    r"(?:지금|현재)?몇시(?:몇분(?P<seconds>몇초)?)?(?:야|예요|에요|인가요|죠|니)?"
    r"|(?:지금|현재)시간(?:을)?알려(?:줘|주세요)"
)
_KO_DATE = re.compile(
    r"(?P<when>그저께|어제|오늘|내일|모레)(?:은|는|이|가)?"
    r"(?:(?:(?P<weekday>무슨요일)|(?:몇월)?며칠)(?:이야|이니|이에요|인가요|이죠|이었어|이었어요|이었나요)?"
    r"|날짜(?:가어떻게돼(?:요)?|를?알려(?:줘|주세요)))"
)
_EN_TIME = re.compile(
    r"(?:what(?: is|'s) (?:the )?(?:current |local )?time|what time (?:is it|it is)|"
    r"(?:the )?(?:current|local) time|the time)(?: (?:right )?now)?"
)
_EN_DATE = re.compile(
    r"(?:what(?:'s| is| was| will)(?: (?:the )?date(?: be)?)? (?P<pos>yesterday|today|tomorrow)(?:'s date| be)?"
    r"|what (?P<kind>day of the week|weekday|day|date) (?:is|was|will) "
    r"(?P<when>yesterday|today|tomorrow|the day before yesterday|the day after tomorrow|it)(?: be)?"
    r"(?: (?P<relative>yesterday|today|tomorrow))?"
    r"|(?:what(?:'s| is) )?(?:the date|today's date))"
)


def _question(text):
    """Only full utterances. Preserve quotation marks, inner punctuation and English word boundaries."""
    if (not isinstance(text, str) or not 0 < len(text) <= 96
            or any(unicodedata.category(ch) in {"Cc", "Cf", "Cs", "Zl", "Zp"} for ch in text)):
        return None
    line = unicodedata.normalize("NFKC", text).strip().casefold().replace("’", "'")
    line = re.sub(r"[.。?]$", "", line).strip()
    if line.isascii():
        clean = " ".join(line.split())
        clean = _EN_LEAD.sub("", clean).removesuffix(", please").removesuffix(" please")
        if clean in {"the time", "the date"} and "tell me" not in line:
            return None
        if _EN_TIME.fullmatch(clean):
            return "time", 0
        if re.fullmatch(r"what(?: is|'s) the day of the week(?: today)?", clean):
            return "weekday", 0
        if "tell me" in line:
            clean = re.sub(r"^(what (?:day|day of the week|date)) it is$", r"\1 is it", clean)
        if result := _EN_DATE.fullmatch(clean):
            if not result["kind"] and "date" not in clean:
                return None  # "What is tomorrow?" could refer to plans, a holiday, etc.
            if result["relative"] and result["when"] != "it":
                return None
            when = result["relative"] or result["when"] or result["pos"] or "today"
            return ("weekday" if result["kind"] and result["kind"] != "date" else "date"), _SHIFT[when]
        return None
    clean = _CJK_LEAD.sub("", re.sub(r"\s+", "", line))
    if match := _KO_TIME.fullmatch(clean):
        return ("seconds" if match["seconds"] else "time"), 0
    if match := _KO_DATE.fullmatch(clean):
        return ("weekday" if match["weekday"] else "date"), _KO_DAYS[match["when"]]
    zh = clean.translate(_TRADITIONAL)
    if _TIME.fullmatch(clean) or _TIME.fullmatch(zh):
        return ("seconds" if "秒" in clean or "びょう" in clean else "time"), 0
    if result := _ZH_DATE.fullmatch(zh) or _JA_DATE.fullmatch(clean):
        if not result["when"] and not result["weekday"] and "几月几" not in zh:
            return None
        return ("weekday" if result["weekday"] else "date"), _SHIFT[result["when"] or "今天"]
    return None


def clock_reply(text, *, now=None, tz=None) -> tuple[str, str] | None:
    """Return (spoken Japanese, displayed Chinese), or leave the entire request to normal chat."""
    intent = _question(text)
    if not intent:
        return None
    kind, shift = intent
    try:
        current, _ = _clock(now, tz)
        day = current.date() + timedelta(days=shift)
    except (ValueError, OverflowError, OSError, TypeError):
        return None
    if kind in ("time", "seconds"):
        seconds = kind == "seconds"
        minute = f"{current.minute}分" if seconds or current.minute else "ちょうど"
        second = f"{current.second}秒" if seconds else ""
        hhmm = current.strftime("%H:%M:%S" if seconds else "%H:%M")
        return f"今は{current.hour}時{minute}{second}だよ。", f"现在是 {hhmm} 喵。"
    zh, ja = _OFFSETS[shift][:2]
    if kind == "weekday":
        weekday = day.weekday()
        japanese = "月火水木金土日"[weekday] + "曜日"
        chinese = "星期" + "一二三四五六日"[weekday]
    else:
        japanese = chinese = f"{day.year}年{day.month}月{day.day}日"
    ending = "だったよ。" if shift < 0 else "だよ。"
    return f"{ja}は{japanese}{ending}", f"{zh}是{chinese}喵。"
