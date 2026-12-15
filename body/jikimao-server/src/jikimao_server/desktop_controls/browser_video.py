"""Choose an on-screen video in one already selected browser document.

Only UI Automation hyperlinks are eligible. Never follow a URL ourselves:
the URL identifies the video, and the browser invokes its own link once.
"""
from dataclasses import dataclass, field
from math import isfinite
import re
from time import monotonic
from urllib.parse import parse_qsl, urljoin, urlsplit

from .policy import Window, _BROWSERS, require
from .windows_uia import automation


_DOCUMENT = 50030
_HYPERLINK = 50005
_SITES = {
    "bilibili": ("bilibili.com", "www.bilibili.com", "m.bilibili.com", "search.bilibili.com",
                 "space.bilibili.com", "t.bilibili.com"),
    "youtube": ("youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com"),
    "niconico": ("nicovideo.jp", "www.nicovideo.jp", "sp.nicovideo.jp"),
}
_MARKETING = re.compile(
    r"广告|廣告|赞助|贊助|推广|推廣|広告|スポンサー|プロモーション|광고|스폰서|후원|"
    r"(?:^|[^a-z0-9])(?:ad|ads|adslot|advertising|advertisement|sponsored|promoted|"
    r"promotion|commercial|promotedvideo|paidcontent)(?:[^a-z0-9]|$)", re.I,
)
_PROMO_PARAMS = frozenset((
    "ad", "ad_id", "adid", "adurl", "adclick", "gclid", "dclid", "redirect", "redirect_url",
    "next", "url", "continue", "target_url", "sponsored", "promotion_id",
))
_NOT_PAGE = "请先打开哔哩哔哩、YouTube 或 niconico 的视频列表。"
_UNAVAILABLE = "暂时读不到网页中的视频链接。"
_CHANGED = "网页内容已变化，请重新指定视频。"
_FOREGROUND = "请切到要操作的浏览器窗口。"


def _safe_text(value):
    return (isinstance(value, str) and 0 < len(value) <= 4096
            and "\\" not in value and value.isprintable() and not any(c.isspace() for c in value))


def site_of(url: str) -> str:
    """Identify an HTTPS document by exact authority, never by its title or query."""
    if not _safe_text(url):
        return ""
    try:
        parsed = urlsplit(url)
    except ValueError:
        return ""
    if parsed.scheme != "https" or not parsed.netloc.isascii():
        return ""
    host = parsed.netloc.lower().removesuffix(":443")
    return next((key for key, hosts in _SITES.items() if host in hosts), "")


def _video_key(page, link):
    """Discard tracking parameters for identity only. Never open a derived URL."""
    if not _safe_text(link) or link.startswith("///"):
        return None
    try:
        absolute = urljoin(page, link) if link.startswith("/") else link
        site = site_of(absolute)
        if not site or site != site_of(page):
            return None
        parts = urlsplit(absolute)
        params = parse_qsl(parts.query, keep_blank_values=True, max_num_fields=64)
    except ValueError:
        return None
    if any(name.casefold() in _PROMO_PARAMS for name, _ in params):
        return None
    path = parts.path.removesuffix("/")
    if site == "youtube":
        if path == "/watch":
            ids = [value for key, value in params if key == "v"]
            if len(ids) == 1 and re.fullmatch(r"[a-zA-Z0-9_-]{11}", ids[0]):
                return site, ids[0]
        match = re.fullmatch(r"/(?:shorts|live)/([a-zA-Z0-9_-]{11})", path)
    elif site == "bilibili":
        if parts.hostname not in ("bilibili.com", "www.bilibili.com", "m.bilibili.com"):
            return None
        match = re.fullmatch(r"/(?:video/(BV[a-zA-Z0-9]{10}|av[1-9][0-9]{0,17})|bangumi/play/(ep[1-9][0-9]{0,17}))", path)
        if match:
            return site, match[1] or match[2]
    else:
        match = re.fullmatch(r"/watch/((?:sm|nm|so)[1-9][0-9]{0,15})", path)
    return (site, match[1]) if match else None


def _clip(rect, bounds):
    if not rect or len(rect) != 4 or not all(isfinite(v) for v in rect):
        return None
    x, y = max(rect[0], bounds[0]), max(rect[1], bounds[1])
    right, bottom = min(rect[2], bounds[2]), min(rect[3], bounds[3])
    return (x, y, right, bottom) if right - x >= 8 and bottom - y >= 8 else None


def _identity(node):
    identity = node.pid, node.runtime_id
    require(identity[0] > 0 and identity[1], _UNAVAILABLE)
    return identity


def _visible(node, bounds):
    if node.offscreen or not node.enabled or node.password:
        return None
    return _clip(node.rect, bounds)


def _ancestor_status(link, document, cache):
    """Check only this link's ancestry. Embedded documents and ad cards don't count."""
    path = []
    parent = link.parent()
    for _ in range(48):
        if parent is None:
            return "unrelated"
        identity = _identity(parent)
        if identity == document:
            result = "ok"
            break
        if identity in cache:
            result = cache[identity]
            break
        if parent.kind == _DOCUMENT or parent.password or parent.offscreen or not parent.enabled:
            return "unrelated"
        path.append(identity)
        if _MARKETING.search(parent.class_name) or _MARKETING.search(parent.automation_id):
            result = "ad"
            break
        parent = parent.parent()
    else:
        return "unrelated"
    for identity in path:
        cache[identity] = result
    return result


