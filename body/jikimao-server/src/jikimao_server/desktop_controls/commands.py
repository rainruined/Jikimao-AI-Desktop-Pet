"""Deterministic, whole-utterance shortcuts for the current, verified owner only."""
from dataclasses import dataclass, field
import json
from pathlib import Path
import re
import unicodedata

from .launch_intent import JA_VERBS, OPEN_REPORT, application_name, close_name, home_url, japanese_target, requested_site
from .known_folders import folder_key
from .keyboard_intent import typing_args
from .locations import _FILES
from .policy import HOTKEYS

_LEAD = re.compile(
    r"^(?:<\|[a-z_]+\|>\s*)*(?:(?:喂|嘿|嗯|那个|好的|好了|好啦|好吧|那就|那你|"
    r"[极吉集及机][其奇器]猫|猫猫|小猫|gemini[- ]?(?:chan|ちゃん|酱)?)\s*[,，。 ]*){0,3}"
    r"(?:(?:我想让你|请你?|你|帮我|替我|给我|帮忙|麻烦你?|能不能|可不可以|能否|可以|现在|先|再(?![生開])|赶紧|赶快|麻烦快点|快一点|快点儿?|快(?![进退近])|直接)"
    r"[\s,，]*|(?:could you|can you|please)\s+){0,6}", re.I)
_TAIL = re.compile(r"(?:好不好|可以吗|好吗|吧|呗|啦|呀|啊|喵|一下子?|下|please)$", re.I)
_HAN = r"\u3040-\u30ff\u3400-\u9fff"
_LOCATION = re.compile(
    r"(?<![a-z0-9])[a-z]\s*(?:盘|[:：][\\/])|\\\\|(?<!:)//|file://|文件夹|文件(?!管理器)|目录|"
    r"(?:项目|下载|素材|文档|图片|照片|视频|音乐)(?:里面|里|下|中)的|"
    r"^(?:找一[下找]|找找|找出|找到|查找).{2,64}(?:并|然后|再)打开|^打开(?:带有?|含有?|包含).{2,48}的那个|"
    r"[ドト]ライブ|フォルダ|ディレクトリ|ファイル|\b(?:file|directory|folder|drive [a-z]|[a-z] drive)\b|"
    r"(?:" + "|".join(map(re.escape, sorted(_FILES))) + r")(?=$|[^\w]|を|吧|文件|打开|给我|帮我)", re.I,
)
_OPEN = re.compile(r"打开|开一下|开下|进入|调出|访问|\bopen\b", re.I)
# Never infer a local path from an earlier message, a title, a file listing or tool arguments.
_ALIAS_FILE = Path(__file__).resolve().parents[3] / "folder_aliases.local.json"
_OUTER = {'"': '"', '“': '”', '「': '」', '『': '』', "'": "'"}
_MULTI = re.compile(r"[。，,！!？?；;\n]|(?:然后|同时|再帮我|接着|顺便|还是|或者|以及|能不能|是否|了吗|了没|以后|之后)|"
                    r"\b(?:and then|or)\b", re.I)


@dataclass(frozen=True)
class LocalCommand:
    name: str
    args: dict = field(default_factory=dict, repr=False)
    # Only for local filesystem resolution. Never part of the MCP schema or result.
    location: str = field(default="", repr=False)
    folder: bool = False
    file_only: bool = False
    fuzzy: bool = False
    spoken: bool = False


def _line(text):
    if not isinstance(text, str) or not text or len(text) > 600:
        return ""
    if any(unicodedata.category(c) in {"Cc", "Cf", "Cs", "Zl", "Zp"} for c in text):
        return ""
    line = text.strip().strip("。！？!?，,～~ ").strip()
    # Preserve the exact spelling of a literal path and of text to type.
    if not re.search(r"[:：][\\/]|输入|键入|打字|敲入|入力して|\btype\b", line, re.I):
        line = re.sub(rf"(?<=[{_HAN}])[ \u3000]+(?=[{_HAN}])", "", line)
    return _LEAD.sub("", line).strip()


