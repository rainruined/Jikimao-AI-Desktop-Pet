"""Optional private AivisSpeech runtime. A normal external engine still works."""
import asyncio
import json
import os
from pathlib import Path
import subprocess
import threading
import time

import httpx
from pydantic import BaseModel, Field, ValidationError

from .delivery import delivery_cue
from .voicevox_tts import TTSEngine as Voicevox


URL = "http://127.0.0.1:10101"
_lock = threading.Lock()
_child = None


def _home():
    directory = os.environ.get("JIKIMAO_AIVIS_HOME")
    if directory and Path(directory).is_absolute():
        return Path(directory)
    return None


def catalog():
    """A setup may pre-render its fixed greetings so auditions need no background process."""
    home = _home()
    if home:
        try:
            data = json.loads((home / "preview/catalog.json").read_text(encoding="utf-8"))
            if isinstance(data, list) and data:
                return data
        except (OSError, ValueError):
            pass
    return None


class Tone(BaseModel):
    label: str = Field(min_length=1, max_length=20)
    intensity: float = Field(default=1.0, ge=0.0, le=1.2)
    # Relative adjustments to this local style. Never amplify a loud model.
    pitch: float = Field(default=0.0, ge=-0.2, le=0.15)
    volume: float = Field(default=1.0, ge=0.1, le=1.0)
    tempo: float = Field(default=1.0, ge=0.5, le=1.3)
    short_limit: int = Field(default=0, ge=0, le=200)


class PersonalVoice(BaseModel):
    """Private, local style IDs scoped to one installed speaker, never a shared model."""
    speaker_uuid: str
    name: str = Field(min_length=1, max_length=80)
    detail: str = Field(max_length=48)
    default: str
    tones: dict[str, Tone]
    expressions: dict[str, str] = Field(default_factory=dict)
    touch: dict[str, str] = Field(default_factory=dict)
    cues: dict[str, str] = Field(default_factory=dict)

    def matches(self, speaker):
        installed = {str(t["id"]) for t in speaker["styles"]}
        return (speaker.get("speaker_uuid") == self.speaker_uuid
                and speaker["name"] == self.name and self.default in self.tones
                and set(self.tones) <= installed
                and all(set(mapping.values()) <= self.tones.keys()
                        for mapping in (self.expressions, self.touch, self.cues)))

    def pick(self, expression, touch=None, *, text="", quiet=False):
        if touch:
            specific = self.touch.get(f"{touch}:{expression}", self.touch.get(touch))
            if specific:
                return specific
        selected = self.expressions.get(str(expression), self.default)
        if not touch and self.cues:
            cue = delivery_cue(text, quiet=quiet, explicit=selected != self.default)
            if cue in self.cues:
                selected = self.cues[cue]
        # A brief reaction should not color an entire spoken explanation.
        limit = self.tones[selected].short_limit
        return self.default if limit and len(text.strip()) > limit else selected

    def menu(self):
        return dict(name=self.name, detail=self.detail, default=self.default,
                    labels={k: v.label for k, v in self.tones.items()},
                    expressive=bool(self.expressions or self.touch or self.cues))


def personal_voices():
    home = _home()
    if not home:
        return []
    try:
        configs = json.loads((home / "preview" / "profiles.local.json").read_text("utf-8-sig"))
        speakers = catalog() or []
        if not isinstance(configs, list):
            return []
        result = []
        for config in configs:
            try:
                preset = PersonalVoice.model_validate(config)
                if (any(preset.matches(s) for s in speakers)
                        and all(p.name != preset.name for p in result)):
                    result.append(preset)
            except (ValidationError, TypeError, AttributeError, KeyError):
                continue
        return result
    except (OSError, ValueError):
        return []


CAT_GREETING = "んにゃ？　おかえり。今日も一緒に見よっか。"


def greeting(voice, speed, cat=False):
    home = _home()
    if home and speed == 1.0 and voice.isdecimal():
        try:
            suffix = ".cat.wav" if cat else ".wav"
            return (home / "preview" / f"{voice}{suffix}").read_bytes()
        except OSError:
            pass
    return None


