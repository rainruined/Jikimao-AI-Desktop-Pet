"""Compile small offline NSIS fixtures. No launcher, installed app, desktop or microphone."""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from unittest.mock import patch

import build


def require(condition, label):
    if not condition:
        raise RuntimeError("Installer check failed: " + label)


def width(path):
    return len(str(path).encode("utf-16-le")) // 2


def fixture(root, inputs, name, *, personal=False, prompt=False, profile="猫 A", language=None):
    """Keep all target paths beside this test executable, even when /D= is omitted."""
    original = build.ROOT / "tools/windows/Installer.nsi"
    script = original.read_text("utf-8-sig")
    require("RequestExecutionLevel user" in script and
            'StrCpy $MicChoice ${BST_UNCHECKED}' in script and
            '!define MUI_FINISHPAGE_SHOWREADME_NOTCHECKED' in script and
            '!define MUI_FINISHPAGE_RUN "$INSTDIR\\极其猫.exe"' in script, "interactive choices")
    script = "\n".join(row for row in script.splitlines()
                       if not row.startswith(("!define MUI_FINISHPAGE_RUN", "!define MUI_FINISHPAGE_SHOWREADME")))
    script = script.replace("$LOCALAPPDATA", "$EXEDIR\\" + profile).replace("$DESKTOP", "$EXEDIR\\桌面")
    if language:
        # Skip the picker itself and run the real marker-writing branch with
        # the chosen NSIS language. Never create a shortcut or start the pet.
        anchor = "    IfSilent done"
        require(script.count(anchor) == 1, "installer marker branch")
        # NSIS applies language tables at the end of .onInit. Make this
        # selection at exactly the same point as the interactive picker.
        picker = "  ${Unless} ${Silent}\n    !insertmacro MUI_LANGDLL_DISPLAY\n  ${EndUnless}"
        require(script.count(picker) == 1, "installer picker")
        script = script.replace(picker, "  StrCpy $LANGUAGE ${LANG_" + language + "}")
        script = script.replace(anchor, "")
        script = script.replace("    languageReady:", "    languageReady:\n    Goto done")
    if prompt:
        # Exercise the suggestions without showing any UI. Keep /S for the
        # language dialog, shortcut creation, launch and microphone choices.
        branch = '  ${If} ${Silent}\n    ${If} $1 != ""'
        require(script.count(branch) == 1, "interactive destination branch")
        script = script.replace(branch, branch.replace("${Silent}", "0 == 1"))
        script = script.replace("    IfSilent done", r'''    FileOpen $0 "$INSTDIR\name.txt" w
    FileWriteUTF16LE $0 "$(ShortcutLabel)"
    FileClose $0
    IfSilent done''')
    folder = root / "tools/windows"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / original.name).write_text(script, "utf-8")
    out = root / (name + ".exe")
    (root / name).mkdir()
    # Use the real build substitutions and pinned, locally cached NSIS.
    with patch.object(build, "ROOT", root):
        build.installer(root / "payload", root / name, inputs, out, personal=personal)
    return out


def run(exe, destination=None, *, expected=0):
    # Keep /D= last and unquoted, including spaces. Only accept fixture paths.
    command = f'"{exe}" /S'
    if destination is not None:
        require(destination.resolve().is_relative_to(exe.parent), "test path outside scratch")
        command += " /D=" + str(destination)
    result = subprocess.run(command, executable=str(exe), cwd=exe.parent, timeout=30,
                            creationflags=subprocess.CREATE_NO_WINDOW)
    require(result.returncode == expected, f"{exe.name} status {result.returncode}, expected {expected}")


def check(root, inputs):
    base = root / "猫 A" / "Programs" / "Jikimao" / build.VERSION
    require(width(base) <= 86, "use a shorter work path")
    icon = root / "payload/client/resources/app/resources/icon.ico"
    icon.parent.mkdir(parents=True)
    shutil.copyfile(build.FRONT / "resources/icon.ico", icon)
    (root / "payload/ok.txt").write_bytes(b"inert")
    (root / "payload/tools").mkdir()
    (root / "payload/tools/inert.txt").write_bytes(b"inert")
    desktop = root / "桌面"
    desktop.mkdir()
    silent = fixture(root, inputs, "silent")
    run(silent)
    require((base / "ok.txt").read_bytes() == b"inert", "default per-user home")
    require({p.name for p in (base / "tools").iterdir()} == {"inert.txt"} and not list(desktop.iterdir()),
            "silent install has no options")
    (base / "ok.txt").write_bytes(b"untouched")
    run(silent, expected=12)

    explicit = root / "手動 한국어 1"
    explicit.mkdir()
    run(silent, explicit)
    require((explicit / "ok.txt").read_bytes() == b"inert", "custom empty folder")
    run(silent, explicit, expected=12)
    existing = root / "existing.file"
    existing.write_bytes(b"untouched")
    run(silent, existing, expected=13)
    require(existing.read_bytes() == b"untouched", "existing file preserved")
    limit = root / ("長" * (89 - width(root)))
    run(silent, limit)
    run(silent, Path(str(limit) + "字"), expected=11)

    for locale, nsis in (("en", "ENGLISH"), ("zh", "SIMPCHINESE"), ("ja", "JAPANESE"), ("ko", "KOREAN")):
        destination = root / ("language-" + locale)
        run(fixture(root, inputs, "picker-" + locale, language=nsis), destination)
        require((destination / "tools/ui-language.txt").read_bytes() == locale.encode("ascii"),
                "installer language marker " + locale)
        require(not list(desktop.iterdir()), "language fixture must not create shortcuts")

    old_name = "极其猫 " + build.VERSION
    old = desktop / (old_name + ".lnk")
    old.write_bytes(b"old shortcut")
    installer = fixture(root, inputs, "prompt", prompt=True)
    suggested = base.with_name(base.name + " (2)")
    suggested.mkdir()  # Empty directory from cancelling a prior installer.
    run(installer)
    require(old_name + " (2)" in (suggested / "name.txt").read_text("utf-16-le"), "suggested shortcut")
    (desktop / (old_name + " (2).lnk")).write_bytes(b"second shortcut")
    run(installer)
    third = base.with_name(base.name + " (3)")
    require(old_name + " (3)" in (third / "name.txt").read_text("utf-16-le"), "third copy")
    run(installer, root / "custom")
    require((root / "custom/ok.txt").is_file(), "explicit prompt path")
    require(old.read_bytes() == b"old shortcut" and (base / "ok.txt").read_bytes() == b"untouched",
            "existing installation preserved")
    run(fixture(root, inputs, "personal", prompt=True, personal=True))
    require((base.with_name(base.name + " 个人版") / "ok.txt").is_file(), "personal folder separated")
    long_name = "가" * (90 - width(root / "Programs/Jikimao" / build.VERSION))
    run(fixture(root, inputs, "long", prompt=True, profile=long_name))
    require((root / long_name / "Jikimao" / build.VERSION / "ok.txt").is_file(), "long profile fallback")
    run(fixture(root, inputs, "long-silent", profile=long_name), expected=12)
    print("NSIS destination, version, collision, Unicode and silent-install checks passed.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inputs", type=Path, required=True)
    parser.add_argument("--work", type=Path, required=True)
    args = parser.parse_args()
    if os.name != "nt":
        parser.error("Use 64-bit Windows with the offline installer inputs.")
    work = args.work.resolve()
    work.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="", dir=work) as folder:
        scratch = Path(folder).resolve()
        require(scratch.parent == work, "scratch directory")
        check(scratch, args.inputs.resolve())
