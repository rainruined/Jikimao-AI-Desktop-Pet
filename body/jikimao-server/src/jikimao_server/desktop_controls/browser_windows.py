"""Resolve Windows browsers locally. Titles and accessibility IDs never leave the worker."""
from dataclasses import dataclass, field, replace
import hashlib
import hmac
import json
import re
from threading import Lock
import time
from typing import TYPE_CHECKING

from .policy import Refused, Window, _BROWSERS, _KEY, _RISK, _SECRET, _clean, _fold, require, validate
from .windows_uia import automation

if TYPE_CHECKING:
    from .browser_launch import Page

_NO_WINDOW = "没有找到符合条件的浏览器窗口。"
_NO_TAB = "没有找到符合条件的浏览器标签页。"
_MULTI_WINDOW = "匹配到多个浏览器窗口，请指定窗口标题或序号。"
_MULTI_TAB = "匹配到多个标签页，请指定窗口或标签页序号。"
_CHANGED = "浏览器目标已变化，请重新指定。"
_UNAVAILABLE = "无法安全读取浏览器控件，请手动操作。"
_FOREGROUND = "无法确认浏览器已切换，请手动操作。"
_LAST = "这是窗口中的最后一个标签页，请明确要求关闭窗口。"
_NO_CLOSE = "无法安全关闭该标签页，请手动操作。"
_UNSURE = "无法确认浏览器目标，请明确指定窗口或标签页。"
_UNSAFE = "该浏览器目标不可操作。"
_CLASSES = {app: "mozillawindowclass" if app == "firefox" else "chrome_widgetwin_1" for app in _BROWSERS}
_SITES = {
    "bilibili": ("哔哩哔哩", "bilibili", "b站"),
    "youtube": ("youtube", "油管", "ユーチューブ", "유튜브"),
    "niconico": ("niconico", "ニコニコ", "ニコ動"),
    "chatgpt": ("chatgpt", "gpt", "openai"),
    "claude": ("claude",),
    "deepseek": ("deepseek",),
    "gemini": ("gemini",),
    "github": ("github",),
    "bangumi": ("bangumi", "bgm.tv", "番组计划", "番剧"),
    "google": ("google", "谷歌"),
    "baidu": ("baidu", "百度"),
    "zhihu": ("zhihu", "知乎"),
    "x": ("x.com", "twitter", " / x"),
}
_CLOSE_NAMES = frozenset((
    "close", "close tab", "close this tab", "关闭", "关闭标签页", "关闭此标签页", "关闭选项卡",
    "关闭此选项卡", "關閉", "關閉分頁", "關閉索引標籤", "閉じる", "タブを閉じる", "このタブを閉じる",
    "닫기", "탭 닫기", "이 탭 닫기",
))


def _check(guard):
    require(guard() is not False, "本次操作已取消。")


def _digest(*state):
    return hmac.new(_KEY, json.dumps(state, sort_keys=True).encode(), hashlib.sha256).hexdigest()


def _identity(win):
    return _digest(win.hwnd, win.pid, win.created, win.path, win.kind)


def _safe(win):
    return bool(win.allowed() and _CLASSES.get(win.app) == win.kind.casefold())


def _handles(device):
    from .window_targets import application_handles
    return application_handles(device, classes=_CLASSES)


def _rows(device, browser, guard):
    app = {"edge": "msedge", "browser": "", "auto": ""}.get(browser, browser)
    require(not app or app in _BROWSERS, _UNSURE)
    rows = []
    for hwnd, actual, enabled in _handles(device):
        _check(guard)
        if app and actual != app:
            continue
        # Preserve a blocked browser's ordinal. "Close the first tab" must
        # never silently fall through to the next window behind a login page.
        try:
            win = device._window(hwnd) if enabled else None
            rows.append(win if win and win.app == actual and _safe(win) else None)
        except Exception:
            rows.append(None)
    return rows


def windows(device, browser=""):
    return [win for win in _rows(device, browser, lambda: True) if win]


def _foreground():
    import win32gui
    return win32gui.GetForegroundWindow()


def _minimized(hwnd):
    import win32gui
    return win32gui.IsIconic(hwnd)


def _post_close(hwnd):
    import win32gui
    win32gui.PostMessage(hwnd, 0x0010, 0, 0)  # WM_CLOSE, never terminate a process


