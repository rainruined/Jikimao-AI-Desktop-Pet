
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
import tarfile
import zipfile

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import check_release as review
sys.path.pop(0)

ROOT = Path(__file__).resolve().parents[2]
SERVER = ROOT / "body" / "jikimao-server"
FRONT = ROOT / "frontend-app"
VERSION = "0.4.0"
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
# The public speech pack is independently pinned. Never copy the developer's
# optional voice installations, personal speaker profiles or reference audio.
RECOGNITION_FILES = {
    **{"body/jikimao-server/models/" + name: digest for name, digest in SPEECH.items()},
    "client/resources/app/dist/libs/silero_vad_legacy.onnx":
        "a35ebf52fd3ce5f1469b2a36158dba761bc47b973ea3382b3186ca15b1f5af28",
    "client/resources/app/dist/libs/silero_vad_v5.onnx":
        "2623a2953f6ff3d2c1e61740c6cdb7168133479b267dfef114a4a3cc5bdd788f",
}


TTS_DIR = "body/jikimao-server/models/tts/"
TTS_LOCK = json.loads(Path(__file__).with_name("voice_inputs.json").read_bytes())
BII_LOCK = json.loads(Path(__file__).with_name("bii_inputs.json").read_bytes())
BRAT_LOCK = json.loads(Path(__file__).with_name("brat_inputs.json").read_bytes())
if len(set(TTS_LOCK) | set(BII_LOCK) | set(BRAT_LOCK)) != len(TTS_LOCK) + len(BII_LOCK) + len(BRAT_LOCK):
    raise ValueError("Duplicate voice input file")
TTS_LOCK.update({**BII_LOCK, **BRAT_LOCK})
# Native, signed x64 binaries only. No Python code from the CP311 wheel is
# installed. The application directory also serves the child speech workers.
MSVC_WHEEL = "msvc_runtime-14.44.35112-cp311-cp311-win_amd64.whl"
MSVC_FILES = {
    "msvc_runtime-14.44.35112.data/data/msvcp140.dll": "python/msvcp140.dll",
    "msvc_runtime-14.44.35112.data/data/msvcp140_1.dll": "python/msvcp140_1.dll",
    "msvc_runtime-14.44.35112.dist-info/licenses/LICENSE": "notices/Visual-Cpp-Runtime.txt",
}


def voice_members():
    """Only copy named public weights and selected wheel members. Never run pip."""
    used = set()
    for source, spec in TTS_LOCK.items():
        for member, digest in spec.get("files", {None: spec["sha256"]}).items():
            folder = "bii/" if source in BII_LOCK else "brat/" if source in BRAT_LOCK else "runtime/"
            name = source if member is None else folder + spec.get("rename", {}).get(member, member)
            for entry in (name, source):
                if (not re.fullmatch(r"[A-Za-z0-9_./+-]+", entry)
                        or any(p in ("", ".", "..") for p in entry.split("/"))):
                    raise ValueError("Invalid public speech input path")
            destination = MSVC_FILES[member] if source == MSVC_WHEEL else TTS_DIR + name
            if destination.casefold() in used or not re.fullmatch("[0-9a-f]{64}", digest):
                raise ValueError("Review duplicated or unpinned speech file")
            used.add(destination.casefold())
            yield source, member, destination, digest
            if source == MSVC_WHEEL and destination.endswith(".dll"):
                # The child executable searches its own directory before the
                # system directory, which might have an older runtime.
                local = TTS_DIR + "brat/" + Path(destination).name
                if local.casefold() in used:
                    raise ValueError("Duplicate speech runtime")
                used.add(local.casefold())
                yield source, member, local, digest


TTS_FILES = {path: digest for _, _, path, digest in voice_members()}


