"""Speech workers for optional local English voice packs."""
import atexit
import os
from pathlib import Path
import subprocess
import sys
from uuid import uuid4

from .speech_pipe import PipeWorker
from .tts_interface import TTSInterface

VOICE_ROOT = Path(__file__).resolve().parents[5] / ".runtime/voices"


class EnglishWorker(PipeWorker):
    def __init__(self, script, bank):
        super().__init__()
        self.script, self.bank = script, bank
        atexit.register(self.close)

    def interpreter(self):
        return sys.executable

    def _start(self):
        # Native runtimes stay in separate processes. Never forward API keys or chat logs.
        env = {key: os.environ[key] for key in (
            "SYSTEMROOT", "WINDIR", "PATH", "TEMP", "TMP", "TMPDIR", "SYSTEMDRIVE",
        ) if key in os.environ}
        env.update(OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1")
        return subprocess.Popen(
            [self.interpreter(), "-I", "-B", "-u", "-X", "utf8", str(self.script), str(self.bank)],
            cwd=self.bank, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            env=env, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )


class EnglishEngine(TTSInterface):
    language = "en"

    def __init__(self, voice, speed, *, provider, voices, ready, worker):
        if voice not in voices or not 0.7 <= speed <= 1.4:
            raise ValueError("Invalid English preset")
        self.voice = voice
        self.speed = speed
        self.voice_id = f"{provider}:{voice}:{speed}"
        self.ready = ready
        self.worker = worker

    def preload(self):
        if self.ready():
            # Prime the graph off the event loop. Never play or cache this line.
            self.worker.render(self.voice, "Fine.", self.speed)

    def generate_audio(self, text, file_name_no_ext=None):
        if not text.strip():
            return None
        if not self.ready() or len(text) > 2000:
            raise ValueError("English speech unavailable")
        raw = self.worker.render(self.voice, text, self.speed)
        path = Path(self.generate_cache_file_name(uuid4().hex, "wav"))
        path.write_bytes(raw)
        return str(path)
