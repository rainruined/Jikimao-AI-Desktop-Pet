
"""Build locally from explicitly selected runtime files. Never use an installed persona or keys."""
import argparse
import base64
import hashlib
from importlib import metadata
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import zipfile

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

ROOT = Path(__file__).resolve().parents[2]
SERVER = ROOT / "body" / "jikimao-server"
FRONT = ROOT / "frontend-app"
VERSION = "0.3.9"
ELECTRON = "45.7.0"
ELECTRON_SHA256 = "911cf1d9f6f0af55971f53a3e316b5c22706eaba6c54095f976446932c3cfd82"
NSIS_SHA256 = "ba63dffc4410ee89193e1cb5a41989991bd77c61068da17e3156d136b7b0b3d8"
ATTRIBUTIONS = {
    "loguru.txt": "b35d026cc7aca9d5859a02eb87ddf7a386a24c986838651bd1f283f94e003327",
    "onnxruntime.txt": "2f07c72751aed99790b8a4869cf2311df85a860b22ded05fa22803587a48922c",
    "vad-web.txt": "239ebca4207803d3507124517c0dd6324c0d5cf73e1c486ade16bac1788f4a79",
    "colord.txt": "7613d4594ee8b6163926af3435dae61c9e3d5a27cd137bd76a543ba40002d8fc",
    "FunASR.txt": "7dba975a2069691db4992b0592d70828b330d2f8a30a71450f4e152a554e84f8",
    "Silero-VAD.txt": "2e63e9a38b6e8fc0c7bc37ce174caca1862870856c6daf5697cfb785e925520b",
    "3D-Speaker.txt": "c71d239df91726fc519c6eb72d318ec65820627232b2f796219e87dcf35d0ab4",
    "sherpa-onnx.txt": "cfc7749b96f63bd31c3c42b5c471bf756814053e847c10f3eb003417bc523d30",
}
SPEECH = {
    "asr-models/tokens.txt": "f449eb28dc567533d7fa59be34e2abca8784f771850c78a47fb731a31429a1dc",
    "asr-models/model.int8.onnx": "c71f0ce00bec95b07744e116345e33d8cbbe08cef896382cf907bf4b51a2cd51",
    "speaker/3dspeaker_speech_campplus_sv_zh_en_16k-common_advanced.onnx":
        "53cab20ba8f2eb2f6e2d89ecc18e88ef3222169b61b4419cbc13666744a4574b",
}
# Only the local speech recognizer, speaker verifier and activity detectors
# ship with the app. Installed TTS voices and reference clips are private.
RECOGNITION_FILES = {
    **{"body/jikimao-server/models/" + name: digest for name, digest in SPEECH.items()},
    "client/resources/app/dist/libs/silero_vad_legacy.onnx":
        "a35ebf52fd3ce5f1469b2a36158dba761bc47b973ea3382b3186ca15b1f5af28",
    "client/resources/app/dist/libs/silero_vad_v5.onnx":
        "2623a2953f6ff3d2c1e61740c6cdb7168133479b267dfef114a4a3cc5bdd788f",
}


def audit_voice_files(manifest):
    """Require exact paths and digests, including models outside the server."""
    selected = {
        path: digest for path, digest in manifest.items()
        if path.casefold().startswith("body/jikimao-server/models/")
        or path.casefold().endswith((".onnx", ".onnx.data"))
    }
    if selected != RECOGNITION_FILES:
        raise ValueError("Unexpected, missing or modified speech model")


BASE_PACKAGES = """
anthropic chardet comtypes edge-tts fastapi filelock httpx jinja2 langdetect loguru mcp
numpy openai pydub pysbd pywin32 PyYAML requests ruamel.yaml scipy sherpa-onnx
SoundCard soundfile uvicorn websockets python-multipart pyjwt[crypto]
""".split()


def sha(path):
    m = hashlib.sha256()
    with path.open('rb') as src:
        for data in iter(lambda: src.read(1024 * 1024), b''):
            m.update(data)
    return m.hexdigest()


