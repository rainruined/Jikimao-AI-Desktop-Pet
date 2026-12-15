"""Stage a Windows developer preview with local runtime files, never profile content."""
import argparse
import json
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SERVER = ROOT / "body" / "jikimao-server"
FRONT = ROOT / "frontend-app"
CLIENT = ROOT / "client"


def copy_tree(source, dest, allowed):
    for path in source.rglob("*"):
        if not path.is_file() or path.is_symlink() or path.suffix.lower() not in allowed:
            continue
        target = dest / path.relative_to(source)
        target.parent.mkdir(exist_ok=True, parents=True)
        shutil.copyfile(path, target)


def put_json(path, data):
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def main():
    args = argparse.ArgumentParser()
    args.add_argument("installed_root", type=Path)
    installed = args.parse_args().installed_root.resolve()
    if installed == ROOT or not (FRONT / "dist" / "index.html").is_file():
        raise SystemExit("Use an existing installation as input and build the frontend first.")
    original = installed / "body" / "jikimao-server"
    runtime = installed / "client"
    python = original / ".venv" / "Scripts" / "python.exe"
    if not (runtime / "jikimao-pet.exe").is_file() or not python.is_file():
        raise SystemExit("Could not find the local Electron or Python runtime.")
    for directory in ("avatars", "generated-images", "backgrounds", "characters", "cache", "frontend"):
        (SERVER / directory).mkdir(exist_ok=True)
    copy_tree(original / "upgrade_codes", SERVER / "upgrade_codes", {".py"})
    copy_tree(original / "web_tool", SERVER / "web_tool", {".css", ".js", ".html", ".ico"})
    copy_tree(original / "models", SERVER / "models", {".onnx", ".txt", ".md"})
    from import_local_assets import GEMINI_EXPORTS, guard, stage_models
    stage_models(original)
    model = SERVER / GEMINI_EXPORTS["jikimao"]
    if not model.exists():
        raise SystemExit("缺少 jikimao 的 Q 版立绘。")
    for license_file in (original / "models").rglob("LICENSE"):
        target = SERVER / "models" / license_file.relative_to(original / "models")
        target.parent.mkdir(exist_ok=True, parents=True)
        shutil.copyfile(license_file, target)
    CLIENT.mkdir(exist_ok=True)
    for file in runtime.iterdir():
        if file.is_file() and (file.suffix in (".dll",".bin",".dat",".pak") or file.name in
                ("jikimao-pet.exe", "vk_swiftshader_icd.json", "LICENSE.electron.txt", "LICENSES.chromium.html")):
            shutil.copyfile(file, CLIENT / file.name)
    copy_tree(runtime / "locales", CLIENT / "locales", {".pak"})
    app = CLIENT / "resources" / "app"
    app.mkdir(exist_ok=True, parents=True)
    put_json(app / "package.json", {"name":"jikimao-preview","main":"./electron/main.cjs","version":"0.1.0"})
    copy_tree(FRONT / "electron", app / "electron", {".cjs"})
    copy_tree(FRONT / "resources", app / "resources", {".ico", ".png"})
    public = {".html", ".png", ".js", ".css", ".wasm", ".onnx", ".svg", ".woff2"}
    for dest in (app / "dist", SERVER / "frontend"):
        copy_tree(FRONT / "dist", dest, public)
    # Never import the original launcher, original stop hooks, OAuth processes, or MCP settings.
    services = [{
        "id": "backend", "label": "jikimao 开发版", "port": 12493, "timeoutSec": 90,
        "exe": str(python), "cwd": str(SERVER),
        "args": ["-B", str(ROOT / "tools" / "preview_server.py"), str(original / "conf.yaml")],
        "env": {"PYTHONUTF8":"1","PYTHONDONTWRITEBYTECODE":"1"}
    }]
    voice = installed.parent / "voicevox" / "windows-directml" / "run.exe"
    if voice.is_file():
        services.insert(0, {
            "id": "voicevox", "label": "VOICEVOX", "preferGPU": True, "port": 50021,
            "exe": str(voice), "cwd": str(voice.parent), "timeoutSec": 90,
            "args": ["--host", "127.0.0.1", "--port", "50021", "--cpu_num_threads", "5"]
        })
    put_json(CLIENT / "launcher.json", {"services": services, "topGuard": guard(python)})
    put_json(SERVER / "mcp_servers.json", {"mcp_servers": {"jikimao": {
        "command": str(python), "args": ["-B", str(ROOT / "tools" / "preview_tools.py")],
        "cwd":str(SERVER),
    }}})
    print("Staged preview in", ROOT)


if __name__ == "__main__":
    main()
