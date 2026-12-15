"""User shell locations, including redirected folders and the public desktop."""
import os
from pathlib import Path

from .locations import _candidate, _valid_part
from .name_match import compact

_NAMES = {
    "Desktop": "desktop 桌面 デスクトップ 바탕화면 escritorio bureau arbeitsfläche рабочийстол",
    "Downloads": "downloads download 下载 下載 下载目录 ダウンロード 다운로드 descargas téléchargements загрузки",
    "Documents": "documents 文档 文件資料 文檔 我的文档 ドキュメント 문서 documentos dokumente документы",
    "Pictures": "pictures photos 图片 圖片 照片 相片 写真 ピクチャ 사진 imágenes images bilder изображения",
    "Videos": "videos 视频 視頻 影片 视频库 動画 ビデオ 동영상 vídeos vidéos видео",
    "Music": "music 音乐 音樂 音楽 ミュージック 음악 música musique musik музыка",
}
_ALIASES = {compact(alias): name for name, labels in _NAMES.items() for alias in labels.split()}


def folder_key(label):
    return _ALIASES.get(compact(label))


def _shell_path(name):
    try:
        from win32com.shell import shell
        # KF_FLAG_DONT_VERIFY avoids letting the shell probe a remote redirect.
        return Path(shell.SHGetKnownFolderPath(getattr(shell, "FOLDERID_" + name), 0x4000, None))
    except Exception:
        if name == "PublicDesktop":
            return Path(os.environ.get("PUBLIC", r"C:\Users\Public")) / "Desktop"
        return Path.home() / name


def known_folders(roots):
    """Only accept regular, local shell folders on the requested drives."""
    drives = {Path(r).anchor.casefold() for r in roots}
    result = {}
    for name in (*_NAMES, "PublicDesktop"):
        path = _shell_path(name)
        if (path.anchor.casefold() not in drives or not path.is_absolute()
                or not all(_valid_part(p) for p in path.parts[1:])):
            continue
        try:
            local = _candidate(path.anchor, path.parts[1:], True)[0]
        except (ValueError, OSError):
            continue
        key = "Desktop" if name == "PublicDesktop" else name
        if local not in result.get(key, ()):
            result[key] = (*result.get(key, ()), local)
    return result
