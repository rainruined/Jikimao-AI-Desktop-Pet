"""Windows desktop adapter for windows, keyboard input, clipboard and pointer control."""
from contextlib import contextmanager
import ctypes as c
from ctypes import wintypes as wt
import ntpath
import os
from pathlib import Path
import time

from .policy import (
    Window, _ALIASES, _BLOCKED_APPS, _BLOCKED_CLASSES, _NO_KILL_APPS, _SECRET,
    _fold, named_draft, possible_keyboard_app, require,
)

_WIN_QUERY_ALIASES = {
    "cc": ["claude", "windowsterminal", "wt", "code", "cursor", "powershell"],
    "claude": ["claude", "windowsterminal", "wt", "code", "cursor"],
    "claude code": ["claude", "windowsterminal", "wt", "code", "cursor"],
    "codex": ["codex", "windowsterminal", "wt", "code", "cursor", "powershell"],
    "grok": ["grok", "x.com"],
    "grokbot": ["grokbot", "grok", "x.com"],
    "qq": ["qq", "腾讯qq"],
    "微信": ["微信", "wechat", "weixin"],
    "wechat": ["wechat", "微信", "weixin"],
    "vscode": ["visual studio code", "code"],
    "终端": ["windowsterminal", "wt", "powershell", "pwsh", "terminal", "cmd"],
    "terminal": ["windowsterminal", "wt", "powershell", "pwsh", "terminal", "cmd"],
    "edge": ["msedge", "edge", "microsoft edge"],
    "chrome": ["chrome", "google chrome"],
    "firefox": ["firefox", "mozilla firefox"],
    "浏览器": ["msedge", "chrome", "firefox", "brave", "vivaldi", "opera"],
    "记事本": ["notepad", "记事本"],
    "potplayer": ["potplayermini64", "potplayermini", "potplayermini32", "potplayer"],
    "资源管理器": ["explorer"],
    "文件夹": ["explorer"],
}

if os.name == "nt":
    import win32api as api
    import win32gui as gui
    import win32process as process
    import win32security as security


class _ThreadInfo(c.Structure):
    _fields_ = [
        ("size", wt.DWORD), ("flags", wt.DWORD), ("active", wt.HWND), ("focus", wt.HWND),
        ("capture", wt.HWND), ("menu", wt.HWND), ("move", wt.HWND), ("caret", wt.HWND),
        ("caret_rect", wt.RECT),
    ]


class _Keyboard(c.Structure):
    _fields_ = [
        ("vk", wt.WORD), ("scan", wt.WORD), ("flags", wt.DWORD),
        ("time", wt.DWORD), ("extra", c.c_size_t),
    ]


class _Mouse(c.Structure):
    _fields_ = [
        ("dx", wt.LONG), ("dy", wt.LONG), ("data", wt.DWORD),
        ("flags", wt.DWORD), ("time", wt.DWORD), ("extra", c.c_size_t),
    ]


class _Event(c.Union):
    _fields_ = [("keyboard", _Keyboard), ("mouse", _Mouse)]


class _Input(c.Structure):
    _fields_ = [("kind", wt.DWORD), ("event", _Event)]


def _key(vk, flags=0, scan=0):
    return _Input(1, _Event(keyboard=_Keyboard(vk, scan, flags, 0, 0)))


def _mouse(flags, data=0):
    return _Input(0, _Event(mouse=_Mouse(0, 0, data & 0xFFFFFFFF, flags, 0, 0)))


def _combo(keys):
    # Submit press and release in the same input array, including any modifier.
    def modifier(vk):
        return 1 if 37 <= vk <= 40 or vk >= 0xAD else 0
    return ([_key(vk, modifier(vk)) for vk in keys]
            + [_key(vk, modifier(vk) | 2) for vk in reversed(keys)])


