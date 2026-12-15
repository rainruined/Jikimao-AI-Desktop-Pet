"""Shared, per-connection interruption policy for screen sharing and idle peeks.

The desktop grants each capture permission separately. This policy can suppress a
request or revoke an in-flight one, but cannot grant access or start a task.
"""

import asyncio
import math
from threading import Lock
import time

from .background_settings import effective_env

# Only the WebSocket event loop touches the cooldowns. Settings can change in a
# FastAPI worker thread, so revocations use versions and thread-safe cancellation.
_last: dict[str, float] = {}
_guard = Lock()
_speech_version = 0
_cast_version = 0
_facts_version = 0
_running: dict[asyncio.Task, tuple[str, str]] = {}


def mode() -> str:
    value = effective_env().get("JIKIMAO_INITIATIVE", "low").strip().lower()
    return value if value in ("quiet", "active") else "low"


def watch_parallels() -> str:
    """This controls suggestions only. It never grants screen or speech access."""
    mode = effective_env().get("JIKIMAO_WATCH_PARALLELS", "natural").strip().lower()
    return mode if mode in ("natural", "asked") else "off"


def cast_enabled(default=False) -> bool:
    from .backend_api import local_model_active
    if local_model_active():
        return False
    return effective_env().get("JIKIMAO_WATCH_AUTO_CAST", "1" if default else "0").strip() == "1"


def version(kind="speech") -> int:
    if kind == "facts":
        return _facts_version
    return _cast_version if kind == "cast" else _speech_version


def facts_enabled():
    from .backend_api import local_model_active
    if local_model_active():
        return False
    return mode() != "quiet" and effective_env().get("JIKIMAO_WATCH_FACTS") == "1"


def _seconds(name, default):
    try:
        value = float(effective_env().get(name, default))
    except ValueError:
        return default
    return value if math.isfinite(value) and value > 0 else default


def cooldown() -> float:
    return _seconds("JIKIMAO_WATCH_SPEAK_MIN_SEC", 50.0 if mode() == "active" else 180.0)


def watch_minimum() -> float:
    # Idle peeking keeps its own more conservative gap.
    return _seconds("JIKIMAO_WATCH_SPEAK_MIN_SEC", 32.0 if mode() == "active" else 50.0)


def watch_due(idle: float, interest: int, *, jitter: float = 0.) -> bool:
    """Strong moments can come early. Even quiet dialogue can get a reaction."""
    if mode() == "quiet" or interest < 2:
        return False
    active = mode() == "active"
    minimum = watch_minimum()
    jitter = min(1., max(0., jitter))
    if interest >= 4:
        target = (32 if active else 50) + 9 * jitter
    elif interest == 3:
        target = (41 if active else 57) + 14 * jitter
    else:
        target = _seconds("JIKIMAO_WATCH_SPEAK_MAX_SEC", (59 if active else 76) + 17 * jitter)
    return idle >= max(minimum, target)


def available(uid, busy, *, watch=False) -> bool:
    if mode() == "quiet" or (busy and busy(uid)):
        return False
    last = _last.get(uid)
    return last is None or time.monotonic() - last >= (watch_minimum() if watch else cooldown())


def reserve_watch(uid, busy):
    if not available(uid, busy, watch=True):
        return None
    stamp = time.monotonic()
    _last[uid] = stamp
    return stamp


def delivered(uid, stamp):
    if _last.get(uid) == stamp:
        _last[uid] = time.monotonic()


def release(uid, stamp):
    if _last.get(uid) == stamp:
        _last.pop(uid, None)


def claim(uid, busy) -> bool:
    """One atomic check and reservation in the event loop, just before speaking."""
    if not available(uid, busy):
        return False
    _last[uid] = time.monotonic()
    return True


def _finished(task):
    with _guard:
        _running.pop(task, None)


def track(task: asyncio.Task, uid: str, kind: str, issued: int) -> None:
    """Only register disposable automatic speech and external lookup tasks."""
    with _guard:
        revoked = (not cast_enabled() if kind == "cast"
                   else not facts_enabled() if kind == "facts" else mode() == "quiet")
        if issued == version(kind) and not revoked:
            _running[task] = uid, kind
            task.add_done_callback(_finished)
            return
    task.cancel()


def cancel(uid: str, kind: str) -> None:
    """Called on the client's event loop when a permission is withdrawn."""
    with _guard:
        tasks = [t for t, owner in _running.items() if owner == (uid, kind)]
    for task in tasks:
        task.cancel()


def forget(uid: str) -> None:
    _last.pop(uid, None)
    for kind in ("watch", "peek", "cast", "facts"):
        cancel(uid, kind)


def refresh_permissions() -> None:
    """Called after applying settings. Old responses stay invalid even on rapid re-enable."""
    global _speech_version, _cast_version, _facts_version
    with _guard:
        quiet = mode() == "quiet"
        no_cast = not cast_enabled()
        no_facts = not facts_enabled()
        if no_facts:
            _facts_version += 1
        if quiet:
            _speech_version += 1
        if no_cast:
            _cast_version += 1
        tasks = [task for task, (_, kind) in _running.items()
                 if (no_cast if kind == "cast" else no_facts if kind == "facts" else quiet)]
    for task in tasks:
        try:
            task.get_loop().call_soon_threadsafe(task.cancel)
        except RuntimeError:  # Already closed at shutdown.
            pass
