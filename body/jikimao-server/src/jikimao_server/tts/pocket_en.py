"""American English profiles designed locally for Pocket TTS."""
from pathlib import Path

from .offline_english import EnglishEngine, EnglishWorker, VOICE_ROOT

VOICES = {"ivy": "Ivy · 美式俏皮", "blair": "Blair · 美式冷调"}
SAMPLES = {
    "a": "You beat me by one point? Oh, I'm texting Dad!",
    "b": "I saved you a seat. Don't make it weird.",
}
_BANK = VOICE_ROOT / "pocket-english"
_WORKER = Path(__file__).with_name("pocket_worker.py")
_FILES = (
    "lm_main.int8.onnx", "lm_flow.int8.onnx", "encoder.onnx", "decoder.onnx",
    "text_conditioner.onnx", "vocab.json", "token_scores.json",
)


def installed(voice):
    if voice not in VOICES:
        return False
    try:
        return (
            _WORKER.is_file()
            and all((_BANK / "lib" / package / "__init__.py").is_file()
                    for package in ("sherpa_onnx", "audiotsm"))
            and all((_BANK / "model" / name).stat().st_size > 0 for name in _FILES)
            and (_BANK / f"{voice}.wav").stat().st_size > 44
        )
    except OSError:
        return False


def catalog():
    return [{"id": key, "label": label, "language": "en", "installed": installed(key)}
            for key, label in VOICES.items()]


_worker = EnglishWorker(_WORKER, _BANK)


class TTSEngine(EnglishEngine):
    def __init__(self, voice, speed):
        super().__init__(voice, speed, provider="pocket", voices=VOICES,
                         ready=lambda: installed(voice), worker=_worker)