def _releases(events):
    """Only release synthetic keys/buttons whose matching up event was not sent."""
    pending = {}
    for event in events:
        if event.kind == 1:
            key = event.event.keyboard
            ident = (key.vk, key.scan, key.flags & ~2)
            if key.flags & 2:
                pending.pop(ident, None)
            else:
                pending[ident] = _key(key.vk, key.flags | 2, key.scan)
        else:
            flags = event.event.mouse.flags
            if flags in (2, 8, 32):
                pending[flags] = _mouse(flags * 2)
            elif flags in (4, 16, 64):
                pending.pop(flags // 2, None)
    return list(reversed(pending.values()))


def _unicode(text):
    raw = text.encode("utf-16-le")
    return [_key(0, flags, raw[i] | raw[i + 1] << 8) for i in range(0, len(raw), 2) for flags in (4, 6)]


@contextmanager
def _handle(value):
    try:
        yield value
    finally:
        value.Close()


def _token_info(proc, info):
    with _handle(security.OpenProcessToken(proc, 0x0008)) as token:
        sid = security.GetTokenInformation(token, security.TokenUser)[0]
        # Use a DWORD for these token information classes, including on older
        # pywin32 versions without a Python value converter for TokenUIAccess.
        def read(key):
            value, written = wt.DWORD(), wt.DWORD()
            ok = info(wt.HANDLE(int(token)), key, c.byref(value), c.sizeof(value), c.byref(written))
            require(ok and written.value == c.sizeof(value), "无法确认窗口权限。")
            return value.value

        require(not read(security.TokenElevation) and not read(security.TokenUIAccess),
                "无法操作提权或辅助权限窗口。")
        return security.ConvertSidToStringSid(sid), read(security.TokenSessionId)


def _caption(path, title):
    # Edge inserts U+200B in its own product suffix. Keep the page-controlled
    # part untouched so hidden characters there still fail the safety check.
    suffix = " - Microsoft\u200b Edge"
    if ntpath.basename(path).casefold() == "msedge.exe" and title.endswith(suffix):
        return title[:-len(suffix)] + " - Microsoft Edge"
    return title


def _masked(hwnd):
    if not hwnd:
        return False
    cls = gui.GetClassName(hwnd).casefold()
    return ("password" in cls or "credential" in cls
            or ("edit" in cls and bool(gui.GetWindowLong(hwnd, -16) & 0x20)))


class Windows:
    """A per-thread, short-lived adapter. Restore DPI state on every exit."""

    _keyboard_target = None

    def __init__(self):
        require(os.name == "nt", "桌面控制仅支持 Windows。")
        self.user = c.WinDLL("user32", use_last_error=True)
        self.kernel = c.WinDLL("kernel32", use_last_error=True)
        self.adv = c.WinDLL("advapi32", use_last_error=True)
        self.user.SetThreadDpiAwarenessContext.restype = wt.HANDLE
        self.user.SetThreadDpiAwarenessContext.argtypes = (wt.HANDLE,)
        self.user.SendInput.argtypes = (wt.UINT, c.POINTER(_Input), c.c_int)
        self.user.SendInput.restype = wt.UINT
        self.user.GetClipboardData.restype = wt.HANDLE
        self.user.SetClipboardData.argtypes = (wt.UINT, wt.HANDLE)
        self.user.SetClipboardData.restype = wt.HANDLE
        self.user.OpenClipboard.argtypes = (wt.HWND,)
        self.user.OpenClipboard.restype = wt.BOOL
        self.user.CloseClipboard.argtypes = ()
        self.user.CloseClipboard.restype = wt.BOOL
        self.user.EmptyClipboard.argtypes = ()
        self.user.EmptyClipboard.restype = wt.BOOL
        self.user.IsClipboardFormatAvailable.argtypes = (wt.UINT,)
        self.user.IsClipboardFormatAvailable.restype = wt.BOOL
        self.user.AttachThreadInput.argtypes = (wt.DWORD, wt.DWORD, wt.BOOL)
        self.user.AttachThreadInput.restype = wt.BOOL
        self.user.BringWindowToTop.argtypes = (wt.HWND,)
        self.user.BringWindowToTop.restype = wt.BOOL
        self.user.SetForegroundWindow.argtypes = (wt.HWND,)
        self.user.SetForegroundWindow.restype = wt.BOOL
        self.user.ShowWindow.argtypes = (wt.HWND, c.c_int)
        self.user.ShowWindow.restype = wt.BOOL
        self.kernel.GlobalAlloc.argtypes = (wt.UINT, c.c_size_t)
        self.kernel.GlobalAlloc.restype = wt.HANDLE
        self.kernel.GlobalSize.restype = c.c_size_t
        self.kernel.GlobalLock.argtypes = (wt.HANDLE,)
        self.kernel.GlobalLock.restype = c.c_void_p
        self.kernel.GlobalUnlock.argtypes = (wt.HANDLE,)
        self.kernel.GlobalUnlock.restype = wt.BOOL
        self.kernel.GlobalFree.argtypes = (wt.HANDLE,)
        self.kernel.GlobalFree.restype = wt.HANDLE
        self.kernel.GetCurrentThreadId.argtypes = ()
        self.kernel.GetCurrentThreadId.restype = wt.DWORD

    def __enter__(self):
        self._dpi = self.user.SetThreadDpiAwarenessContext(wt.HANDLE(-4))
        require(self._dpi, "无法确认屏幕缩放比例。")
        return self

    def __exit__(self, *exc):
        self.user.SetThreadDpiAwarenessContext(self._dpi)

    def _identity(self, proc):
        handle = wt.HANDLE(int(proc))
        critical = wt.BOOL()
        require(self.kernel.IsProcessCritical(handle, c.byref(critical)) and not critical.value,
                "无法核对普通应用身份。")
        read_info = self.adv.GetTokenInformation
        account = _token_info(proc, read_info)
        mine = _token_info(api.GetCurrentProcess(), read_info)
        require(account == mine and account[1] != 0, "只允许当前用户会话中的普通窗口。")
        buf, length = c.create_unicode_buffer(32768), wt.DWORD(32768)
        require(self.kernel.QueryFullProcessImageNameW(handle, 0, buf, c.byref(length)),
                "无法确认前台程序。")
        path = ntpath.normcase(buf.value)
        require(len(path) > 3 and path[1:3] == ":\\" and ntpath.basename(path), "仅允许本地 GUI 窗口。")
        times = [c.c_ulonglong() for _ in range(4)]
        require(self.kernel.GetProcessTimes(handle, *(c.byref(item) for item in times)) and times[0].value,
                "无法确认进程启动时间。")
        return path, str(times[0].value)

    @staticmethod
    def screen():
        return api.GetSystemMetrics(0), api.GetSystemMetrics(1)

    @staticmethod
    def cursor():
        return api.GetCursorPos()

    def _window(self, hwnd, *, active=False, keyboard_args=None):
        require(hwnd and gui.IsWindowVisible(hwnd) and not gui.GetWindow(hwnd, 4),
                "没有可用的独立应用窗口。")
        _, pid = process.GetWindowThreadProcessId(hwnd)
        require(pid and pid != os.getpid(), "拒绝操作桌宠服务。")
        with _handle(api.OpenProcess(0x1000, False, pid)) as proc:
            path, created = self._identity(proc)
        if keyboard_args is not None:
            require(possible_keyboard_app(path, keyboard_args), "不是指定的应用。")
        focus = 0
        if active:
            state = _ThreadInfo()
            state.size = c.sizeof(state)
            if self.user.GetGUIThreadInfo(0, c.byref(state)) and state.active == hwnd:
                focus = state.focus or 0
                if focus and gui.GetAncestor(focus, 2) != hwnd:
                    focus = 0
        left, top = gui.ClientToScreen(hwnd, (0, 0))
        _, _, w, h = gui.GetClientRect(hwnd)
        window = Window(
            hwnd=hwnd, pid=pid, created=created, path=path, title=_caption(path, gui.GetWindowText(hwnd)),
            kind=gui.GetClassName(hwnd), focus=focus, focus_kind=gui.GetClassName(focus) if focus else "",
            rect=(left, top, left + w, top + h), screen=self.screen(), protected=_masked(focus),
        )
        require(window.allowed() and process.GetWindowThreadProcessId(hwnd)[1] == pid,
                "该窗口属于系统、敏感或不可核对的应用。")
        return window

    def current(self):
        hwnd = gui.GetForegroundWindow()
        win = self._window(hwnd, active=True)
        require(hwnd == gui.GetForegroundWindow(), "前台窗口已变化。")
        return win

    def pet_foreground(self):
        """An arbitrary Electron window cannot authorize changing the foreground."""
        hwnd = gui.GetForegroundWindow()
        if not hwnd or not gui.GetClassName(hwnd).startswith("Chrome_WidgetWin_"):
            return 0
        _, pid = process.GetWindowThreadProcessId(hwnd)
        with _handle(api.OpenProcess(0x1000, False, pid)) as proc:
            path, _ = self._identity(proc)
        root = Path(__file__).resolve().parents[5]
        known = (root / "client" / "electron.exe", root / "client" / "jikimao-pet.exe",
                 root / "frontend-app" / "node_modules" /
                 "electron" / "dist" / "electron.exe")
        if (ntpath.basename(path) not in {"electron.exe", "jikimao-pet.exe"}
                or (pid != os.getppid() and Path(path) not in known)
                or gui.GetWindowText(hwnd) not in {"极其猫", "とてもねこ", "Gemini-chan"}):
            return 0
        return hwnd if hwnd == gui.GetForegroundWindow() else 0

    def keyboard_windows(self, args):
        handles = []
        gui.EnumWindows(lambda hwnd, _: handles.append(hwnd) or True, None)
        dwm = c.WinDLL("dwmapi", winmode=0x800)
        for hwnd in handles:
            try:
                if (not gui.IsWindowVisible(hwnd) or not gui.IsWindowEnabled(hwnd)
                        or gui.GetWindow(hwnd, 4) or gui.GetWindowLong(hwnd, -20) & 0x08000080):
                    continue
                cloaked = wt.DWORD()
                if (dwm.DwmGetWindowAttribute(wt.HWND(hwnd), 14, c.byref(cloaked), c.sizeof(cloaked)) < 0
                        or cloaked.value):
                    continue
                window = self._window(hwnd, keyboard_args=args)
                if gui.IsIconic(hwnd) and not named_draft(args):
                    continue
            except Exception:
                continue
            yield window

    @staticmethod
    def keyboard_origin():
        return gui.GetForegroundWindow()

    @staticmethod
    def minimized(hwnd):
        return bool(gui.IsIconic(hwnd))

    def activate_keyboard(self, origin, win, guard):
        changed = "前台窗口或输入焦点已变化，本次操作已取消。"
        failure = "无法将指定窗口切到前台，请手动切换后重试。"
        require(self._window(win.hwnd).token == win.token and self.keyboard_origin() == origin
                and gui.IsWindowEnabled(win.hwnd), changed)
        self.idle()
        guard()
        if self.minimized(win.hwnd):
            require(self.user.ShowWindowAsync(wt.HWND(win.hwnd), 9), failure)
            for _ in range(30):
                guard()
                if not self.minimized(win.hwnd):
                    break
                time.sleep(.015)
            require(not self.minimized(win.hwnd), failure)
            from dataclasses import replace
            latest = self._window(win.hwnd)
            require(replace(latest, rect=win.rect).token == win.token, changed)
            win = latest
        if self.keyboard_origin() != win.hwnd:
            require(self.keyboard_origin() == origin and self._window(win.hwnd).token == win.token, changed)
            self.idle()
            guard()
            if not self.user.SetForegroundWindow(wt.HWND(win.hwnd)):
                # Ask only the verified application's own accessibility provider.
                # Never send a global hotkey or click to force activation.
                with self.keyboard_probe(guard) as probe:
                    root = probe.api.ElementFromHandle(win.hwnd)
                    require(root.CurrentNativeWindowHandle == win.hwnd and root.CurrentProcessId == win.pid
                            and root.CurrentIsEnabled and self.keyboard_origin() == origin, changed)
                    guard()
                    root.SetFocus()
        for _ in range(25):
            guard()
            if gui.GetForegroundWindow() == win.hwnd:
                return
            if gui.GetForegroundWindow() not in (origin, 0):
                break
            time.sleep(0.015)
        require(False, failure)

    @staticmethod
    def keyboard_probe(guard):
        from .keyboard_uia import automation
        return automation(guard)

    @staticmethod
    def document_edit(win):
        # ES_MULTILINE and not ES_READONLY. Never mistake a native one-line
        # Find box for a Notepad document.
        style = gui.GetWindowLong(win.focus, -16)
        return bool(style & 4 and not style & 0x800)

    def bind_keyboard(self, win, guard):
        self._keyboard_target = (win, guard)

    def app_windows(self, applications):
        from .window_targets import application_handles
        return application_handles(self, applications=applications)

    @staticmethod
    def in_scope(hwnd, scope):
        foreground = gui.GetForegroundWindow()
        return bool(foreground and hwnd != foreground and (scope == "background" or gui.IsIconic(hwnd)))

    def visible_windows(self):
        """Enumerate visible top-level non-protected windows (including minimized ones)."""
        handles = []
        gui.EnumWindows(lambda hwnd, _: handles.append(hwnd) or True, None)
        fg = gui.GetForegroundWindow()
        dwm = c.WinDLL("dwmapi", winmode=0x800)
        my_pid = os.getpid()
        results = []
        for hwnd in handles:
            try:
                if not gui.IsWindowVisible(hwnd) or gui.GetWindow(hwnd, 4):
                    continue
                cls = gui.GetClassName(hwnd)
                if cls.casefold() in _BLOCKED_CLASSES:
                    continue
                if gui.GetWindowLong(hwnd, -20) & 0x08000080:
                    continue  # WS_EX_NOACTIVATE / WS_EX_TOOLWINDOW
                cloaked = wt.DWORD()
                if dwm.DwmGetWindowAttribute(wt.HWND(hwnd), 14, c.byref(cloaked), c.sizeof(cloaked)) >= 0 and cloaked.value:
                    continue
                raw_title = (gui.GetWindowText(hwnd) or "").strip()
                if not raw_title:
                    continue
                _, pid = process.GetWindowThreadProcessId(hwnd)
                if not pid or pid == my_pid:
                    continue
                exe = ""
                path = ""
                try:
                    with _handle(api.OpenProcess(0x1000, False, pid)) as proc:
                        buf, length = c.create_unicode_buffer(32768), wt.DWORD(32768)
                        if self.kernel.QueryFullProcessImageNameW(wt.HANDLE(int(proc)), 0, buf, c.byref(length)):
                            path = buf.value
                            exe = ntpath.basename(path)
                except Exception:
                    pass
                app = exe.casefold().removesuffix(".exe")
                if app in _BLOCKED_APPS:
                    continue
                if app == "electron" and raw_title in {"极其猫", "とてもねこ", "Gemini-chan"}:
                    continue
                title = _caption(path, raw_title) if path else raw_title
                results.append({
                    "hwnd": int(hwnd),
                    "pid": int(pid),
                    "title": title,
                    "exe": exe,
                    "app": app,
                    "cls": cls,
                    "is_foreground": int(hwnd) == int(fg or 0),
                    "minimized": bool(gui.IsIconic(hwnd)),
                })
            except Exception:
                continue
        return results

    def find_windows(self, query: str):
        """Match visible windows: exact executable for known app names, fuzzy title otherwise."""
        q = _fold(query or "").removesuffix(".exe")
        if not q:
            return []
        known_app = q in _ALIASES
        terms = list(dict.fromkeys(
            [q] + list(_WIN_QUERY_ALIASES.get(q, ())) + list(_ALIASES.get(q, ()))
        ))
        terms = [_fold(t).removesuffix(".exe") for t in terms if t]
        scored = []
        for w in self.visible_windows():
            tlow = _fold(w["title"])
            elow = w["app"]
            score = 0
            for idx, term in enumerate(terms):
                priority = max(0, 20 - idx * 2)
                if elow == term:
                    score = max(score, 100 + priority)
                elif not known_app:
                    if tlow == term:
                        score = max(score, 100 + priority)
                    elif term in tlow:
                        score = max(score, 85 + priority)
                    elif len(term) >= 2 and term in elow:
                        score = max(score, 75 + priority)
            if score > 0:
                if w["is_foreground"]:
                    score += 5
                scored.append((score, w))
        scored.sort(key=lambda item: item[0], reverse=True)
        return [w for _, w in scored]

    def find_window(self, query: str):
        found = self.find_windows(query)
        return found[0] if found else None

    def focus_window(self, hwnd: int) -> bool:
        """Reliably restore and bring a window to foreground using AttachThreadInput."""
        if not hwnd:
            return False
        if gui.IsIconic(hwnd):
            self.user.ShowWindow(wt.HWND(hwnd), 9)  # SW_RESTORE
            time.sleep(0.08)
        fg = gui.GetForegroundWindow()
        cur_tid = self.kernel.GetCurrentThreadId()
        fg_tid = process.GetWindowThreadProcessId(fg)[0] if fg else 0
        tgt_tid = process.GetWindowThreadProcessId(hwnd)[0]
        attached_fg = False
        attached_tgt = False
        try:
            if fg_tid and fg_tid != cur_tid:
                attached_fg = bool(self.user.AttachThreadInput(cur_tid, fg_tid, True))
            if tgt_tid and tgt_tid != cur_tid and tgt_tid != fg_tid:
                attached_tgt = bool(self.user.AttachThreadInput(cur_tid, tgt_tid, True))
            self.user.BringWindowToTop(wt.HWND(hwnd))
            ok = bool(self.user.SetForegroundWindow(wt.HWND(hwnd)))
            return ok or gui.GetForegroundWindow() == hwnd
        finally:
            if attached_tgt:
                self.user.AttachThreadInput(cur_tid, tgt_tid, False)
            if attached_fg:
                self.user.AttachThreadInput(cur_tid, fg_tid, False)

    def post_close(self, hwnd: int) -> None:
        gui.PostMessage(hwnd, 0x0010, 0, 0)

    def force_kill_pid(self, pid: int, app: str = "") -> None:
        require(pid and pid != os.getpid() and app.casefold().removesuffix(".exe") not in _NO_KILL_APPS,
                "不能强制结束系统关键进程或桌宠本体。")
        with _handle(api.OpenProcess(0x0001, False, pid)) as proc:
            api.TerminateProcess(proc, 1)

    def programs(self):
        """Return (is_foreground, safe_title, exe) tuples for visible windows."""
        found = []
        for w in self.visible_windows()[:25]:
            title = _SECRET.sub("[已脱敏]", w["title"])
            found.append((w["is_foreground"], title, w["exe"]))
        return found

    def close(self, win, *, force=False, guard):
        if not force:
            guard()
            gui.PostMessage(win.hwnd, 0x0010, 0, 0)  # WM_CLOSE preserves unsaved-work dialogs.
            return
        require(win.app not in _NO_KILL_APPS, "不能强制结束系统关键进程或桌宠本体。")
        with _handle(api.OpenProcess(0x1001, False, win.pid)) as proc:
            require(self._identity(proc) == (win.path, win.created), "进程身份已变化，未强制关闭。")
            windows = []
            gui.EnumWindows(
                lambda hwnd, _: windows.append(hwnd)
                if gui.IsWindowVisible(hwnd) and process.GetWindowThreadProcessId(hwnd)[1] == win.pid
                else None,
                None,
            )
            require(windows == [win.hwnd], "目标进程存在多个可见窗口，未强制关闭。")
            guard()
            api.TerminateProcess(proc, 1)

    def clipboard_raw(self) -> str | None:
        CF_UNICODETEXT = 13
        for _ in range(5):
            if self.user.OpenClipboard(None):
                try:
                    if not self.user.IsClipboardFormatAvailable(CF_UNICODETEXT):
                        return None
                    handle = self.user.GetClipboardData(CF_UNICODETEXT)
                    if not handle:
                        return None
                    ptr = self.kernel.GlobalLock(handle)
                    if not ptr:
                        return None
                    try:
                        return c.wstring_at(ptr)
                    finally:
                        self.kernel.GlobalUnlock(handle)
                finally:
                    self.user.CloseClipboard()
            time.sleep(0.025)
        return None

    def set_clipboard(self, text: str) -> bool:
        CF_UNICODETEXT = 13
        GMEM_MOVEABLE = 0x0002
        raw = (text + "\x00").encode("utf-16-le")
        for _ in range(5):
            if self.user.OpenClipboard(None):
                h = None
                try:
                    self.user.EmptyClipboard()
                    h = self.kernel.GlobalAlloc(GMEM_MOVEABLE, len(raw))
                    if not h:
                        return False
                    ptr = self.kernel.GlobalLock(h)
                    if not ptr:
                        self.kernel.GlobalFree(h)
                        return False
                    try:
                        c.memmove(ptr, raw, len(raw))
                    finally:
                        self.kernel.GlobalUnlock(h)
                    if not self.user.SetClipboardData(CF_UNICODETEXT, h):
                        self.kernel.GlobalFree(h)
                        return False
                    h = None
                    return True
                finally:
                    self.user.CloseClipboard()
            time.sleep(0.025)
        return False

    def paste_text(self, value: str, *, before_send) -> None:
        """Universal input: backup clipboard -> UTF-16 Ctrl+V -> restore clipboard (Unicode fallback)."""
        prev = self.clipboard_raw()
        if self.set_clipboard(value):
            try:
                time.sleep(0.03)
                self.combo((17, ord("V")), before_send=before_send)  # Ctrl+V
                time.sleep(0.08)
                return
            finally:
                if prev is not None:
                    time.sleep(0.06)
                    self.set_clipboard(prev)
        self._send(_unicode(value), before_send=before_send)

    def clipboard(self):
        require(self.user.OpenClipboard(None), "剪贴板正被占用。")
        try:
            raw = self.user.GetClipboardData(13)  # CF_UNICODETEXT only
            if not raw:
                return ""
            handle = wt.HANDLE(raw)
            size = self.kernel.GlobalSize(handle)
            require(size >= 2, "无可读取的剪贴板文字。")
            ptr = self.kernel.GlobalLock(handle)
            require(ptr, "无法读取剪贴板。")
            try:
                data = c.string_at(ptr, min(16384, size - size % 2))
                return data.decode("utf-16-le", "replace").partition("\0")[0]
            finally:
                self.kernel.GlobalUnlock(handle)
        finally:
            self.user.CloseClipboard()

    def _send(self, events, *, before_send=None):
        count = len(events)
        batch = (_Input * count)(*events)
        self.idle()
        if before_send is not None:
            before_send()
        sent = self.user.SendInput(count, batch, c.sizeof(_Input))
        if 0 < sent < count and (release := _releases(events[:sent])):
            self.user.SendInput(len(release), (_Input * len(release))(*release), c.sizeof(_Input))
        require(sent == count, "系统未完整接收输入，请核对目标窗口。")

    @staticmethod
    def idle():
        # Briefly wait if Ctrl/Alt are physically held so synthetic keys don't collide; never abort on mouse buttons.
        for _ in range(10):
            if not any(api.GetAsyncKeyState(vk) & 0x8000 for vk in (17, 18, 91, 92)):
                return
            time.sleep(0.025)

    def combo(self, keys, *, before_send=None):
        self._send(_combo(keys), before_send=before_send)

    def text(self, value):
        self._send(_unicode(value))

    def click(self, flags):
        self._send([_mouse(flags[0]), _mouse(flags[1])])

    def wheel(self, delta):
        self._send([_mouse(0x0800, delta * 120)])

    @staticmethod
    def move(point):
        api.SetCursorPos(point)

    @staticmethod
    def visible(win, point):
        child = gui.WindowFromPoint(point)
        return bool(child and gui.GetAncestor(child, 2) == win.hwnd and not _masked(child))

    @staticmethod
    def colors(win, points):
        dc = gui.GetDC(win.hwnd)
        try:
            left, top, _, _ = win.rect
            result = []
            for x, y in points:
                color = gui.GetPixel(dc, x - left, y - top)
                require(0 <= color < 0x1000000, "无法核对目标区域。")
                result.append((color & 255, (color >> 8) & 255, (color >> 16) & 255))
            return result
        finally:
            gui.ReleaseDC(win.hwnd, dc)

    def capture(self, win):
        from .vision import capture_client
        return capture_client(self.user, win)
