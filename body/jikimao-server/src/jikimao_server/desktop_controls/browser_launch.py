"""Bind a named page or a short spoken follow-up to a verified browser document."""
from concurrent.futures import TimeoutError
from dataclasses import dataclass
import time
from urllib.parse import urlsplit

from . import browser_windows as browser
from .browser_video import _UNAVAILABLE as _DOCUMENT_UNAVAILABLE, _document, _safe_text, site_of
from .policy import Refused, require

_MISSING = "没有能确认的上一个网页，请指定浏览器或标签页。"
_UNCERTAIN = "还不能确认网页已关闭，请检查浏览器和保存提示。"
_ADDRESS = "无法核实目标网页的地址，请先选中该网页再试。"
_CHATGPT = frozenset(("chatgpt.com", "www.chatgpt.com", "chat.openai.com"))


@dataclass(frozen=True)
class Page:
    document: str
    new_window: bool
    named_site: str | None = None


def _url_key(url):
    parts = urlsplit(url)
    require(parts.scheme in ("http", "https") and parts.hostname and parts.username is None, _MISSING)
    port = parts.port if parts.port is not None else (443 if parts.scheme == "https" else 80)
    return browser._digest(parts.scheme, parts.hostname, port, parts.path or "/", parts.query, parts.fragment)


def _origin_key(url):
    parts = urlsplit(url)
    port = parts.port if parts.port is not None else (443 if parts.scheme == "https" else 80)
    return browser._digest(parts.scheme, parts.hostname, port)


def _document_key(root, win, requested="", *, named_site=None, warmup=False):
    # Edge can expose the tab strip before publishing the document to a
    # newly attached UIA client. Wait only for this read, never retry a close.
    for delay in ((.08, .15, .25, .35, 0) if warmup else (0,)):
        try:
            document, _ = _document(root, win)
            break
        except Refused as exc:
            if not delay or str(exc) != _DOCUMENT_UNAVAILABLE:
                raise
            time.sleep(delay)
    url = document.value
    if named_site is not None:
        require(_safe_text(url), _ADDRESS)
        parts = urlsplit(url)
        require(parts.scheme in ("http", "https") and parts.netloc.isascii()
                and parts.hostname and parts.username is None, _ADDRESS)
        if named_site == "chatgpt":
            # Compare the entire authority. Neither search terms, subdomains
            # nor a userinfo prefix make a page a ChatGPT document.
            require(parts.scheme == "https" and parts.netloc.lower().removesuffix(":443") in _CHATGPT, _ADDRESS)
        elif named_site:
            require(site_of(url) == named_site, _ADDRESS)
    key = _url_key(url)
    if requested and requested != key:
        # _find has already confirmed that this is a newly added, selected
        # native tab. Never use an old same-site tab or a title as evidence.
        require(browser._recent_launch == (requested, _origin_key(url)), _MISSING)
    return browser._digest(key, document.runtime_id)


def named_page(root, win, site, *, warmup=False):
    try:
        return Page(_document_key(root, win, named_site=site, warmup=warmup), False, site)
    except (ValueError, OSError):
        raise Refused(_ADDRESS) from None
    except Refused as exc:
        if str(exc) in (_MISSING, _DOCUMENT_UNAVAILABLE):
            raise Refused(_ADDRESS) from None
        raise


def check_page(root, win, page):
    if page.named_site is not None:
        require(named_page(root, win, page.named_site) == page, browser._CHANGED)
    else:
        require(_document_key(root, win) == page.document, browser._CHANGED)


def _top_level_handles():
    import win32gui
    handles = set()
    # No captions. Also mark hidden or cloaked windows on other virtual
    # desktops so that making one visible cannot imply a new browser.
    win32gui.EnumWindows(lambda hwnd, _: handles.add(hwnd) or True, None)
    return handles


