"""Model expression controls must never become captions, speech or conversation history."""
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch

from jikimao_server import jikimao_tts_prefetch as speech
from jikimao_server.agent import bilingual
from jikimao_server.agent.transformers import tts_filter
from jikimao_server.conversation_language import LANG_TAGS, language_pair
from jikimao_server.live2d_model import Live2dModel


class ExpressionStreamingTests(unittest.IsolatedAsyncioTestCase):
    async def check_reply(self, chunks, language, expected, *, prefetch=(), translation=None):
        # Use the real expression lookup but no model manifest, voice or account.
        actor = Live2dModel.__new__(Live2dModel)
        actor.emo_map = {"neutral": 0, "smile": 1, "skeptical": 2, "smirk": 3, "anger": 4,
                         "side_eye": 12, "小恶魔": 17}
        actor.model_info = {"imported": True, "emotionMap": actor.emo_map}
        agent = SimpleNamespace(_live2d_model=actor, _add_message=Mock())

        async def translate(*_):
            for chunk in translation:
                yield chunk

        repair = translate if translation else AssertionError("unexpected repair")
        llm = SimpleNamespace(chat_completion=Mock(side_effect=repair))
        languages = language_pair(language)
        paired = language == "default" or languages is not None

        async def source():
            for chunk in chunks:
                yield chunk

        @tts_filter()
        def render():
            if paired:
                return bilingual.render(source(), agent, {}, llm, languages=languages)
            return bilingual.render_single(source(), agent, {}, language)

        with patch.object(speech, "current_language", return_value=language), patch.object(speech, "start") as start:
            output = [(event.display_text.text, event.tts_text, event.actions.expressions)
                      async for event in render()]

        self.assertEqual(output, [(caption, caption.split("\n")[0], [index] if index is not None else None)
                                  for caption, index in expected])
        self.assertEqual(start.call_args_list, [call(text, index) for text, index in prefetch])
        if translation:
            llm.chat_completion.assert_called_once()
        else:
            llm.chat_completion.assert_not_called()
        if paired:
            history = "\n".join(
                LANG_TAGS[lang] + line for caption, _ in expected
                for lang, line in zip(languages or ("ja", "zh"), caption.split("\n"), strict=True)
            )
        else:
            separator = " " if language in ("en", "ko") else ""
            history = separator.join(caption for caption, _ in expected)
        agent._add_message.assert_called_once_with(history, "assistant")
        saved = [{"role": "assistant", "content": history}]
        self.assertEqual(bilingual.filtered_history(saved, language, actor), saved)

    async def test_standalone_expression_between_pairs_belongs_to_next_line(self):
        text = ("【skeptical】\n【英】Really?\n【中】真的？\n"
                "【smirk】\n【英】I knew it.\n【中】我就知道。\n")
        expected = [("Really?\n真的？", 2), ("I knew it.\n我就知道。", 3)]
        # A complete chunk can skip speculative synthesis. Splitting at every
        # character exercises both incomplete controls and complete source lines.
        await self.check_reply([text], "en-zh", expected)
        await self.check_reply(list(text), "en-zh", expected,
                               prefetch=[("Really?", 2), ("I knew it.", 3)])

    async def test_chinese_first_and_fullwidth_or_nested_tags(self):
        chunks = ["［ sm", "ile ］【中】欢迎回来。\n", "【英】Welcome back.\n[", "[sm", "irk]",
                  "]\n【中】想我了？\n", "【英】Missed me?"]
        await self.check_reply(chunks, "zh-en", [("欢迎回来。\nWelcome back.", 1), ("想我了？\nMissed me?", 3)],
                               prefetch=[("欢迎回来。", 1), ("想我了？", 3)])

    async def test_default_japanese_chinese_does_not_apply_the_next_expression_early(self):
        text = "【日】おかえり。\n【中】欢迎回来。\n【smirk】\n【日】待ってたよ。\n【中】我一直在等你。"
        await self.check_reply(list(text), "default",
                               [("おかえり。\n欢迎回来。", None), ("待ってたよ。\n我一直在等你。", 3)],
                               prefetch=[("おかえり。", None), ("待ってたよ。", 3)])

    async def test_bare_control_cannot_take_the_english_slot_of_a_reversed_pair(self):
        await self.check_reply(list("smirk\n【中】你好。\n【英】Hello."), "en-zh", [("Hello.\n你好。", 3)])

    async def test_control_after_a_language_marker_is_not_prefetched_as_a_word(self):
        for separator in (": ", "\n"):
            with self.subTest(separator=separator):
                text = f"【英】smirk{separator}Hello.\n【中】你好。"
                await self.check_reply(list(text), "en-zh", [("Hello.\n你好。", 3)], prefetch=[("Hello.", 3)])

    async def test_explicit_one_word_translation_survives_without_speculative_speech(self):
        for word, meaning in (("Happy", "开心"), ("Smirk", "坏笑")):
            with self.subTest(word=word):
                # The first chunk is ambiguous until the translation arrives.
                chunks = [f"【英】{word}\n", f"【中】{meaning}\n"]
                await self.check_reply(chunks, "en-zh", [(f"{word}\n{meaning}", None)])

    async def test_hidden_control_cannot_override_a_visible_zero_index(self):
        text = "[neutral]<think>【smirk】\n【英】Secret.\n【中】秘密。</think>【英】Hello.\n【中】你好。"
        await self.check_reply(list(text), "en-zh", [("Hello.\n你好。", 0)], prefetch=[("Hello.", 0)])

    async def test_imported_names_use_the_active_model_mapping(self):
        text = "【side_eye】\n【英】Come on.\n【中】拜托。\n[小恶魔]\n【英】Too late!\n【中】太晚了！"
        await self.check_reply(list(text), "en-zh", [("Come on.\n拜托。", 12), ("Too late!\n太晚了！", 17)],
                               prefetch=[("Come on.", 12), ("Too late!", 17)])

    async def test_translation_repair_cannot_leak_custom_tags_or_override_original_action(self):
        await self.check_reply(["[smile]【英】Welcome back."], "en-zh", [("Welcome back.\n欢迎回来。", 1)],
                               translation=["[side", "_eye]欢迎回来。"])
        await self.check_reply(["【日】おかえり。"], "default", [("おかえり。\n欢迎回来。", None)],
                               translation=["【小", "恶魔】欢迎回来。"])

    async def test_single_language_controls_and_ordinary_english(self):
        text = "【skeptical】\nIs that anger or a smirk?\n【smirk】\nI can see your smirk."
        await self.check_reply(list(text), "en", [("Is that anger or a smirk?", 2), ("I can see your smirk.", 3)])
        await self.check_reply(["Smirk at me again.\nAnger is normal."], "en",
                               [("Smirk at me again.", None), ("Anger is normal.", None)])
        await self.check_reply(["【小", "恶魔】\n我才不怕。\n［ smile ］没事。"], "zh",
                               [("我才不怕。", 17), ("没事。", 1)])

    async def test_roleplay_wrappers_and_explicit_controls(self):
        for cue in ("(smirk)", "（smirk）", "<smirk>", "**smirk**", "*smirk*", "【 [smirk] 】",
                    "【表情：smirk】", "[expression: SMIRK]"):
            with self.subTest(cue=cue):
                await self.check_reply(list(cue + "【英】Nice.\n【中】不错。"), "en-zh",
                                       [("Nice.\n不错。", 3)], prefetch=[("Nice.", 3)])
        await self.check_reply(["[expression: unmapped_action]Well done."], "en", [("Well done.", None)])
        # The TTS preprocessor independently silences words between asterisks.
        # An emphasized word in the middle of prose must survive in the caption.
        line, = bilingual._single_lines("I saw a *smirk* there.", "en")
        self.assertEqual((line.body, line.emotion), ("I saw a *smirk* there.", ""))

    def test_history_preserves_user_quotes_links_and_non_controls(self):
        text = "Look at [smirk](https://example.org) and https://example.org/[joy]."
        rows = [{"role": "user", "content": "【smirk】"}, {"role": "assistant", "content": "【smirk】\n" + text}]
        self.assertEqual(bilingual.filtered_history(rows, "en"), [rows[0], {"role": "assistant", "content": text}])
        self.assertTrue(rows[1]["content"].startswith("【smirk】"))
