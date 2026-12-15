"""Resolve verified local requests. Never pass a guessed path directly to the shell."""
import os
from pathlib import Path, PureWindowsPath
import re
import stat
import string
import unicodedata

from ..companion_open import ActionFailure

# Only ordinary, non-executable media, images and documents. No shortcuts,
# playlists, active document formats, scripts, packages or URL handlers.
_FILES = frozenset((
    ".mp4 .mkv .mov .webm .avi .m4v .mpg .mpeg .wmv .flv .ts .m2ts "
    ".mp3 .flac .wav .m4a .aac .ogg .opus .wma "
    ".jpg .jpeg .png .webp .bmp .gif .avif .tif .tiff .heic .jxl .ico "
    ".txt .pdf .md .markdown .docx .xlsx .pptx .odt .ods .odp .epub .csv .srt .ass "
    ".mka .m4b .alac .ape .aiff .m4p .m2v .vob .ogv .3gp .mxf"
).split())
_BAD_NAME = re.compile(r'[:?"*<>|\x00-\x1f\x7f]|(?:^|[.])(?:lnk|url|scf|exe|cmd|bat|ps1|com|vbs|js|hta|scr|msi|reg)$', re.I)
_RESERVED = re.compile(r"(?:con|prn|aux|nul|conin\$|conout\$|(?:com|lpt)[0-9¹²³])(?:\s*\.|$)", re.I)
_SENSITIVE = re.compile(r"^(?:windows|programdata|program files(?: \(x86\))?|system volume information|\$recycle\.bin|"
                        r"appdata|\.ssh|\.aws|\.gnupg|\.codex|\.git|\.env(?:\..*)?)$|"
                        r"(?:密码|秘钥|密钥|验证码|private.key|credentials|password|secret|api[_ -]?key)", re.I)


def _roots():
    import win32api
    import win32file

    drives = win32api.GetLogicalDrives()
    local = []
    for i, letter in enumerate(string.ascii_uppercase):
        if not drives & (1 << i):
            continue
        drive = letter + ":\\"
        kind = win32file.GetDriveType(drive)
        # Fixed and mounted removable storage. Skip empty card readers,
        # disconnected drives, network shares and optical devices.
        if kind == 3 or (kind == 2 and os.path.isdir(drive)):
            local.append(drive)
    return local


def _parts(command):
    raw = command.location.replace("/", "\\")
    if not raw or len(raw) > 260 or raw.startswith("\\") or "\\\\" in raw:
        raise ValueError
    drive = raw[:3].upper() if re.match(r"^[a-zA-Z]:\\", raw) else ""
    tail = raw[len(drive):].removesuffix("\\")
    parts = tail.split("\\") if tail else []
    if not drive and not (command.fuzzy or (command.folder and len(parts) == 1)):
        raise ValueError
    if not all(_valid_part(part) for part in parts):
        raise ValueError
    return drive, parts


def _valid_part(part):
    return bool(part and part == part.strip() and not part.startswith(".") and not part.endswith(".")
                and not (_BAD_NAME.search(part) or _RESERVED.match(part) or _SENSITIVE.search(part))
                and not any(unicodedata.category(c) in {"Cc", "Cf", "Cs", "Zl", "Zp"} for c in part)
                and not re.search(r"~[0-9](?:\.|$)", part))


def _candidate(root, parts, folder):
    # Inspect each component before resolving further. In particular, refuse a
    # junction or symbolic link before it can cause a network filesystem access.
    path = Path(root)
    info = path.lstat()
    for part in parts:
        if not stat.S_ISDIR(info.st_mode) or info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError
        path = path / part
        info = path.lstat()
    if info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise ValueError
    directory = stat.S_ISDIR(info.st_mode)
    if not directory and (folder or not stat.S_ISREG(info.st_mode) or path.suffix.casefold() not in _FILES):
        raise ValueError
    if PureWindowsPath(path.resolve(strict=True)) != PureWindowsPath(path):
        raise ValueError
    return path, directory, info.st_dev, info.st_ino


class SearchIncomplete(ActionFailure):
    """The session may resume the same read-only lookup on explicit request."""