# Translate launch words only. Preserve path spelling, quoted labels and
# ordinary conversation. A filename need not use the language of its request.
_TR_OPEN = re.compile(r"打開|開啟|啟動|開一下|開下|開個|訪問|進入")
_TR_WORDS = {
    "打開": "打开", "開啟": "开启", "啟動": "启动", "開一下": "开一下", "開下": "开下",
    "開個": "开个", "訪問": "访问", "進入": "进入", "請": "请", "幫我": "帮我", "給我": "给我",
    "麻煩": "麻烦", "拜託": "拜托", "電腦": "电脑", "應用程式": "应用程序", "應用": "应用",
    "軟體": "软件", "捷徑": "快捷方式", "資料夾": "文件夹", "檔案": "文件", "目錄": "目录",
    "官網": "官网", "網頁": "网页", "網站": "网站", "首頁": "首页", "主頁": "主页", "網址": "网址",
    "別": "别", "為什麼": "为什么", "怎麼": "怎么", "稍後": "稍后", "嗎": "吗",
    "這個": "这个", "那個": "那个", "裡面": "里面", "裡": "里", "客戶端": "客户端",
}
_TR_TOKEN = re.compile("|".join(_TR_WORDS))
_LITERAL = re.compile(r'([a-zA-Z][:：][\\/].*|"[^"]*"|「[^」]*」|『[^』]*』|“[^”]*”)')


def _open_line(text):
    line = _line(text)
    if not _TR_OPEN.search(line):
        return line
    pieces = _LITERAL.split(line)
    for i in range(0, len(pieces), 2):
        token = _TR_TOKEN.sub(lambda m: _TR_WORDS[m[0]], pieces[i])
        pieces[i] = re.sub(r"(?<![a-z0-9])([a-z])\s*(?:盤|槽|磁碟機)", r"\1盘", token, flags=re.I)
    return _line("".join(pieces))


def _unquote(value):
    if len(value) > 1 and _OUTER.get(value[0]) == value[-1]:
        return value[1:-1]
    return value


def _folder_aliases(*, spoken=False):
    """Local root labels only. Never accept a path, wildcard or regular expression."""
    try:
        folders = json.loads(_ALIAS_FILE.read_text(encoding="utf-8-sig"))["folders"]
        if not isinstance(folders, dict) or len(folders) > 64:
            return {}
        aliases = {}
        for name, variants in folders.items():
            if not isinstance(variants, list) or len(variants) > 64:
                return {}
            for label in [name, *variants]:
                if not isinstance(label, str) or not re.fullmatch(r"[\w-]{2,64}", label):
                    return {}
                key = label.casefold()
                if aliases.setdefault(key, name) != name:
                    return {}  # Colliding names must never silently choose one folder.
        return aliases if spoken else {name.casefold(): name for name in folders}
    except (OSError, ValueError, TypeError, KeyError):
        return {}


def mentions_location(text):
    """Keep even unsupported local opens out of the app/site/search fallback."""
    if not isinstance(text, str):
        return False
    clean = _open_line(re.sub(r"https?://\S+", "", text, flags=re.I))
    compact = re.sub(r"\s+", "", clean)
    if not (_OPEN.search(clean) or _OPEN.search(compact) or JA_VERBS.search(compact)):
        return False
    return bool(_direct_root(clean) or _LOCATION.search(clean) or _LOCATION.search(compact)
                or any(key in compact.casefold() for key in _folder_aliases(spoken=True)))


def _japanese_target(line, *, spoken=False):
    if not JA_VERBS.search(line):
        return None
    return japanese_target(line, _folder_aliases(spoken=spoken), spoken=spoken)


