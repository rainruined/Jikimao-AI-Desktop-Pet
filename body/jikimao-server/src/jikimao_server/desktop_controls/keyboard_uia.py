"""Accessibility checks scoped to a single verified keyboard target.

Use the same in-memory Windows type library as the browser worker. Never
navigate contacts, invoke a button or read message history.
"""
from contextlib import contextmanager
from dataclasses import dataclass
import re

from .keyboard_target import _CONTENT, _EDIT, _FIELD, _RECIPIENT, conversation
from . import keyboard_fields
from .policy import _BROWSERS, _CHAT, _EDITORS, _RISK, _SECRET, _fold, Refused, require
from .windows_uia import _library, _load_lock

_EXCLUDE = re.compile(
    r"search|find|address|omnibox|locationbar|urlbar|credential|passw|pin(?:code)?\b|"
    r"one.time|otp|verification|credit.card|cvv|account|authenticator|"
    r"搜索|查询|查找|地址栏|网址|帐号|账号|验证码|检索|検索|アドレス|認証|アカウント|"
    r"검색|주소|비밀번호|로그인|계정|인증|결제|카드|송금", re.I)
_COMPOSER = re.compile(
    r"chat(?:input|edit|richedit|composer)|(?:msg|message)(?:input|edit|composer|textbox)|"
    r"input(?:_?message|_?msg)|(?:edit|compose)(?:_?msg|_?message)", re.I)
_LABEL = re.compile(
    r"(?:消息输入框|聊天输入框|输入消息|输入文字|发送消息|消息|输入区|"
    r"(?:type|write|send|enter) (?:a )?message|message(?: input| box)?|"
    r"メッセージ(?:を入力|を送信|入力欄)?|메시지(?: 입력| 보내기)?)\s*(?:…|\.{3})?", re.I)
_SESSION = re.compile(r"(?:session|conversation|chat)(?:list)?(?:cell|item|row)|"
                      r"(?:recent|selected)(?:chat|contact|conversation)", re.I)



@dataclass(repr=False, frozen=True)
class Field:
    identity: tuple
    focused: bool


def _suitable(control, label, chat):
    if any(pattern.search(_fold(control + " " + label)) for pattern in (_RISK, _SECRET, _EXCLUDE)):
        return False
    return not chat or bool(_COMPOSER.search(control) or _LABEL.fullmatch(label.strip()))


def _clean_session_label(name):
    first = (name or "").splitlines()[0] if name else ""
    return re.sub(r"\s*(?:\[草稿\]|\[Draft\]).*", "", first, flags=re.I).strip()


