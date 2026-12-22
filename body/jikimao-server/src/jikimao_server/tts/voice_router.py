"""Per-character voice selection. Only the selected engine receives text."""
import asyncio
from contextlib import nullcontext
from dataclasses import dataclass
import hashlib
from io import BytesIO
import os
from pathlib import Path
from typing import Literal
from urllib.parse import quote
from uuid import uuid4
import wave
import weakref

import httpx
from fastapi import APIRouter, HTTPException, Response
from loguru import logger
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, model_validator

from ..conversation_language import read_language
from ..memory_scope import DEFAULT_ROLE, atomic_write, bind_role, current_role, memory_dir
from .japanese_bank import SAMPLES as JA_SAMPLES
from .tts_interface import TTSInterface
from .voicevox_tts import TTSEngine as Voicevox
from . import (
    aivis_runtime, bii_prosody, bundled_speech, edge_tts, hybrid_tts, japanese_pack, kokoro_en,
    local_sovits, pocket_en, qwen_design, windows_voice,
)

Provider = Literal["voicevox", "aivis", "windows", "local", "edge", "hybrid", "sovits",
                   "japanese", "kokoro", "pocket", "qwen_design", "bundled"]
_ENGLISH = {"kokoro": kokoro_en, "pocket": pocket_en, "qwen_design": qwen_design}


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
        if self.provider == "bundled":
            item = bundled_speech.VOICES.get(self.voice)
            if not item or self.language != item[0] or self.model:
                raise ValueError("Unknown built-in voice")
        elif self.provider in _ENGLISH:
            if self.language != "en" or self.voice not in _ENGLISH[self.provider].VOICES or self.model:
                raise ValueError("Unknown English voice")
        elif self.provider == "japanese":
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


class _MutedVoice(BaseModel):
    """Internal disk format only. A muted choice never constructs an engine."""
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)
    enabled: Literal[False]
    choice: VoiceChoice


