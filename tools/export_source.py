"""Export the reviewed source tree. Never include installed runtimes or personal state."""
import argparse
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import sys
import zipfile

import check_release as review

sys.path.insert(0, str(review.ROOT / "body/jikimao-server/src"))
from jikimao_server import skin_library as _skins


def _public_live2d_files():
    server = review.ROOT / "body/jikimao-server"
    by_name = {item["name"]: item for item in _skins.read(_skins.MANIFEST)}
    allowed = {review.PUBLIC_MODEL_MANIFEST, "body/jikimao-server/live2d-models/ATTRIBUTION.md"}
    for name in ("StarCat_Reactions", "jikimao"):
        for path in _skins.files(_skins.manifest_path(server, by_name[name])):
            allowed.add(path.relative_to(review.ROOT).as_posix())
    return allowed


PUBLIC_LIVE2D_FILES = _public_live2d_files()

# Only these reviewed artwork and synthetic demo files may enter the source ZIP.
IMAGES = {
    "docs/media/outfits.png": "5f37a1fe5e3d667cc9e3524ed2f5ded58edf4c7f2477ab1585c02cf1aa2aae87",
    "docs/media/desktop.gif": "ac3f1f1a74e850bb8e5d6ce9c1bc99baead061a6ddc238c6b37931e0121b38c7",
    "docs/media/companion.gif": "a6c95726aa1b1b4b6d4f141ac44c5d94d0913331056b6118f80039f3404d8b40",
    "docs/media/friend.png": "cfca1739868d0ade57b4a844cd5e38f9efaf5a30b8af843a2e0656c75024a6a5",
    "docs/media/host.png": "10eda9e2b991a5319e4d11cefbf296a525692ec53a1906933896ec98c24744ab",
    "docs/media/portrait.png": "6d53504df32a9c3cc62b3185019c3fa29c5502c4b46478e34a03738fa8b00fee",
    "docs/media/watch.png": "e170937ffffe8106a751b167c1f41418cdb0e283e2477e72c41cef9b7813b3c3",
    "docs/media/watch.gif": "1e7a94f0a0ea02e4bdaa8a44a7a850530d420a78b72ea33512e77c2a8d959568",
    "frontend-app/resources/icon.ico": "fcf840a8c4162cdb4f708c8fa094473ac63a5c66aa19adf4d6d4c4368696cd8c",
    "frontend-app/resources/icon.png": "3ae3e3b090431a2aa7a77f6f003f770c5c7b2bf3dc6828750e9f10463a229a59",
    "docs/media/voice.png": "7faa4a53f166cd504bbb309c9b37f24ea85bb99d910bec8b7d51fa24213cfc79",
    "docs/media/setup.png": "8a52c2ce90770f3f2f09eb92fc30746483732ce521816cdb7a23c47c37e25fd5",
    "docs/media/profile.png": "36a2bc1c9c4dab898387174ae930f5ff9b252215f9b08d0cbdffbffac2958350",
    "docs/media/setup.gif": "ac20b5ac70f27620d7b57a18b2a9d48d6e7e70200527820848be2e1d1c05283e",
    "docs/media/voice.en.png": "6a3f995cc6920531f23926232743cf3d35fe98ee1cd3926df512df0236a92a96",
    "docs/media/setup.en.png": "9a3530f0e3605b788854c5458f3b8dd8f7cf4b9a40c13840b91ccd5c0c813997",
    "docs/media/profile.en.png": "4b3744576538bed5bf4af8da845b30e8703b67aa96bd6561a719302f0a4812f5",
    "docs/media/setup.en.gif": "515e5c0bae19d644b73bbac82121cdca999ee2cd5877939c80c421449cbb88f9",
    "docs/media/voice.ja.png": "9ef00f73f36d15fbee12c3dd3b1d260ae48c0750ab317e3fa209dc89df3728f3",
    "docs/media/setup.ja.png": "15d0c7f9b288461d9e367fb9f7e104b9bff8556509121a80738b2df31d1a522d",
    "docs/media/profile.ja.png": "c4f13458523fefaf811617de7dbde4a4b31179bc10fed1a1911973ed8d81e2d9",
    "docs/media/setup.ja.gif": "c9a883370fb30f91a478ebbe5067cfa8aa52b7fb0e8fa74212b025f1a5a026c5",
    "docs/media/voice.ko.png": "4b46470878a94d0448e5a1c9f78b2b197de895f064cf5707c1044960cf52cef1",
    "docs/media/setup.ko.png": "e8a057a8f43f84318b9a53ca0365e6d35a242b9fcb65353f14885a8a1bca101d",
    "docs/media/profile.ko.png": "17c675d12a2a1c74e175c2fbeecc92869f7a44a4dd7a5a7252a9617eb776d415",
    "docs/media/setup.ko.gif": "32ffc7418ee5e2265eb04b1109af823e4d80dbe87258fd6613dc4ca05c17f8c1",
    "docs/media/light.gif": "0e651ae0c0f4bc989674568943483575e6067b95c3993783830fed452954c029",
    "docs/media/calendar.gif": "9f9f000f8126addf3db62a28e6a7aa928c1f1edcee58c795c038c00835d22d28",
    "docs/backend-comparison.png": "80a49c70d760e2c0c39b785cc7647bf2a431cc7c6c185e1a1f273f8bf301e5fb",
    "frontend-app/src/components/orbit/frames/idle.png": "5d7b32e64ea06f2e302b0f987b5cef038c5c838c8f773d9b1991b43989db1fa4",
    "frontend-app/src/components/orbit/frames/sheet.png": "ef7e18e800c5728d7bae49d1023efc082dc7ecce06a204c23a12033932ae486e",
}
REQUIRED = set(IMAGES) | PUBLIC_LIVE2D_FILES | {
    "README.en.md", "README.ja.md", "README.ko.md", "tools/windows/Guide.txt",
    "tools/windows/Guide.en.txt", "tools/windows/Guide.ja.txt", "tools/windows/Guide.ko.txt",
    ".gitignore", "README.md", "body/jikimao-server/LICENSE", "body/jikimao-server/LICENSE-Live2D.md",
    "frontend-app/package-lock.json", "frontend-app/src/components/orbit/frames/manifest.json",
    "tools/windows/build.py", "tools/windows/prepare_inputs.py", "tools/windows/requirements-windows.txt",
}


