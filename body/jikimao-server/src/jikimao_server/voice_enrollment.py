"""Consent-bound, in-memory registration from the existing window's VAD utterances."""
import asyncio
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import secrets
import tempfile
import time

from fastapi import APIRouter, HTTPException, Response
import numpy as np
from pydantic import BaseModel, ConfigDict, Field

from . import jikimao_voiceprint as voice

LIFETIME = 180


def _stamp(path):
    try:
        info = path.stat()
        return info.st_mtime_ns, info.st_ino, info.st_size
    except FileNotFoundError:
        return None


def _registration():
    return _stamp(voice.PRINT), _stamp(voice.META)


def _candidate(samples):
    """Reject inconsistent recordings, then use the original leave-one-out threshold."""
    matrix = np.stack(samples).astype(np.float32)
    if matrix.ndim != 2 or not np.isfinite(matrix).all():
        raise ValueError("Invalid embedding")

    def normalize(items):
        norms = np.linalg.norm(items, axis=-1, keepdims=True)
        if np.any(norms < 1e-6) or not np.isfinite(norms).all():
            raise ValueError("Empty embedding")
        return items / norms

    def scores(items):
        return (items * normalize(items.sum(axis=0) - items)).sum(axis=1)

    matrix = normalize(matrix)
    similarity = scores(matrix)
    matrix = matrix[similarity >= max(.35, float(np.median(similarity)) - .2)]
    if len(matrix) < 3 or int(((matrix @ matrix.T) >= .35).sum(axis=1).max()) <= len(matrix) // 2:
        raise ValueError("Inconsistent recording")
    similarity = scores(matrix)
    if np.min(similarity) < .35:
        raise ValueError("Inconsistent recording")
    threshold = round(float(np.clip(similarity.min() - .25, *voice.THRESHOLD_RANGE)), 3)
    return normalize(matrix.mean(axis=0)), threshold, len(matrix)


def _publish(expected, candidate):
    """Stage on the same volume. The vector replacement is the last commit step."""
    vector, threshold, count = candidate
    meta = {"threshold": threshold, "samples_used": count, "model": voice.MODEL.name,
            "created": time.strftime("%Y-%m-%d %H:%M:%S")}
    voice.DIR.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=voice.DIR, prefix=".enroll-", ignore_cleanup_errors=True) as folder:
        root = Path(folder)
        new_print, new_meta, previous = root / "candidate.npy", root / "candidate.json", root / "old.json"
        np.save(new_print, vector, allow_pickle=False)
        new_meta.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        with voice._print_lock:
            if _registration() != expected:
                raise ValueError("Registration changed")
            if voice.META.is_file():
                previous.write_bytes(voice.META.read_bytes())
            os.replace(new_meta, voice.META)
            try:
                os.replace(new_print, voice.PRINT)
            except OSError:
                if previous.exists():
                    os.replace(previous, voice.META)
                else:
                    voice.META.unlink(missing_ok=True)
                raise
            voice._print_cache.update(mtime=None, meta_mtime=None, vec=None, threshold=threshold)


@dataclass
class _Session:
    token: str = field(repr=False)
    previous: tuple
    phase: str = "recording"
    hint: str = ""
    client: str = ""
    samples: list = field(default_factory=list, repr=False)
    candidate: tuple | None = field(default=None, repr=False)
    expiry: asyncio.TimerHandle | None = None
    writer: asyncio.Task | None = field(default=None, repr=False)

    def progress(self):
        return {"phase": self.phase, "count": len(self.samples), "hint": self.hint}