_SAVED_VOICE = TypeAdapter(VoiceChoice | _MutedVoice)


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
        self.role_id = current_role()
        self.path = memory_dir() / "voice.local.json"
        self.defaults = {key: getattr(original, key) for key in (
            "base_url", "pitch_scale", "intonation_scale", "volume_scale",
            "pre_phoneme_length", "post_phoneme_length", "timeout")}
        self.default = VoiceChoice(provider="voicevox", voice=str(original.speaker),
                                   language="ja", speed=min(1.4, max(0.7, original.speed_scale)))
        portable = os.getenv("JIKIMAO_PORTABLE") == "1"
        self._active = ActiveVoice(self.default, _CaptionsOnly() if portable else original)
        self.muted = False
        self.builtin_default = False
        self._lock = asyncio.Lock()
        try:
            saved = _SAVED_VOICE.validate_json(self.path.read_bytes())
            if isinstance(saved, _MutedVoice):
                self._active = ActiveVoice(saved.choice, _CaptionsOnly())
                self.muted = True
            else:
                # Existing files, including a saved default, are explicit opt-ins.
                self._active = ActiveVoice(saved, original) if saved == self.default else self.build(saved)
        except FileNotFoundError:
            # New Windows installs speak locally without credentials or a TTS server.
            # Never overwrite an explicit selection, including a saved mute.
            if portable and bundled_speech.catalog():
                self.builtin_default = True
                self.follow_language(read_language().language)
        except (OSError, ValueError):
            logger.warning("Ignoring invalid local voice settings")

    def automatic_choice(self, language):
        if not language or os.getenv("JIKIMAO_PORTABLE") != "1":
            return None
        voice = bundled_speech.default_for(language, self.role_id)
        if voice is None:
            return None
        spoken = bundled_speech.VOICES[voice][0]
        speed = 1.05 if self.role_id == DEFAULT_ROLE and spoken == "ja" else 1.0
        return VoiceChoice(provider="bundled", voice=voice, language=spoken, speed=speed)

    def follow_language(self, language):
        if not self.builtin_default:
            return
        choice = self.automatic_choice(language)
        if choice is None:
            # No matching local voice. Do not send speech to a remote fallback.
            self._active = ActiveVoice(self.default, _CaptionsOnly())
        elif choice != self._active.choice or not self._active.enabled:
            self._active = self.build(choice)

    async def automatic(self, *, check_role, commit_lock):
        async with self._lock, commit_lock:
            check_role()
            with bind_role(self.role_id):
                language = (await asyncio.to_thread(read_language)).language
            choice = self.automatic_choice(language)
            if choice is None:
                raise HTTPException(412, _voice_failure("bundled"))
            active = self.build(choice)
            check_role()
            # A missing per-role override means "follow language" at startup.
            # Only drop it once a matching local voice is ready.
            await asyncio.to_thread(self.path.unlink, missing_ok=True)
            self._active = active
            self.muted = False
            self.builtin_default = True
            return choice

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
        if choice.provider == "bundled":
            engine = bundled_speech.TTSEngine(choice.voice, choice.speed)
        elif choice.provider in _ENGLISH:
            engine = _ENGLISH[choice.provider].TTSEngine(choice.voice, choice.speed)
        elif choice.provider == "japanese":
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
        if provider == "bundled":
            return bundled_speech.catalog()
        if provider in _ENGLISH:
            return [item for item in _ENGLISH[provider].catalog() if item["installed"]]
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
        if choice.provider in _ENGLISH:
            greeting = _ENGLISH[choice.provider].SAMPLES[line]
        if choice.provider == "bundled" and choice.voice == "qwen_brat" and preview:
            greeting = qwen_design.SAMPLES[line]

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

    async def apply(self, choice, *, check_role=None, commit_lock=None):
        async with self._lock:
            active, _ = await self.sample(choice)
            # Never block role switching during synthesis. Serialize only the
            # final identity check and commit with the studio's activation.
            async with commit_lock if commit_lock is not None else nullcontext():
                if check_role:
                    check_role()
                await asyncio.to_thread(atomic_write, self.path, choice.model_dump_json(indent=2))
                self._active = active
                self.muted = False
                self.builtin_default = False
            return choice

    async def captions_only(self, expected, *, check_role, commit_lock):
        async with self._lock, commit_lock:
            check_role()
            # Another panel may have changed the selection while we waited.
            choice = self._active.choice
            if choice != expected or (not self._active.enabled and not self.muted):
                # 409 is reserved for a different active character in the UI.
                raise HTTPException(412, "声线已在别处修改，请重新读取。")
            if not self.muted:
                saved = _MutedVoice(enabled=False, choice=choice)
                await asyncio.to_thread(atomic_write, self.path, saved.model_dump_json(indent=2))
                self._active = ActiveVoice(choice, _CaptionsOnly())
                self.muted = True
                self.builtin_default = False
            return choice


