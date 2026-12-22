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


def render(version, *, size, digest, example, source: zipfile.ZipFile | None = None):
    if not re.fullmatch(r"\d+\.\d+\.\d+", version) or not re.fullmatch("[a-f0-9]{64}", digest):
        raise ValueError("Invalid version or hash")
    text = (HERE / "Download.html").read_text("utf-8-sig")
    # The 0.3.9 release has two outfits for one character and a different wizard.
    header_version = re.compile(r"(?<!\d)" + re.escape(version) + r"(?![\d.])")
    if version != "0.3.9" and not header_version.search((HERE / "Guide.txt").read_text("utf-8-sig").partition("\n")[0]):
        raise ValueError(f"Use the download template for {version}")
    text = re.sub(r"@@CURRENT@@(.*?)@@LEGACY@@(.*?)@@END@@",
                  r"\2" if version == "0.3.9" else r"\1", text, flags=re.S)
    guides = []
    for lang, title in (("en", "English"), ("ja", "日本語"), ("ko", "한국어")):
        name = f"Guide.{lang}.txt"
        if source is None:
            body = (HERE / name).read_text("utf-8-sig").strip()
        else:
            # Read only the matching release's plain text. Never extract or run archive content.
            entries = [p for p in source.infolist() if p.filename == "tools/windows/" + name]
            if len(entries) != 1 or entries[0].file_size > 256 * 1024:
                raise ValueError(f"Check {name} in the public source archive")
            body = source.read(entries[0]).decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n").strip()
        if not header_version.search(body.partition("\n")[0]) or "@@" in body or "\x00" in body:
            raise ValueError(f"Use the {version} edition of {name}")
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
    with zipfile.ZipFile(source) as archive:
        result = render(version, size=exe.stat().st_size, digest=digest, example=example, source=archive)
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