@dataclass(frozen=True)
class _Choice:
    video: tuple = field(repr=False)
    href: str = field(repr=False)
    identity: tuple
    rect: tuple
    element: object = field(compare=False, repr=False)


def _ordered(cards):
    """Use a fixed top for each row, avoiding transitive drift on staggered grids."""
    # A repeated title below a thumbnail must not start a new visual row.
    first_link = {}
    for card in sorted(cards, key=lambda c: (c.rect[1], c.rect[0])):
        first_link.setdefault(card.video, card)
    pending = list(first_link.values())
    ordered = []
    while pending:
        first = pending[0].rect
        edge = first[1] + min(24, max(6, (first[3] - first[1]) * .15))
        stop = next((i for i, c in enumerate(pending) if c.rect[1] > edge), len(pending))
        ordered.extend(sorted(pending[:stop], key=lambda c: (c.rect[0], c.rect[1])))
        pending = pending[stop:]
    return ordered


def _document(root, win):
    documents = root.find_all(_DOCUMENT, limit=32, visible=True)
    visible = [(doc, area) for doc in documents if (area := _visible(doc, win.rect))]
    # A full page can contain iframe documents, but never choose between
    # independent documents (e.g. split view) on the basis of area alone.
    outer, window_id = [], _identity(root)
    for doc, area in visible:
        parent = doc.parent()
        for _ in range(32):
            if parent is None:
                break
            if _identity(parent) == window_id:
                outer.append((doc, area))
                break
            if parent.kind == _DOCUMENT:
                break
            parent = parent.parent()
    require(len(outer) == 1, _UNAVAILABLE)
    return outer[0]


def _snapshot(root, win, site, check):
    doc, area = _document(root, win)
    doc_id = _identity(doc)
    url = doc.value
    found = site_of(url)
    require(found, _NOT_PAGE)
    require(not site or site == found, "当前网页与指定的网站不符。")
    # Skip history and account views before enumerating their links.
    path = urlsplit(url).path
    require(not re.search(r"/(?:history|account|signin|login|settings)(?:/|$)", path, re.I), _NOT_PAGE)
    cache, choices, adverts = {}, [], set()
    for link in doc.find_all(_HYPERLINK, limit=1024, visible=True):
        check()
        box = _visible(link, area)
        if not box or not link.invokable:
            continue
        href = link.value
        key = _video_key(url, href)
        if not key:
            continue
        status = _ancestor_status(link, doc_id, cache)
        if status == "unrelated":
            continue
        if status == "ad" or any(_MARKETING.search(label) for label in
                                  (link.class_name, link.automation_id, link.name)):
            adverts.add(key)
            continue
        choices.append(_Choice(key, href, _identity(link), box, link))
    require(doc.value == url and _identity(doc) == doc_id, _CHANGED)
    ranked = _ordered(c for c in choices if c.video not in adverts)
    require(len({c.rect for c in ranked}) == len(ranked), _UNAVAILABLE)
    return (doc_id, url, area), ranked


def open_video(device, win: Window, number: int, *, site: str = "", guard) -> str:
    """Synchronous. Call only for an explicit, authorized one-based video request."""
    require(type(number) is int and 1 <= number <= 50, "请指定从 1 开始的视频序号。")
    require(isinstance(site, str) and (not site or site in _SITES), _NOT_PAGE)
    require(win.allowed() and win.app in _BROWSERS, _FOREGROUND)
    expected = "mozillawindowclass" if win.app == "firefox" else "chrome_widgetwin_1"
    require(win.kind.casefold() == expected, _FOREGROUND)
    deadline = monotonic() + 6

    def check():
        require(guard() is not False, "会话或权限已变化，已停止本次操作。")
        require(monotonic() < deadline, _UNAVAILABLE)

    def foreground():
        check()
        require(device.current().token == win.token, _FOREGROUND)
        device.idle()
        check()

    foreground()
    with automation(win, check) as root:
        page, videos = _snapshot(root, win, site, check)
        require(videos, "当前可见区域没有可确认的视频链接。")
        require(number <= len(videos), f"当前可见区域只有 {len(videos)} 个视频，无法打开第 {number} 个。")
        foreground()
        current_page, latest = _snapshot(root, win, site, check)
        require(page == current_page and videos[:number] == latest[:number], _CHANGED)
        chosen = latest[number - 1]
        node = chosen.element
        left, top, right, bottom = chosen.rect
        require(device.visible(win, ((left + right) // 2, (top + bottom) // 2)), _CHANGED)
        foreground()
        # A virtualized result card may be reused during the Win32 checks.
        require(_visible(node, page[2]) == chosen.rect and node.invokable
                and _identity(node) == chosen.identity and node.value == chosen.href, _CHANGED)
        check()
        node.invoke()
    return f"已请求打开当前网页的第 {number} 个视频。"