def recheck(device, win):
    latest = device._window(win.hwnd)
    require(_safe(latest) and _identity(latest) == _identity(win), _CHANGED)
    return latest


def activate(device, win, guard, *, allow_background_tab=False):
    """Request foreground once. Never inject Alt, attach input queues or click."""
    from ctypes import wintypes as wt
    _check(guard)
    recheck(device, win)
    origin = _foreground()
    restored = _minimized(win.hwnd)
    if restored:
        device.idle()
        _check(guard)
        require(device.user.ShowWindowAsync(wt.HWND(win.hwnd), 9), _FOREGROUND)  # SW_RESTORE
        for _ in range(20):
            _check(guard)
            if not _minimized(win.hwnd):
                break
            time.sleep(.015)
        require(not _minimized(win.hwnd), _FOREGROUND)
        latest = device._window(win.hwnd)
        require(_safe(latest) and _identity(latest) == _identity(win) and latest.title == win.title, _CHANGED)
        win = latest
    if _foreground() != win.hwnd:
        require(_foreground() in (origin, 0), _FOREGROUND)
        recheck(device, win)
        device.idle()
        _check(guard)
        if not device.user.SetForegroundWindow(wt.HWND(win.hwnd)):
            # A speech worker may not own the foreground. Native TabItem
            # selection still targets the verified HWND without input events.
            require(allow_background_tab and origin and _foreground() == origin, _FOREGROUND)
            _check(guard)
            return recheck(device, win)
        for _ in range(20):
            _check(guard)
            if _foreground() not in (origin, 0):
                break
            time.sleep(.015)
    require(_foreground() == win.hwnd, _FOREGROUND)
    active = device.current()
    require(_safe(active) and replace(active, focus=win.focus, focus_kind=win.focus_kind).token == win.token,
            _CHANGED)
    return active


@dataclass(frozen=True)
class _Tab:
    runtime: tuple
    strip: tuple
    title: str = field(repr=False)
    selected: bool
    enabled: bool

    @property
    def key(self):
        return _digest(self.runtime, self.strip, self.title)

    def check(self):
        text = _fold(self.title)
        require(self.enabled and text and len(text) < 1024, _UNSAFE)


@dataclass(frozen=True)
class _Target:
    win: Window
    tab: _Tab | None = None
    position: int = 0
    page: "Page | None" = None
    count: int = 0
    named: bool = False

    def token(self, args):
        tab = (self.tab.key, self.tab.selected, self.position) if self.tab else None
        page = (self.page.document, self.page.new_window, self.page.named_site) if self.page else None
        return _digest(self.win.token, tab, page, self.count, self.named, args, _generation)


@dataclass(frozen=True)
class _Recent:
    window: str
    tab: str = ""
    expires: float = field(default_factory=lambda: time.monotonic() + 60)
    page: "Page | None" = None
    owner: object | None = field(default=None, repr=False)
    turn: int = 0


# Keep only process-keyed digests. A missing previous target is not authorization
# to try the next browser. Requests are serialized by the desktop worker.
_recent: _Recent | None = None
_recent_launch: tuple[str, str] | None = None
_generation = 0
_lock = Lock()


def invalidate_recent():
    """Forget old references on a new launch or owner-session change."""
    global _recent, _recent_launch, _generation
    with _lock:
        _recent = None
        _recent_launch = None
        _generation += 1
        return _generation


def note_url_launch(url: str, label: str = ""):
    """Allow same-origin redirects only when observing a newly created tab."""
    global _recent_launch
    from .browser_launch import _url_key, _origin_key
    try:
        launch = (_url_key(url), _origin_key(url))
    except (Refused, ValueError):
        launch = None
    with _lock:
        _recent_launch = launch


def _owner():
    from ..companion_tools import _current
    turn = _current.get()
    if turn and turn.active:
        return turn.session.browser_owner, turn.number
    return None, 0


