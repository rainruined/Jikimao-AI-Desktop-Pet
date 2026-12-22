"""Validate Cubism runtime references before indexing, installing or selecting a skin."""
import json
import math
import os
from pathlib import Path

from .memory_scope import atomic_write

SERVER = Path(__file__).resolve().parents[2]
MANIFEST = SERVER / "model_dict.json"
CHOICE = SERVER / "skin.local.json"
PRESETS = {"big": .4, "normal": .3, "small": .22, "tiny": .16}


# This entry belongs only in the redistributable bundle. Existing wardrobes
# keep their own defaults. No path from the manifest is evaluated as code.
ORBIT_NAME = "jikimao_orbit"
ORBIT_URL = "builtin:orbit"
OWNER_NAME = "jikimao"
# Storage IDs are shared with legacy selections, model transforms and reactions.
_OUTFITS = {"StarCat_Reactions": (0, "常态"), "jikimao": (1, "Q 版"), ORBIT_NAME: (2, "轻量版")}
_OLD_OWNER_NAMES = {"", "极其猫", "gemini chan", "starcat", "starcat_reactions", OWNER_NAME}


def owner_name(name):
    """Keep an explicitly named owner while retiring historical stock labels."""
    value = name.strip() if isinstance(name, str) else ""
    return OWNER_NAME if value.casefold() in _OLD_OWNER_NAMES else value


def with_outfit(item):
    """Present existing manifests without migrating their IDs or editing files."""
    name = item.get("name")
    if item.get("imported") or name not in _OUTFITS or (name == ORBIT_NAME and not is_orbit(item)):
        return item
    order, label = _OUTFITS[name]
    outfit = {**item.get("outfit", {}), "group": OWNER_NAME, "title": OWNER_NAME,
              "label": label, "order": order}
    return {**item, "outfit": outfit, "label": label, "description": f"{OWNER_NAME}（{label}）"}


def orbit_model():
    """The pre-rendered Q outfit keeps the bundled model's existing storage ID."""
    faces = ("自然", "微笑", "生气", "惊讶", "眯眼笑", "困倦", "害羞", "难过", "星星眼", "眨眼", "思考")
    return with_outfit({
        "name": ORBIT_NAME, "url": ORBIT_URL,
        "kScale": .30, "initialXshift": 0, "initialYshift": 0, "kXOffset": 0,
        "emotionMap": {"neutral": 0, "smile": 1, "anger": 2, "surprise": 3, "joy": 4,
                       "sleepy": 5, "blush": 6, "sadness": 7, "star": 8, "wink": 9, "think": 10},
        "expressions": [{"index": i, "name": name} for i, name in enumerate(faces)],
        "motionGroups": ["摸摸头", "轻轻跳", "挥爪", "甩尾巴", "打瞌睡", "回到待机"],
        "touch": {"head": "摸摸头", "body": "轻轻跳"},
    })


def is_orbit(item):
    return (item.get("name") == ORBIT_NAME and item.get("url") == ORBIT_URL
            and not item.get("imported"))


def mark_gemini_outfit(entry):
    """Both Gemini exports retain stable storage names and one shared wardrobe."""
    entry.update(with_outfit(entry))


def read(path):
    return json.loads(path.read_text("utf-8-sig"))


def manifest_path(base, item):
    base = base.resolve()
    path = (base / item["url"].lstrip("/")).resolve()
    if not path.is_relative_to(base / "live2d-models") or not path.name.endswith(".model3.json"):
        raise ValueError("模型清单中的相对路径无效。")
    return path


def files(model):
    refs = read(model)["FileReferences"]
    if not refs.get("Textures") or not refs.get("Moc"):
        raise ValueError("缺少模型或纹理。")
    paths = [refs[k] for k in ("Moc", "Physics", "Pose", "DisplayInfo", "UserData") if refs.get(k)]
    paths.extend(refs["Textures"])
    paths.extend(item["File"] for item in refs.get("Expressions", []))
    for group in refs.get("Motions", {}).values():
        for item in group:
            paths.append(item["File"])
            if item.get("Sound"):
                paths.append(item["Sound"])
    checked = [model]
    for ref in paths:
        file = (model.parent / ref).resolve()
        if (not file.is_relative_to(model.parent.resolve()) or not file.is_file()
                or file.suffix.lower() not in {".moc3", ".json", ".png", ".wav", ".mp3"}
                or not file.stat().st_size):
            raise ValueError(f"缺失或不支持的运行文件 {ref}")
        checked.append(file)
    return list(dict.fromkeys(checked))