def require(path, digest):
    if not digest or sha(path) != digest:
        raise ValueError(f"Check SHA-256 of {path.name}")
    return path


def save(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def copy(src, dst, base):
    if src.is_symlink() or not src.is_file() or not src.resolve().is_relative_to(base.resolve()):
        raise ValueError(f"Unsafe staging source {src}")
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, dst)


def packages():
    """Only Windows runtime requirements and their transitive dependencies, no dev extras."""
    result = {}
    todo = [(Requirement(spec), True) for spec in BASE_PACKAGES]
    scanned = set()
    while todo:
        dep, direct = todo.pop()
        name = canonicalize_name(dep.name)
        dist = metadata.distribution(dep.name)
        if not direct and dep.specifier and dist.version not in dep.specifier:
            raise ValueError(f"Incompatible installed dependency {name} {dist.version} for {dep}")
        result[name] = dist
        for extra in {*dep.extras, ""}:
            if (name, extra) in scanned:
                continue
            scanned.add((name, extra))
            for value in dist.requires or ():
                req = Requirement(value)
                if not req.marker or req.marker.evaluate({"extra": extra}):
                    todo.append((req, False))
    return dict(sorted(result.items()))


def python_runtime(stage):
    home = Path(sys.base_prefix).resolve()
    tag = f"python{sys.version_info.major}{sys.version_info.minor}"
    dest = stage / "python"
    for name in ("python.exe", "python3.dll", tag + ".dll", "LICENSE.txt",
                 "vcruntime140.dll", "vcruntime140_1.dll", "vcruntime140_threads.dll"):
        copy(home / name, dest / name, home)
    for directory in ("Lib", "DLLs"):
        for file in (home / directory).rglob("*"):
            rel = file.relative_to(home)
            if set(rel.parts) & {"test", "tests", "site-packages", "__pycache__", "ensurepip", "idlelib",
                                 "turtledemo", "venv", "tkinter", "lib2to3"}:
                continue
            if (file.suffix in (".py", ".pyd", ".dll", ".txt", ".pem", ".cfg") and
                    not file.name.startswith(("_test", "_tkinter", "tk86", "tcl86"))):
                copy(file, dest / rel, home)

    # CPython's ._pth mode ignores PYTHONPATH, user site and all executable .pth hooks.
    save(dest / (tag + "._pth"), "\n".join((".", "DLLs", "Lib", "Lib/site-packages",
        "Lib/site-packages/win32", "Lib/site-packages/win32/lib", "Lib/site-packages/pythonwin", "")))
    site = Path(sys.prefix).resolve() / "Lib/site-packages"
    dependencies = packages()
    count = 0
    for name, dist in dependencies.items():
        if not dist.files:
            raise ValueError("No wheel manifest for " + name)
        for member in dist.files:
            path = Path(member)
            if (path.is_absolute() or {"..", "__pycache__", "test", "tests", "demos", "Demos"} & set(path.parts)
                    or path.suffix.lower() in (".pyc", ".pyo", ".pth", ".exe", ".bat", ".chm", ".pdb", ".lib", ".whl", ".a")
                    or path.name in ("direct_url.json", "uv_cache.json", "RECORD", "INSTALLER", "REQUESTED")):
                continue
            src = Path(member.locate())
            if member.hash and member.hash.mode == "sha256":
                expected = base64.urlsafe_b64decode(member.hash.value + "==").hex()
                require(src, expected)
            elif name != 'pywin32':
                raise ValueError(f"Missing digest for {member}")
            if name == "pywin32" and path.parts[0] == "pywin32_system32" and path.suffix == ".dll":
                copy(src, dest / path.name, site)
            copy(src, dest / "Lib/site-packages" / path, site)
            count += 1
    # GetModule needs a package path even with in-memory type generation.
    # A read-only installation cannot create comtypes.gen on first use.
    save(dest / "Lib/site-packages/comtypes/gen/__init__.py", "")
    save(stage / "notices" / "python-packages.txt",
         f"CPython {sys.version.split()[0]} · python/LICENSE.txt\n" +
         "See python/Lib/site-packages/*dist-info for the license notices of the bundled wheels.\n\n" +
         "".join(f"{d.name}=={d.version}\n" for d in dependencies.values()))
    print(f"Portable Python · {len(dependencies)} packages · {count} files", flush=True)

