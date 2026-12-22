"""Session-local, owner-initiated launches. Only local configuration can supply paths."""

from dataclasses import dataclass
import json
import os
from pathlib import Path, PureWindowsPath
import re
import stat
import subprocess
import threading
import time
import unicodedata
from urllib.parse import quote, urlsplit, urlunsplit

import idna
from filelock import Timeout

from .memory_scope import memory_dir, atomic_write, write_lock


class ActionFailure(str):
    """No action was dispatched."""


class AppNotFound(ActionFailure):
    """No registered application matched. A plain open request can name a folder."""


class ActionPending(str):
    """A new, explicit owner reply is required."""


_DEFAULT_DOMAINS = (
    "bilibili.com", "b23.tv", "youtube.com", "youtu.be", "github.com", "google.com",
    "bgm.tv", "bangumi.tv", "bing.com", "baidu.com", "zhihu.com", "moegirl.org.cn",
    "x.com", "twitter.com", "chatgpt.com", "claude.ai", "netflix.com",
    "gemini.google.com", "chat.deepseek.com", "deepseek.com", "douban.com", "weibo.com",
)
_QUICK_URLS = {
    "chatgpt": "https://chatgpt.com/", "gpt": "https://chatgpt.com/",
    "claude": "https://claude.ai/", "deepseek": "https://chat.deepseek.com/",
    "gemini": "https://gemini.google.com/",
    "bilibili": "https://www.bilibili.com/", "b站": "https://www.bilibili.com/", "哔哩哔哩": "https://www.bilibili.com/",
    "youtube": "https://www.youtube.com/", "油管": "https://www.youtube.com/",
    "github": "https://github.com/", "google": "https://www.google.com/", "谷歌": "https://www.google.com/",
    "bangumi": "https://bgm.tv/", "bgm": "https://bgm.tv/", "番剧": "https://bgm.tv/",
    "baidu": "https://www.baidu.com/", "百度": "https://www.baidu.com/",
    "zhihu": "https://www.zhihu.com/", "知乎": "https://www.zhihu.com/",
    "x": "https://x.com/", "twitter": "https://x.com/",
    "bing": "https://www.bing.com/", "必应": "https://www.bing.com/",
    "moegirl": "https://zh.moegirl.org.cn/", "萌娘": "https://zh.moegirl.org.cn/", "萌娘百科": "https://zh.moegirl.org.cn/",
    "netflix": "https://www.netflix.com/", "douban": "https://www.douban.com/", "豆瓣": "https://www.douban.com/",
    "weibo": "https://weibo.com/", "微博": "https://weibo.com/",
}
_SITES = {
    "google": "https://www.google.com/search?q={q}",
    "bilibili": "https://search.bilibili.com/all?keyword={q}",
    "youtube": "https://www.youtube.com/results?search_query={q}",
    "github": "https://github.com/search?q={q}",
    "bangumi": "https://bgm.tv/subject_search/{q}?cat=all",
    "x": "https://x.com/search?q={q}",
    "zhihu": "https://www.zhihu.com/search?type=content&q={q}",
    "moegirl": "https://zh.moegirl.org.cn/index.php?search={q}",
    "bing": "https://www.bing.com/search?q={q}",
    "scholar": "https://scholar.google.com/scholar?q={q}",
}
_ALIASES = {
    "谷歌": "google", "b站": "bilibili", "哔哩哔哩": "bilibili", "油管": "youtube",
    "番剧": "bangumi", "twitter": "x", "知乎": "zhihu", "萌娘": "moegirl",
    "必应": "bing", "学术": "scholar",
}
_APPS = {
    "计算器": "calc.exe", "calc": "calc.exe", "记事本": "notepad.exe", "notepad": "notepad.exe",
    "edge": "msedge.exe", "chrome": "chrome.exe", "vscode": "Code.exe", "火狐": "firefox.exe",
    "画图": "mspaint.exe", "截图工具": "SnippingTool.exe",
}
_APP_GROUPS = (
    ("计算器", "calc", "calculator", "電卓", "計算機"), ("记事本", "notepad", "メモ帳"),
    ("画图", "paint", "mspaint", "ペイント"), ("截图工具", "截图", "snippingtool"),
    ("微信", "wechat", "weixin", "ウィーチャット"), ("qq", "腾讯qq", "キューキュー", "キュウキュウ"),
    ("网易云音乐", "网易云", "cloudmusic"), ("steam", "スチーム"),
    ("qq音乐", "qqmusic"), ("哔哩哔哩", "b站", "bilibili"), ("钉钉", "dingtalk"),
    ("飞书", "feishu", "lark"), ("剪映", "capcut", "jianyingpro"), ("ps", "photoshop", "adobephotoshop"),
    ("浏览器", "browser", "ブラウザ", "edge", "msedge", "microsoftedge"), ("谷歌浏览器", "chrome", "googlechrome"),
    ("vscode", "visualstudiocode"), ("obs", "obsstudio", "obs64"), ("电报", "telegram"),
    ("potplayer", "potplayermini64", "potplayermini", "potplayermini32", "pot播放器",
     "波特播放器", "ポットプレイヤー", "ポットプレーヤー"),
    ("word", "winword", "microsoftword"), ("ppt", "powerpoint", "powerpnt", "microsoftpowerpoint"),
    ("excel", "microsoftexcel"), ("火狐", "火狐浏览器", "firefox", "mozillafirefox"),
    ("vlc", "vlcmediaplayer"), ("腾讯会议", "wemeet", "wemeetapp"),
)
_APP_NAMES = {key: group for group in _APP_GROUPS for key in group}
_BLOCKED = frozenset("""
    cmd command powershell powershellise pwsh wt terminal windowsterminal bash gitbash wsl sh zsh
    conhost explorer reg regedit regedt32 diskpart format shutdown bcdedit rundll32 mshta wscript
    cscript msiexec control rundll regsvr32 mmc schtasks python pythonw py node ruby java javaw
    wslhost bash ubuntu gitbash windowspowershell windowsterminalpreview tsdiscon change logoff
    net net1 netsh runas takeown taskkill certutil diskmgmt devmgmt attrib mountvol managebde
    终端 命令提示符 注册表编辑器 windowspowershellise powershellcore powershellpreview powershell7
    uninstall regsvr python3 pythonlauncher javaws wmic iexpress winrm cleanmgr
""".split())
_SKIP = re.compile(r"unins|卸载|安装程序|repair|修复|updat|setup|installer|powershell|命令提示符", re.I)
_LOCAL_CONFIG = Path(__file__).resolve().parents[2] / "tools_config.local.json"
_ACK = (
    r"嗯|好[的嘞]|[好行对是][啊呀吧啦哇嘛]?|对的|是的|没错|没问题|当然(?:可以)?|"
    r"可以(?:的|啊|呀|啦|了)?|我?(?:同意|确认|允许)|(?:就是|就|是)这个|就是它|就它|"
    r"yes|yeah|yep|yup|ok(?:ay)?|all ?right|sure|of course|absolutely|that['’]s (?:it|right|the one)|"
    r"はい|うん|そう(?:だよ|です)?|それ(?:でいい|だよ|です)|いい(?:よ|です(?:よ)?)|お願い(?:します)?|確認|"
    r"네|예|응|그래|좋아(?:요)?|맞아(?:요)?|확인"
)
_OPEN_IT = (
    r"(?:那就|那|就)?你?(?:直接|赶紧|赶快|快点?|现在)?(?:帮我|给我|麻烦你)?"
    r"(?:打开|开)(?:一下)?(?:它|这个|那个|这个网站|那个网站)?(?:就行|就可以|就好)?[呀吧啊啦了嘛呗哇]?|"
    r"(?:please )?(?:go ahead(?: and (?:open it|do it))?|(?:you (?:can|may) )?(?:open "
    r"(?:it|that|that one|the (?:site|page|website|link))|do it)|you (?:can|may)|go for it)(?: please)?|please|"
    r"(?:じゃあ|じゃ|早く|いいから)?(?:それを?)?(?:開いて|開けて|ひらいて)(?:ね|よ|ください|くれ|ほしい|いいよ)?|"
    r"(?:그럼 ?)?(?:그거 ?)?열어(?: ?(?:줘|주세요))?"
)
_YES = re.compile(rf"(?:(?:{_ACK}) *){{1,4}}(?:{_OPEN_IT})?|(?:{_OPEN_IT})|yes you pass")
_NO = re.compile(
    r"取消(?:操作)?|(?:先|还是)?(?:算了|不用|不要|不行|不可以|别开|别打开|不用开|不用打开|别|不)(?:了|吧|啦)?|"
    r"no(?:pe| thanks| thank you)?|cancel(?: it)?|never mind|nevermind|don['’]t(?: open it)?|"
    r"キャンセル|いいえ|やめ(?:て|といて|よう)|開かないで|やっぱりやめて|"
    r"취소(?:해 ?(?:줘|주세요))?|아니(?:요|오)?|열지 ?(?:마|마세요)"
)


