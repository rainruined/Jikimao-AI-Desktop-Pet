"""Install one Cubism runtime without extracting the rest of a distribution."""
import hashlib
import json
import os
import re
import shutil
import stat
from pathlib import Path, PureWindowsPath
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from . import skin_library as skins
from .memory_scope import write_lock

MB = 1024 * 1024
EXT = ".model3.json"
LIMIT = 512 * MB
ALIASES = {
    "neutral": "neutral normal default reset 自然 普通 默认 通常",
    "joy": "happy smile laugh joy 笑 喜 开心 高兴 嬉",
    "anger": "angry anger mad 怒 生气",
    "sadness": "sad cry tear 悲 泣 难过 哭",
    "surprise": "surpris shock 驚 惊 びっくり",
    "sleepy": "sleep tired 眠 困",
    "blush": "blush shy 照 害羞 脸红",
}


def _safe(ref):
    if not isinstance(ref, str) or not ref or len(ref) > 400 or re.search(r'[\\:*?"<>|#%\x00-\x1f]', ref):
        raise ValueError("资源路径含有不支持的字符。")
    parts = ref.split("/")
    if any(p in ("", ".", "..") or p.endswith((" ", ".")) or PureWindowsPath(p).is_reserved()
           for p in parts):
        raise ValueError("资源必须位于模型文件夹内。")
    return ref


def _linked(path):
    return path.is_symlink() or bool(getattr(path.lstat(), "st_file_attributes", 0) & 0x400)


def _folder_manifest(folder):
    found = []
    count = 0
    for parent, dirs, files in os.walk(folder, followlinks=False):
        count += len(files) + len(dirs)
        if count > 5000:
            raise ValueError("目录过大，请直接选择 .model3.json。")
        dirs[:] = [d for d in dirs if not d.startswith(".") and not _linked(Path(parent) / d)]
        found.extend(Path(parent) / f for f in files if f.lower().endswith(EXT))
        if len(found) > 1:
            raise ValueError("有多套立绘，请直接选择其中一个 .model3.json。")
    if not found:
        raise ValueError("没找到 .model3.json，请选择已导出的 Live2D 目录。")
    return found[0]


def _read_local(parent, ref, limit):
    path = parent
    for part in _safe(ref).split("/"):
        path /= part
        if _linked(path):
            raise ValueError("不支持链接文件。")
    if not path.resolve().is_relative_to(parent) or not path.is_file() or path.stat().st_size > limit:
        raise ValueError("资源超出模型目录或文件过大。")
    with path.open("rb") as stream:
        return stream.read(limit + 1)


def install(source):
    path = Path(source)
    if not path.is_absolute() or str(path).startswith(("\\\\", "//")) or _linked(path):
        raise ValueError("请从本机磁盘选择模型。")
    if path.is_dir():
        path = _folder_manifest(path)
    if not path.is_file() or _linked(path):
        raise ValueError("找不到本地模型文件。")
    if path.suffix.lower() == ".zip":
        if path.stat().st_size > LIMIT:
            raise ValueError("压缩包不得超过 512 MB。")
        with ZipFile(path) as archive:
            if len(archive.infolist()) > 5000:
                raise ValueError("压缩包文件过多。")
            names = set()
            models = []
            for item in archive.infolist():
                name = _safe(item.filename.rstrip("/"))
                if name.casefold() in names or stat.S_ISLNK(item.external_attr >> 16) or item.flag_bits & 1:
                    raise ValueError("请移除压缩包内的重名文件、链接或加密文件。")
                names.add(name.casefold())
                if name.lower().endswith(EXT) and not name.startswith("__MACOSX/"):
                    models.append(name)
            if len(models) != 1:
                raise ValueError("ZIP 需包含一个 .model3.json，也可以解压后单独选择。")
            folder, _, filename = models[0].rpartition("/")

            def read(ref, limit):
                entry = archive.getinfo((folder + "/" if folder else "") + _safe(ref))
                if entry.file_size > limit:
                    raise ValueError("压缩包内的模型资源过大。")
                with archive.open(entry) as stream:
                    return stream.read(limit + 1)

            return _stage(filename, read)
    if not path.name.lower().endswith(EXT):
        raise ValueError("请选择 .model3.json 或 .zip 文件。")
    return _stage(path.name, lambda ref, limit: _read_local(path.parent.resolve(), ref, limit))


def _json(data):
    doc = json.loads(data.decode("utf-8-sig"))
    if not isinstance(doc, dict):
        raise ValueError("模型 JSON 格式错误。")
    return doc


