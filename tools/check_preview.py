"""Offline package check. No desktop, microphone, CLI, account or API access."""
import hashlib
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
SERVER = ROOT / "body" / "jikimao-server"
APP = ROOT / "client" / "resources" / "app"


def verify():
    if not (ROOT / "client" / "jikimao-pet.exe").is_file():
        raise RuntimeError("Missing executable")
    for folder in ("electron", "dist", "resources"):
        src = ROOT / "frontend-app" / folder
        for file in src.rglob("*"):
            if file.is_file():
                other = APP / folder / file.relative_to(src)
                if hashlib.sha256(file.read_bytes()).digest() != hashlib.sha256(other.read_bytes()).digest():
                    raise RuntimeError(f"Out of date file {other}")
    for path in (APP / "dist", SERVER / "frontend"):
        html = (path / "index.html").read_text("utf-8")
        for asset in re.findall(r'(?:src|href)="\.?/([^"]+)"', html):
            if not (path / asset).is_file():
                raise RuntimeError(f"Missing {asset}")
    sys.path.insert(0, str(SERVER / "src"))
    from jikimao_server import skin_library as library
    paths = []
    entries = library.read(library.MANIFEST)
    available = {item["name"] for item in entries}
    if "jikimao" not in available or library.preferred() not in available:
        raise RuntimeError("缺少 jikimao 的 Q 版立绘或选中的启动形态。")
    for item in entries:
        path = library.manifest_path(SERVER, item)
        paths.extend(library.files(path))
        if item.get("reactionProfile") == "starcat":
            for dist in (APP / "dist", SERVER / "frontend"):
                if b"MocVersion_53" not in (dist / "libs/live2dcubismcore.min.js").read_bytes():
                    raise RuntimeError("jikimao 常态需要 Cubism Core for Web 5.3。请参阅 docs/extensions.md")
    if not paths or any(p.suffix.lower() in {".psd", ".psb"} for p in (SERVER / "live2d-models").rglob("*")):
        raise RuntimeError("Missing runtime assets or unexpected source art")
    config = json.loads((ROOT / "client/launcher.json").read_text("utf-8"))
    if {x["id"] for x in config["services"]} - {"backend", "voicevox"} or "stopHook" in config:
        raise RuntimeError("Unexpected automatic startup or shutdown item")
    guard = config.get("topGuard", {})
    if (guard.get("script") != str(ROOT / "tools/keep_on_top.py")
            or not Path(guard["script"]).is_file() or not Path(guard.get("python", "")).is_file()):
        raise RuntimeError("Missing fullscreen guard")
    if not all(Path(x["exe"]).is_file() for x in config["services"]):
        raise RuntimeError("Missing local service executable")
    print(f"Preview assets OK. {len(entries)} skins, {len(paths)} runtime files and both desktop modes present.")


if __name__ == "__main__":
    verify()
