"""Windows launcher catalog used after exact application lookup.

A spoken alias or a partial name may identify an installed app, never a command,
command line or arbitrary executable on a drive. Shortcuts are read as metadata.
"""

import os
from pathlib import Path, PureWindowsPath
import re
import stat
import unicodedata

# The first name in a row is the existing app key. Only whole application
# names are folded. Do not replace substrings in conversation or file names.
_GROUPS = (
    ("qq", "腾讯QQ", "騰訊QQ", "QQNT", "QQScLauncher", "キューキュー", "キュウキュウ",
     "キュキュ", "キキュ", "キューキュ", "キュキュー", "キューキュウ", "救急", "큐큐"),
    ("grokbot", "グロックボット", "グロクボット", "グロッグボット", "グロックボート",
     "グロクボート", "Grokボット", "グロックBot", "グロクBot", "그록봇"),
    ("wechat", "ウィチャット", "ウイチャット", "ウェイシン", "위챗"),
    ("cloudmusic", "网易云音乐", "網易雲音樂", "網易雲", "NetEaseCloudMusic", "ネットイースクラウドミュージック"),
    ("qqmusic", "QQ音樂", "腾讯QQ音乐", "キューキューミュージック"),
    ("chrome", "クローム", "グーグルクローム", "谷歌瀏覽器", "크롬"),
    ("edge", "エッジ", "マイクロソフトエッジ", "엣지"),
    ("firefox", "ファイアフォックス", "火狐瀏覽器"),
    ("notepad", "記事本", "メモちょう", "메모장"),
    ("calc", "계산기", "calculadora", "calculatrice", "rechner", "калькулятор"),
    ("steam", "スティーム", "스팀"),
    ("vscode", "Code", "ブイエスコード", "VSコード", "ビジュアルスタジオコード"),
    ("discord", "ディスコード", "디스코드"),
    ("telegram", "テレグラム", "電報", "텔레그램"),
    ("potplayer", "ポットプレイヤ", "ポットプレーヤ", "팟플레이어"),
    ("photoshop", "フォトショップ", "포토샵"),
    ("premierepro", "AdobePremierePro", "Premiere", "PR", "プレミアプロ"),
    ("aftereffects", "AdobeAfterEffects", "AfterFX", "AE", "アフターエフェクト"),
    ("word", "ワード", "マイクロソフトワード"),
    ("excel", "エクセル", "マイクロソフトエクセル"),
    ("powerpoint", "パワーポイント"),
    ("baidunetdisk", "百度网盘", "百度網盤"),
    ("quarkclouddrive", "夸克网盘", "夸克網盤"),
    ("deepseekharness", "DeepSeekハーネス", "ディープシークハーネス"),
    ("oopz", "OopzRunner"),
    ("cubismeditor", "Live2DCubismEditor", "Cubismエディタ"),
    ("cubismviewer", "Live2DCubismViewer", "Cubismビューア"),
    ("epicgameslauncher", "Epic", "EpicGames"),
    ("wps", "WPSOffice"),
    ("genshinimpact", "原神", "YuanShen", "Genshin"),
    ("wutheringwaves", "鸣潮", "鳴潮"),
    ("valorant", "ヴァロラント", "ヴァロ", "瓦罗兰特", "바로란트"),
    ("ntelauncher", "NTE", "异环", "異環", "NevernessToEverness"),
)
_SHORTCUT = re.compile(r"\s*[-–—]\s*(?:快捷方式|捷徑|shortcut|ショートカット|raccourci|verknüpfung)$", re.I)
_VERSION = re.compile(r"(?:\s+\(?x(?:86|64)\)?|\s+v?\d+(?:\.\d+)*)$", re.I)
_SKIP = re.compile(r"readme|help|帮助|ヘルプ|アンインストール|設定|settings|installer|maintenance", re.I)


def _key(name):
    folded = unicodedata.normalize("NFKC", name).casefold().strip().removesuffix(".exe")
    return "".join(chr(ord(c) + 96) if "ぁ" <= c <= "ゖ" else c
                   for c in folded if c not in "._()·・-" and not c.isspace())