class Enrollment:
    """Only the ASGI loop mutates sessions. Embedding and file writes run in workers."""
    current: _Session | None = None

    def begin(self, replace):
        if self.current:
            raise HTTPException(409, "已有窗口在登记声纹")
        if not voice.MODEL.is_file():
            raise HTTPException(503, "本机声纹模型不可用")
        try:
            previous = _registration()
        except OSError:
            raise HTTPException(503, "无法读取原有声纹状态") from None
        if replace != (previous[0] is not None):
            raise HTTPException(409, "声纹状态已变化，请重新确认")
        session = _Session(secrets.token_hex(24), previous)
        session.expiry = asyncio.get_running_loop().call_later(LIFETIME, self.clear, session)
        self.current = session
        return {"token": session.token, **session.progress()}

    def require(self, token):
        session = self.current
        if not session or not secrets.compare_digest(session.token, token):
            raise HTTPException(409, "登记已结束，请重新开始")
        return session

    def clear(self, session):
        if session is self.current:
            if session.expiry:
                session.expiry.cancel()
            session.samples.clear()
            session.candidate = None
            session.writer = None
            self.current = None

    def disconnect(self, client: str):
        """Only a marked utterance binds the HTTP reservation to a socket."""
        session = self.current
        if session and client and session.client == client and session.phase != "saving":
            self.clear(session)

    async def accept(self, token, client, audio):
        # A marked end event always terminates here, even if cancelled, malformed or late.
        session = self.current
        if not session or session.phase != "recording" or session.token != token:
            return
        if session.client and session.client != client:
            return
        session.client = client
        if len(audio) < voice.ENROLL_MIN_SEC * voice.SR:
            session.hint = "short"
            return
        if (audio.ndim != 1 or len(audio) > voice.SR * 30
                or not np.isfinite(audio).all() or np.std(audio) < .0001):
            session.hint = "unclear"
            return
        try:
            vector = await asyncio.to_thread(voice.embed, audio)
            if session is not self.current or session.phase != "recording":
                return
            if vector is None or not np.isfinite(vector).all():
                session.hint = "unclear"
                return
            session.samples.append(vector)
            session.hint = ""
            if len(session.samples) == voice.ENROLL_N:
                session.candidate = _candidate(session.samples)
                session.phase = "ready"
        except Exception:
            if session is self.current and session.phase == "recording":
                session.phase = "failed"

    async def commit(self, token):
        session = self.require(token)
        if session.phase != "ready" or session.candidate is None:
            raise HTTPException(409, "尚未得到可用声纹")
        session.phase = "saving"
        session.expiry.cancel()
        # Cancelling the HTTP request cannot stop a running file replacement.
        # Keep the reservation until the confirmed write (or rollback) finishes.
        session.writer = asyncio.create_task(self._save(session))
        if not await asyncio.shield(session.writer):
            raise HTTPException(503, "未能保存声纹，原登记保持不变")

    async def _save(self, session):
        try:
            await asyncio.to_thread(_publish, session.previous, session.candidate)
            return True
        except Exception:
            return False
        finally:
            self.clear(session)


enrollment = Enrollment()


class Start(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    confirmed: bool
    replace: bool


class SessionKey(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    token: str = Field(pattern=r"^[0-9a-f]{48}$", repr=False)


class Commit(SessionKey):
    confirmed: bool


def enrollment_routes():
    router = APIRouter(prefix="/voice/enrollment")

    @router.get("")
    async def status(response: Response):
        response.headers["Cache-Control"] = "no-store"
        return {"registered": voice.PRINT.is_file(), "available": voice.MODEL.is_file(),
                "required": voice.ENROLL_N, "minimum_seconds": voice.ENROLL_MIN_SEC,
                "expires_seconds": LIFETIME}

    @router.post("/start")
    async def start(request: Start, response: Response):
        if not request.confirmed:
            raise HTTPException(400, "请先确认登记")
        response.headers["Cache-Control"] = "no-store"
        return enrollment.begin(request.replace)

    @router.post("/progress")
    async def progress(request: SessionKey):
        return enrollment.require(request.token).progress()

    @router.post("/cancel")
    async def cancel(request: SessionKey):
        session = enrollment.require(request.token)
        if session.phase == "saving":
            raise HTTPException(409, "已确认保存，正在写入")
        enrollment.clear(session)
        return {"cancelled": True}

    @router.post("/commit")
    async def commit(request: Commit):
        if not request.confirmed:
            raise HTTPException(400, "请确认使用新声纹")
        await enrollment.commit(request.token)
        return {"registered": True}

    return router
