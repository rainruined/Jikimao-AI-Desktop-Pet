"""Replay generated text, simulated tools and a silent speech queue offline."""
import asyncio
import base64
from contextlib import ExitStack, asynccontextmanager, nullcontext
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
import unittest
from unittest.mock import AsyncMock, Mock, patch
import wave

from jikimao_server import companion_open, companion_tools, conversation_language as language, jikimao_memory, tool_policy
from jikimao_server.agent.agents import basic_memory_agent as memory
from jikimao_server.conversations import conversation_utils, single_conversation as single
from jikimao_server.conversations import conversation_handler as handler
from jikimao_server.desktop_controls import commands, launch_intent
from jikimao_server.desktop_controls.commands import LocalCommand
from jikimao_server.desktop_controls.feedback import feedback, _DESKTOP_LINES
from jikimao_server.local_reply_language import local_reply
from jikimao_server.memory_scope import bind_role
from jikimao_server.mcpp.tool_executor import ToolExecutor
from jikimao_server.mcpp.types import ToolCallObject
from jikimao_server.utils import stream_audio


TOOL = "open_url"
TOOLS = [{"type": "function", "function": {"name": TOOL}}]
PAIR = ("フォルダー、開いたよ。", "文件夹打开啦。")
QUESTION = "最小的质数是多少？"
ANSWER = "【日】二だよ。\n【中】是二。"
WAIT = "【日】ちょっと待ってね。\n【中】等一下哦。"
OWNER_TURN = companion_tools.owner_turn
DIRECT = companion_tools.direct_local_action
QUESTION_FOR = companion_tools.followup_question


def call(name=TOOL):
    return ToolCallObject.from_dict({"id": "example", "type": "function", "index": 0,
                                     "function": {"name": name, "arguments": '{"url":"private-argument"}'}})


class Replay:
    model = "fixture"
    base_url = "http://fixture.invalid"

    def __init__(self):
        self.rounds, self.calls = [], []

    @asynccontextmanager
    async def pinned(self):
        yield self

    async def chat_completion(self, messages, system, tools=None):
        self.calls.append((messages, system, tools))
        for piece in self.rounds.pop(0):
            if isinstance(piece, Exception):
                raise piece
            yield piece