def _voice_failure(provider):
    # Never forward the exception. HTTP errors may include text or request URLs.
    return {
        "bundled": "内置声线暂时无法朗读。请重试，或重新安装完整的 Windows 版。",
        "kokoro": "请检查本机 Kokoro 英语声库和离线运行环境。首次合成需要加载模型。",
        "pocket": "请检查本机 Pocket TTS 英语声库和离线运行环境。首次合成需要加载模型。",
        "qwen_design": "请检查本机 Qwen3-TTS 离线环境和可用显存，首次加载需要稍等。",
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

    def role():
        return getattr(getattr(context, "character_config", None), "conf_uid", None)

    def check(engine, expected, *, reading=False, writing=False, committing=False):
        studio = getattr(context, "studio", None)
        uid = role()
        if (context.tts_engine is not engine or (expected is not None and expected != uid)
                or (studio is not None and (studio.active != uid or engine.role_id != uid or (writing and not expected)
                                            or (not committing and studio.lock.locked())))):
            # GET 409 is reserved for older clients' legacy settings fallback.
            raise HTTPException(503 if reading and expected is None else 409, "当前角色已切换，请重新选择声线。")
        return uid

    def stamp(response, uid):
        if uid:
            # A role ID may contain spaces or Unicode. HTTP headers must be ASCII.
            response.headers["X-Jikimao-Role-Id"] = quote(uid, safe="")
            response.headers["Access-Control-Expose-Headers"] = "X-Jikimao-Role-Id"
        response.headers["Cache-Control"] = "no-store"

    def current():
        engine = getattr(context, "tts_engine", None)
        if not isinstance(engine, VoiceRouter):
            # A legacy 409 makes older settings panels probe /voice-speakers.
            if os.getenv("JIKIMAO_PORTABLE") == "1":
                raise HTTPException(503, "语音设置尚未就绪，请稍后重试。")
            raise HTTPException(409, "当前引擎由角色配置管理")
        return engine

    @router.get("")
    async def read(role_id: str | None = None):
        engine = current()
        uid = check(engine, role_id, reading=True)
        profiles = await asyncio.to_thread(aivis_runtime.personal_voices)
        japanese = await asyncio.to_thread(japanese_pack.catalog)
        # Only recommend languages from this role. Reading the preference does
        # not create a file, start an engine or change the saved voice.
        reply_language = None
        if uid and getattr(context, "studio", None) is not None:
            with bind_role(uid):
                reply_language = (await asyncio.to_thread(read_language)).language
        if uid != check(engine, role_id, reading=True):
            raise HTTPException(503 if role_id is None else 409, "当前角色已切换，请重新选择声线。")
        snapshot = engine.snapshot()
        return {"role_id": uid, "current": snapshot.choice, "default": engine.default, "enabled": snapshot.enabled,
                "muted": engine.muted if uid and getattr(context, "studio", None) is not None else None,
                "reply_language": reply_language,
                "bundled": bundled_speech.catalog(), "builtin_default": engine.builtin_default,
                "automatic_voice": engine.automatic_choice(reply_language),
                "sovits_voices": local_sovits.catalog(),
                "japanese_voices": japanese, "kokoro_voices": kokoro_en.catalog(),
                "pocket_voices": pocket_en.catalog(),
                "qwen_voices": qwen_design.catalog(),
                "online_providers": ["edge", "hybrid"], "personal_voices": [p.menu() for p in profiles]}

    @router.get("/catalog")
    async def catalog(provider: Provider, response: Response, role_id: str | None = None):
        try:
            engine = current()
            uid = check(engine, role_id)
            choices = await engine.catalog(provider)
            check(engine, uid)
            stamp(response, uid)
            return choices
        except HTTPException:
            raise
        except Exception:
            raise HTTPException(503, _voice_failure(provider)) from None

    @router.post("/preview")
    async def preview(choice: VoiceChoice, line: Literal["a", "b"] = "a", role_id: str | None = None):
        try:
            engine = current()
            uid = check(engine, role_id, writing=True)
            _, wav = await engine.sample(choice, preview=True, line=line)
            check(engine, uid)
            response = Response(wav, media_type="audio/wav")
            stamp(response, uid)
            return response
        except HTTPException:
            raise
        except Exception:
            raise HTTPException(503, _voice_failure(choice.provider)) from None

    @router.post("/captions")
    async def captions(choice: VoiceChoice, response: Response, role_id: str | None = None):
        engine = current()
        uid = check(engine, role_id, writing=True)
        studio = getattr(context, "studio", None)
        if not uid or studio is None or not role_id:
            raise HTTPException(409, "请选择角色后再试。")
        try:
            saved = await engine.captions_only(
                choice, commit_lock=studio.lock, check_role=lambda: check(engine, uid, committing=True)
            )
            stamp(response, uid)
            return {"enabled": False, "muted": True, "current": saved}
        except HTTPException:
            raise
        except Exception:
            raise HTTPException(503, "未能保存字幕设置。") from None

    @router.post("/automatic")
    async def automatic(response: Response, role_id: str | None = None):
        engine = current()
        uid = check(engine, role_id, writing=True)
        studio = getattr(context, "studio", None)
        if not uid or studio is None or not role_id:
            raise HTTPException(409, "请选择角色后再试。")
        try:
            selected = await engine.automatic(
                commit_lock=studio.lock, check_role=lambda: check(engine, uid, committing=True)
            )
            stamp(response, uid)
            return {"enabled": True, "muted": False, "builtin_default": True, "current": selected}
        except HTTPException:
            raise
        except Exception:
            raise HTTPException(503, _voice_failure("bundled")) from None

    @router.post("")
    async def apply(choice: VoiceChoice, response: Response, role_id: str | None = None):
        try:
            engine = current()
            uid = check(engine, role_id, writing=True)
            lock = getattr(getattr(context, "studio", None), "lock", None)
            saved = await engine.apply(choice, commit_lock=lock, check_role=lambda: check(engine, uid, committing=True))
            stamp(response, uid)
            return saved
        except HTTPException:
            raise
        except Exception:
            raise HTTPException(503, "未更改声线。" + _voice_failure(choice.provider)) from None

    return router
