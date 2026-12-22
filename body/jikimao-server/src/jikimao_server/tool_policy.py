"""The catalog, intent matcher and executor all consume the same capability rules."""
import asyncio
from dataclasses import dataclass
from pathlib import Path
from threading import RLock
from time import monotonic
from typing import Literal
from weakref import WeakSet
import re

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, TypeAdapter

from .desktop_controls.commands import LocalCommand, keyboard_command, media_command
from .desktop_controls.browser_intent import browser_command, browser_intent
from .desktop_controls.keyboard_intent import (
    keyboard_chat_destination, keyboard_clarification, keyboard_destination, keyboard_draft,
)
from .memory_scope import DEFAULT_ROLE, atomic_write, bound_role, write_lock
from .meme_lookup import meme_intent, meme_request


class Permissions(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    research: bool = True
    media: bool = True
    windows: bool = False
    clipboard: bool = False
    keyboard: bool = False
    mouse: bool = False
    vision: bool = False


_FILE = Path(__file__).resolve().parents[2] / "permissions.local.json"
_profiles = TypeAdapter(dict[str, Permissions])
_studio = None
_keyboard_grant = object()
_role_grants = {}
_held_drafts = WeakSet()
_draft_lock = RLock()


def _role_file():
    path = _FILE.parent / "characters" / "permissions.roles.local.json"
    if path.is_symlink() or path.parent.is_symlink() or path.parent.resolve() != _FILE.parent.resolve() / "characters":
        raise PermissionError("Linked permission storage")
    return path


def _read_owner():
    try:
        return Permissions.model_validate_json(_FILE.read_bytes())
    except FileNotFoundError:
        return Permissions()


def _read_profiles(path):
    try:
        return _profiles.validate_json(path.read_bytes())
    except FileNotFoundError:
        return {}


def initialize_permissions(studio):
    """Run once before serving the desktop, before a new role can be created."""
    global _studio
    _studio = studio
    path = _role_file()
    with write_lock(path):
        if path.exists():
            return
        # Even an empty map marks the completed migration. Later characters
        # must never inherit the owner's grants on a subsequent launch.
        existing = set(studio.profiles) - {studio.owner} - set(getattr(studio, "builtin_roles", ()))
        previous = _read(studio.owner)
        rows = {uid: previous for uid in sorted(existing)}
        atomic_write(path, _profiles.dump_json(rows, indent=2).decode())


def _owner():
    return _studio.owner if _studio is not None else DEFAULT_ROLE


def _role():
    from .backend_api import active_role_id
    from .background_settings import role_mismatch
    uid = bound_role() or (_studio.active if _studio is not None else active_role_id())
    if role_mismatch(uid) or (_studio is not None and _studio.active != uid):
        return None  # A previous role's unfinished turn cannot use the new permissions.
    return uid


def _read(uid):
    try:
        if uid == _owner():
            return _read_owner()
        if uid:
            return _read_profiles(_role_file()).get(uid, Permissions())
    except (ValueError, OSError):
        pass
    return Permissions(research=False, media=False)


def permissions():
    return _read(_role())


def _grant(uid):
    if not uid:
        return object()
    return _keyboard_grant if uid == _owner() else _role_grants.setdefault(uid, object())


def keyboard_grant():
    """Revocation invalidates unfinished input even if re-enabled immediately."""
    with _draft_lock:
        return _grant(_role())


def _write(uid, options, *, merge=False):
    global _keyboard_grant

    def updated(current):
        return current.model_copy(update=options.model_dump(exclude_unset=True))

    if uid == _owner():
        saved = updated(_read(uid)) if merge else options
        atomic_write(_FILE, saved.model_dump_json(indent=2))
    else:
        path = _role_file()
        with write_lock(path):
            rows = _read_profiles(path)
            saved = updated(rows.get(uid, Permissions())) if merge else options
            rows[uid] = saved
            atomic_write(path, _profiles.dump_json(rows, indent=2).decode())
    if not saved.keyboard:
        with _draft_lock:
            revoked = _grant(uid)
            if uid == _owner():
                _keyboard_grant = object()
            else:
                _role_grants[uid] = object()
            for draft in _held_drafts:
                if draft.grant is revoked:
                    draft.clear()
    if not saved.windows:
        # Re-enabling controls must not revive a previous tab reference
        # or a selection still being resolved in the desktop worker.
        from .desktop_controls.browser_windows import invalidate_recent
        invalidate_recent()
    return saved


def forget(uid):
    """Revoke in-memory grants only after role_files commits the on-disk change."""
    if not uid or uid == _owner():
        return
    with _draft_lock:
        _role_grants.pop(uid, None)


def tool_routes(context=None):
    router = APIRouter()
    changed = "当前角色已切换，请核对新角色的设置。"
    if context is None:
        # Single-character clients do not have a studio or an activation lock.
        @router.get("/tool-permissions")
        def read() -> Permissions:
            return permissions()

        @router.post("/tool-permissions")
        def write(options: Permissions) -> Permissions:
            uid = _role()
            if not uid or _studio is not None:
                raise HTTPException(409, changed)
            return _write(uid, options)

        return router

    async def panel(role_id, options=None):
        studio = getattr(context, "studio", None)
        char = getattr(context, "character_config", None)
        uid = getattr(char, "conf_uid", "") or _owner()
        if role_id is not None and role_id != uid:
            raise HTTPException(409, changed)
        if studio is not None and (not char or studio.lock.locked() or studio.active != uid
                                   or (options is not None and role_id != uid)):
            raise HTTPException(409, changed)

        try:
            if options is None:
                result = await asyncio.to_thread(_read, uid)
            elif studio is not None:
                async with studio.lock:
                    if studio.active != uid or context.character_config.conf_uid != uid:
                        raise HTTPException(409, changed)
                    result = await asyncio.to_thread(_write, uid, options, merge=True)
            else:
                result = await asyncio.to_thread(_write, uid, options, merge=True)
            if studio is not None and (studio.active != uid or context.character_config.conf_uid != uid):
                raise HTTPException(409, changed)
        except (OSError, ValueError, TimeoutError) as exc:
            raise HTTPException(500, "无法保存工具权限。") from exc
        return {**result.model_dump(), "role_id": uid, "role_name": getattr(char, "character_name", "") or uid}

    @router.get("/tool-permissions")
    async def read_active(role_id: str | None = None):
        return await panel(role_id)

    @router.post("/tool-permissions")
    async def write_active(options: Permissions, role_id: str | None = None):
        return await panel(role_id, options)

    return router


@dataclass(frozen=True)
class Rule:
    group: str
    title: str
    description: str
    pattern: str
    params: dict
    foreground: bool = False


STR = (str, ...)
NUM = (int, ...)
OPTION = (str, "")
BROWSER_ACTION = (Literal[
    "list_tabs", "switch_window", "close_window", "switch_tab", "close_tab", "open_video", "close_all_windows",
], ...)
BUTTON = {"button": (str, "left"), "clicks": (int, 1)}
COORD = {"x": NUM, "y": NUM, "coord_mode": (str, "norm1000")}
RULES = {
    "web_search": Rule("research", "联网查资料", "联网检索公开资料并直接回答（不打开浏览器）。每轮只调用一次，比较多个对象时把它们合在同一个 query 里。只填公开搜索关键词，不要夹带密码、密钥或私人信息。",
        r"(?:联网|上网|网上|帮我|麻烦你|替我|给我|请你?)\s*(?:查|搜|检索|找)|(?:查|搜)(?:询|一下|下|一查|一搜|搜|查|资料)"
        r"|(?:^|[，, ])(?:搜|查)(?!索引|看|阅|过|到)|搜索|网络检索|天气|天気|新闻|ニュース|調べて|検索して|検索お願い"
        r"|\b(?:look up|web search|search (?:for|the web)|weather|news)\b",
        {"query": STR}),
    "read_webpage": Rule("research", "读取网页", "后台只读抓取公开 HTTP(S) 网页正文用于总结或回答问题，不打开浏览器。",
        r"读(?:一?下|读|取|一读|这|\s)|阅读|总结|概括|提取|翻译|讲了|写了|说了|看看|分析|内容是|解读"
        r"|要約|読んで|まとめて|内容を教えて|翻訳して|\b(?:summari[sz]e|read|explain|translate)\b", {"url": STR}),
    "lookup_anime_characters": Rule("research", "查询角色", "按作品名或当前观看作品查角色与外貌特征速查表。遇到新角色可填 character_clue 外貌或称呼线索。",
        r"角色(?!扮演)|人物|男主|女主|主角|配角|认一下|发色|头发|声优|配音|谁配的|[红黄蓝白粉黑紫银金绿橙]毛|[红黄蓝白粉黑紫银金绿橙]发"
        r"|(?:《.{1,64}》|这部番|这集).{0,24}(?:是?谁|有哪些人)|キャラ|キャスト|登場人物|声優|髪の|(?:この子|この人).{0,6}誰"
        r"|\b(?:cast|characters?|voice actors?)\b",
        {"title": STR, "character_clue": OPTION, "force_refresh": (bool, False)}),
    "check_anime_reviews": Rule("research", "查看单集讨论", "查作品或指定集数在 Bangumi 与海外平台的公开评价（只读文本，不点外链）。episode 填集号，未知填 0。",
        r"口碑|影评|番评|评分|评价|评论区|短评|单集讨论|观众反响|(?:大家|网友|海外|观众).{0,25}(?:怎么看|怎么说|反应|讨论|看法)"
        r"|这集.{0,12}(?:反响|讨论|怎么说)|感想|評判|評価|レビュー|海外の反応|\b(?:reviews?|ratings?)\b",
        {"title": STR, "episode": (int, 0), "focus": OPTION}),
    "media_control": Rule("media", "控制媒体播放和音量",
        "控制视频/音乐播放与系统音量：action 可选 play、pause、play_pause、next、prev、seek_forward、seek_backward、seek_to、volume_up、volume_down、mute。"
        "跳转填 seconds，音量步数 steps(1~10)，target 可选 auto/potplayer/browser/chrome/edge/firefox。",
        r"暂停|播放|快进|快退|音量|静音|下一[首集]|上一[首集]|一時停止|再生して|\b(?:pause|resume|mute|volume)\b",
        {"action": STR, "steps": (int, 2), "seconds": (int, 0), "target": OPTION}),
    "list_open_windows": Rule("windows", "查看窗口与标签页", "列出当前可见窗口（含标题、程序名与前台标识）及浏览器已打开的标签页。操作窗口、标签或打字前不确定目标时先调用。",
        r"哪些(?:程序|应用|软件|窗口)|窗口列表|列出.{0,12}(?:程序|窗口|软件)|前台.{0,6}(?:是什么|程序|窗口)|open windows|ウィンドウ一覧", {}),
    "browser_control": Rule("windows", "操作浏览器",
        "管理浏览器窗口与标签页：action 可选 list_tabs（查看标签列表）、switch_window、close_window、switch_tab、close_tab、close_all_windows、open_video（打开B站/YouTube/niconico列表第 number 个视频）。"
        "browser 可选 edge/chrome/firefox；title 填窗口或标签标题关键词（如 ChatGPT/B站）；index 从 1 起；关闭刚才打开的网页或刚启动的应用可传 action='close_tab', recent=true。",
        r"浏览器|标签页|标签|网页|页面|tab|browser|ブラウザー?|タブ",
        {"action": BROWSER_ACTION, "browser": OPTION, "title": OPTION, "index": (int, 0),
         "window_title": OPTION, "window_index": (int, 0), "recent": (bool, False),
         "site": OPTION, "number": (int, 0), "scope": OPTION}),
    "close_app": Rule("windows", "关闭应用", "关闭正在运行的软件或窗口（默认温和关闭，保留未保存提示；仅明确要求强退时传 force=true）。name 可填应用名、窗口标题关键词或「当前窗口」，可选 index(从1起) 与 scope(background/minimized)。",
        r"关掉|关一下|关闭|退出|结束进程|强制结束|强退|閉じて|閉めて|\b(?:close|quit)\b",
        {"name": STR, "force": (bool, False), "index": (int, 0), "scope": OPTION}),
    "read_clipboard": Rule("clipboard", "读取剪贴板", "仅在主人明确要求看剪贴板内容时读取剪贴板文字。",
        r"(?:读|看|总结|翻译|分析|检查|念|解释).{0,14}(?:剪[贴切]板|刚复制)|剪[贴切]板.{0,10}(?:什么|内容|看看)|クリップボード|read (?:my )?clipboard", {}),
    "type_text": Rule("keyboard", "输入文字", "把文字输入到当前前台窗口或指定 window_title 的窗口（支持中/日/英/多行/代码，适用于 QQ、微信、浏览器、记事本、VS Code、终端、Codex、Claude Code、GrokBot 等所有普通窗口）。只有主人明确要求发送时才设 send=true。",
        r"输入|打字|键入|敲入|打上|发消息|回复|入力して|タイプして|\btype\b",
        {"text": STR, "send": (bool, False), "window_title": OPTION, "send_key": (str, "enter"),
         "chat": (bool, False), "recipient": OPTION}),
    "press_hotkey": Rule("keyboard", "使用快捷键", "在当前或指定 window_title 的窗口按下安全快捷键（如 enter/ctrl+enter/esc/tab/space/ctrl+w/ctrl+t/ctrl+l/ctrl+tab/ctrl+a/ctrl+c/ctrl+v/ctrl+z/ctrl+f/ctrl+s/f5 等）。",
        r"按下|按一下|快捷键|按.{0,6}(?:回车|空格|ctrl|esc|enter)|キーを押|press",
        {"keys": STR, "window_title": OPTION}),
    "get_screen_info": Rule("mouse", "获取屏幕尺寸和鼠标位置", "获取主屏分辨率与当前鼠标坐标。",
        r"分辨率|屏幕尺寸|鼠标.{0,4}(?:位置|坐标)|光标位置|画面サイズ|screen resolution", {}),
    "mouse_move": Rule("mouse", "移动鼠标", "将鼠标移动到指定坐标，coord_mode 可选 norm1000 或 pixel。",
        r"移动鼠标|鼠标.{0,5}(?:移动|挪|移到)|move (?:the )?mouse|マウスを移動", COORD),
    "mouse_click": Rule("mouse", "点击坐标", "点击指定坐标，coord_mode 可选 norm1000 或 pixel，button 可选 left/right/middle，clicks 可选 1 或 2。",
        r"点击|点一下|双击|单击|右键|左键|click|クリック", {**COORD, **BUTTON}),
    "mouse_scroll": Rule("mouse", "滚动鼠标", "滚动鼠标滚轮，delta 正数向上、负数向下（-20 到 20），x/y 为 -1 时在当前光标处滚动。",
        r"滚轮|滚动|往[上下]滚|向[上下]滚|[上下]滑|翻页|スクロール|\bscroll\b",
        {"delta": NUM, "x": (int, -1), "y": (int, -1), "coord_mode": (str, "norm1000")}),
    "click_on_screen": Rule("vision", "查看并点击前台内容", "截取前台窗口画面并用视觉定位点击指定元素（如按钮、链接、视频），target 写要点的目标描述。",
        r"点击|点一下|双击|单击|右键|左键|帮我点|click|クリック", {"target": STR, **BUTTON}),
}
RESEARCH = frozenset(k for k, v in RULES.items() if v.group == "research")
DESKTOP = frozenset(RULES) - RESEARCH
_NEGATE = re.compile(r"不要|禁止|别再|不想|不用|不许|没让|不需要|不能|别(?:给我|帮我|再|去)?(?:按|读|关|滚|看|点|查|搜|动|开|输入|暂停)|"
                     r"怎么(?:才能|使用|操作|让你|关闭|打开|按)|如何|功能.{0,10}(?:吗|呢|没|在|支持)|"
                     r"(?:他说|她说|它说|屏幕上说|如果|假如|示例|例子|翻译这句话)|しないで|don't|do not|never\b", re.I)
_URL = re.compile(
    r'https?://(?:(?!を(?:読んで|要約|まとめて|翻訳))[^\s<>「」《》“”"。，、！？）])+', re.I,
)


def urls(text):
    return [url.rstrip(",.)]") for url in _URL.findall(text)]


# Match requests, not mere mentions of a character, review, weather, or news.
_SEARCH_ACTION = re.compile(
    r"(?:帮我|帮忙|请你?|替我|给我|联网|上网|网上|麻烦你?|^)\s*(?:查(?!看|阅|到|过)|搜(?!索(?:框|按钮|栏|引擎|功能))|检索)"
    r"|查一?下|搜一?下|查查|搜搜|查一查|搜一搜|查询|搜索一下|調べて|検索して|検索お願い"
    r"|\b(?:look up|web search|search (?:for|the web))\b", re.I,
)
_REQUEST = re.compile(
    r"(?:帮我|给我|替我|请|麻烦|联网|上网|网上|刷新|找一下|看看|认一下|查查|查下|查询|查一查|查一下|搜|检索)"
    r"|(?:^|[，, ])查(?!看|阅|过|到)|教えて|調べて|検索|お願い|知りたい|見せて|まとめて"
    r"|\b(?:look up|show me|search|find|please)\b", re.I,
)
_QUESTION = re.compile(
    r"[?？]|怎么样|怎样|如何|怎么看|怎么说|有哪些|哪位|是谁|谁配|叫什么|名字是|多少|几分|谁啊|谁呀|讨论什么|说什么|怎么评价|"
    r"どう|誰|どんな|何点|は[？?]?$|\b(?:what|who|how)\b", re.I,
)
_CURRENT = re.compile(
    r"这(?:一?集|一?话|部|个角色|个番|个动画|个动漫|个电影|个作品|个剧|个声优|个[红黄蓝白粉黑紫银金绿橙][发毛]|里)|当前|正在看|刚才那[集部]|"
    r"この(?:回|話|アニメ|映画|キャラ|作品|子)|今(?:回|見て)|\bthis (?:show|anime|episode|character)\b", re.I,
)
_THIS_EPISODE = re.compile(r"这[一]?[集话]|本[集话]|刚才那集|この[話回]|今回|this episode", re.I)
_PRIVATE = re.compile(
    r"[\x00-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2066-\u2069]|[\w.+-]{1,64}@[\w.-]{1,253}\.\w+"
    r"|\b[a-z]:[\\/]|\\\\|file://|(?<!\d)\d{11,}(?!\d)|密码|密钥|验证码|身份证|银行卡|"
    r"聊天记录|私聊|剪[贴切]板|秘密聊天|(?:我的|我们的|说的)秘密|私人对话|我们的(?:聊天|经历)|我的(?:账号|电话|住址|邮箱|隐私)|パスワード|個人情報|"
    r"\b(?:api[-_ ]?key|password|access[-_ ]?token|bearer|authorization)\b", re.I,
)
_RESEARCH_STOP = re.compile(
    r"(?:别|不要|不许|不用|不需要|禁止|无需|不想|没让|不准|不必|停止|取消|(?<!能)不能).{0,12}(?:联网|上网|搜|查|读|分析|总结|翻译)"
    r"|(?:他说|她说|它说|如果|假如|例如|比如|示例|例子|翻译这句话|屏幕上说|网页上写|台词|引用|原文是)"
    r"|(?:怎么|如何|为什么|支持).{0,6}(?:联网|搜索功能|读网页功能)"
    r"|(?:能|能不能|支持|会|可以)(?:联网|上网)?(?:联网|上网|搜索|读网页|查资料|查天气)(?:吗|么|嘛|吧|呢)?[？?。!！ ]*$"
    r"|(?:联网|上网|搜索|读网页|查询).{0,5}功能(?:还|在|能|有|可|支持|怎么|如何|吗|呢|没)"
    r"|(?:我刚看|我在看|我看|看了|读了|我在读|我喜欢|听了|我不看).{0,8}(?:新闻|天气|ニュース)"
    r"|(?:上次|以前|之前|刚才).{0,10}(?:你说|我说|说过|记得|让你查)|(?:你还记得|你记不记得|你记得)"
    r"|(?:你觉得|你认为|你怎么(?:看|评价)|你自己|你个人|我喜欢|我讨厌).{0,24}(?:新闻|天气|评价|声优|角色)"
    r"|(?:我|你|我们)(?:上次|以前|之前|曾经|已经|刚刚|刚才|刚|昨天)?.{0,4}(?:搜过|查过|搜了|查了|搜索了|读过)"
    r"|(?:検索|調べ|読|要約|翻訳).{0,4}(?:しないで|ないで|なくて|しなくて|やめて)|と(?:言った|書いて)"
    r"|(?:しないで|検索機能|検索できる[？?]?$)|\b(?:don't|don’t|do not|never|example|he said|she said)\b", re.I,
)


def _local_query(text):
    """A request to inspect this machine must not become a web search."""
    if not re.search(r"查|读取|获取|检查|看看|列出", text) or re.search(
        r"联网|网上|上网|搜|检索|https?://|怎么|如何|教程|操作方法|步骤|指南|能否|功能", text, re.I,
    ):
        return ""
    if re.search(r"剪[贴切]板|刚复制", text):
        return "read_clipboard"
    if re.search(r"窗口列表|(?:我的|目前|本机|打开的|已打开|所有|当前|可见|有哪些|前台).{0,8}窗口"
                 r"|(?:当前|前台).{0,6}(?:应用|程序)|窗口.{0,5}(?:列表|有哪些|标题)", text):
        return "list_open_windows"
    if re.search(r"(?:屏幕|显示器|本机|电脑).{0,5}(?:尺寸|大小|分辨率)|(?:鼠标|光标).{0,5}(?:坐标|位置)", text):
        return "get_screen_info"
    return ""


def research_blocked(text):
    """Also suppress the browser fallback for declined, quoted or sensitive searches."""
    if not re.search(r"搜|查|检索|联网|上网|天气|新闻|検索|調べ|天気|ニュース|評判|评价|口碑|角色|声优|影评|评分|キャラ|这集|这个角色|このアニメ|この子|https?://"
                     r"|\b(?:search|look up|weather|news|reviews?)\b", text, re.I):
        return False
    clean = _URL.sub(" ", text)
    clean = re.sub(r"不要剧透|别剧透|不用剧透|ネタバレなし", "", " ".join(clean.splitlines()))
    return bool(_RESEARCH_STOP.search(clean) or (_PRIVATE.search(clean) and not _local_query(text)) or
                re.fullmatch(r'\s*["“「『].*["”」』]\s*[。.!！?？]?\s*', clean))


def media_targets(text):
    """A pause request never authorizes play or a state-changing toggle."""
    request = media_command(text)
    return {request.args["action"]} if request else set()


def candidates(text):
    if len(text) > 4600:
        return set()
    if command := keyboard_command(text) or browser_command(text):
        return {command.name}
    if browser_intent(text) or keyboard_clarification(text):
        return set()
    clean = _URL.sub(" ", text)
    if research_blocked(text):
        return set()
    local = _local_query(text)
    if local and not _NEGATE.search(clean.replace("能不能", "")):
        return {local}
    if meme_intent(text):
        return {"web_search"} if meme_request(text) else set()
    names = {key for key, spec in RULES.items() if re.search(spec.pattern, clean, re.I)}
    names.difference_update(("media_control", "press_hotkey", "type_text"))
    if media_command(text):
        return {"media_control"}
    if _NEGATE.search(clean):
        # A request for a spoiler-free review can contain a negative word.
        intent = re.sub(r"能不能|不要剧透|别剧透|不用剧透|如何", "", clean)
        if _SEARCH_ACTION.search(clean):
            intent = re.sub(r"怎么(?:才能|使用|操作|让你|关闭|打开|按)", "", intent)
        if _NEGATE.search(intent):
            return set()
        names &= RESEARCH
    if "read_webpage" in names and urls(text):
        return {"read_webpage"}
    names.discard("read_webpage")
    if "mouse_click" in names:
        coords = re.search(r"\d+\s*[,，、xX ]\s*\d+", clean)
        names.discard("click_on_screen" if coords else "mouse_click")
    if names & RESEARCH:
        ask = _REQUEST.search(clean)
        question = _QUESTION.search(clean)
        topical = re.search(r"《|「|『|动画|番剧|动漫|电影|声优|人物表|角色表|アニメ|映画|(?:第)?\d+\s*[集话話]", clean)
        if not (ask or question or (topical and re.search(r"(?:名单|人物表|角色表|声优|评分|口碑|影评|評判|評価|感想)$", clean))):
            names -= RESEARCH - {"web_search"}
        if not (_SEARCH_ACTION.search(clean) or question or re.search(
                r"(?:天气|天气预报|天気|天気予報|新闻|ニュース|latest news|weather)(?:を教えて|教えて|怎么样)?\s*$", clean, re.I)):
            names.discard("web_search")
        if re.search(r"你(?:自己|个人|觉得|认为|对|的).{0,15}(?:评价|看法|感想)|你的观后感|我(?:的|对).{0,15}评价|君の感想"
                     r"|(?:帮我|请你?|给我)评价|写.{0,8}(?:评价|影评|评论|感想)", clean):
            names.discard("check_anime_reviews")
        if not (ask or topical or _CURRENT.search(clean)):
            names -= RESEARCH - {"web_search"}
        if names & (RESEARCH - {"web_search"}):
            return names & (RESEARCH - {"web_search"})
        if "web_search" in names and _SEARCH_ACTION.search(clean):
            return {"web_search"}
    if names & DESKTOP:
        return names & DESKTOP
    return names


def allowed(name):
    return getattr(permissions(), RULES[name].group)


def enabled_tools():
    """Return every policy-governed tool currently enabled in settings."""
    options = permissions()
    return {name for name, rule in RULES.items() if getattr(options, rule.group)}


def prepare_query(name, args, text, *, current_title="", current_episode=None):
    """Sanitize research arguments (block secrets, fill active watch title/episode)."""
    from .watch_archive import episode_number

    args = args.copy()
    if name == "read_webpage":
        target = str(args.get("url") or "").strip()
        if not re.match(r"^https?://", target, re.I):
            raise ValueError("请提供以 http:// 或 https:// 开头的完整网页地址。")
        args["url"] = target
        return args

    if name == "web_search":
        if meme_intent(text) and (request := meme_request(text)):
            return {"query": request.query, "meme": True, "learn": request.learn}
        query = str(args.get("query") or "").strip()
        if not 1 <= len(query) <= 300 or _PRIVATE.search(query):
            raise ValueError("请提供不含密码、密钥或私人路径的公开搜索关键词。")
        args["query"] = query
        return args

    if name not in {"lookup_anime_characters", "check_anime_reviews"}:
        raise ValueError("未知的查询类型。")

    for field in ("focus", "character_clue"):
        if field in args:
            val = str(args[field] or "").strip()
            args[field] = "" if _PRIVATE.search(val) else val[:120]

    requested = str(args.get("title") or "").strip().strip("《》「」『』")
    active = (current_title or "").strip().strip("《》「」『』")
    if (not requested or _CURRENT.fullmatch(requested)
            or requested in {"这部番", "这部剧", "这部动画", "这部作品", "这部电影", "当前作品"}):
        title = active
    else:
        title = requested
    if not 1 <= len(title) <= 100 or _PRIVATE.search(title) or urls(title):
        raise ValueError("请指定要查询的作品名称。")
    args["title"] = title
    if name == "check_anime_reviews":
        ep = int(args.get("episode") or 0)
        if ep <= 0:
            explicit = episode_number((text or "").replace(title, " "))
            if explicit:
                args["episode"] = explicit
            elif _THIS_EPISODE.search(text or "") and current_episode and title.casefold() == active.casefold():
                args["episode"] = current_episode
    return args


@dataclass(eq=False, repr=False)
class TypingDraft:
    """An owner can supply one missing destination, never amend or send a draft."""
    original: str
    client_uid: str
    history_uid: str
    number: int
    grant: object
    expires: float

    @classmethod
    def from_turn(cls, turn):
        if turn.typing_draft or not keyboard_draft(turn.text):
            return None
        with _draft_lock:
            if turn.keyboard_grant is not keyboard_grant():
                return None
            draft = cls(turn.text, turn.client_uid, turn.history_uid, turn.number, turn.keyboard_grant, monotonic() + 60)
            _held_drafts.add(draft)
            return draft

    def clear(self):
        self.original = ""

    def current(self, client_uid, history_uid, number):
        return (self.grant is keyboard_grant() and self.client_uid == client_uid
                and self.history_uid == history_uid and self.number + 1 == number
                and monotonic() < self.expires and bool(self.original))

    def command(self, destination):
        # Reparse both original owner turns. No generated text or inherited
        # send key, recipient, title or model-supplied field can be carried over.
        target = keyboard_destination(destination)
        if not target or not target.removeprefix("title=").strip():
            return None
        if self.grant is not keyboard_grant() or monotonic() >= self.expires:
            return None
        chat = keyboard_chat_destination(target)
        text = keyboard_draft(self.original)
        parsed = keyboard_command(self.original)
        if (not text or not parsed or parsed.name != "type_text" or parsed.args.get("text") != text
                or parsed.args.keys() - {"text", "chat"}
                or (parsed.args.get("chat") and not chat)):
            return None
        args = {"text": text}
        if chat:
            args["chat"] = True
        if target not in {"current", "chat"}:
            args["window_title"] = target
        return LocalCommand("type_text", args)


def authorize(name, args, owner_text, token, desktop, *, resume=False, typing_draft=None):
    """Permission-based authorization for LLM-dispatched desktop actions."""
    if not allowed(name):
        raise ValueError("该功能已在设置中关闭。")
    allow_force = bool(
        name == "close_app"
        and args.get("force")
        and re.search(r"强制|强退|强行|杀掉|结束进程|force|kill|強制", owner_text or "", re.I)
    )
    return dict(
        expected_token=token or "",
        allow_capture=name == "click_on_screen",
        allow_force=allow_force,
    )
