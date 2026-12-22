"""Prepare or audit the public Windows build inputs. See INPUTS.md."""
import argparse
import ast
import hashlib
import json
from http.client import HTTPException
import os
from pathlib import Path
import tarfile
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

HERE = Path(__file__).resolve().parent
SERVER = HERE.parents[1] / "body" / "jikimao-server"
LICENSES = {
    "loguru.txt": "Delgan/loguru/0.7.3/LICENSE",
    "onnxruntime.txt": "microsoft/onnxruntime/v1.14.0/LICENSE",
    "vad-web.txt": "ricky0123/vad/2778c913ad04c2b49635ac900a44066dafc81a83/LICENSE",
    "colord.txt": "omgovich/colord/0d16e3b7ab0a4bcb42e6682712cc124af5f7ce9d/LICENSE.md",
    "FunASR.txt": "modelscope/FunASR/58830eca4012644aac0c3218c3ccc7d98f003fda/MODEL_LICENSE",
    "Silero-VAD.txt": "snakers4/silero-vad/caddb3b7ce1dee88a14d5621a0e9a8fdeb2c2c48/LICENSE",
    "3D-Speaker.txt": "modelscope/3D-Speaker/b6ea24f428a178c02b7ef9d6900569050448c8a1/LICENSE",
    "sherpa-onnx.txt": "k2-fsa/sherpa-onnx/1c6f79f096e910ffbfc700e975782ec4f2a55d6d/LICENSE",
}
SHERPA = "https://github.com/k2-fsa/sherpa-onnx/releases/download/"
SENSE = "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17"
# GitHub release asset SHA-256. build.py also pins each required archive member.
SENSE_SHA256 = "7d1efa2138a65b0b488df37f8b89e3d91a60676e416f515b952358d83dfd347e"
SPEAKER = "3dspeaker_speech_campplus_sv_zh_en_16k-common_advanced.onnx"
ASR = {"asr-models/tokens.txt", "asr-models/model.int8.onnx"}
MIB = 1024 * 1024


def manifest():
    """Read only literal lock values without importing the build environment."""
    keys = {"ELECTRON", "ELECTRON_SHA256", "NSIS_SHA256", "ATTRIBUTIONS", "SPEECH"}
    tree = ast.parse((HERE / "build.py").read_text(encoding="utf-8-sig"))
    lock = {t.id: ast.literal_eval(node.value) for node in tree.body if isinstance(node, ast.Assign)
            for t in node.targets if isinstance(t, ast.Name) and t.id in keys}
    if (keys != lock.keys() or lock["ATTRIBUTIONS"].keys() != LICENSES.keys()
            or lock["SPEECH"].keys() != ASR | {f"speaker/{SPEAKER}"}):
        raise ValueError("Review build.py locks and the official input URLs together")
    version = lock["ELECTRON"]
    electron = f"electron-v{version}-win32-x64.zip"
    electron_url = f"https://github.com/electron/electron/releases/download/v{version}/{electron}"
    nsis_url = "https://downloads.sourceforge.net/project/nsis/NSIS%203/3.13/nsis-3.13.zip"
    sources = {
        electron: (lock["ELECTRON_SHA256"], electron_url),
        "nsis-3.13.zip": (lock["NSIS_SHA256"], nsis_url),
    }
    for name, path in LICENSES.items():
        sources[name] = lock["ATTRIBUTIONS"][name], "https://raw.githubusercontent.com/" + path
    for name, expected in lock["SPEECH"].items():
        url = None if name in ASR else SHERPA + "speaker-recongition-models/" + SPEAKER
        sources["models/" + name] = expected, url
    voice = json.loads((HERE / "voice_inputs.json").read_bytes())
    voice.update(json.loads((HERE / "bii_inputs.json").read_bytes()))
    voice.update(json.loads((HERE / "brat_inputs.json").read_bytes()))
    for name, spec in voice.items():
        if spec["url"] is None:
            if name != "brat/" + Path(name).name or not name.endswith(".wav") or not valid(
                    HERE / "samples" / Path(name).name, HERE, spec["sha256"]):
                raise ValueError("Missing or modified synthetic character sample")
            continue
        url = urlsplit(spec["url"])
        github_asset = url.netloc == "github.com" and url.path.startswith(
            ("/VOICEVOX/", "/ggml-org/llama.cpp/releases/download/")) and "/releases/download/" in url.path
        if (url.scheme != "https" or not (github_asset or url.netloc in {"files.pythonhosted.org", "huggingface.co"})
                or "\\" in name or ":" in name or any(p in ("", ".", "..") for p in name.split("/"))
                or Path(name).name != Path(url.path).name):
            raise ValueError("Unexpected voice input source")
        sources["voice-inputs/" + name] = spec["sha256"], spec["url"]
    return sources


class ReleaseRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        dest = urlsplit(newurl)
        host = dest.hostname or ""
        allowed = {"github.com", "raw.githubusercontent.com", "release-assets.githubusercontent.com",
                   "objects.githubusercontent.com", "downloads.sourceforge.net", "files.pythonhosted.org",
                   "huggingface.co", "cas-bridge.xethub.hf.co"}
        if (dest.scheme != "https" or dest.port not in (None, 443) or dest.username is not None
                or (host not in allowed and not host.endswith((".dl.sourceforge.net", ".cdn.hf.co")))):
            raise ValueError("Unexpected release redirect")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def transfer(src, out=None, limit=None):
    digest = hashlib.sha256()
    size = 0
    while block := src.read(MIB):
        size += len(block)
        if limit is not None and size > limit:
            raise ValueError("Download exceeds the expected size limit")
        digest.update(block)
        if out is not None:
            out.write(block)
    return digest.hexdigest()


def valid(path, base, digest):
    if path.is_symlink() or not path.resolve().is_relative_to(base):
        raise ValueError(f"Unsafe input path: {path}")
    if not path.exists():
        return False
    if not path.is_file():
        raise ValueError(f"Expected a regular file: {path}")
    with path.open("rb") as src:
        return transfer(src) == digest


def stage(src, path, expected):
    with path.open("xb") as out:
        limit = 2 if path.name in LICENSES else 680 if path.suffix == ".gguf" else 256
        actual = transfer(src, out, limit * MIB)
    if actual != expected:
        raise ValueError(f"SHA-256 mismatch for {path.name} (expected {expected}, got {actual})")


def download(url, path, expected):
    print("Fetching", path.name, flush=True)
    request = Request(url, headers={"User-Agent": "Jikimao-Inputs/1.0"})
    with build_opener(ReleaseRedirect()).open(request, timeout=60) as response:
        if response.status != 200:
            raise ValueError(f"Unexpected HTTP status for {path.name}: {response.status}")
        stage(response, path, expected)


def sense_files(tmp, required):
    archive = tmp / (SENSE + ".tar.bz2")
    download(SHERPA + "asr-models/" + archive.name, archive, SENSE_SHA256)
    wanted = {f"{SENSE}/{Path(name).name}": digest for name, digest in required.items()}
    # Archive names never become output paths. Only read the requested regular members.
    with tarfile.open(archive, "r|bz2") as bundle:
        for member in bundle:
            if member.name in wanted and member.isreg():
                with bundle.extractfile(member) as src:
                    stage(src, tmp / Path(member.name).name, wanted.pop(member.name))
                if not wanted:
                    return
    raise ValueError(f"Missing SenseVoice archive entries: {sorted(wanted)}")


def prepare(inputs, offline=False):
    inputs = inputs.resolve()
    pending, errors = {}, []
    for name, (digest, url) in manifest().items():
        if name.startswith("models/") and valid(SERVER / name, SERVER, digest):
            print("Verified source", name)
            continue
        path = inputs / name
        if valid(path, inputs, digest):
            print("Verified cache", name)
        elif path.exists():
            errors.append(f"SHA-256 mismatch, kept existing file: {path} (expected {digest})")
        elif offline:
            errors.append(f"Missing: {name}")
        else:
            pending[name] = digest, url
    if errors:
        raise ValueError("\n".join(errors))
    if not pending:
        return

    inputs.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=inputs, prefix=".prepare-") as folder:
        tmp = Path(folder)
        asr = {}
        for name, (digest, url) in pending.items():
            if url is None:
                asr[name] = digest
            else:
                target = tmp / name
                target.parent.mkdir(parents=True, exist_ok=True)
                download(url, target, digest)
        if asr:
            sense_files(tmp, asr)
        # Publish only verified files. Both operations fail if a concurrent writer won.
        publish = os.rename if os.name == "nt" else os.link
        for name in pending:
            target = inputs / name
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.is_symlink() or not target.resolve().is_relative_to(inputs):
                raise ValueError(f"Unsafe input path: {target}")
            staged = tmp / (target.name if pending[name][1] is None else name)
            publish(staged, target)
            print("Verified and added", name)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inputs", type=Path, required=True, help="Cache directory shared with build.py")
    parser.add_argument("--offline", action="store_true", help="Read-only verification without network access")
    args = parser.parse_args()
    try:
        prepare(args.inputs, args.offline)
    except (OSError, ValueError, HTTPException, tarfile.TarError) as exc:
        parser.exit(1, f"{exc}\n")
    print("All Windows build inputs verified.")


if __name__ == "__main__":
    main()
