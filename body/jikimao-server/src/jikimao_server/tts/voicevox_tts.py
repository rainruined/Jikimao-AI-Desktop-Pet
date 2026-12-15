import asyncio
from hashlib import sha256
import os
import sys
import threading
from uuid import uuid4
import weakref

import httpx
from loguru import logger

from .tts_interface import TTSInterface
from .reading_fix import apply as fix_reading


_DEFAULT_URL = "http://127.0.0.1:50021"


class TTSEngine(TTSInterface):
    """VOICEVOX-compatible local speech. Query and synthesis share one voice and pool."""

    def __init__(
        self,
        base_url=_DEFAULT_URL,
        speaker=3,
        speed_scale=1.0,
        pitch_scale=0.0,
        intonation_scale=1.0,
        volume_scale=1.0,
        pre_phoneme_length=0.1,
        post_phoneme_length=0.1,
        timeout=60,
        warmup=True,
        enable_interrogative_upspeak=None,
    ):
        self.base_url = str(base_url).rstrip("/")
        if self.base_url != _DEFAULT_URL:
            # The same integer speaker may mean different voices on other engines.
            # Keep the existing tap-cache signature on the default VOICEVOX server.
            self.voice_id = sha256(self.base_url.encode()).hexdigest()
        self.speaker = int(speaker)
        self.speed_scale = float(speed_scale)
        self.pitch_scale = float(pitch_scale)
        self.intonation_scale = float(intonation_scale)
        self.volume_scale = float(volume_scale)
        self.pre_phoneme_length = float(pre_phoneme_length)
        self.post_phoneme_length = float(post_phoneme_length)
        self.timeout = timeout
        self.enable_interrogative_upspeak = enable_interrogative_upspeak
        self.file_extension = "wav"
        self.new_audio_dir = "cache"
        self._stop_warmup = threading.Event()
        self._closed = False
        self._client = None
        self._lock = threading.Lock()
        # The portable router decides whether speech is enabled *after*
        # construction. Even a saved non-VOICEVOX choice must not wake this service.
        if warmup and os.getenv("JIKIMAO_PORTABLE") != "1" and "--check" not in sys.argv[1:]:
            threading.Thread(target=self._warm_up, name="voicevox-warmup", daemon=True).start()

    def _pool(self):
        # Construction is lazy so loading TLS settings never holds the event loop.
        # Only pool creation/retirement takes the lock, never a synthesis request.
        with self._lock:
            if self._closed:
                raise RuntimeError("Speech engine closed")
            if self._client is None:
                self._client = httpx.Client(
                    base_url=self.base_url + "/", timeout=self.timeout, trust_env=False,
                    limits=httpx.Limits(max_keepalive_connections=4, keepalive_expiry=30),
                )
                self._release = weakref.finalize(self, self._client.close)
            return self._client

    def close(self):
        self._stop_warmup.set()
        with self._lock:
            if self._closed:
                return
            self._closed = True
            if self._client is not None:
                self._release()

    def _warm_up(self, tries=10):
        speaker = self.speaker
        for i in range(tries):
            if self._stop_warmup.is_set() or speaker != self.speaker:
                return
            try:
                if self._render("にゃ", speaker, self._stop_warmup):
                    logger.info("VOICEVOX 预热完成")
                return
            except (httpx.ConnectError, httpx.ConnectTimeout):
                pass
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code not in (502, 503, 504):
                    return
            except Exception:
                return
            if i + 1 < tries and self._stop_warmup.wait(2):
                return

    def _configure_query(self, query):
        query.update(
            speedScale=self.speed_scale,
            pitchScale=self.pitch_scale,
            intonationScale=self.intonation_scale,
            volumeScale=self.volume_scale,
            prePhonemeLength=self.pre_phoneme_length,
            postPhonemeLength=self.post_phoneme_length,
        )

    def _render(self, text, speaker, cancelled):
        if self._closed or cancelled.is_set() or self.speaker != speaker:
            return None
        client = self._pool()
        response = client.post("audio_query", params={"text": text, "speaker": speaker})
        response.raise_for_status()
        query = response.json()
        self._configure_query(query)
        if self._closed or cancelled.is_set() or self.speaker != speaker:
            return None
        params = {"speaker": speaker}
        if self.enable_interrogative_upspeak is not None:
            params["enable_interrogative_upspeak"] = self.enable_interrogative_upspeak
        response = client.post("synthesis", params=params, json=query)
        response.raise_for_status()
        wav = response.content
        if not wav.startswith(b"RIFF") or wav[8:12] != b"WAVE" or len(wav) <= 44:
            raise ValueError("Missing WAV audio")
        return wav

    def _generate(self, text, name, speaker, cancelled):
        try:
            if not text or not text.strip():
                return None
            self._stop_warmup.set()
            wav = self._render(fix_reading(text), speaker, cancelled)
            if not wav or self._closed or cancelled.is_set() or self.speaker != speaker:
                return None
            os.makedirs(self.new_audio_dir, exist_ok=True)
            path = self.generate_cache_file_name(name or uuid4().hex, self.file_extension)
            with open(path, "wb") as stream:
                stream.write(wav)
            if self._closed or cancelled.is_set() or self.speaker != speaker:
                self.remove_file(path, verbose=False)
                return None
            return path
        except Exception as exc:
            # HTTP errors include the user's full text in the query string.
            status = exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else type(exc).__name__
            logger.warning("VOICEVOX 合成失败 ({})", status)
            return None

    def generate_audio(self, text, file_name_no_ext=None):
        return self._generate(text, file_name_no_ext, self.speaker, threading.Event())

    async def async_generate_audio(self, text, file_name_no_ext=None):
        # Freeze the voice before queuing. Keep requests, reading rules and WAV I/O
        # off the event loop. Cancellation can skip a pending second request.
        cancelled = threading.Event()
        worker = asyncio.create_task(
            asyncio.to_thread(self._generate, text, file_name_no_ext, self.speaker, cancelled)
        )
        try:
            return await asyncio.shield(worker)
        except asyncio.CancelledError:
            cancelled.set()
            # The write may already be complete while its result is still waiting
            # for the event loop. Nobody else can claim this path after cancellation.
            worker.add_done_callback(self._discard_unclaimed)
            raise

    def _discard_unclaimed(self, worker):
        if not worker.cancelled() and worker.exception() is None and worker.result():
            worker.get_loop().run_in_executor(None, self.remove_file, worker.result(), False)
