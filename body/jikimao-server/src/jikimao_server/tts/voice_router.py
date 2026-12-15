"""Per-character voice selection. Only the selected engine receives text."""
import asyncio
from dataclasses import dataclass
import hashlib
from io import BytesIO
import os
from pathlib import Path
from typing import Literal
from uuid import uuid4
import wave
import weakref

import httpx
from fastapi import APIRouter, HTTPException, Response
from loguru import logger
from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..memory_scope import atomic_write, memory_dir
from .japanese_bank import SAMPLES as JA_SAMPLES
from .tts_interface import TTSInterface
from .voicevox_tts import TTSEngine as Voicevox
from . import aivis_runtime, bii_prosody, edge_tts, hybrid_tts, japanese_pack, local_sovits, windows_voice

Provider = Literal["voicevox", "aivis", "windows", "local", "edge", "hybrid", "sovits", "japanese"]


class VoiceChoice(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)
    provider: Provider
    cat: bool = False
    conversational: bool = False
    expressive: bool = False
    language: Literal["ja", "zh", "en", "ko", "multi", "auto", "both"]
    voice: str = Field(pattern=r"^[a-zA-Z0-9_.+-]{1,160}$")
    speed: float = Field(default=1.0, ge=0.7, le=1.4)
    port: int = Field(default=8880, ge=1024, le=65535)
    model: str = Field(default="", pattern=r"^[a-zA-Z0-9_.-]{0,100}$")

    @model_validator(mode="after")
    def check_voice(self):
        if self.provider == "local" and not self.model:
            raise ValueError("Specify the model served by the local speech endpoint")
        if self.conversational and (self.provider != "voicevox" or self.voice not in bii_prosody.BII_STYLES):
            raise ValueError("Conversational delivery requires a 猫使ビィ speaking style")
        if self.expressive and self.provider != "aivis":
            raise ValueError("Automatic expression matching requires a configured voice")
        if self.cat and self.provider != "aivis":
            raise ValueError("Cat delivery requires AivisSpeech")
        if self.provider == "japanese":
            if self.language != "ja" or self.voice not in japanese_pack.VOICES or self.model:
                raise ValueError("Unknown Japanese voice")
        elif self.provider == "sovits":
            preset = local_sovits.PRESETS.get(self.voice)
            if not preset or self.language != preset[0]:
                raise ValueError("Local preset and language do not match")
        elif self.provider == "edge":
            if not any(v["id"] == self.voice and v["language"] == self.language for v in edge_tts.PRESETS):
                raise ValueError("Invalid Edge voice")
        elif self.provider in ("voicevox", "aivis", "hybrid"):
            allowed = ("auto", "both") if self.provider == "hybrid" else ("ja",)
            if self.language not in allowed or not self.voice.isdecimal() or int(self.voice) > 2147483647:
                raise ValueError("Japanese style ID required")
        elif self.language not in ("ja", "zh", "en", "ko"):
            raise ValueError("Unsupported voice language")
        return self


def _wav(raw):
    with wave.open(BytesIO(raw), "rb") as audio:
        if not audio.getnframes() or audio.getnchannels() not in (1, 2) or not audio.readframes(1):
            raise ValueError("No PCM audio")
    return raw


class LocalSpeech(TTSInterface):
    """Loopback-only OpenAI-compatible WAV service with an explicit model and voice."""
    def __init__(self, choice):
        self.choice = choice
        self.client = httpx.Client(base_url=f"http://127.0.0.1:{choice.port}/v1/",
                                   timeout=30, trust_env=False, follow_redirects=False)
        weakref.finalize(self, self.client.close)

    def generate_audio(self, text, file_name_no_ext=None):
        c = self.choice
        body = dict(input=text, model=c.model, voice=c.voice, speed=c.speed, response_format="wav")
        with self.client.stream("POST", "audio/speech", json=body) as response:
            response.raise_for_status()
            data = bytearray()
            for part in response.iter_bytes():
                if len(data) + len(part) > 24 * 1024 * 1024:
                    raise ValueError("Speech response too large")
                data.extend(part)
        wav = _wav(bytes(data))
        path = Path(self.generate_cache_file_name(uuid4().hex, "wav"))
        path.write_bytes(wav)
        return str(path)