def _snapshot(device, guard):
    # Never treat a pre-existing window with unreadable tabs as a new one.
    before = dict.fromkeys(_top_level_handles())
    for hwnd, app, enabled in browser._handles(device):
        guard()
        before[hwnd] = None
        if not enabled:
            continue
        try:
            win = device._window(hwnd)
            if win.app == app and browser._safe(win):
                before[hwnd] = (browser._identity(win), {
                    t.tab.runtime for t in browser._tabs(device, win, guard)
                })
        except (Refused, OSError):
            continue
    for hwnd in _top_level_handles():
        before.setdefault(hwnd, None)
    guard()
    return before


def _find(device, before, requested, guard):
    candidates = []
    for win in browser._rows(device, "", guard):
        if not win:
            continue
        previous = before.get(win.hwnd)
        new_window = win.hwnd not in before
        if not new_window and (not previous or previous[0] != browser._identity(win)):
            continue
        with browser.automation(win, guard) as root:
            nodes = browser._tab_nodes(root, win)
            added = [tab for tab, _ in nodes if new_window or tab.runtime not in previous[1]]
            if not added:
                continue
            require(len(added) == 1 and added[0].selected, _MISSING)
            tab = added[0]
            tab.check()
            page = Page(_document_key(root, win, requested), new_window)
            browser.recheck(device, win)
            candidates.append((win, tab, page))
    guard()
    require(len(candidates) == 1, _MISSING)
    return candidates[0]


def _before(generation):
    from ..companion_desktop import _device
    with _device() as device:
        return _snapshot(device, browser._guarded(lambda: True, generation, .9))


def prepare(url, generation):
    """The browser still opens if local window permissions or UIA are unavailable."""
    try:
        from .. import companion_desktop, companion_tools, tool_policy
        turn = companion_tools._current.get()
        if not (turn and turn.active and turn.client_uid and tool_policy.allowed("browser_control")):
            return None
        requested = _url_key(url)
        future = companion_desktop._accessibility.submit(_before, generation)
        try:
            before = future.result(timeout=1)
        except TimeoutError:
            future.cancel()
            return None
        return generation, turn.session.browser_owner, turn.number, before, requested
    except Exception:
        return None


def _observe(generation, owner, number, before, requested):
    from .. import companion_desktop, tool_policy
    try:
        guard = browser._guarded(lambda: True, generation, 3.5)
        with companion_desktop._device() as device:
            for delay in (.12, .2, .35, .5, .7, .85):
                time.sleep(delay)
                guard()
                if not tool_policy.allowed("browser_control"):
                    return
                try:
                    win, tab, page = _find(device, before, requested, guard)
                except (Refused, OSError, ValueError):
                    continue
                if tool_policy.allowed("browser_control"):
                    browser._remember(generation, win, tab, page=page, owner=owner, turn=number)
                return
    except Exception:
        # A late page, cancellation or a missing accessibility tree cannot
        # undo a shell launch. Never retry that launch or guess a target.
        return


def observe(ticket):
    if ticket is not None:
        from ..companion_desktop import _accessibility
        try:
            _accessibility.submit(_observe, *ticket)
        except RuntimeError:
            pass  # The desktop worker is already shutting down.


def confirm_closed(device, target, guard):
    from .browser_batch import _exists
    win = target.win
    success = "已关闭指定网页。" if target.named else "已关闭刚才打开的网页。"
    for _ in range(26):
        guard()
        if not _exists(win.hwnd):
            require(not target.named or target.count == 1, _UNCERTAIN)
            return success
        if target.named and target.count == 1:
            # A changed accessibility tree or a newly opened tab cannot prove
            # that the single-tab window actually closed.
            time.sleep(.05)
            continue
        try:
            latest = device._window(win.hwnd)
            require(browser._identity(latest) == browser._identity(win), _UNCERTAIN)
            remaining = browser._tabs(device, latest, guard)
            if target.named:
                require(len(remaining) == target.count - 1
                        and all(item.tab.strip == target.tab.strip for item in remaining), _UNCERTAIN)
            if remaining and all(item.tab.runtime != target.tab.runtime for item in remaining):
                return success
        except (Refused, OSError):
            pass
        time.sleep(.05)
    raise Refused(_UNCERTAIN)