def install_voices(stage, inputs):
    """The standalone CPU worker uses its own runtime, separate from ASR."""
    from contextlib import ExitStack
    with ExitStack() as stack:
        wheels = {}
        for source, member, name, digest in voice_members():
            if TTS_LOCK[source]["url"] is None:
                sample = "tools/windows/samples/" + Path(source).name
                if member or review.PUBLIC_AUDIO.get(sample) != digest or source != "brat/" + Path(source).name:
                    raise ValueError("Only a pinned, public synthetic sample can be bundled")
                copy(require(ROOT / sample, digest), stage / name, ROOT)
                continue
            path = inputs / "voice-inputs" / source
            if path.is_symlink() or not path.resolve(strict=True).is_relative_to(inputs.resolve()):
                raise ValueError("Unexpected link in speech inputs")
            target = stage / name
            if member is None:
                copy(require(path, digest), target, inputs)
                continue
            if source not in wheels:
                require(path, TTS_LOCK[source]["sha256"])
                archive = tarfile.open(path, "r:gz") if source.endswith(".tgz") else zipfile.ZipFile(path)
                wheels[source] = stack.enter_context(archive)
            target.parent.mkdir(parents=True, exist_ok=True)
            archive = wheels[source]
            if isinstance(archive, tarfile.TarFile):
                entry = archive.getmember(member)
                if not entry.isfile():
                    raise ValueError("Expected a regular speech runtime file")
                reader = archive.extractfile(entry)
            else:
                reader = archive.open(member)
            with reader as src, target.open("xb") as dst:
                shutil.copyfileobj(src, dst)
            require(target, digest)


def audit_voice_files(manifest):
    """Require exact paths and digests, including models outside the server."""
    selected = {
        path: digest for path, digest in manifest.items()
        if path in TTS_FILES or path.casefold().startswith("body/jikimao-server/models/")
        or path.casefold().endswith((".onnx", ".onnx.data"))
    }
    if selected != {**RECOGNITION_FILES, **TTS_FILES}:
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
    # A source checkout need not install the server as a package.
    sys.path.insert(0, str(SERVER / "src"))
    try:
        from jikimao_server.role_studio import PUBLIC_PERSONA
    finally:
        sys.path.pop(0)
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
    # The separate terms for sample data do not describe the bundled characters.
    license_text = (SERVER / "LICENSE").read_text("utf-8-sig")
    notice = license_text.partition("\nThis project is licensed under the MIT License,")[0].rstrip()
    if not notice.endswith("SOFTWARE.") or "Copyright" not in notice:
        raise ValueError("Review the software license before packaging")
    save(stage / "notices" / "Application.txt", notice + "\n")
    persona = review.PUBLIC_GROK_PERSONA
    copy(ROOT / persona, stage / persona, ROOT)
    review.check_grok_persona((stage / persona).read_bytes())
    for name, digest in ATTRIBUTIONS.items():
        copy(require(inputs / name, digest), stage / "notices" / name, inputs)
    for name, digest in SPEECH.items():
        model = SERVER / "models" / name
        base = SERVER if model.is_file() and sha(model) == digest else inputs
        copy(require(base / "models" / name, digest), dest / "models" / name, base)
    install_voices(stage, inputs)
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


def windows_entry(stage, scratch):
    csc = Path(os.environ['SystemRoot']) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    icon = stage / "client/resources/app/resources/icon.ico"
    flags = [str(csc), "/nologo", "/optimize+", "/codepage:65001"]
    version_file = scratch / "Version.cs"
    save(version_file, f'[assembly: System.Reflection.AssemblyVersion("{VERSION}.0")]\n'
                       f'[assembly: System.Reflection.AssemblyFileVersion("{VERSION}.0")]\n')
    subprocess.run([*flags, "/target:winexe", "/platform:x64", "/r:System.Windows.Forms.dll",
                    "/out:" + str(stage / "极其猫.exe"), "/win32icon:" + str(icon),
                    str(ROOT / "tools/windows/Launcher.cs"), str(version_file)], check=True)