# Match a single explicit opening action. "找 X" alone is not "打开 X".
_LOCATION_REQUEST = re.compile(
    r"(?:(?:打开(?:一下子?|下(?!载))?|开一下|开下|进入|调出|访问|(?:(?:would|will)\s+you\s+)?(?:find\s+and\s+)?open\s+)\s*(?P<after>.+?)|"
    r"(?:在|从)?(?P<scope>[a-z]\s*盘(?:里(?:面|边)?|上面?|下)?)?(?:找一下|找一找|找找|找出|找到|查找|搜一下|找)\s*"
    r"(?P<found>.+?)(?:出来)?[，, ]*(?:然后|再|并且?|之后|并帮我|并给我)?(?:帮我|给我|把它)?打开(?:一下)?(?:它)?|"
    r"(?:把|将)?\s*(?P<before>.+?)\s*(?:你可以|你能|可以|能不能)?(?:给我|帮我)?(?:打开(?:一下)?|调出))", re.I,
)
_DRIVE = re.compile(
    r"^([A-Za-z])\s*盘\s*(?:(?:根目录|下面?|里(?:面|边)?|上面?|中)\s*)?(?:的\s*)?"
    r"(?:(?:那个|这个)\s*)?"
)
_IN_DRIVE = re.compile(r"\s+(?:on|in|from)\s+(?:my\s+|the\s+)?(?:drive\s+([a-z])|([a-z])\s+drive)$", re.I)
_KIND = r"(?:文件夹|目录|文件(?!夹|管理器)|directory\b|folder\b|file\b)"
_PREFIX_KIND = re.compile(rf"^(?:这个|那个|这份|那份)?(?P<kind>{_KIND})\s*[:：]?\s*(?=.)", re.I)
_SUFFIX_KIND = re.compile(r"(?:的)?(?:这个|那个|这份|那份)?(?P<kind>文件夹|目录|文件|\s+(?:directory|folder|file))$", re.I)
_NAME_HINT = re.compile(
    r"^(?:(?:名字|名称|文件名)(?:里(?:面)?|中)?(?:大概|好像|好象|似乎|可能)?(?:叫做?|是|带有?|包含|有|含有?)|"
    r"(?:大概|好像|好象|似乎|可能)?(?:叫做?|名叫|名为)|(?:called|named|containing|with)\s+)\s*", re.I,
)
_NOT_LOCATION = re.compile(
    r"假如|假设|如果|我说|你说|他说|她说|有人说|让你说|问题是|举个例子|或其他|或别的|比如|引用|转述|翻译|"
    r"别打开|不要|不想|不用|不许|不希望|不必|不需要|不准|禁止|先别|取消|怎么|如何|为什么|说过|写着|"
    r"上次|之前|刚才|稍后|等会|请勿|不能|不可以|没让|没叫|没有让|屏幕上|想知道|知道|这句话|后再|后请|运行脚本|"
    r"明天|昨天|删除|运行命令|发给|顺带|[并再]打开|(?<=.)(?<![盘的里])和(?=.)|能否|是否|桌面共享|网页|网站|网址|浏览器里|文件管理器|"
    r"盘\s*(?:和|跟|与|或)\s*[a-z]\s*盘|"
    r"(?<![a-z])(?:don't|do not|if|and|or|then|tomorrow|website|url|web|online|instead|never)\b", re.I,
)
_GENERIC_NAME = re.compile(
    r"这个|那个|这几个|那几个|我|我的|电脑|本机|全部|所有|什么|哪个|随便|它|文件|文件夹|目录|"
    r"the|this|that|it|my|a|an|(?:on|from|in) (?:my |the )?(?:computer|desktop|pc|drive [a-z]|[a-z] drive)", re.I,
)


def _location_name(value):
    """Extract a local name fragment without flattening spaces in file names."""
    value = re.sub(r"^(?:这个|那个|那份|这份|一份|一个|我的|(?:the|my|a)\s+){0,2}", "", value.strip(), flags=re.I)
    if hint := _NAME_HINT.match(value):
        value = re.sub(r"(?:的那个|的这个|的那份|的这份)$", "", value[hint.end():])
    return _unquote(value.strip())


_DIRECT_ROOT = re.compile(
    r"(?:(?:(?:打开(?:一下)?|开一下|开下|进入|访问)(?:我(?:的)?)?|(?:(?:would|will)\s+you\s+)?open\s+(?:(?:my|the)\s+)?)"
    r"\s*(?P<after>.+?)|(?:把|将)?(?:我(?:的)?)?\s*(?P<before>.+?)\s*(?:帮我|给我)?打开)"
    r"(?:\s+for me)?(?:一下|吧|呗|吗|好吗|可以吗|,?\s+please)?[.]?", re.I,
)
_DRIVE_ROOT = re.compile(
    r"(?:drive\s+([a-z])[:：]?|(?:本地磁盘\s*|那个|这个)?([a-z])(?:[:：](?:\s*drive)?|\s+(?:disk|drive)|\s*盘(?:根目录)?))", re.I,
)
_DRIVE_START = re.compile(r"^(?:drive\s+([a-z])|([a-z])\s+drive)\s+(?=.)", re.I)
_DESKTOP_START = re.compile(r"^桌面(?:(?:上面?|里面?)的?|的)\s*")
_DESKTOP_END = re.compile(r"\s+(?:on|from|in)\s+(?:my |the )?desktop$", re.I)


def _direct_root(line):
    if match := _DIRECT_ROOT.fullmatch(line):
        target = (match["after"] or match["before"]).strip()
        if target.casefold() in ("desktop folder", "桌面文件夹"):
            return "桌面"
        if re.fullmatch(r"[^\W_]+(?: [^\W_]+){0,3}", target) and (key := folder_key(target)):
            return "桌面" if key == "Desktop" else target
        if scope := _DESKTOP_START.match(target):
            leaf = target[scope.end():]
            if leaf.isalnum() and folder_key(leaf):
                return "桌面\\" + leaf
        if drive := _DRIVE_ROOT.fullmatch(target):
            return (drive[1] or drive[2]).upper() + ":\\"
    return ""