def _spoken_reply(text):
    """Normalize only pauses. A question, quote or extra clause is not consent."""
    if not isinstance(text, str) or len(text) > 96 or not text.isprintable():
        return ""
    line = unicodedata.normalize("NFKC", text).casefold()
    line = re.sub(r"[ ,、。.!~…]+", " ", line).strip()
    return re.sub(r"(?<=[^\x00-\x7f]) (?=[^\x00-\x7f])", "", line)


def is_confirmation(user_text: str) -> bool:
    return bool(_YES.fullmatch(_spoken_reply(user_text)))


def is_cancellation(user_text: str) -> bool:
    """Only a standalone refusal can cancel a pending site without a model."""
    return bool(_NO.fullmatch(_spoken_reply(user_text)))


def _config():
    config = {"trusted_domains": _DEFAULT_DOMAINS, "apps": _APPS.copy(),
              "search_sites": _SITES.copy(), "search_aliases": _ALIASES.copy()}
    installed = os.getenv("JIKIMAO_TOOLS_CONFIG")
    for path in ([Path(installed)] if installed else []) + [_LOCAL_CONFIG]:
        try:
            raw = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            continue
        if not isinstance(raw, dict):
            continue
        domains = raw.get("trusted_domains")
        if isinstance(domains, list):
            config["trusted_domains"] = [d.lower().strip(". ") for d in domains if isinstance(d, str) and d]
        for section in ("apps", "search_sites", "search_aliases"):
            if isinstance(raw.get(section), dict):
                config[section].update({k.casefold(): v for k, v in raw[section].items() if isinstance(v, str)})
    return config