def public_character():
    """Create the public default from tracked settings only. Do not open a user's config."""
    import yaml
    from jikimao_server.role_studio import PUBLIC_PERSONA
    doc = yaml.safe_load((SERVER / "config_templates/conf.default.yaml").read_text("utf-8-sig"))
    doc["system_config"].update(host="127.0.0.1", port=12593)
    cat = doc["character_config"]
    defaults = yaml.safe_load((SERVER / "config_templates/conf.ZH.default.yaml").read_text("utf-8-sig"))["character_config"]
    cat.update(conf_name="jikimao", conf_uid="jikimao_001", character_name="jikimao",
               live2d_model_name="StarCat_Reactions", avatar="", human_name=defaults["human_name"],
               persona_prompt=defaults["persona_prompt"].rstrip())
    if cat["human_name"] != "ご主人様" or cat["persona_prompt"] != PUBLIC_PERSONA:
        raise ValueError("Unexpected public character defaults")
    cat["agent_config"] = {
        "conversation_agent_choice": "basic_memory_agent",
        "agent_settings": {"basic_memory_agent": {
            "llm_provider": "openai_compatible_llm", "faster_first_response": True,
            "segment_method": "pysbd", "use_mcpp": True, "mcp_enabled_servers": ["jikimao"]}},
        "llm_configs": {"openai_compatible_llm": {
            "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
            "llm_api_key": "", "model": "default", "temperature": 0.85, "interrupt_method": "user"}},
    }
    cat["asr_config"] = {"asr_model": "sherpa_onnx_asr", "sherpa_onnx_asr": {
        "model_type": "sense_voice", "sense_voice": "./models/asr-models/model.int8.onnx",
        "tokens": "./models/asr-models/tokens.txt", "num_threads": 4, "use_itn": True, "provider": "cpu"}}
    cat["tts_config"] = {"tts_model": "voicevox_tts", "voicevox_tts": {
        "base_url": "http://127.0.0.1:50021", "speaker": 58, "speed_scale": 1.03}}
    cat["vad_config"]["vad_model"] = None
    cat["tts_preprocessor_config"]["translator_config"] = {"translate_audio": False, "translate_provider": "deeplx"}
    doc.pop("live_config", None)
    return yaml.safe_dump(doc, allow_unicode=True, sort_keys=False)


def server_tree(stage, inputs):
    dest = stage / "body/jikimao-server"
    for directory in ("avatars", "characters", "live2d-models", "backgrounds", "generated-images", "cache",
                      "tap_voice_cache", "chat_history", "web_tool", "frontend"):
        (dest / directory).mkdir(exist_ok=True, parents=True)
    for dir_name in ("src", "prompts"):
        for src in (SERVER / dir_name).rglob("*"):
            if src.suffix in (".py", ".txt") and "__pycache__" not in src.parts:
                copy(src, dest / src.relative_to(SERVER), SERVER)
    for name in ("preview_server.py", "keep_on_top.py", "preview_tools.py"):
        copy(ROOT / "tools" / name, stage / "tools" / name, ROOT / "tools")
    copy(ROOT / "tools/windows/serve.py", stage / "tools/serve.py", ROOT)
    copy(SERVER / "LICENSE", stage / "notices" / "Application.txt", ROOT)
    copy(SERVER / "LICENSE-Live2D.md", stage / "notices" / "Live2D.md", ROOT)
    for name, digest in ATTRIBUTIONS.items():
        copy(require(inputs / name, digest), stage / "notices" / name, inputs)
    for name, digest in SPEECH.items():
        model = SERVER / "models" / name
        base = SERVER if model.is_file() and sha(model) == digest else inputs
        copy(require(base / "models" / name, digest), dest / "models" / name, base)
    add_default_outfits(stage)
    save(dest / "conf.yaml", public_character())

