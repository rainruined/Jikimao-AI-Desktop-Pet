"""Manage runtime skins locally. No credentials, network or editing files needed."""
from pathlib import Path
import argparse
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "body/jikimao-server/src"))
from jikimao_server import skin_library as skins  # noqa: E402


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("check", "add", "adjust", "select"), default="check", nargs="?")
    parser.add_argument("--name", default=skins.preferred())
    size = parser.add_mutually_exclusive_group()
    size.add_argument("--scale", type=float)
    size.add_argument("--preset", choices=skins.PRESETS)
    parser.add_argument("--x", type=float)
    parser.add_argument("--y", type=float)
    args = parser.parse_args()
    entries = [skins.with_outfit(item) for item in skins.read(skins.MANIFEST)] if skins.MANIFEST.exists() else []
    labels = {item["name"]: item.get("label") or item["name"] for item in entries}
    if args.name not in labels:
        matches = [key for key, label in labels.items() if label == args.name]
        if len(matches) == 1:
            args.name = matches[0]
    if args.action == "add":
        print("新增模型", skins.register())
    elif args.action == "adjust":
        print(skins.adjust(args.name, skins.PRESETS.get(args.preset, args.scale), args.x, args.y))
    else:
        known = {}
        for item in entries:
            if skins.is_orbit(item):
                print(labels[item["name"]], "内置形态")
                continue
            model = skins.manifest_path(skins.SERVER, item)
            print(labels[item["name"]], len(skins.files(model)), "个运行文件")
            known[model] = item["name"]
        for model in (skins.SERVER / "live2d-models").rglob("*.model3.json"):
            if model.resolve() not in known:
                print("未登记", model.name, len(skins.files(model)), "个运行文件")
        if args.action == "select":
            if args.name not in labels:
                parser.error("请先登记模型")
            skins.select(args.name)
            print("下次启动使用", labels[args.name])


if __name__ == "__main__":
    main()