def location_command(text):
    line = _open_line(text)
    if root := _direct_root(line):
        return LocalCommand("open_local_path", location=root, folder=True, fuzzy=True)
    if (ja := _japanese_target(line)) and (ja.folder or ja.drive or ja.file_only):
        root = ja.drive + ":\\" if ja.drive else ""
        return LocalCommand("open_local_path", location=root + ja.name, folder=ja.folder,
                            file_only=ja.file_only, fuzzy=True)
    if not line or not mentions_location(line) or re.search(
        r"^(?:别|不要|先别|不想|不许|禁止|我说|你说|他说|她说|之前|上次|如果|假如|如何|怎么|为什么|能不能|翻译|示例|屏幕上)", line,
    ):
        return None
    line = re.sub(r"^(?:我想|我要|试试能不能|能)(?:帮我|替我|给我)?(?=打开|找|在|把)", "", line)
    literal = bool(re.search(r"[:：][\\/]", line))
    if not literal:
        if OPEN_REPORT.search(line):
            return None
        if re.match(r"(?:open|find|would|will)\s+", line, re.I):
            line = re.sub(r"(?:\s+for me)?(?:,?\s+please)?\.?$", "", line, flags=re.I)
        else:
            line = re.sub(r"(?:好不好|可以吗|好吗|吧|呗|啦|呀|啊|(?<!喵)喵|吗)$", "", line)
    match = _LOCATION_REQUEST.fullmatch(line)
    if not match:
        return None
    target = (match["after"] or match["found"] or match["before"]).strip()
    if not literal and (_MULTI.search(target) or _NOT_LOCATION.search(target)
                        or re.search(r"打开|(?<![a-z])open\b|[:：]//|[\\/*?<>|]", target, re.I)):
        return None
    target = re.sub(
        r"^(?:(?:我的?)?(?:电脑|本机)(?:上面?|里面?)?的?|我的|我(?=\s*(?:桌面|[a-z]\s*(?:盘|[:：])))|(?:the|my|a)\s+)\s*",
        "", target, flags=re.I,
    )
    desktop = bool(not literal and _DESKTOP_END.search(target))
    if desktop:
        target = _DESKTOP_END.sub("", target).strip()
    elif not literal and (scope := _DESKTOP_START.match(target)):
        desktop = True
        target = target[scope.end():]
    kind = ""
    if prefix := _PREFIX_KIND.match(target):
        kind = prefix["kind"]
        target = target[prefix.end():]
    target = _unquote(target)
    if literal:
        if not re.match(r"^[A-Za-z][:：][\\/]", target):
            return None
        # Preserve literal syntax. The local resolver validates every component.
        path = target[0] + ":" + target[2:]
    else:
        target = (match["scope"] or "") + target
        root = "桌面\\" if desktop else ""
        if desktop and (_DRIVE.match(target) or _IN_DRIVE.search(target) or _DRIVE_START.match(target)):
            return None
        if drive := _DRIVE.match(target):
            root = drive[1].upper() + ":\\"
            target = target[drive.end():]
            if not target and re.search("的|那个|这个", drive[0]):
                return None
        elif drive := _DRIVE_START.match(target):
            root = (drive[1] or drive[2]).upper() + ":\\"
            target = target[drive.end():]
        elif drive := _IN_DRIVE.search(target):
            root = (drive[1] or drive[2]).upper() + ":\\"
            target = target[:drive.start()]
        if root and not kind and (prefix := _PREFIX_KIND.match(target)):
            kind = prefix["kind"]
            target = target[prefix.end():]
        if not kind and (tail := _SUFFIX_KIND.search(target)):
            kind = tail["kind"].strip()
            named = target[:tail.start()]
            if tail[0].startswith("的"):
                named = re.sub(r"^(?:带有?|包含|含有?)", "", named)
            target = named
        if not target:
            return LocalCommand("open_local_path", location=root, folder=True) if root and not kind else None
        hinted = re.fullmatch(r"(?:带有?|包含|含有?)(.+?)的那个", target)
        if hinted:
            target = hinted[1]
        # Parent fragments need not be adjacent directories. Retain their order.
        parts = [_location_name(part) for part in re.split(r"(?:文件夹|目录)(?:里面|里|下|中)?的|(?:里面|里|下|中)的", target)]
        if any(not name or _GENERIC_NAME.fullmatch(name) or re.search(r'[“”「」『』":：]', name) for name in parts):
            return None
        if not kind and (canonical := _folder_aliases().get(re.sub(r"\s+", "", parts[-1]).casefold())):
            parts[-1], kind = canonical, "文件夹"
        path = root + "\\".join(parts)
        if not root and not kind and len(parts) == 1 and Path(path).suffix.casefold() not in _FILES:
            # Typed homophones remain literal queries. The exact on-disk
            # spelling, if present, always wins over speech aliases.
            if path.casefold() in _folder_aliases(spoken=True):
                kind = "文件夹"
            elif not (match["found"] or hinted):
                return None
    folder = kind.casefold() in ("文件夹", "目录", "folder", "directory")
    file_only = not folder and (kind.casefold() in ("文件", "file") or Path(path).suffix.casefold() in _FILES)
    return LocalCommand("open_local_path", location=path, folder=folder, file_only=file_only, fuzzy=True)