_CANONICAL = {_key(alias): row[0] for row in _GROUPS for alias in row}
_ALIASES = {row[0]: tuple(map(_key, row)) for row in _GROUPS}


def canonical_name(name):
    return _CANONICAL.get(_key(name), name)


def known_name(name):
    from . import companion_open as apps
    key = _key(name)
    return key in _CANONICAL or key in apps._APP_NAMES


def _expanded(keys):
    from . import companion_open as apps
    names = set()
    for raw in keys:
        key = _key(raw)
        for alias in (key, *apps._APP_NAMES.get(key, ())):
            canonical = canonical_name(alias)
            names.update(_ALIASES.get(canonical, (alias,)))
            names.update(apps._APP_NAMES.get(canonical, ()))
    return names


def contradicts_product(text, proposed):
    """Never substitute one recognized product for another, even on a model call."""
    from . import companion_open as apps
    # Keep word boundaries in "open QQ" and also allow spoken "Q Q Music".
    line = " ".join(_key(word) for word in text.split())
    compact = line.replace(" ", "")
    # "Use a browser to open ..." and "Chrome 浏览器" don't specify Edge.
    keys = (_CANONICAL.keys() | apps._APP_NAMES.keys()) - {"浏览器", "browser", "ブラウザ"}
    found = {key for key in keys if len(key) >= 2 and key in compact and (
        not key.isascii() or re.search(r"(?<![a-z])" + r" *".join(map(re.escape, key)) + r"(?![a-z])", line)
    )}
    # A brand may be part of another full title, e.g. QQ Music.
    longest = {k for k in found if not any(k != other and k in other for other in found)}
    if not longest:
        return False
    names = _expanded((proposed,))
    return any(not names.intersection(_expanded((k,))) for k in longest)


def _rank(name, keys, *, exact=False):
    """Partial matching is for sufficiently specific names, never short acronyms."""
    key = _key(name)
    if key in keys:
        return 3
    if exact:
        return 0
    best = 0
    for query in keys:
        if len(query) < (4 if query.isascii() else 2):
            continue
        if key.startswith(query):
            return 2
        if query in key:
            best = 1
    return best


def _roots(desktop_only):
    """Ask Windows for redirected folders. Fall back to standard environment roots."""
    from . import companion_open as apps
    seen = set()
    try:
        from win32com.shell import shell, shellcon
        fields = ("CSIDL_DESKTOPDIRECTORY", "CSIDL_COMMON_DESKTOPDIRECTORY")
        if not desktop_only:
            fields += ("CSIDL_PROGRAMS", "CSIDL_COMMON_PROGRAMS")
        for field in fields:
            try:
                value = shell.SHGetFolderPath(0, getattr(shellcon, field), 0, 0)
            except Exception:
                continue
            if apps._local_path(value):
                root = Path(value)
                if root not in seen:
                    seen.add(root)
                    yield root, field.endswith("PROGRAMS")
    except ImportError:
        pass
    if len(seen) == (2 if desktop_only else 4):
        return
    for root, menu in apps._launcher_roots():
        if root not in seen and not (desktop_only and menu):
            yield root, menu


def _ordinary(path, *, directory):
    try:
        info = path.lstat()
        check = stat.S_ISDIR if directory else stat.S_ISREG
        return check(info.st_mode) and not info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT
    except OSError:
        return False


def _links(*, desktop_only=False, suffix=".lnk"):
    for root, menu in _roots(desktop_only):
        if not all(_ordinary(p, directory=True) for p in (*reversed(root.parents), root)):
            continue
        for raw, dirs, files in os.walk(root, followlinks=False):
            folder = Path(raw)
            dirs[:] = [d for d in dirs if _ordinary(folder / d, directory=True)] if menu else []
            for name in files:
                if name.casefold().endswith(suffix):
                    link = folder / name
                    if _ordinary(link, directory=False):
                        yield link