def _remember(generation, win=None, tab=None, *, page=None, owner=None, turn=0):
    global _recent, _recent_launch
    # A close request consumes the reference even if a save prompt keeps the
    # handle alive. Do not redirect a repeated request to the window behind it.
    key = _digest(_identity(win), win.title) if win else ""
    if win and owner is None:
        owner, turn = _owner()
    tab_key = tab.key if tab else ""
    if page:
        # A loading page's caption can change after the shell returns. Bind
        # to the process, native tab and verified document instead.
        key = _identity(win)
        tab_key = _digest(tab.runtime, tab.strip)
    with _lock:
        if _generation == generation:
            _recent = _Recent(key, tab_key, page=page, owner=owner, turn=turn)
            if win is None:
                _recent_launch = None


def _guarded(guard, generation, budget):
    expires = time.monotonic() + budget

    def check():
        _check(guard)
        require(_generation == generation, _CHANGED)
        require(time.monotonic() < expires, "桌面操作超时，已停止后续操作。")

    return check


def _normal(text):
    return " ".join(_fold(text).split())


def _named_site(title):
    query = _normal(title)
    if re.fullmatch(r"(?:chat[ -]?)?g\s*p\s*t|(?:www\.)?chatgpt\.com|chat\.openai\.com", query):
        return "chatgpt"
    return next((site for site, aliases in _SITES.items() if query in aliases), "")


def _title_matches(items, title, label, *, closing=False):
    query = _normal(title)
    require(query, _UNSURE)
    aliases = next((group for group in _SITES.values() if query in group), (query,))
    labels = [(_normal(label(item)), item) for item in items]
    if closing and _named_site(query) == "chatgpt":
        return [item for name, item in labels if re.search(
            r"(?<![a-z0-9])(?:chat[ -]?)?g\s*p\s*t(?![a-z0-9])|chat\.openai\.com", name)]
    if not closing and (exact := [item for name, item in labels if name == query]):
        return exact
    return [item for name, item in labels if any(alias in name for alias in aliases)]


def _choose_window(device, rows, title, index, recent, *, closing=False, named=False):
    require(not (index and title), _UNSURE)
    usable = [win for win in rows if win]
    if title:
        found = _title_matches(usable, title, lambda win: win.title, closing=closing)
        require(len(found) <= 1, _MULTI_WINDOW)
        require(found, _NO_WINDOW)
        return found[0]
    if recent and not index and (prior := _recent):
        require(prior.window and time.monotonic() < prior.expires, _CHANGED)
        owner, number = _owner()
        require(prior.owner is owner and (not owner or number == prior.turn + 1), _CHANGED)
        found = [win for win in usable if (_identity(win) if prior.page else
                                           _digest(_identity(win), win.title)) == prior.window]
        require(len(found) == 1, _CHANGED)
        return found[0]
    require(rows and (index == 0 or 1 <= index <= len(rows)), _NO_WINDOW)
    win = rows[(index or 1) - 1]
    require(win, _UNSAFE)
    if closing and not index and (recent or not named or len(rows) > 1):
        foreground = _foreground()
        # Without a stored reference, "recent" cannot choose an arbitrary
        # background window. A pet overlay alone does not settle a tie.
        allow_pet = not recent or len(rows) == 1
        require(foreground == win.hwnd or (allow_pet and foreground and
                device.pet_foreground() == foreground and not _minimized(win.hwnd)),
                _MULTI_WINDOW if len(rows) > 1 else _UNSURE)
    return win


def resolve_window(device, *, browser="", title="", index=0, recent=False):
    return _choose_window(device, _rows(device, browser, lambda: True), title, index, recent)


def _tab_name(node, win):
    # Edge appends a changing memory counter to its accessible tab name.
    # Keep the tab's runtime ID in every comparison, regardless of the label.
    name = node.name
    if win.app == "msedge":
        return re.sub(r" - (?:内存使用量|記憶體使用量|Memory usage|メモリ使用量|메모리 사용량)"
                      r" - \d+(?:[.,]\d+)? [KMG]B$", "", name, flags=re.I)
    return name


