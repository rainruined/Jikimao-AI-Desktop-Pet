"""Offline test on a new, disposable application copy. No access to the live desktop."""
import argparse
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import time



def synthetic_diary(target):
    """Offline fixture for strict date selection and conversation boundaries."""
    import sqlite3
    from datetime import datetime, timedelta
    from contextlib import closing
    path = target / "记忆/watch.sqlite3"
    path.parent.mkdir()
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE sessions(id TEXT PRIMARY KEY,started REAL,day TEXT,title TEXT,"
                   "title_key TEXT,episode INTEGER,excerpts TEXT,notes TEXT)")
        db.execute("CREATE INDEX by_time ON sessions(started DESC)")
        db.execute("CREATE INDEX by_title ON sessions(title_key,started DESC)")
        for idx, title in enumerate(["风铃岛便利店", "青椒三明治计划"]):
            stamp = datetime.now().replace(hour=19, minute=30) - timedelta(days=1 + idx)
            raw = {"scenes": [{"id": 1, "text": "[19:30] 小羽撑着伞，决定去找队友。"}],
                   "user": [{"id": 1, "speaker": "user", "text": "想给她一把伞。" if not idx else "另一场的对白只在前天出现。"}]}
            db.execute("INSERT INTO sessions VALUES (?,?,?,?,?,?,?,?)",
                       (str(idx+1) * 32, stamp.timestamp(), stamp.date().isoformat(), title, title, 5,
                        json.dumps(raw, ensure_ascii=False), "[]"))


def probe(folder, personal=False, *, simulate_missing_asr=False, create_role=False, install_language=None):
    if install_language and (install_language not in ("zh", "en", "ja", "ko")
                             or personal or simulate_missing_asr or create_role):
        raise ValueError("The install-language probe needs a clean public installation.")
    target = folder.resolve(strict=True)
    if (target / ".runtime").exists() or (target / "记忆").exists() or (target / "body/jikimao-server/chat_history/history.sqlite3").exists():
        raise RuntimeError("The test requires a fresh copy without an active profile.")
    if not (target / "test-only.fixture").is_file():
        raise RuntimeError("Missing staging marker. Never point at a user's installed app.")
    # Mirror the installer marker on any host locale. Do not seed UI storage.
    (target / "tools/ui-language.txt").write_bytes((install_language or "zh").encode("ascii"))
    app = target / "client/resources/app"
    renderer = app / "dist/index.html"
    main = app / "electron/main.cjs"
    root = app / "portable.cjs"
    settings = target / "body/jikimao-server/conf.yaml"
    # This isolated copy must not query the host's current player sessions.
    music = target / "body/jikimao-server/src/jikimao_server/desktop_controls/music.py"
    with music.open("a", encoding="utf8") as out:
        out.write("\n\ndef music_status():\n    return None\n\ndef playback_active():\n    return False\n")
    before = settings.read_bytes()
    # Only change UI visibility and simulated input in this disposable copy.
    if simulate_missing_asr:
        engine = target / "python/Lib/site-packages/sherpa_onnx/__init__.py"
        assert engine.is_file()
        engine.write_text('raise ImportError("simulated unavailable library")\n', encoding="utf8")
    original = main.read_text("utf8")
    assert "win.showInactive()" in original and "  createTray();" in original
    assert "desktopCapturer.getSources(" in original
    # Never ask Electron for actual window titles, display sources or thumbnails.
    original = original.replace("desktopCapturer.getSources(", "probeSources(")
    original += "\nasync function probeSources() { globalThis.__probeSources = true; return []; }\n"
    original = original.replace("win.showInactive()", "void 0").replace("  createTray();", "")
    original = original.replace("function startOptionalTopGuard() {", "function startOptionalTopGuard() {return;")
    original += "\nglobalThis.__probeMouseMode = () => inputPolicy;\n"
    main.write_text(original, encoding="utf8")
    shutil.copyfile(Path(__file__).with_name("probe.cjs"), app / "probe.cjs")
    root.write_text('require("./probe.cjs");\n' + root.read_text("utf8"), encoding="utf8")
    # Keep the installer's microphone preference. Count and reject requests
    # without ever handing a stream or device list to the disposable renderer.
    html = renderer.read_text("utf8")
    if html.count("<head>") != 1:
        raise RuntimeError("Cannot install offline media guards before renderer startup.")
    renderer.write_text(html.replace(
        "<head>", """<head><script>
window.__captureCalls=0;
window.__earlyMic=false;
window.__screenCalls=0;
Object.defineProperties(navigator.mediaDevices,{
  getUserMedia:{value:async options=>{
    if (options?.audio && !options.video) {
      window.__captureCalls++;
      if (localStorage.getItem("jikimao.welcome.v1")!=="done") window.__earlyMic=true;
    } else window.__screenCalls++;
    throw new Error("device access disabled in fixture");
  }},
  getDisplayMedia:{value:async()=>{window.__screenCalls++;throw new Error("display disabled in fixture")}},
  enumerateDevices:{value:async()=>[]}
});
</script>"""), encoding="utf8")
    ui = target / ".runtime"
    ui.mkdir()
    if create_role:
        # A disposable copy exercises the real import path. No personal artwork
        # or system picker is ever accessed by the test.
        fixture = ui / "fixture"
        shutil.copytree(target / "body/jikimao-server/live2d-models/jikimao", fixture)
        model, = fixture.glob("*.model3.json")
        model.rename(fixture / "星羽.model3.json")
    synthetic_diary(target)
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith((
        "JIKIMAO_", "PYTHON", "ELECTRON_", "NODE_", "GEMINI_", "XAI_", "OPENAI_", "VITE_", "PET_"))}
    env.update(JKM_CHECK_FAULT="1" if simulate_missing_asr else "0", PATH=os.pathsep.join((os.environ["SYSTEMROOT"]+"/System32", os.environ["SYSTEMROOT"])),
               JKM_CHECK_MIC="1" if (target / "tools/start-mic.flag").exists() else "0",
               JKM_CHECK_VARIANT="personal" if personal else "public",
               GEMINI_API_KEY="fake-do-not-inherit", APPDATA=str(ui), LOCALAPPDATA=str(ui))
    env["JKM_CHECK_LANGUAGE"] = install_language or ""
    phases = ("create", "restore") if create_role else ("standard",)
    for phase in (("locale",) if install_language else phases):
        env["JKM_CHECK_FLOW"] = phase
        run_desktop(target, ui, env, settings, before)
        (ui / "probe.json").rename(ui / ("probe-" + phase + ".json"))
    marker = ui / "probe-marker.txt"
    fake = marker.read_text("utf8")
    for base in (ui, target / "记忆", target / "body/jikimao-server"):
        for path in base.rglob("*"):
            if path == marker or not path.is_file() or path.suffix in (".onnx", ".moc3", ".png", ".gguf", ".vvm"):
                continue
            data = path.read_bytes()
            if fake.encode() in data or fake.encode("utf-16-le") in data:
                raise RuntimeError(f"Unexpected credential persistence in {path.relative_to(target)}")
    marker.unlink()
    print("Standalone entry passed. Backend closed. No plaintext test credential retained.", flush=True)


