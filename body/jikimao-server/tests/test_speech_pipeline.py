"""Exercise delivery and hot switching without speakers, the network, or personal data."""
import asyncio
from contextlib import ExitStack
from io import BytesIO
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch
import wave

import httpx
from pydantic import ValidationError

from jikimao_server import jikimao_tts_prefetch as speech
from jikimao_server.agent.output_types import DisplayText
from jikimao_server.conversation_language import ConversationLanguage, save_language
from jikimao_server.conversations import tts_manager as manager
from jikimao_server.conversations.conversation_utils import finalize_conversation_turn
from jikimao_server.message_handler import message_handler
from jikimao_server.tts.voice_router import VoiceRouter, VoiceChoice, Voicevox, LocalSpeech, windows_voice


def wav():
    out = BytesIO()
    with wave.open(out, "wb") as w:
        w.setparams((1, 2, 16000, 0, "NONE", ""))
        w.writeframes(b"\x10\x00" * 160)
    return out.getvalue()


class PipelineTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.root = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.stack.enter_context(patch.dict(os.environ, {"JIKIMAO_MEMORY_DIR":str(self.root)}))
        self.stack.enter_context(patch.object(manager, "prepare_audio_payload",
            side_effect=lambda audio_path, display_text, **kw: dict(type="audio", audio=audio_path, text=display_text.text)))
        self.engine = SimpleNamespace(language="ja", async_generate_audio=AsyncMock(return_value="ok"), remove_file=Mock())
        self.sent = []
        self.speaker = manager.TTSTaskManager()

    async def send(self, raw):
        data = json.loads(raw)
        self.sent.append(data)
        if data["type"] == "backend-synth-complete":
            message_handler.handle_message("test-client", {"type":"frontend-playback-complete"})

    async def queue(self, text):
        await self.speaker.speak(text, DisplayText(text or "image"), None, None, self.engine, self.send)

    async def test_slow_first_sentence_keeps_order_and_completion_is_sent_once(self):
        started = asyncio.Event()
        let_first_finish = asyncio.Event()
        async def synth(text, file_name_no_ext):
            if text == "one":
                await let_first_finish.wait()
            else:
                started.set()
            return text + ".wav"
        self.engine.async_generate_audio.side_effect = synth
        with self.speaker.turn(self.engine):
            speech.start("one")
            await self.queue("one")
            await self.queue("")
            await self.queue("two")
            await asyncio.wait_for(started.wait(), 1)
            self.assertFalse(self.sent)
            let_first_finish.set()
            await asyncio.wait_for(finalize_conversation_turn(self.speaker, self.send, "test-client"), 1)
        self.assertEqual([x["type"] for x in self.sent],
                         ["audio","audio","audio","backend-synth-complete","force-new-message","control"])
        self.assertEqual([x["audio"] for x in self.sent[:3]], ["one.wav",None,"two.wav"])
        self.assertEqual(self.engine.async_generate_audio.await_count, 2)
        self.assertEqual(self.engine.remove_file.call_count, 2)

    async def test_silent_only_is_sent_before_completion(self):
        with self.speaker.turn(self.engine):
            await self.queue("")
            await asyncio.wait_for(finalize_conversation_turn(self.speaker, self.send, "test-client"), 1)
        self.assertEqual(self.sent[0]["text"], "image")
        self.engine.async_generate_audio.assert_not_awaited()

    async def test_broken_sentence_falls_back_to_its_own_subtitle(self):
        self.engine.async_generate_audio.side_effect = [ValueError(), "ok"]
        with self.speaker.turn(self.engine):
            await self.queue("bad")
            await self.queue("good")
            await self.speaker.drain()
        self.assertEqual([r["audio"] for r in self.sent], [None,"ok"])

    async def test_identical_words_are_not_shared_between_turns(self):
        other = SimpleNamespace(language="ja", async_generate_audio=AsyncMock(return_value="other"), remove_file=Mock())
        with self.speaker.turn(self.engine):
            speech.start("same")
            with speech.SpeechTurn(other).bind() as inner:
                speech.start("same")
                self.assertEqual(await inner.synthesize("same"), "other")
            await self.queue("same")
            await self.speaker.drain()
        self.assertEqual(self.sent[0]["audio"], "ok")
        self.engine.async_generate_audio.assert_awaited_once()

    async def test_cancelled_speech_does_not_leak_file_or_send(self):
        started = asyncio.Event()
        finish = asyncio.Event()
        removed = asyncio.Event()
        async def synth(**kwargs):
            started.set()
            await finish.wait()
            return "old"
        self.engine.async_generate_audio.side_effect = synth
        self.engine.remove_file.side_effect = lambda _: removed.set()
        with self.speaker.turn(self.engine):
            await self.queue("old")
            await asyncio.wait_for(started.wait(),1)
        finish.set()
        await asyncio.wait_for(removed.wait(),1)
        self.assertFalse(self.sent)
        self.engine.remove_file.assert_called_once_with("old")

    async def test_preview_does_not_change_voice_apply_persists_and_respects_turn_snapshot(self):
        router = VoiceRouter(Voicevox(warmup=False))
        choice = VoiceChoice(provider="windows", language="zh", voice="demo")
        self.stack.enter_context(patch.object(windows_voice,"list_voices",return_value=[
            {"id":"demo","language":"zh","label":"Demo"}]))
        self.stack.enter_context(patch.object(windows_voice,"_CACHE_DIR",self.root))
        self.stack.enter_context(patch.object(windows_voice,"_in_com",return_value=b"\x12\x00"*800))
        before = router.snapshot()
        _, data = await router.sample(choice)
        self.assertEqual(data[:4], b"RIFF")
        self.assertIs(router.snapshot(), before)
        self.assertFalse(router.path.exists())
        with self.speaker.turn(router):
            await router.apply(choice)
            self.assertEqual(speech.spoken_line("日\n中"), "日")
        with self.speaker.turn(router):
            self.assertEqual(speech.spoken_line("日\n中"), "中")
            speech.start("ignored")
            self.assertFalse(self.speaker._turn.pending)
        self.assertEqual(VoiceRouter(Voicevox(warmup=False)).snapshot().choice,choice)
        with self.assertRaises(ValueError):
            await router.apply(VoiceChoice(provider="windows",voice="other",language="zh"))
        self.assertEqual(router.snapshot().choice,choice)
        self.assertFalse(list(self.root.glob("*.wav")))

    async def test_selected_language_reaches_only_the_compatible_voice_and_never_prefetches(self):
        for language, line in [("en", "Let's go!"), ("ko", "같이 가자!"), ("zh", "出发！"), ("ja", "行こう！")]:
            save_language(ConversationLanguage(language=language))
            for voice in ("ja", "zh", "en", "ko", "multi", "captions"):
                self.engine.language = voice
                self.engine.async_generate_audio.reset_mock()
                with self.speaker.turn(self.engine):
                    speech.start("はい")
                    self.assertFalse(self.speaker._turn.pending)
                    await self.speaker.speak(speech.spoken_line(line), DisplayText(line), None, None, self.engine, self.send)
                    await self.speaker.drain()
                self.assertEqual(self.sent[-1]["text"], line)
                if voice in (language, "multi"):
                    self.engine.async_generate_audio.assert_awaited_once()
                    self.assertEqual(self.engine.async_generate_audio.await_args.kwargs["text"], line)
                else:
                    self.engine.async_generate_audio.assert_not_awaited()
                    self.assertIsNone(self.sent[-1]["audio"])

    async def test_turn_language_pinned_and_english_voice_silent_for_bilingual_rows(self):
        self.engine.language = "en"
        save_language(ConversationLanguage(language="en"))
        with self.speaker.turn(self.engine):
            save_language(ConversationLanguage(language="default"))
            self.assertEqual(speech.spoken_line("Hello!"), "Hello!")
            self.assertEqual(speech.spoken_line("はい\n好的"), "")
        for voice in ("en", "ko"):
            self.engine.language = voice
            with self.speaker.turn(self.engine):
                self.assertEqual(speech.spoken_line("はい\n好的"), "")
                self.assertEqual(speech.spoken_pair(voice, "はい", "好的"), "")

    async def test_filter_keeps_hybrid_language_boundary_even_for_single_language(self):
        from jikimao_server.agent.transformers import tts_filter

        @tts_filter()
        async def source(line):
            yield SimpleNamespace(tags=[]), DisplayText(line), None

        for language, voice, line, spoken in [
            ("ja", "auto", "東京", "東京\n"), ("zh", "both", "今天说おはよう", "\n今天说おはよう"),
            ("default", "both", "東京(quiet)\n东京", "東京\n东京"),
            ("ko", "both", "안녕!", ""), ("en", "auto", "Hello!", ""),
        ]:
            self.engine.language = voice
            save_language(ConversationLanguage(language=language))
            with self.speaker.turn(self.engine):
                output, = [item async for item in source(line)]
                self.assertEqual(output.tts_text, spoken)
                self.assertEqual(output.display_text.text, line)

    async def test_aivis_uses_its_own_port_and_rejects_non_japanese(self):
        router = VoiceRouter(Voicevox(warmup=False))
        choice = VoiceChoice(provider="aivis", language="ja",voice="889")
        engine = router.build(choice).engine
        self.assertEqual(engine.base_url,"http://127.0.0.1:10101")
        self.assertEqual(engine.speaker,889)
        with self.assertRaises(ValidationError):
            VoiceChoice(provider="aivis",language="zh",voice="1")

    async def test_local_service_only_accepts_wav_and_never_sends_model_keys(self):
        self.assertEqual(VoiceChoice(provider="voicevox", voice="58", language="ja").model, "")
        with self.assertRaises(ValidationError):
            VoiceChoice(provider="local", language="zh", voice="test-voice")
        choice = VoiceChoice(provider="local", language="zh", voice="test-voice", model="test-model")
        with self.assertRaises(ValidationError):
            VoiceChoice(**choice.model_dump(),url="https://example.invalid")
        engine = LocalSpeech(choice)
        path = self.root / "sample.wav"
        self.stack.enter_context(patch.object(engine,"generate_cache_file_name",return_value=str(path)))
        def handler(req):
            self.assertEqual(str(req.url),"http://127.0.0.1:8880/v1/audio/speech")
            self.assertNotIn("authorization",req.headers)
            body=json.loads(req.content)
            self.assertEqual(body["voice"],choice.voice)
            self.assertEqual(body["model"], "test-model")
            self.assertEqual(body["response_format"],"wav")
            return httpx.Response(200,content=wav() if body["input"]=="sample" else b"invalid")
        with httpx.Client(transport=httpx.MockTransport(handler),base_url=engine.client.base_url) as mocked:
            with patch.object(engine,"client",mocked):
                self.assertEqual(engine.generate_audio("sample"),str(path))
                self.assertEqual(path.read_bytes(),wav())
                with self.assertRaises((wave.Error,EOFError)):
                    engine.generate_audio("bad")