def _stage(filename, read):
    raw = read(filename, 2 * MB)
    if len(raw) > 2 * MB:
        raise ValueError("模型清单过大。")
    doc = _json(raw)
    refs = doc["FileReferences"]
    if doc.get("Version") != 3 or not refs.get("Textures") or not isinstance(refs["Textures"], list):
        raise ValueError("请选择包含纹理的 Cubism 3 及以上导出模型。")
    targets = {}
    used = {}

    def add(ref, extensions):
        if isinstance(ref, str):
            ref = ref.removeprefix("./")
        key = _safe(ref).casefold()
        if not key.endswith(extensions) or used.setdefault(key, ref) != ref:
            raise ValueError("资源扩展名不匹配或存在同名文件。")
        targets[ref] = 16 * MB if key.endswith(".json") else 128 * MB
        return ref

    refs["Moc"] = add(refs["Moc"], ".moc3")
    for key, ext in (("Physics", ".physics3.json"), ("DisplayInfo", ".cdi3.json"),
                     ("Pose", ".pose3.json"), ("UserData", ".userdata3.json")):
        if refs.get(key):
            refs[key] = add(refs[key], ext)
    refs["Textures"] = [add(t, ".png") for t in refs["Textures"]]
    emotions = {}
    for index, exp in enumerate(refs.get("Expressions", [])):
        exp["File"] = add(exp["File"], ".exp3.json")
        name = exp.get("Name") or Path(exp["File"]).name[:-10]
        exp["Name"] = name
        for tag, words in ALIASES.items():
            if any(word in name.lower() for word in words.split()):
                emotions.setdefault(tag, index)
    groups = refs.get("Motions", {})
    for group, motions in groups.items():
        if group in ("constructor", "__proto__", "prototype") or not isinstance(motions, list):
            raise ValueError("动作组格式错误。")
        for motion in motions:
            motion["File"] = add(motion["File"], ".motion3.json")
            if motion.get("Sound"):
                motion["Sound"] = add(motion["Sound"], (".wav", ".mp3"))
    if len(targets) > 1500:
        raise ValueError("单个模型最多支持 1500 个资源。")
    raw = json.dumps(doc, ensure_ascii=False, allow_nan=False).encode("utf-8")
    digest = hashlib.sha256(raw)
    dest = skins.SERVER / "live2d-models"
    dest.mkdir(exist_ok=True)
    remaining = LIMIT - len(raw)
    with TemporaryDirectory(dir=skins.SERVER, prefix=".rig-") as tmp:
        base = Path(tmp) / "model"
        base.mkdir()
        manifest = base / ("avatar" + EXT)
        manifest.write_bytes(raw)
        for ref, cap in targets.items():
            limit = min(cap, remaining)
            data = read(ref, limit)
            if not data or len(data) > limit:
                raise ValueError("资源为空或模型解压后超过 512 MB。")
            remaining -= len(data)
            lower = ref.lower()
            if lower.endswith(".json"):
                _json(data)
            if lower.endswith(".moc3") and (data[:4] != b"MOC3" or len(data) < 64 or not 1 <= data[4] <= 6):
                raise ValueError("模型损坏或 Cubism 版本暂不支持。")
            if lower.endswith(".png") and not data.startswith(b"\x89PNG\r\n\x1a\n"):
                raise ValueError("纹理不是有效的 PNG。")
            out = base / ref
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(data)
            digest.update(hashlib.sha256(data).digest())
        skins.files(manifest)
        uid = "skin_" + digest.hexdigest()[:24]
        item = {
            "name": uid, "imported": True, "label": filename[:-len(EXT)][:48] or "新立绘",
            "url": f"/live2d-models/{uid}/{manifest.name}", "kScale": 1.0,
            "initialXshift": 0, "initialYshift": 0, "kXOffset": 1150,
            "idleMotionGroupName": next((g for g in groups if g.lower() == "idle"), ""),
            "emotionMap": emotions, "tapMotions": {},
            "touch": {zone: group if groups.get(group) else ""
                      for zone, group in (("head", "TapHead"), ("body", "TapBody"))},
        }
        with write_lock(skins.SERVER / "characters" / "import"):
            entries = skins.read(skins.MANIFEST)
            if any(row["name"] == uid for row in entries):
                return {"model": uid, "reused": True}
            folder = dest / uid
            base.rename(folder)
            try:
                skins.save([*entries, item])
            except Exception:
                shutil.rmtree(folder)
                raise
        return {"model": uid, "reused": False}
