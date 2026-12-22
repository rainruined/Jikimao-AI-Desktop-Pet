"""Optional CUDA VoiceDesign presets. Listing voices never imports torch."""
import json
from pathlib import Path

from .offline_english import EnglishEngine, EnglishWorker, VOICE_ROOT

VOICES = {"wry": "美式 · 轻声挖苦", "brat": "美式 · 娇蛮傲气"}
SAMPLES = {
    "a": "Seriously? You call that a win? I'm texting my dad.",
    "b": "You're still up? Scoot over. I'll stay for a bit.",
}
_BANK = VOICE_ROOT / "qwen3-expressive"
_WORKER = Path(__file__).with_name("qwen_worker.py")


def _python(bank):
    # This file belongs to the local runtime, never to an imported character.
    data = json.loads((bank / "runtime.local.json").read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict) or not isinstance(data.get("python"), str):
        raise ValueError("Invalid voice runtime")
    path = Path(data["python"])
    if not path.is_absolute() or path.name.lower() != "python.exe" or not path.is_file():
        raise ValueError("Missing voice interpreter")
    return str(path)


def installed(voice):
    if voice not in VOICES:
        return False
    try:
        _python(_BANK)
        model = _BANK.parent / "qwen3-base"
        deps = _BANK.parents[1] / "voice-preview/design/deps"
        return (
            _WORKER.is_file()
            and (_BANK / f"{voice}.wav").stat().st_size > 44
            and all((_BANK / "lib" / pkg / "__init__.py").is_file()
                    for pkg in ("faster_qwen3_tts", "audiotsm"))
            and all((deps / pkg / "__init__.py").is_file() for pkg in ("qwen_tts", "transformers"))
            and all((model / name).stat().st_size > 0 for name in (
                "config.json", "model.safetensors", "speech_tokenizer/model.safetensors",
            ))
        )
    except (OSError, ValueError):
        return False


def catalog():
    return [dict(id=key, label=label, language="en", installed=installed(key))
            for key, label in VOICES.items()]


class _Worker(EnglishWorker):
    request_timeout = 120
    idle_timeout = 60

    def _start(self):
        self._unloads = 0
        return super()._start()

    def _expire(self, proc, timer):
        # Serialize with render(). A stale timer must never interrupt speech.
        with self._guard:
            if self._process is not proc or self._idle is not timer:
                return
            # Repeated CUDA graph capture retains some driver allocations.
            # Recycle the process between requests after three soft unloads.
            if proc.poll() is not None or self._unloads >= 3:
                self._close()
                return
            try:
                proc.stdin.write(b"UNLOAD\n")
                proc.stdin.flush()
            except (OSError, ValueError):
                self._close()
                return
            self._unloads += 1
            self._schedule_idle(proc, 300 - self.idle_timeout, super()._expire)

    def interpreter(self):
        return _python(self.bank)


_worker = _Worker(_WORKER, _BANK)


class TTSEngine(EnglishEngine):
    def __init__(self, voice, speed):
        super().__init__(voice, speed, provider="qwen_design", voices=VOICES,
                         ready=lambda: installed(voice), worker=_worker)