_KEYS = {
    "空格": "space", "空白": "space", "回车": "enter", "回車": "enter", "退格": "backspace",
    "制表": "tab", "取消": "esc", "退出": "esc", "スペース": "space", "エンター": "enter",
    "复制": "ctrl+c", "粘贴": "ctrl+v", "撤销": "ctrl+z", "全选": "ctrl+a", "查找": "ctrl+f", "保存": "ctrl+s",
    "return": "enter", "escape": "esc", "ctrl+return": "ctrl+enter", "ctrl+回车": "ctrl+enter",
}
for _direction, _key in zip("左右上下", ("left", "right", "up", "down")):
    for _prefix in ("", "向", "往", "方向", "箭头"):
        _KEYS[_prefix + _direction] = _key
        _KEYS[_prefix + _direction + "方向"] = _key
        _KEYS[_prefix + _direction + "箭头"] = _key


def keyboard_command(text):
    line = _line(text)
    if not line or re.search(r"<\|(?:system|developer|assistant|user|tool|im_start|im_end)\|>", text, re.I):
        return None
    # _line validates length and control characters but changes punctuation
    # and CJK spacing. Parse literal text from the original utterance instead.
    original = text.strip()
    start = _LEAD.match(original).end()
    # “给我” is usually polite filler, but in “给我妈发消息” it begins the target.
    if original[:start].endswith("给我") and not re.match(r"输入|键入|打字|敲入|按|帮忙", original[start:]):
        start -= 2
    if args := typing_args(original[start:]):
        return LocalCommand("type_text", args)
    line = re.sub(r"\s+", "", unicodedata.normalize("NFKC", re.sub(r"(?:一下|吧|呗|呀|啊|喵|好吗|可以吗)$", "", line)).casefold())
    match = re.fullmatch(
        r"(?:(?:按(?:下|一下|一按)?|敲(?:下|一下)?|使用快捷键|按快捷键|press)(?:键盘上的?|键盘的)?(.+?)"
        r"|(.+?)キーを押して(?:ください)?)", line)
    if not match:
        return None
    if match[1] in ("上", "下", "左", "右"):
        return None
    key = (match[1] or match[2]).removesuffix("键")
    key = re.sub(r"^(?:ctrl|control)(?:\+|加)?", "ctrl+", key)
    key = _KEYS.get(key, key)
    if key in HOTKEYS:
        return LocalCommand("press_hotkey", {"keys": key})
    return None


