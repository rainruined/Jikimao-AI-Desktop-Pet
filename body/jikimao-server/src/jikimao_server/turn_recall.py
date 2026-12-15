"""Resolve a focused question about previous interactions before current-screen evidence."""
from dataclasses import dataclass
import time

from loguru import logger

from .companion_time import dated_history_request, time_context
from .conversation_recall import prompt_window
from .conversation_topics import topic_evidence, topic_question
from .memory_scope import current_role


@dataclass(frozen=True)
class TurnRecall:
    window: tuple
    clock: str
    focus: str = ""  # A focused turn excludes unrelated facts, tools and live screen context.


def prepare_recall(memory, owner_text, *, ref, scope, brief, allow_history, client_uid="", now=None):
    """Runs on a worker thread. All date calculations share one instant, even at midnight."""
    at = time.time() if now is None else now
    valid = all(x is None or (isinstance(x, (list, tuple)) and len(x) == n and x[0] == current_role())
                for x, n in ((ref, 3), (scope, 2)))
    if not valid or (ref and scope and tuple(ref[:2]) != tuple(scope)):
        return TurnRecall(([], ""), time_context(allow_history=False, now=at))
    text = owner_text if allow_history else ""
    focus = ""
    if text:
        if topic_question(text):
            return TurnRecall(([], topic_evidence(text, ref=ref, now=at)),
                              time_context(allow_history=False, now=at), "topics")
        from .day_followup import resolve
        from .watch_recall import is_watch_recall
        try:
            text = resolve(text, ref=ref, now=at)
        except (ValueError, OSError, OverflowError, RecursionError):
            text = None
        if text is None:
            return TurnRecall(([], "“那天”缺少可信的日期。只请主人确认是哪一天，不猜具体经历。"),
                              time_context(allow_history=False, now=at), "clarify")
        if is_watch_recall(text, now=at):
            focus = "watch"
        elif dated_history_request(text):
            focus = "chat"
    clock = time_context(text, ref=ref if not focus else None, scope=scope, allow_history=allow_history, now=at)
    try:
        window = prompt_window(memory, text, ref=ref, scope=scope, brief=brief,
                               allow_recall=allow_history, owner_text=text,
                               watch_recall=focus == "watch", now=at)
    except Exception as exc:
        logger.warning("跳过不可用的会话记录 ({})", type(exc).__name__)
        window = ([], "")
    if focus == "watch":
        window = ([], watch_evidence(text, client_uid, at))
    elif focus == "chat" and not window[1]:
        window = ([], "这段时间的对话没有可核实的原话。请保留空白，不从别的日期拼凑。")
    return TurnRecall(window, clock, focus)


def watch_evidence(query, client_uid, at):
    """A missing or busy archive must not be replaced with unrelated fresh events."""
    from .watch_recall import recall_block
    try:
        found = recall_block(query, client_uid=client_uid, now=at)
    except Exception as exc:
        logger.warning("本轮无法核对追番档案 ({})", type(exc).__name__)
        found = ""
    return found or "这次查不到能核实的共同观看记录。请直接说不确定，不要靠作品知识或猜测填空。"