def _url(raw: str):
    """Validate & rebuild the authority before letting the Windows handler parse it."""
    if not isinstance(raw, str) or len(raw) > 2000 or re.search(r'[\s\x00-\x1f\x7f\\"<>]', raw):
        raise ValueError
    u = urlsplit(raw)
    if u.scheme not in ("https", "http") or not u.hostname or u.username is not None:
        raise ValueError
    if u.netloc.endswith(":") or u.port == 0 or "%" in u.netloc or "[" in u.netloc:
        raise ValueError
    host = idna.encode(u.hostname, uts46=True, std3_rules=True).decode("ascii").removesuffix(".")
    authority = host if u.port is None else f"{host}:{u.port}"
    standard = u.port is None or u.port == (443 if u.scheme == "https" else 80)
    return urlunsplit(u._replace(netloc=authority)), host, authority, standard


def _requested_url(user_text, target, host):
    """One exact HTTPS destination in a direct request, never a URL suggested by the model."""
    if not isinstance(user_text, str) or len(user_text) > 2200 or not user_text.isprintable():
        return False
    parsed = urlsplit(target)
    if (parsed.scheme != "https" or parsed.port not in (None, 443)
            or not re.fullmatch(r"(?:[a-z0-9-]+\.)+[a-z]{2,63}", host) or "xn--" in host
            or host.endswith((".localhost", ".local", ".lan", ".internal", ".corp", ".home", ".onion",
                              ".test", ".example", ".invalid", ".arpa"))):
        return False
    # The domain is case-insensitive. Every path, query and fragment must match
    # literally, including case. A missing root slash is equivalent to "/".
    path = r"/?" if parsed.path in ("", "/") else re.escape(parsed.path)
    tail = re.escape(urlunsplit(("", "", "", parsed.query, parsed.fragment)))
    site = rf"(?i:(?:https://)?{re.escape(host)}(?::443)?){path}{tail}"
    prefix = (r"(?:(?:请|麻烦)?(?:帮我|给我)?(?:打开|打開|访问|訪問|开一下)(?:一下)?(?:网站|网页)?"
              r"|(?i:(?:please )?(?:open|visit|go to) ))")
    suffix = r"(?:を?開いて(?:ください)?|(?:을|를)? ?열어 ?(?:줘|주세요))"
    return bool(re.fullmatch(rf"(?:{prefix} *{site}|{site} *{suffix})[。！]?", user_text.strip()))