def _raw_target(link, *, exe_only=False, required_args=""):
    from . import companion_open as apps
    try:
        raw = apps._shortcut(link, exe_only=exe_only, required_args=required_args)
        if apps._local_path(raw) and ".." not in PureWindowsPath(raw).parts:
            return raw
    except Exception:
        # ShellLink can report a per-shortcut COM error even for a local shortcut.
        pass
    return None


def _verified_app(link, label):
    from . import companion_open as apps
    raw = _raw_target(link, exe_only=True)
    if not raw or not raw.casefold().endswith(".exe"):
        return None
    target = apps._executable(raw)
    if not target:
        return None
    # The shortcut title alone cannot authorize an unrelated program. Compare
    # the actual executable with the complete label, including known aliases.
    names = _expanded((label, _VERSION.sub("", label)))
    stem = _key(PureWindowsPath(target).stem)
    version = re.search(r"\s+v?(\d+)(?:\.\d+)*$", label, re.I)
    if stem in names or (version and stem.removesuffix(version[1]) in names):
        return target
    return None


class _RegistryNames:
    """Filter for the existing read-only Windows App Paths enumerator."""
    def __init__(self, keys):
        self.keys = keys

    def __contains__(self, stem):
        return bool(_rank(stem, self.keys))


def resolve_app(name, keys):
    """Return one verified exe, or let the caller report ambiguity."""
    from . import companion_open as apps
    if os.name != "nt":
        return None
    terms = _expanded((name, *keys))
    # An exact known request for QQ must never start QQ Music as a substitute.
    exact = known_name(name)
    ranked = []
    for link in _links():
        label = _SHORTCUT.sub("", link.stem)
        score = _rank(label, terms, exact=exact) or _rank(_VERSION.sub("", label), terms, exact=True)
        if not score or apps._SKIP.search(label) or _SKIP.search(label):
            continue
        target = _verified_app(link, label)
        if target:
            ranked.append((score, target))
    if not ranked or max(score for score, _ in ranked) < 3:
        for path in apps._registry_apps(terms if exact else _RegistryNames(terms)):
            score = _rank(PureWindowsPath(path).stem, terms, exact=exact)
            if score:
                ranked.append((score, path))
    best = max((score for score, _ in ranked), default=0)
    return apps._unique(path for score, path in ranked if score == best)


class _SpokenNames:
    """Approximate whole names only, after the ordinary launcher has missed."""

    def __init__(self, name):
        from .desktop_controls.name_match import Query
        self.key = _key(name)
        self.query = Query(self.key)
        self.digits = re.findall(r"\d+", self.key)

    def score(self, label):
        from .desktop_controls.name_match import _one_edit
        q, t = self.key, _key(label)
        if not t or self.digits != re.findall(r"\d+", t):
            return 0
        if q == t:
            return 100
        # Compare entire pronunciations, never a prefix of an acronym or
        # another product (QQ / QQ Music, VS Code / VS Code Insiders).
        if len(t) >= 2 and re.search(r"[一-鿿]", q + t):
            sound = "".join(self.query.sounds.get(c, c) for c in t)
            if sound == self.query.sound:
                return 97
            if (min(len(sound), len(self.query.sound)) >= 6
                    and sound[:2] == self.query.sound[:2] and _one_edit(sound, self.query.sound)):
                return 90
        if min(len(q), len(t)) >= 3 and re.search("[ァ-ヺ]", q):
            if q.replace("ー", "") == t.replace("ー", ""):
                return 97
        # A dropped letter, a substitution or a transposed pair in an
        # otherwise distinctive title. Keep the first sound and all digits.
        if (min(len(q), len(t)) >= 4 and max(len(q), len(t)) >= 5
                and q[0] == t[0] and _one_edit(q, t)):
            return 88
        return 0

    def __contains__(self, stem):
        return bool(self.score(stem))


