"""Bind an owner keyboard request to one local window, field and conversation.

Names, control IDs and draft contents stay inside the desktop worker. Only an
opaque token crosses the boundary between initial selection and execution.
"""
from contextlib import ExitStack
from dataclasses import dataclass, replace
import hashlib
import hmac
import json
import re
import time
import unicodedata

from . import keyboard_fields
from .policy import (
    HOTKEYS, Refused, Window, _ALIASES, _BROWSERS, _CHAT, _CURRENT, _EDITORS, _KEY, _SEND,
    _RISK, _SECRET, _clean, _fold, keyboard_match, named_draft, require, validate,
)

_MISSING = "未找到唯一的目标窗口，请打开指定应用并选中要操作的窗口。"
_CHANGED = "前台窗口或输入焦点已变化，本次操作已取消。"
_RECIPIENT = "请先选中要回复的聊天，确认收件人后重试。"
_FIELD = "无法核对聊天输入框或当前焦点，未发送。"
_EDIT = "请先选中可编辑的普通输入框，避开搜索栏和敏感字段。"
_CONTENT = "未能核对输入的完整内容，未按发送键。"
_DRAFT = "聊天输入框已有草稿，未输入或发送。"
_PARTIAL = "可能已输入部分文字，后续操作已停止，请先核对窗口。"


def _person(name):
    # Never fuzzy-match people, fold look-alikes, or remove a group suffix.
    return unicodedata.normalize("NFC", name.strip())


_GENERIC_CHAT_TITLES = frozenset({
    "messages", "chats", "contacts", "消息", "聊天", "会话", "聊天窗口", "メッセージ", "채팅",
    "主面板", "qq主面板", "qq消息", "qq聊天", "联系人", "通讯录", "好友", "群聊",
    "消息管理器", "设置", "qq设置", "通知", "未读消息", "新消息",
})
_UNREAD = re.compile(r"^(?:\(\d+\+?\)|\[\d+\+?\])\s*|\s*(?:\(\d+\+?\)|\[\d+\+?\])$")


def _generic_caption(title, aliases):
    # Only normalize badges for rejection. Never strip a suffix to match a person.
    label = _UNREAD.sub("", _fold(title)).strip()
    return not label or label in aliases or label in _GENERIC_CHAT_TITLES


def conversation(win, selected, recipient):
    """Accept exact, non-generic chat captions or the app's selected session."""
    aliases = _ALIASES.get(win.app, (win.app,))
    names = {_person(value) for value in selected}
    title = win.title.strip()
    if not _generic_caption(title, aliases):
        for separator in (" - ", " | ", " — ", " · "):
            left, sep, right = title.rpartition(separator)
            if sep and _fold(right) in aliases:
                title = left
                break
            left, sep, right = title.partition(separator)
            if sep and _fold(left) in aliases:
                title = right
                break
        # A bare caption such as "Messages" is insufficient for an unnamed
        # reply. Require an app-marked caption, a selected item or an exact name.
        if title != win.title.strip() or recipient or names:
            names.add(_person(title))
    require(len(names) == 1, _RECIPIENT)
    name = names.pop()
    require(0 < len(name) <= 64 and _clean(name) and not _generic_caption(name, aliases)
            and not _RISK.search(name) and not _SECRET.search(name)
            and (not recipient or name == _person(recipient)), _RECIPIENT)
    return name


def _native_editor(win):
    kind = win.focus_kind.casefold()
    return ((win.app in ("notepad", "wordpad") and (kind == "edit" or kind.startswith("richedit")))
            or (win.app == "notepad++" and kind == "scintilla")
            or (win.app == "winword" and kind == "_wwg"))


def _needs_edit(name, args):
    return name == "type_text" or args.get("keys") in _SEND | {"ctrl+v"}


@dataclass(repr=False)
class _Selection:
    origin: int
    win: Window
    probe: object = None
    field: object = None
    minimized: bool = False

    def token(self, name, args):
        # An authorization for drafting must not also authorize sending. Bind
        # every field, including the exact body and Enter vs. Ctrl+Enter.
        state = [name, args, self.origin, self.win.token, self.minimized]
        if self.field:
            state.extend([self.field.identity, self.field.focused])
        return hmac.new(_KEY, json.dumps(state, sort_keys=True).encode(), hashlib.sha256).hexdigest()


