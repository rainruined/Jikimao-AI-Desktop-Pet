"""English voices from an optional, local sherpa-onnx Kokoro v1.1 pack."""
from importlib.util import find_spec
from pathlib import Path

from .offline_english import EnglishEngine, EnglishWorker, VOICE_ROOT

VOICES = {"midnight": "Midnight · 小恶魔大小姐", "vale": "Vale · 英式", "sol": "Sol · 美式"}
SAMPLES = {
    "a": "I'm texting Dad. You interrupted my beauty sleep!",
    "b": "I saved you a seat. Don't make it weird.",
}
_BANK = VOICE_ROOT / "kokoro-int8-multi-lang-v1_1"
_WORKER = Path(__file__).with_name("kokoro_worker.py")


def installed():
    try:
        return (
            find_spec("sherpa_onnx") is not None
            and _WORKER.is_file()
            and (_BANK / "voices.bin").stat().st_size == 103 * 510 * 256 * 4
            and any((_BANK / name).is_file() for name in ("model.onnx", "model.int8.onnx"))
            and all((_BANK / name).is_file() for name in ("tokens.txt", "lexicon-gb-en.txt", "lexicon-us-en.txt"))
            and all((_BANK / name).is_dir() for name in ("dict", "espeak-ng-data"))
        )
    except OSError:
        return False


def catalog():
    ready = installed()
    return [{"id": key, "label": label, "language": "en", "installed": ready}
            for key, label in VOICES.items()]


_worker = EnglishWorker(_WORKER, _BANK)


class TTSEngine(EnglishEngine):
    def __init__(self, voice, speed):
        super().__init__(voice, speed, provider="kokoro", voices=VOICES, ready=installed, worker=_worker)
