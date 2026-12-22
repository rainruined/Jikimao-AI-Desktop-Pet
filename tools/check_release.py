"""Offline preflight using the project's Git ignore rules, without touching the real index."""
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import os
import re
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
PUBLIC_CATALOG = "tools/public_live2d.json"
PUBLIC_GROK_PERSONA = "docs/characters/grok-chan.en.txt"
PUBLIC_GROK_PERSONA_SHA256 = "14322587a6e8d5d17596223fdeab0a8ff09ecb9fc6c1d34d9939b00f8ddb9ab6"
# Hand-reviewed runtime inventory and wardrobe from the public release. Changing
# an outfit requires an explicit review of its files, bindings and attribution.
PUBLIC_CATALOG_SHA256 = "f3f203fe7050efd1c2e11049b471494d5455a11042c5ffac851f02907b109e85"
PUBLIC_OUTFITS = ("StarCat_Reactions", "jikimao", "GrokChan")
PUBLIC_MODEL_DIR = "body/jikimao-server/live2d-models/"
PRIVATE_ARTWORK = re.compile(r"\.(?:psd|psb|cmo3|can3|clip|sai2?|kra|cmo|can)(?:\.|$)", re.I)
PUBLIC_LIVE2D = re.compile(
    r"^(?:(?:jikimao|StarCat_Reactions)/(?:[\w.-]+/)*[\w.-]+\.(?:moc3|png|"
    r"(?:model3|physics3|cdi3|exp3|motion3)\.json)"
    r"|GrokChan/(?:GrokChan\.(?:moc3|(?:model3|physics3|cdi3)\.json)|GrokChan\.4096/texture_00\.png"
    r"|Expressions/Expr(?:0[0-9]|1[0-7])\.exp3\.json|Motions/(?:AxeShow|Dismiss|Idle|Peace|Phone|Summon)\.motion3\.json)"
    r"|ATTRIBUTION\.md)$"
)
PUBLIC_MODEL_MANIFEST = "body/jikimao-server/model_dict.json"
# Only the approved, generated character voice can be a reference in source.
# Never scan an installed voice folder for files to include.
PUBLIC_AUDIO = {
    "tools/windows/samples/brat-hello.wav": "d6eed3691ca199cfdff510b87c04bdcea443bf345047c310405a83cb2b5e2669",
    "tools/windows/samples/brat-bye.wav": "8da9f22b981c9749f8cd7f6f7f72dfb5d8f6b0ee199d182c3dec7430ff997116",
    "tools/windows/samples/brat-cheer.wav": "6f0d1f0bf73b2582088b1ae4d7b03d74c77218aeb22fee028388d7535190e04f",
    "tools/windows/samples/brat-preview.wav": "d52a6b18dfea07acc46eaf35f3c75d8ea3a71263f15fe05cc463b255da6cc0df",
    "tools/windows/samples/brat.wav": "814cf02187e869b6b4b42ed376f2aa50232a0b4594dc85bc58d0ec71b0f8dd69",
}


def check_grok_persona(data: bytes) -> None:
    """Pin the public English preset independently from private role settings."""
    if sha256(data.replace(b"\r\n", b"\n")).hexdigest() != PUBLIC_GROK_PERSONA_SHA256:
        raise ValueError("Review the changed public Grok-chan preset")


def public_catalog():
    path = ROOT / PUBLIC_CATALOG
    if not path.is_file() or path.is_symlink() or path.resolve() != path:
        raise ValueError("Missing or unsafe public Live2D inventory")
    raw = path.read_bytes().replace(b"\r\n", b"\n")
    if sha256(raw).hexdigest() != PUBLIC_CATALOG_SHA256:
        raise ValueError("Review the changed public Live2D inventory")
    catalog = json.loads(raw)
    names = sorted(m["name"] for m in catalog["models"])
    if names != sorted(PUBLIC_OUTFITS) or any(
            not PUBLIC_LIVE2D.fullmatch(p) or PRIVATE_ARTWORK.search(p) or ".." in Path(p).parts
            for p in catalog["files"]):
        raise ValueError("Unexpected public Live2D runtime entry")
    return catalog


def public_live2d_files():
    """Exact package paths, independent of the current user's wardrobe."""
    return {PUBLIC_MODEL_DIR + name: digest for name, digest in public_catalog()["files"].items()}


def public_manifest(*, regular_first=False):
    rows = public_catalog()["models"]
    if regular_first:
        rows.sort(key=lambda row: PUBLIC_OUTFITS.index(row["name"]))
    # Preserve the byte representation of the reviewed Windows release.
    text = json.dumps(rows, ensure_ascii=False, indent=2) + "\n"
    return text.replace("\n", "\r\n").encode("utf-8")


def is_public_live2d(name):
    return name == PUBLIC_MODEL_MANIFEST or (
        name.startswith(PUBLIC_MODEL_DIR) and name in public_live2d_files())