def add_default_outfits(stage):
    """Use exactly the reviewed source inventory, never local wardrobe bindings."""
    for name, digest in review.public_live2d_files().items():
        copy(ROOT / name, stage / name, SERVER)
        review.check_live2d_digest(name, (stage / name).read_bytes(), digest)
    (stage / review.PUBLIC_MODEL_MANIFEST).write_bytes(review.public_manifest(regular_first=True))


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
    if output.stat().st_size >= 2**31:
        raise RuntimeError("Installer exceeds the tested 2 GiB file limit")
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
    copy(folder / "Bii-notices.txt", stage / "notices/Bii-notices.txt", ROOT)
    copy(folder / "Brat-notices.txt", stage / "notices/Brat-notices.txt", ROOT)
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
    ban = re.compile(
        r"(?i)(?:^|/)(?:\.runtime|\.env.*|brain|记忆|auths|logs|chat_history|tap_voice_cache|"
        r"generated-images|node_modules|__pycache__|\.git|\.venv|voice_?packs|voicebanks|reference_audio|"
        r"body/jikimao-server/characters)(?:/|$)"
        rf"|{review.PRIVATE_ARTWORK.pattern}"
        r"|(?:\.local\.(?:json|ya?ml|toml)|\.(?:key|pfx|p12|bak|sqlite\d*|db|npy|npz|aivmx?|"
        r"wav|flac|mp3|ogg|opus|aac|m4a|aiff|wma|log|pyc|zip|7z|rar|vvm|vvvp|safetensors|pt|pth|ckpt|gguf|tmp|fixture))$")
    app = "client/resources/app/"
    body = "body/jikimao-server/"
    reserved = {p.casefold() for p in ("probe.cjs", "mcp_servers.json", "start-mic.flag", "ui-language.txt", "test-only.fixture")}
    allowed_live2d = review.public_live2d_files()
    allowed_runtime_libs = {(app + "dist/libs/live2dcubismcore.min.js").casefold(), (app + "dist/libs/live2d.min.js").casefold()}
    forbidden = ("live2d-models/", "live2d.min.js", ".moc3", ".motion3.json", ".model3.json")
    issues, paths = [], {}
    for file in stage.rglob("*"):
        if file.is_symlink() or not file.resolve().is_relative_to(stage):
            raise ValueError("Unexpected staging link")
        if not file.is_file():
            continue
        rel = file.relative_to(stage).as_posix()
        if not rel.isprintable() or review.secret_reasons(rel.encode("utf-8")):
            raise ValueError("Unexpected or sensitive package path (omitted)")
        name = rel.casefold()
        # A fixed lookup table used by scipy.stats. No other .npz data may enter the build.
        public_table = (rel == "python/Lib/site-packages/scipy/stats/_sobol_direction_numbers.npz"
                        and sha(file) == "4859931147d42ce465b8605cb277f957d98b839d03194fdf06579357906d193b")
        public_voice = (rel in TTS_FILES and file.suffix.lower() in {".vvm", ".wav", ".gguf"}
                        and TTS_FILES[rel] == sha(file))
        if public_voice and file.suffix.lower() == ".wav":
            sample = "tools/windows/samples/" + file.name
            public_voice = (rel == TTS_DIR + "brat/" + file.name and TTS_FILES[rel] == review.PUBLIC_AUDIO.get(sample))
        is_allowed_live2d = rel in allowed_live2d or name in allowed_runtime_libs
        if name.startswith("docs/") and rel != review.PUBLIC_GROK_PERSONA:
            issues.append(("unreviewed document", rel))
        if (len(rel) > 166 or name in paths or file.name.casefold() in reserved or
                (ban.search(rel) and not public_table and not public_voice and not (personal and rel == body + "skin.local.json")) or
                (not personal and not is_allowed_live2d and any(part in name for part in forbidden))):
            issues.append(("excluded file", rel))
        if file.suffix.lower() == ".pem" and not name.endswith("/certifi/cacert.pem"):
            issues.append(("unexpected cert", rel))
        if rel.startswith((app, body, "tools/", "docs/")) and file.suffix.lower() in review.TEXT | {".cs"}:
            data = file.read_bytes()
            issues.extend((reason, rel) for reason in review.secret_reasons(data))
        elif file.suffix.lower() == ".txt" and (rel.startswith("notices/") or "/" not in rel):
            issues.extend((reason, rel) for reason in review.secret_reasons(file.read_bytes()))
        paths[name] = rel
    core = stage / app / "dist/libs/live2dcubismcore.min.js"
    if not core.is_file() or core.stat().st_size < 100_000:
        issues.append(("missing or placeholder core", core.name))
    for rel, digest in allowed_live2d.items():
        review.check_live2d_digest(rel, (stage / rel).read_bytes(), digest)
    review.check_grok_persona((stage / review.PUBLIC_GROK_PERSONA).read_bytes())
    if (stage / review.PUBLIC_MODEL_MANIFEST).read_bytes() != review.public_manifest(regular_first=True):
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
        for part in ("python", "tools", "body", "docs"):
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
        if not personal:
            onboarding = trial.with_name(trial.name + "-import")
            shutil.copytree(trial, onboarding)
            save(onboarding / "test-only.fixture", "disposable")
            probe.probe(onboarding, create_role=True)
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
    windows_entry(stage, scratch)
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
