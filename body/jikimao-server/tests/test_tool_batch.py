"""Replay batched calls through the real session policy with all effects disabled."""
from contextlib import ExitStack
import json
from types import SimpleNamespace as NS
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, Mock, patch

from jikimao_server import companion_desktop, companion_research, companion_tools, tool_policy
from jikimao_server.agent.agents import basic_memory_agent as memory
from jikimao_server.companion_open import ActionFailure, ActionPending, DesktopActions
from jikimao_server.mcpp.json_detector import StreamJSONDetector
from jikimao_server.mcpp.mcp_client import MCPClient
from jikimao_server.mcpp.tool_executor import ToolExecutor
from jikimao_server.mcpp.tool_manager import ToolManager
from jikimao_server.mcpp.types import FormattedTool, ToolCallObject
from jikimao_server.model_policy import XAI_API


SEARCH = ("web_search", {"query": "weather"})
WINDOWS = ("list_open_windows", {})
SCREEN = ("get_screen_info", {})
PENDING = ActionPending("要打开 first.invalid 吗？")


class BatchTests(IsolatedAsyncioTestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        mock = stack.enter_context
        self.permissions = tool_policy.Permissions(windows=True, mouse=True)
        mock(patch.object(tool_policy, "permissions", side_effect=lambda: self.permissions))
        self.search = mock(patch.object(companion_research, "invoke", AsyncMock(return_value="results")))
        self.desktop = mock(patch.object(companion_desktop, "invoke", AsyncMock(return_value="done")))
        self.remember = mock(patch("jikimao_server.jikimao_memory.run_memory_tool", return_value="done"))
        mock(patch("jikimao_server.jikimao_watch_memory.current_work", return_value=("", None)))
        mock(patch("jikimao_server.background_settings.effective_env", return_value={}))
        mock(patch.object(memory, "current_language", return_value="en"))
        self.client = object.__new__(MCPClient)
        self.client._uses_local_catalog = lambda: True
        self.ctx = NS(mcp_client=self.client, agent_engine=NS(_llm=NS(
            model="grok-4.7", client=NS(base_url=XAI_API, api_key="fixture"))))
        self.manager = ToolManager(initial_tools_dict={
            tool.name: FormattedTool(input_schema={}, related_server="jikimao")
            for tool in companion_tools.catalog()
        })
        self.executor = ToolExecutor(self.client, self.manager)

    def turn(self):
        return companion_tools.owner_turn(self.ctx, "帮我联网查询天气并列出窗口和屏幕尺寸", True)

    def run_batch(self, *requests, mode="OpenAI"):
        calls = []
        for index, (name, args) in enumerate(requests):
            ident = f"call-{index}"
            if mode == "OpenAI":
                calls.append(ToolCallObject.from_dict({
                    "id": ident, "index": index, "type": "function",
                    "function": {"name": name, "arguments": json.dumps(args)},
                }))
            else:
                calls.append({"id": ident, "name": name, "input": args})
        return self.executor.execute_tools(calls, mode)

    async def test_single_request_and_next_owner_turn_do_not_use_the_batch_guard(self):
        with patch.object(companion_tools, "batch_guard", side_effect=AssertionError):
            for _ in range(2):
                with self.turn():
                    start, done, final = [item async for item in self.run_batch(SEARCH)]
                    self.assertEqual((start["status"], done["status"]), ("running", "completed"))
                    self.assertEqual(final["results"], [
                        {"role": "tool", "tool_call_id": "call-0", "content": "results"},
                    ])
        self.assertEqual(self.search.await_count, 2)

    async def test_search_stops_remaining_calls_but_answers_every_id(self):
        for mode, key in [("OpenAI", "tool_call_id"), ("Claude", "tool_use_id"), ("Prompt", "tool_id")]:
            for failure in (None, companion_research.ResearchError("联网查询超时。")):
                self.search.reset_mock()
                self.search.side_effect = failure
                with self.subTest(mode=mode, failure=failure), self.turn():
                    stream = self.run_batch(SEARCH, ("web_search", {"query": "other"}),
                                            WINDOWS, ("remember", {"fact": "ignored"}), mode=mode)
                    *events, final = [item async for item in stream]
                    self.assertEqual([event["status"] for event in events],
                                     ["running", "error" if failure else "completed"])
                    self.assertEqual(events[-1]["tool_id"], "call-0")
                    results = final["results"]
                    self.assertEqual([row[key] for row in results], [f"call-{i}" for i in range(4)])
                    self.assertIn("联网查询超时" if failure else "results", results[0]["content"])
                    for row in results[1:]:
                        self.assertIn("未执行", row["content"])
                        self.assertNotIn("ignored", row["content"])
                    self.search.assert_awaited_once()
        self.desktop.assert_not_awaited()
        self.remember.assert_not_called()

    async def test_duplicate_skipped_distinct_failure_visible(self):
        self.desktop.side_effect = ["done", ActionFailure("测试操作失败")]
        with self.turn():
            *events, final = [item async for item in self.run_batch(WINDOWS, WINDOWS, SCREEN)]
        self.assertEqual([event["status"] for event in events], ["running", "completed", "running", "error"])
        self.assertEqual([event["tool_id"] for event in events], ["call-0", "call-0", "call-2", "call-2"])
        self.assertEqual(events[-1]["ui_message"], "测试操作失败")
        self.assertEqual(self.desktop.await_count, 2)
        self.assertIn("重复", final["results"][1]["content"])

    async def test_only_confirmed_memory_actions_are_deduplicated_within_one_batch(self):
        first = ("remember", {"fact": "fixture one", "tier": "profile"})
        same = ("remember", {"tier": "profile", "fact": "fixture one"})
        other = ("remember", {"fact": "fixture two"})
        self.remember.return_value = "已经记住了。"
        with self.turn():
            *events, final = [item async for item in self.run_batch(first, same, other)]
            self.assertEqual([event["tool_id"] for event in events], ["call-0", "call-0", "call-2", "call-2"])
            self.assertIn("重复", final["results"][1]["content"])
            self.assertNotIn("fixture", final["results"][1]["content"])
            single = [item async for item in self.run_batch(first)]
            self.assertEqual([item["status"] for item in single[:-1]], ["running", "completed"])
            self.assertEqual(self.remember.call_count, 3)

        self.remember.return_value = "这条内容可能包含登录凭据，已跳过记忆。"
        with self.turn():
            *events, final = [item async for item in self.run_batch(first, same)]
        self.assertEqual(len(events), 4)
        self.assertTrue(all("已跳过记忆" in row["content"] for row in final["results"]))

        with self.turn():
            stream = self.run_batch(first, same)
            self.remember.return_value = "已经记住了。"
            self.assertEqual((await anext(stream))["status"], "running")
            self.assertEqual((await anext(stream))["status"], "completed")
            with self.turn():
                pass
            *events, _ = [item async for item in stream]
        self.assertEqual([event["status"] for event in events], ["running", "error"])
        self.assertEqual(self.remember.call_count, 6)

    async def test_forget_needs_explicit_permission_even_in_a_batch(self):
        request = ("forget_memory", {"keyword": "测试条目"})
        self.remember.return_value = "已归档 1 条记忆，并过滤含这个关键词的旧聊天。原文仍保留在本地。"
        with companion_tools.owner_turn(self.ctx, "请忘记测试条目", True):
            *events, final = [item async for item in self.run_batch(request, request)]
        self.assertEqual([event["status"] for event in events], ["running", "completed"])
        self.assertIn("重复", final["results"][1]["content"])
        with self.turn():
            *events, _ = [item async for item in self.run_batch(request, request)]
        self.assertEqual([event["status"] for event in events], ["running", "error"] * 2)
        self.remember.assert_called_once()

    async def test_external_page_withdraws_desktop_tools(self):
        with self.turn():
            stream = self.run_batch(("read_webpage", {"url": "https://example.invalid"}), WINDOWS)
            *events, final = [item async for item in stream]
        self.assertEqual([event["status"] for event in events], ["running", "completed"])
        self.assertIn("未执行", final["results"][1]["content"])
        self.desktop.assert_not_awaited()

    async def test_disabled_mid_batch_is_not_mistaken_for_a_duplicate(self):
        with self.turn():
            stream = self.run_batch(WINDOWS, WINDOWS)
            self.assertEqual((await anext(stream))["status"], "running")
            self.assertEqual((await anext(stream))["status"], "completed")
            self.permissions.windows = False
            *events, final = [item async for item in stream]
        self.assertEqual([event["status"] for event in events], ["running", "error"])
        self.assertIn("关闭", events[-1]["ui_message"])
        self.assertIn("关闭", final["results"][1]["content"])
        self.desktop.assert_awaited_once()

    async def test_first_unknown_website_keeps_its_own_confirmation(self):
        with patch("jikimao_server.companion_open._config", return_value={"trusted_domains": []}), \
                patch("jikimao_server.companion_open._known_sites", return_value=set()), \
                patch("jikimao_server.companion_open._launch") as launch, self.turn():
            stream = self.run_batch(("open_url", {"url": "https://first.invalid"}),
                                    ("open_url", {"url": "https://other.invalid"}), WINDOWS)
            *events, final = [item async for item in stream]
        launch.assert_not_called()
        self.desktop.assert_not_awaited()
        self.assertEqual([event["status"] for event in events], ["running", "completed"])
        self.assertTrue(events[1]["pending"])
        self.assertEqual(events[1]["ui_message"], PENDING)
        self.assertEqual(final["results"][0]["content"], PENDING)
        self.assertTrue(all("未执行" in row["content"] for row in final["results"][1:]))
        self.assertNotIn("other.invalid", str(final))

    async def test_denied_sibling_does_not_replace_the_original_spoken_confirmation(self):
        async def complete(messages, system, tools):
            yield [ToolCallObject.from_dict({
                "id": f"call-{i}", "type": "function", "index": i,
                "function": {"name": name, "arguments": json.dumps(args)},
            }) for i, (name, args) in enumerate([
                ("open_url", {"url": "https://first.invalid"}), ("confirm_pending_action", {}),
            ])]

        state = NS(prompt_mode_flag=False, _system="persona", _tool_manager=self.manager,
                   _tool_executor=self.executor, _bilingual=True, _add_message=Mock())
        offered = [{"type": "function", "function": {"name": "open_url"}}]
        with patch.object(DesktopActions, "open_url", return_value=PENDING), \
                patch.object(DesktopActions, "confirm_pending_action") as confirm, self.turn():
            stream = memory.BasicMemoryAgent._openai_tool_interaction_loop(
                state, [], offered, llm=NS(chat_completion=complete))
            events = [item async for item in stream]
        confirm.assert_not_called()
        self.assertTrue(events[1]["pending"])
        self.assertEqual(events[-2]["status"], "error")
        self.assertEqual(events[-1], memory._format_tool_receipt(events[1]))
        self.assertNotEqual(events[-1], memory._format_tool_receipt(events[-2]))
        self.assertIn("first.invalid", events[-1])

    async def test_existing_denial_and_stale_turn_are_visible(self):
        self.permissions.windows = False
        with self.turn():
            *events, _ = [item async for item in self.run_batch(SCREEN, WINDOWS)]
        self.assertEqual([event["status"] for event in events], ["running", "completed", "running", "error"])
        self.assertIn("关闭", events[-1]["ui_message"])
        self.permissions.windows = True
        with self.turn():
            stream = self.run_batch(WINDOWS, WINDOWS)
            self.assertEqual((await anext(stream))["status"], "running")
            self.assertEqual((await anext(stream))["status"], "completed")
            with self.turn():
                pass  # Invalidate the older turn while its batch is still being consumed.
            *events, final = [item async for item in stream]
        self.assertEqual([event["status"] for event in events], ["running", "error"])
        self.assertIn("会话", events[-1]["ui_message"])
        self.assertNotIn("重复", events[-1]["ui_message"])
        self.assertEqual(len(final["results"]), 2)
        self.assertEqual(self.desktop.await_count, 2)

    async def test_native_model_receives_all_ids_before_the_final_answer(self):
        calls = []

        async def complete(messages, system, tools):
            calls.append((list(messages), tools))
            if len(calls) == 1:
                yield [ToolCallObject.from_dict({
                    "id": f"call-{i}", "type": "function", "index": i,
                    "function": {"name": name, "arguments": json.dumps(args)},
                }) for i, (name, args) in enumerate([SEARCH, SEARCH, WINDOWS])]
            else:
                yield "Here is the answer."

        state = NS(prompt_mode_flag=False, _system="persona", _tool_manager=self.manager,
                   _tool_executor=self.executor, _bilingual=True, _add_message=Mock(),
                   _commit_pending_chat_audio=Mock())
        offered = [{"type": "function", "function": {"name": name}} for name, _ in (SEARCH, WINDOWS)]
        with self.turn():
            stream = memory.BasicMemoryAgent._openai_tool_interaction_loop(
                state, [], offered, llm=NS(chat_completion=complete))
            events = [item async for item in stream]
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0][1], offered)
        self.assertIsNone(calls[1][1])
        assistant, *results = calls[1][0]
        self.assertEqual([row["tool_call_id"] for row in results], [tc["id"] for tc in assistant["tool_calls"]])
        self.assertEqual(len(results), 3)
        self.assertEqual(results[0]["content"], "results")
        self.assertTrue(all("未执行" in row["content"] for row in results[1:]))
        self.assertEqual([item["status"] for item in events[:-1]], ["running", "completed"])
        self.assertEqual(events[-1], "Here is the answer.")
        self.search.assert_awaited_once()
        self.desktop.assert_not_awaited()

    async def test_prompt_followup_drops_old_tool_instructions_and_never_speaks_stale_json(self):
        systems = []

        async def complete(messages, system, tools):
            systems.append(system)
            yield json.dumps({"mcp_server": "jikimao", "tool": SEARCH[0], "arguments": SEARCH[1]})

        state = NS(prompt_mode_flag=True, _mcp_prompt_string="fixture tool instructions",
                   _system="persona", _json_detector=StreamJSONDetector(), _tool_manager=self.manager,
                   _tool_executor=self.executor, _bilingual=True, _add_message=Mock())
        offered = [{"type": "function", "function": {"name": SEARCH[0]}}]
        with self.turn():
            stream = memory.BasicMemoryAgent._openai_tool_interaction_loop(
                state, [], offered, llm=NS(chat_completion=complete))
            events = [item async for item in stream]
        self.assertEqual(systems, ["persona\n\nfixture tool instructions", "persona"])
        self.assertEqual([item["status"] for item in events if isinstance(item, dict)], ["running", "completed"])
        self.assertIn("search finished", events[-1])
        self.assertNotIn("arguments", events[-1])
        self.search.assert_awaited_once()
