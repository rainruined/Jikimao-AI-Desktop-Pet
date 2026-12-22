"""Serialized PCM-WAV pipe for local speech engines using isolated Python environments."""
import base64
from io import BytesIO
import json
import threading
import wave


def valid_wav(raw):
    with wave.open(BytesIO(raw), "rb") as wav:
        size = wav.getnframes()
        stride = wav.getnchannels() * wav.getsampwidth()
        if not (wav.getnchannels() == 1 and wav.getsampwidth() == 2 and
                8000 <= wav.getframerate() <= 96000 and size > 0 and
                len(wav.readframes(size)) == size * stride):
            raise ValueError("Invalid speech response")
    return raw


class PipeWorker:
    """One serialized inference worker per backend, with no HTTP listener."""
    request_timeout = 90
    idle_timeout = 300

    def __init__(self):
        self._guard = threading.Lock()
        self._process = None
        self._idle = None

    def _close(self):
        if self._idle:
            self._idle.cancel()
            self._idle = None
        proc, self._process = self._process, None
        if proc:
            if proc.poll() is None:
                proc.kill()
            proc.wait()
            proc.stdin.close()
            proc.stdout.close()

    def close(self):
        with self._guard:
            self._close()

    def _expire(self, proc, timer):
        with self._guard:
            if self._process is proc and self._idle is timer:
                self._close()

    def _schedule_idle(self, proc, delay, action):
        timer = threading.Timer(delay, lambda: action(proc, timer))
        self._idle = timer
        timer.daemon = True
        timer.start()

    def _start(self):
        raise NotImplementedError

    def render(self, voice, text, speed):
        request = json.dumps([voice, text, speed], ensure_ascii=True).encode("ascii") + b"\n"
        if len(request) > 65536:
            raise ValueError("Speech input too long")
        with self._guard:
            if self._idle:
                self._idle.cancel()
                self._idle = None
            if self._process is None or self._process.poll() is not None:
                self._close()
                self._process = self._start()
            proc = self._process
            timeout = threading.Timer(self.request_timeout, proc.kill)
            timeout.daemon = True
            timeout.start()
            try:
                proc.stdin.write(request)
                proc.stdin.flush()
                line = proc.stdout.readline(32 * 1024 * 1024)
                if not line.endswith(b"\n") or not line.startswith(b"WAV "):
                    raise ValueError("Local synthesis failed")
                raw = valid_wav(base64.b64decode(line[4:-1], validate=True))
            except (OSError, ValueError, EOFError, wave.Error):
                self._close()
                raise RuntimeError("Local speech unavailable") from None
            finally:
                timeout.cancel()
            self._schedule_idle(proc, self.idle_timeout, self._expire)
            return raw
