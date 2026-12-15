"""Scoped UI Automation. Only attach to a previously verified browser HWND."""
from contextlib import contextmanager
from functools import lru_cache
from threading import Lock
from weakref import WeakSet
import os

from .policy import Refused, require

_UNAVAILABLE = "无法安全读取浏览器控件，请手动操作。"
_UNSAFE = "该浏览器目标不可操作。"
_load_lock = Lock()


@lru_cache(maxsize=1)
def _library():
    # Load the system type library in memory. Packaged installations may not
    # have a writable site-packages/comtypes/gen directory.
    import win32api
    from comtypes import client
    previous = client.gen_dir
    try:
        client.gen_dir = None
        return client.GetModule(os.path.join(win32api.GetSystemDirectory(), "UIAutomationCore.dll"))
    finally:
        client.gen_dir = previous


def _check(guard):
    require(guard() is not False, "本次操作已取消。")


def _attribute(key, convert):
    return property(lambda node: convert(getattr(node._element, key)))


class Node:
    """A short-lived wrapper. Do not pass COM objects between worker threads."""

    def __init__(self, session, raw):
        self._session = session
        self._raw = raw
        session.nodes.add(self)

    @property
    def _element(self):
        require(self._session.active, _UNAVAILABLE)
        _check(self._session.guard)
        return self._raw

    kind = _attribute("CurrentControlType", int)
    name = _attribute("CurrentName", lambda s: s or "")
    enabled = _attribute("CurrentIsEnabled", bool)
    offscreen = _attribute("CurrentIsOffscreen", bool)
    password = _attribute("CurrentIsPassword", bool)
    pid = _attribute("CurrentProcessId", int)
    hwnd = _attribute("CurrentNativeWindowHandle", lambda h: int(h or 0))
    class_name = _attribute("CurrentClassName", lambda s: s or "")
    automation_id = _attribute("CurrentAutomationId", lambda s: s or "")

    @property
    def runtime_id(self):
        ids = tuple(self._element.GetRuntimeId() or ())
        require(0 < len(ids) <= 64, _UNAVAILABLE)
        return ids

    @property
    def rect(self):
        box = self._element.CurrentBoundingRectangle
        return box.left, box.top, box.right, box.bottom

    def parent(self):
        if self.runtime_id == self._session.root_id:
            return None
        raw = self._session.walker.GetParentElement(self._element)
        return Node(self._session, raw) if raw else None

    def use_raw_view(self):
        """Include offscreen native controls in this scoped window session."""
        require(self.runtime_id == self._session.root_id, _UNSAFE)
        self._session.walker = self._session.api.RawViewWalker

    def children(self):
        walker = self._session.walker
        child = walker.GetFirstChildElement(self._element)
        count = 0
        while child:
            count += 1
            require(count <= 512, _UNAVAILABLE)
            yield Node(self._session, child)
            _check(self._session.guard)
            child = walker.GetNextSiblingElement(child)

    def find_all(self, kind, limit=512, *, visible=False):
        """Filter within UIA to avoid per-link cross-process calls on long pages."""
        target = self._element
        api = self._session.api
        condition = api.CreatePropertyCondition(30003, kind)  # ControlType
        if visible:
            condition = api.CreateAndCondition(condition, api.CreatePropertyCondition(30022, False))
        matches = target.FindAll(4, condition)  # TreeScope_Descendants
        count = matches.Length
        require(0 <= count <= limit, _UNAVAILABLE)
        return [Node(self._session, matches.GetElement(i)) for i in range(count)]

    @property
    def value(self):
        # Never read a textbox, password field or browser address bar.
        if self.kind not in (50005, 50030) or self.password:
            return ""
        for key in (30045, 30093):  # Value.Value, LegacyIAccessible.Value
            value = self._element.GetCurrentPropertyValue(key)
            if isinstance(value, str) and value.strip():
                return value
        return ""

    @property
    def invokable(self):
        return self._element.GetCurrentPropertyValue(30031) is True

    def _pattern(self, key, interface):
        ptr = self._element.GetCurrentPattern(key)
        require(ptr, _UNAVAILABLE)
        return ptr.QueryInterface(interface)

    @property
    def selected(self):
        pattern = self._pattern(10010, self._session.types.IUIAutomationSelectionItemPattern)
        return bool(pattern.CurrentIsSelected)

    def select(self):
        require(self.kind == 50019 and self.enabled and not self.password, _UNSAFE)
        pattern = self._pattern(10010, self._session.types.IUIAutomationSelectionItemPattern)
        _check(self._session.guard)
        pattern.Select()

    def invoke(self):
        require(self.kind in (50000, 50005) and self.enabled and self.invokable and not self.password, _UNSAFE)
        pattern = self._pattern(10000, self._session.types.IUIAutomationInvokePattern)
        _check(self._session.guard)
        pattern.Invoke()


class _Session:
    def __init__(self, guard, types, api):
        self.active = True
        self.guard = guard
        self.types = types
        self.api = api
        self.walker = api.ControlViewWalker
        self.nodes = WeakSet()

    def close(self):
        self.active = False
        for node in self.nodes:
            node._raw = None
        self.walker = self.api = None


@contextmanager
def automation(win, guard):
    """Keep all UIA activity in one worker apartment, never on the GUI thread."""
    _check(guard)
    require(win.allowed(), _UNSAFE)
    try:
        import comtypes
        comtypes.CoInitializeEx()
    except Exception:
        raise Refused(_UNAVAILABLE) from None
    session = api = None
    try:
        with _load_lock:
            types = _library()
        api = comtypes.CoCreateInstance(types.CUIAutomation8._reg_clsid_, interface=types.IUIAutomation2)
        api.ConnectionTimeout = api.TransactionTimeout = 600
        session = _Session(guard, types, api)
        root = Node(session, api.ElementFromHandle(win.hwnd))
        require(root.hwnd == win.hwnd and root.pid == win.pid and root.enabled, _UNSAFE)
        session.root_id = root.runtime_id
        yield root
    except Refused:
        raise
    except (OSError, ValueError, TypeError, AttributeError, ImportError, comtypes.COMError):
        raise Refused(_UNAVAILABLE) from None
    finally:
        if session is not None:
            session.close()
        api = None
        comtypes.CoUninitialize()