def _choose(device, name, args, stack, guard):
    guard()
    origin = 0
    query = _fold(args["window_title"])
    named = query not in _CURRENT | {""}
    app_draft = name == "type_text" and named_draft(args)
    try:
        win = device.current()
    except Refused:
        win = None
    if win is None or (app_draft and not keyboard_match(win, args)):
        require(named or args.get("chat"), _MISSING)
        # Only an explicitly named application's draft may leave an unrelated
        # foreground window. Bind that origin as well as the destination.
        origin = (getattr(device, "keyboard_origin", device.pet_foreground)()
                  if app_draft else device.pet_foreground())
        require(origin, _MISSING)
        candidates = [w for w in device.keyboard_windows(args) if w.allowed()
                      and (app_draft or w.app in _EDITORS | _CHAT | _BROWSERS) and keyboard_match(w, args)]
        require(len(candidates) == 1, _MISSING)
        win = candidates[0]
    require(win.allowed() and keyboard_match(win, args), _MISSING)
    if not origin:
        win.check(name, args)
    elif name != "type_text":
        raise Refused(_EDIT)
    chat = win.app in _CHAT
    minimized = bool(origin and getattr(device, "minimized", lambda _: False)(win.hwnd))
    if minimized:
        require(app_draft, _MISSING)
    if chat or (_needs_edit(name, args) and not _native_editor(win)
                and (not origin or win.app not in _EDITORS)):
        probe = stack.enter_context(device.keyboard_probe(guard))
        if minimized and keyboard_fields.classic_qq(win):
            field = probe.inspect(win, args.get("recipient", ""), minimized=True)
        elif origin and app_draft and not chat:
            # A background ordinary application can expose no focused edit.
            # Freeze the HWND now, then require a real field after activation.
            field = None
        else:
            field = probe.inspect(win, args.get("recipient", ""))
        return _Selection(origin, win, probe, field, minimized)
    return _Selection(origin, win, minimized=minimized)


def target_token(device, name, args, guard=lambda: True):
    """Lightweight compatibility token (window resolution now runs cleanly at execute time)."""
    require(name in ("type_text", "press_hotkey"), _MISSING)
    validate(name, args)
    require(guard() is not False, "本次操作已取消。")
    return hmac.new(_KEY, json.dumps([name, args], sort_keys=True).encode(), hashlib.sha256).hexdigest()


def _resolve_target_window(device, query: str, *, recipient: str = ""):
    """Find and focus a specified window, or validate the active foreground window."""
    clean_q = (query or "").strip()
    if clean_q and _fold(clean_q) not in _CURRENT:
        win = None
        if recipient and hasattr(device, "find_windows"):
            candidates = device.find_windows(clean_q)
            if candidates:
                person = _person(recipient)
                win = next((w for w in candidates if person and person in _person(w.get("title") or "")), candidates[0])
        if win is None:
            win = device.find_window(clean_q)
        require(win is not None,
                f"没找到和「{clean_q}」匹配的已打开窗口，可以先调用 list_open_windows 查看当前窗口。")
        require(device.focus_window(win["hwnd"]), "无法切换到指定窗口，已取消输入。")
        time.sleep(0.12)
        return win

    visible = device.visible_windows()
    fg = next((w for w in visible if w["is_foreground"]), None)
    require(fg is not None,
            "当前没有选中目标输入窗口，请先点一下目标输入框，或者告诉我窗口名（例如 QQ / 微信 / Edge / VS Code / 终端）。")
    return fg


_PASSWORD_MSG = "当前光标在密码输入框中，为了安全不代输入密码。"


def _same_title(before: str, after: str, *, strict: bool) -> bool:
    if strict:
        return after == before
    return after.lstrip("*●• ") == before.lstrip("*●• ")


@dataclass(repr=False)
class ChatDraftTarget:
    """Per-turn binding for separate paste and Enter tools. No text or contact is stored."""
    key: bytes | None = None


def _chat_key(win, snapshot, recipient):
    # Navigation tabs and unrelated list rows help detect changes, but never
    # establish a recipient. Only a chat session or a verified caption can.
    peer, sessions, _, focused = snapshot or ("", (), (), ())
    require(len(sessions) <= 1, _RECIPIENT)
    names = [name for _, name in sessions]
    if peer:
        names.append(peer)
    name = conversation(win, names, recipient)
    state = (win.hwnd, win.pid, win.created, win.focus, name, sessions, focused)
    return hmac.digest(_KEY, json.dumps(state, ensure_ascii=True).encode(), "sha256")