def _tab_nodes(root, win):
    """Traverse browser chrome only. ARIA tablists in a document are not browser tabs."""
    if win.app != "firefox" and _minimized(win.hwnd):
        # A minimized Edge keeps its native tabs only in UIA's raw view.
        # Keep the same native-container allowlist and never enter Document.
        root.use_raw_view()
    nodes, seen, strips = [], set(), set()
    remaining = 512

    def walk(parent, depth, strip=None):
        nonlocal remaining
        require(depth < 16, _UNAVAILABLE)
        for node in parent.children():
            remaining -= 1
            require(remaining >= 0, _UNAVAILABLE)
            kind = node.kind
            if kind == 50019 and strip is not None:  # TabItem in a native Tab
                require(node.pid == win.pid and not node.password, _UNAVAILABLE)
                rid = node.runtime_id
                strips.add(strip)
                require(len(strips) == 1, _UNAVAILABLE)
                require(rid not in seen, _UNAVAILABLE)
                seen.add(rid)
                nodes.append((_Tab(rid, strip, _tab_name(node, win), node.selected, node.enabled), node))
            elif kind in (50018, 50021, 50025, 50026, 50033, 50040) and node.pid == win.pid:
                # Tab, ToolBar, Custom, Group, Pane, AppBar. In particular, never
                # enter Document, Hyperlink, Edit, popup Window or web content.
                walk(node, depth + 1, node.runtime_id if kind == 50018 else strip)

    walk(root, 0)
    require(nodes and sum(tab.selected for tab, _ in nodes) == 1, _UNAVAILABLE)
    return nodes


def _tabs(device, win, guard):
    recheck(device, win)
    with automation(win, guard) as root:
        tabs = [tab for tab, _ in _tab_nodes(root, win)]
    recheck(device, win)
    return [_Target(win, tab, i, count=len(tabs)) for i, tab in enumerate(tabs, 1)]


def _choose_tab(device, candidates, args, guard, *, sole_window=False):
    title, index = args.get("title", ""), args.get("index", 0)
    site = args.get("site", "")
    require(not (index and title), _UNSURE)
    matches = []
    for win in candidates:
        _check(guard)
        targets = _tabs(device, win, guard)
        if title:
            found = targets
        elif index:
            found = [item for item in targets if item.position == index]
        elif args.get("recent") and (prior := _recent) and prior.tab:
            found = [item for item in targets if item.tab.selected and
                     (_digest(item.tab.runtime, item.tab.strip) if prior.page else item.tab.key) == prior.tab]
            require(found, _CHANGED)
        elif site:
            found = [item for item in targets if any(alias in _fold(item.tab.title) for alias in _SITES[site])]
            # Prefer the already selected page in the foremost browser.
            if win == candidates[0] and (selected := next((t for t in found if t.tab.selected), None)):
                return selected
        else:
            found = [item for item in targets if item.tab.selected]
        matches.extend(found)
    if title:
        closing = args["action"] == "close_tab"
        by_title = _title_matches(matches, title, lambda item: item.tab.title, closing=closing)
        # A ChatGPT conversation may use its subject as the entire tab name.
        # Only one otherwise unnamed candidate can proceed to URL verification.
        may_check_site = closing and sole_window and len(matches) == 1 and _named_site(title) == "chatgpt"
        matches = by_title or (matches if may_check_site else [])
    require(matches, _NO_TAB)
    require(len(matches) == 1, _MULTI_TAB)
    return matches[0]


