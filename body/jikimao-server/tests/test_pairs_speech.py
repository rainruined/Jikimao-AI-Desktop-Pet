"""All language orders, prefetch, and touch. No network or real audio device."""
from contextlib import ExitStack
from itertools import permutations
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, Mock, patch
import wave

import numpy as np

from jikimao_server import jikimao_tap as tap
from jikimao_server import jikimao_tts_prefetch as speech
from jikimao_server import jikimao_voiceprint as voiceprint
from jikimao_server.agent.output_types import Actions, DisplayText
from jikimao_server.agent.transformers import tts_filter
from jikimao_server.conversation_language import (
    ConversationLanguage, LANG_TAGS, language_turn, save_language,
)
from jikimao_server.conversations.tts_manager import TTSTaskManager
from jikimao_server.memory_scope import bind_role, memory_dir
from jikimao_server.tts import hybrid_tts
from jikimao_server.utils.stream_audio import prepare_audio_payload


_LINES = {"en": "Morning!", "zh": "早安", "ja": "朝", "ko": "안녕"}


class PairSpeechTests(IsolatedAsyncioTestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(TemporaryDirectory()))
        stack.enter_context(patch.dict(os.environ, {"JIKIMAO_MEMORY_DIR": str(self.root)}))
        self.engine = NS(language="en", async_generate_audio=AsyncMock(return_value="wav"), remove_file=Mock())

    def choose(self, language):
        save_language(ConversationLanguage(language=language))

    def test_both_orders_of_every_language_pair_and_missing_rows(self):
        for a, b in permutations(_LINES, 2):
            answer = f"{a}-{b}"
            full = _LINES[a] + "\n" + _LINES[b]
            self.choose(answer)
            for voice in (*_LINES, "multi", "captions"):
                self.engine.language = voice
                with self.subTest(answer=answer, voice=voice), speech.SpeechTurn(self.engine).bind():
                    first = _LINES[a] if voice in (a, "multi") else ""
                    second = _LINES[b] if voice == b else ""
                    self.assertEqual(speech.spoken_line(full), first or second)
                    self.assertEqual(speech.spoken_line(_LINES[a] + "\n"), first)
                    self.assertEqual(speech.spoken_line("\n" + _LINES[b]), second)
                    self.assertEqual(speech.spoken_line(full + "\nextra"), "")
            self.assertEqual(speech.spoken_line(full), _LINES[a])

    def test_caption_order_in_sent_messages_preserves_legacy_default_and_translated_pairs(self):
        def caption(text, *, forwarded=False):
            payload = prepare_audio_payload(None, display_text=DisplayText(text), forwarded=forwarded)
            return payload["display_text"]["text"]

        self.assertEqual(caption("朝\n早安"), "早安\n朝")
        self.assertEqual(caption("朝\n早安", forwarded=True), "朝\n早安")
        for a, b in permutations(_LINES, 2):
            self.choose(a + "-" + b)
            with language_turn():
                self.choose("default")
                display = _LINES[a] + "\n" + _LINES[b]
                self.assertEqual(caption(display), display)
                self.assertEqual(caption("\n" + _LINES[b]), _LINES[b])
                self.assertEqual(caption(_LINES[a] + "\n"), _LINES[a])

    async def test_prefetch_normalization_matches_final_speech_and_never_uses_wrong_row(self):
        @tts_filter()
        async def source(primary, translation):
            yield {"type": speech.JKM_PREFETCH, "text": primary, "expression": 4}
            yield NS(tags=[]), DisplayText(primary + "\n" + translation), Actions(expressions=[4])

        for pair, voice, spoken, prefetch in [
            ("en-zh", "en", "Morning!", True),
            ("zh-en", "en", "Morning!", False),
            ("ja-ko", "multi", "朝", True),
            ("ko-en", "ja", "", False),
            ("en-ja", "captions", "", False),
            ("ko-zh", "both", "\n早安", False),
            ("ko-en", "auto", "", False),
            ("zh-ja", "auto", "\n早安", True),
            ("zh-ja", "both", "朝\n早安", False),
            ("ja-en", "both", "朝\n", True),
        ]:
            self.choose(pair)
            self.engine.language = voice
            self.engine.async_generate_audio.reset_mock()
            a, b = pair.split("-")
            with self.subTest(pair=pair, voice=voice), speech.SpeechTurn(self.engine).bind() as turn:
                self.choose("default")  # Only future turns change.
                output, = [item async for item in source(_LINES[a] + "(aside)", _LINES[b])]
                self.assertEqual(output.tts_text, spoken)
                self.assertEqual(output.display_text.text, _LINES[a] + "(aside)\n" + _LINES[b])
                self.assertEqual(bool(turn.pending), prefetch)
                if spoken:
                    await turn.synthesize(spoken, 4)
                    self.assertFalse(turn.pending)
                    self.engine.async_generate_audio.assert_awaited_once()
                    self.assertEqual(self.engine.async_generate_audio.await_args.kwargs["text"], spoken)
                else:
                    self.engine.async_generate_audio.assert_not_awaited()

    async def test_hybrid_always_sends_only_chinese_to_remote_voice_and_obeys_caption_order(self):
        local = NS(base_url="local", speaker=0, generate_audio=Mock(return_value="wav"), remove_file=Mock())
        engine = hybrid_tts.TTSEngine(japanese=local, language="both")
        cache_paths = []
        for pair, first, last in (("zh-ja", 2, 1), ("ja-zh", 1, 2)):
            self.choose(pair)
            with (language_turn(), speech.SpeechTurn(engine).bind(),
                  patch.object(engine.chinese, "render", return_value=np.array([2])) as remote,
                  patch.object(hybrid_tts, "pcm", return_value=np.array([1])),
                  patch.object(hybrid_tts, "write_wav", side_effect=lambda _, pcm: pcm)):
                self.choose("default")
                display = "\n".join(_LINES[code] for code in pair.split("-"))
                line = speech.spoken_line(display)
                cache_paths.append(tap._cache_path(engine, line))
                samples = await engine.async_generate_audio(line)
                remote.assert_called_once_with("早安")
                local.generate_audio.assert_called_with("朝")
                self.assertEqual((samples[0], samples[-1]), (first, last))
        self.assertNotEqual(*cache_paths)

    async def test_echo_detector_receives_the_spoken_line_only_and_skips_caption_fallback(self):
        path = self.root / "voice.wav"
        with wave.open(str(path), "wb") as wav:
            wav.setparams((1, 2, 24000, 0, "NONE", ""))
            wav.writeframes(b"\0\x01" * 2400)
        self.engine.language = "ko"
        self.engine.async_generate_audio.side_effect = [str(path), None]
        manager = TTSTaskManager()
        send = AsyncMock()
        display = DisplayText("Welcome back!\n어서 와!")
        self.choose("en-ko")
        state = {**voiceprint._pet_state, "texts": [], "play_until": 0}
        with (language_turn(), manager.turn(self.engine), patch.object(voiceprint, "_pet_state", state),
              patch("jikimao_server.utils.stream_audio.jikimao_desktop_audio.note_pet_audio")):
            for _ in range(2):
                await manager.speak(speech.spoken_line(display.text), display, None, None, self.engine, send)
            await manager.drain()
            self.assertEqual(state["texts"], ["어서와"])
            self.assertTrue(voiceprint.is_text_echo("어서 와!"))
            self.assertFalse(voiceprint.is_text_echo("Welcome back!"))
        first, second = (json.loads(call.args[0]) for call in send.await_args_list)
        self.assertEqual(first["display_text"]["text"], display.text)
        self.assertEqual(first["display_text"], second["display_text"])
        self.assertTrue(first["audio"])
        self.assertIsNone(second["audio"])
        self.assertNotIn("spoken_text", first)

    def test_custom_replies_must_have_aligned_translations_and_stay_in_their_role(self):
        with bind_role("demo"):
            lines = {code: {"head1": [line, line + "2"]} for code, line in _LINES.items()}
            path = memory_dir() / "tap_replies.local.json"
            path.parent.mkdir(parents=True)
            path.write_text(json.dumps(lines), encoding="utf8")
            with patch.object(tap.random, "choice", side_effect=lambda seq: seq[-1]):
                for a, b in permutations(_LINES, 2):
                    self.assertEqual(tap._spoken_reaction(a + "-" + b, "head1"),
                                     f"{_LINES[a]}2\n{_LINES[b]}2")
                self.assertEqual(tap._spoken_reaction("default", "head1"), "朝2\n早安2")
                self.assertEqual(tap._spoken_reaction("zh", "head1"), "早安2")
                for bad in [["only one"], ["one", "[action]"], ["one", "two\nthree"]]:
                    lines["en"]["head1"] = bad
                    path.write_text(json.dumps(lines), encoding="utf8")
                    self.assertEqual(tap._spoken_reaction("zh-en", "head1"),
                                     "能再摸一会儿吗？\nA little more, please?")
        with bind_role("another"):
            self.assertNotIn("早安", tap._spoken_reaction("ko-zh", "head1"))

    async def test_english_touch_voice_works_in_either_row_and_skips_legacy_queue(self):
        context = NS(character_config=NS(conf_uid="demo", character_name="demo", avatar=""),
                     tts_engine=self.engine, agent_engine=NS(_memory=[]))
        for a, b in (("en", "zh"), ("ko", "en"), ("zh", "ja")):
            with bind_role("demo"):
                self.choose(a + "-" + b)
            send = AsyncMock()
            with (patch.object(tap, "_memo", {}), patch.object(tap, "pop_queued") as old,
                  patch.object(tap, "audio_for", return_value=None) as render,
                  patch.object(tap.random, "choice", side_effect=lambda pool: pool[0]),
                  patch.object(tap.asyncio, "sleep", new_callable=AsyncMock)):
                await tap.react(context, send, "head", 1)
            old.assert_not_called()
            first, second = (tap._TAP_LINES[lang]["head1"][0] for lang in (a, b))
            caption = json.loads(send.await_args_list[1].args[0])["display_text"]["text"]
            self.assertEqual(caption, first + "\n" + second)
            self.assertEqual(context.agent_engine._memory[-1]["content"],
                             f"{LANG_TAGS[a]}{first}\n{LANG_TAGS[b]}{second}")
            if "en" in (a, b):
                render.assert_awaited_once()
                self.assertEqual(render.await_args.args[1], tap._TAP_LINES["en"]["head1"][0])
            else:
                render.assert_not_awaited()
