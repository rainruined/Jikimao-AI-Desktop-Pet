"""Generate a single offline page next to an audited public package and source archive."""
import argparse
import base64
import hashlib
from html import escape
from pathlib import Path
import re
import zipfile

HERE = Path(__file__).resolve().parent
ART = HERE.parents[1] / "docs/media"


def embedded(path: Path, mime: str):
    raw = path.read_bytes()
    if len(raw) > 8 * 1024 * 1024:
        raise ValueError("Use a small public example image")
    if mime == "image/png" and not raw.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("Not a PNG image")
    if mime == "image/gif" and not raw.startswith((b"GIF87a", b"GIF89a")):
        raise ValueError("Not a GIF image")
    return "data:" + mime + ";base64," + base64.b64encode(raw).decode("ascii")


def sha(path):
    obj = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            obj.update(chunk)
    return obj.hexdigest()


def render(version, *, size, digest, example):
    if not re.fullmatch(r"\d+\.\d+\.\d+", version) or not re.fullmatch("[a-f0-9]{64}", digest):
        raise ValueError("Invalid version or hash")
    text = (HERE / "Download.html").read_text("utf-8-sig")
    guides = []
    for lang, title in (("en", "English"), ("ja", "日本語"), ("ko", "한국어")):
        body = (HERE / f"Guide.{lang}.txt").read_text("utf-8-sig").strip()
        guides.append(f'<details lang="{lang}"><summary>{title}</summary><pre id="guide-{lang}">{escape(body)}</pre></details>')
    fields = {"EXE": f"Gemini-Chan-{version}-Windows-x64.exe", "SOURCE": f"Gemini-Chan-{version}-Source.zip",
              "GUIDES": "\n".join(guides),
              "VERSION": version, "SIZE": f"{size / 1e6:.1f}", "SHA": digest,
              "CAT": embedded(ART / "portrait.png", "image/png"),
              "DESKTOP": embedded(ART / "desktop.gif", "image/gif"),
              "WATCH": embedded(ART / "watch.gif", "image/gif"),
              "ICON": embedded(HERE.parents[1] / "frontend-app/resources/icon.png", "image/png"),
              "CALENDAR": embedded(example, "image/png")}
    for key, value in fields.items():
        text = text.replace("@@" + key + "@@", value)
    if "@@" in text or "-Personal.exe" in text:
        raise ValueError("Review download links")
    return text


def generate(directory, version, example):
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        raise ValueError("Version should be major.minor.patch")
    directory = directory.resolve(strict=True)
    exe = directory / f"Gemini-Chan-{version}-Windows-x64.exe"
    source = directory / f"Gemini-Chan-{version}-Source.zip"
    if any("-personal" in p.name.lower() for p in directory.iterdir()):
        raise RuntimeError("Keep the personal package in its own private folder")
    if any(p.is_symlink() or not p.resolve(strict=True).is_relative_to(directory) for p in (exe, source)):
        raise ValueError("External link in download folder")
    if not zipfile.is_zipfile(source):
        raise ValueError("Source file must be an audited ZIP archive")
    digest = sha(exe)
    result = render(version, size=exe.stat().st_size, digest=digest, example=example)
    manifest = f"{digest}  {exe.name}\n{sha(source)}  {source.name}\n"
    for name, payload in (("index.html", result), ("SHA256SUMS.txt", manifest)):
        target = directory / name
        if target.exists() and target.read_text("utf-8") != payload:
            raise FileExistsError(f"Refusing to replace {name}. Use a new output folder.")
    for name, payload in (("index.html", result), ("SHA256SUMS.txt", manifest)):
        target = directory / name
        if not target.exists():
            with target.open("x", encoding="utf-8", newline="\n") as out:
                out.write(payload)


if __name__ == "__main__":
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("directory", type=Path)
    args.add_argument("--version", required=True)
    args.add_argument("--example", type=Path, required=True, help="Calendar PNG from synthetic data only")
    options = args.parse_args()
    generate(options.directory, options.version, options.example)
