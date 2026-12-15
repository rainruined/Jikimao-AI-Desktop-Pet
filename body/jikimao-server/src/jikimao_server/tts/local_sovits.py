"""Optional on-device GPT-SoVITS voices. Never start a worker for catalog queries."""
import atexit
import json
import os
from pathlib import Path
import subprocess
from uuid import uuid4
import wave

from .speech_pipe import PipeWorker, valid_wav
from .tts_interface import TTSInterface


PRESETS = {
    "tyc": ("ja", "月读 · つくよみちゃん"),
    "fushun": ("zh", "抚顺"),
}
_ROOT = Path(__file__).resolve().parents[5]
_WORKER = Path(__file__).with_name("sovits_worker.py")


def home():
    return Path(os.environ.get("JIKIMAO_SOVITS_HOME") or _ROOT / ".runtime/voices/selected").resolve()


def _runtime():
    directory = home()
    data = json.loads((directory / "engine.local.json").read_bytes())
    python = (directory / data["python"]).resolve()
    engine = (directory / data["engine"]).resolve()
    if not python.is_file() or not (engine / "run_inference.py").is_file():
        raise ValueError("Missing local speech engine")
    return directory, python, engine, data["voices"]


def _installed():
    try:
        directory, _, _, voices = _runtime()
        for key in PRESETS:
            item = voices.get(key)
            if isinstance(item, dict) and all(isinstance(item.get(k), str) and
                    (directory / item[k]).is_file() for k in ("gpt", "sovits", "prompt")):
                yield key, item
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return


def catalog():
    ready = dict(_installed())
    return [dict(id=k, label=name, language=lang, installed=k in ready)
            for k, (lang, name) in PRESETS.items()]


def preview(voice):
    # Only fixed greetings provided by the local installation are cached.
    try:
        item = dict(_installed())[voice]
        path = home() / item["preview"]
        if path.is_file() and path.stat().st_size <= 2_000_000:
            return valid_wav(path.read_bytes())
    except (OSError, ValueError, KeyError, TypeError, EOFError, wave.Error):
        pass
    return None


class _Worker(PipeWorker):
    def _start(self):
        directory, python, engine, _ = _runtime()
        # No shell, no inherited API credentials and no conversation in argv.
        env = {key: os.environ[key] for key in (
            "SYSTEMROOT", "WINDIR", "COMSPEC", "PATH", "CUDA_PATH", "CUDA_VISIBLE_DEVICES",
            "LD_LIBRARY_PATH", "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE", "PATHEXT",
        ) if key in os.environ}
        temp = directory / "tmp"
        temp.mkdir(exist_ok=True)
        env.update(TEMP=str(temp), TMP=str(temp), TMPDIR=str(temp), HOME=str(directory),
                   USERPROFILE=str(directory), HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1",
                   HF_HUB_DISABLE_TELEMETRY="1", TOKENIZERS_PARALLELISM="false",
                   TORCH_FORCE_WEIGHTS_ONLY_LOAD="1", TORCHDYNAMO_DISABLE="1")
        for name in ("XDG_CACHE_HOME", "HF_HOME", "TORCH_HOME", "MPLCONFIGDIR", "CUDA_CACHE_PATH",
                     "TRITON_CACHE_DIR", "NUMBA_CACHE_DIR", "TORCHINDUCTOR_CACHE_DIR"):
            env[name] = str(directory / "cache" / name.lower())
        return subprocess.Popen([str(python), "-I", "-B", "-u", "-X", "utf8", str(_WORKER), str(directory)],
                                cwd=engine, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, env=env, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


_worker = _Worker()
atexit.register(_worker.close)


class TTSEngine(TTSInterface):
    def __init__(self, voice, speed):
        if voice not in PRESETS:
            raise ValueError("Unknown local voice")
        self.voice = voice
        self.speed = speed
        self.language = PRESETS[voice][0]
        self.voice_id = f"sovits:{voice}:{speed}"

    def generate_audio(self, text, file_name_no_ext=None):
        if not text.strip():
            return None
        if self.voice not in dict(_installed()):
            raise ValueError("Local voice is not installed")
        raw = _worker.render(self.voice, text, self.speed)
        path = Path(self.generate_cache_file_name(uuid4().hex, "wav"))
        path.write_bytes(raw)
        return str(path)
