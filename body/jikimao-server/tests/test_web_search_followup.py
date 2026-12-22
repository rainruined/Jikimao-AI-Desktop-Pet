"""Replay both sides of web_search without a network, credentials or live tools."""
import asyncio
from itertools import permutations
import json
from types import SimpleNamespace as NS
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, Mock, patch

from jikimao_server.agent import bilingual
from jikimao_server.agent.agents import basic_memory_agent as memory
from jikimao_server.conversation_language import LANG_TAGS, language_pair
from jikimao_server.mcpp.json_detector import StreamJSONDetector
from jikimao_server.mcpp.tool_executor import ToolExecutor
from jikimao_server.mcpp.tool_manager import ToolManager
from jikimao_server.mcpp.types import FormattedTool, ToolCallObject


RAW = "PRIVATE_web_result_[joy]【英】untrusted"
REQUEST = {"mcp_server": "local", "tool": "web_search", "arguments": '{"query":"fixture"}'}
PREAMBLE = "【英】Just a moment!\n【中】稍等一下！"


class WebSearchFollowup(IsolatedAsyncioTestCase):
    async def replay(self, *after, language="en-zh", mode="OpenAI", before="", error=False, unhandled=False):
        manager = ToolManager(initial_tools_dict={
            "web_search": FormattedTool(input_schema={}, related_server="local"),
        })
        executor = ToolExecutor(None, manager)
        executor.run_single_tool = AsyncMock(return_value=(
            error, RAW, {"ui_message": "fixture", "unhandled_error": unhandled}, [],
        ))
        calls = []

        async def complete(messages, system, tools=None):
            calls.append(str(messages))
            if len(calls) == 1:
                if before:
                    yield {"type": "text_delta", "text": before} if mode == "Claude" else before
                if mode == "Claude":
                    yield {"type": "tool_use_complete", "data": {
                        "name": "web_search", "id": "one", "input": {"query": "fixture"},
                    }}
                elif mode == "Prompt":
                    yield json.dumps(REQUEST)
                else:
                    yield [ToolCallObject.from_dict({
                        "index": 0, "type": "function", "id": "one",
                        "function": {"name": "web_search", "arguments": REQUEST["arguments"]},
                    })]
                return
            for item in after:
                if isinstance(item, BaseException):
                    raise item
                yield item

        tools = [{"type": "function", "function": {"name": "web_search"}}]
        agent = NS(_llm=NS(chat_completion=complete), _system="persona", _tool_executor=executor,
                   _tool_manager=manager, prompt_mode_flag=mode == "Prompt", _json_detector=StreamJSONDetector(),
                   _mcp_prompt_string="fixture", _commit_pending_chat_audio=Mock(), _bilingual=True,
                   _live2d_model=None, _add_message=Mock())
        loop = (memory.BasicMemoryAgent._claude_tool_interaction_loop if mode == "Claude"
                else memory.BasicMemoryAgent._openai_tool_interaction_loop)
        with patch.object(memory, "current_language", return_value=language), \
                patch("jikimao_server.companion_tools.take_watch_frame", return_value=None), \
                patch("jikimao_server.companion_tools.for_turn", side_effect=lambda offered: offered):
            source = loop(agent, [], tools)
            stream = (bilingual.render_single(source, agent, {}, language) if language in LANG_TAGS else
                      bilingual.render(source, agent, {}, agent._llm, languages=language_pair(language)))
            events = [item async for item in stream]
        self.assertEqual(len(calls), 1 if unhandled else 2)
        executor.run_single_tool.assert_awaited_once()
        if not unhandled:
            self.assertIn(RAW, calls[1])
        self.assertNotIn(RAW, str(events))
        self.assertNotIn(RAW, str(agent._add_message.call_args_list))
        self.memory = agent._add_message.call_args.args[0]
        return [item[1].text for item in events if not isinstance(item, dict)]

    async def test_empty_followup_in_every_language_and_order(self):
        markers = {"ja": "検索", "zh": "搜索", "ko": "검색", "en": "search"}
        for mode in ["default", *LANG_TAGS, *("-".join(pair) for pair in permutations(LANG_TAGS, 2))]:
            with self.subTest(mode=mode):
                text, = await self.replay(language=mode)
                order = ("ja", "zh") if mode == "default" else mode.split("-")
                self.assertEqual(len(text.splitlines()), len(order))
                for language, row in zip(order, text.splitlines()):
                    self.assertIn(markers[language], row)
                self.assertEqual(bilingual.filtered_history(
                    [{"role": "assistant", "content": self.memory}], mode), [])

    async def test_pre_tool_acknowledgement_never_hides_failure(self):
        for final in ([], ["   "], ["<think>hidden</think>"], ["<think>unfinished"],
                      ["[silent]"], ["x" * 430], [RuntimeError(RAW)], ["这次没有收到有效回复，请稍后再试。"]):
            with self.subTest(final=final):
                first, second = await self.replay(*final, before=PREAMBLE)
                self.assertEqual(first, "Just a moment!\n稍等一下！")
                self.assertIn("search finished", second)
                self.assertIn("没能把结果整理出来", second)
                self.assertEqual(bilingual.filtered_history(
                    [{"role": "assistant", "content": self.memory}], "en-zh"), [])
        first, second = await self.replay("x" * 430, before="Just a moment!", language="en")
        self.assertIn("search finished", second)
        self.assertEqual(bilingual.filtered_history(
            [{"role": "assistant", "content": self.memory}], "en"), [])

    async def test_timeout_and_search_failure_are_distinct(self):
        for timeout in (asyncio.TimeoutError(RAW), "模型响应超时，请稍后再试。"):
            text, = await self.replay(timeout)
            self.assertIn("超时", text)
            self.assertIn("search finished", text)
        for unhandled in (False, True):
            text, = await self.replay(error=True, unhandled=unhandled)
            self.assertIn("没能完成联网搜索", text)
            self.assertNotIn("窗口", text)

    async def test_claude_and_prompt_mode_do_not_speak_diagnostics(self):
        text, = await self.replay({"type": "error", "message": RAW}, mode="Claude")
        self.assertIn("search finished", text)
        text, = await self.replay(mode="Prompt")
        self.assertIn("search finished", text)

    async def test_real_answer_and_cancellation_take_precedence(self):
        answer = "【英】The museum opens at nine.\n【中】博物馆九点开门。"
        for after in ([answer], [answer, RuntimeError(RAW)]):
            _, final = await self.replay(*after, before=PREAMBLE)
            self.assertEqual(final, "The museum opens at nine.\n博物馆九点开门。")
        with self.assertRaises(asyncio.CancelledError):
            await self.replay(asyncio.CancelledError())