class _CaptionsOnly(TTSInterface):
    """A real snapshot for silent turns. No worker, HTTP request, audio file or fallback."""
    # Keep the touch cache distinct even when the draft matches the default speaker.
    voice_id = "captions-only"

    def generate_audio(self, text, file_name_no_ext=None):
        return None

    async def async_generate_audio(self, text, file_name_no_ext=None):
        return None


@dataclass(frozen=True)
class ActiveVoice:
    choice: VoiceChoice
    engine: TTSInterface
    profile: aivis_runtime.PersonalVoice | None = None
    variants: dict[str, TTSInterface] | None = None

    def select_engine(self, expression=None, touch=None, *, text="", quiet=False):
        if self.variants and self.profile:
            return self.variants[self.profile.pick(expression, touch, text=text, quiet=quiet)]
        return self.engine

    @property
    def enabled(self):
        return not isinstance(self.engine, _CaptionsOnly)

    @property
    def language(self):
        # SpeechTurn only speculatively queues real spoken languages.
        return self.choice.language if self.enabled else "captions"

    async def async_generate_audio(self, text, file_name_no_ext=None):
        return await self.select_engine(text=text).async_generate_audio(text, file_name_no_ext)

    def remove_file(self, path):
        self.engine.remove_file(path)


class VoiceRouter:
    """Shared by live connections. Replace a snapshot only after successful validation."""
    def __init__(self, original: Voicevox):
        self.path = memory_dir() / "voice.local.json"
        self.defaults = {key: getattr(original, key) for key in (
            "base_url", "pitch_scale", "intonation_scale", "volume_scale",
            "pre_phoneme_length", "post_phoneme_length", "timeout")}
        self.default = VoiceChoice(provider="voicevox", voice=str(original.speaker),
                                   language="ja", speed=min(1.4, max(0.7, original.speed_scale)))
        portable = os.getenv("JIKIMAO_PORTABLE") == "1"
        self._active = ActiveVoice(self.default, _CaptionsOnly() if portable else original)
        self._lock = asyncio.Lock()
        try:
            choice = VoiceChoice.model_validate_json(self.path.read_bytes())
            # A saved choice equal to the default is still an explicit opt-in.
            self._active = ActiveVoice(choice, original) if choice == self.default else self.build(choice)
        except FileNotFoundError:
            pass
        except (OSError, ValueError):
            logger.warning("Ignoring invalid local voice settings")

    def snapshot(self):
        return self._active

    @property
    def language(self):
        return self._active.language

    @property
    def voice_id(self):
        active = self._active
        if not active.enabled:
            return active.engine.voice_id
        choice = active.choice
        inactive = {key for key in ("cat", "conversational", "expressive") if not getattr(choice, key)}
        encoded = choice.model_dump_json(exclude=inactive)
        if choice.provider == "aivis" and (active.profile or choice.cat):
            encoded += "|aivis-pcm-v1"
        if active.profile:
            encoded += active.profile.model_dump_json()
        return hashlib.sha256(encoded.encode()).hexdigest()

    @property
    def speaker(self):
        current = self._active.choice
        return int(current.voice if current.provider in ("voicevox", "hybrid") else self.default.voice)

    async def async_generate_audio(self, text, file_name_no_ext=None):
        return await self._active.async_generate_audio(text, file_name_no_ext)

    def remove_file(self, path):
        self._active.remove_file(path)

    def build(self, choice):
        if choice.provider == "japanese":
            engine = japanese_pack.build(choice.voice, choice.speed, self.defaults["base_url"])
        elif choice.provider == "windows":
            engine = windows_voice.TTSEngine(choice.voice, choice.speed)
        elif choice.provider == "sovits":
            engine = local_sovits.TTSEngine(choice.voice, choice.speed)
        elif choice.provider == "local":
            engine = LocalSpeech(choice)
        elif choice.provider == "edge":
            engine = edge_tts.TTSEngine(choice.voice, edge_tts.rate(choice.speed))
        elif choice.provider == "aivis":
            profile = next((p for p in aivis_runtime.personal_voices() if choice.voice in p.tones), None)
            if choice.expressive and (not profile or profile.default != choice.voice
                                      or not (profile.expressions or profile.touch or profile.cues)):
                raise ValueError("Select the configured default tone for automatic delivery")
            if profile:
                # Never mutate the speaker on a live engine: two lines can synthesize concurrently.
                ids = profile.tones if choice.expressive else [choice.voice]
                variants = {k: aivis_runtime.AivisEngine(int(k), choice.speed, choice.cat,
                                                        tone=profile.tones[k]) for k in ids}
                return ActiveVoice(choice, variants[choice.voice], profile,
                                   variants if choice.expressive else None)
            engine = aivis_runtime.AivisEngine(int(choice.voice), choice.speed, choice.cat)
        else:
            factory = bii_prosody.ConversationalBii if choice.conversational else Voicevox
            engine = factory(**self.defaults, speaker=int(choice.voice), speed_scale=choice.speed, warmup=False)
            if choice.provider == "hybrid":
                engine = hybrid_tts.TTSEngine(japanese=engine, language=choice.language, zh_rate=edge_tts.rate(choice.speed))
        return ActiveVoice(choice, engine)

    async def catalog(self, provider):
        if provider == "japanese":
            return [v for v in await asyncio.to_thread(japanese_pack.catalog) if v["installed"]]
        if provider == "sovits":
            return [item for item in local_sovits.catalog() if item["installed"]]
        if provider == "edge":
            return list(edge_tts.PRESETS)
        if provider == "hybrid":
            provider = "voicevox"
        if provider == "windows":
            return await asyncio.to_thread(windows_voice.list_voices)
        if provider == "aivis":
            data = await aivis_runtime.speakers()
        elif provider == "voicevox":
            base = self.defaults["base_url"]
            async with httpx.AsyncClient(timeout=3, trust_env=False) as client:
                data = (await client.get(base.rstrip("/") + "/speakers")).raise_for_status().json()
        else:
            return []
        return [{"id":str(style["id"]), "label":f"{speaker['name']} · {style['name']}", "language":"ja"}
                for speaker in data for style in speaker.get("styles", [])]

    async def sample(self, choice, *, preview=False, line="a"):
        if choice.provider != "local":
            voices = await self.catalog(choice.provider)
            language = "ja" if choice.provider == "hybrid" else choice.language
            if not any(v["id"] == choice.voice and v["language"] == language for v in voices):
                raise ValueError("Unknown voice or language")
        active = self.build(choice)
        # Applying a choice always tests the live engine even after a successful preview.
        if preview and choice.provider == "japanese" and choice.speed == 1.0:
            cached = await asyncio.to_thread(japanese_pack.preview, choice.voice, line)
            if cached:
                return active, cached
        if preview and choice.provider == "sovits" and choice.speed == 1.0:
            cached = await asyncio.to_thread(local_sovits.preview, choice.voice)
            if cached:
                return active, cached
        if preview and choice.provider == "aivis":
            cached = await asyncio.to_thread(aivis_runtime.greeting, choice.voice, choice.speed, choice.cat)
            if cached:
                try:
                    return active, _wav(cached)
                except (EOFError, ValueError, wave.Error):
                    pass
        ja, zh = "おかえり、今日も一緒に見ようね。", "回来啦，要一起看点什么吗？"
        if preview and choice.provider == "japanese":
            ja = JA_SAMPLES[line]
        if preview and choice.provider == "voicevox" and choice.voice in bii_prosody.BII_STYLES:
            ja = bii_prosody.PREVIEW_LINE
        if choice.cat:
            ja = aivis_runtime.CAT_GREETING
        greeting = {
            "zh": zh,
            "en": "Welcome back! Want to watch something together?",
            "ko": "어서 와! 오늘은 같이 뭐 볼까?",
            "multi": "おかえり。今天一起看点什么吗？ Let's watch!",
        }.get(choice.language, ja)
        def render():
            if choice.provider == "hybrid":
                path = active.engine.bilingual(ja, zh)
            else:
                path = active.engine.generate_audio(greeting, "sample-" + uuid4().hex)
            if not path:
                raise ValueError("No audio")
            try:
                return _wav(Path(path).read_bytes())
            finally:
                active.remove_file(path)
        return active, await asyncio.to_thread(render)

    async def apply(self, choice):
        async with self._lock:
            active, _ = await self.sample(choice)
            await asyncio.to_thread(atomic_write, self.path, choice.model_dump_json(indent=2))
            self._active = active
            return choice


