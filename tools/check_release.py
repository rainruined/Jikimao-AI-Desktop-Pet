"""Offline preflight using the project's Git ignore rules, without touching the real index."""
from collections import Counter
from pathlib import Path
import os
import re
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
PUBLIC_LIVE2D = re.compile(
    r"^body/jikimao-server/live2d-models/(?:(?:jikimao|StarCat_Reactions)/[^/]+(?:/[^/]+)*\.(?:moc3|json|png)|ATTRIBUTION\.md)$"
)
PUBLIC_MODEL_MANIFEST = "body/jikimao-server/model_dict.json"


def is_public_live2d(name):
    return name == PUBLIC_MODEL_MANIFEST or bool(PUBLIC_LIVE2D.match(name))


REJECT = re.compile(
    r"(?i)(?:^|/)(?:HANDOFF\.md|\.git|\.git-credentials|\.codex|\.ssh|\.aws|\.npmrc|\.pypirc|\.netrc|\.venv|__pycache__|"
    r"brain|client|node_modules|\.runtime|\.test-data|记忆|chat_history|logs|auths(?:-off)?|generated-images|"
    r"jikimao-backups|incomplete-chat_history|incomplete-记忆|读音修正\.txt|摸头台词\.txt|qq/config\.json|"
    r"tap_voice_cache|voice_?packs|voicebanks|reference_audio|live2d-models|\.env.*|conf\.ya?ml.*|mcp_servers\.json|credentials\.json|token\.json|"
    r"frontend-app/(?:public|resources(?!/icon\.(?:ico|png)$)|dist|\.asar-stage)|body/jikimao-server/(?:avatars|backgrounds|cache|"
    r"characters|frontend|models|web_tool|model_dict\.json))(?:/|$)"
    r"|\.(?:psd|psb|cmo3|can3|moc3|aivmx|aivm|vvm|vvvp|safetensors|zip|rar|7z|wav|mp3|flac|ogg|opus|aac|m4a|aiff|wma|"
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
    return [name.decode("utf-8") for name in raw.split(b"\0") if name]


def main():
    problems, types = [], Counter()
    total = 0
    files = candidates()
    for index, name in enumerate(files, 1):
        if secret_reasons(name.encode("utf-8")) or not name.isprintable():
            problems.append(("sensitive or invalid file name", f"candidate #{index}"))
            continue
        path = ROOT / name
        live2d_ok = is_public_live2d(name)
        if ((REJECT.search(name) and not live2d_ok) or path.is_symlink()
                or not path.is_relative_to(ROOT) or path.resolve() != path):
            problems.append(("local data or binary", f"candidate #{index}"))
            continue
        if not path.is_file():
            problems.append(("missing file", name))
            continue
        size = path.stat().st_size
        total += size
        ext = path.suffix.lower()
        types[ext] += 1
        max_size = 35 * 1024 * 1024 if live2d_ok and ext in {".moc3", ".png"} else 8 * 1024 * 1024
        if size > max_size:
            problems.append(("check file size", name))
            continue
        if ext not in TEXT and ext:
            if live2d_ok and ext in {".moc3", ".png"}:
                continue
            if ext not in {".gif", ".png"} and name != "frontend-app/resources/icon.ico":
                problems.append(("unreviewed file type", name))
            continue
        data = path.read_bytes()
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