def app_notices(stage, inputs):
    lock = json.loads((FRONT / "package-lock.json").read_text("utf-8"))
    records = []
    extra = {
        "@pixi/colord": inputs / "colord.txt",
        "@pixi/text-html": FRONT / "node_modules/pixi.js/LICENSE",
        "@ricky0123/vad-web": inputs / "vad-web.txt",
        "onnxruntime-common": inputs / "onnxruntime.txt",
        "onnxruntime-web": inputs / "onnxruntime.txt",
    }
    for key, spec in sorted(lock['packages'].items()):
        folder = FRONT / key
        if not key or spec.get("dev") or not folder.is_dir():
            continue
        info = json.loads((folder / "package.json").read_text("utf-8"))
        name = info["name"]
        docs = [p for p in folder.iterdir() if p.name.lower().startswith(("license", "licence", "copying"))
                and p.is_file()]
        if name in extra:
            docs = [extra[name]]
        if name == "guid-typescript" and not docs:
            # The npm manifest names the author and ISC, but carries no stand-alone text.
            isc = (FRONT / "node_modules/earcut/LICENSE").read_text("utf-8")
            if "Permission to use," not in isc:
                raise RuntimeError("Review ISC license text")
            text = ("ISC License · Author: " + str(info["author"]) + "\n"
                    "https://www.npmjs.com/package/guid-typescript\n\n" + isc[isc.index("Permission to use,"):])
        elif not docs:
            raise RuntimeError(f"Review missing licence for {name}")
        else:
            text = "\n".join(p.read_text("utf-8-sig", errors="replace") for p in sorted(docs))
        records.append(f"{name} {info['version']}\n{text.strip()}")
    save(stage / "notices" / "javascript.txt", "\n\n".join(records) + "\n")


def electron_runtime(stage, inputs):
    archive = require(inputs / f"electron-v{ELECTRON}-win32-x64.zip", ELECTRON_SHA256)
    client = stage / "client"
    with zipfile.ZipFile(archive) as z:
        for member in z.infolist():
            path = Path(member.filename)
            if member.is_dir() or path.parts[0] == "resources":
                continue
            dest = client / path
            if path.is_absolute() or not dest.resolve().is_relative_to(client):
                raise ValueError("Unexpected archive path")
            dest.parent.mkdir(exist_ok=True, parents=True)
            with z.open(member) as src, dest.open("wb") as out:
                shutil.copyfileobj(src, out)
    if not (client / "LICENSE").exists() or not (client / "LICENSES.chromium.html").exists():
        raise RuntimeError("Missing Electron license notices")
    app_notices(stage, inputs)


