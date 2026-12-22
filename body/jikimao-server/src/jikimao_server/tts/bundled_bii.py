"""Offline VOICEVOX:猫使ビィ (ノーマル). Native code runs only in the speech worker."""
from functools import lru_cache
import io
import os
from pathlib import Path
import sys
import wave


_STYLE = 58
_DICT = Path("runtime/pyopenjtalk/dictionary")
_REQUIRED = (
    "13.vvm", "voicevox_onnxruntime.dll", "voicevox_core/_rust.pyd",
    "voicevox_core/__init__.py", "voicevox_core/blocking.py", "voicevox_core/asyncio.py",
    "voicevox_core/_python/__init__.py", "voicevox_core/_python/_please_do_not_use.py",
)


def installed(bank: Path) -> bool:
    """Check the managed bank without importing native libraries or probing a server."""
    paths = [bank / "bii" / name for name in _REQUIRED]
    paths.extend(bank / _DICT / name for name in ("sys.dic", "matrix.bin", "char.bin", "unk.dic"))
    try:
        return all(p.is_file() and p.stat().st_size for p in paths)
    except OSError:
        return False


@lru_cache(maxsize=1)
def _synthesizer(bank: Path):
    if not installed(bank):
        raise FileNotFoundError("Incomplete VOICEVOX voice bank")
    root = bank / "bii"
    sys.path.insert(0, str(root))
    try:
        from voicevox_core.blocking import Onnxruntime, OpenJtalk, Synthesizer, VoiceModelFile
    finally:
        sys.path.pop(0)
    runtime = Onnxruntime.load_once(filename=str(root / "voicevox_onnxruntime.dll"))
    # The standard Kokoro runtime and VOICEVOX runtime have different ABIs.
    with VoiceModelFile.open(root / "13.vvm") as model:
        if not any(c.name == "猫使ビィ" and any(s.id == _STYLE for s in c.styles) for c in model.metas):
            raise ValueError("Required VOICEVOX style is missing")
        synth = Synthesizer(runtime, OpenJtalk(bank / _DICT), acceleration_mode="CPU",
                            cpu_num_threads=min(4, os.cpu_count() or 1))
        synth.load_voice_model(model)
    return synth


def _segments(text: str):
    # Keep the native decoder's working set bounded on long replies.
    while text:
        end = min(100, len(text))
        if end < len(text):
            pause = max(text.rfind(c, 50, end) for c in "。!?、,\n ")
            if pause >= 0:
                end = pause + 1
        phrase, text = text[:end].strip(), text[end:].lstrip()
        if any(c.isalnum() for c in phrase):
            yield phrase


def render(bank: Path, text: str, speed: float) -> bytes:
    if not isinstance(text, str) or not 0 < len(text) <= 2000 or not 0.7 <= speed <= 1.4:
        raise ValueError("Invalid speech request")
    if __package__:
        from .bundled_ja import _normalize
    else:
        from bundled_ja import _normalize

    stream = io.BytesIO()
    frames = 0
    with wave.open(stream, "wb") as dst:
        dst.setparams((1, 2, 24000, 0, "NONE", ""))
        for phrase in _segments(_normalize(text)):
            synth = _synthesizer(bank)
            query = synth.create_audio_query(phrase, _STYLE)
            query.speed_scale = speed
            with wave.open(io.BytesIO(synth.synthesis(query, _STYLE))) as src:
                if src.getparams()[:3] != (1, 2, 24000) or not src.getnframes():
                    raise ValueError("Invalid VOICEVOX audio")
                frames += src.getnframes()
                if frames > 24000 * 360:
                    raise ValueError("Utterance too long")
                dst.writeframesraw(src.readframes(src.getnframes()))
    if not frames:
        raise ValueError("Nothing to pronounce")
    return stream.getvalue()
