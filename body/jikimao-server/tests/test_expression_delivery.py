"""Synthetic model output only. No microphone, network, model or real voice."""
from types import SimpleNamespace as NS
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, Mock, patch

from jikimao_server import jikimao_tts_prefetch as speech
from jikimao_server.agent.output_types import Actions, DisplayText
from jikimao_server.agent.transformers import (
    actions_extractor, display_processor, sentence_divider, tts_filter,
)
from jikimao_server.utils.sentence_divider import SentenceWithTags


class ExpressionDelivery(IsolatedAsyncioTestCase):
    def setUp(self):
        language = patch.object(speech, "current_language", return_value="default")
        self.language = language.start()
        self.addCleanup(language.stop)
        self.voice = NS(language="ja", async_generate_audio=AsyncMock(return_value="test.wav"), remove_file=Mock())

    async def legacy(self, chunks):
        async def source():
            for chunk in chunks:
                yield chunk

        model = NS(emo_map={"smirk": 2, "side_eye": 13})
        model.extract_emotion = lambda s: [value for key, value in model.emo_map.items() if f"[{key}]" in s]
        rows = sentence_divider(segment_method="regex")(source)
        pipeline = tts_filter()(display_processor()(actions_extractor(model)(rows)))
        with patch.object(speech, "start") as start:
            output, = [item async for item in pipeline()]
        return output, [call.args for call in start.call_args_list]

    async def test_legacy_full_width_and_custom_tags_move_to_actions_before_row_matching(self):
        for control, index in (("【smirk】", 2), ("［SMIRK］", 2), ("[smirk]", 2), ("【side_eye】", 13)):
            text = control + "【日】「おかえり」だって。\n【中】她说「欢迎回来」。"
            for parts in ([text], list(text)):
                with self.subTest(control=control, chunks=len(parts)):
                    out, jobs = await self.legacy(parts)
                    self.assertEqual(out.actions.expressions, [index])
                    self.assertEqual(out.display_text.text, "「おかえり」だって。\n她说「欢迎回来」。")
                    self.assertEqual(out.tts_text, "「おかえり」だって。")
                    self.assertEqual(jobs, [(out.tts_text, index)])

    async def test_bracketed_titles_and_dialogue_are_not_controls(self):
        out, _ = await self.legacy(["【日】『【推しの子】』を見よう。\n【中】来看《【我推的孩子】》。"])
        self.assertEqual(out.display_text.text, "『【推しの子】』を見よう。\n来看《【我推的孩子】》。")
        self.assertEqual(out.tts_text, "『【推しの子】』を見よう。")
        self.assertIsNone(out.actions.expressions)

    async def test_bare_label_requires_a_following_language_marker(self):
        for separator in ("", "\n"):
            out, jobs = await self.legacy(list("smirk" + separator + "【日】見たよ。\n【中】我看见了。"))
            self.assertEqual(out.actions.expressions, [2])
            self.assertEqual(out.display_text.text, "見たよ。\n我看见了。")
            self.assertEqual(jobs, [("見たよ。", 2)])
        for word in ("smirk", "Happy", "Joy", "I saw him smirk."):
            out, jobs = await self.legacy([word])
            self.assertEqual(out.display_text.text, word)
            self.assertEqual(jobs, [(word, None)])

    async def test_prefetched_speech_and_display_use_the_same_clean_caption(self):
        self.language.return_value = "en-zh"
        self.voice.language = "en"
        original = DisplayText("【smirk】 I saw that smirk.\n【smirk】 我看到你偷笑了。", "Fixture", "face.png")
        actions = Actions(expressions=[2])
        status = {"type": "tool_call_status", "content": "【smirk】"}

        @tts_filter()
        async def source():
            yield status
            yield {"type": speech.JKM_PREFETCH, "text": "【smirk】 I saw that smirk.", "expression": 2}
            yield SentenceWithTags(original.text, []), original, actions

        with speech.SpeechTurn(self.voice).bind() as turn:
            event, out = [item async for item in source()]
            self.assertIs(event, status)
            self.assertEqual(event["content"], "【smirk】")
            self.assertEqual(out.display_text, DisplayText("I saw that smirk.\n我看到你偷笑了。", "Fixture", "face.png"))
            self.assertTrue(original.text.startswith("【smirk】"))
            self.assertIs(out.actions, actions)
            self.assertEqual(out.tts_text, "I saw that smirk.")
            self.assertEqual(len(turn.pending), 1)
            self.assertEqual(await turn.synthesize(out.tts_text, 2), "test.wav")
            self.voice.async_generate_audio.assert_awaited_once()
            self.assertEqual(self.voice.async_generate_audio.await_args.kwargs["text"], out.tts_text)
            self.assertFalse(turn.pending)

    async def test_empty_control_row_never_shifts_translation_or_starts_a_job(self):
        self.language.return_value = "en-zh"

        @tts_filter()
        async def source():
            yield {"type": speech.JKM_PREFETCH, "text": "【smirk】"}
            for text in ("【smirk】", "【smirk】\n早安。"):
                yield SentenceWithTags(text, []), DisplayText(text), Actions()

        for voice, expected in (("en", ""), ("zh", "早安。")):
            self.voice.language = voice
            with speech.SpeechTurn(self.voice).bind() as turn:
                out, = [item async for item in source()]
                self.assertEqual(out.display_text.text, "\n早安。")
                self.assertEqual(out.tts_text, expected)
                self.assertFalse(turn.pending)
                self.voice.async_generate_audio.assert_not_awaited()

    async def test_preassigned_english_row_preserves_one_word_answer_in_both_orders(self):
        self.voice.language = "en"

        @tts_filter()
        async def source(text):
            yield SentenceWithTags(text, []), DisplayText(text), Actions()

        for pair, caption in (("en-zh", "Happy\n开心"), ("zh-en", "开心\nHappy")):
            self.language.return_value = pair
            with speech.SpeechTurn(self.voice).bind():
                out, = [item async for item in source(caption)]
                self.assertEqual(out.display_text.text, caption)
                self.assertEqual(out.tts_text, "Happy")
