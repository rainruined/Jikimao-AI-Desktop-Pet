"""Character ownership and crash-safe text IO for the desktop and MCP processes."""
import os
import re
import tempfile
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

from filelock import FileLock

DEFAULT_ROLE = "jikimao_001"
_role = ContextVar("jikimao_role", default=None)
_ROOT = Path(__file__).resolve().parents[4]


def validate_role(value: str) -> str:
    # Keep the same portable component in history and in the Markdown store.
    if not isinstance(value, str) or not re.fullmatch(r"[\w-][\w.\- ]{0,119}", value):
        raise ValueError("Invalid conf_uid")
    if value.endswith((".", " ")) or value.split(".")[0].upper() in {
        "CON", "NUL", "PRN", "AUX", *(f"{p}{n}" for p in ("COM", "LPT") for n in range(1, 10))
    }:
        raise ValueError("Reserved conf_uid")
    return value


def current_role() -> str:
    return _role.get() or DEFAULT_ROLE


def bound_role() -> str | None:
    """Unscoped settings requests follow the active desktop character."""
    return _role.get()


@contextmanager
def bind_role(conf_uid: str):
    """Async tasks inherit this scope. Never mutate the process environment on switch."""
    token = _role.set(validate_role(conf_uid))
    try:
        yield
    finally:
        _role.reset(token)


def memory_root() -> Path:
    return Path(os.environ.get("JIKIMAO_MEMORY_DIR") or _ROOT / "记忆")


def _role_folder(base: Path, uid: str, *, child: str = "") -> Path:
    """Windows may resolve two differently spelled ids to the same directory."""
    parent = base / child if child else base
    folder = parent / uid
    if folder.is_symlink() or (child and parent.is_symlink()):
        raise PermissionError("Role storage cannot use a linked directory")
    if parent.exists():
        expected = base.resolve() / child if child else base.resolve()
        actual = folder.resolve() if folder.exists() else expected / uid
        if parent.resolve() != expected or actual.name != uid or actual.parent != expected:
            raise PermissionError("Role storage directory does not match the character id")
    return folder


def memory_dir() -> Path:
    base = memory_root()
    if current_role() == DEFAULT_ROLE:
        return base
    return _role_folder(base, current_role(), child="roles")


def facts_path() -> Path:
    override = os.environ.get("JIKIMAO_MEMORY_FILE")
    if override and current_role() == DEFAULT_ROLE:
        return Path(override)
    return memory_dir() / "主人的事.md"


def history_dir(conf_uid: str | None = None) -> Path:
    base = Path(os.environ.get("JIKIMAO_HISTORY_DIR") or Path(__file__).resolve().parents[2] / "chat_history")
    return _role_folder(base, current_role() if conf_uid is None else validate_role(conf_uid))


def write_lock(path: Path) -> FileLock:
    path.parent.mkdir(parents=True, exist_ok=True)
    return FileLock(str(path) + ".lock", timeout=5)


def atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, prefix=".jkm-", delete=False
        ) as stream:
            tmp = Path(stream.name)
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)