def check_live2d_digest(name, data, expected):
    if name.endswith((".json", ".md")):
        data = data.replace(b"\r\n", b"\n")
    if sha256(data).hexdigest() != expected:
        raise ValueError("Changed Live2D runtime file")


def source_path(name):
    # Never use local model_dict.json, even if the caller explicitly requests it.
    return ROOT / (PUBLIC_CATALOG if name == PUBLIC_MODEL_MANIFEST else name)


def source_bytes(name):
    if name == PUBLIC_MODEL_MANIFEST:
        return public_manifest()
    data = source_path(name).read_bytes()
    if name.startswith(PUBLIC_MODEL_DIR):
        check_live2d_digest(name, data, public_live2d_files().get(name))
    elif name == PUBLIC_CATALOG:
        check_live2d_digest(name, data, PUBLIC_CATALOG_SHA256)
    elif name == PUBLIC_GROK_PERSONA:
        check_grok_persona(data)
    elif name in PUBLIC_AUDIO and sha256(data).hexdigest() != PUBLIC_AUDIO[name]:
        raise ValueError("Review changed synthetic audio")
    return data


REJECT = re.compile(
    rf"(?i)^(?!(?-i:{re.escape(PUBLIC_GROK_PERSONA)})$)docs/characters/|"
    r"(?:^|/)(?:HANDOFF\.md|\.git|\.git-credentials|\.codex|\.ssh|\.aws|\.npmrc|\.pypirc|\.netrc|\.venv|__pycache__|"
    r"brain|client|node_modules|\.runtime|\.test-data|记忆|chat_history|logs|auths(?:-off)?|generated-images|"
    r"jikimao-backups|incomplete-chat_history|incomplete-记忆|读音修正\.txt|摸头台词\.txt|qq/config\.json|"
    r"tools/[^/]*grokchan[^/]*\.py|GrokChan[^/]*\.html|[^/]*\.persona(?:\.[^/]*)?\.txt|"
    r"tap_voice_cache|voice_?packs|voicebanks|reference_audio|live2d-models|\.env.*|conf\.ya?ml.*|mcp_servers\.json|credentials\.json|token\.json|"
    r"frontend-app/(?:public|resources(?!/icon\.(?:ico|png)$)|dist|\.asar-stage)|body/jikimao-server/(?:avatars|backgrounds|cache|"
    r"characters|frontend|models|web_tool|model_dict\.json))(?:/|$)"
    rf"|{PRIVATE_ARTWORK.pattern}"
    r"|\.(?:moc3|aivmx|aivm|vvm|vvvp|safetensors|zip|rar|7z|wav|mp3|flac|ogg|opus|aac|m4a|aiff|wma|"
    r"npy|npz|pt|pth|ckpt|onnx(?:\.data)?|gguf|"
    r"(?:sqlite\w*|db)(?:-wal|-shm|-journal)?|pem|key|local\.(?:json|ya?ml|toml)|bat\.local|pfx|p12|"
    r"exe|dll|asar|log|bak|tmp|pyc)$"
)

# Bound generic matches, which also run over minified renderer bundles. Distinguish
# typical literal tokens from variable names, instructional prose and placeholders.
_TOKEN = (rb"(?:[A-Za-z0-9]{24,}|(?=[A-Za-z0-9_./+~-]{0,255}\d)"
          rb"(?=[A-Za-z0-9_./+~-]{0,255}[A-Za-z])[A-Za-z0-9_./+~-]{16,})")
SECRETS = {
    "provider token": rb"(?<![a-zA-Z0-9])(?:AIza[0-9A-Za-z_-]{28,}|AQ\.[a-zA-Z0-9_-]{25,}|xai-[A-Za-z0-9_-]{30,}|sk-(?:proj-)?[A-Za-z0-9_-]{25,})",
    "source control token": rb"(?:gh[psoru]_[a-zA-Z0-9]{30,}|github_pat_[\w]{55,})",
    "access token": rb"\b(?:ya29\.[A-Za-z0-9_.-]{20,}|hf_[A-Za-z0-9]{20,}|npm_[A-Za-z0-9]{30,}|"
                    rb"(?:AKIA|ASIA)[A-Z0-9]{16}\b|"
                    rb"eyJ[\w-]{8,}\.[\w-]{8,}\.[\w-]{8,})",
    "literal credential": (rb"""(?i)\b(?:[a-z0-9_-]{1,32}[_-])?(?:api[_-]?key|access[_-]?token|refresh[_-]?token|"""
                           rb"""auth[_-]?token|client[_-]?secret|password|secret[_-]?key|jikimao_key|token|secret)"""
                           rb"""['"]?[ \t]*[:=][ \t]*['"]?""" + _TOKEN),
    "authorization header": rb"(?i)\b(?:bearer|basic)[ \t]+" + _TOKEN,
    "URL credential": (rb"(?i)https?://[\w.-]{1,80}:[\w.+%~=:-]{10,}@|"
                       rb"[?&](?:key|api[_-]?key|access[_-]?token|signature|auth|password)=" + _TOKEN),
    "private key block": rb"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----",
    "user path": rb"(?i)[A-Z]:[\\/]+Users[\\/]+(?!Public\b|Default\b|USERNAME\b)[^\\/\s]+[\\/]",
}
TEXT = {".md", ".py", ".js", ".ts", ".cjs", ".tsx", ".json", ".yaml", ".toml", ".html", ".yml", ".css",
        ".sh", ".cmd", ".ps1", ".txt", ".xml", ".ini", ".svg", ".bat", ".mjs", ".cfg", ".gitignore", ".cs", ".nsi"}