def frontend(stage, dist, personal=False):
    app = stage / "client/resources/app"
    save(app / "package.json", json.dumps({"name":"jikimao-desktop","version":VERSION,"main":"./portable.cjs"}))
    copy(ROOT / "tools/windows/portable.cjs", app / "portable.cjs", ROOT)
    for src in (FRONT / "electron").glob("*.cjs"):
        copy(src, app / "electron" / src.name, FRONT)
    # Only include fresh Vite output and runtime media matching installed dependencies.
    for src in (dist / "assets").rglob("*"):
        if src.suffix in (".js", ".css", ".woff2", ".svg", ".png"):
            copy(src, app / "dist" / src.relative_to(dist), dist)
    for name in ("ort-wasm.wasm", "ort-wasm-simd.wasm", "ort-wasm-threaded.wasm",
                 "ort-wasm-simd-threaded.wasm", "silero_vad_legacy.onnx", "silero_vad_v5.onnx",
                 "vad.worklet.bundle.min.js"):
        package = "onnxruntime-web" if name.startswith("ort-") else "@ricky0123/vad-web"
        original = FRONT / "node_modules" / package / "dist" / name
        copy(original, app / "dist/libs" / name, FRONT)
    index = (dist / "index.html").read_text("utf-8")
    # Include Live2D runtimes from the local frontend public/libs folder for the bundled Live2D models.
    libs_src = dist / "libs" if personal else FRONT / "public/libs"
    libs_base = dist if personal else FRONT
    for name in ("live2dcubismcore.min.js", "live2d.min.js"):
        copy(libs_src / name, app / "dist/libs" / name, libs_base)
    save(app / "dist/index.html", index)
    # Keep the original multi-size Windows icon for the installer, launcher,
    # window and tray. The character frames belong to the renderer only.
    for name in ("icon.ico", "icon.png"):
        copy(FRONT / "resources" / name, app / "resources" / name, FRONT)
    copy(app / "resources/icon.png", app / "dist/favicon.png", app)
    # The separate web frontend and browser tools are not served by this desktop build.


def windows_entry(stage):
    csc = Path(os.environ['SystemRoot']) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    icon = stage / "client/resources/app/resources/icon.ico"
    flags = [str(csc), "/nologo", "/optimize+", "/codepage:65001"]
    subprocess.run([*flags, "/target:winexe", "/platform:x64", "/r:System.Windows.Forms.dll",
                    "/out:" + str(stage / "极其猫.exe"), "/win32icon:" + str(icon),
                    str(ROOT / "tools/windows/Launcher.cs")], check=True)


def default_live2d_relpaths():
    """Exact audited runtime files for the two bundled default Live2D outfits."""
    sys.path.insert(0, str(SERVER / "src"))
    from jikimao_server import skin_library as library
    by_name = {item["name"]: item for item in library.read(library.MANIFEST)}
    allowed = {"body/jikimao-server/live2d-models/ATTRIBUTION.md"}
    for name in ("StarCat_Reactions", "jikimao"):
        for p in library.files(library.manifest_path(SERVER, by_name[name])):
            allowed.add("body/jikimao-server/" + p.relative_to(SERVER).as_posix())
    return allowed


def add_default_outfits(stage):
    """Bundle the two default Live2D runtime outfits (regular + chibi) without source .psd/.cmo3 files."""
    sys.path.insert(0, str(SERVER / "src"))
    from jikimao_server import skin_library as library
    models = library.read(library.MANIFEST)
    by_name = {item["name"]: item for item in models}
    dest = stage / "body/jikimao-server"
    selected = [by_name[name] for name in ("StarCat_Reactions", "jikimao")]
    for item in selected:
        for p in library.files(library.manifest_path(SERVER, item)):
            copy(p, dest / p.relative_to(SERVER), SERVER)
    attr = SERVER / "live2d-models/ATTRIBUTION.md"
    if attr.is_file():
        copy(attr, dest / "live2d-models/ATTRIBUTION.md", SERVER)
    save(dest / "model_dict.json", json.dumps(selected, ensure_ascii=False, indent=2))


def add_own_outfits(stage):
    """Explicit local-only variant."""
    add_default_outfits(stage)
    save(stage / "body/jikimao-server/skin.local.json", '{"name": "StarCat_Reactions"}')