def _resolve(device, args, guard):
    _check(guard)
    action = args["action"]
    browser = args.get("browser", "")
    recent = args.get("recent", False)
    prior = _recent if recent else None
    if action == "close_tab" and recent:
        from .browser_launch import _MISSING
        require(prior and prior.tab and time.monotonic() < prior.expires, _MISSING)
    if prior and prior.page:
        require((action != "close_window" or prior.page.new_window) and not any(args.get(k) for k in (
            "index", "window_index", "title", "window_title", "scope")), _CHANGED)
    rows = _rows(device, browser, guard)
    if scope := args.get("scope"):
        foreground = _foreground()
        require(foreground, _UNSURE)
        # Do not renumber windows behind a protected or unreadable target.
        require(all(rows), _UNSAFE)
        rows = [win for win in rows if win.hwnd != foreground
                and (scope != "minimized" or _minimized(win.hwnd))]
        require(len(rows) <= 1 or any(args.get(k) for k in ("title", "index", "window_title", "window_index")),
                _MULTI_WINDOW)
    is_window = action in ("switch_window", "close_window")
    prefix = "" if is_window else "window_"
    title, index = args.get(prefix + "title", ""), args.get(prefix + "index", 0)
    if (not is_window and not (title or index or recent or args.get("index"))
            and (args.get("title") or args.get("site"))):
        candidates = [win for win in rows if win]
        require(candidates, _NO_WINDOW)
    else:
        win = _choose_window(device, rows, title, index, recent,
                             closing=action.startswith("close"), named=bool(browser or args.get("scope")) or is_window)
        candidates = [win]
    if not (prior and prior.page) and (is_window or (
            action == "open_video" and not any(args.get(k) for k in ("title", "index", "site")))):
        return _Target(candidates[0])
    target = _choose_tab(device, candidates, args, guard, sole_window=len(rows) == 1 and not scope)
    target.tab.check()
    if prior and prior.page:
        from .browser_launch import check_page
        with automation(target.win, guard) as root:
            check_page(root, target.win, prior.page)
        return replace(target, page=prior.page)
    if action == "close_tab" and args.get("title"):
        from .browser_launch import _ADDRESS, named_page
        require(not recent, _CHANGED)
        site = _named_site(args["title"])
        target = replace(target, named=True)
        if target.count == 1 or site == "chatgpt":
            # Only the selected tab owns the top-level document. An inactive
            # tab cannot borrow another tab's URL or authorize a focus change.
            require(target.tab.selected, _ADDRESS)
            with automation(target.win, guard) as root:
                nodes = _tab_nodes(root, target.win)
                require(len(nodes) == target.count and nodes[target.position - 1][0] == target.tab, _CHANGED)
                page = named_page(root, target.win, site, warmup=True)
                require(nodes[target.position - 1][1].selected, _CHANGED)
            recheck(device, target.win)
            return replace(target, page=page)
    return target


def _close_button(node, win):
    buttons = []
    for child in node.children():
        if child.kind != 50000 or child.pid != win.pid or child.password or not child.enabled:
            continue
        label = re.sub(r"\s*[(\[]?ctrl\s*\+\s*w[)\]]?$", "", _normal(child.name)).strip()
        if label in _CLOSE_NAMES and child.invokable:
            buttons.append(child)
    require(len(buttons) == 1, _NO_CLOSE)
    return buttons[0]


def _in_strip(node, strip, root_id, pid):
    """A tab dragged to another window can keep its original runtime ID."""
    found = False
    for _ in range(16):
        node = node.parent()
        if node is None or node.pid != pid:
            return False
        rid = node.runtime_id
        if rid == root_id:
            return found
        if node.kind == 50018 and not found:
            # Edge nests the actual Tab container inside another Tab region.
            # The closest container must match, then verify the route to root.
            if rid != strip:
                return False
            found = True
        elif node.kind not in (50018, 50021, 50025, 50026, 50033, 50040):
            return False
    return False


def _apply_tab(device, target, win, guard, *, closing, background=False):
    with automation(win, guard) as root:
        nodes = _tab_nodes(root, win)
        require(0 < target.position <= len(nodes), _CHANGED)
        tab, node = nodes[target.position - 1]
        require(tab == target.tab, _CHANGED)
        tab.check()
        if closing:
            require(len(nodes) == target.count, _CHANGED)
            if target.page and len(nodes) == 1 and (target.page.new_window or target.named):
                from .browser_launch import check_page
                from .browser_batch import _ordinary
                # Never turn a previously multi-tab close into WM_CLOSE.
                # The sole tab must still be selected in its native strip.
                device.idle()
                require(tab.selected and node.selected and _in_strip(node, tab.strip, root.runtime_id, win.pid),
                        _CHANGED)
                check_page(root, win, target.page)
                require(_ordinary(win.hwnd) and [t for t, _ in _tab_nodes(root, win)] == [tab], _CHANGED)
                recheck(device, win)
                _check(guard)
                _post_close(win.hwnd)
                return
            require(len(nodes) > 1, _LAST)
            button = _close_button(node, win)
            recheck(device, win)
        elif background:
            recheck(device, win)
        else:
            require(device.current().token == win.token, _FOREGROUND)
        device.idle()
        require(node.runtime_id == tab.runtime and _tab_name(node, win) == tab.title and node.selected == tab.selected,
                _CHANGED)
        _check(guard)
        if closing:
            # A different tab must still exist immediately before invoking the
            # close control. Never trust a page count captured before consent.
            other, sibling = next((t, n) for t, n in nodes if t != tab)
            root_id = root.runtime_id
            require(sibling.runtime_id == other.runtime and sibling.kind == 50019
                    and _in_strip(sibling, tab.strip, root_id, win.pid), _LAST)
            require(_in_strip(node, tab.strip, root_id, win.pid), _CHANGED)
            parent = button.parent()
            require(parent and parent.runtime_id == tab.runtime, _NO_CLOSE)
            if target.page:
                from .browser_launch import check_page
                check_page(root, win, target.page)
                require(node.selected, _CHANGED)
                recheck(device, win)
            if target.named:
                # Verify the browser still exposes exactly this tab and this
                # close control after reading the document, not a group action.
                latest = _tab_nodes(root, win)
                require(len(latest) == target.count and latest[target.position - 1][0] == tab, _CHANGED)
                current_button = _close_button(latest[target.position - 1][1], win)
                require(current_button.runtime_id == button.runtime_id, _NO_CLOSE)
            _check(guard)
            button.invoke()
            return
        if not tab.selected:
            require(_in_strip(node, tab.strip, root.runtime_id, win.pid), _CHANGED)
            _check(guard)
            node.select()
            for _ in range(20):
                _check(guard)
                if node.selected:
                    break
                time.sleep(.015)
        require(node.selected and node.runtime_id == tab.runtime and _tab_name(node, win) == tab.title, _FOREGROUND)
    active = device._window(win.hwnd) if background else device.current()
    require(_identity(active) == _identity(win) and _safe(active), _CHANGED)
    return active