def resolve_spoken_app(name, configured):
    """Rank trusted aliases and installed titles together. Never run a fuzzy path."""
    from . import companion_open as apps
    key = _key(name)
    if (os.name != "nt" or len(key) < 2 or known_name(key)
            or any(key == _key(k) for k in configured) or not key.isalnum()):
        return None
    query = _SpokenNames(key)
    ranked = []
    # A pronunciation is a search term for an existing product, never an
    # executable. The ordinary resolver still checks the configured target.
    readings = {"斯蒂姆": "steam"}
    aliases = apps._APP_NAMES.keys() | _CANONICAL.keys() | configured.keys() | readings.keys()
    candidates = {}
    for alias in aliases:
        term = apps._key(readings.get(alias, alias))
        if term in apps._BLOCKED or apps._SKIP.search(term) or _SKIP.search(term):
            continue
        if score := query.score(alias):
            candidates[term] = max(score, candidates.get(term, 0))
    for term, score in candidates.items():
        if path := apps._resolve_app(term, configured):
            ranked.append((score, path))
    for link in _links():
        label = _SHORTCUT.sub("", link.stem)
        if apps._SKIP.search(label) or _SKIP.search(label):
            continue
        score = max(query.score(label), query.score(_VERSION.sub("", label)))
        if score and (path := _verified_app(link, label)):
            ranked.append((score, path))
    for path in apps._registry_apps(query):
        stem = PureWindowsPath(path).stem
        if not _SKIP.search(stem) and (score := query.score(stem)):
            ranked.append((score, path))
    best = max((score for score, _ in ranked), default=0)
    return apps._unique(path for score, path in ranked if score >= best - 3)


def desktop_document(name):
    """Return a unique ordinary desktop shortcut destination, never a .lnk."""
    from .desktop_controls import locations
    if os.name != "nt" or not locations._valid_part(name):
        return None
    terms = {_key(name)}
    extension = PureWindowsPath(name).suffix.casefold()
    if extension in locations._FILES:
        terms.add(_key(PureWindowsPath(name).stem))
    else:
        extension = ""
    roots = locations._roots()
    matches = {}
    for link in _links(desktop_only=True):
        label = _SHORTCUT.sub("", link.stem)
        if not locations._valid_part(label):
            continue
        score = _rank(label, terms)
        if not score:
            continue
        raw = _raw_target(link)
        if not raw:
            continue
        path = PureWindowsPath(raw)
        if extension and path.suffix.casefold() != extension:
            continue
        if path.anchor not in roots or len(path.parts) < 2 or not all(
                locations._valid_part(p) for p in path.parts[1:]):
            continue
        try:
            match = locations._candidate(path.anchor, path.parts[1:], False)
            if extension and match[1]:
                continue
        except (OSError, ValueError):
            continue
        matches[match[0]] = max(matches.get(match[0], 0), score)
    best = max(matches.values(), default=0)
    top = [path for path, score in matches.items() if score == best]
    return str(top[0]) if len(top) == 1 else None


# Only these two structured game entries can supply launch arguments. Never
# run a shortcut, choose a protocol handler, or forward a command line.
_RIOT_ARGS = ("--launch-product=valorant", "--launch-patchline=live")


class _GameLaunch(tuple):
    """Immutable argv with enough context to revalidate the local shortcut."""
    def __new__(cls, name, argv):
        command = super().__new__(cls, argv)
        command.name = name
        return command


def _local_file(raw):
    from . import companion_open as apps
    from .desktop_controls import locations
    if not apps._local_path(raw):
        return False
    path = Path(raw)
    return (path.anchor in locations._roots() and ".." not in path.parts
            and all(_ordinary(p, directory=True) for p in reversed(path.parents))
            and _ordinary(path, directory=False))


def _client(raw, filename, company):
    """Check an independently registered local launcher and its version metadata."""
    from . import companion_open as apps
    import win32api
    if not _local_file(raw) or Path(raw).name.casefold() != filename.casefold():
        return None
    exe = apps._executable(raw)
    if not exe or Path(exe) != Path(raw):
        return None
    try:
        for lang, code in win32api.GetFileVersionInfo(exe, r"\VarFileInfo\Translation"):
            key = fr"\StringFileInfo\{lang:04x}{code:04x}"
            original = win32api.GetFileVersionInfo(exe, key + r"\OriginalFilename")
            vendor = win32api.GetFileVersionInfo(exe, key + r"\CompanyName")
            if (original or "").casefold() == filename.casefold() and vendor == company:
                return exe
    except (win32api.error, TypeError, ValueError):
        pass
    return None