def installer(payload, scratch, inputs, output, *, personal=False):
    """Write a Unicode, user-level, empty-directory-only self extractor."""
    nsis = require(inputs / "nsis-3.13.zip", NSIS_SHA256)
    compiler = scratch / "nsis"
    compiler.mkdir()
    with zipfile.ZipFile(nsis) as z:
        for member in z.infolist():
            rel = Path(member.filename)
            if (rel.is_absolute() or ".." in rel.parts or ":" in member.filename
                    or not (compiler / rel).resolve().is_relative_to(compiler)):
                raise ValueError("Unexpected compiler path")
        z.extractall(compiler)
    exe = compiler / "nsis-3.13/Bin/makensis.exe"
    if not exe.is_file():
        raise RuntimeError("Missing NSIS")
    script = (ROOT / "tools/windows/Installer.nsi").read_text(encoding="utf-8-sig")
    if output.exists():
        raise FileExistsError(output)
    params = {
        "VERSION": VERSION,
        "OUTPUT": str(output.resolve()),
        "PAYLOAD": str(payload.resolve(strict=True)),
        "ICON": str(payload / "client/resources/app/resources/icon.ico"),
        "DIRSUFFIX": " 个人版" if personal else "",
        "VARIANT": ("个人版含私人使用的两套立绘。请勿上传或转发。"
                    if personal else "极其猫是一款可以自定义角色、拥有长期记忆的桌面陪伴软件。安装后按向导设置，也可以先跳过。"),
    }
    for key, value in params.items():
        if any(c in value for c in '$"\n\r!') or f"@{key}@" not in script:
            raise ValueError("Unsupported character or missing installer placeholder")
        script = script.replace(f"@{key}@", value)
    template = scratch / "package.nsi"
    template.write_text(script, encoding="utf-8-sig")
    output.parent.mkdir(exist_ok=True, parents=True)
    print("Packing", output.name, flush=True)
    subprocess.run([str(exe), "/V2", str(template)], cwd=scratch, check=True, timeout=1800)
    if not output.is_file() or output.stat().st_size < 10240:
        raise RuntimeError("No package produced")
    print("SHA-256", sha(output), flush=True)


def extract_test(output, folder, *, expected=0):
    target = folder.resolve()
    if (not expected and target.exists()) or '"' in str(target) or '\n' in str(target):
        raise ValueError("Require a clean test destination")
    # NSIS requires the remainder after /D= unquoted, including any spaces.
    cmd = f'"{output}" /S /D={target}'
    run = subprocess.run(cmd, executable=str(output), shell=False, timeout=300,
                         creationflags=subprocess.CREATE_NO_WINDOW)
    if run.returncode != expected:
        raise RuntimeError(f"Unexpected extractor status {run.returncode} (expected {expected})")


def add_docs(stage, inputs, *, personal=False):
    folder = ROOT / "tools/windows"
    with zipfile.ZipFile(require(inputs / "nsis-3.13.zip", NSIS_SHA256)) as z:
        save(stage / "notices/NSIS.txt", z.read("nsis-3.13/COPYING").decode("utf-8", errors="replace"))
    copy(folder / "Attributions.txt", stage / "notices/README.txt", ROOT)
    intro = ("个人使用版，内含正常态和 Q 版两套私人立绘。请勿公开、上传或转发本包。"
             if personal else "极其猫。初次运行不读取其他版本的历史记录。")
    guide = (folder / "Guide.txt").read_text("utf-8-sig").replace("@INTRO@", intro)
    save(stage / "使用说明.txt", "\ufeff" + guide)
    for lang in ("en", "ja", "ko"):
        name = f"Guide.{lang}.txt"
        text = (folder / name).read_text("utf-8-sig")
        save(stage / name, "\ufeff" + text)