def target_token(device, args, guard):
    """Bind the exact action and target for confirmation without moving focus."""
    guard = _guarded(guard, _generation, 7)
    args = validate("browser_control", args)
    if args["recent"] and args["action"] == "close_tab":
        from . import app_launch_ref
        if app_launch_ref.matches(args):
            return app_launch_ref.target_token(device, args, guard)
    if args["action"] == "close_all_windows":
        from . import browser_batch
        return browser_batch.target_token(device, args, guard)
    target = _resolve(device, args, guard)
    _check(guard)
    return target.token(args)


def list_tabs(device, browser: str = "", guard=lambda: True) -> str:
    """List open browser windows and their native tabs (falls back to window titles if UIA fails)."""
    rows = [win for win in _rows(device, browser, guard) if win]
    if not rows:
        return "当前没有打开的浏览器窗口。"
    lines = []
    fg = _foreground()
    for w_idx, win in enumerate(rows, 1):
        _check(guard)
        tag = "【前台】" if win.hwnd == fg else ""
        mini = "（最小化）" if _minimized(win.hwnd) else ""
        header = f"{tag}{win.app} 窗口 {w_idx}{mini}："
        try:
            tabs = _tabs(device, win, guard)
            tab_parts = [
                f"{t.position}. {'[当前] ' if t.tab.selected else ''}{_SECRET.sub('[已脱敏]', t.tab.title)}"
                for t in tabs[:25]
            ]
            lines.append(header + "\n  " + "\n  ".join(tab_parts))
        except Exception:
            lines.append(f"{header} {_SECRET.sub('[已脱敏]', win.title)}")
    return "\n".join(lines)


def _verified_tab(device, root, target, guard, *, selected=None):
    """Only the same native tab in the same strip may receive the close."""
    _check(guard)
    win = target.win
    recheck(device, win)
    if target.page:
        from .browser_launch import check_page
        check_page(root, win, target.page)
    nodes = _tab_nodes(root, win)
    require(len(nodes) == target.count and 0 < target.position <= len(nodes), _CHANGED)
    tab, node = nodes[target.position - 1]
    expected = target.tab if selected is None else replace(target.tab, selected=selected)
    require(tab == expected and tab.runtime and tab.strip, _CHANGED)
    tab.check()
    _check(guard)
    return node