def check_artwork(manifest):
    # Imported files can be moved or damaged after installation. Check the
    # manifest, references and the same file signatures used by the importer.
    doc = read(manifest)
    refs = doc["FileReferences"]
    if (doc.get("Version") != 3 or not refs["Moc"].lower().endswith(".moc3")
            or not isinstance(refs["Textures"], list)
            or any(not texture.lower().endswith(".png") for texture in refs["Textures"])):
        raise ValueError
    for path in files(manifest):
        suffix = path.suffix.lower()
        if suffix == ".moc3":
            with path.open("rb") as stream:
                header = stream.read(64)
            if len(header) < 64 or header[:4] != b"MOC3" or not 1 <= header[4] <= 6:
                raise ValueError
        elif suffix == ".png":
            with path.open("rb") as stream:
                if stream.read(8) != b"\x89PNG\r\n\x1a\n":
                    raise ValueError
        elif suffix == ".json" and path != manifest and not isinstance(read(path), dict):
            raise ValueError


def saved_choice():
    """Return a validated explicit selection, distinct from the fallback outfit."""
    try:
        name = read(CHOICE)["name"]
        item = next(row for row in read(MANIFEST) if row["name"] == name)
        if not is_orbit(item):
            files(manifest_path(SERVER, item))
        return name
    except (ValueError, KeyError, OSError, StopIteration, TypeError):
        return None


def live2d_default(entries, *, verify=False):
    """Preserve the local Live2D default when an update adds the lightweight form."""
    available = {item["name"]: item for item in entries if not item.get("imported")}
    # The public manifest and installer both start with the full-size model.
    # A saved outfit always wins in preferred() and in an existing profile.
    order = ("StarCat_Reactions", "jikimao") if os.getenv("JIKIMAO_PORTABLE") == "1" else ("jikimao", "StarCat_Reactions")
    for name in order:
        if name not in available:
            continue
        if verify:
            try:
                files(manifest_path(SERVER, available[name]))
            except (ValueError, KeyError, OSError, TypeError, AttributeError):
                continue
        return name
    return None


def preferred():
    chosen = saved_choice()
    if chosen:
        return chosen
    try:
        entries = read(MANIFEST)
        if is_orbit(entries[0]):
            return live2d_default(entries, verify=True) or ORBIT_NAME
        return live2d_default(entries) or "jikimao"
    except (ValueError, KeyError, OSError, IndexError, TypeError, AttributeError):
        pass
    return "jikimao"


def select(name):
    atomic_write(CHOICE, json.dumps({"name": name}, ensure_ascii=False))


def save(entries):
    atomic_write(MANIFEST, json.dumps(entries, ensure_ascii=False, indent=2) + "\n")


def register():
    entries = read(MANIFEST) if MANIFEST.exists() else []
    names = {row["name"] for row in entries}
    known = {manifest_path(SERVER, row) for row in entries if not is_orbit(row)}
    added = []
    for path in sorted((SERVER / "live2d-models").rglob("*.model3.json")):
        if path.resolve() in known:
            continue
        url = "/" + path.relative_to(SERVER).as_posix()
        files(manifest_path(SERVER, {"url": url}))
        refs = read(path)["FileReferences"]
        name = base = path.name[:-len(".model3.json")]
        index = 1
        while name in names:
            index += 1
            name = f"{base}_{index}"
        names.add(name)
        groups = refs.get("Motions", {})
        entries.append({
            "name": name, "description": "", "url": url, "kScale": .5,
            "initialXshift": 0, "initialYshift": 0, "kXOffset": 1150,
            "idleMotionGroupName": "Idle" if "Idle" in groups else next(iter(groups), ""),
            "emotionMap": {item.get("Name") or f"expr_{i}": i for i, item in enumerate(refs.get("Expressions", []))},
            "tapMotions": {item["Name"]: {"": 1} for item in read(path).get("HitAreas", []) if item.get("Name")},
        })
        added.append(name)
    if added:
        save(entries)
    return added


def adjust(name, scale=None, x=None, y=None):
    entries = read(MANIFEST)
    item = next((row for row in entries if row["name"] == name), None)
    if not item:
        raise ValueError("未登记此模型。")
    change = {"kScale": scale, "initialXshift": x, "initialYshift": y}
    for key, value in change.items():
        if value is not None:
            if not math.isfinite(value) or (key == "kScale" and not 0 < value <= 10):
                raise ValueError("无效的缩放或位置。")
            item[key] = value
    if any(v is not None for v in change.values()):
        save(entries)
    return {k: item.get(k) for k in change}