def audit(stage, *, personal=False):
    """Check all staged paths plus application text before compression."""
    sys.path.insert(0, str(ROOT / "tools"))
    from check_release import secret_reasons, TEXT
    ban = re.compile(
        r"(?i)(?:^|/)(?:\.runtime|\.env.*|brain|记忆|auths|logs|chat_history|tap_voice_cache|"
        r"generated-images|node_modules|__pycache__|\.git|\.venv|voice_?packs|voicebanks|reference_audio)(?:/|$)"
        r"|(?:\.local\.json|\.(?:key|pfx|bak|sqlite\d*|db|npy|npz|psd|psb|cmo3|can3|aivmx?|"
        r"wav|flac|mp3|ogg|opus|aac|m4a|aiff|wma|log|pyc|zip|7z|rar|vvm|vvvp|safetensors|pt|pth|ckpt|gguf|tmp|fixture))$")
    app = "client/resources/app/"
    body = "body/jikimao-server/"
    reserved = {p.casefold() for p in ("probe.cjs", "mcp_servers.json", "start-mic.flag", "ui-language.txt", "test-only.fixture")}
    allowed_live2d = {p.casefold() for p in default_live2d_relpaths()}
    allowed_runtime_libs = {(app + "dist/libs/live2dcubismcore.min.js").casefold(), (app + "dist/libs/live2d.min.js").casefold()}
    forbidden = ("live2d-models/", "live2d.min.js", ".moc3", ".motion3.json", ".model3.json")
    issues, paths = [], {}
    for file in stage.rglob("*"):
        if file.is_symlink() or not file.resolve().is_relative_to(stage):
            raise ValueError("Unexpected staging link")
        if not file.is_file():
            continue
        rel = file.relative_to(stage).as_posix()
        if not rel.isprintable() or secret_reasons(rel.encode("utf-8")):
            raise ValueError("Unexpected or sensitive package path (omitted)")
        name = rel.casefold()
        # A fixed lookup table used by scipy.stats. No other .npz data may enter the build.
        public_table = (rel == "python/Lib/site-packages/scipy/stats/_sobol_direction_numbers.npz"
                        and sha(file) == "4859931147d42ce465b8605cb277f957d98b839d03194fdf06579357906d193b")
        is_allowed_live2d = name in allowed_live2d or name in allowed_runtime_libs
        if (len(rel) > 166 or name in paths or file.name.casefold() in reserved or
                (ban.search(rel) and not public_table and not (personal and rel == body + "skin.local.json")) or
                (not personal and not is_allowed_live2d and any(part in name for part in forbidden))):
            issues.append(("excluded file", rel))
        if file.suffix.lower() == ".pem" and not name.endswith("/certifi/cacert.pem"):
            issues.append(("unexpected cert", rel))
        if rel.startswith((app, body, "tools/")) and file.suffix.lower() in TEXT | {".cs"}:
            data = file.read_bytes()
            issues.extend((reason, rel) for reason in secret_reasons(data))
        elif file.suffix.lower() == ".txt" and (rel.startswith("notices/") or "/" not in rel):
            issues.extend((reason, rel) for reason in secret_reasons(file.read_bytes()))
        paths[name] = rel
    core = stage / app / "dist/libs/live2dcubismcore.min.js"
    if not core.is_file() or core.stat().st_size < 100_000:
        issues.append(("missing or placeholder core", core.name))
    models = json.loads((stage / body / "model_dict.json").read_text("utf-8"))
    if {m["name"] for m in models} != {"jikimao", "StarCat_Reactions"}:
        issues.append(("unexpected model", "model_dict"))
    if issues:
        raise ValueError(issues[:12])
    manifest = {rel: sha(stage / rel) for rel in sorted(paths.values())}
    audit_voice_files(manifest)
    return manifest


