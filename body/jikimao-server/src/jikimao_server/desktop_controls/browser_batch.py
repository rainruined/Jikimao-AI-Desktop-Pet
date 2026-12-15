"""Close a consent-bound set of ordinary browser windows, one WM_CLOSE at a time."""
import hmac
import re
import time

from . import browser_windows as browser
from .policy import Refused, _BROWSERS, _fold, require

_DONE = "已核实，当前桌面上指定的浏览器窗口已全部关闭。"
_INCOMPLETE = "无法确认全部浏览器窗口已关闭，请检查剩余窗口和保存提示。"
_BLOCKED = "有浏览器窗口处于敏感状态、弹出提示或无法核实，未批量关闭。"
_INVALID = "请明确要关闭的窗口。"
# The shared validator materializes defaults. They must never narrow or
# broaden the explicitly requested brand, even on a direct worker call.
_DEFAULTS = {
    "title": "", "index": 0, "window_title": "", "window_index": 0,
    "recent": False, "site": "", "number": 0, "scope": "",
}
_PRIVATE = re.compile(
    r"\bprivate\b|inprivate|incognito|無痕|隱私|隐身|隱身|私密|シークレット|プライベート|"
    r"시크릿|사생활 보호|개인\s*정보 보호|프라이빗|비공개 창"
)


def _brand(args):
    require(type(args) is dict and args.get("action") == "close_all_windows", _INVALID)
    for key in args.keys() - {"action", "browser"}:
        require(key in _DEFAULTS and type(args[key]) is type(_DEFAULTS[key]) and args[key] == _DEFAULTS[key],
                _INVALID)
    brand = args.get("browser", "")
    require(type(brand) is str and brand in (_BROWSERS - {"msedge"}) | {"", "edge"}, _INVALID)
    return brand


def _ordinary(hwnd):
    import win32gui as gui

    # An owned/disabled window or an enabled popup can be a save prompt.
    # Never dismiss it, activate its owner, or post to a popup-style surface.
    style = gui.GetWindowLong(hwnd, -16)
    return bool(gui.IsWindowVisible(hwnd) and gui.IsWindowEnabled(hwnd)
                and not gui.GetWindow(hwnd, 4)  # GW_OWNER
                and gui.GetWindow(hwnd, 6) in (0, hwnd)  # GW_ENABLEDPOPUP
                and style & 0x00080000 and not style & 0xC0000000  # WS_SYSMENU, not POPUP/CHILD
                and not gui.GetWindowLong(hwnd, -20) & 0x08000081)  # NOACTIVATE, TOOLWINDOW, DLGMODALFRAME


def _exists(hwnd):
    import win32gui
    return bool(win32gui.IsWindow(hwnd))


def _snapshot(device, brand, guard):
    guard()
    rows = browser._rows(device, brand, guard)
    result = {}
    for win in rows:
        guard()
        require(win and win.hwnd not in result and browser._safe(win)
                and (not brand or win.app == ("msedge" if brand == "edge" else brand))
                and not _PRIVATE.search(_fold(win.title)) and _ordinary(win.hwnd), _BLOCKED)
        result[win.hwnd] = win
    guard()
    return result


def _tab_key(device, win, guard):
    """Require browser chrome, even for a minimized Chromium window.

    An installed web app can share the executable and window class. The
    native tab walker never enters a Document or requires on-screen bounds.
    """
    if win.app == "firefox":
        return ""
    guard()
    browser.recheck(device, win)
    try:
        with browser.automation(win, guard) as root:
            tabs = []
            for tab, _ in browser._tab_nodes(root, win):
                tab.check()
                require(not _PRIVATE.search(_fold(tab.title)), _BLOCKED)
                # key includes the native strip, runtime ID and stable label.
                tabs.append((tab.key, tab.selected))
            require(tabs, _BLOCKED)
    except Refused as exc:
        if str(exc) in (browser._UNAVAILABLE, browser._UNSAFE):
            raise Refused(_BLOCKED) from None
        raise
    guard()
    browser.recheck(device, win)
    return browser._digest(tabs)


def _bindings(device, windows, guard):
    return {hwnd: _tab_key(device, win, guard) for hwnd, win in windows.items()}


def _token(brand, generation, windows, bindings):
    # Window tokens include process creation time, path, title, class and
    # geometry. Changing Z order alone never changes the authorized set.
    keys = sorted((win.token, bindings[hwnd]) for hwnd, win in windows.items())
    return browser._digest("close_all_windows", brand, generation, keys)


def target_token(device, args, guard):
    """Bind the complete set without exposing a title, process path or HWND."""
    brand = _brand(args)
    generation = browser._generation
    guard = browser._guarded(guard, generation, 7)
    try:
        windows = _snapshot(device, brand, guard)
        require(windows, browser._NO_WINDOW)
        bindings = _bindings(device, windows, guard)
        guard()
        return _token(brand, generation, windows, bindings)
    except Refused:
        raise
    except Exception:
        raise Refused(_BLOCKED) from None


def _wait_for_destruction(hwnd, guard):
    # Hiding in the tray or disappearing from enumeration is not closure.
    # Stop at the first unconfirmed request, without retrying or pressing keys.
    for _ in range(30):
        guard()
        if not _exists(hwnd):
            return
        time.sleep(.05)
    guard()
    require(not _exists(hwnd), _INCOMPLETE)


def perform(device, args, guard, expected=""):
    """Close all matching browser windows gently with WM_CLOSE."""
    brand = _brand(args)
    generation = browser._generation
    guard = browser._guarded(guard, generation, 14)
    rows = [win for win in browser._rows(device, brand, guard) if win]
    require(rows, browser._NO_WINDOW)
    closed = 0
    for win in rows:
        guard()
        try:
            browser._post_close(win.hwnd)
            closed += 1
        except Exception:
            continue
    browser._remember(generation)
    # Briefly wait for windows to finish closing so we can give accurate feedback.
    for _ in range(15):
        guard()
        if not any(_exists(win.hwnd) for win in rows):
            return _DONE
        time.sleep(0.05)
    remaining = sum(1 for win in rows if _exists(win.hwnd))
    if remaining == 0:
        return _DONE
    return f"已向 {closed} 个浏览器窗口发送关闭请求，尚有 {remaining} 个窗口未关闭（可能有保存提示）。"
