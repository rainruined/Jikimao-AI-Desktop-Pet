"""One verified microphone turn per Grok Voice session. Never generate a second reply."""
import asyncio
import base64
from dataclasses import dataclass, field
import json
import logging
import math
import unicodedata

from loguru import logger
import numpy as np
from websockets.legacy.client import Connect

from . import backend_api, jikimao_audio_input, memory_scope
from .model_policy import XAI_API, normalize_endpoint

REALTIME = "wss://api.grok.com/v1/realtime?model=grok-voice-3.0"
# websocket debug frames can contain Bearer headers, audio or transcripts.
_quiet = logging.Logger("jikimao.grok_voice.private")
_quiet.disabled = True


class _Direct(Connect):
    def handle_redirect(self, uri):
        raise ValueError("Unexpected Grok Voice redirect")


class _Stale(Exception):
    """The microphone turn no longer belongs to the active connection."""


class _Rejected(Exception):
    def __init__(self, status="fallback"):
        self.status = status


def _pcm(audio):
    # Use exactly the local VAD segment, not the desktop sound or a rolling buffer.
    if not jikimao_audio_input.NATIVE_AUDIO_ENABLED:
        return b""
    samples = np.asarray(audio, dtype=np.float32)
    if (samples.ndim != 1 or not 3200 <= samples.size <= 45 * 16000
            or not np.isfinite(samples).all()):
        return b""
    clipped = np.clip(samples, -1.0, 1.0)
    if math.sqrt(float(np.mean(clipped * clipped))) < jikimao_audio_input.MIN_RMS:
        return b""
    return (clipped * 32767).astype("<i2").tobytes()


def _final_text(event):
    if event.get("status") in {"failed", "cancelled", "incomplete"}:
        raise _Rejected()
    text = event.get("transcript") or event.get("text")
    if not isinstance(text, str) or len(text) > 3200:
        raise _Rejected()
    text = " ".join(text.split())
    if not text or any(unicodedata.category(c) == "Cc" for c in text):
        raise _Rejected()
    return text


async def _read(ws, wanted, valid):
    for _ in range(192):
        event = json.loads(await ws.recv())
        if not valid():
            raise _Stale()
        kind = event.get("type")
        if kind == "error":
            error = event.get("error") or {}
            code = str(error.get("code", "")).lower()
            raise _Rejected("auth" if code in {"invalid_api_key", "unauthorized", "forbidden"} else "fallback")
        if kind in wanted:
            return event
        # conversation.created, ping, partial captions and assistant transcripts
        # are never a verified user utterance.
    raise _Rejected()


def _clipped(text, reference):
    # A pause can give us a completed *part*. Do not execute a clipped command.
    def words(s):
        return "".join(c for c in (s or "").casefold() if c.isalnum())
    heard, local = words(text), words(reference)
    return bool(heard and local and (len(heard) * 2 < len(local)
                or (len(heard) < len(local) and (local.startswith(heard) or local.endswith(heard)))))


async def _collect(ws, valid, reference):
    # The socket contains only one committed clip. Multiple final events may
    # refer to distinct segments. Never treat cumulative partials as commands.
    completed = "conversation.item.input_audio_transcription.completed"
    updated = "conversation.item.input_audio_transcription.updated"
    parts, pending = {}, set()
    while len(parts) < 32:
        try:
            receive = _read(ws, {completed, updated}, valid)
            if not any(parts.values()):
                event = await receive
            else:
                wait = 0.9 if pending or _clipped(" ".join(parts.values()), reference) else 0.25
                event = await asyncio.wait_for(receive, wait)
        except asyncio.TimeoutError:
            if not parts or pending:
                raise
            break
        index = (event.get("item_id"), event.get("content_index", 0))
        # First observation determines the order, not completion time.
        parts.setdefault(index, "")
        if event["type"] == updated:
            pending.add(index)
            continue
        pending.discard(index)
        parts[index] = _final_text(event)
    else:
        raise _Rejected()
    text = " ".join(parts.values())
    if not valid():
        raise _Stale()
    if len(text) > 3200 or _clipped(text, reference):
        raise _Rejected()
    return text