def verify(output, manifest, trial, *, personal=False, fault=False):
    """Only instrument a disposable extraction after verifying the complete payload."""
    import probe
    extract_test(output, trial)
    check = {p.relative_to(trial).as_posix(): sha(p) for p in trial.rglob("*") if p.is_file()}
    if check != manifest:
        diff = sorted(k for k in check.keys() | manifest.keys() if check.get(k) != manifest.get(k))
        raise RuntimeError(f"Payload mismatch ({len(diff)} files): {diff[:3]}")
    print("All", len(check), "files matched after extraction.", flush=True)
    # Ordinary startup and ASR initialization on a Windows-only PATH.
    if not fault:
        diagnostic = trial.with_name(trial.name + "-check")
        diagnostic.mkdir()
        for part in ("python", "tools", "body"):
            shutil.copytree(trial / part, diagnostic / part)
        cmd = [str(diagnostic / "python/python.exe"), "-B", "-X", "utf8", str(diagnostic / "tools/serve.py"), "--check"]
        env = dict(os.environ)
        base = Path(os.environ["SYSTEMROOT"])
        env.update(PATH=os.pathsep.join(map(str, [base / "System32", base])),
                   LOCALAPPDATA=str(diagnostic / ".check"), APPDATA=str(diagnostic / ".check"))
        result = subprocess.run(cmd, cwd=diagnostic, env=env, capture_output=True,
                                creationflags=subprocess.CREATE_NO_WINDOW, timeout=120)
        if (result.returncode or b"Local services ready" not in result.stdout
                or b"Synthetic speaker and pitch checks passed" not in result.stdout
                or b"UnavailableASR" in result.stdout):
            detail = result.stderr.decode("utf-8", "replace").strip().splitlines()
            cause = detail[-1][:250] if detail else f"exit {result.returncode}"
            raise RuntimeError(f"Packaged speech or local service check failed: {cause}")
        print(result.stdout.decode("utf-8", "replace").strip()[-145:], flush=True)
    else:
        save(trial / "tools/start-mic.flag", "1")
    save(trial / "test-only.fixture", "disposable")
    probe.probe(trial, personal, simulate_missing_asr=fault)


def build(stage, scratch, inputs, dist, *, personal=False):
    stage.mkdir(parents=True)
    scratch.mkdir(parents=True)
    python_runtime(stage)
    electron_runtime(stage, inputs)
    server_tree(stage, inputs)
    frontend(stage, dist, personal)
    if personal:
        add_own_outfits(stage)
    windows_entry(stage)
    add_docs(stage, inputs, personal=personal)
    return audit(stage, personal=personal)


def main():
    import tempfile
    if os.name != "nt" or sys.maxsize < 2**32 or sys.version_info[:2] != (3, 10):
        raise RuntimeError("Build using Windows x64 CPython 3.10")
    p = argparse.ArgumentParser(description="Build and test an isolated self-extracting Windows package")
    for key in ("inputs", "work", "out"):
        p.add_argument("--" + key, type=Path, required=True)
    p.add_argument("--personal", action="store_true", help="For the owner only. Never upload this variant.")
    args = p.parse_args()
    inputs, work, out = [d.resolve() for d in (args.inputs, args.work, args.out)]
    personal = args.personal
    artifact = f"Gemini-Chan-{VERSION}-Windows-x64{'-Personal' if personal else ''}.exe"
    work.mkdir(parents=True, exist_ok=True)
    out.mkdir(parents=True, exist_ok=True)
    if (out / artifact).exists():
        raise FileExistsError(artifact)
    run = Path(tempfile.mkdtemp(prefix="jkm-", dir=work))
    print("Build directory", run, flush=True)
    dist, stage, scratch = run / "dist", run / "app", run / "compiler"
    vite = FRONT / "node_modules/vite/bin/vite.js"
    if not vite.is_file():
        raise RuntimeError("Run npm ci in frontend-app first")
    # The development public/ directory can contain private art and licensed runtimes.
    env = dict(os.environ, JIKIMAO_PUBLIC_BUILD="0" if personal else "1")
    subprocess.run(["node", str(vite), "build", "--outDir", str(dist)], cwd=FRONT, env=env, check=True)
    manifest = build(stage, scratch, inputs, dist, personal=personal)
    output = run / artifact
    installer(stage, scratch, inputs, output, personal=personal)
    verify(output, manifest, run / "测试 Test", personal=personal)
    with (out / artifact).open("xb") as dest, output.open("rb") as src:
        shutil.copyfileobj(src, dest)
    require(out / artifact, sha(output))
    save(out / (artifact + ".sha256"), sha(output) + "  " + artifact + "\n")
    print("Verified result", out / artifact)


if __name__ == "__main__":
    main()
