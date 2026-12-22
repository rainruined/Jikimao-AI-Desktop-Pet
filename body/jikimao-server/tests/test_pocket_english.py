"""No model, external speech service or audio device required."""
from contextlib import ExitStack
from io import BytesIO
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch
import wave

import numpy as np

from jikimao_server.conversation_language import ConversationLanguage, language_turn, save_language
from jikimao_server.jikimao_tap import warm_up
from jikimao_server.jikimao_tts_prefetch import SpeechTurn, spoken_line
from jikimao_server.memory_scope import bind_role
from jikimao_server.tts import pocket_en, pocket_worker
from jikimao_server.tts.voice_router import VoiceChoice, VoiceRouter, Voicevox


class AmericanVoiceTests(IsolatedAsyncioTestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(TemporaryDirectory()))
        stack.enter_context(patch.dict(os.environ, JIKIMAO_MEMORY_DIR=str(self.root)))
        stack.enter_context(patch.object(pocket_en, "_BANK", self.root / "empty"))
        with bind_role("demo"):
            self.router = VoiceRouter(Voicevox(warmup=False))
        self.choice = VoiceChoice(provider="pocket", voice="ivy", language="en")

    async def test_catalog_is_offline_and_rejects_wrong_bank(self):
        with patch.object(pocket_en._worker, "render") as render:
            self.assertEqual(await self.router.catalog("pocket"), [])
            with self.assertRaises(ValueError):
                await self.router.apply(self.choice)
            self.assertFalse(self.router.path.exists())
            for patch_data in [dict(voice="../outside"), dict(voice="vale"), dict(provider="kokoro"),
                               dict(model="user-file"), dict(language="ko"), dict(expressive=True)]:
                with self.assertRaises(ValueError):
                    VoiceChoice.model_validate(self.choice.model_dump() | patch_data)
            render.assert_not_called()

    async def test_english_in_either_position_and_priming(self):
        context = SimpleNamespace(character_config=SimpleNamespace(conf_uid="demo"), tts_engine=self.router)
        with bind_role("demo"), patch.object(pocket_en, "installed", return_value=True), \
                patch.object(pocket_en._worker, "render") as render, \
                patch.object(pocket_en.TTSEngine, "generate_cache_file_name", return_value=str(self.root / "line.wav")):
            fake = SimpleNamespace(generate=lambda *args: SimpleNamespace(sample_rate=24000, samples=np.ones(24000)))
            render.return_value = pocket_worker.synthesize(fake, None, "hello", 1.)
            await self.router.apply(self.choice)
            for lang, line, expected in [
                ("zh-en", "晚安。\nGood night.", "Good night."),
                ("en-ko", "Good night.\n잘 자.", "Good night."),
                ("ja-zh", "おやすみ。\n晚安。", ""),
            ]:
                save_language(ConversationLanguage(language=lang))
                render.reset_mock()
                await warm_up(context, delay=0)
                with language_turn("demo"), SpeechTurn(self.router).bind():
                    self.assertEqual(spoken_line(line), expected)
                if expected:
                    render.assert_called_once_with("ivy", "Fine.", 1.0)
                else:
                    render.assert_not_called()
            selected, data = await self.router.sample(
                self.choice.model_copy(update={"voice": "blair"}), preview=True, line="b"
            )
            self.assertEqual(selected.choice.voice, "blair")
            render.assert_called_with("blair", pocket_en.SAMPLES["b"], 1.0)
            self.assertEqual(VoiceRouter(Voicevox(warmup=False)).snapshot().choice, self.choice)
            with wave.open(BytesIO(data)) as wav:
                self.assertEqual(wav.getframerate(), 24000)
            self.assertFalse((self.root / "line.wav").exists())