def _launch(home):
    # Only a locally provisioned runtime is eligible. No executable, port or arguments
    # come from a character, its imported files, or the voice settings API.
    runtime = next(home.glob("AivisSpeech-Engine-*/.venv/Scripts/python.exe"))
    script = home / "serve.py"
    if not script.is_file() or not all(p.resolve().is_relative_to(home.resolve()) for p in (runtime, script)):
        raise RuntimeError("Invalid AivisSpeech runtime")
    env = {k: os.environ[k] for k in (
        "SystemRoot", "WINDIR", "COMSPEC", "PATH", "PATHEXT", "ProgramFiles",
        "ProgramFiles(x86)", "PROGRAMDATA", "PROCESSOR_ARCHITECTURE", "NUMBER_OF_PROCESSORS",
    ) if k in os.environ}
    env.update(TEMP=str(home / "tmp"), TMP=str(home / "tmp"), PYTHONUTF8="1")
    return subprocess.Popen(
        [str(runtime), "-B", "-X", "utf8", str(script), f"--parent={os.getpid()}"],
        cwd=home, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def ensure_running():
    """Serialize cold starts across role changes. Never stop a separately launched server."""
    global _child
    home = _home()
    if not home:
        return
    with _lock:
        if _child is not None and _child.poll() is None:
            return
        with httpx.Client(base_url=URL, timeout=2, trust_env=False) as client:
            try:
                client.get("/speakers").raise_for_status()
                return
            except (httpx.ConnectError, httpx.ConnectTimeout):
                pass
            proc = _launch(home)
            deadline = time.monotonic() + 90
            while proc.poll() is None and time.monotonic() < deadline:
                try:
                    client.get("/speakers").raise_for_status()
                except (httpx.ConnectError, httpx.TimeoutException):
                    time.sleep(.2)
                else:
                    _child = proc
                    return
            if proc.poll() is None:
                proc.terminate()
            raise RuntimeError("Local AivisSpeech did not start")


async def speakers():
    prepared = await asyncio.to_thread(catalog)
    if prepared is not None:
        return prepared
    await asyncio.to_thread(ensure_running)
    async with httpx.AsyncClient(timeout=3, trust_env=False) as client:
        return (await client.get(URL + "/speakers")).raise_for_status().json()


def _adjust_playback_rate(wav: bytes, rate: int) -> bytes:
    """Change pitch by resampling the original waveform, without estimating F0."""
    if rate == 1000:
        return wav
    from io import BytesIO

    import numpy as np
    import soundfile as sf
    from scipy.signal import resample_poly

    samples, sample_rate = sf.read(BytesIO(wav), dtype="float32", always_2d=True)
    if not samples.size or not np.isfinite(samples).all():
        raise ValueError("Invalid Aivis audio")
    changed = resample_poly(samples, 1000, rate, axis=0, window=("kaiser", 8.6))
    # Interpolation may overshoot a sharp consonant. Never raise the original peak.
    ceiling = min(float(np.max(np.abs(samples))), .99)
    peak = float(np.max(np.abs(changed)))
    if peak > ceiling:
        changed *= ceiling / peak
    buffer = BytesIO()
    sf.write(buffer, changed, sample_rate, format="WAV", subtype="PCM_16")
    return buffer.getvalue()


class AivisEngine(Voicevox):
    def __init__(self, speaker, speed, cat=False, *, tone=None):
        self.cat = cat
        self.tone = tone
        # Nonzero Aivis pitchScale invokes WORLD resynthesis. High voices can
        # break into noise there. Use a fixed ratio for each immutable engine.
        pitch = tone.pitch if tone else (0.023 if cat else 0.0)
        self._rate = round(1000 * (1 + pitch))
        super().__init__(base_url=URL, timeout=60, speaker=speaker, speed_scale=speed,
                         intonation_scale=tone.intensity if tone else 1.0,
                         pitch_scale=0.0,
                         volume_scale=tone.volume if tone else 1.0, warmup=False)

    def preload(self):
        """Load only the selected local model, without sending a message or generating audio."""
        if self._closed or not _home():
            return
        ensure_running()
        self._pool().post("initialize_speaker", params={
            "speaker": self.speaker, "skip_reinit": "true",
        }).raise_for_status()

    def _configure_query(self, query):
        super()._configure_query(query)
        # Compensate during synthesis so playback retains the chosen speaking speed.
        if self._rate != 1000:
            query["speedScale"] = self.speed_scale * 1000 / self._rate
        if self.tone:
            query["tempoDynamicsScale"] = self.tone.tempo
        if self.cat:
            # Aivis maps 1..2 of intonationScale onto 1..10 of style weight.
            # Use a small increment, and let rhythm carry most of the change.
            query["tempoDynamicsScale"] = query.get("tempoDynamicsScale", 1.0) * 1.17
            if not self.tone:
                query["intonationScale"] = 1.035

    def _render(self, text, speaker, cancelled):
        if not self._closed and not cancelled.is_set():
            ensure_running()
        wav = super()._render(text, speaker, cancelled)
        if not wav or cancelled.is_set() or self._closed:
            return None
        return _adjust_playback_rate(wav, self._rate)
