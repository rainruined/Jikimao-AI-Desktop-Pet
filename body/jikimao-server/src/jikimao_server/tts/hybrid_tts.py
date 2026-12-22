"""Japanese uses the selected local style. Only Chinese goes to Edge."""
from concurrent.futures import ThreadPoolExecutor
import re

import numpy as np

from ..conversation_language import current_language
from .edge_tts import CHINESE, TTSEngine as Edge, pcm, write_wav
from .tts_interface import TTSInterface
from .voicevox_tts import TTSEngine as Voicevox

_KANA = re.compile(r"[\u3040-\u30ff\u31f0-\u31ff]")
_HAN = re.compile(r"[\u4e00-\u9fff]")


class TTSEngine(TTSInterface):
    def __init__(self, base_url="http://127.0.0.1:50021", speaker=58, speed_scale=1.05,
                 intonation_scale=1.1, zh_voice=CHINESE, zh_rate="+0%", ffmpeg="", *,
                 japanese=None, language="auto"):
        # Retain the original configuration signature. MP3 decoding now runs in memory.
        self.japanese = japanese or Voicevox(base_url=base_url, speaker=speaker, speed_scale=speed_scale,
                                             intonation_scale=intonation_scale, warmup=False)
        self.chinese = Edge(zh_voice, zh_rate)
        self.language = language
        self.speaker = self.japanese.speaker
        self.voice_id = f"{self.japanese.base_url}:{self.speaker}:{self.chinese.voice_id}:{language}"

    def bilingual(self, ja, zh, *, chinese_first=False):
        # Validate both engines on preview and save, even in single-line auto mode.
        with ThreadPoolExecutor(max_workers=1) as pool:
            remote = pool.submit(self.chinese.render, zh)
            path = self.japanese.generate_audio(ja)
            if not path:
                raise ValueError("Missing Japanese speech")
            try:
                parts = (pcm(path), np.zeros(3600, dtype="float32"), remote.result())
                return write_wav(self, np.concatenate(parts[::-1] if chinese_first else parts))
            finally:
                self.japanese.remove_file(path)

    def generate_audio(self, text, file_name_no_ext=None):
        # The display processor supplies the original/translation boundary, even
        # for all-kanji Japanese or Chinese containing a Japanese proper name.
        ja, marked, zh = (text or "").partition("\n")
        ja, zh = ja.strip(), zh.strip()
        if not marked and _HAN.search(ja) and not _KANA.search(ja):
            ja, zh = "", ja  # legacy plain, unmarked Chinese
        if ja and zh and self.language == "both" and ja != zh:
            # Speech routing stays fixed. Only the PCM segments change order.
            return self.bilingual(ja, zh, chinese_first=current_language() == "zh-ja")
        if ja:
            return self.japanese.generate_audio(ja, file_name_no_ext)
        if zh:
            return self.chinese.generate_audio(zh, file_name_no_ext)
        return None