def _key(name):
    return re.sub(r"[\s._()（）·-]", "", unicodedata.normalize("NFKC", name).casefold().removesuffix(".exe"))


def _shortcut(path, *, exe_only=False, required_args=""):
    """Read only the target. In exe_only mode discard all launcher arguments."""
    import pythoncom
    from win32com.shell import shell

    pythoncom.CoInitialize()
    try:
        link = pythoncom.CoCreateInstance(shell.CLSID_ShellLink, None, pythoncom.CLSCTX_INPROC_SERVER,
                                         shell.IID_IShellLink)
        link.QueryInterface(pythoncom.IID_IPersistFile).Load(str(path))
        if exe_only or (link.GetArguments() or "") == required_args:
            return os.path.expandvars(link.GetPath(shell.SLGP_RAWPATH)[0])
    finally:
        pythoncom.CoUninitialize()


def _local_path(raw):
    return bool(isinstance(raw, str) and re.fullmatch(r'[A-Za-z]:[\\/][^:?"*<>|\x00-\x1f]+', raw))


def _executable(raw):
    if not _local_path(raw):
        return None
    try:
        if raw.lower().endswith(".lnk"):
            raw = _shortcut(raw)
        if not _local_path(raw) or not raw.lower().endswith(".exe"):
            return None
        resolved = Path(raw).resolve(strict=True)
        if not _local_path(str(resolved)) or not resolved.is_file() or resolved.suffix.lower() != ".exe":
            return None
        basename = PureWindowsPath(resolved).name
        if _key(basename) in _BLOCKED or _SKIP.search(basename):
            return None
        return str(resolved)
    except Exception:
        # Missing file, inaccessible registry location or broken COM shortcut.
        return None


class _AmbiguousApp(Exception):
    """Different verified executables have the same complete launch name."""


def _unique(targets):
    selected = None
    for path in targets:
        if not path:
            continue
        if selected and PureWindowsPath(path) != PureWindowsPath(selected):
            raise _AmbiguousApp()
        selected = path
    return selected


def _registry_apps(keys, *, icons=False):
    """Inspect both Windows views. Never read or run uninstall commands."""
    import winreg

    section = "Uninstall" if icons else "App Paths"
    path = r"SOFTWARE\Microsoft\Windows\CurrentVersion" + "\\" + section
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
            access = winreg.KEY_READ | view
            try:
                with winreg.OpenKey(hive, path, 0, access) as root:
                    for index in range(winreg.QueryInfoKey(root)[0]):
                        try:
                            key = winreg.EnumKey(root, index)
                            if not icons and (not key.casefold().endswith(".exe") or _key(key) not in keys):
                                continue
                            with winreg.OpenKey(root, key, 0, access) as item:
                                if icons:
                                    label = winreg.QueryValueEx(item, "DisplayName")[0]
                                    if not isinstance(label, str) or _key(label) not in keys or _SKIP.search(label):
                                        continue
                                value, kind = winreg.QueryValueEx(item, "DisplayIcon" if icons else None)
                                if kind not in (winreg.REG_SZ, winreg.REG_EXPAND_SZ) or not isinstance(value, str):
                                    continue
                                if icons:
                                    value = re.sub(r",\s*-?\d+\s*$", "", value)
                                target = _executable(os.path.expandvars(value.strip().strip('"')))
                                # An icon may be supplied by a helper, not the app.
                                if target and (not icons or _key(PureWindowsPath(target).name) in keys):
                                    yield target
                        except OSError:
                            continue
            except OSError:
                continue