class DesktopAnswer(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        use = stack.enter_context
        tmp = Path(use(TemporaryDirectory()))
        use(patch.object(commands, "_ALIAS_FILE", tmp / "aliases.json"))
        use(patch.object(launch_intent, "_VOICE_FILE", tmp / "spoken.json"))
        use(patch.dict(os.environ, JIKIMAO_MEMORY_DIR=str(tmp / "memory"), JIKIMAO_HISTORY_DIR=str(tmp / "chat"),
                       JIKIMAO_MEMORY_FILE="", JIKIMAO_ANIME_MEMORY_FILE="", JIKIMAO_DEV_PREVIEW="0"))
        use(patch.object(memory, "OpenAICompatibleAsyncLLM", Replay))
        use(patch.object(memory.BasicMemoryAgent, "_refresh_long_term_memory",
                         lambda agent, *a, **k: setattr(agent, "_system", agent._base_system)))
        self.owner = use(patch.object(companion_tools, "owner_turn", return_value=nullcontext()))
        use(patch.object(companion_tools, "for_turn", side_effect=lambda offered: offered))
        use(patch.object(companion_tools, "local_choice_labels", return_value=""))
        self.direct = use(patch.object(companion_tools, "direct_local_action", AsyncMock(return_value=None)))
        self.question = use(patch.object(companion_tools, "followup_question", return_value=""))
        use(patch.object(single.jikimao_reminders, "bump_owner_turn"))
        use(patch.object(single.jikimao_idle_peek, "note_activity"))
        use(patch.object(single.jikimao_audio_input, "schedule_transcript_backfill"))
        use(patch.object(jikimao_memory, "start_daily_summary"))
        async def playback_ack(*args, on_registered, **kwargs):
            await on_registered()
            return True

        use(patch.object(conversation_utils.message_handler, "wait_for_response", playback_ack))
        use(patch.object(conversation_utils.jikimao_voiceprint, "note_pet_playback_done"))
        self.store = use(patch.object(single, "store_message", return_value=42))
        self.llm = Replay()
        manager = NS(get_formatted_tools=lambda _: TOOLS, get_tool=lambda _: NS(related_server="local"))
        executor = ToolExecutor(None, manager)
        self.run_tool = executor.run_single_tool = AsyncMock(return_value=(False, "已打开网站 docs.example。", {}, []))
        self.model = NS(extract_emotion=lambda tag: [tag])
        self.agent = memory.BasicMemoryAgent(self.llm, "【日】台词【中】翻译", self.model, use_mcpp=True,
                                            tool_manager=manager, tool_executor=executor)
        self.ctx = NS(character_config=NS(conf_uid="demo", human_name="demo", character_name="cat", avatar=""),
                      mcp_client=NS(), history_uid="fixture", asr_engine=None, translate_engine=None,
                      tts_engine=NS(language="zh", async_generate_audio=AsyncMock(return_value=None), remove_file=Mock()),
                      agent_engine=self.agent, live2d_model=self.model)
        self.events = []

    async def turn(self, phrase, lang="default", **metadata):
        async def send(data):
            self.events.append(json.loads(data))
        with bind_role(self.ctx.character_config.conf_uid):
            language.save_language(language.ConversationLanguage(language=lang))
        result = await single.process_single_conversation(self.ctx, send, "demo", phrase, metadata=metadata)
        self.assertFalse([e for e in self.events if e["type"] == "error"])
        return result

    async def test_spoken_local_action_and_answer_are_one_turn_and_one_history_pair(self):
        self.direct.return_value, self.question.return_value = PAIR, QUESTION
        self.llm.rounds = [list(ANSWER)]
        text = "打开文件夹，顺便告诉我" + QUESTION
        with (TemporaryDirectory() as tmp, patch.object(stream_audio, "jikimao_voiceprint"),
              patch.object(stream_audio, "jikimao_desktop_audio")):
            path = Path(tmp) / "fixture.wav"
            with wave.open(str(path), "wb") as wav:
                wav.setparams((1, 2, 16000, 0, "NONE", "fixture"))
                wav.writeframes(b"\x80\x00\x80\xff" * 1600)
            self.ctx.tts_engine.async_generate_audio.return_value = str(path)
            result = await self.turn(text, user_audio_b64="unused-voice")
        self.direct.assert_awaited_once()
        self.run_tool.assert_not_awaited()
        self.assertEqual(result, "フォルダー、開いたよ。\n文件夹打开啦。\n二だよ。\n是二。")
        self.assertEqual([v.kwargs["content"] for v in self.store.call_args_list], [text, result])
        self.assertEqual([v["role"] for v in self.agent._memory], ["user", "assistant"])
        self.assertIn(ANSWER, self.agent._memory[-1]["content"])
        self.assertIn("文件夹打开啦", self.agent._memory[-1]["content"])
        (messages, _, tools), = self.llm.calls
        self.assertIn(QUESTION, str(messages))
        self.assertNotIn("unused-voice", str(messages))
        self.assertNotIn("打开文件夹", str(messages))
        self.assertIsNone(tools)
        spoken = [item.kwargs["text"] for item in self.ctx.tts_engine.async_generate_audio.await_args_list]
        self.assertEqual(spoken, ["文件夹打开啦。", "是二。"])
        events = [e for e in self.events if e["type"] == "audio"]
        self.assertEqual([e["display_text"]["text"].splitlines()[0] for e in events], spoken)
        self.assertTrue(all(base64.b64decode(e["audio"]).startswith(b"RIFF") for e in events))
        self.assertLess(self.events.index(events[-1]), next(i for i, e in enumerate(self.events)
                                                          if e["type"] == "backend-synth-complete"))

    async def test_single_language_keeps_its_answer_and_memory(self):
        self.ctx.tts_engine.language = "en"
        self.direct.return_value, self.question.return_value = PAIR, QUESTION
        self.llm.rounds = [["The smallest ", "prime is two."]]
        text = await self.turn("打开示例，" + QUESTION, "en")
        self.assertEqual(text, "The folder is open. The smallest prime is two.")
        self.assertEqual(self.agent._memory[-1]["content"], text)
        self.assertEqual(self.ctx.tts_engine.async_generate_audio.await_count, 2)

    async def test_real_owner_turn_splits_the_question_and_executes_only_the_browser_request(self):
        # Unified LLM-first: owner_turn does not hijack via direct_local_action; chat LLM handles both tool + answer.
        self.owner.side_effect, self.direct.side_effect, self.question.side_effect = OWNER_TURN, DIRECT, QUESTION_FOR
        self.llm.rounds = [[[call("open_app")]], [ANSWER]]
        text = await self.turn("打开浏览器，顺便告诉我" + QUESTION)
        self.run_tool.assert_awaited_once()
        self.assertIn("是二。", text)

    async def test_real_browser_and_typing_commands_are_reported_without_repeating_the_literal(self):
        # Unified LLM-first: desktop commands are dispatched through tool calls rather than local regex hijack.
        self.owner.side_effect, self.direct.side_effect, self.question.side_effect = OWNER_TURN, DIRECT, QUESTION_FOR
        with patch.object(tool_policy, "permissions", return_value=tool_policy.Permissions(windows=True, keyboard=True)):
            for question in ("切到 Edge 的第二个标签页", "打开 B 站上第三个视频", "输入“示例文字”"):
                self.llm.rounds = [[[call()]], ["Done."]]
                result = await self.turn(question, "en")
                self.assertEqual(result, "Done.")
        self.assertEqual(self.run_tool.await_count, 3)

    async def test_interrupted_followup_cannot_overwrite_the_previous_turn(self):
        self.agent._memory = [{"role": "assistant", "content": ANSWER}]
        self.direct.return_value, self.question.return_value = PAIR, QUESTION
        started = asyncio.Event()

        async def wait_for_text(*args, **kwargs):
            started.set()
            await asyncio.Event().wait()
            yield ANSWER

        self.llm.chat_completion = wait_for_text
        task = asyncio.create_task(self.turn("打开文件夹，顺便告诉我" + QUESTION))
        try:
            await asyncio.wait_for(started.wait(), timeout=3)
            self.agent.handle_interrupt(PAIR[1])
            self.assertEqual(self.agent._memory[0]["content"], ANSWER)
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def test_native_parallel_and_repeated_calls_dispatch_once_and_preserve_final_answer(self):
        # Multi-step tool loop supports tool chaining and preserves the final spoken answer.
        self.llm.rounds = [[WAIT, [call()]], [*ANSWER]]
        text = await self.turn("这边帮我查一下")
        self.assertIn("是二。", text)
        self.run_tool.assert_awaited_once()
        self.assertEqual(len(self.llm.calls), 2)
        self.assertNotIn("private-argument", str(self.agent._memory))
        self.assertEqual([e["status"] for e in self.events if e["type"] == "tool_call_status"],
                         ["running", "completed"])

    async def test_empty_hidden_answer_after_preamble_uses_spoken_receipt(self):
        self.llm.rounds = [[WAIT, [call()]], ["<think>hidden</think>"]]
        result = await self.turn("请访问示例网页")
        self.assertIn("我让浏览器打开网页啦。", result)
        self.assertIn("我让浏览器打开网页啦。", self.agent._memory[-1]["content"])
        self.assertNotIn("hidden", result)
        self.run_tool.assert_awaited_once()

    async def test_prompt_mode_provider_dropout_still_reports_the_action(self):
        action = json.dumps({"mcp_server": "local", "tool": TOOL, "arguments": {"url": "private-argument"}})
        self.llm.rounds = [["__API_NOT_SUPPORT_TOOLS__"], list(action), [RuntimeError("private-failure")]]
        result = await self.turn("访问示例网页", "zh")
        self.assertEqual(result, "我让浏览器打开网页啦。")
        self.assertNotIn("private-", str(self.events))
        self.run_tool.assert_awaited_once()

    async def test_claude_text_delta_and_website_result_without_resending_audio_or_images(self):
        self.llm.rounds = [[{"type": "tool_use_complete", "data": {
            "name": TOOL, "id": "tool1", "input": {"url": "private-argument"},
        }}], [{"type": "text_delta", "text": "I asked the browser "},
              {"type": "text_delta", "text": "to open it."}]]
        with (patch.object(memory, "ClaudeAsyncLLM", Replay), patch.object(memory, "chat_accepts_audio", return_value=True)):
            result = await self.turn("请访问示例网页", "en", user_audio_b64="mock-audio")
        self.assertEqual(result, "I asked the browser to open it.")
        self.assertIn("mock-audio", str(self.llm.calls[0]))
        self.assertNotIn("mock-audio", str(self.llm.calls[-1]))
        self.run_tool.assert_awaited_once()
        self.assertEqual(len(self.llm.calls), 2)

    async def test_tool_error_never_retries_or_recites_an_exception(self):
        self.run_tool.side_effect = RuntimeError("private-error")
        self.llm.rounds = [[[call()]]]
        result = await self.turn("访问示例网页", "zh")
        self.assertIn("确认操作结果", result)
        self.assertNotIn("private-error", str(self.events))
        self.run_tool.assert_awaited_once()
        self.assertEqual(len(self.llm.calls), 1)

    async def test_pending_site_asks_for_confirmation_without_claiming_success(self):
        text = "要打开 docs.example 吗？"
        self.run_tool.return_value = False, text, {"pending": True, "ui_message": text}, []
        self.llm.rounds = [[[call()]]]
        result = await self.turn("访问示例网页", "ko")
        self.assertIn("docs.example", result)
        self.assertIn("열까요", result)
        self.assertNotIn("45", result)
        self.assertEqual(len(self.llm.calls), 1)

    async def test_spoken_approval_opens_the_pending_target_locally_without_another_model_call(self):
        self.owner.side_effect, self.direct.side_effect, self.question.side_effect = OWNER_TURN, DIRECT, QUESTION_FOR
        with (bind_role(self.ctx.character_config.conf_uid),
              patch.object(tool_policy, "permissions", return_value=tool_policy.Permissions()),
              patch.object(companion_open, "_config", return_value={"trusted_domains": []}),
              patch.object(companion_open, "_launch", side_effect=lambda _web, _url, label: f"已打开{label}。") as launch):
            for index, phrase in enumerate(("Okay, you can open it.", "Yes, you pass.")):
                host = f"shop{index}.example"
                url = f"https://{host}/only-this?private=text"
                with OWNER_TURN(self.ctx, "打开那家店的官网", True):
                    pending = await companion_tools.invoke(self.ctx.mcp_client, "open_url", {"url": url})
                    self.assertTrue(pending["metadata"]["pending"])
                response = await self.turn(phrase, "en-zh", user_audio_b64="fixture")
                launch.assert_called_once_with(True, url, f"网站 {host}")
                launch.reset_mock()
                self.assertIn(host, response)
                self.assertNotRegex(response, r"45|private|[?？]|yes|cancel")
                self.assertFalse(self.llm.calls)
                self.run_tool.assert_not_awaited()

    async def test_direct_exception_does_not_dispatch_through_chat(self):
        self.direct.side_effect = OSError("private-diagnostic")
        result = await self.turn("打开应用", "zh")
        self.assertIn("确认操作结果", result)
        self.assertNotIn("private-diagnostic", str(self.events))
        self.assertFalse(self.llm.calls)

    async def test_interrupt_during_direct_or_model_dispatch_cannot_replay_the_audio(self):
        for direct in (True, False):
            started = asyncio.Event()

            async def effect(*args, **kwargs):
                started.set()
                await asyncio.Event().wait()

            state = {"audio_buf": object(), "has_spoken": False}
            self.direct.side_effect = effect if direct else None
            self.run_tool.side_effect = effect
            self.llm.rounds = [[[call("open_local_path")]]]
            with (patch.object(handler, "_active_turn_states", {"demo": state}),
                  patch.object(handler, "_recent_unspoken_turns", {}) as pending,
                  patch.object(handler.jikimao_voiceprint, "note_pet_interrupted"),
                  patch.object(handler.jikimao_desktop_audio, "note_pet_interrupted")):
                task = asyncio.create_task(self.turn("一段只有模型听懂的口语", _turn_state=state))
                try:
                    await asyncio.wait_for(started.wait(), timeout=3)
                    self.assertFalse(state["has_spoken"])
                    self.assertTrue(handler._standalone_control(state))
                    await handler.handle_individual_interrupt("demo", {"demo": task}, self.ctx, "")
                    self.assertNotIn("demo", pending)
                finally:
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
        self.run_tool.assert_awaited_once()

    async def test_plain_chat_after_a_non_match_still_allows_thinking_time_merging(self):
        state = {"audio_buf": object(), "has_spoken": False}
        self.llm.rounds = [[ANSWER]]
        await self.turn("想问个问题", _turn_state=state)
        self.assertFalse(handler._standalone_control(state))

    def test_browser_and_keyboard_results_are_localized_offline(self):
        for text in [*_DESKTOP_LINES, "已请求打开当前网页的第 2 个视频。", "当前可见区域只有 1 个视频，无法打开第 2 个。"]:
            ja, zh = feedback(LocalCommand("browser_control"), {"type": "text", "text": text})
            self.assertEqual(zh, text)
            self.assertRegex(ja, "[ぁ-ん]")
            self.assertRegex(local_reply(ja, zh, "ko"), "[가-힣]")
            self.assertNotIn("check the result on your desktop", local_reply(ja, zh, "en"))
        for result, expected in (("已输入文字，未按发送键。", "送信はしてない"),
                                 ("已输入文字并按下指定发送键，请在目标窗口核对。", "送信キーを押した"),
                                 ("聊天输入框已有草稿，未输入或发送。", "送信もしてない")):
            pair = feedback(LocalCommand("type_text"), {"type": "error" if "草稿" in result else "text", "text": result})
            self.assertIn(expected, pair[0])
