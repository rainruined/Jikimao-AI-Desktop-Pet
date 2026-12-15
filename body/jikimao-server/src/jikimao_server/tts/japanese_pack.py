"""Opt-in Japanese voices, with fixed previews and local live synthesis."""
import atexit
from io import BytesIO
import json
import os
from pathlib import Path
import subprocess
import tempfile
from urllib.parse import urlsplit
from uuid import uuid4
import wave

from .japanese_bank import KOKORO_FILES, VOICES, pack_file
from .reading_fix import apply as fix_reading
from .speech_pipe import PipeWorker, valid_wav
from .tts_interface import TTSInterface
from .voicevox_tts import TTSEngine as Voicevox


_ROOT = Path(__file__).resolve().parents[5]
_PACK = _ROOT / ".runtime/voices/japanese"


def home():
    """Only the local operator can configure the data directory. Never read paths from voice choices."""
    location = os.environ.get("JIKIMAO_JAPANESE_VOICES")
    if location:
        if not Path(location).is_absolute():
            raise ValueError("An absolute voice pack directory is required")
        return Path(location).resolve()
    pointer = _PACK / "pack.local.json"
    if pointer.is_file():
        info = json.loads(pointer.read_text("utf-8-sig"))
        return (_PACK / info["assets"]).resolve()
    return _PACK.resolve()


def _runtime():
    directory = Path(os.environ.get("JIKIMAO_AIVIS_HOME") or _ROOT / ".runtime/aivis")
    if not directory.is_absolute():
        raise ValueError("Absolute local runtime required")
    directory = directory.resolve()
    engine = directory / "AivisSpeech-Engine-1.3.1"
    python = engine / ".venv/Scripts/python.exe"
    if not (python.is_file() and python.resolve().is_relative_to(directory)):
        raise ValueError("Japanese speech runtime unavailable")
    return python, engine


def _installed(folder, preset):
    if preset.engine == "VOICEVOX":
        # The loopback engine can start later. Its speaker UUID is checked before sending text.
        return True
    try:
        _, engine = _runtime()
        if preset.engine == "Kokoro":
            return all(pack_file(folder, "models/kokoro-ja/" + f).is_file() for f in KOKORO_FILES)
        return (pack_file(folder, "models/" + preset.model + ".aivmx").is_file()
                and (engine.parent / "data/BertModelCaches").is_dir())
    except (OSError, ValueError):
        return False


def catalog():
    """An absent pack adds no UI. Reading the catalog never starts an engine or requests a network."""
    try:
        folder = home()
        manifest = pack_file(folder, "voices.json")
        if not manifest.is_file() or manifest.stat().st_size > 512_000:
            return []
        rows = json.loads(manifest.read_text("utf-8-sig"))
        if not isinstance(rows, list):
            return []
        # Ignore filenames, URLs, code, labels and tuning supplied by a pack. Only known IDs opt in.
        available = {row["id"] for row in rows if isinstance(row, dict) and isinstance(row.get("id"), str)}
        return [
            dict(id=key, label=v.label, style=v.style, language="ja", engine=v.engine,
                 credit=v.credit, terms=v.terms, installed=_installed(folder, v))
            for key, v in VOICES.items() if key in available
        ]
    except (OSError, ValueError, KeyError, TypeError, RuntimeError):
        return []


def _speech(raw):
    valid_wav(raw)
    with wave.open(BytesIO(raw), "rb") as w:
        if not any(w.readframes(w.getnframes())):
            raise ValueError("Silent speech")
    return raw


def preview(voice, line):
    if voice not in VOICES or line not in ("a", "b"):
        raise ValueError("Unknown Japanese sample")
    try:
        path = pack_file(home(), f"samples/{voice}-{line}.wav")
        if path.is_file() and path.stat().st_size <= 2_000_000:
            return _speech(path.read_bytes())
    except (OSError, ValueError, EOFError, wave.Error):
        pass
    return None


class _Local(PipeWorker):
    _scratch = None

    def _close(self):
        super()._close()
        if self._scratch is not None:
            self._scratch.cleanup()
            self._scratch = None

    def _start(self):
        python, engine = _runtime()
        folder = home()
        script = Path(__file__).resolve().with_name("japanese_worker.py")
        env = {k: os.environ[k] for k in (
            "SYSTEMROOT", "WINDIR", "COMSPEC", "PATH", "PATHEXT", "ProgramFiles", "ProgramFiles(x86)",
            "PROGRAMDATA", "PROCESSOR_ARCHITECTURE", "NUMBER_OF_PROCESSORS",
        ) if k in os.environ}
        self._scratch = tempfile.TemporaryDirectory(prefix="jikimao-ja-", ignore_cleanup_errors=True)
        temp = self._scratch.name
        for key in ("TEMP", "TMP", "TMPDIR", "HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA",
                    "XDG_CACHE_HOME", "HF_HOME", "NLTK_DATA"):
            env[key] = temp
        env.update(HF_HUB_OFFLINE="1", HF_HUB_DISABLE_IMPLICIT_TOKEN="1", HF_HUB_DISABLE_TELEMETRY="1",
                   TOKENIZERS_PARALLELISM="false", OMP_NUM_THREADS="4", OPENBLAS_NUM_THREADS="2")
        try:
            return subprocess.Popen(
                [str(python), "-I", "-B", "-u", "-X", "utf8", str(script), str(folder), str(engine), temp],
                cwd=temp, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except Exception:
            self._close()
            raise


_worker = _Local()
atexit.register(_worker.close)


class _JapaneseVoicevox(Voicevox):
    def __init__(self, preset, speed, base_url):
        url = urlsplit(base_url)
        if (url.scheme != "http" or url.hostname != "127.0.0.1" or url.username or url.password
                or url.path not in ("", "/") or url.fragment or url.query):
            raise ValueError("Local VOICEVOX required")
        self._preset = preset
        self._checked = False
        super().__init__(base_url=base_url, speaker=preset.speaker, speed_scale=speed * preset.rate,
                         intonation_scale=preset.intonation, pitch_scale=0, pre_phoneme_length=.12,
                         post_phoneme_length=.20, warmup=False, enable_interrogative_upspeak=False)

    def _render(self, text, speaker, cancelled):
        if not self._checked and not cancelled.is_set() and not self._closed:
            speakers = self._pool().get("speakers").raise_for_status().json()
            if not any(s["speaker_uuid"] == self._preset.speaker_uuid and
                       any(t["id"] == speaker for t in s["styles"]) for s in speakers):
                raise ValueError("Japanese voice is missing")
            self._checked = True
        data = super()._render(text, speaker, cancelled)
        return _speech(data) if data else None


class _JapanesePipe(TTSInterface):
    def __init__(self, voice, speed):
        self.voice = voice
        self.speed = speed

    def generate_audio(self, text, file_name_no_ext=None):
        if not text.strip():
            return None
        if not _installed(home(), VOICES[self.voice]):
            raise ValueError("Japanese model unavailable")
        data = _speech(_worker.render(self.voice, fix_reading(text), self.speed))
        path = Path(self.generate_cache_file_name(uuid4().hex, "wav"))
        path.write_bytes(data)
        return str(path)


def build(voice, speed, base_url):
    preset = VOICES[voice]
    if preset.engine == "VOICEVOX":
        return _JapaneseVoicevox(preset, speed, base_url)
    return _JapanesePipe(voice, speed)
