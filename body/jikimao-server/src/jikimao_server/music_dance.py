"""Ephemeral dance cues. One local poller serves all subscribed renderers.

No media titles, observations or device identifiers go on the socket. This
module cannot start a watch session, touch an audio cursor or invoke a model.
"""

import asyncio
from dataclasses import dataclass, field
import json
import time
from typing import Awaitable, Callable

from .desktop_controls.music import PlayerOutput, music_status

_RENEW = 1.5
_TTL_MS = 3_000
_IDLE_INTERVAL = 3.0
_PLAYING_INTERVAL = 0.75
_REQUIRED_SAMPLES = 3


def _message(source):
    return json.dumps({"type": "music-dance-state", "active": bool(source),
                       "source": source, "ttl_ms": _TTL_MS if source else 0})


@dataclass
class _Listener:
    send: Callable[[str], Awaitable[None]]
    source: str = ""
    issued: float = 0.0
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


class DanceSignals:
    def __init__(self):
        self.listeners = {}
        self.task = None
        self._reset_output()

    async def toggle(self, uid, send, enabled):
        if enabled is not True:
            listener = self.remove(uid)
            if listener and listener.source:
                await self._emit(uid, listener, "", detached=True)
            return
        if uid not in self.listeners:
            self.listeners[uid] = _Listener(send)
        if self.task is None or self.task.done():
            self.task = asyncio.create_task(self._run())

    def remove(self, uid):
        previous = self.listeners.pop(uid, None)
        if not self.listeners and self.task:
            if self.task is not asyncio.current_task():
                self.task.cancel()
            self.task = None
            self._reset_output()
        return previous

    def _reset_output(self):
        self._output = None
        self._samples = 0
        self._last_sample = 0.0

    def _playing(self, status):
        # Every sample needs both explicit Music playback and audible output
        # from the matching player. Never combine processes or bridge sleep.
        if not isinstance(status, PlayerOutput):
            self._reset_output()
            return False
        now = time.monotonic()
        if status != self._output or now - self._last_sample > 2 * _PLAYING_INTERVAL:
            self._samples = 0
        self._last_sample = now
        self._output = status
        self._samples += 1
        return self._samples >= _REQUIRED_SAMPLES

    async def _emit(self, uid, listener, source, *, detached=False):
        async with listener.lock:
            if not detached and self.listeners.get(uid) is not listener:
                return
            now = time.monotonic()
            if source == listener.source and (not source or now - listener.issued < _RENEW):
                return
            listener.source = source
            listener.issued = now
            try:
                await asyncio.wait_for(listener.send(_message(source)), timeout=1.5)
            except Exception:
                if self.listeners.get(uid) is listener:
                    self.remove(uid)

    async def _poll(self):
        status = await asyncio.to_thread(music_status)
        source = "player" if self._playing(status) else ""
        for uid, listener in list(self.listeners.items()):
            await self._emit(uid, listener, source)

    async def _run(self):
        while self.listeners and self.task is asyncio.current_task():
            try:
                await self._poll()
            except Exception:
                # Fail closed if a driver or playback state is temporarily unavailable.
                self._reset_output()
                for uid, listener in list(self.listeners.items()):
                    await self._emit(uid, listener, "")
            busy = self._output is not None or any(item.source for item in self.listeners.values())
            if self.listeners:
                await asyncio.sleep(_PLAYING_INTERVAL if busy else _IDLE_INTERVAL)