def _launcher_roots():
    for var in ("PROGRAMDATA", "APPDATA", "USERPROFILE", "PUBLIC"):
        base = os.getenv(var, "")
        if not _local_path(base):
            continue
        menu = var in ("PROGRAMDATA", "APPDATA")
        yield Path(base) / ("Microsoft/Windows/Start Menu/Programs" if menu else "Desktop"), menu


def _link_apps(keys):
    """Only program shortcuts. Desktop lookup is one level deep, never a drive search."""
    for root, menu in _launcher_roots():
        try:
            if root.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                continue
            for folder, dirs, files in os.walk(root, followlinks=False):
                if not menu:
                    dirs.clear()
                else:
                    # A junction in the Start Menu must not expand the search.
                    dirs[:] = [d for d in dirs if not (Path(folder) / d).lstat().st_file_attributes
                               & stat.FILE_ATTRIBUTE_REPARSE_POINT]
                for name in files:
                    if not name.lower().endswith(".lnk") or _key(name[:-4]) not in keys or _SKIP.search(name):
                        continue
                    link = Path(folder) / name
                    if link.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                        continue
                    target = _executable(str(link))
                    if target and (menu or _key(PureWindowsPath(target).name) in keys):
                        yield target
        except OSError:
            continue


def _installed(keys):
    """Prefer exact registered applications, then validated shortcuts and matching icons."""
    if os.name != "nt":
        return None
    keys = frozenset(keys)
    return (_unique(_registry_apps(keys)) or _unique(_link_apps(keys))
            or _unique(_registry_apps(keys, icons=True)))


def _resolve_app(key, apps):
    from . import app_catalog
    canonical = app_catalog.canonical_name(key)
    keys = list(dict.fromkeys([key, canonical, *_APP_NAMES.get(canonical, ())]))
    indexed = {_key(name): target for name, target in apps.items()}
    for alias in keys:
        if alias not in indexed:
            continue
        raw = indexed[alias]
        if _local_path(raw):
            # Prefer the pinned program. A removed shortcut must not hide an
            # otherwise valid re-install under its original launch name.
            target = _executable(raw)
            if target or os.path.exists(raw):
                return target
            continue
        if not re.fullmatch(r"[\w .()-]+\.exe", raw, re.I) or _key(raw) in _BLOCKED:
            return None
        if raw.lower() in ("notepad.exe", "calc.exe", "mspaint.exe", "snippingtool.exe"):
            system = _executable(os.path.join(os.getenv("SystemRoot", ""), "System32", raw))
            if system:
                return system
        # A basename in the config does not pin the target. Verify what we discover.
        keys = [_key(raw), *keys]
        break
    return _installed(keys) or app_catalog.resolve_app(key, keys)


def _origin(url):
    _, host, authority, standard = _url(url)
    return urlsplit(url).scheme + "://" + (host if standard else authority)


def _known_sites(path):
    try:
        data = json.loads(path.read_bytes())
        if isinstance(data, list):
            return {item for item in data if isinstance(item, str)}
    except (OSError, ValueError):
        pass
    return set()


def _remember_site(path, origin):
    # Persist only the exact origin after a successful browser handoff.
    # Two conversations can approve different sites concurrently.
    with write_lock(path):
        sites = _known_sites(path)
        sites.add(origin)
        atomic_write(path, json.dumps(sorted(sites), indent=2))


@dataclass(frozen=True)
class _Pending:
    target: str
    label: str
    turn: int
    until: float
    site_name: str = ""

    def question(self):
        return ActionPending(f"要打开 {self.label.removeprefix('网站 ')} 吗？")