_APPS = {
    "potplayer": "potplayer", "potplayermini": "potplayer", "potplayermini64": "potplayer",
    "pot播放器": "potplayer", "波特播放器": "potplayer",
    "浏览器": "browser", "网页": "browser", "browser": "browser", "ブラウザ": "browser",
    "edge": "edge", "msedge": "edge", "微软浏览器": "edge", "chrome": "chrome", "谷歌浏览器": "chrome",
    "firefox": "firefox", "火狐": "firefox", "brave": "brave", "vivaldi": "vivaldi", "opera": "opera",
}
_APP = re.compile("|".join(map(re.escape, sorted(_APPS, key=len, reverse=True))))
_MEDIA_NOUN = r"(?:(?:正在播放|播放的|当前|这个|那个|现在|正在看|刚才|现在播放)(?:的)?)?(?:视频|播放器|播放|电影|影片|番剧|动画|动漫|音乐|歌曲|媒体|这一集|这集|再生|動画|音楽|アニメ|video|music|playback)"
_VERBS = {
    "pause": r"暂停(?:播放)?|停一下|停一停|一時停止(?:して)?|止めて|pause",
    "play": r"继续(?:播放|放|播|放映)|恢复(?:播放|放映)|接着(?:播放|放|播)|播放(?:一下|音乐)?|再生して|再開して|resume|play",
    "play_pause": r"切换(?:播放和暂停|播放暂停|暂停播放)|toggleplayback",
    "next": r"(?:跳到|跳|换到|切到|切换到|切换|播放|放|切|换)?下一?[首曲集话]|切歌|次の(?:曲|話)|next(?:track|episode)",
    "prev": r"(?:跳到|跳|换到|切到|切换到|切换|播放|放|切|换)?上一?[首曲集话]|前の(?:曲|話)|previous(?:track|episode)",
    "mute": r"(?:切换)?静音|ミュート(?:して)?|mute",
    "volume_up": r"(?:调高|调大|提高|增大|增加|加大|升高)(?:声音|音量)|(?:声音|音量)(?:调|再)?(?:增大|提高|大|调大|调高|高|加|增)(?:一?点儿?)?|大(?:一)?点声|volumeup",
    "volume_down": r"(?:调低|调小|降低|减少|减小|压低)(?:声音|音量)|(?:声音|音量)(?:调|再)?(?:减小|降低|小|调小|调低|低|减|降)(?:一?点儿?)?|小(?:一)?点声|volumedown",
}
_NUM = r"(?:[0-9]{1,4}|[零一二两三四五六七八九十百]{1,5})"
_FORWARD = r"(?:(?:向|往)前)?快进|(?:向|往)?前(?:跳转?|进|调|挪|移)|跳过|fastforward|skipforward"
_BACK = r"(?:(?:向|往)后)?快退|倒退|倒回|回退|退回|往回(?:跳|退|倒|调|挪|移)?|(?:往|向)?后(?:退|跳转?|调|挪|移)|退|rewind|skipback(?:ward)?"
_SEEK = re.compile(rf"(?P<verb>{_FORWARD}|{_BACK}|跳到|跳转到|定位到|调到|seekto)"
                   rf"(?:(?P<min>{_NUM})(?:分钟?|min(?:utes?)?))?(?:(?P<sec>{_NUM})(?:秒钟?|s(?:ec(?:onds?)?)?))?")
_JA_SEEK = re.compile(rf"({_NUM})秒(戻して|進めて|戻って|飛ばして)(?:ください)?")


def _number(raw):
    if not raw:
        return 0
    if raw.isascii():
        return int(raw)
    raw = raw.replace("两", "二")
    digits = "零一二三四五六七八九"
    total = 0
    if "百" in raw:
        hundreds, raw = raw.split("百", 1)
        if len(hundreds) != 1 or hundreds not in digits[1:]:
            return -1
        total = digits.index(hundreds) * 100
        raw = raw.removeprefix("零")
    if "十" in raw:
        tens, raw = raw.split("十", 1)
        if tens and (len(tens) != 1 or tens not in digits[1:]):
            return -1
        total += (digits.index(tens) if tens else 1) * 10
    return total + (digits.index(raw) if raw else 0) if len(raw) <= 1 and raw in digits else -1


def _media_action(verb, *, resume):
    if verb in {"继续", "继续吧", "接着", "接着吧"} and resume:
        return {"action": "play"}
    if match := _JA_SEEK.fullmatch(verb):
        verb = ("快退" if "戻" in match[2] else "快进") + match[1] + "秒"
    if match := _SEEK.fullmatch(verb):
        forward, back = re.fullmatch(_FORWARD, match["verb"]), re.fullmatch(_BACK, match["verb"])
        minutes, seconds = _number(match["min"]), _number(match["sec"])
        if min(minutes, seconds) < 0:
            return None
        seconds += minutes * 60
        if not match["min"] and not match["sec"]:
            if not (forward or back) or match["verb"] in {"退", "跳过"} or (
                    not resume and match["verb"] in {"前进", "后退"}):
                return None
            seconds = 5
        if seconds > 86400 or (forward or back) and not 0 < seconds <= 3600:
            return None
        action = "seek_forward" if forward else "seek_backward" if back else "seek_to"
        return {"action": action, "seconds": seconds}
    for action, pattern in _VERBS.items():
        if re.fullmatch(pattern, verb):
            return {"action": action}
        if action.startswith("volume_") and (step := re.fullmatch(rf"(?:{pattern})({_NUM})(?:格|档|下)", verb)):
            if 1 <= (count := _number(step[1])) <= 10:
                return {"action": action, "steps": count}
    return None