class _Automation:
    """Keep COM references inside this worker, never in a snapshot or token."""

    def __init__(self, types, api, guard):
        self.types, self.api, self.guard = types, api, guard
        self._last = self._item = self._reader = None
        edit = api.CreatePropertyCondition(30003, 50004)  # ControlType = Edit
        doc = api.CreatePropertyCondition(30003, 50030)  # Document
        self.editors = api.CreateOrCondition(edit, doc)
        self.selected = api.CreatePropertyCondition(30079, True)  # SelectionItem.IsSelected

    def close(self):
        self._item = self._reader = self._last = self.editors = self.selected = self.api = None

    def _find(self, root, condition):
        self.guard()
        items = root.FindAll(4, condition)  # TreeScope_Descendants
        count = items.Length
        require(0 <= count <= 20, _FIELD)
        for index in range(count):
            self.guard()
            yield items.GetElement(index)

    @staticmethod
    def _runtime_id(element):
        # Switching channels may leave the same Chromium HWND in focus.
        ids = tuple(element.GetRuntimeId() or ())
        require(0 < len(ids) <= 64, _FIELD)
        return ids

    @staticmethod
    def _control(item):
        return (item.CurrentAutomationId or "") + " " + (item.CurrentClassName or "")

    def _writable(self, item, failure):
        if item.GetCurrentPropertyValue(30043) is True:  # IsValuePatternAvailable
            value = item.GetCurrentPattern(10002).QueryInterface(self.types.IUIAutomationValuePattern)
            require(not value.CurrentIsReadOnly, failure)
            return value
        require(item.GetCurrentPropertyValue(30040) is True, failure)  # IsTextPatternAvailable
        pattern = item.GetCurrentPattern(10014).QueryInterface(self.types.IUIAutomationTextPattern)
        document = pattern.DocumentRange
        require(document.GetAttributeValue(40015) is False, failure)  # IsReadOnly
        return document

    def _session(self, root, win, recipient):
        selected = []
        for item in self._find(root, self.selected):
            if (item.CurrentProcessId == win.pid and item.CurrentControlType == 50007
                    and _SESSION.search(self._control(item)) and not item.CurrentIsOffscreen):
                # Never split a preview, infer a person from a message, or
                # inspect other list rows. A composite label is not proof.
                selected.append((self._runtime_id(item), item.CurrentName or ""))
        require(len(selected) <= 1, _RECIPIENT)
        name = conversation(win, [s[1] for s in selected], recipient)
        return name, selected[0][0] if selected else None

    def check_not_password(self, win):
        """Verify the UIA focused control in this process is not a password box."""
        self.guard()
        focused = self.api.GetFocusedElement()
        if focused and focused.CurrentProcessId == win.pid:
            require(not focused.CurrentIsPassword, "当前光标在密码输入框中，为了安全不代输入密码。")

    def chat_snapshot(self, win, recipient=""):
        """Read-only fingerprint of the active chat target (session selection + focused control)."""
        self.guard()
        root = self.api.ElementFromHandle(win.hwnd)
        require(root.CurrentProcessId == win.pid and root.CurrentNativeWindowHandle == win.hwnd
                and root.CurrentIsEnabled, _FIELD)
        session_items = []
        all_selected = []
        # Keep navigation selection for drift checks only. A partial scan
        # cannot establish a unique conversation, so propagate failures.
        for item in self._find(root, self.selected):
            if item.CurrentProcessId != win.pid or item.CurrentIsOffscreen:
                continue
            ctype = item.CurrentControlType
            if ctype not in (50007, 50019, 50023):  # ListItem, TabItem, TreeItem
                continue
            rid = tuple(item.GetRuntimeId() or ())
            clean_name = _clean_session_label(item.CurrentName or "")
            all_selected.append((ctype, rid, clean_name))
            if ctype == 50007 and _SESSION.search(self._control(item)):
                session_items.append((rid, clean_name))
        peer_name = ""
        if recipient:
            require(len(session_items) <= 1, _RECIPIENT)
            peer_name = conversation(win, [s[1] for s in session_items], recipient)
        elif len(session_items) == 1:
            peer_name = session_items[0][1]
        elif not session_items and keyboard_fields.classic_qq(win):
            # Classic QQ can expose just the contact name in a dedicated
            # window. Verify the native chat composer and Send button first.
            try:
                _, identity = keyboard_fields.qq_box(self, root, win, "")
                peer_name = identity[1]
            except Refused:
                pass
        focused_id = ()
        try:
            focused = self.api.GetFocusedElement()
            if focused and focused.CurrentProcessId == win.pid:
                require(not focused.CurrentIsPassword, "当前光标在密码输入框中，为了安全不代输入密码。")
                focused_id = (focused.CurrentControlType, tuple(focused.GetRuntimeId() or ()))
        except Refused:
            raise
        except Exception:
            pass
        return (peer_name, tuple(session_items), tuple(all_selected), focused_id)

    def inspect(self, win, recipient, *, minimized=False):
        self.guard()
        self._last = self._item = self._reader = None
        root = self.api.ElementFromHandle(win.hwnd)
        chat = win.app in _CHAT
        failure = _FIELD if chat else _EDIT
        require(root.CurrentProcessId == win.pid and root.CurrentNativeWindowHandle == win.hwnd
                and root.CurrentIsEnabled, failure)
        if keyboard_fields.classic_qq(win) or win.app in _BROWSERS:
            if keyboard_fields.classic_qq(win):
                item, identity = keyboard_fields.qq_box(self, root, win, recipient, minimized=minimized)
            else:
                require(not recipient and not minimized, keyboard_fields._WEB)
                item, identity = keyboard_fields.web_box(self, root, win)
            self._reader = self._writable(item, failure)
            self._item = item
            self._last = Field(identity, bool(item.CurrentHasKeyboardFocus))
            return self._last
        boxes = []
        for item in self._find(root, self.editors):
            focused = bool(item.CurrentHasKeyboardFocus)
            if not chat and win.app not in _EDITORS and item.CurrentControlType != 50004:
                continue
            if not focused and not chat:
                continue
            if (item.CurrentProcessId != win.pid or item.CurrentIsPassword or item.CurrentIsOffscreen
                    or not item.CurrentIsEnabled or not item.CurrentIsKeyboardFocusable):
                require(not focused, failure)
                continue
            if not _suitable(self._control(item), item.CurrentName or "", chat):
                require(not focused, failure)
                continue
            boxes.append((item, focused))
        require(len(boxes) == 1, failure)
        item, focused = boxes[0]
        peer = self._session(root, win, recipient) if chat else None
        self._reader = self._writable(item, failure)
        self._item = item
        self._last = Field((self._runtime_id(item), peer), focused)
        return self._last

    def focus(self, box):
        require(box is self._last and not self._item.CurrentIsPassword, _FIELD)
        self.guard()
        self._item.SetFocus()

    def value(self, box):
        # Only read the most recently verified, focused draft field.
        self.guard()
        require(box is self._last and box.focused and not self._item.CurrentIsPassword
                and self._item.CurrentHasKeyboardFocus, _FIELD)
        read = getattr(self._reader, "GetText", None)
        value = read(8001) if read else self._reader.CurrentValue
        require(isinstance(value, str) and len(value) <= 4000, _CONTENT)
        return value

    def fill_web(self, box, text):
        """Write to the one focused browser edit, not the OS keystroke queue."""
        require(box is self._last and len(box.identity) == 3 and self.value(box) == "",
                keyboard_fields._DRAFT)
        require(self._item.CurrentControlType == 50004 and self._item.CurrentIsEnabled
                and not self._item.CurrentIsOffscreen and self._item.CurrentHasKeyboardFocus
                and not self._item.CurrentIsPassword and self._item.GetCurrentPropertyValue(30043) is True
                and not self._reader.CurrentIsReadOnly, keyboard_fields._WEB)
        self.guard()
        self._reader.SetValue(text)


@contextmanager
def automation(guard):
    try:
        import comtypes
        comtypes.CoInitializeEx()
    except (ImportError, OSError):
        raise Refused(_FIELD) from None
    probe = api = None
    try:
        with _load_lock:
            types = _library()
        api = comtypes.CoCreateInstance(types.CUIAutomation8._reg_clsid_, interface=types.IUIAutomation2)
        api.ConnectionTimeout = api.TransactionTimeout = 350
        probe = _Automation(types, api, guard)
        yield probe
    except (OSError, ValueError, TypeError, AttributeError, ImportError, comtypes.COMError):
        raise Refused(_FIELD) from None
    finally:
        if probe is not None:
            probe.close()
        api = None
        comtypes.CoUninitialize()