def _fallback_close_tab(device, win, guard, *, target=None):
    """Recheck focus and the selected tab inside the last pre-SendInput hook."""
    _check(guard)
    recheck(device, win)
    require(device.focus_window(win.hwnd), _FOREGROUND)
    time.sleep(0.10)
    if target is None:
        # A minimized browser may expose its tabs only after activation.
        # If the second read fails, never send a blind Ctrl+W.
        require(_foreground() == win.hwnd, _FOREGROUND)
        current = device._window(win.hwnd)
        require(_safe(current) and _identity(current) == _identity(win)
                and current.title == win.title, _CHANGED)
        with automation(win, guard) as root:
            nodes = _tab_nodes(root, win)
            pos, tab = next((i, tab) for i, (tab, _) in enumerate(nodes, 1) if tab.selected)
            target = _Target(win, tab, pos, count=len(nodes))

    def verify_foreground():
        _check(guard)
        require(_foreground() == win.hwnd, _FOREGROUND)
        with automation(win, guard) as root:
            _verified_tab(device, root, target, guard, selected=True)
        _check(guard)
        require(_foreground() == win.hwnd, _FOREGROUND)

    verify_foreground()
    device.combo((17, ord("W")), before_send=verify_foreground)


def _close_tab(device, target, guard):
    """Never substitute a tab by position or retry an uncertain close."""
    win, tab = target.win, target.tab
    _check(guard)
    with automation(win, guard) as root:
        node = _verified_tab(device, root, target, guard)
        if target.count == 1:
            require(tab.selected and (not target.page or target.page.new_window), _LAST)
            _verified_tab(device, root, target, guard)
            _post_close(win.hwnd)
            return f"已请求关闭「{tab.title}」（该窗口最后一个标签页）。"

        try:
            button = _close_button(node, win)
        except Refused as exc:
            if str(exc) != _NO_CLOSE:
                raise
        else:
            # Reacquire the button from the revalidated tab, never from an
            # old node that might have been detached from the browser.
            current = _close_button(_verified_tab(device, root, target, guard), win)
            require(current.runtime_id == button.runtime_id, _CHANGED)
            _check(guard)
            current.invoke()
            return f"已请求关闭标签页「{tab.title}」。"

        if not tab.selected:
            _verified_tab(device, root, target, guard).select()
            for _ in range(10):
                _check(guard)
                if node.selected:
                    break
                time.sleep(0.015)
            require(node.selected, _FOREGROUND)
        _verified_tab(device, root, target, guard, selected=True)
    _fallback_close_tab(device, win, guard, target=target)
    return f"已通过快捷键请求关闭标签页「{tab.title}」。"


