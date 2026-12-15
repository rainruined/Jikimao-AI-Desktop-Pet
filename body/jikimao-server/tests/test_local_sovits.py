"""Tests use a temporary voice installation and synthetic PCM only."""
from contextlib import ExitStack
import json
import os
from pathlib import Path
import tempfile
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch
import wave

from pydantic import ValidationError

from jikimao_server.tts import local_sovits as local
from jikimao_server.tts.voice_router import VoiceChoice, VoiceRouter, Voicevox


class LocalPresetsTests(IsolatedAsyncioTestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        stack.enter_context(patch.dict(os.environ, {
            "JIKIMAO_MEMORY_DIR": folder.name, "JIKIMAO_SOVITS_HOME": folder.name,
        }))
        self.router = VoiceRouter(Voicevox(speaker=58, warmup=False))
        self.engine = stack.enter_context(patch.object(local._worker, "render"))
        stack.enter_context(patch.object(local.TTSEngine, "generate_cache_file_name",
                          side_effect=lambda name, ext: str(self.root / f"{name}.{ext}")))

    def install(self):
        for f in ("run_inference.py", "python", "gpt", "sovits", "prompt"):
            (self.root / f).touch()
        with wave.open(str(self.root / "hello.wav"), "wb") as out:
            out.setparams((1, 2, 32000, 0, "NONE", "not compressed"))
            out.writeframes(b"\x01\x00" * 3200)
        voice = dict(gpt="gpt", sovits="sovits", prompt="prompt", preview="hello.wav")
        config = dict(python="python", engine=".", voices=dict(tyc=voice, fushun=voice))
        (self.root / "engine.local.json").write_text(json.dumps(config), encoding="utf-8")
        return (self.root / "hello.wav").read_bytes()

    async def test_missing_install_and_language_mismatch(self):
        self.assertFalse(any(item["installed"] for item in local.catalog()))
        self.assertEqual(await self.router.catalog("sovits"), [])
        for key, lang in (("tyc", "zh"), ("fushun", "ja"), ("unknown", "ja"), ("tyc", "auto")):
            with self.assertRaises(ValidationError):
                VoiceChoice(provider="sovits", language=lang, voice=key)
        with self.assertRaises(ValueError):
            await self.router.apply(VoiceChoice(provider="sovits", language="ja", voice="tyc"))
        self.engine.assert_not_called()
        self.assertFalse(self.router.path.exists())

    async def test_cached_auditions_do_not_change_active_voice(self):
        data = self.install()
        active = self.router.snapshot()
        for key, lang in (("tyc", "ja"), ("fushun", "zh")):
            choice = VoiceChoice(provider="sovits", language=lang, voice=key)
            _, wav = await self.router.sample(choice, preview=True)
            self.assertEqual(wav, data)
            self.assertIs(active, self.router.snapshot())
        self.engine.assert_not_called()
        self.assertFalse(self.router.path.exists())

    async def test_apply_requires_live_wav_and_keeps_previous_on_error(self):
        self.engine.return_value = self.install()
        first = VoiceChoice(provider="sovits", language="ja", voice="tyc", speed=1.1)
        await self.router.apply(first)
        self.assertEqual(self.engine.call_args.args[0], "tyc")
        self.assertEqual(self.engine.call_args.args[2], 1.1)
        old = self.router.snapshot()
        self.engine.side_effect = RuntimeError("offline failure")
        with self.assertRaises(RuntimeError):
            await self.router.apply(VoiceChoice(provider="sovits", language="zh", voice="fushun"))
        self.assertIs(old, self.router.snapshot())
        self.assertEqual(self.engine.call_args.args[0], "fushun")
        self.assertEqual(self.router.path.read_text(encoding="utf-8"), first.model_dump_json(indent=2))
