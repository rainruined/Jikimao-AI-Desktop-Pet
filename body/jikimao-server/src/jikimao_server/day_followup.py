"""Resolve a short 'that day' follow-up from recent owner questions only."""
import re
import unicodedata

from . import chat_history_manager as history
from . import companion_time as clock
from . import watch_archive, watch_recall
from .jikimao_memory import exclusion_filter


_CUE = re.compile(r"那一天|那天|那个晚上|那晚|当晚|あの日|その日|その夜|あの夜|\bthat (?:day|night)\b", re.I)
_NIGHT = re.compile(r"晚|夜|night", re.I)
_HISTORY = re.compile(
    r"什么|怎么|哪些|哪个|多少|几[集次部]|哪儿|哪里|哪[一几]?集|怎么说|说过|说的|提过|聊过|"
    r"吐槽|记得|回顾|原话|名场面|有没有|还看|谁|是啥|啥|てた|何|どう|覚え|"
    r"\b(?:what|which|quote|remember|discuss)\b", re.I)
_CHAT_ONLY = re.compile(r"聊天记录|对话记录|会话记录|聊天里|聊天时|会話履歴|チャット|chat history", re.I)
_SKIP = re.compile(
    r"不要|不用|别再|别提|假如|假设|比如|举例|翻译|不许|忘记|忘掉|清除|删除|提醒我|"
    r"星期几|礼拜几|几月几号|周几|何曜日|打开|关掉|关闭|启动|帮我搜|联网|屏幕|发给|https?://|[{}\n\r<>]|翻訳|例文|送って|"
    r"\b(?:translate|forget|send|forward|delete|don't|example|pretend)\b", re.I)
_LIMIT = 10 * 60


def _cue(text):
    if not isinstance(text, str) or not 1 <= len(text) <= 200:
        return None
    plain = watch_archive._outside_title(text)
    if (not _HISTORY.search(plain) or _SKIP.search(plain) or watch_recall._LIVE_REFERENCE.search(plain)
            or clock._OUTSIDE.search(plain) or clock._NO_RECALL.search(plain) or clock._PLAN.search(plain) or _CUE.search(plain) is None):
        return None
    # Never edit a title in brackets or a quoted command.
    matches = list(_CUE.finditer(text))
    if len(matches) != 1 or re.search(r'[“”"]', text):
        return None
    return matches[0]


def _bind(text, *, day, watch, now):
    cue = _cue(text)
    if cue is None:
        return None
    local = day + ("夜里" if _NIGHT.search(cue[0]) else "")
    plain = watch_archive._outside_title(text)
    use_watch = watch and not _CHAT_ONLY.search(plain)
    if use_watch and not watch_recall._MEDIA.search(plain) and watch_recall._TALK.search(plain):
        local += "看番时"
    linked = text[:cue.start()] + local + text[cue.end():]
    slot = clock.parse_time_window(watch_archive._outside_title(linked), now=now)
    if not slot or slot.kind != "day" or clock.local_date(slot.start_ts).isoformat() != day:
        return None
    if watch_recall.is_watch_recall(linked, now=now):
        return linked, True
    if not use_watch and clock.dated_history_request(linked):
        return linked, False
    return None


def resolve(text, *, ref, now):
    """Return the original query for normal chat, None to request a date, or a scoped query.

    The only material inherited is a local day and whether the question is
    about viewing. Previous messages never enter the evidence or command.
    """
    if not isinstance(text, str) or not _CUE.search(text[:200]):
        return text
    normalized = unicodedata.normalize("NFKC", text).strip()
    if _cue(normalized) is None or clock.parse_time_window(watch_archive._outside_title(normalized), now=now):
        return text
    # Only recognise a request to view past evidence. "那天为什么这么难过"
    # must remain personal conversation, with no extra retrieval.
    today = clock.local_date(now).isoformat()
    if not any(_bind(normalized, day=today, watch=flag, now=now) for flag in (True, False)):
        return text
    if not ref:
        return None
    excluded = exclusion_filter()
    if excluded(normalized):
        return None
    previous = history.recent_time_questions(*ref, now=now, seconds=_LIMIT, excluded=excluded)
    pending = []
    for body, when in previous:
        if _cue(body) is not None:
            pending.append((body, when))
            continue
        date = clock.parse_time_window(watch_archive._outside_title(body), now=when)
        if not date or date.kind != "day" or date.start_ts > when or _SKIP.search(body):
            return None
        watch = watch_recall.is_watch_recall(body, now=when)
        if not watch and not clock.dated_history_request(body):
            return None
        day = clock.local_date(date.start_ts).isoformat()
        for line, stamp in [*reversed(pending), (normalized, now)]:
            result = _bind(line, day=day, watch=watch, now=stamp)
            if not result:
                return None
            linked, watch = result
        return linked
    return None
