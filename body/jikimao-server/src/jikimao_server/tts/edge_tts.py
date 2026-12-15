"""Opt-in Edge speech. Only the selected line leaves the device, as text."""
import asyncio
from io import BytesIO
from pathlib import Path
from uuid import uuid4

import numpy as np
import soundfile as sf

from .tts_interface import TTSInterface

CHINESE = "zh-CN-XiaoyiNeural"
PRESETS = (
    {"id": "ja-JP-NanamiNeural", "label": "七海 · Nanami", "language": "ja"},
    {"id": "zh-CN-XiaoxiaoNeural", "label": "晓晓 · Xiaoxiao", "language": "zh"},
    {"id": CHINESE, "label": "晓伊 · Xiaoyi", "language": "zh"},
    {"id": "en-US-AvaMultilingualNeural", "label": "Ava", "language": "multi"},
    {"id": "en-US-JennyNeural", "label": "Jenny", "language": "en"},
    {"id": "ko-KR-SunHiNeural", "label": "SunHi", "language": "ko"},
)


def rate(speed):
    return f"{round((speed - 1) * 100):+d}%"


def pcm(source):
    """Decode into the same mono 24 kHz format as local VOICEVOX."""
    with sf.SoundFile(source) as audio:
        hz = audio.samplerate
        if not (8000 <= hz <= 96000 and audio.channels in (1, 2) and 0 < len(audio) <= hz * 240):
            raise ValueError("Invalid speech")
        data = audio.read(dtype="float32", always_2d=True).mean(axis=1)
    if not data.size or not np.isfinite(data).all():
        raise ValueError("Invalid speech")
    if hz != 24000:
        data = np.interp(np.arange(round(len(data) * 24000 / hz)) * hz / 24000, np.arange(len(data)), data)
    return data


def write_wav(engine, data):
    path = Path(engine.generate_cache_file_name(uuid4().hex, "wav"))
    try:
        sf.write(path, data, 24000, format="WAV", subtype="PCM_16")
        return str(path)
    except BaseException:
        path.unlink(missing_ok=True)
        raise


class TTSEngine(TTSInterface):
    def __init__(self, voice="en-US-AvaMultilingualNeural", rate="+0%"):
        self.voice = voice
        self.rate = rate
        self.language = next((p["language"] for p in PRESETS if p["id"] == voice), "multi")
        self.voice_id = f"{voice}:{rate}"

    async def _download(self, text):
        # No voice discovery, microphone data, chat API credentials or transcript history.
        import edge_tts
        stream = edge_tts.Communicate(text, self.voice, rate=self.rate, connect_timeout=6, receive_timeout=15)
        output = BytesIO()
        async for part in stream.stream():
            if part["type"] == "audio":
                if output.tell() + len(part["data"]) > 8 * 1024 * 1024:
                    raise ValueError("Speech response too large")
                output.write(part["data"])
        output.seek(0)
        return output

    def render(self, text):
        return pcm(asyncio.run(asyncio.wait_for(self._download(text), timeout=24)))

    def generate_audio(self, text, file_name_no_ext=None):
        if not text or not text.strip():
            return None
        return write_wav(self, self.render(text.strip()))
