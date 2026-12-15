"""Integration across catalog, turn policy, per-client confirmation and gallery."""
import asyncio
from contextlib import ExitStack
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace as NS
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

from jikimao_server import companion_tools as tools, companion_images as images
from jikimao_server import companion_open as desktop, jikimao_reminders as reminders
from jikimao_server.memory_scope import bind_role
from jikimao_server.mcpp.mcp_client import MCPClient
from jikimao_server.mcpp.server_registry import ServerRegistry
from jikimao_server.mcpp.tool_adapter import ToolAdapter
from jikimao_server.mcpp.tool_executor import ToolExecutor
from jikimao_server.mcpp.tool_manager import ToolManager
from jikimao_server.model_policy import GEMINI_API


class Tools(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        stack.enter_context(patch.dict(os.environ, {"JIKIMAO_MEMORY_DIR": str(root / "memory")}))
        stack.enter_context(patch.object(images, "GALLERY_DIR", root / "art"))
        self.run = stack.enter_context(patch.object(desktop, "_launch", return_value="已打开测试目标。"))
        stack.enter_context(patch.object(desktop, "_config", return_value={
            "trusted_domains": ["github.com"], "apps": {},
            "search_sites": {"bilibili": "https://search.bilibili.com/all?keyword={q}"},
            "search_aliases": {"b站": "bilibili"},
        }))
        path = root / "mcp_servers.json"
        catalog = Path(__file__).resolve().parents[3] / "tools" / "preview_tools.py"
        path.write_text(json.dumps({"mcp_servers": {"jikimao": {
            "command": "no-subprocess", "args": ["-B", str(catalog)]}}}), encoding="utf-8")
        self.registry = ServerRegistry(path)
        self.client = MCPClient(self.registry)
        adapter = ToolAdapter(self.registry)
        _, refs = await adapter.get_server_and_tool_info(["jikimao"])
        self.assertEqual(set(refs), tools.MEMORY | tools.LOCAL_ACTIONS)
        self.openai, self.claude = adapter.format_tools_for_api(refs)
        self.executor = ToolExecutor(self.client, ToolManager(self.openai, self.claude, refs))
        self.cfg = NS(base_url=GEMINI_API, api_key="dummy-only")
        self.ctx = NS(mcp_client=self.client, agent_engine=NS(_llm=NS(client=self.cfg)))

    def scope(self, text, enabled=True):
        return tools.owner_turn(self.ctx, text, enabled)

    async def call(self, name, /, **args):
        events = [event async for event in self.executor.execute_tools(
            [{"id": "request", "name": name, "input": args}], "OpenAI")]
        self.assertEqual(events[0]["status"], "running")
        self.assertEqual(events[-1]["type"], "final_tool_results")
        self.assertTrue(events[1]["ui_message"])
        return events[1]

    async def test_watch_offer_is_limited_to_the_current_owner_request(self):
        for line in ("一起看", "一起看动画吧", "我们一起看番吧！", "陪我看动画", "打开一起看", "请你看看我的屏幕",
                     "一緒にアニメを見よう", "watch with me"):
            with self.scope(line):
                self.assertEqual({t["function"]["name"] for t in tools.for_turn(self.openai)},
                                 {"start_watching_screen"}, line)
                status = await self.call("start_watching_screen")
                self.assertEqual(status["status"], "completed")
                self.assertFalse(status.get("pending", False))
                self.assertIsNone(tools.take_watch_signal(NS(), "start_watching_screen"))
                self.assertIsNone(tools.take_watch_signal(self.client, "stop_watching_screen"))
                self.assertIs(tools.take_watch_signal(self.client, "start_watching_screen"), True)
                self.assertIsNone(tools.take_watch_signal(self.client, "start_watching_screen"))
                self.assertEqual((await self.call("start_watching_screen"))["status"], "error")
        for line in ("别看了", "停止一起看", "关掉屏幕共享", "画面共有をやめて"):
            with self.scope(line):
                self.assertEqual(tools.offered(line), {"stop_watching_screen"})
                self.assertEqual((await self.call("stop_watching_screen"))["status"], "completed")
                self.assertIs(tools.take_watch_signal(self.client, "stop_watching_screen"), False)
        for line in ("还记得我们上次一起看的吗？", "别打开一起看", "她刚才说一起看番吧", "一起看功能还在吗",
                     "翻翻以前的聊天，提到一起看屏幕时我说了什么？", "想一起看的电影是什么", "打开浏览器"):
            with self.scope(line):
                self.assertFalse(tools.offered(line) & tools.WATCH, line)
                self.assertEqual((await self.call("start_watching_screen"))["status"], "error")
        with self.scope("我们一起看番吧", False):
            self.assertEqual((await self.call("start_watching_screen"))["status"], "error")
        self.run.assert_not_called()

    async def test_multilingual_tool_loop_delivers_one_fresh_frame(self):
        from jikimao_server.agent.agents.basic_memory_agent import BasicMemoryAgent
        from jikimao_server.mcpp.types import ToolCallObject
        from unittest.mock import AsyncMock, Mock

        frame = "data:image/jpeg;base64,ZmFrZQ=="
        take = Mock(side_effect=[frame, None])
        control = NS(uid="test", sharing=False, execute=AsyncMock(return_value="visible"), take_frame=take)
        state = NS(prompt_mode_flag=False, _tool_executor=self.executor, _system="fixture",
                   _commit_pending_chat_audio=Mock(), _add_message=Mock())
        seen = []

        async def complete(messages, system, tools):
            seen.append(json.dumps(messages))
            if len(seen) == 1:
                yield [ToolCallObject.from_dict({
                    "index":0, "type":"function", "id":"turn-1",
                    "function":{"name":"start_watching_screen", "arguments":"{}"},
                })]
            else:
                yield "visible"

        for text in ("지금 모니터에 뭐가 보이는지 알려줄래?", "画面をさ、そっちで開いてくれよ。"):
            with tools.owner_turn(self.ctx, text, True, client_uid="test", watch_control=control):
                available = {v["function"]["name"] for v in tools.for_turn(self.openai)}
                self.assertEqual(available & tools.WATCH, {"start_watching_screen"})
        with tools.owner_turn(self.ctx, "¿Puedes echarle un vistazo a mi pantalla?", True,
                              audio=True, client_uid="test", watch_control=control):
            inputs = [{"role":"user", "content":[{"type":"text","text":"fixture"},
                                                  {"type":"input_audio","input_audio":{"data":"wav"}}]}]
            stream = BasicMemoryAgent._openai_tool_interaction_loop(
                state, inputs, tools.for_turn(self.openai), llm=NS(chat_completion=complete))
            events = [e async for e in stream]
            self.assertIsNone(tools.take_watch_frame())
            self.assertEqual((await self.call("start_watching_screen"))["status"], "error")
        control.execute.assert_awaited_once_with("start_watching_screen")
        self.assertEqual(events[-1], "visible")
        self.assertNotIn(frame, json.dumps(events))
        self.assertNotIn(frame, seen[0])
        self.assertIn(frame, seen[1])
        self.assertNotIn("input_audio", seen[1])
        state._add_message.assert_called_once_with("visible", "assistant")

    async def test_semantic_watch_does_not_grant_external_or_stale_actions(self):
        from unittest.mock import AsyncMock
        control = NS(uid="here", sharing=False, execute=AsyncMock(return_value="visible"))
        for line in ("我说过你帮我看看吗", "不要帮我开屏幕", "她说帮我看看", "帮我看看这段代码",
                     "打开浏览器", "打开屏幕录制", "機能の説明をして", "早上好", "翻译「見て」"):
            with tools.owner_turn(self.ctx, line, True, client_uid="here", watch_control=control):
                self.assertEqual((await self.call("start_watching_screen"))["status"], "error", line)
        with tools.owner_turn(self.ctx, "Can you see what's on my monitor?", True,
                              client_uid="there", watch_control=control):
            self.assertEqual((await self.call("start_watching_screen"))["status"], "error")
        with tools.owner_turn(self.ctx, "Could you check my monitor?", True,
                              client_uid="here", watch_control=control):
            with self.scope("next"):
                pass
            self.assertEqual((await self.call("start_watching_screen"))["status"], "error")
        control.execute.assert_not_awaited()

    async def test_voice_invitation_starts_once_and_waits_for_client_capture_state(self):
        from unittest.mock import AsyncMock
        from jikimao_server.conversations import single_conversation as single
        from jikimao_server import jikimao_watch_memory as watch, websocket_handler as ws

        outputs = []

        async def send(data):
            outputs.append(json.loads(data))

        async def chat(batch):
            # A fabricated completion cannot be treated as a local invocation.
            yield {"type": "tool_call_status", "tool_name": "start_watching_screen", "status": "completed"}
            fn = "stop_watching_screen" if batch.texts[0].content == "停止一起看" else "start_watching_screen"
            yield await self.call(fn)

        self.ctx.agent_engine.chat = chat
        self.ctx.character_config = NS(conf_uid="jikimao_001", human_name="me", character_name="test", avatar="")
        self.ctx.history_uid = ""
        self.ctx.asr_engine = self.ctx.tts_engine = self.ctx.translate_engine = self.ctx.live2d_model = None
        with ExitStack() as stack:
            stack.enter_context(patch.object(watch, "_sessions", {}))
            stack.enter_context(patch.object(watch, "ENABLED", True))
            audio = stack.enter_context(patch.object(watch, "jikimao_desktop_audio"))
            stack.enter_context(patch.object(single.jikimao_reminders, "bump_owner_turn"))
            stack.enter_context(patch.object(single, "finalize_conversation_turn", AsyncMock()))
            stack.enter_context(patch.object(single, "process_agent_output", AsyncMock(return_value="")))
            stack.enter_context(patch.object(watch.jikimao_anime_memory, "schedule_record_session"))
            socket = AsyncMock()
            handler = ws.WebSocketHandler(None)
            uid = "watch-invite"
            try:
                await single.process_single_conversation(self.ctx, send, uid, "我们一起看番吧",
                                                         metadata={"speaker": "owner"})
                self.assertEqual([e["on"] for e in outputs if e["type"] == "jikimao-screen"], [True])
                self.assertFalse(watch.is_shared(uid))
                audio.touch.assert_not_called()
                await handler._handle_jikimao_watch_state(socket, uid, {"on": True})
                self.assertTrue(watch.is_shared(uid))
                audio.touch.assert_called_once()
                await single.process_single_conversation(self.ctx, send, uid, "停止一起看")
                self.assertEqual([e["on"] for e in outputs if e["type"] == "jikimao-screen"], [True, False])
                self.assertFalse(watch.is_shared(uid))
                await single.process_single_conversation(self.ctx, send, uid, "我们一起看番吧",
                                                         metadata={"speaker": "stranger"})
                self.assertEqual([e["on"] for e in outputs if e["type"] == "jikimao-screen"], [True, False])
            finally:
                watch.cleanup_client(uid)

    async def test_pure_greetings_omit_tool_payload_but_qualified_requests_still_dispatch(self):
        for line in ("早上好！", "ただいま", "Thanks", "我回来啦"):
            with self.scope(line):
                self.assertEqual(tools.for_turn(self.openai), [])
                self.assertEqual(tools.for_turn(self.claude), [])
        with self.scope("早上好，帮我打开计算器"):
            names = {t["name"] for t in tools.for_turn(self.claude)}
            self.assertIn("open_app", names)
            self.assertNotIn("forget_memory", names)

    async def test_distinguish_memory_lapses_from_explicit_archive_commands(self):
        keyword = "云朵奶茶"
        for sentence in ("我已经忘记云朵奶茶了", "我忘记了云朵奶茶的配方", "你忘记云朵奶茶了吗？",
                         "别忘了删除云朵奶茶", "如果我忘记云朵奶茶怎么办", "她说请忘掉云朵奶茶",
                         "如何删除云朵奶茶", "Don't forget 云朵奶茶", "I forget 云朵奶茶",
                         "云朵奶茶のこと忘れてた", "千万别把云朵奶茶的记忆删除"):
            with self.subTest(sentence=sentence), self.scope(sentence):
                self.assertNotIn("forget_memory", tools.offered(sentence))
                self.assertFalse(tools.allow_forget(self.client, keyword))
        for sentence in ("请忘记云朵奶茶", "把云朵奶茶忘了吧", "请你帮我把云朵奶茶这件事归档",
                         "不要再记云朵奶茶了", "Please forget 云朵奶茶", "云朵奶茶を忘れてください"):
            with self.subTest(sentence=sentence), self.scope(sentence):
                self.assertIn("forget_memory", tools.offered(sentence))
                self.assertTrue(tools.allow_forget(self.client, keyword))
                self.assertFalse(tools.allow_forget(self.client, "忘记"))
                self.assertFalse(tools.allow_forget(self.client, "其他茶"))

    async def test_plain_chat_and_non_owner_never_dispatch(self):
        # A direct invitation offers only a watch transition. Casual mentions
        # of watching together still have no desktop or sharing actions.
        for line in ("我喜欢和你一起看动画", "等我下班后再一起看动画吧", "我们上次一起看了什么？"):
            with self.scope(line):
                self.assertEqual({t["function"]["name"] for t in tools.for_turn(self.openai)}, {"remember"})
        for text, enabled in [("打开软件", False), ("今天天气怎么样", True),
                              ("不要打开网页", True), ("别帮我打开软件", True)]:
            with self.scope(text, enabled):
                self.assertEqual((await self.call("open_url", url="https://github.com"))["status"], "error")
        self.assertEqual((await self.call("open_url", url="https://github.com"))["status"], "error")
        self.run.assert_not_called()

    def test_image_intents_do_not_confuse_replay_and_generation(self):
        for sentence in ["这张图给我再看看", "请把你刚才画的图给我看看", "上一幅画我想再看一遍"]:
            self.assertIn("show_last_image", tools.offered(sentence))
            self.assertNotIn("generate_image", tools.offered(sentence))
        for sentence in ["给我画一张海边的照片", "再来一张", "帮我生成一张图", "猫の絵を描いて"]:
            self.assertIn("generate_image", tools.offered(sentence))
            self.assertFalse(tools.wants_last_image(sentence))
        for sentence in ["别给我看图", "这集动画画面不错", "生图功能还在吧", "怎么打开这个软件"]:
            self.assertFalse(tools.offered(sentence) & tools.LOCAL_ACTIONS)
            self.assertFalse(tools.wants_last_image(sentence))

    async def test_search_and_app_intents_are_filtered_and_once(self):
        with self.scope("帮我在B站搜猫猫"):
            self.assertEqual((await self.call("search_web", query="猫猫", site="B站"))["status"], "completed")
            self.assertNotIn("猫猫", self.run.call_args.args[1])
            self.assertEqual((await self.call("search_web", query="猫猫", site="B站"))["status"], "error")
            self.assertEqual((await self.call("open_app", name="计算器", turn=99))["status"], "error")
        with patch.object(desktop, "_resolve_app", return_value="fake.exe"), self.scope("打开计算器"):
            self.assertEqual((await self.call("open_app", name="计算器"))["status"], "completed")
        self.assertEqual(self.run.call_count, 2)

    async def test_same_turn_and_other_client_cannot_approve(self):
        with self.scope("请打开网页"):
            result = await self.call("open_url", url="https://example.org")
            self.assertTrue(result["pending"])
            self.assertIn("example.org", result["ui_message"])
            self.assertEqual((await self.call("confirm_pending_action"))["status"], "error")
            other = MCPClient(self.registry)
            self.assertEqual((await tools.invoke(other, "open_url", {"url": "https://github.com"}))
                             ["content_items"][0]["type"], "error")
        with self.scope("打开吧"):
            self.assertNotIn("open_url", {t["name"] for t in tools.for_turn(self.claude)})
            self.assertEqual((await self.call("confirm_pending_action"))["status"], "completed")
        self.run.assert_called_once()
        self.assertEqual(self.run.call_args.args[1].rstrip("/"), "https://example.org")

    async def test_unrelated_turn_invalidates_pending_and_role_switch_isolated(self):
        with self.scope("打开网页"):
            await self.call("open_url", url="https://example.org")
        with self.scope("我还没决定"):
            pass
        with self.scope("好"):
            self.assertEqual((await self.call("confirm_pending_action"))["status"], "error")
        with self.scope("打开网页"):
            await self.call("open_url", url="https://example.org")
        with bind_role("fish"), self.scope("好"):
            self.assertEqual((await self.call("confirm_pending_action"))["status"], "error")
        self.run.assert_not_called()

    async def test_current_provider_snapshot_and_no_repeat_image_charges(self):
        with patch.object(images, "generate_image", return_value="已保存") as render:
            with self.scope("帮我画一张海边日落"):
                self.cfg.api_key = "changed"
                event = await self.call("generate_image", prompt="beach")
                self.assertEqual(event["status"], "completed")
                self.assertNotIn("dummy-only", json.dumps(event))
                self.assertEqual((await self.call("generate_image", prompt="sea"))["status"], "error")
            render.assert_awaited_once()
            self.assertEqual(render.await_args.kwargs["api_key"], "dummy-only")
            self.assertEqual(render.await_args.kwargs["base_url"], GEMINI_API)
            self.ctx.agent_engine._llm.client = NS(base_url="https://example.invalid/v1", api_key="new-service")
            with self.scope("再生成一张图"):
                await self.call("generate_image", prompt="clouds")
            self.assertEqual(render.await_args.kwargs["api_key"], "new-service")
            self.assertEqual(render.await_args.kwargs["base_url"], "https://example.invalid/v1")

    async def test_image_errors_do_not_announce_success(self):
        with self.scope("给我画一张图"):
            event = await self.call("generate_image", prompt="beach", api_key="untrusted")
            self.assertEqual(event["status"], "error")
        with self.scope("再看一眼上一张图"):
            event = await self.call("show_last_image")
            self.assertEqual(event["status"], "error")
            self.assertNotIn("画好了", event["ui_message"])

    async def test_reminder_per_role_and_only_consumed_once(self):
        with patch.object(reminders.time, "time", return_value=1000):
            with self.scope("两分钟后提醒我喝水"):
                self.assertEqual((await self.call("set_reminder", minutes=2, message="喝水"))["status"], "completed")
            with self.scope("列出我的提醒"):
                event = await self.call("list_reminders")
                self.assertNotIn("喝水", event["ui_message"])
                self.assertIn("喝水", event["content"])
            with bind_role("other"):
                self.assertNotIn("喝水", reminders.manage_reminders("list_reminders"))
        with patch.object(reminders.time, "time", return_value=1121):
            self.assertEqual(len(reminders._pop_due_reminders()), 1)
            self.assertEqual(len(reminders._pop_due_reminders()), 0)

    async def test_reminder_cancellation_and_bounds(self):
        with self.scope("请设置提醒"):
            self.assertEqual((await self.call("set_reminder", minutes=1441, message="x"))["status"], "error")
        with self.scope("十分钟后提醒我去散步"):
            await self.call("set_reminder", minutes=10, message="散步")
        with self.scope("取消散步提醒"):
            self.assertIn("已取消", (await self.call("cancel_reminder", keyword="散步"))["ui_message"])
        self.assertNotIn("散步", reminders.manage_reminders("list_reminders"))

    async def test_stale_async_context_is_rejected(self):
        ready = asyncio.Event()

        async def later():
            await ready.wait()
            return await self.call("open_url", url="https://github.com")

        with self.scope("打开网页"):
            worker = asyncio.create_task(later())
        ready.set()
        self.assertEqual((await worker)["status"], "error")
        self.run.assert_not_called()