class FolderRequest(str):
    """Keep the validated location in memory just long enough to observe Explorer."""
    def __new__(cls, path):
        result = super().__new__(cls, "已请求打开文件夹。")
        result.path = path
        return result


class LocationChoices(ActionFailure):
    """Only the owner session receives these snapshots, never the model."""
    def __new__(cls, matches, *, roots_only=False):
        cross_drive = roots_only or len({m[0].anchor for m in matches}) > 1
        obj = super().__new__(cls, ("多个盘都有匹配，" if cross_drive else "有几个相近的结果，") + "请说第几个。")
        if len(matches) == 1:
            obj = super().__new__(cls, "找到了一个相近的结果。要打开的话请说「第一个」。")
        obj.matches = tuple(matches)
        return obj


def dispatch(match, still_allowed):
    """Revalidate the path and file identity, including when choosing by number."""
    path, directory, *_ = match
    try:
        if (not still_allowed() or path.anchor not in _roots()
                or _candidate(path.anchor, path.parts[1:], directory) != match or not still_allowed()):
            return ActionFailure("目标或会话已变化，已取消打开。")
        os.startfile(str(path), "open")
        return FolderRequest(path) if directory else "已请求用默认应用打开文件。"
    except (ValueError, OSError):
        return ActionFailure("本地目标未能打开，请检查访问权限和默认应用。")


def open_location(command, still_allowed):
    if os.name != "nt":
        return ActionFailure("本地打开功能仅支持 Windows。")
    try:
        if not still_allowed():
            return ActionFailure("会话已变化，已取消打开。")
        drive, parts = _parts(command)
        roots = _roots()
        if drive and drive not in roots:
            return ActionFailure("没有找到这个本地磁盘，可能尚未连接。")
        scope = [drive] if drive else roots
        matches = []
        for root in scope:
            try:
                match = _candidate(root, parts, command.folder)
                if not command.file_only or not match[1]:
                    matches.append(match)
            except (FileNotFoundError, NotADirectoryError):
                continue
            except (OSError, ValueError):
                if drive:
                    raise
        exact = bool(matches)
        if not matches and command.fuzzy and not drive and parts and (
            len(parts) == 1 or (len(parts) == 2 and parts[0].casefold() in {"桌面", "desktop", "デスクトップ"})
        ):
            # A plain Desktop shortcut can point to a media file or directory.
            # Resolve to the local target, never execute the .lnk or its arguments.
            from ..app_catalog import desktop_document
            if target := desktop_document(parts[-1]):
                path = Path(target)
                if path.anchor in roots and all(_valid_part(p) for p in path.parts[1:]):
                    try:
                        match = _candidate(path.anchor, path.parts[1:], command.folder)
                        if not command.file_only or not match[1]:
                            matches.append(match)
                    except (OSError, ValueError):
                        pass
        if not matches and command.fuzzy:
            from .location_search import lookup
            hits, partial = lookup(scope, parts, command, still_allowed)
            if not still_allowed():
                return ActionFailure("会话已变化，已取消打开。")
            for hit in hits:
                path = hit.path
                if (path.anchor not in scope or not all(_valid_part(p) for p in path.parts[1:])
                        or (command.file_only and hit.directory) or (command.folder and not hit.directory)):
                    continue
                try:
                    match = _candidate(path.anchor, path.parts[1:], hit.directory)
                except (OSError, ValueError):
                    continue
                if hit.directory == match[1]:
                    matches.append(match)
            if partial and not matches:
                return SearchIncomplete("还没搜完。")
            if matches and (len(matches) < len(hits) or (partial and hits[0].score < 104)):
                return LocationChoices(matches)
        if not matches:
            return ActionFailure("没有找到这个本地目标，可以换个名字或说几个关键词。")
        if len(matches) > 1:
            if command.fuzzy:
                return LocationChoices(matches[:3], roots_only=exact)
            return ActionFailure("多个盘有同名文件夹，请加上盘符再说一次。")
        return dispatch(matches[0], still_allowed)
    except ValueError:
        return ActionFailure("只支持本机普通文件夹和常用视频、音频、图片、文档。")
    except OSError:
        return ActionFailure("本地目标未能打开，请检查访问权限和默认应用。")
