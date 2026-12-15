"""One-turn reference to a newly launched, independently verified local app window."""
from concurrent.futures import TimeoutError
from dataclasses import dataclass, field
import hmac
import ntpath
import re
import time

from . import browser_batch, browser_intent, browser_launch, browser_windows as browser, window_targets
from .policy import Refused, _BLOCKED_APPS, _BROWSERS, _SECRET, _fold, require

_MISSING = "无法确认刚才打开的应用窗口，请直接说出应用名称。"
_UNCERTAIN = "还不能确认应用窗口已关闭，请检查保存提示或系统托盘。"
_DONE = "已关闭刚才打开的应用窗口。"
_EXCLUDED = _BLOCKED_APPS | _BROWSERS | {
    "edge", "browser", "chromium", "iexplore", "msedgewebview2", "chrome_proxy", "msedge_proxy",
    "brave_proxy", "vivaldi_proxy", "opera_gx", "qqbrowser", "360se", "360chrome", "360chromex",
    "waterfox", "librewolf", "thorium", "yandex", "arc", "whale", "zen",
}
_OBJECT = re.compile(
    r"页|頁|浏览器|窗口|标签|选项卡|网站|网页|タブ|ページ|ブラウザ|ウ[ィイ]ンド|サイト|"
    r"창|탭|페이지|브라우저|browser|window|page|tab|website", re.I,
)
_DEFAULTS = {"browser": "", "title": "", "index": 0, "window_title": "", "window_index": 0,
             "site": "", "number": 0, "scope": ""}


@dataclass(frozen=True)
class _Scope:
    generation: int
    owner: object = field(repr=False)
    session_key: str
    turn: int
    expires: float
    app_key: str
    path_key: str


@dataclass(frozen=True)
class _Ticket:
    scope: _Scope
    handles: frozenset[int] = field(repr=False)
    earliest: int


@dataclass(frozen=True)
class _Reference:
    scope: _Scope
    identity: str
    instance: str


_reference: _Reference | None = None


def _turn():
    from ..companion_tools import _current
    return _current.get()


def _enabled():
    from ..tool_policy import allowed
    return allowed("close_app") and allowed("browser_control")


def _submit(func, *args):
    from ..companion_desktop import _accessibility
    return _accessibility.submit(func, *args)


def _device():
    from ..companion_desktop import _device as device
    return device()


def _session(*, followup=False):
    turn = _turn()
    owner, number = browser._owner()
    require(owner is not None and turn and turn.active and turn.client_uid
            and turn.session.browser_owner is owner and turn.number == number == turn.session.number, _MISSING)
    if followup:
        line = re.sub(r"\s+", "", browser_intent._request_line(turn.text))
        # The same close_tab/recent tool arguments also describe an explicit
        # page request. Only an objectless owner utterance can resolve to an app.
        require(browser_intent._FOLLOW_UP.fullmatch(line) and not _OBJECT.search(line), _MISSING)
    return owner, number, browser._digest(turn.client_uid, turn.history_uid, turn.session.role)


def _check(scope):
    require(scope.generation == browser._generation and browser._recent is None
            and time.monotonic() < scope.expires and _enabled(), _MISSING)


def _followup(scope):
    _check(scope)
    owner, number, key = _session(followup=True)
    require(owner is scope.owner and number == scope.turn + 1 and key == scope.session_key, _MISSING)


def _filetime():
    # Windows GetProcessTimes uses 100 ns intervals from 1601 UTC.
    return time.time_ns() // 100 + 116444736000000000


def _sole_handle(device, scope):
    """Filter by keyed process basename before querying any window caption."""
    found = None
    for hwnd, app, enabled in window_targets.application_handles(device):
        if browser._digest(app) != scope.app_key:
            continue
        require(enabled and not found and app not in _EXCLUDED, _MISSING)
        found = hwnd
    return found


def _before(scope):
    _check(scope)
    with _device() as device:
        require(not _sole_handle(device, scope), _MISSING)
        handles = frozenset(browser_launch._top_level_handles())
    _check(scope)
    return handles


def prepare(target, generation):
    """Best effort only. A missing reference must never prevent launching the app."""
    try:
        if not isinstance(target, str) or not re.fullmatch(r"[A-Za-z]:[\\/][^:*?\"<>|]+\.exe", target, re.I):
            return None
        path = ntpath.normcase(ntpath.normpath(target))
        app = ntpath.basename(path).casefold().removesuffix(".exe")
        if not app or app in _EXCLUDED:
            return None
        owner, number, key = _session()
        scope = _Scope(generation, owner, key, number, time.monotonic() + 60,
                       browser._digest(app), browser._digest(path))
        _check(scope)
        future = _submit(_before, scope)
        try:
            before = future.result(timeout=1)
        except TimeoutError:
            future.cancel()
            return None
        _check(scope)
        return _Ticket(scope, before, _filetime())
    except Exception:
        return None