def secret_reasons(data):
    """Return labels only. Never include a matched secret or source line."""
    return [reason for reason, pattern in SECRETS.items() if re.search(pattern, data)]


def candidates():
    work = ROOT / ".runtime/temp"
    work.mkdir(parents=True, exist_ok=True)
    # Also list already tracked files when this folder is itself a repository.
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    with tempfile.TemporaryDirectory(dir=work) as tmp:
        if (ROOT / ".git").exists():
            cmd = ["git", "-C", str(ROOT)]
        else:
            git_dir = str(Path(tmp) / "audit.git")
            subprocess.run(["git", "init", "--bare", "-q", git_dir], check=True, env=env)
            cmd = ["git", "--git-dir", git_dir, "--work-tree", str(ROOT)]
        raw = subprocess.check_output([*cmd, "-c", "core.excludesFile=" + os.devnull,
                                       "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
                                      cwd=ROOT, env=env)
    names = [name.decode("utf-8") for name in raw.split(b"\0") if name]
    if PUBLIC_CATALOG in names and PUBLIC_MODEL_MANIFEST not in names:
        names.append(PUBLIC_MODEL_MANIFEST)
    return names


def main():
    problems, types = [], Counter()
    total = 0
    files = candidates()
    try:
        if PUBLIC_CATALOG in files:
            if not public_live2d_files().keys() <= set(files):
                problems.append(("missing public Live2D runtime", PUBLIC_CATALOG))
            if PUBLIC_GROK_PERSONA not in files:
                problems.append(("missing public Grok-chan preset", PUBLIC_GROK_PERSONA))
        elif any(name == PUBLIC_MODEL_MANIFEST or name.startswith(PUBLIC_MODEL_DIR) for name in files):
            print("Missing public Live2D inventory.")
            return 1
    except (OSError, ValueError):
        print("Public Live2D inventory needs review.")
        return 1
    for index, name in enumerate(files, 1):
        if secret_reasons(name.encode("utf-8")) or not name.isprintable():
            problems.append(("sensitive or invalid file name", f"candidate #{index}"))
            continue
        path = source_path(name)
        live2d_ok = is_public_live2d(name)
        if ((REJECT.search(name) and not live2d_ok and name not in PUBLIC_AUDIO) or path.is_symlink()
                or not path.is_relative_to(ROOT) or path.resolve() != path):
            problems.append(("local data or binary", f"candidate #{index}"))
            continue
        if not path.is_file():
            problems.append(("missing file", name))
            continue
        size = len(public_manifest()) if name == PUBLIC_MODEL_MANIFEST else path.stat().st_size
        total += size
        ext = path.suffix.lower()
        types[ext] += 1
        max_size = 35 * 1024 * 1024 if live2d_ok and ext in {".moc3", ".png"} else 8 * 1024 * 1024
        if size > max_size:
            problems.append(("check file size", name))
            continue
        if ext not in TEXT and ext:
            if name in PUBLIC_AUDIO or live2d_ok and ext in {".moc3", ".png"}:
                try:
                    source_bytes(name)
                except (OSError, ValueError):
                    problems.append(("review changed public asset", name))
                continue
            if ext not in {".gif", ".png"} and name != "frontend-app/resources/icon.ico":
                problems.append(("unreviewed file type", name))
            continue
        try:
            data = source_bytes(name)
        except (OSError, ValueError):
            problems.append(("review changed source file", name))
            continue
        if b"\0" in data:
            problems.append(("binary in text file", name))
        problems.extend((reason, name) for reason in secret_reasons(data))
    print(f"Git candidates: {len(files)} files, {total / 1048576:.2f} MiB.")
    print("File types:", dict(sorted(types.items())))
    for reason, name in problems:
        print(reason, name)
    print(f"{len(problems)} findings. Check licenses and unrecognized secrets manually before publication.")
    return int(bool(problems))


if __name__ == "__main__":
    raise SystemExit(main())
