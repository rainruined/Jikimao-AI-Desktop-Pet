"""Recoverable deletion of one character. The catalog is the commit point."""
from contextlib import contextmanager
from hashlib import sha256
import json
from pathlib import Path
import re
import shutil
from uuid import uuid4

from . import companion_images as images
from .memory_scope import DEFAULT_ROLE, _role_folder, atomic_write, history_dir, memory_root, validate_role, write_lock
from .task_budget import usage_folder

_JOURNAL = ".role-erase.local.json"
_CONNECTIONS = "connections.local.json"
_PERMISSIONS = "permissions.roles.local.json"


def _folders(uid: str) -> list[Path]:
    if validate_role(uid) == DEFAULT_ROLE:
        raise PermissionError("The original character keeps files outside her role folder")
    paths = [_role_folder(memory_root(), uid, child="roles"), history_dir(uid), usage_folder(uid)]
    return list(dict.fromkeys(paths))


def _check(path):
    if path.is_symlink() or path.resolve() != path.parent.resolve() / path.name:
        raise PermissionError("Linked role storage")


def restore_legacy(uid):
    # Old versions left no commit record. Only reconnect a known character's
    # missing folder. Never treat an arbitrary .removing-* prefix as consent.
    for original in _folders(uid):
        old = original.with_name(".removing-" + uid)
        if old.is_dir():
            _check(old)
            if original.exists() or old.resolve().name != old.name:
                raise FileExistsError("Two copies of the character's files")
            old.rename(original)


def version(text):
    return sha256(text.encode("utf-8")).hexdigest() if text is not None else None


def catalog_text(path):
    try:
        return path.read_text("utf-8-sig")
    except FileNotFoundError:
        return None


@contextmanager
def _settings_lock(parent):
    # Use the same locks as the connection and permission editors.
    connections, grants = parent / _CONNECTIONS, parent / _PERMISSIONS
    for path in (connections, grants):
        _check(path)
    with write_lock(connections).acquire(timeout=0), write_lock(grants).acquire(timeout=0):
        yield


def _paths(parent, plan):
    """Rebuild every path from its trusted root, never from an absolute path in a journal."""
    uid, token = plan["uid"], plan["token"]
    if not re.fullmatch("[a-f0-9]{32}", token):
        raise ValueError("Invalid role deletion")
    prefix = ".jkm-erase-" + token + "-"
    for original in _folders(uid):
        yield original, original.with_name(prefix + uid)
    if plan["images"]:
        _check(images.GALLERY_DIR)
    for name in plan["images"]:
        match = images._NAME.fullmatch(name)
        if not match or not images._owned(match, uid):
            raise ValueError("Image does not belong to this character")
        yield images.GALLERY_DIR / name, images.GALLERY_DIR / (prefix + name)
    for name in plan["settings"]:
        if name not in (_CONNECTIONS, _PERMISSIONS):
            raise ValueError("Invalid character settings file")
        yield parent / name, parent / (prefix + name)


def _finish(journal, plan, committed):
    # Idempotent even if the process stopped in the middle of a rollback.
    issue = None
    for original, staged in reversed(list(_paths(journal.parent, plan))):
        try:
            _check(staged)
            if not staged.exists():
                continue
            if committed:
                if staged.is_dir():
                    shutil.rmtree(staged)
                else:
                    staged.unlink()
            elif original.exists():
                # The only files replaced before the commit are the two
                # settings maps. Never overwrite a newer file on recovery.
                _check(original)
                expected = plan["settings"].get(original.name)
                if not expected or version(catalog_text(original)) != expected:
                    raise FileExistsError("Character files have changed since deletion began")
                staged.replace(original)
            else:
                staged.rename(original)
        except OSError as exc:
            issue = exc  # Still restore every other file we can.
    if issue:
        raise issue
    journal.unlink()


@contextmanager
def catalog_lock(path, owner, *, startup=False):
    """Serialize processes, including startup recovery, before any settings are read."""
    _check(path.parent)
    _check(path)
    journal = path.with_name(_JOURNAL)
    with write_lock(path):
        _check(journal)
        text = catalog_text(path)
        if journal.exists():
            plan = json.loads(journal.read_text("utf-8"))
            state = version(text)
            if (not state or state not in (plan["before"], plan["after"])
                    or validate_role(plan["uid"]).casefold() == owner.casefold()):
                raise PermissionError("Cannot determine the outcome of a character deletion")
            if state == plan["after"]:
                # The role is already gone. A late lock on a staged file
                # must not prevent the remaining characters from starting.
                try:
                    _finish(journal, plan, True)
                except OSError:
                    if not startup:
                        raise
            else:
                with _settings_lock(path.parent):
                    _finish(journal, plan, False)
        yield text


@contextmanager
def erase_files(uid, path, connections, before, after):
    """Called with the catalog lock. A crash leaves only names and digests in the journal."""
    from . import tool_policy

    if (connections.invalid or connections.path != path.with_name(_CONNECTIONS)
            or tool_policy._role_file() != path.with_name(_PERMISSIONS)):
        raise PermissionError("Cannot safely edit character settings")
    restore_legacy(uid)
    _check(images.GALLERY_DIR)
    journal = path.with_name(_JOURNAL)
    with _settings_lock(path.parent):
        # Validate both shared stores in full, preserving all unrelated rows.
        connections._read()
        tool_policy._read_profiles(path.with_name(_PERMISSIONS))
        updates = {}
        for name in (_CONNECTIONS, _PERMISSIONS):
            contents = catalog_text(path.with_name(name))
            if contents is not None:
                rows = json.loads(contents)
                if uid in rows:
                    del rows[uid]
                    updates[name] = json.dumps(rows, ensure_ascii=False, indent=2)
        plan = {"uid": uid, "token": uuid4().hex, "before": before, "after": after,
                "images": [file.name for file in images.gallery_files(uid)],
                "settings": {name: version(text) for name, text in updates.items()}}
        pairs = list(_paths(path.parent, plan))
        for original, staged in pairs:
            _check(original)
            _check(staged)
            if staged.exists():
                raise FileExistsError("Character deletion already in progress")
        atomic_write(journal, json.dumps(plan))
        try:
            for original, staged in pairs:
                if original.exists():
                    original.rename(staged)
                    if original.name in updates and original.parent == path.parent:
                        atomic_write(original, updates[original.name])
            yield  # The single atomic catalog replacement commits everything.
        except Exception:
            # An error reported after replacement must not roll back a
            # committed deletion. An ambiguous outcome keeps the journal.
            current = version(catalog_text(path))
            if current != after:
                if current == before:
                    _finish(journal, plan, False)
                raise
        try:
            _finish(journal, plan, True)
        except OSError:
            # Already committed. A later launch can finish removing staged files.
            pass


def sweep(path=None, owner=DEFAULT_ROLE, known=()):
    """Recover a journal and keep unidentifiable legacy data intact."""
    if path is None:
        from . import skin_library as skins
        path = skins.SERVER / "characters" / "studio.local.json"
    with catalog_lock(path, owner):
        for uid in known:
            if uid not in (owner, DEFAULT_ROLE):
                try:
                    restore_legacy(uid)
                except OSError:
                    continue