def control(device, args, guard, expected=""):
    generation = _generation
    guard = _guarded(guard, generation, 14)
    args = validate("browser_control", args)
    action = args["action"]
    browser = args.get("browser", "")

    if action == "list_tabs":
        return list_tabs(device, browser=browser, guard=guard)

    if action == "close_all_windows":
        from . import browser_batch
        return browser_batch.perform(device, args, guard, expected)

    if action == "close_tab" and args.get("recent"):
        from . import app_launch_ref
        if app_launch_ref.matches(args):
            return app_launch_ref.perform(device, args, guard, expected)
        # Only a verified previous tab from this session is eligible. A URL
        # launch or a title keyword alone cannot distinguish pre-existing tabs.
        require(not any(args.get(k) for k in ("index", "title", "window_index", "window_title")), _UNSURE)
        target = _resolve(device, args, guard)
        if expected:
            require(hmac.compare_digest(expected, target.token(args)), _CHANGED)
        msg = _close_tab(device, target, guard)
        _remember(generation)
        return msg

    rows = [win for win in _rows(device, browser, guard) if win]
    if scope := args.get("scope"):
        fg = _foreground()
        rows = [w for w in rows if w.hwnd != fg and (scope != "minimized" or _minimized(w.hwnd))]
    require(rows, _NO_WINDOW)

    # Window-level actions
    if action in ("switch_window", "close_window"):
        w_title = args.get("title") or args.get("window_title") or ""
        w_index = int(args.get("index") or args.get("window_index") or 0)
        if w_title:
            found = _title_matches(rows, w_title, lambda w: w.title, closing=(action == "close_window"))
            require(found, _NO_WINDOW)
            win = found[0]
        elif w_index:
            require(1 <= w_index <= len(rows), _NO_WINDOW)
            win = rows[w_index - 1]
        else:
            fg = _foreground()
            win = next((w for w in rows if w.hwnd == fg), rows[0])
        if action == "close_window":
            _post_close(win.hwnd)
            _remember(generation)
            return f"已请求关闭浏览器窗口「{win.title}」（如有未保存内容请留意保存提示）。"
        device.focus_window(win.hwnd)
        _remember(generation, win)
        return f"已切换到浏览器窗口「{win.title}」。"

    # Tab-level and video actions: narrow candidate windows if window_title/window_index given
    win_title = args.get("window_title") or ""
    win_index = int(args.get("window_index") or 0)
    if win_title:
        candidates = _title_matches(rows, win_title, lambda w: w.title)
        require(candidates, _NO_WINDOW)
    elif win_index:
        require(1 <= win_index <= len(rows), _NO_WINDOW)
        candidates = [rows[win_index - 1]]
    else:
        candidates = rows

    if action == "open_video":
        win = candidates[0]
        if args.get("title") or args.get("index") or args.get("site"):
            target = _choose_tab(device, candidates, args, guard, sole_window=len(rows) == 1)
            win = target.win
            device.focus_window(win.hwnd)
            time.sleep(0.08)
            if not target.tab.selected:
                try:
                    with automation(win, guard) as root:
                        nodes = _tab_nodes(root, win)
                        for t, n in nodes:
                            if t.runtime == target.tab.runtime:
                                n.select()
                                time.sleep(0.08)
                                break
                except Exception:
                    pass
        else:
            device.focus_window(win.hwnd)
            time.sleep(0.08)
        active = device._window(win.hwnd)
        from .browser_video import open_video
        result = open_video(device, active, args["number"], site=args.get("site", ""), guard=guard)
        invalidate_recent()
        return result

    # Collect matching tab across candidate windows
    title = args.get("title") or ""
    index = int(args.get("index") or 0)
    require(not (index and title), _UNSURE)
    all_tabs = []
    uia_read = 0
    for win in candidates:
        _check(guard)
        try:
            tabs = _tabs(device, win, guard)
            uia_read += 1
        except Exception:
            continue
        if index and not title:
            all_tabs.extend(t for t in tabs if t.position == index)
        elif not title and not index:
            all_tabs.extend(t for t in tabs if t.tab.selected)
        else:
            all_tabs.extend(tabs)

    if title:
        matched = _title_matches(all_tabs, title, lambda item: item.tab.title, closing=(action == "close_tab"))
        if len(matched) > 1:
            selected = [m for m in matched if m.tab.selected]
            if len(selected) == 1:
                matched = selected
            else:
                listing = "、".join(f"{m.position}.{m.tab.title}" for m in matched[:6])
                return f"找到多个匹配「{title}」的标签页：{listing}。请指定序号或更具体的标题。"
        require(matched, f"没有找到标题包含「{title}」的浏览器标签页。")
        target = matched[0]
    elif index:
        require(uia_read > 0, _UNAVAILABLE)
        require(all_tabs, _NO_TAB)
        if len(all_tabs) > 1:
            fg = _foreground()
            fg_tabs = [t for t in all_tabs if t.win.hwnd == fg]
            require(len(fg_tabs) == 1, _MULTI_TAB)
            all_tabs = fg_tabs
        target = all_tabs[0]
    else:
        if not all_tabs and action == "close_tab" and uia_read == 0:
            # Fallback ONLY when UIA could not read tabs at all and no specific index/title was asked
            fg = _foreground()
            target_win = next((w for w in candidates if w.hwnd == fg), None)
            require(target_win or len(candidates) == 1, _MULTI_WINDOW)
            target_win = target_win or candidates[0]
            _fallback_close_tab(device, target_win, guard)
            _remember(generation)
            return f"已向浏览器「{target_win.title}」发送关闭标签页快捷键。"
        require(all_tabs, _NO_TAB)
        if len(all_tabs) > 1:
            fg = _foreground()
            fg_tabs = [t for t in all_tabs if t.win.hwnd == fg]
            if len(fg_tabs) == 1:
                all_tabs = fg_tabs
        target = all_tabs[0]

    if action == "close_tab":
        msg = _close_tab(device, target, guard)
        _remember(generation)
        return msg

    # switch_tab
    win = target.win
    device.focus_window(win.hwnd)
    if not target.tab.selected:
        with automation(win, guard) as root:
            nodes = _tab_nodes(root, win)
            for pos, (t, n) in enumerate(nodes, 1):
                if t.runtime == target.tab.runtime or pos == target.position:
                    n.select()
                    break
    _remember(generation, win, target.tab)
    return f"已切换到标签页「{target.tab.title}」。"