async def _transcribe(key, pcm, valid, reference=""):
    if not valid():
        raise _Stale()
    async with _Direct(
        REALTIME, extra_headers={"Authorization": "Bearer " + key},
        logger=_quiet, open_timeout=3.5, close_timeout=0.3,
        compression=None, max_size=256 * 1024, max_queue=16,
    ) as ws:
        await _read(ws, {"session.created"}, valid)
        await ws.send(json.dumps({
            "type": "session.update",
            "session": {
                "turn_detection": None,
                "audio": {"input": {
                    "format": {"type": "audio/pcm", "rate": 16000},
                    "transcription": {"model": "grok-transcribe", "keyterms": [
                        "Grok", "Grok 酱", "极其猫", "PotPlayer", "Live2D", "Bilibili",
                    ]},
                }},
            },
        }))
        ack = await _read(ws, {"session.updated"}, valid)
        session = ack["session"]
        mode = session.get("turn_detection")
        fmt = session.get("audio", {}).get("input", {}).get("format", {})
        manual = mode is None or (isinstance(mode, dict) and mode.get("type") == "client_controlled")
        if ("turn_detection" not in session or not manual
                or fmt.get("type") != "audio/pcm" or fmt.get("rate") != 16000):
            raise _Rejected()
        for offset in range(0, len(pcm), 32000):
            if not valid():
                raise _Stale()
            chunk = base64.b64encode(pcm[offset:offset + 32000]).decode("ascii")
            await ws.send(json.dumps({"type": "input_audio_buffer.append", "audio": chunk}))
        if not valid():
            raise _Stale()
        await ws.send('{"type":"input_audio_buffer.commit"}')
        # No response.create. The existing agent owns persona, memory, tools and TTS.
        return await _collect(ws, valid, reference)


def _llm(context):
    return getattr(getattr(context, "agent_engine", None), "_llm", None)


def is_xai(context):
    llm = _llm(context)
    base = getattr(llm, "base_url", "")
    return isinstance(base, str) and normalize_endpoint(base) == XAI_API


@dataclass(frozen=True)
class VoiceTurn:
    role: str
    context: object = field(repr=False)
    client: object = field(repr=False)

    def valid(self):
        llm = _llm(self.context)
        return (self.role == memory_scope.current_role() == backend_api.active_role_id()
                and self.role == getattr(getattr(self.context, "character_config", None), "conf_uid", None)
                and self.client is not None and self.client is getattr(llm, "client", None)
                and getattr(llm, "grok_voice", False) is True
                and not getattr(llm, "local_model", False) and not getattr(llm, "connection_blocked", "")
                and is_xai(self.context) and normalize_endpoint(str(getattr(self.client, "base_url", ""))) == XAI_API)

    async def recognize(self, audio, local_text, send, *, connected=lambda: True):
        def valid():
            return connected() and self.valid()

        if not valid():
            return None
        pcm = _pcm(audio)
        if not pcm:
            return local_text
        key = getattr(self.client, "api_key", "")
        status = "auth"
        text = local_text
        if isinstance(key, str) and key.strip():
            try:
                result = await asyncio.wait_for(_transcribe(key, pcm, valid, local_text), timeout=6.0)
                from .conversations.conversation_utils import _has_meaningful_speech
                if _has_meaningful_speech(result):
                    text, status = result, "ok"
                else:
                    status = "fallback"
            except _Stale:
                return None
            except _Rejected as exc:
                status = exc.status
            except asyncio.TimeoutError:
                status = "timeout"
            except Exception as exc:
                status = "auth" if getattr(exc, "status_code", 0) in (401, 403) else "unavailable"
                logger.warning("Grok Voice unavailable ({})", type(exc).__name__)
        if not valid():
            return None
        await send(json.dumps({"type": "grok-voice-status", "role_id": self.role, "status": status}))
        return text if valid() else None


def capture(context):
    """Freeze the exact SDK transport before local voice checks can yield."""
    llm = _llm(context)
    if getattr(llm, "grok_voice", False) is not True or not is_xai(context):
        return None
    return VoiceTurn(memory_scope.current_role(), context, getattr(llm, "client", None))
