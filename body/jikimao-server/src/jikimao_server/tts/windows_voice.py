"""Offline Windows voices. No driver registration, playback device or network TTS."""
import math
from pathlib import Path, PureWindowsPath
import re
import sys
from uuid import uuid4
import wave

from .tts_interface import TTSInterface


_CACHE_DIR = Path(__file__).resolve().parents[3] / "cache"
_CATEGORIES = ("Speech_OneCore", "Speech")
_PCM_22KHZ_16BIT_MONO = 22  # SpeechAudioFormatType.SAFT22kHz16BitMono
_PLAIN_TEXT = 16  # SpeechVoiceSpeakFlags.SVSFIsNotXML, synchronous
_CHANGED_MODE = -2147417850  # RPC_E_CHANGED_MODE
_PROBES = {"zh": "你好", "ja": "はい", "en": "Hello", "ko": "안녕하세요"}


def _in_com(operation, *args):
    """COM objects are local to a single worker call, only bytes or metadata may escape."""
    if sys.platform != "win32":
        raise RuntimeError("本机没有 Windows 语音服务")
    try:
        import pythoncom
        from win32com.client import dynamic
    except ImportError:
        raise RuntimeError("Windows 本机语音需要 pywin32") from None

    def create(prog_id):
        # Create our own in-process object instead of attaching to a running voice.
        obj = pythoncom.CoCreateInstance(
            prog_id, None, pythoncom.CLSCTX_INPROC_SERVER, pythoncom.IID_IDispatch
        )
        return dynamic.Dispatch(obj)

    initialized = False
    try:
        try:
            pythoncom.CoInitializeEx(pythoncom.COINIT_APARTMENTTHREADED)
            initialized = True
        except pythoncom.com_error as exc:
            if exc.hresult != _CHANGED_MODE:
                raise
            # A caller-owned multithreaded apartment already exists.
        return operation(create, *args)
    except Exception:
        # Drop COM references held by any traceback before closing this apartment.
        pass
    finally:
        if initialized:
            pythoncom.CoUninitialize()
    raise RuntimeError("Windows 本机语音合成不可用，请检查系统语音包")


def _language(locale_ids):
    # SAPI stores hexadecimal language identifiers, sometimes separated by semicolons.
    for item in locale_ids.split(";"):
        try:
            language = {0x04: "zh", 0x09: "en", 0x11: "ja", 0x12: "ko"}.get(int(item, 16) & 0x3FF)
        except ValueError:
            continue
        if language:
            return language
    return None


def _installed(create):
    for category in _CATEGORIES:
        try:
            group = create("SAPI.SpObjectTokenCategory")
            group.SetId(r"HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft" + "\\" + category + r"\Voices", False)
            tokens = group.EnumerateTokens()
            count = tokens.Count
        except Exception:
            continue
        for i in range(count):
            try:
                token = tokens.Item(i)
                key = token.Id.rsplit("\\", 1)[-1]
                # Only the built-in Microsoft local voice families. No third-party SAPI adapters.
                if not key.startswith(("MSTTS_V", "TTS_MS_")) or token.GetAttribute("Vendor") != "Microsoft":
                    continue
                if token.GetAttribute("Gender").strip().casefold() != "female":
                    continue
                language = _language(token.GetAttribute("Language"))
                name = token.GetAttribute("Name").removesuffix(" Desktop").strip()
                if language and name:
                    yield token, {"id": key, "label": name, "language": language}
            except Exception:
                continue


def _pcm(create, token, text, rate):
    voice = create("SAPI.SpVoice")
    stream = create("SAPI.SpMemoryStream")
    stream.Format.Type = _PCM_22KHZ_16BIT_MONO
    voice.AllowAudioOutputFormatChangesOnNextSet = False
    voice.AudioOutputStream = stream
    voice.Voice = token
    if voice.Voice.Id != token.Id:
        raise RuntimeError("系统未选中指定音色")
    voice.Rate = rate
    voice.Speak(text, _PLAIN_TEXT)
    fmt = stream.Format.GetWaveFormatEx()
    data = bytes(stream.GetData())
    if ((fmt.FormatTag, fmt.Channels, fmt.BitsPerSample, fmt.SamplesPerSec) != (1, 1, 16, 22050)
            or not data or len(data) % 2 or not any(data)):
        raise RuntimeError("Windows 语音未生成有效音频")
    return data


def _discover(create):
    found = {}
    for token, info in _installed(create):
        identity = info["language"], info["label"].casefold()
        if identity in found:
            continue
        # OneCore voices may be listed but unusable in a particular desktop session.
        try:
            _pcm(create, token, _PROBES[info["language"]], 0)
        except Exception:
            continue
        found[identity] = info
    return list(found.values())


def list_voices() -> list[dict[str, str]]:
    """Discover usable local voices in supported languages without playing a sound."""
    try:
        return _in_com(_discover)
    except RuntimeError:
        return []


def _synthesize(create, voice_id, text, rate):
    for token, info in _installed(create):
        if info["id"] == voice_id:
            return _pcm(create, token, text, rate)
    return None


class TTSEngine(TTSInterface):
    file_extension = "wav"

    def __init__(self, voice: str, speed: float = 1.0):
        if not isinstance(voice, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,160}", voice):
            raise ValueError("请指定 Windows 本机音色 ID")
        if isinstance(speed, bool) or not isinstance(speed, (float, int)) or not 0.7 <= speed <= 1.4:
            raise ValueError("Windows 语速需要在 0.7 至 1.4 之间")
        self.voice = voice
        self.speed = float(speed)

    def generate_audio(self, text: str, file_name_no_ext=None) -> str:
        if not isinstance(text, str) or not text.strip() or "\0" in text:
            raise ValueError("需要有效的朗读文本")
        stem = file_name_no_ext if file_name_no_ext is not None else uuid4().hex
        if (not isinstance(stem, str) or not re.fullmatch(r"[\w-][\w.-]{0,127}", stem)
                or PureWindowsPath(stem + ".wav").is_reserved()):
            raise ValueError("语音缓存文件名无效")
        # SAPI uses integer steps. The installed voices increase speed by ~11.5% per step.
        rate = round(math.log(self.speed, 1.115))
        data = _in_com(_synthesize, self.voice, text.strip(), rate)
        if data is None:
            raise ValueError("未找到所选的 Windows 本机音色")
        _CACHE_DIR.mkdir(exist_ok=True, parents=True)
        path = _CACHE_DIR / (stem + ".wav")
        with wave.open(str(path), "wb") as output:
            output.setparams((1, 2, 22050, 0, "NONE", "not compressed"))
            output.writeframes(data)
        return str(path)