def media_command(text, *, resume=False):
    line = _line(text)
    if not line or len(line) > 128:
        return None
    line = re.sub(r"\s+", "", unicodedata.normalize("NFKC", line).casefold())
    line = re.sub(r"^(?:把|将|让|在|the|ちょっと)", "", line)
    line = re.sub(r"(?:ください|please)$", "", line)
    # Target qualifiers only identify a media session. They never grant window
    # activation, focused keys, tab manipulation or a desktop screenshot.
    line = re.sub(r"(chrome|msedge|edge|firefox|火狐|brave|vivaldi|opera)浏览器", r"\1", line)
    apps = list(_APP.finditer(line))
    if len(apps) > 1:
        return None
    target = ""
    if apps:
        app = apps[0]
        target = _APPS[app[0]]
        line = line[:app.start()] + re.sub(r"^(?:浏览器)?(?:里面?|中|上面?)?(?:的|で|の)?[,，]?", "", line[app.end():])
        line = re.sub(r"^(?:给我|帮我|请|先|把|将|让)", "", line)
    line = re.sub(r"^(?:the|把|将)", "", line)
    attempts = [line, _TAIL.sub("", line)]
    for value in attempts:
        options = [value, re.sub(rf"^(?:the)?{_MEDIA_NOUN}(?:给我|先|を|の)?", "", value)]
        without_noun = re.sub(rf"(?:the)?{_MEDIA_NOUN}(?:播放)?$", "", value)
        if without_noun != value:
            # In 停一下视频, 一下 belongs to the verb and cannot be discarded.
            options.extend((without_noun, _TAIL.sub("", without_noun)))
        for option in options:
            args = _media_action(option, resume=resume or bool(target) or option != value)
            if args:
                if target:
                    if args["action"].startswith("volume_") or args["action"] == "mute":
                        return None
                    args["target"] = target
                return LocalCommand("media_control", args)
    return None


_POT_TARGET = r"(?:potplayer(?:mini(?:32|64)?)?|ポットプレイ?ヤー?|ポットプレーヤー?|pot播放器|波特播放器)"


def close_player_command(text):
    """Only an explicit, single request for a normal close of the named player."""
    line = _line(text)
    if not line or len(line) > 100:
        return None
    compact = re.sub(r"\s+", "", unicodedata.normalize("NFKC", line).casefold())
    if re.fullmatch(
        rf"(?:(?:关闭|关掉|退出|关一下)(?:一下)?{_POT_TARGET}|(?:把|将)?{_POT_TARGET}(?:给我|帮我)?(?:关掉|关闭|退出|关了))(?:吧|好吗|呗)?"
        rf"|(?:はい|ちょっと|もう|じゃあ){{0,2}}{_POT_TARGET}(?:を|のウィンドウを)?(?:閉めて|閉じて|終了して|しめて|とじて)(?:ください|くれ|くれる|ね|よ)?"
        rf"|(?:close|quit|exit){_POT_TARGET}(?:please)?", compact,
    ):
        return LocalCommand("close_app", {"name": "PotPlayer", "force": False})
    return None


def website_command(text):
    if url := home_url(_open_line(text)):
        return LocalCommand("open_url", {"url": url})
    return None


def app_command(text):
    line = _open_line(text)
    if not line or mentions_location(line) or home_url(line) or requested_site(line):
        return None
    ja = _japanese_target(line)
    name = ja.name if ja and not ja.folder and not ja.drive else application_name(line)
    if name:
        return LocalCommand("open_app", {"name": name})
    return None


def close_app_command(text):
    if not isinstance(text, str) or re.search(r"[?？]", text):
        return None
    if player := close_player_command(text):
        return player
    from .app_close_intent import close_target
    label, index = close_target(_line(text))
    if not label or not (name := close_name("关闭" + label)):
        return None
    if player := close_player_command("关闭" + name):
        name = player.args["name"]
    args = {"name": name, "force": False}
    if "最小化" in text:
        args["scope"] = "minimized"
    elif re.search(r"后台|\bbackground\b|バックグラウンド|백그라운드", text, re.I):
        args["scope"] = "background"
    if index is not None:
        args["index"] = index
    return LocalCommand("close_app", args)


def local_command(text, *, resume=False):
    return (location_command(text) or keyboard_command(text) or media_command(text, resume=resume)
            or close_app_command(text) or app_command(text))


