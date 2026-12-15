"""安装 jikimao 的常态立绘，沿用同一角色的记忆。"""
import argparse
from datetime import datetime
import filecmp
import json
from pathlib import Path
import shutil
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "body/jikimao-server/src"))
from jikimao_server import skin_library as skins  # noqa: E402

NAME = "StarCat_Reactions"
# Preserve the original Gemini Chan expression numbers used by cached touch audio.
EXPRESSIONS = (
    ("neutral", "00_Default"), ("smile", "01_Closed_Smile"), ("smirk", "02_Grin"),
    ("surprise", "03_Surprised_O"), ("joy", "04_Happy_Closed"), ("sleepy", "05_Sleepy"),
    ("star", "06_Star_Eyes"), ("fear", "07_Tears"), ("sadness", "08_Sad"),
    ("disgust", "09_Stunned_Estelle"), ("anger", "10_Jealous_Pout"),
    ("wink_r", "11_Wink_R"), ("wink_l", "12_Wink_L"), ("cheek", "13_Signature_CheekPoke"),
)
MOTIONS = {"Idle", "TapHead", "TapBody", "Showcase", "Transitions", "Reach", "Jealous", "ReachWink", "Wave"}


def profile(model):
    data = skins.read(model)
    refs = data["FileReferences"]
    if not MOTIONS.issubset(refs.get("Motions", {})):
        raise ValueError("jikimao 常态的动作组不完整")
    expressions = refs["Expressions"]
    if [ex["Name"] for ex in expressions] != [name for _, name in EXPRESSIONS]:
        raise ValueError("表情名称或顺序发生变化，请同步检查语音表情编号")
    # Only apply changes relative to neutral, leaving idle blinks, gaze and poses intact.
    poses = []
    for ex in expressions:
        params = skins.read(model.parent / ex["File"])["Parameters"]
        if not params or any(p.get("Blend") != "Overwrite" for p in params):
            raise ValueError("此配置要求绝对值表情参数")
        poses.append({p["Id"]: p["Value"] for p in params})
    result = {
        "name": NAME,
        "url": f"/live2d-models/{NAME}/{model.name}",
        "kScale": .18, "initialXshift": 0, "initialYshift": 0, "kXOffset": 0,
        "idleMotionGroupName": "Idle",
        "emotionMap": {key: i for i, (key, _) in enumerate(EXPRESSIONS)},
        "tapMotions": {area["Id"]: {"Tap" + area["Name"]: 1} for area in data["HitAreas"]},
        "reactionProfile": "starcat",
        "motionGroups": list(refs["Motions"]),
        "expressionOverrides": [
            {k: v for k, v in pose.items() if v != poses[0].get(k, 0)} for pose in poses
        ],
    }
    skins.mark_gemini_outfit(result)
    return result


def _replace(model, assets, dest, existing):
    """Stage and verify the complete runtime before archiving the previous release."""
    runtime = (ROOT / ".runtime").resolve()
    if (dest != (skins.SERVER / "live2d-models" / NAME).absolute()
            or not dest.is_dir() or not runtime.is_relative_to(ROOT)):
        raise ValueError("模型目录不符合预期，更新已停止")
    backup = runtime / "rig-backups" / datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    if not backup.resolve().is_relative_to(runtime):
        raise ValueError("备份路径不符合预期")
    backup.mkdir(parents=True)
    (backup / "entry.local.json").write_text(json.dumps(existing, ensure_ascii=False, indent=2), "utf-8")
    with tempfile.TemporaryDirectory(dir=runtime) as tmp:
        folder = Path(tmp) / NAME
        for path in assets:
            target = folder / path.relative_to(model.parent)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, target)
            if not filecmp.cmp(path, target, shallow=False):
                raise ValueError("导出文件发生变化，请稍后重试")
        if len(skins.files(folder / model.name)) != len(assets):
            raise ValueError("暂存资源不完整")
        dest.rename(backup / NAME)
        try:
            folder.rename(dest)
        except BaseException:
            (backup / NAME).rename(dest)
            raise
    print("旧版立绘备份", backup)
    return backup


def install(source, select=False, update=False):
    model = source.resolve()
    if model.is_dir():
        found = list(model.rglob(NAME + ".model3.json"))
        if len(found) != 1:
            raise ValueError("请选择只包含一套 jikimao 常态立绘的导出目录")
        model = found[0].resolve()
    if model.name != NAME + ".model3.json":
        raise ValueError("请选择 jikimao 常态立绘原始的 .model3.json 文件")
    assets = skins.files(model)
    entry = profile(model)
    dest = skins.manifest_path(skins.SERVER, entry).parent
    entries = skins.read(skins.MANIFEST) if skins.MANIFEST.exists() else []
    existing = next((e for e in entries if e["name"] == NAME or e["url"] == entry["url"]), None)
    if existing:
        if existing["url"] != entry["url"] or existing["name"] != NAME:
            raise ValueError("已有同名或相同路径的其他立绘")
        for k in ("kScale", "initialXshift", "initialYshift"):
            if k in existing:
                entry[k] = existing[k]
    backup = None
    if dest.exists():
        for path in assets:
            target = (dest / path.relative_to(model.parent)).resolve()
            if not target.is_relative_to(dest) or not target.is_file() or not filecmp.cmp(path, target, shallow=False):
                if not update or not existing or existing.get("reactionProfile") != "starcat":
                    raise ValueError("已有不同内容，更新常态立绘时可使用 --update 备份旧版再替换")
                backup = _replace(model, assets, dest, existing)
                break
    else:
        dest.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
            folder = Path(tmp) / NAME
            for path in assets:
                target = folder / path.relative_to(model.parent)
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(path, target)
            skins.files(folder / model.name)
            folder.rename(dest)
    if existing is None:
        entries.append(entry)
    else:
        existing.update(entry)
    # Keep the original storage keys for per-outfit transforms and cached expressions.
    for row in entries:
        if row["name"] == "jikimao":
            skins.mark_gemini_outfit(row)
    try:
        skins.save(entries)
    except BaseException:
        if backup:
            dest.rename(backup / "uncommitted")
            (backup / NAME).rename(dest)
        raise
    if select:
        skins.select(NAME)
    preferred = skins.preferred()
    label = next((r.get("description") or preferred for r in entries if r["name"] == preferred), preferred)
    print(entry["description"], len(assets), "个运行文件，当前首选", label)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("--select", action="store_true")
    parser.add_argument("--update", action="store_true", help="保留上版备份并更新已安装的常态立绘")
    args = parser.parse_args()
    install(args.source, args.select, args.update)