def read_source(name):
    if not name.isprintable() or review.secret_reasons(name.encode("utf-8")):
        raise ValueError("Sensitive filename omitted")
    path = review.ROOT / name
    live2d_ok = name in PUBLIC_LIVE2D_FILES and review.is_public_live2d(name)
    max_size = 35 * 1024 * 1024 if live2d_ok and path.suffix.lower() in {".moc3", ".png"} else 8 * 1024 * 1024
    if ((review.REJECT.search(name) and not live2d_ok) or path.is_symlink() or not path.is_file()
            or path.resolve() != path or not path.is_relative_to(review.ROOT)
            or path.stat().st_size > max_size):
        raise ValueError(f"Check input path {name}")
    raw = path.read_bytes()
    if name in IMAGES:
        if sha256(raw).hexdigest() != IMAGES[name]:
            raise ValueError(f"Review changed image {name}")
        return raw
    if live2d_ok and path.suffix.lower() in {".moc3", ".png"}:
        return raw
    if path.suffix and path.suffix.lower() not in review.TEXT:
        raise ValueError(f"Review new file type {name}")
    if b"\0" in raw or review.secret_reasons(raw):
        raise ValueError(f"Non-text content or possible credentials in {name}")
    return raw


def collect():
    names = sorted(review.candidates())
    if not REQUIRED.issubset(names) or len({n.casefold() for n in names}) != len(names):
        raise ValueError("Some paths are missing or duplicated")
    payload = BytesIO()
    with zipfile.ZipFile(payload, "w") as archive:
        for name in names:
            # A stable timestamp avoids disclosing local edit times.
            member = zipfile.ZipInfo(name)
            member.create_system = 3
            member.external_attr = 0o100644 << 16
            archive.writestr(member, read_source(name), zipfile.ZIP_DEFLATED, compresslevel=7)
    with zipfile.ZipFile(payload) as archive:
        if archive.testzip() is not None or names != archive.namelist():
            raise RuntimeError("Source archive verification failed")
        for name in names:
            if read_source(name) != archive.read(name):
                raise RuntimeError(f"File changed while building the archive: {name}")
    return payload.getvalue()


def export(path):
    if path.suffix.lower() != ".zip" or path.exists() or path.is_symlink():
        raise ValueError("Please choose a new ZIP file")
    if review.main():
        raise ValueError("Source preflight failed")
    data = collect()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as handle:
        handle.write(data)
    if data != path.read_bytes():
        raise RuntimeError("Source archive did not copy correctly")
    print(sha256(data).hexdigest(), path.name)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    export(parser.parse_args().output)
