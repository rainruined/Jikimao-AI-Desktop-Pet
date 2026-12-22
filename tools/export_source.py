"""Export the reviewed source tree. Never include installed runtimes or personal state."""
import argparse
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import zipfile

import check_release as review

PUBLIC_LIVE2D_FILES = set(review.public_live2d_files()) | {review.PUBLIC_MODEL_MANIFEST}

# Only these reviewed artwork and synthetic demo files may enter the source ZIP.
IMAGES = {
    "docs/backend-comparison.png": "80a49c70d760e2c0c39b785cc7647bf2a431cc7c6c185e1a1f273f8bf301e5fb",
    "docs/media/calendar.en.gif": "bac1f0837a28390243584c0745d798ab7958837c81dc63f9968858316138031d",
    "docs/media/calendar.gif": "2d7d78d36ece34aee7ecce34c445276ec0cd7d48840a655a4e7ad4108ae3f33c",
    "docs/media/calendar.ja.gif": "7ab3645e368459ec4e7402c92d291d65d0743fd61edf24ecab1cbf4807a670f0",
    "docs/media/calendar.ko.gif": "6905c10c501a1763f937ac7dbcbc6fa7a9132b0990dc1b57dc639b8883084c9e",
    "docs/media/companion.en.gif": "8644b289b749066f643b85c821532ead08a0fc54e473ca15f12e9db96e98ddad",
    "docs/media/companion.gif": "c7f51eec5d2cde6a5f4dce95e182eae00857b660c446255b5c4ffcfd8d70c698",
    "docs/media/companion.ja.gif": "7d5dcad90bab75019785199deb978ea39885dc6a08d7f04f971d1cae1d62666c",
    "docs/media/companion.ko.gif": "632484885a630d62b2f0c12716e4652d6de1ff681992c7596ebc621daa69ea9b",
    "docs/media/desktop.en.gif": "9fd8b8f814135828fe85fd2b3c07f87b1ab3acd7f6d1b3e288a42aec231b5f7d",
    "docs/media/desktop.gif": "3bad348d8c3a2cf1740df456c1b3786a323d15224135993bc0f224594a8b3dd9",
    "docs/media/desktop.ja.gif": "d7a95b6296d17b24c03f853d99a7ab08751c8832f98858a9880411c7a35e5b49",
    "docs/media/desktop.ko.gif": "89536e957b3636b4245d122ba7dbcaa669b9887b123fe7816f30d8d211266e1d",
    "docs/media/friend.png": "cfca1739868d0ade57b4a844cd5e38f9efaf5a30b8af843a2e0656c75024a6a5",
    "docs/media/grok.en.gif": "153d0f63313c5c6011cc5d137e537c02ed8866bcfb1bc4c169b5ca80e14401e4",
    "docs/media/grok.en.png": "f4f2bff500cdba476b94938eb410aade51a80dd27685d7c17be71e221f17d798",
    "docs/media/grok.gif": "b0e31044d915902c06e01bfdbde0f92f590af14cd869068349d3141ccffa88cb",
    "docs/media/grok.ja.gif": "9f38161337f62f94cfb41627c87cf17892a027052ef079c80b589ead7df4e58a",
    "docs/media/grok.ja.png": "0d76671768957302d7c1917f3a7b4c94b3d302b089f3bb847b6a85fae9856871",
    "docs/media/grok.ko.gif": "fd478eee7022e4750f9f7f4c6eaf1d5ce17fda862fbe49a60fab0720bf4b3ed2",
    "docs/media/grok.ko.png": "1ee0d1467d0644625b4ad69b5a4fc12ec0e4b074d2d453cdace8c6d7e3eefa84",
    "docs/media/grok.png": "0a2d9b6909b72c4bf8e5ed3ced80215cbf3cfdc97ed17d4450b93bef75eb0de4",
    "docs/media/host.png": "10eda9e2b991a5319e4d11cefbf296a525692ec53a1906933896ec98c24744ab",
    "docs/media/light.gif": "0e651ae0c0f4bc989674568943483575e6067b95c3993783830fed452954c029",
    "docs/media/memory.en.png": "778d5a9b40bb1a1ad3aba524f3c6ba37509ec3b55065d2ad11b3d05ab9d80073",
    "docs/media/memory.ja.png": "7febdb189c684217f9e8aac9abb9b856ca12691ce0257776f3964ee07ab4efda",
    "docs/media/memory.ko.png": "3dd31c0fad768d64f2b422dfae0888f9d3e1dd7d6fe27af15fc120a6ca133fc8",
    "docs/media/memory.png": "0daf5461bbf28288da91a31e55d2e5349db17395b48db31798b8c30a560d149c",
    "docs/media/outfits.png": "a057c7371e9a4ef66ed7ccf357a1658ab1cd990a6769fe4d2dc79aed473db6bf",
    "docs/media/portrait.png": "6d53504df32a9c3cc62b3185019c3fa29c5502c4b46478e34a03738fa8b00fee",
    "docs/media/profile.en.png": "c48051c814d7ac60628c14c579c9d429784a01f04a9962ae870cb29f81a94fb6",
    "docs/media/profile.ja.png": "ad927706f8d24d6f3f4d4fab17ed992b1b50a8ac4d855229ecb5a65c22355e67",
    "docs/media/profile.ko.png": "8efb962d2ceac0ea9af7dff77439cf391e2bc419137cc2dc227091dc53c14632",
    "docs/media/profile.png": "2416fe2f491758614c03a4e63a07c8a97249938a232a64ce65bd0de7014f3cb3",
    "docs/media/setup.en.gif": "1ce57299f690e415617800ee614d4ab4c90f1e013548831cde1472b6f81429c3",
    "docs/media/setup.en.png": "d04d06bcf158626c5245a76cba337a56c349f0d328bfe06a33d9ecb6bd624eb1",
    "docs/media/setup.gif": "f5ba8e27a74bd9fe01d28091e9efef064249b7b7d8dc04ae1cb5ae83803c7d46",
    "docs/media/setup.ja.gif": "a150334f6d80703b2ab07bc35d616b4e4315b9485519d52ad49251023849db62",
    "docs/media/setup.ja.png": "37a43b99092b6ec953dcd86d08e61e9e0952a71ff2eb62ae087d6681363df466",
    "docs/media/setup.ko.gif": "1bf9b33a68ec7aa4914317fbc86e92ae5d3866c40b1094ad9df3ebb2fe5d35be",
    "docs/media/setup.ko.png": "c51d3209b750cf169a906a779e33ca1dacaea017f92156332c47196ffec7cad9",
    "docs/media/setup.png": "f7aa4ede7cef2cd27a35440ec31f6bb1e77d81279942f4b1566083cdb384b615",
    "docs/media/voice.en.png": "837dc5a61031488ea4f1e99b9d5f06cb57214b9dd78c821e6eaa312a642b82d3",
    "docs/media/voice.ja.png": "18e1e339a6ee6bb1f910cb9047f7cf544b819cbf07a61e92ef316016f3c0594b",
    "docs/media/voice.ko.png": "f2b82cdab9f37a1d516cf144724699e6c4fb938bb1e1053a8b8ba451d718625e",
    "docs/media/voice.png": "49e909cf4557afdc5152d0eda5e26eac2415332bb0a5810cc439cbcb9cd86bb5",
    "docs/media/watch.en.gif": "42013e24e8220d0b69d73d127384c0e8570e0f162ec7013e1480335d39338ecf",
    "docs/media/watch.en.png": "c0ce66a96cf1141b726e36e025d6d9bb6bd7e418417f9b1f6cd60b48f62b5e56",
    "docs/media/watch.gif": "b518e3b81e8bcb681aa68350829a738708faad683d8e0a1a1ead660a580ec946",
    "docs/media/watch.ja.gif": "6db194cab83811bb8cd438a5c9d21188f0d969b4e17542fd4f01c6e62a3a290b",
    "docs/media/watch.ja.png": "1849a3750441394698e37fff862867ae152ea82453268cc26251296e1718bd5d",
    "docs/media/watch.ko.gif": "3c18cf8566d49f8eef41d8ccf36bdc05cf08ae8795488b1dc742363c794c1d16",
    "docs/media/watch.ko.png": "c4a9a165b47314eb71ae132455e2ef15f2315afc527d8fe4d03c902c06fbc99d",
    "docs/media/watch.png": "4475c401d163f86bd6f0e2960888c8f1879bc79d3ef8cfd0d892a754941bc312",
    "frontend-app/resources/icon.ico": "fcf840a8c4162cdb4f708c8fa094473ac63a5c66aa19adf4d6d4c4368696cd8c",
    "frontend-app/resources/icon.png": "3ae3e3b090431a2aa7a77f6f003f770c5c7b2bf3dc6828750e9f10463a229a59",
    "frontend-app/src/components/orbit/frames/idle.png": "5d7b32e64ea06f2e302b0f987b5cef038c5c838c8f773d9b1991b43989db1fa4",
    "frontend-app/src/components/orbit/frames/sheet.png": "ef7e18e800c5728d7bae49d1023efc082dc7ecce06a204c23a12033932ae486e",
}
REQUIRED = set(IMAGES) | PUBLIC_LIVE2D_FILES | set(review.PUBLIC_AUDIO) | {
    review.PUBLIC_CATALOG, review.PUBLIC_GROK_PERSONA,
    "README.en.md", "README.ja.md", "README.ko.md", "tools/windows/Guide.txt",
    "tools/windows/Guide.en.txt", "tools/windows/Guide.ja.txt", "tools/windows/Guide.ko.txt",
    ".gitignore", "README.md", "body/jikimao-server/LICENSE", "body/jikimao-server/LICENSE-Live2D.md",
    "frontend-app/package-lock.json", "frontend-app/src/components/orbit/frames/manifest.json",
    "tools/windows/build.py", "tools/windows/prepare_inputs.py", "tools/windows/requirements-windows.txt",
    "tools/windows/voice_inputs.json", "tools/windows/bii_inputs.json", "tools/windows/Bii-notices.txt",
    "tools/windows/brat_inputs.json", "tools/windows/Brat-notices.txt",
}


def read_source(name):
    if not name.isprintable() or review.secret_reasons(name.encode("utf-8")):
        raise ValueError("Sensitive filename omitted")
    path = review.source_path(name)
    live2d_ok = name in PUBLIC_LIVE2D_FILES
    max_size = 35 * 1024 * 1024 if live2d_ok and path.suffix.lower() in {".moc3", ".png"} else 8 * 1024 * 1024
    if ((review.REJECT.search(name) and not live2d_ok and name not in review.PUBLIC_AUDIO)
            or path.is_symlink() or not path.is_file()
            or path.resolve() != path or not path.is_relative_to(review.ROOT)
            or path.stat().st_size > max_size):
        raise ValueError(f"Check input path {name}")
    raw = review.source_bytes(name)
    if name in IMAGES:
        if sha256(raw).hexdigest() != IMAGES[name]:
            raise ValueError(f"Review changed image {name}")
        return raw
    if name in review.PUBLIC_AUDIO or live2d_ok and path.suffix.lower() in {".moc3", ".png"}:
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
