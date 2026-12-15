"""Targeted media actions. No foreground input, focus stealing or toggle fallback."""
from contextlib import nullcontext
import ctypes as c
from ctypes import wintypes as wt
import os
import re

from . import smtc
from .policy import require

_POT_STATES = {1: "paused", 2: "playing"}
_POT_CLASSES = {"potplayer", "potplayer64", "potplayer32"}
_POT_EXES = {"potplayermini", "potplayermini32", "potplayermini64"}
_BROWSERS = {
    "chrome": r"(?:google\.)?chrome",
    "edge": r"(?:msedge|microsoft\.microsoftedge|microsoftedge)",
    "firefox": r"(?:firefox|mozilla\.firefox|308046b0af4a39cb|e7cf176e110c211b)",
    "brave": r"brave(?:browser)?",
    "vivaldi": r"vivaldi",
    "opera": r"opera(?:software)?",
}
# Match a site suffix on the active tab, not a search query mentioning the site.
_BILI_TAB = re.compile(
    r"(?:^|[\s_–—|·-])(?:哔哩哔哩(?:直播)?|bilibili(?:\.com)?)"
    r"(?:\s+[-–—|]\s+(?:个人|工作|学校|Profile\s+\d+|个人资料\s*\d+))?"
    r"(?:\s+[-–—|]\s+(?:Google Chrome|Microsoft Edge|Mozilla Firefox|Opera|Brave|Vivaldi))?\s*$", re.I,
)
_LABELS = {
    "play": "继续播放", "pause": "暂停", "play_pause": "切换播放状态",
    "next": "播放下一个", "prev": "播放上一个",
    "seek_forward": "快进", "seek_backward": "快退", "seek_to": "跳转到",
}


def _app_id(source):
    # AppUserModelIDs can have a profile suffix or a package family. A mere
    # occurrence of 'chrome' in an unrelated application's ID is insufficient.
    source = source.casefold()
    for name, pattern in _BROWSERS.items():
        if re.fullmatch(pattern + r"(?:[._!\\-].*)?", source):
            return name
    if re.fullmatch(r"potplayer(?:mini)?(?:32|64)?(?:[._!\\-].*)?", source):
        return "potplayer"
    return "other"


def _foreground_device():
    from .win32 import Windows
    return Windows()


def foreground_playback_state() -> str:
    """Off-loop, read-only hint for an active watch. Return an empty string on uncertainty.

    GSMTC exposes a browser application ID, not a tab identity. Require the site
    marker on the foreground window and exactly one session for that browser.
    Never enumerate windows, retrieve media metadata or retain any titles.
    """
    if os.name != "nt":
        return ""
    try:
        with _foreground_device() as device:
            win = device.current()
            if not win.allowed():
                return ""
            kind = win.kind.casefold()
            if win.app in _POT_EXES and kind in _POT_CLASSES:
                # Both tokens must be for the active window, including focus.
                if device.current().token != win.token:
                    return ""
                state = _POT_STATES.get(_pot_message(device, win.hwnd, 0x5006), "")
            else:
                if win.app not in ("chrome", "msedge", "firefox", "brave", "vivaldi", "opera"):
                    return ""
                browser = "edge" if win.app == "msedge" else win.app
                expected = "mozillawindowclass" if browser == "firefox" else "chrome_widgetwin_1"
                if kind != expected or not _BILI_TAB.search(win.title):
                    return ""
                with smtc.sessions() as sessions:
                    matches = [s for s in sessions if _app_id(s.source) == browser]
                    if len(matches) != 1 or device.current().token != win.token:
                        return ""
                    state = matches[0].state()
            if state in ("playing", "paused") and device.current().token == win.token:
                return state
    except Exception:
        # A closing app, denied access or a timed-out query leaves the state unknown.
        pass
    return ""