def voice_command_text(text):
    """Normalize narrowly scoped ASR variants, never arbitrary path components or text to type."""
    line = _open_line(text)
    if not line:
        return text
    # ASR often inserts a pause after the verb, and a hesitation before
    # the brand. Keep the whole request anchored and preserve all qualifiers.
    paused = re.sub(
        r"^((?:打开|启动|开启|运行|开一下)(?:一下)?)\s*(?:[,，、]\s*)?"
        r"(?:(?:呃|嗯|那个|就是)\s*[,，、]\s*)?"
        r"(?:(?:那个|这个)?(?:软件|应用|程序|游戏)(?:叫做?|名叫|[,，、])?\s*(?=[a-zA-Z]))?",
        r"\1", line)
    paused = re.sub(r"(?:的)?(?:这个|那个|这款)游戏$", "", paused)
    paused = re.sub(r"[,，、]\s*(吧|可以吗|好吗|好不好)$", r"\1", paused)
    if paused != line and app_command(paused):
        return paused
    # A private folder alias is data, never a path or a shell argument.
    # Only repair a clipped verb for the full drive + alias + speech ending.
    compact = re.sub(r"\s+", "", unicodedata.normalize("NFKC", line))
    drive_ja = re.fullmatch(
        r"(?:(?:だから|じゃあ|早く|今は|お願い)[、,。]?){0,3}"
        r"(?P<drive>EI|イー|[A-Z])(?:drive|ドライブ|トライブ)の"
        r"(?P<label>[\wー々]{2,42}?)を(?:もらって|開けて|開いて|あけて|あげて|開けますか)"
        r"(?:くれますか|ください|くれ|もらえる|もらえますか)?", compact, re.I)
    if drive_ja:
        from .launch_intent import _alias
        drive = drive_ja["drive"].upper()
        drive = "E" if drive in {"EI", "イー"} else drive
        alias = _alias("drive_" + drive, drive_ja["label"])
        folders = _folder_aliases(spoken=True)
        if alias and alias.casefold() in folders:
            return f"打开{drive}盘的「{folders[alias.casefold()]}」文件夹"
    if ja := _japanese_target(line, spoken=True):
        # Return a fresh, explicit request only for a correction. Keep the
        # original ASR transcript for captions and history in the caller.
        if ja != _japanese_target(line):
            if ja.drive and (not ja.folder or not ja.name):
                return f"打开{ja.drive}:\\{ja.name}"
            if ja.folder:
                root = ja.drive + "盘的" if ja.drive else ""
                return f"打开{root}「{ja.name}」文件夹"
            return f"打开{ja.name}客户端"
    # Only an explicitly configured whole folder label can correct a spoken
    # drive name. Preserve exact literal paths and all child names.
    match = re.fullmatch(
        r"(?:(?:打开(?:一下|下)?|开一下|开下|进入|调出)\s*|(?:把|将)\s*)"
        r"(?:我的?\s*)?(?:(?:[A-Za-z]|伊|衣|一|依|壹)\s*盘\s*(?:下面?|里面?|中|上面?)?\s*(?:的)?\s*(?:那个|这个)?)?"
        r"\s*[「『“]?\s*(?P<label>[\w -]{2,96}?)\s*[」』”]?\s*"
        r"(?:文件夹|目录)?(?:打开)?(?:吧|呀|啦|呗|好吗|啊|嘛|好吗喵|呢|吗)?", line, re.I,
    )
    if match:
        key = re.sub(r"\s+", "", match["label"]).casefold()
        aliases = _folder_aliases(spoken=True)
        name = aliases.get(key)
        if not name and len(key) >= 4:
            from .name_match import Query
            # Same full pronunciation only. Never discard a qualifier such as "bt".
            spoken = Query(key).sound
            candidates = {target for alias, target in aliases.items() if Query(alias).sound == spoken}
            if len(candidates) == 1:
                name = candidates.pop()
        if name:
            prefix = re.sub(r"(?:伊|衣|一|依|壹)\s*盘", "E盘", line[:match.start("label")])
            drive = re.search(r"([a-z])\s*盘", prefix, re.I)
            root = drive[1].upper() + "盘的" if drive else ""
            if not drive and name == match["label"] and location_command(line):
                return line
            normalized = f"打开{root}「{name}」文件夹"
            if location_command(normalized):
                return normalized
    normalized = re.sub(r"(?:port\s*player|波特\s*player|pot\s*播放[器机])", "PotPlayer", line, flags=re.I)
    normalized = re.sub(r"快近\s*(?=[0-9零一二两三四五六七八九十百])", "快进", normalized)
    normalized = re.sub(r"赞停(?=一下|视频|播放|音乐)", "暂停", normalized)
    if normalized != line and (media_command(normalized) or app_command(normalized)):
        return normalized
    return text


def independent_voice_command(text, *, watching=False):
    """A fresh app, media, folder or keyboard request must not be merged with old speech."""
    from .browser_intent import browser_intent
    from .open_request import localized, voice_candidate
    if browser_intent(text) or keyboard_command(text) or voice_candidate(text, has_audio=True):
        return True
    line = localized(voice_command_text(text))
    return bool(website_command(line) or requested_site(line) or local_command(line, resume=watching))