def _process(device, hwnd):
    import win32api
    import win32process

    pid = win32process.GetWindowThreadProcessId(hwnd)[1]
    proc = win32api.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    try:
        path, created = device._identity(proc)
        return pid, created, browser._digest(ntpath.normcase(path))
    finally:
        proc.Close()


def _candidate(device, scope, *, ticket=None, pid=None, latest=0, instance=""):
    hwnd = _sole_handle(device, scope)
    if not hwnd:
        return None
    require(ticket is None or hwnd not in ticket.handles, _MISSING)
    actual, created, path_key = _process(device, hwnd)
    require(path_key == scope.path_key and (pid is None or pid == actual), _MISSING)
    require(not instance or instance == browser._digest(hwnd, actual, created), _MISSING)
    if ticket:
        require(ticket.earliest <= int(created) <= latest, _MISSING)
    _check(scope)
    require(browser_batch._ordinary(hwnd), _MISSING)
    win = device._window(hwnd)
    require(win.hwnd == hwnd and win.pid == actual and win.created == created
            and browser._digest(ntpath.normcase(win.path)) == scope.path_key
            and browser._digest(win.app) == scope.app_key and win.app not in _EXCLUDED
            and win.allowed() and not _SECRET.search(_fold(win.title)), _MISSING)
    return win


def _observe(ticket, pid, latest):
    global _reference
    scope = ticket.scope
    try:
        with _device() as device:
            seen = None
            for delay in (.12, .2, .35, .5, .7, .85):
                time.sleep(delay)
                _check(scope)
                win = _candidate(device, scope, ticket=ticket, pid=pid, latest=latest)
                if win is None:
                    require(seen is None, _MISSING)
                    continue
                identity = browser._identity(win)
                if seen is None:
                    seen = identity
                    continue
                require(identity == seen, _MISSING)
                _check(scope)
                with browser._lock:
                    if scope.generation == browser._generation and browser._recent is None:
                        _reference = _Reference(scope, identity, browser._digest(win.hwnd, win.pid, win.created))
                return
    except Exception:
        # Do not bind a replacement, a reused HWND, or a transient splash.
        return


def observe(ticket, pid=None):
    """Capture the Popen time boundary on the calling thread, never in a late worker."""
    if ticket is None or (pid is not None and (type(pid) is not int or pid <= 0)):
        return
    try:
        latest = _filetime()
        _check(ticket.scope)
        _submit(_observe, ticket, pid, latest)
    except Exception:
        return


def _arguments(args):
    return (type(args) is dict and args.get("action") == "close_tab" and args.get("recent") is True
            and all(k in _DEFAULTS and type(args[k]) is type(_DEFAULTS[k]) and args[k] == _DEFAULTS[k]
                    for k in args.keys() - {"action", "recent"}))


def matches(args):
    reference = _reference
    if not reference or not _arguments(args):
        return False
    try:
        _followup(reference.scope)
        return True
    except Exception:
        return False


def _bound(device, args, guard):
    reference = _reference
    require(reference and _arguments(args), _MISSING)
    scope = reference.scope
    browser._check(guard)
    _followup(scope)
    win = _candidate(device, scope, instance=reference.instance)
    require(win and reference is _reference and browser._identity(win) == reference.identity, _MISSING)
    browser._check(guard)
    _followup(scope)
    token = browser._digest("recent_app", scope.generation, scope.session_key, scope.turn, win.token)
    return reference, win, token


def target_token(device, args, guard):
    try:
        return _bound(device, args, guard)[2]
    except Refused:
        raise
    except Exception:
        raise Refused(_MISSING) from None


def perform(device, args, guard, expected):
    global _reference
    consumed = False
    try:
        require(type(expected) is str and re.fullmatch(r"[0-9a-f]{64}", expected), _MISSING)
        reference, win, token = _bound(device, args, guard)
        require(hmac.compare_digest(token, expected), _MISSING)
        scope = reference.scope

        def check():
            browser._check(guard)
            _followup(scope)

        device.idle()
        check()
        require(_candidate(device, scope, instance=reference.instance) == win, _MISSING)
        with browser._lock:
            require(reference is _reference and scope.generation == browser._generation, _MISSING)
            _reference = None
            consumed = True
        # Windows.close rechecks the full token and enabled state, then calls
        # check immediately before its sole WM_CLOSE. Never retry a prompt.
        device.close(win, force=False, guard=check)
        for _ in range(30):
            check()
            if not browser_batch._exists(win.hwnd):
                return _DONE
            time.sleep(.05)
        raise Refused(_UNCERTAIN)
    except Refused:
        if consumed:
            raise Refused(_UNCERTAIN) from None
        raise
    except Exception:
        raise Refused(_UNCERTAIN if consumed else _MISSING) from None
    finally:
        if consumed:
            browser._remember(scope.generation)