def _launch(url, target, label):
    from .desktop_controls.browser_windows import invalidate_recent, note_url_launch
    generation = invalidate_recent()
    try:
        if url:
            from .desktop_controls import browser_launch
            ticket = browser_launch.prepare(target, generation)
            os.startfile(target)
            note_url_launch(target, label)
            browser_launch.observe(ticket)
        else:
            # Don't pass the chat credentials to the launched program.
            env = {k: v for k, v in os.environ.items()
                   if not k.upper().startswith(("JIKIMAO_", "PET_"))
                   and not k.upper().endswith(("_KEY", "_TOKEN", "_SECRET", "_PASSWORD"))}
            if isinstance(target, tuple):
                from .app_catalog import is_game_command
                if not is_game_command(target):
                    return ActionFailure("游戏启动项已变化，请检查快捷方式。")
                argv = list(target)
            else:
                argv = [target]
            from .desktop_controls import app_launch_ref
            ticket = app_launch_ref.prepare(target, generation)
            process = subprocess.Popen(argv, cwd=str(PureWindowsPath(argv[0]).parent), env=env, shell=False)
            app_launch_ref.observe(ticket, getattr(process, "pid", None))
        return f"已打开{label}。" if url else f"已请求启动{label}。"
    except (OSError, ValueError, AttributeError):
        return ActionFailure(f"无法打开{label}，请检查本机应用。")