def _voice_failure(provider):
    # Never forward the exception. HTTP errors may include text or request URLs.
    return {
        "japanese": "请检查对应的本机声库、离线运行环境或 VOICEVOX。首次合成可能需要几十秒。",
        "sovits": "请检查本机 GPT-SoVITS 运行环境和对应声线文件，首次加载可能需要几十秒。",
        "aivis": "请启动 AivisSpeech（本机 10101）并确认已安装声音模型，然后刷新。",
        "edge": "Edge 在线合成失败，请检查网络或试试其他音色。",
        "hybrid": "请检查本机 VOICEVOX 和 Edge 网络连接，两种声音都需要合成成功。",
        "voicevox": "请检查 VOICEVOX 是否已启动，并刷新音色。",
        "local": "请检查本机端口、模型和音色 ID，服务需要返回 WAV 音频。",
        "windows": "请检查 Windows 是否安装了对应语言的语音包。",
    }[provider]


def voice_routes(context):
    router = APIRouter(prefix="/voice")

    def current():
        engine = getattr(context, "tts_engine", None)
        if not isinstance(engine, VoiceRouter):
            # A legacy 409 makes older settings panels probe /voice-speakers.
            if os.getenv("JIKIMAO_PORTABLE") == "1":
                raise HTTPException(503, "语音设置尚未就绪，请稍后重试。")
            raise HTTPException(409, "当前引擎由角色配置管理")
        return engine

    @router.get("")
    async def read():
        engine = current()
        profiles = await asyncio.to_thread(aivis_runtime.personal_voices)
        snapshot = engine.snapshot()
        return {"current": snapshot.choice, "default": engine.default, "enabled": snapshot.enabled,
                "sovits_voices": local_sovits.catalog(),
                "japanese_voices": await asyncio.to_thread(japanese_pack.catalog),
                "online_providers": ["edge", "hybrid"], "personal_voices": [p.menu() for p in profiles]}

    @router.get("/catalog")
    async def catalog(provider: Provider):
        try:
            return await current().catalog(provider)
        except HTTPException:
            raise
        except Exception:
            raise HTTPException(503, _voice_failure(provider)) from None

    @router.post("/preview")
    async def preview(choice: VoiceChoice, line: Literal["a", "b"] = "a"):
        try:
            _, wav = await current().sample(choice, preview=True, line=line)
            return Response(wav, media_type="audio/wav", headers={"Cache-Control":"no-store"})
        except HTTPException:
            raise
        except Exception:
            raise HTTPException(503, _voice_failure(choice.provider)) from None

    @router.post("")
    async def apply(choice: VoiceChoice):
        try:
            return await current().apply(choice)
        except HTTPException:
            raise
        except Exception:
            raise HTTPException(503, "未更改声线。" + _voice_failure(choice.provider)) from None

    return router