def _choose(sessions, args):
    target = args["target"]
    candidates = []
    for item in sessions:
        app = _app_id(item.source)
        if target not in ("", "auto", app) and not (target == "browser" and app in _BROWSERS):
            continue
        state = item.state()
        if state:
            candidates.append((item, state))
    if len(candidates) > 1 and args["action"] != "play":
        playing = [(item, state) for item, state in candidates if state == "playing"]
        if len(playing) == 1:
            candidates = playing
    require(candidates, "没有找到匹配的播放会话，请先在目标播放器或网页播放媒体。")
    require(len(candidates) == 1, "有多个播放会话，请指定播放器或浏览器，并只保留一个目标。")
    return candidates[0]


def _apply(sessions, args, guard):
    selected, state = _choose(sessions, args)
    guard()
    action = args["action"]
    if (action, state) == ("pause", "paused"):
        return "当前已经暂停。"
    if (action, state) == ("play", "playing"):
        return "当前已经在播放。"
    selected.send(args, guard)
    amount = f" {args['seconds']} 秒" if action.startswith("seek_") else ""
    return f"已请求{_LABELS[action]}{amount}。"


def control(device, args, guard):
    guard()
    target = args["target"]
    auto = target in ("", "auto")
    players = _pot_players(device, guard) if auto or target == "potplayer" else []
    # Explicit PotPlayer requests do not require Windows media integration.
    source = nullcontext([]) if target == "potplayer" else smtc.sessions()
    with source as others:
        if players:
            others = [s for s in others if _app_id(s.source) != "potplayer"]
        return _apply([*players, *others], args, guard)


def _pot_players(device, guard):
    from .win32 import gui
    handles = []
    gui.EnumWindows(lambda hwnd, _: handles.append(hwnd) or True, None)
    players = []
    for hwnd in handles:
        try:
            if gui.GetClassName(hwnd).casefold() not in _POT_CLASSES:
                continue
            win = device._window(hwnd)
            if win.app in _POT_EXES:
                players.append(_PotPlayer(device, win, guard))
        except Exception:
            # Ignore windows which closed, changed or failed the access checks.
            continue
    return players


def _pot_message(device, hwnd, code, value=0):
    result = c.c_size_t()
    ok = device.user.SendMessageTimeoutW(
        wt.HWND(hwnd), wt.UINT(0x0400), wt.WPARAM(code), wt.LPARAM(value),
        wt.UINT(0x22), wt.UINT(350), c.byref(result))  # ABORTIFHUNG | ERRORONEXIT
    require(ok, "播放器未响应，请先核对播放状态。")
    return result.value


class _PotPlayer:
    """Only the six playback messages supported by the PotPlayer WM_USER API."""
    source = "potplayer"

    def __init__(self, device, window, guard):
        self.device = device
        self.window = window
        self.guard = guard

    def _call(self, code, value=0):
        self.guard()
        win = self.device._window(self.window.hwnd)
        require(win.app in _POT_EXES and win.kind.casefold() in _POT_CLASSES and win.token == self.window.token,
                "播放器窗口已变化，已停止本次操作。")
        require(code in (0x5002, 0x5004, 0x5005, 0x5006, 0x5007, 0x5008), "未知媒体操作。")
        self.guard()
        return _pot_message(self.device, win.hwnd, code, value)

    def state(self):
        return _POT_STATES.get(self._call(0x5006), "")

    def send(self, args, guard):
        action = args["action"]
        if action in ("pause", "play", "play_pause"):
            self._call(0x5007, {"pause": 1, "play": 2, "play_pause": 0}[action])
        elif action in ("prev", "next"):
            self._call(0x5008, int(action == "next"))
        else:
            require(action in ("seek_to", "seek_forward", "seek_backward"), "未知媒体操作。")
            end = self._call(0x5002)
            require(0 < end <= 2**31 - 1, "这个媒体没有可跳转的播放进度。")
            offset = args["seconds"] * 1000
            if action != "seek_to":
                pos = self._call(0x5004)
                require(0 <= pos <= end, "暂时无法核对播放器进度。")
                offset = pos + offset if action == "seek_forward" else pos - offset
            self._call(0x5005, max(0, min(offset, end)))
