"""Language selection for synthetic actions, receipts, clocks and group captions."""
from contextlib import ExitStack, contextmanager
from itertools import permutations
import os
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
import unittest
from unittest.mock import AsyncMock, Mock, patch

from jikimao_server import conversation_language as lang
from jikimao_server.agent import desktop_answer
from jikimao_server.agent.agents.basic_memory_agent import BasicMemoryAgent
from jikimao_server.agent.output_types import Actions, DisplayText, SentenceOutput
from jikimao_server.conversations import group_conversation as group, single_conversation as single
from jikimao_server.jikimao_tts_prefetch import SpeechTurn
from jikimao_server.local_reply_language import append_caption, local_reply
from jikimao_server.memory_scope import DEFAULT_ROLE, bind_role


CLOCK = {"ja": "今は8時30分だよ。", "zh": "现在是 08:30 喵。", "en": "It's 08:30.", "ko": "지금은 08:30입니다."}
FOLDER = {"ja": "フォルダー、開いたよ。", "zh": "文件夹打开啦。", "en": "The folder is open.", "ko": "폴더가 열렸어요."}


class PairActions(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        tmp = stack.enter_context(TemporaryDirectory())
        stack.enter_context(patch.dict(os.environ, JIKIMAO_MEMORY_DIR=tmp, JIKIMAO_PORTABLE="1"))
        self.ctx = NS(character_config=NS(conf_uid="role", human_name="You", character_name="Test", avatar=""),
                      agent_engine=NS(remember_local_reply=Mock()), mcp_client=NS(),
                      tts_engine=NS(language="en"), live2d_model=None, translate_engine=Mock())
        self.manager = NS(speak=AsyncMock())

    @contextmanager
    def turn(self, language, voice):
        with bind_role("role"):
            lang.save_language(lang.ConversationLanguage(language=language))
            self.ctx.tts_engine.language = voice
            with lang.language_turn(), SpeechTurn(self.ctx.tts_engine).bind():
                yield

    async def test_all_orders_match_captions_spoken_row_and_memory(self):
        for primary, secondary in permutations(CLOCK, 2):
            language = f"{primary}-{secondary}"
            with self.subTest(language=language), self.turn(language, secondary):
                source = (FOLDER["ja"], FOLDER["zh"])
                expected = FOLDER[primary] + "\n" + FOLDER[secondary]
                self.assertEqual(local_reply(*source, language), expected)
                rows = single._localized(source)
                with patch.object(single.companion_tools, "local_choice_labels", return_value=""):
                    line, = [line async for line in single._local_reply(self.ctx, "open", rows, {})]
                self.assertEqual(line.display_text.text, expected)
                self.assertEqual(line.tts_text, FOLDER[secondary])
                self.ctx.agent_engine.remember_local_reply.assert_called_with(
                    "open", FOLDER[primary], FOLDER[secondary], ref=None)

    async def test_clock_keeps_one_timestamp_and_original_speech_language(self):
        with self.turn("ko-en", "en"), patch.object(single.companion_tools, "local_choice_labels", return_value=""):
            self.ctx.agent_engine = BasicMemoryAgent(llm=NS(), live2d_model=NS(), system="Fixture")
            rows = single._localized((CLOCK["ja"], CLOCK["zh"]))
            event, = [item async for item in single._local_reply(self.ctx, "time", rows, {})]
            self.assertEqual(event.display_text.text, CLOCK["ko"] + "\n" + CLOCK["en"])
            self.assertEqual(event.tts_text, CLOCK["en"])
            self.assertEqual(self.ctx.agent_engine._memory[-1]["content"],
                             "【韩】" + CLOCK["ko"] + "\n【英】" + CLOCK["en"])

    async def test_cat_template_is_neutral_for_other_roles_without_changing_the_clock(self):
        clock = CLOCK["ja"], CLOCK["zh"]
        with self.turn("en-zh", "en"):
            self.assertEqual(single._localized(clock), (CLOCK["en"], "现在是 08:30。"))
            self.assertEqual(single._localized(("テスト", "标题是喵。"))[1], "标题是喵。")
        with bind_role(DEFAULT_ROLE):
            self.assertEqual(local_reply(*clock, "en-zh"), CLOCK["en"] + "\n" + CLOCK["zh"])

    async def test_tool_wait_and_private_choices_use_only_selected_rows(self):
        with self.turn("zh-en", "en"):
            self.assertTrue(await single._say_before_tool(self.ctx, self.manager, AsyncMock(), "open_app"))
            request = self.manager.speak.await_args.kwargs
            self.assertEqual(request["display_text"].text, "稍等一下。\nJust a moment!")
            self.assertEqual(request["tts_text"], "Just a moment!")
            with patch.object(single.companion_tools, "local_choice_labels", return_value="fixture-private"):
                line, = [item async for item in single._local_reply(
                    self.ctx, "open", (FOLDER["zh"], FOLDER["en"]), {})]
            self.assertIn("fixture-private", line.display_text.text)
            self.assertEqual(line.tts_text, FOLDER["en"])
            self.assertNotIn("fixture-private", str(self.ctx.agent_engine.remember_local_reply.call_args))
            with patch.object(single.companion_tools, "local_choice_labels", return_value=""):
                missing, = [item async for item in single._local_reply(self.ctx, "open", (FOLDER["zh"], ""), {})]
                self.assertEqual(missing.display_text.text, FOLDER["zh"] + "\n")
                self.assertEqual(missing.tts_text, "")

    async def test_screen_stop_and_another_action_join_with_each_rows_own_spacing(self):
        for language in ("zh-en", "ko-ja", "en-ko"):
            with self.subTest(language=language), self.turn(language, "multi"):
                rows = single._stop_with_player({"watch_command": "stopped"}, None)
                for code, line in zip(language.split("-"), rows):
                    if code == "en":
                        self.assertIn("screen. I couldn't", line)
                    elif code == "ko":
                        self.assertIn("요. 이번에는", line)
                    else:
                        self.assertNotIn("。 ", line)

    async def test_empty_model_output_reports_one_verified_action_without_tool_arguments(self):
        async def execute(**kwargs):
            yield {"type": "tool_call_status", "status": "completed", "tool_name": "press_hotkey",
                   "content": "已按下指定快捷键。"}

        executor = NS(execute_tools=Mock(side_effect=execute))
        with self.turn("en-ko", "en"):
            stream = desktop_answer.run(NS(_tool_executor=executor), NS(), [], "fixture",
                                        ("press_hotkey", {"id": "1", "arguments": "fixture-private"}))
            status, answer = [item async for item in stream]
        self.assertEqual(status["status"], "completed")
        self.assertEqual(answer, "【英】I pressed the shortcut you requested.\n【韩】요청하신 단축키를 눌렀어요.")
        executor.execute_tools.assert_called_once()
        for name in ("press_hotkey", "close_app"):
            self.assertEqual(desktop_answer.receipt({"tool_name": name, "content": "fixture-private",
                                                      "status": "error"}), desktop_answer._UNKNOWN)

    async def test_group_joins_pairs_without_running_another_translator(self):
        async def chat(_batch):
            for pair in (FOLDER, CLOCK):
                yield SentenceOutput(DisplayText(pair["en"] + "\n" + pair["ko"]), pair["en"], Actions())

        self.ctx.agent_engine.chat = chat
        with self.turn("en-ko", "en"):
            result = await group.process_member_response(self.ctx, None, AsyncMock(), self.manager)
        self.assertEqual(result, "\n".join((FOLDER["en"], FOLDER["ko"], CLOCK["en"], CLOCK["ko"])))
        self.assertEqual(self.manager.speak.await_count, 2)
        self.ctx.translate_engine.translate.assert_not_called()
        self.assertEqual(append_caption("One.\n", "Two.\n둘.", "en-ko"), "One.\n\nTwo.\n둘.")
        self.assertEqual(append_caption("One.", "Two.", "en"), "One. Two.")
        self.assertEqual(append_caption("一。", "二。", "zh"), "一。二。")
