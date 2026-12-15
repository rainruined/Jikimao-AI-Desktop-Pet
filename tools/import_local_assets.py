"""Optional, additive import of local runtime data. Never include private files in Git."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import sys

ROOT = Path(__file__).resolve().parents[1]
SERVER = ROOT / "body/jikimao-server"
sys.path.insert(0, str(SERVER / "src"))
from jikimao_server import skin_library as skins  # noqa: E402
from jikimao_server.memory_scope import atomic_write  # noqa: E402


def copy_once(src, dest):
    if dest.exists():
        if src.read_bytes() != dest.read_bytes():
            print("保留本机已修改的文件", dest.suffix)
        return 0
    if not dest.resolve().is_relative_to(ROOT):
        raise ValueError("目标路径超出开发目录。")
    dest.parent.mkdir(parents=True, exist_ok=True)
    with src.open("rb") as incoming, dest.open("xb") as out:
        shutil.copyfileobj(incoming, out)
    shutil.copystat(src, dest)
    return 1


# Automatic staging may only restore these two exports. Keep personal imports,
# model adjustments and the current outfit selection under the studio's control.
GEMINI_EXPORTS = {
    "jikimao": "live2d-models/jikimao/Gemini_Chan.model3.json",
    "StarCat_Reactions": "live2d-models/StarCat_Reactions/StarCat_Reactions.model3.json",
}


def stage_models(original):
    entries = skins.read(skins.MANIFEST) if skins.MANIFEST.is_file() else []
    known = {row["name"]: row for row in entries}
    count = 0
    for entry in skins.read(original / "model_dict.json"):
        name = entry["name"]
        if name not in GEMINI_EXPORTS or entry.get("url", "").lstrip("/") != GEMINI_EXPORTS[name]:
            continue
        if name in known and known[name]["url"].lstrip("/") != GEMINI_EXPORTS[name]:
            continue
        model = skins.manifest_path(original, entry)
        if not model.is_file():
            continue
        for file in skins.files(model):
            count += copy_once(file, SERVER / file.relative_to(original))
        skins.files(skins.manifest_path(SERVER, entry))
        if name not in known:
            skins.mark_gemini_outfit(entry)
            entries.append(entry)
            known[name] = entry
    if not skins.MANIFEST.exists() or len(entries) != len(skins.read(skins.MANIFEST)):
        skins.save(entries)
    return count


def guard(python):
    return {"script": str(ROOT / "tools/keep_on_top.py"), "python": str(python)}


def migrate(installed):
    original = installed / "body/jikimao-server"
    if installed == ROOT or not (original / "model_dict.json").is_file():
        raise ValueError("请选择原版安装目录。")
    print("新增模型运行文件", stage_models(original))
    for name in ("摸头台词.txt", "读音修正.txt"):
        if (installed / name).is_file():
            print(name, copy_once(installed / name, ROOT / name))
    count = 0
    folder = SERVER / "generated-images"
    for source in (original / "generated-images", installed / "生成的图"):
        for image in source.glob("*"):
            if image.is_symlink() or not image.is_file() or not re.fullmatch(
                    r"\d{8}_\d{6}\.(?:png|jpg|jpeg|webp)", image.name):
                continue
            dest = folder / image.name
            if dest.exists() and dest.read_bytes() != image.read_bytes():
                from jikimao_server.companion_images import DEFAULT_ROLE, _tag
                digest = hashlib.sha256(image.read_bytes()).hexdigest()[:32]
                dest = folder / f"{image.stem}_{_tag(DEFAULT_ROLE)}_{digest}{image.suffix}"
            count += copy_once(image, dest)
    print("新增图库文件", count)
    launcher = ROOT / "client/launcher.json"
    config = skins.read(launcher)
    python = original / ".venv/Scripts/python.exe"
    if not python.is_file() or not (ROOT / "tools/keep_on_top.py").is_file():
        raise FileNotFoundError("置顶组件不完整。")
    if config.get("topGuard") != guard(python):
        config["topGuard"] = guard(python)
        atomic_write(launcher, json.dumps(config, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("installed_root", type=Path)
    migrate(parser.parse_args().installed_root.resolve())
