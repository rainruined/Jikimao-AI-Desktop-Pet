"""One authorized desktop effect, then a reply without any callable tools."""
from loguru import logger

from ..conversation_language import current_language
from ..desktop_controls.commands import LocalCommand
from ..desktop_controls.feedback import desktop_lines, feedback
from ..local_reply_language import site_question


_OPEN = {"open_app", "open_local_path", "open_url", "search_web"}
ACTIONS = _OPEN | {
    "confirm_pending_action", "cancel_pending_action", "browser_control",
    "close_app", "type_text", "press_hotkey",
}
_UNKNOWN = ("結果が確認できないよ。画面を見てみてね。", "我没能确认操作结果，请看一下窗口。")
_CONTROL_RECEIPTS = {
    "close_app": {
        "已请求关闭该窗口，请留意保存提示。": "ウィンドウを閉じるように頼んだよ。保存の確認に気をつけてね。",
        "已向核对过的进程发出终止请求。": "確認したプロセスに終了を要求したよ。",
        "「管理窗口、浏览器标签页和应用」未开启，未关闭应用。": "ウィンドウ操作がオフなので、閉じてないよ。",
    },
    "press_hotkey": {
        "已按下指定快捷键。": "指定されたキーを押したよ。",
        "键盘控制已在设置中关闭，这次没有操作。": "キーボード操作がオフなので、キーを押してないよ。",
    },
}


def first_action(calls):
    """Never execute a second launch, even within one parallel request."""
    for call in calls:
        name = call.get("name") if isinstance(call, dict) else call.function.name
        if name in ACTIONS:
            return name, call


def receipt(status):
    """Never put raw tool arguments or executor diagnostics into spoken text."""
    name = status.get("tool_name")
    if name not in ACTIONS or status.get("status") not in ("completed", "error"):
        return None
    text = str(status.get("content", "")).removeprefix("Error: ")
    failed = status["status"] == "error"
    if status.get("pending"):
        if question := site_question(text):
            return question["ja"], question["zh"]
        return "このサイトを開く？", "要打开这个网站吗？"
    if name == "cancel_pending_action":
        return ("取り消せなかったよ。", "这次没能取消。") if failed else ("取り消したよ。", "已取消操作。")
    if name in _CONTROL_RECEIPTS:
        # These controls can return diagnostics containing window titles or
        # process names. Only known, public result strings belong in a reply.
        if lines := desktop_lines(text):
            return lines[0], text
        if ja := _CONTROL_RECEIPTS[name].get(text):
            return ja, text
        return _UNKNOWN
    if name in {"open_app", "open_local_path", "browser_control", "type_text"}:
        return feedback(LocalCommand(name), {"type": "error" if failed else "text", "text": text})
    if failed:
        return "サイトを開けなかったよ。", "这次没能打开网页。"
    if name == "search_web":
        return "検索結果をブラウザーで開くように頼んだよ。", "我让浏览器打开搜索结果啦。"
    return "ブラウザーにページを開くように頼んだよ。", "我让浏览器打开网页啦。"


def _text_only(messages):
    clean = []
    for message in messages:
        parts = message.get("content")
        if message.get("role") == "user" and isinstance(parts, list):
            parts = [p for p in parts if p.get("type") == "text"]
            if not parts:
                continue
            message = {**message, "content": parts}
        clean.append(message)
    return clean


async def run(agent, llm, messages, mode, action):
    """Consume a single executor result. Only its reply may be retried."""
    name, call = action
    terminal = None
    try:
        async for update in agent._tool_executor.execute_tools(tool_calls=[call], caller_mode=mode):
            if update.get("type") == "final_tool_results":
                break
            if update.get("status") in ("completed", "error"):
                terminal = update
            yield update
    except Exception as exc:
        logger.warning("桌面工具未正常返回 ({})", type(exc).__name__)
    if not terminal:
        # The OS might already have received the request. Never dispatch again.
        ident = call.get("id") if isinstance(call, dict) else call.id
        yield {"type": "tool_call_status", "status": "error", "tool_name": name,
               "tool_id": ident, "content": _UNKNOWN[1]}
    pair = receipt(terminal) if terminal else _UNKNOWN
    pair = pair or _UNKNOWN
    emitted = False
    if (name in _OPEN and terminal and terminal.get("status") == "completed"
            and not terminal.get("pending")):
        # Reuse the pinned model, without tool arguments, tool schemas or a
        # second copy of the original microphone recording and screenshot.
        system = (agent._system + "\n本轮本机操作的实际结果是「" + pair[1] + "」。"
                  "自然地告诉用户结果，并继续回答原问题。不重复操作、不输出工具参数。"
                  "请求启动不代表已经看见窗口或网页内容。")
        try:
            async for chunk in llm.chat_completion(_text_only(messages), system, tools=None):
                if isinstance(chunk, dict) and chunk.get("type") == "text_delta":
                    chunk = chunk.get("text")
                if not isinstance(chunk, str) or (not chunk.strip() and not emitted):
                    continue
                if chunk == "__API_NOT_SUPPORT_TOOLS__" or chunk.startswith((
                        "这次没有收到有效回复", "这次工具请求不完整", "本机模型响应超时",
                        "模型连接失败", "模型请求失败", "模型请求已限流", "当前服务暂时")):
                    break
                emitted = True
                yield chunk
        except Exception as exc:
            logger.warning("打开后的回复暂时不可用 ({})", type(exc).__name__)
    if not emitted:
        from .bilingual import tagged_receipt
        yield tagged_receipt(pair, current_language())
