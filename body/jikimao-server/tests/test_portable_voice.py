"""Portable installs without the installer voice files. Fixture catalogs and audio only."""
import asyncio
from contextlib import ExitStack
from io import BytesIO
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import threading
from types import SimpleNamespace as NS
import unittest
from unittest.mock import AsyncMock, Mock, patch
import wave

from fastapi import FastAPI
import httpx

from jikimao_server import jikimao_tap as tap, jikimao_tts_prefetch as speech
from jikimao_server.agent.output_types import DisplayText
from jikimao_server.conversations.tts_manager import TTSTaskManager
from jikimao_server.memory_scope import bind_role
from jikimao_server.tts import voice_router as voices, voicevox_tts
from jikimao_server.tts.tts_factory import TTSFactory


def sample():
    output = BytesIO()
    with wave.open(output, "wb") as wav:
        wav.setparams((1, 2, 24000, 0, "NONE", ""))
        wav.writeframes(b"\x02\x00" * 80)
    return output.getvalue()


class PortableVoice(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(TemporaryDirectory()))
        stack.enter_context(patch.dict(os.environ, {
            "JIKIMAO_PORTABLE": "1", "JIKIMAO_MEMORY_DIR": str(self.root / "memory"),
            "JIKIMAO_HISTORY_DIR": str(self.root / "history"), "JIKIMAO_AIVIS_HOME": "",
        }))
        self.thread = Mock()
        stack.enter_context(patch.object(voicevox_tts, "threading", NS(
            Event=threading.Event, Lock=threading.Lock, Thread=self.thread,
        )))
        self.pool = stack.enter_context(patch.object(voices.Voicevox, "_pool", side_effect=AssertionError))
        self.net = Mock(side_effect=AssertionError("Unexpected speech connection"))
        stack.enter_context(patch.object(voices, "httpx", NS(Client=self.net, AsyncClient=self.net)))
        # Simulate a checkout without installer assets, even on a machine with the pack.
        stack.enter_context(patch.object(voices.bundled_speech, "_installed", return_value=()))
        for module, attr in ((voices.aivis_runtime, "personal_voices"), (voices.local_sovits, "catalog"),
                             (voices.japanese_pack, "catalog"), (voices.kokoro_en, "catalog"),
                             (voices.pocket_en, "catalog"), (voices.qwen_design, "catalog")):
            stack.enter_context(patch.object(module, attr, return_value=[]))
        stack.enter_context(patch.object(voices.windows_voice, "_CACHE_DIR", self.root / "audio"))
        self.windows = stack.enter_context(patch.object(voices.windows_voice, "_in_com", return_value=b"\x02\x00" * 80))
        self.list_windows = stack.enter_context(patch.object(voices.windows_voice, "list_voices", return_value=[
            {"language": "zh", "id": "local-zh", "label": "Test Chinese"},
        ]))
        # Python 3.10 creates the async test task before synchronous setUp.
        # Use its default role in both contexts, then bind a second role in-test.
        self.context = NS(tts_engine=self.router())
        self.app = FastAPI()
        self.app.include_router(voices.voice_routes(self.context))

    def router(self):
        raw = TTSFactory.get_tts_engine("voicevox_tts", speaker=58, speed_scale=1.03)
        self.addCleanup(raw.close)
        return voices.VoiceRouter(raw)

    def client(self):
        return httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://fixture")

    def render(self, text, stem):
        path = self.root / (stem + ".wav")
        path.write_bytes(sample())
        return str(path)

    def no_connections(self):
        self.pool.assert_not_called()
        self.net.assert_not_called()
        self.thread.assert_not_called()

    async def test_cold_start_and_settings_read_use_no_implicit_provider(self):
        router = self.context.tts_engine
        self.assertFalse(router.snapshot().enabled)
        self.assertIsNone(await router.async_generate_audio("hello"))
        self.assertIsNone(router.snapshot().engine.generate_audio("hello"))
        self.assertFalse(router.path.exists())
        async with self.client() as client:
            payload = (await client.get("/voice")).json()
            self.assertFalse(payload["enabled"])
            self.assertEqual(payload["current"], payload["default"])
            self.assertEqual(payload["default"]["voice"], "58")
            self.context.tts_engine = None
            self.assertEqual((await client.get("/voice")).status_code, 503)
        self.list_windows.assert_not_called()
        self.windows.assert_not_called()
        self.no_connections()

    async def test_turn_does_not_queue_speculative_speech_or_block_silent_captions(self):
        router = self.context.tts_engine
        manager, sent = TTSTaskManager(), []

        async def send(raw):
            sent.append(json.loads(raw))

        with patch.object(asyncio, "to_thread", new=AsyncMock(side_effect=AssertionError)) as worker:
            with manager.turn(router):
                speech.start("おはよう")
                self.assertFalse(manager._turn.pending)
                for line in ("おはよう\n早安", "元気？\n你好呀"):
                    await manager.speak(speech.spoken_line(line), DisplayText(line), None, None, router, send)
                await asyncio.wait_for(manager.drain(), 1)
            worker.assert_not_awaited()
        self.assertEqual(len(sent), 2)
        self.assertTrue(all(row["audio"] is None and row["volumes"] == [] for row in sent))
        self.assertIn("早安", sent[0]["display_text"]["text"])
        self.assertIn("元気", sent[1]["display_text"]["text"])
        self.no_connections()

    async def test_taps_cannot_play_a_default_voice_cache(self):
        router = self.context.tts_engine
        saved = router.build(router.default).engine
        self.assertNotEqual(tap.voice_sig(router), tap.voice_sig(saved))
        ctx = NS(tts_engine=router, character_config=NS(
            conf_uid="portable_test", character_name="Cat", persona_prompt="", avatar=""),
            agent_engine=NS(_memory=[]))
        sent = []

        async def send(raw):
            sent.append(json.loads(raw))

        with patch.multiple(tap, CACHE_DIR=self.root, QUEUE_FILE=self.root / "queue.json", PRESET="local",
                            _state=None, _warm=set(), _synth_locks={}, _last_pick={}, _memo={}, _failures={},
                            _ask_brain=Mock(side_effect=AssertionError), load_lines=Mock(return_value=tap.DEFAULT_LINES)):
            for lines in tap.DEFAULT_LINES.values():
                for ja, _, _ in lines:
                    tap._cache_path(saved, ja).write_bytes(sample())
            await tap.warm_up(ctx, delay=0)
            await tap.react(ctx, send, "head", 1)
            tap._ask_brain.assert_not_called()
        payload = next(row for row in sent if row["type"] == "audio")
        self.assertIsNone(payload["audio"])
        self.assertTrue(payload["display_text"]["text"])
        self.no_connections()

    async def test_explicit_default_preview_is_ephemeral_and_apply_survives_restart(self):
        router = self.context.tts_engine
        draft = router.default
        before = router.snapshot()
        voices_list = [{"id": "58", "label": "猫使ビィ · ノーマル", "language": "ja"}]
        with patch.object(router, "catalog", new=AsyncMock(return_value=voices_list)), \
             patch.object(voices.Voicevox, "generate_audio", side_effect=self.render) as synth:
            async with self.client() as client:
                preview = await client.post("/voice/preview", json=draft.model_dump())
                self.assertEqual(preview.content, sample())
                self.assertFalse((await client.get("/voice")).json()["enabled"])
                self.assertFalse(router.path.exists())
                with speech.SpeechTurn(router).bind() as old_turn:
                    response = await client.post("/voice", json=draft.model_dump())
                    self.assertEqual(response.json(), draft.model_dump())
                    self.assertTrue((await client.get("/voice")).json()["enabled"])
                    self.assertIs(old_turn.engine, before)
                    self.assertIsNone(await old_turn.synthesize("still silent"))
                self.assertEqual(synth.call_count, 2)
        restart = self.router()
        self.assertTrue(restart.snapshot().enabled)
        self.assertIsInstance(restart.snapshot().engine, voices.Voicevox)
        self.assertEqual(restart.snapshot().choice, draft)
        self.assertEqual(tap.voice_sig(restart), tap.voice_sig(router))
        self.assertFalse(list(self.root.glob("*.wav")))
        self.no_connections()

    async def test_windows_only_uses_the_selected_language_and_is_role_local(self):
        router = self.context.tts_engine
        win = voices.VoiceChoice(provider="windows", language="zh", voice="local-zh")
        self.assertEqual(await router.apply(win), win)
        self.assertEqual(self.windows.call_count, 1)
        restart = self.router()
        self.assertEqual(restart.path, router.path)
        self.assertTrue(restart.snapshot().enabled)
        self.assertEqual(restart.snapshot().choice, win)
        with speech.SpeechTurn(restart).bind():
            self.assertEqual(speech.spoken_line("はい\n好的"), "好的")
        with bind_role("separate_role"):
            other = self.router()
            self.assertFalse(other.snapshot().enabled)
            self.assertFalse(other.path.exists())
        self.assertFalse(list((self.root / "audio").glob("*.wav")))
        self.no_connections()

    async def test_alternative_provider_does_not_wake_voicevox(self):
        router = self.context.tts_engine
        choice = voices.VoiceChoice(provider="edge", voice="ja-JP-NanamiNeural", language="ja")
        with patch.object(voices.edge_tts.TTSEngine, "generate_audio", side_effect=self.render):
            await router.apply(choice)
        self.assertEqual(self.router().snapshot().choice, choice)
        self.no_connections()

    async def test_failed_validation_write_or_invalid_config_stays_silent(self):
        router = self.context.tts_engine
        choice = voices.VoiceChoice(provider="windows", language="zh", voice="local-zh")
        bad = choice.model_copy(update={"voice": "other"})
        async with self.client() as client:
            failure = await client.post("/voice", json=bad.model_dump())
            self.assertEqual(failure.status_code, 503)
            with patch.object(voices, "atomic_write", side_effect=PermissionError):
                denied = await client.post("/voice", json=choice.model_dump())
                self.assertEqual(denied.status_code, 503)
            self.assertFalse((await client.get("/voice")).json()["enabled"])
        self.assertFalse(router.path.exists())
        router.path.parent.mkdir(parents=True, exist_ok=True)
        router.path.write_text("{broken", encoding="utf-8")
        self.assertFalse(self.router().snapshot().enabled)
        await router.apply(choice)
        with self.assertRaises(ValueError):
            await router.apply(bad)
        self.assertEqual(self.router().snapshot().choice, choice)
        self.no_connections()

    def test_nonportable_default_unchanged_and_check_never_warms(self):
        with patch.dict(os.environ, JIKIMAO_PORTABLE="0"), patch.object(sys, "argv", ["fixture", "--check"]):
            self.assertTrue(self.router().snapshot().enabled)
            self.no_connections()
        with patch.dict(os.environ, JIKIMAO_PORTABLE="0"), patch.object(sys, "argv", ["fixture"]):
            self.assertTrue(self.router().snapshot().enabled)
            self.thread.assert_called_once()
            self.thread.return_value.start.assert_called_once()
        self.pool.assert_not_called()
        self.net.assert_not_called()