def _steam_client():
    import winreg
    for hive, field in ((winreg.HKEY_LOCAL_MACHINE, "InstallPath"),
                        (winreg.HKEY_CURRENT_USER, "SteamExe")):
        for view in (winreg.KEY_WOW64_32KEY, winreg.KEY_WOW64_64KEY):
            try:
                with winreg.OpenKey(hive, r"SOFTWARE\Valve\Steam", 0, winreg.KEY_READ | view) as key:
                    raw, kind = winreg.QueryValueEx(key, field)
            except OSError:
                continue
            if kind != winreg.REG_SZ or not isinstance(raw, str):
                continue
            if field == "InstallPath":
                raw = str(Path(raw) / "steam.exe")
            exe = _client(raw, "steam.exe", "Valve Corporation")
            if exe:
                return exe
    return None


def _read_small(path):
    with path.open("rb") as stream:
        data = stream.read(16_385)
    if len(data) > 16_384:
        raise ValueError
    encoding = "utf-16" if data.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
    return data.decode(encoding, errors="replace")


def _riot_client():
    import json
    path = Path(os.getenv("PROGRAMDATA", "")) / "Riot Games" / "RiotClientInstalls.json"
    if not _local_file(str(path)):
        return None
    try:
        data = json.loads(_read_small(path))
        if isinstance(data, dict):
            return _client(data.get("rc_live"), "RiotClientServices.exe", "Riot Games, Inc.")
    except (OSError, ValueError):
        pass
    return None


def _steam_id(link):
    """Extract just the positive 32-bit app ID. Never trust icon or launcher paths."""
    import configparser
    config = configparser.ConfigParser(interpolation=None, delimiters=("=",))
    try:
        config.read_string(_read_small(link))
        if config.defaults() or [s for s in config.sections() if "url" in config[s]] != ["InternetShortcut"]:
            return None
        match = re.fullmatch(r"steam://rungameid/([1-9][0-9]{0,9})", config["InternetShortcut"]["url"])
        if match and int(match[1]) < 2**32:
            return match[1]
    except (OSError, ValueError, configparser.Error):
        pass
    return None


def game_launch(name: str) -> tuple[str, ...] | None:
    """Build an argument vector from a local desktop entry, never arbitrary text."""
    from . import companion_open as apps
    if os.name != "nt" or not isinstance(name, str) or not re.fullmatch(r"[\w .+()（）·-]{1,80}", name):
        return None
    key = _key(name)
    if not key or key in apps._BLOCKED or apps._SKIP.search(name):
        return None
    if canonical_name(name) == "valorant":
        for link in _links(desktop_only=True):
            if canonical_name(_SHORTCUT.sub("", link.stem)) != "valorant":
                continue
            raw = _raw_target(link, required_args=" ".join(_RIOT_ARGS))
            if raw and (exe := _riot_client()) and Path(raw) == Path(exe):
                return _GameLaunch(name, (exe, *_RIOT_ARGS))
        return None
    ids = {}
    for link in _links(desktop_only=True, suffix=".url"):
        score = _rank(_SHORTCUT.sub("", link.stem), {key}, exact=known_name(name))
        if score and (app_id := _steam_id(link)):
            ids[app_id] = max(ids.get(app_id, 0), score)
    if not ids or not (exe := _steam_client()):
        return None
    best = max(ids.values())
    top = [app_id for app_id, score in ids.items() if score == best]
    if len(top) != 1:
        raise apps._AmbiguousApp()
    return _GameLaunch(name, (exe, "-applaunch", top[0]))


def is_game_command(command) -> bool:
    """Reject plain tuples, changed targets and unavailable installations."""
    from . import companion_open as apps
    if type(command) is not _GameLaunch:
        return False
    try:
        return game_launch(command.name) == command
    except (OSError, ValueError, apps._AmbiguousApp):
        return False
