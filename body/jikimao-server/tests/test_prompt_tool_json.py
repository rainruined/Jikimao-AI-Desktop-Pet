"""Exercise the fallback with the production parser, a replay stream and an inert executor."""
import json
from types import SimpleNamespace as NS
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, Mock, patch

from jikimao_server.agent.agents.basic_memory_agent import BasicMemoryAgent
from jikimao_server.mcpp.json_detector import StreamJSONDetector
from jikimao_server.mcpp.tool_executor import ToolExecutor
from jikimao_server.mcpp.tool_manager import ToolManager
from jikimao_server.mcpp.types import FormattedTool, ToolCallObject


TOOLS = [{"type": "function", "function": {"name": "fixture"}}]
REQUEST = {"mcp_server": "local", "tool": "fixture", "arguments": "{}"}
CALL = json.dumps(REQUEST)
ANSWER = "【日】できたよ。\n【中】好啦。\n"


class PromptTools(IsolatedAsyncioTestCase):
    async def replay(self, *rounds, native=False):
        manager = ToolManager(initial_tools_dict={
            name: FormattedTool(input_schema={}, related_server="local")
            for name in ("fixture", "unoffered")
        })
        executor = ToolExecutor(None, manager)
        executor.run_single_tool = AsyncMock(return_value=(False, "fixture result", {}, []))
        state = NS(prompt_mode_flag=False, _tool_manager=manager, _tool_executor=executor,
                   _system="fixture", _mcp_prompt_string="dedicated JSON only",
                   _json_detector=StreamJSONDetector(), _add_message=Mock(),
                   _commit_pending_chat_audio=Mock())
        calls, outputs, offset = [], [], 0
        script = iter(rounds if native else (["__API_NOT_SUPPORT_TOOLS__"], *rounds))

        async def complete(messages, system, tools):
            nonlocal offset
            calls.append((tools, json.dumps(messages)))
            for chunk in next(script):
                offset += 1
                yield chunk
            offset += 1  # Distinguish a complete-looking prefix from end of stream.

        with patch("jikimao_server.companion_tools.take_watch_frame", return_value=None):
            events = BasicMemoryAgent._openai_tool_interaction_loop(
                state, [], TOOLS, llm=NS(chat_completion=complete)
            )
            async for item in events:
                outputs.append((offset, item))
        return executor.run_single_tool, calls, outputs

    async def test_original_detector_finds_embedded_objects_but_the_loop_does_not_dispatch_them(self):
        example = "<think>\n" + CALL + "\n</think>\n" + ANSWER
        detector = StreamJSONDetector()
        self.assertEqual(detector.process_chunk(example), [REQUEST])
        tool, calls, outputs = await self.replay(list(example))
        tool.assert_not_awaited()
        self.assertEqual(len(calls), 2)
        self.assertTrue("".join(o for _, o in outputs).endswith(ANSWER))

    async def test_examples_and_explanations_never_dispatch(self):
        fence = chr(96) * 3
        for example in (
            "[analysis]" + CALL + "[/analysis]", "<think>" + CALL,
            "<think><analysis>" + CALL + "</analysis></think>",
            "<|channel|>analysis<|message|>" + CALL + "<|end|>",
            "下面仅是示例。\n" + CALL, "【日】見本だよ。\n【中】这是示例。\n" + CALL,
            fence + "json\n" + CALL + "\n" + fence, CALL + "\nこれは例です。",
            "[" + CALL + "]", '{"example":' + CALL + "}", CALL + "\n" + CALL,
            "<think>draft</think>" + CALL + "\nExample only",
            '{"mcp_server":"local","tool":"fixture","arguments":' + CALL,
        ):
            with self.subTest(text=example):
                tool, _, _ = await self.replay(list(example))
                tool.assert_not_awaited()

    async def test_dedicated_object_waits_for_eof_then_resumes(self):
        tool, calls, outputs = await self.replay(list(CALL), [ANSWER])
        tool.assert_awaited_once_with("fixture", "prompt_tool_0", {})
        self.assertEqual([entry[0] for entry in calls], [TOOLS, None, None])
        self.assertIn("fixture result", calls[-1][1])
        self.assertEqual(outputs[0][0], len(CALL) + 2)
        self.assertEqual([v["status"] for _, v in outputs if isinstance(v, dict)],
                         ["running", "completed"])
        self.assertEqual([v for _, v in outputs if isinstance(v, str)], [ANSWER])

    async def test_native_and_legacy_argument_forms_include_escaped_and_nested_data(self):
        args = {"phrase": '猫 " } <think>literal</think>', "nested": {"list": ["{", 2, True]}}
        for value in (args, json.dumps(args, ensure_ascii=False), {}):
            obj = json.dumps({**REQUEST, "arguments": value}, ensure_ascii=False)
            tool, _, _ = await self.replay([" \n", *obj, "\n "], [ANSWER])
            tool.assert_awaited_once_with("fixture", "prompt_tool_0", args if value else {})

    async def test_stripping_thoughts_cannot_turn_mixed_text_into_a_call(self):
        actual = json.dumps({**REQUEST, "arguments": {"visible": True}})
        for parts in (["<thi", "nk>", CALL, "</think>\n", actual],
                      [actual, "<think>example</think>"], [actual[:5], "<think/>", actual[5:]]):
            tool, _, _ = await self.replay(parts)
            tool.assert_not_awaited()

    async def test_invalid_envelopes_and_invalid_argument_types_never_dispatch(self):
        for sample in (
            '{"mcp_server":"local","tool":"fixture","tool":"fixture","arguments":"{}"}',
            json.dumps({**REQUEST, "tool": "unoffered"}),
            json.dumps({**REQUEST, "mcp_server": "wrong"}),
            json.dumps({**REQUEST, "explanation": "illustration"}),
            json.dumps({"tool": "fixture", "arguments": "{}"}),
            *(json.dumps({**REQUEST, "arguments": item})
              for item in (None, 1, [], "[]", "not-json", '{"a":1,"a":2}', '{"a":NaN}')),
        ):
            with self.subTest(text=sample):
                tool, _, _ = await self.replay([sample])
                tool.assert_not_awaited()

    async def test_bilingual_prefetch_and_memory_only_receive_the_following_dialogue(self):
        from jikimao_server.agent.bilingual import render

        draft = "【日】下書きだよ。\n【中】这是草稿。\n"
        fence = chr(96) * 3
        for prefix in ("<think>" + CALL + draft + "</think>\n",
                       fence + "json\n" + CALL + "\n" + draft + fence + "\n"):
            tool, _, events = await self.replay(list(prefix + ANSWER))
            tool.assert_not_awaited()

            async def chunks():
                for _, text in events:
                    yield text

            actor = NS(_live2d_model=None, _add_message=Mock())
            rendered = [item async for item in render(chunks(), actor, {}, None)]
            self.assertEqual([item[0].text for item in rendered if not isinstance(item, dict)],
                             ["できたよ。"])
            self.assertFalse(any("下書き" in item.get("text", "") for item in rendered if isinstance(item, dict)))
            actor._add_message.assert_called_once_with(ANSWER.strip(), "assistant")

    async def test_ordinary_tagged_response_remains_incremental(self):
        pieces = ["[joy]【日】見て！\n", "【中】快看！\n"]
        tool, _, outputs = await self.replay(pieces)
        tool.assert_not_awaited()
        self.assertEqual(outputs, [(2, pieces[0]), (3, pieces[1])])

    async def test_non_text_events_cannot_be_removed_to_form_a_valid_call(self):
        event = {"type": "text_delta", "text": "example"}
        for parts in ([event, CALL], [CALL, event], [CALL[:10], event, CALL[10:]]):
            tool, _, _ = await self.replay(parts)
            tool.assert_not_awaited()

    async def test_multiple_prompt_rounds_do_not_carry_json_state(self):
        tool, calls, _ = await self.replay([CALL], [CALL], [ANSWER])
        self.assertEqual(tool.await_count, 2)
        self.assertEqual(len(calls), 4)

    async def test_native_tools_and_text_still_use_the_native_protocol(self):
        call = ToolCallObject.from_dict({
            "id": "native-1", "type": "function", "index": 0,
            "function": {"name": "fixture", "arguments": '{"n":3}'},
        })
        tool, calls, events = await self.replay([[call]], [ANSWER], native=True)
        tool.assert_awaited_once_with("fixture", "native-1", {"n": 3})
        self.assertEqual([v[0] for v in calls], [TOOLS, TOOLS])
        self.assertEqual(events[-1][1], ANSWER)
        inert, _, _ = await self.replay([CALL], native=True)
        inert.assert_not_awaited()