def _check_not_password_field(device, win: Window, guard=lambda: True, *, check_uia: bool = True):
    """Refuse auto-typing whenever Win32 or UIA reports a masked password input."""
    hwnd = win.hwnd if isinstance(win, Window) else int(win)
    try:
        from .win32 import _ThreadInfo, _masked
        import ctypes as c
        state = _ThreadInfo()
        state.size = c.sizeof(state)
        if device.user.GetGUIThreadInfo(0, c.byref(state)) and state.active == hwnd and state.focus:
            require(not _masked(state.focus), _PASSWORD_MSG)
    except Refused:
        raise
    except Exception:
        pass
    if check_uia and isinstance(win, Window) and hasattr(device, "keyboard_probe"):
        try:
            with device.keyboard_probe(guard) as probe:
                if hasattr(probe, "check_not_password"):
                    probe.check_not_password(win)
                else:
                    probe.chat_snapshot(win, "")
        except Refused as exc:
            if str(exc) == _PASSWORD_MSG:
                raise
        except Exception:
            pass


def execute(device, name, args, expected="", guard=lambda: True, *, draft=None):
    """Universal, reliable typing and hotkeys across all normal Windows apps."""
    require(name in ("type_text", "press_hotkey"), _MISSING)
    args = validate(name, args)
    require(guard() is not False, "本次操作已取消。")

    recipient = (args.get("recipient") or "").strip()
    query = args.get("window_title") or recipient or ""
    win = _resolve_target_window(device, query, recipient=recipient)
    require(guard() is not False, "本次操作已取消。")
    selected = device.current()
    require((selected.hwnd, selected.pid) == (win["hwnd"], win["pid"])
            and selected.allowed(), _CHANGED)

    is_chat = selected.app in _CHAT or bool(args.get("chat") or recipient)
    # Some clients also send on modified Enter. Cover every alias of VK_RETURN.
    enter = name == "press_hotkey" and 13 in HOTKEYS[args["keys"]]
    sending = enter or (name == "type_text" and args["send"])
    strict_title = is_chat or selected.app in _BROWSERS
    if recipient:
        require(selected.app in _CHAT, _RECIPIENT)

    def _read_chat_snapshot(target_win):
        with device.keyboard_probe(guard) as probe:
            return probe.chat_snapshot(target_win, recipient)

    chat_anchor = None
    chat_key = b""
    if is_chat:
        if hasattr(device, "keyboard_probe"):
            try:
                chat_anchor = _read_chat_snapshot(selected)
            except Refused as exc:
                if str(exc) == _PASSWORD_MSG or sending or recipient:
                    raise
                chat_anchor = None
        try:
            chat_key = _chat_key(selected, chat_anchor, recipient)
        except Refused:
            if sending or recipient:
                raise
    if enter and draft is not None and draft.key is not None:
        require(chat_key and hmac.compare_digest(draft.key, chat_key), _CHANGED)

    def check_target():
        # The clipboard and modifier-key waits can outlast a window or chat switch.
        require(guard() is not False, "本次操作已取消。")
        active = device.current()
        require(active.allowed() and active.hwnd == selected.hwnd and active.pid == selected.pid
                and active.created == selected.created
                and (not selected.focus or active.focus == selected.focus)
                and _same_title(selected.title, active.title, strict=strict_title), _CHANGED)
        if chat_anchor is not None:
            _check_not_password_field(device, active, guard, check_uia=False)
            require(_read_chat_snapshot(active) == chat_anchor, _CHANGED)
        else:
            _check_not_password_field(device, active, guard, check_uia=True)

    check_target()
    target_desc = f"{win['title']} ({win['exe']})" if win.get("exe") else win["title"]

    if name == "press_hotkey":
        device.combo(HOTKEYS[args["keys"]], before_send=check_target)
        if enter and draft is not None:
            draft.key = None
        return f"已在窗口「{target_desc}」按下快捷键：{args['keys']}"

    text = args["text"]
    if is_chat and draft is not None:
        # An unverified or interrupted paste must not authorize a later Enter.
        draft.key = b""
    device.paste_text(text, before_send=check_target)
    if args["send"]:
        time.sleep(0.05)
        device.combo(HOTKEYS[args["send_key"]], before_send=check_target)
        if is_chat and draft is not None:
            draft.key = None
        action = "输入并发送"
    else:
        if is_chat and draft is not None:
            draft.key = chat_key
        action = "输入（未按回车）"
    preview = text if len(text) <= 60 else text[:60] + "…"
    return f"已向窗口「{target_desc}」{action}：{preview}"
