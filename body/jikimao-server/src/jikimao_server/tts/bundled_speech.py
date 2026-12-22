"""Public CPU voices. Only the installer supplies these files, never a user's voice folder."""
from functools import lru_cache
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

from .offline_english import EnglishWorker
from .tts_interface import TTSInterface

BANK = Path(__file__).resolve().parents[3] / "models" / "tts"
# Fixed voice IDs, not paths or names provided by a character or API.
VOICES = {
    "vv_bii_58": ("ja", "VOICEVOX:猫使ビィ"),
    "jf_alpha": ("ja", "Alpha"),
    "jf_tebukuro": ("ja", "Tebukuro"),
    "jf_gongitsune": ("ja", "Gongitsune"),
    "qwen_brat": ("en", "美式 · 娇蛮傲气"),
    "af_bella": ("en", "Bella"),
    "af_heart": ("en", "Heart"),
    "af_nova": ("en", "Nova"),
    "af_sky": ("en", "Sky"),
    "zf_xiaoxiao": ("zh", "晓晓"),
    "zf_xiaobei": ("zh", "晓贝"),
    "zf_xiaoyi": ("zh", "晓伊"),
}
_SUPPORT = {
    "ja": ("pyopenjtalk/dictionary/sys.dic", "pyopenjtalk/openjtalk.cp310-win_amd64.pyd"),
    "en": ("misaki/data/us_gold.json", "misaki/data/us_silver.json"),
    "zh": ("pypinyin/__init__.py", "pypinyin/pinyin_dict.json"),
}


@lru_cache(maxsize=1)
def _installed(bank):
    # A source checkout without the public voice pack must stay silent on first run.
    installed = []
    try:
        if (bank / "bii").is_dir():
            from . import bundled_bii
            if bundled_bii.installed(bank):
                installed.append("vv_bii_58")
        if (bank / "brat").is_dir():
            from . import bundled_brat
            if bundled_brat.installed(bank):
                installed.append("qwen_brat")
        runtime = bank / "runtime"
        if not ((bank / "onnx/model_quantized.onnx").is_file() and (bank / "tokenizer.json").is_file()
                and (runtime / "onnxruntime/capi/onnxruntime_pybind11_state.pyd").is_file()):
            return tuple(installed)
        supported = {lang for lang, assets in _SUPPORT.items() if all((runtime / item).is_file() for item in assets)}
        installed.extend(key for key, (lang, _) in VOICES.items() if lang in supported and
                         (style := bank / "voices" / (key + ".bin")).is_file() and style.stat().st_size == 510 * 256 * 4)
    except OSError:
        pass
    return tuple(installed)


def catalog():
    return [{"id": key, "language": VOICES[key][0], "label": VOICES[key][1], "installed": True}
            for key in _installed(BANK)]


def default_for(language, role_id=None):
    # Default is the legacy Japanese speech / Chinese subtitle pair. With an
    # explicit language, never read Korean or another translation as Japanese.
    main = "ja" if language == "default" else language.partition("-")[0]
    available = _installed(BANK)
    if main == "en":
        # Keep character-specific defaults without changing the accent or
        # speed chosen manually for an imported character.
        preferred = "qwen_brat" if role_id == "grokchan" else "af_bella"
        if preferred in available:
            return preferred
    return next((key for key in available if VOICES[key][0] == main), None)


# Share a single warm CPU process across characters. It knows no role, memory or API key.
_worker = EnglishWorker(Path(__file__).with_name("bundled_worker.py"), BANK)
_worker.idle_timeout = 120

# Short, public demo lines only. Other text always uses live speech synthesis.
# Key clips by the exact line so changing a caption cannot play an older line.
_DEMOS = {
    "Hi! Good to see you. Try saying “Cheer me on!”":
        ("brat-hello.wav", "d6eed3691ca199cfdff510b87c04bdcea443bf345047c310405a83cb2b5e2669"),
    "See you soon! Take a little time for yourself.":
        ("brat-bye.wav", "8da9f22b981c9749f8cd7f6f7f72dfb5d8f6b0ee199d182c3dec7430ff997116"),
    "You’ve got this! Pick one tiny step to start with. I’m cheering you on.":
        ("brat-cheer.wav", "6f0d1f0bf73b2582088b1ae4d7b03d74c77218aeb22fee028388d7535190e04f"),
    "Seriously? You call that a win? I'm texting my dad.":
        ("brat-preview.wav", "d52a6b18dfea07acc46eaf35f3c75d8ea3a71263f15fe05cc463b255da6cc0df"),
}


def _demo(voice, text, speed):
    if voice != "qwen_brat" or speed != 1.0 or text not in _DEMOS:
        return None
    name, expected = _DEMOS[text]
    try:
        with (BANK / "brat" / name).open("rb") as clip:
            data = clip.read(512 * 1024)
        return data if sha256(data).hexdigest() == expected else None
    except OSError:
        return None


class TTSEngine(TTSInterface):
    def __init__(self, voice, speed=1.0):
        if voice not in _installed(BANK) or not 0.7 <= speed <= 1.4:
            raise ValueError("Built-in voice unavailable")
        self.voice, self.speed = voice, speed
        self.language = VOICES[voice][0]
        self.voice_id = f"bundled:v1:{voice}:{speed}"

    def generate_audio(self, text, file_name_no_ext=None):
        if not text.strip():
            return None
        if len(text) > 2000:
            raise ValueError("Speech input too long")
        raw = _demo(self.voice, text.strip(), self.speed) or _worker.render(self.voice, text, self.speed)
        target = Path(self.generate_cache_file_name(uuid4().hex, "wav"))
        target.write_bytes(raw)
        return str(target)