def run_desktop(target, ui, env, settings, before):
    subprocess.run([str(target/"极其猫.exe")], cwd=target, env=env, timeout=12, check=True,
                   creationflags=subprocess.CREATE_NO_WINDOW)
    result = ui / "probe.json"
    until = time.monotonic()+235
    while not result.exists() and time.monotonic()<until:
        time.sleep(.25)
    if not result.exists():
        raise RuntimeError("Timed out waiting for the isolated desktop check")
    time.sleep(1.0)
    outcome = json.loads(result.read_text("utf8"))
    print(json.dumps(outcome, ensure_ascii=False), flush=True)
    if (ui / "startup-error.txt").is_file():
        print("Startup error", (ui / "startup-error.txt").read_text()[:90])
    assert outcome["status"] == 0, "Isolated release test failed"
    for i in range(40):
        with socket.socket() as sock:
            sock.settimeout(0.1)
            if sock.connect_ex(("127.0.0.1", outcome["port"])):
                break
        time.sleep(.2)
    else:
        raise RuntimeError("Bundled backend did not stop with its desktop")
    assert settings.read_bytes() == before


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("directory", type=Path)
    p.add_argument("--personal", action="store_true")
    p.add_argument("--simulate-missing-asr", action="store_true")
    p.add_argument("--create-role", action="store_true")
    p.add_argument("--install-language", choices=("zh", "en", "ja", "ko"))
    args = p.parse_args()
    probe(args.directory, args.personal, simulate_missing_asr=args.simulate_missing_asr,
          create_role=args.create_role, install_language=args.install_language)