class DesktopActions:
    """One instance per connection and role. Only the caller supplies the owner turn."""

    def __init__(self):
        self._lock = threading.Lock()
        self._pending = None
        self._sites = memory_dir() / "approved-sites.local.json"
        self._homes = self._sites.with_name("official-sites.local.json")

    def _request(self, target, label, turn, *, site_name=""):
        with self._lock:
            now = time.monotonic()
            if self._pending and now < self._pending.until and self._pending.turn >= turn:
                return self._pending.question()
            # One answer in this owner session. Abandon stale requests after
            # long idle periods so a later greeting cannot open an old tab.
            self._pending = _Pending(target, label, turn, now + 15 * 60, site_name)
            return self._pending.question()

    def known_home(self, name):
        """A local shortcut saved only after a successful site handoff."""
        try:
            stored = json.loads(self._homes.read_bytes())
            target = stored.get(_key(name)) if isinstance(stored, dict) else None
            return _url(target)[0] if target else None
        except (OSError, ValueError, idna.IDNAError):
            return None

    def _save_home(self, name, target):
        if not name:
            return
        try:
            with write_lock(self._homes):
                try:
                    stored = json.loads(self._homes.read_bytes())
                except (OSError, ValueError):
                    stored = {}
                if not isinstance(stored, dict):
                    stored = {}
                stored[_key(name)] = target
                atomic_write(self._homes, json.dumps(stored, ensure_ascii=False, indent=2))
        except (OSError, Timeout):
            pass

    def open_url(self, url: str, *, turn: int, site_name="", user_text="") -> str:
        if not isinstance(url, str) or re.search(r"[\x00-\x1f\x7f]", url):
            return ActionFailure("请提供有效的 HTTP 或 HTTPS 网页地址。")
        raw = url.strip()
        low = raw.casefold()
        if low in _QUICK_URLS:
            raw = _QUICK_URLS[low]
        elif raw and not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", raw) and "." in raw and " " not in raw:
            raw = "https://" + raw
        try:
            target, host, authority, standard = _url(raw)
        except (ValueError, idna.IDNAError):
            return ActionFailure("请提供有效的 HTTP 或 HTTPS 网页地址。")
        label = f"网站 {authority}"
        if site_name:
            label = f"「{site_name}」的官网 {authority}"
        trusted = standard and any(host == d or host.endswith("." + d) for d in _config()["trusted_domains"])
        if trusted or _origin(target) in _known_sites(self._sites) or (
                not site_name and _requested_url(user_text, target, host)):
            result = _launch(True, target, label)
            if not isinstance(result, ActionFailure):
                self._save_home(site_name, target)
            return result
        return self._request(target, label, turn, site_name=site_name)

    def search_web(self, query: str, site: str = "google", *, turn: int) -> str:
        if not isinstance(query, str) or not query.strip() or len(query) > 512 or not isinstance(site, str):
            return ActionFailure("请输入 1 至 512 个字符的搜索词和有效站点。")
        cfg = _config()
        key = site.casefold().strip()
        key = cfg["search_aliases"].get(key, key)
        template = cfg["search_sites"].get(key)
        if not template or "{q}" not in template:
            return ActionFailure("这个站点还没有配置站内搜索。")
        try:
            if "{q}" in urlsplit(template).netloc:
                raise ValueError
            target, _, host, _ = _url(template.replace("{q}", quote(query.strip(), safe="")))
        except (ValueError, idna.IDNAError):
            return ActionFailure("站内搜索链接无效或关键词过长。")
        if template in _SITES.values():
            return _launch(True, target, f" {host} 的搜索结果")
        return self.open_url(target, turn=turn)

    def open_app(self, name: str, *, turn: int, still_allowed=None, spoken=False) -> str:
        if still_allowed is not None and not still_allowed():
            return ActionFailure("会话或权限已变化，取消启动。")
        if not isinstance(name, str) or not re.fullmatch(r"[\w .+()（）·-]{1,80}", name):
            return ActionFailure("请只提供应用名称，不接受路径、命令或参数。")
        if re.search(r"\.(?:bat|cmd|com|ps1|vbs|js|lnk|url|py|msi|scr|hta|reg|wsf|pif)\s*$", name, re.I):
            return ActionFailure("这里只能打开已安装的应用。")
        key = _key(name.strip())
        if not key or key in _BLOCKED or _SKIP.search(name) or re.search(r"(?:^|\s)-|\.exe\s+\S", name, re.I):
            return ActionFailure("不支持打开这个应用。")
        try:
            configured = _config()["apps"]
            target = _resolve_app(key, configured)
            if not target:
                from .app_catalog import game_launch
                target = game_launch(name)
            if not target and spoken and (still_allowed is None or still_allowed()):
                from .app_catalog import resolve_spoken_app
                target = resolve_spoken_app(name, configured)
        except _AmbiguousApp:
            return ActionFailure("找到多个应用匹配此名称，请指定完整应用名或设置本机别名。")
        except OSError:
            return ActionFailure("无法读取已安装的应用。")
        if not target:
            return AppNotFound("没有找到可直接启动的同名应用，请核对开始菜单中的名称或本机配置。")
        if still_allowed is not None and not still_allowed():
            return ActionFailure("会话或权限已变化，取消启动。")
        from .app_catalog import canonical_name
        # Keep a recognizable display name even when the microphone heard
        # the syllables as a word in another language.
        display = {"qq": "QQ", "grokbot": "Grok Bot"}.get(canonical_name(key), name.strip())
        label = f"应用「{display}」"
        return _launch(False, target, label)

    def confirm_pending_action(self, *, turn: int, user_text: str) -> str:
        with self._lock:
            pending = self._pending
            if not pending:
                return ActionFailure("没有等待确认的操作。")
            if time.monotonic() >= pending.until or turn > pending.turn + 1:
                self._pending = None
                return ActionFailure("请求已过期。")
            if turn <= pending.turn:
                return pending.question()
            self._pending = None
        if not is_confirmation(user_text):
            return ActionFailure("没有收到明确同意，已取消操作。")
        result = _launch(True, pending.target, pending.label)
        if not isinstance(result, ActionFailure):
            try:
                _remember_site(self._sites, _origin(pending.target))
                self._save_home(pending.site_name, pending.target)
            except (OSError, Timeout):
                return f"{result}本次未能保存站点偏好。"
        return result

    def cancel_pending_action(self) -> str:
        with self._lock:
            if not self._pending:
                return ActionFailure("没有等待确认的操作。")
            self._pending = None
        return "已取消操作。"
