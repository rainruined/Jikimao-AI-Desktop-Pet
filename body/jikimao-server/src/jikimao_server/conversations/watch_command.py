"""Dispatch a current user's screen command before starting their model turn."""
import asyncio
import json
import secrets
import time

from loguru import logger

from .. import jikimao_watch_memory as watch
from ..message_handler import message_handler
from ..memory_scope import current_role


# Intent context is distinct from permission to use a frame. A renderer can
# still be opening, or live while optional watch memory is disabled/stale.
# Neither condition grants access to a cached frame or starts desktop audio.
_opening: dict[str, tuple[str, str, float]] = {}
_live: dict[str, str] = {}
_stops: dict[str, set[asyncio.Task]] = {}
_closing: dict[str, tuple[str, str, float]] = {}


def clear_watch_context(uid):
    _opening.pop(uid, None)
    _live.pop(uid, None)
    _closing.pop(uid, None)


def retry_watch_stop(uid):
    """A correction can retry an unconfirmed close without granting access."""
    previous = _closing.get(uid)
    if previous and previous[2] <= time.monotonic():
        _closing.pop(uid, None)
        return False
    return bool(previous and previous[0] == current_role())


def watch_context(uid):
    pending = _opening.get(uid)
    return (watch.is_shared(uid) or _live.get(uid) == current_role()
            or bool(pending and pending[0] == current_role() and pending[2] > time.monotonic()))


def accept_watch_state(uid, data):
    """Manual toggles have no ID. A late chat reply must not undo a newer stop."""
    request = data.get("request_id")
    if data.get("on") is True:
        pending = _opening.get(uid)
        if request is not None and (not pending or pending[:2] != (current_role(), request)
                                    or pending[2] <= time.monotonic()):
            return False
        _opening.pop(uid, None)
        _closing.pop(uid, None)
        _live[uid] = current_role()
        return True
    if data.get("on") is False and request is None:
        # Older renderers send both an untagged off and a matching receipt.
        # Revoke access here but keep the outstanding receipt identifiable.
        _opening.pop(uid, None)
        _live.pop(uid, None)
        return True
    # A correlated stop receipt belongs to the waiting request only. Backend
    # access was already revoked, and a new manual session may now be active.
    return False


def cancel_watch_stops(uid):
    for task in _stops.pop(uid, ()):
        task.cancel()


async def dispatch_watch_stop(uid, send, images):
    """Send an accepted stop before a following input can cancel its reply.

    Waiting for a renderer acknowledgement in the WS receive loop would
    deadlock. Only wait for transmission here. The reply task can await
    confirmation separately, without owning the revocation itself.
    """
    sent = asyncio.Event()

    async def transmit(payload):
        await send(payload)
        sent.set()

    pending = _stops.setdefault(uid, set())

    def finished(task):
        sent.set()  # Includes a disconnected socket or failed transmission.
        pending.discard(task)
        if not pending and _stops.get(uid) is pending:
            _stops.pop(uid, None)
        if not task.cancelled():
            task.exception()

    task = asyncio.create_task(apply_watch_command("stop_watching_screen", uid, transmit, images))
    pending.add(task)
    task.add_done_callback(finished)
    await sent.wait()
    return task


async def apply_watch_command(command, client_uid, send, images, *, timeout=7.5):
    """Use only a frame from this input or its matching renderer reply, never a cached frame."""
    other = [item for item in images or () if isinstance(item, dict) and item.get("source") != "screen"]
    request_id = secrets.token_hex(12)
    if command == "stop_watching_screen":
        # Revoke backend access immediately, and verify the actual renderer track
        # before telling the model that sharing has stopped.
        clear_watch_context(client_uid)
        closing = (current_role(), request_id, time.monotonic() + 30)
        _closing[client_uid] = closing
        try:
            watch.stop_watching(client_uid)
        except Exception as exc:
            # Optional session bookkeeping must never prevent track release.
            logger.warning("看屏会话清理异常，仍请求端侧关闭 ({})", type(exc).__name__)
        stop = {"type": "jikimao-screen", "on": False, "request_id": request_id}
        transmitted = False

        async def transmit():
            nonlocal transmitted
            await asyncio.wait_for(send(json.dumps(stop)), timeout=min(1.5, timeout))
            transmitted = True

        try:
            response = await message_handler.wait_for_response(
                client_uid, "jikimao-watch-state", request_id, timeout=min(1.5, timeout),
                on_registered=transmit,
            )
        except Exception as exc:
            logger.warning("发送看屏停止请求失败 ({})", type(exc).__name__)
            return "stop_failed", other
        if not transmitted:
            return "stop_failed", other
        confirmed = (isinstance(response, dict) and response.get("on") is False and not response.get("failed")
                     and _closing.get(client_uid) == closing and not watch_context(client_uid))
        if confirmed:
            _closing.pop(client_uid, None)
        return ("stopped" if confirmed else "stopping"), other
    if command != "start_watching_screen":
        raise ValueError("Unknown watch command")
    if watch.is_shared(client_uid) and any(
        item.get("source") == "screen" and str(item.get("data", "")).startswith("data:image/")
        for item in images or ()
    ):
        return "visible", images

    _closing.pop(client_uid, None)
    signal = {"type": "jikimao-screen", "on": True, "request_id": request_id}
    # An interrupted answer can leave the renderer waiting for permission.
    # Keep this short-lived context for a follow-up sign-off even if the old
    # task is cancelled. A stop or a newer request invalidates the old ID.
    _opening[client_uid] = (current_role(), request_id, time.monotonic() + timeout)
    response = await message_handler.wait_for_response(
        client_uid, "jikimao-watch-frame", request_id, timeout=timeout,
        on_registered=lambda: send(json.dumps(signal)),
    )
    if _opening.get(client_uid, ())[:2] == (current_role(), request_id):
        _opening.pop(client_uid)
    frame = (response or {}).get("image")
    if (isinstance(frame, str) and frame.startswith("data:image/jpeg;base64,")
            and (watch.is_shared(client_uid) or (not watch.ENABLED and _live.get(client_uid) == current_role()))):
        other.append({"source": "screen", "data": frame, "mime_type": "image/jpeg"})
        return "visible", other
    return ("failed" if response and response.get("failed") else "waiting"), other


class WatchControl:
    """One owner turn on this socket. The model never supplies client or image data."""

    def __init__(self, client_uid, send, images, metadata):
        self.uid = client_uid
        self.send = send
        self.images = images
        self.metadata = metadata
        self.sharing = watch_context(client_uid)
        self.used = False
        self.frame = None

    async def execute(self, name):
        if self.used or watch_context(self.uid) != self.sharing:
            return None
        self.used = True
        state = self.metadata.get("_turn_state")
        if isinstance(state, dict):
            from .conversation_handler import watch_command_superseded
            if watch_command_superseded(self.uid, state.get("input_order")):
                return None
            state["watch_control"] = name
        status, images = await apply_watch_command(name, self.uid, self.send, self.images)
        if status == "visible":
            self.frame = next(item["data"] for item in images if item.get("source") == "screen")
        return status

    def take_frame(self):
        frame, self.frame = self.frame, None
        if frame and (watch.is_shared(self.uid) or (not watch.ENABLED and _live.get(self.uid) == current_role())):
            return frame
        return None
