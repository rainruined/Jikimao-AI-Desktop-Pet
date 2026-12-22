"""Direct API wiring and privacy tests. All transports are simulated."""
import asyncio
from contextlib import ExitStack
import inspect
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace as Obj
import unittest
from unittest.mock import AsyncMock, Mock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
import httpx
from openai import APIStatusError

from jikimao_server import backend_api as api, background_settings as prefs, task_budget
from jikimao_server.agent.agents.basic_memory_agent import BasicMemoryAgent
from jikimao_server.agent.input_types import BatchInput, TextData, TextSource
from jikimao_server.agent.stateless_llm import openai_compatible_llm as llm
from jikimao_server.jikimao_api import init_jikimao_api_routes
from jikimao_server.jikimao_memory import add_fact, memory_block
from jikimao_server.model_policy import GEMINI_API, GEMINI_FLASH, GEMINI_DEEP, GEMINI_LITE, XAI_API
from jikimao_server.owner_identity import OwnerIdentity, save_identity


class Stream:
    def __init__(self, *chunks):
        self.chunks = chunks
        self.close = AsyncMock()

    async def __aiter__(self):
        for delta in self.chunks:
            if isinstance(delta, BaseException):
                raise delta
            yield Obj(choices=[Obj(delta=delta, finish_reason=getattr(delta, "finish", None))] if delta else [])


class DirectTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        stack.enter_context(patch.dict(os.environ))
        for key in list(os.environ):
            if key.startswith("JIKIMAO_"):
                del os.environ[key]
        os.environ.update(JIKIMAO_MEMORY_DIR=str(self.root), JIKIMAO_DEV_PREVIEW="1",
                          JIKIMAO_PROVIDER="gemini", JIKIMAO_SETTINGS_FILE=str(self.root / "settings.json"),
                          JIKIMAO_BUDGET_DB=str(self.root / "counts.sqlite3"))
        stack.enter_context(patch.object(api, "_configured"))
        stack.enter_context(patch.object(prefs, "_active", {}))
        api.configure_backend(GEMINI_API, "test-only", GEMINI_FLASH, background=True)
        self.bot = object.__new__(llm.AsyncLLM)
        self.bot.base_url, self.bot.model = GEMINI_API, GEMINI_FLASH
        self.bot.temperature, self.bot.support_tools = 0.7, True
        self.create = AsyncMock()
        self.bot.client = Obj(api_key="test-only", chat=Obj(completions=Obj(create=self.create)))

    async def collect(self):
        return [x async for x in self.bot.chat_completion([{"role":"user", "content":"hello"}])]

    def test_settings_change_the_actual_route_and_only_store_two_identity_fields(self):
        app = FastAPI()
        app.include_router(init_jikimao_api_routes(Obj()))
        with TestClient(app) as client:
            identity = "/api/jkm/owner-identity"
            self.assertEqual(client.post(identity, json={"address_as":"小舟", "secret":"no"}).status_code, 422)
            client.post(identity, json={"address_as":"小舟"}).raise_for_status()
            self.assertIn("小舟", memory_block())
            self.assertEqual(client.get(identity).json()["address_as"], "小舟")
            client.post(identity, json={}).raise_for_status()
            self.assertNotIn("小舟", memory_block())
            route = "/api/jkm/background"
            panel = client.get(route).json()
            self.assertEqual(panel["destination"], GEMINI_API)
            self.assertEqual(panel["initiative"], "low")
            self.assertFalse(panel["auto_cast"])
            self.assertEqual(panel["tasks"]["watch"]["model"], GEMINI_LITE)
            self.assertFalse(panel["tasks"]["review_search"]["model"])
            data = dict(profile="quality", limit=20, initiative="quiet", auto_cast=True,
                        tasks={k: {"limit":v["limit"], "model":""} for k,v in panel["tasks"].items()})
            client.post(route, json=data).raise_for_status()
            prefs.load_preferences()
            after = client.get(route).json()
            self.assertEqual(after["initiative"], "quiet")
            self.assertTrue(after["auto_cast"])
            self.assertEqual(after["tasks"]["anime_summary"]["model"], GEMINI_DEEP)
            self.assertEqual(after["tasks"]["watch"]["model"], GEMINI_FLASH)
            self.assertNotIn("test-only", json.dumps(after))
            self.assertNotIn("test-only", (self.root / "settings.json").read_text("utf-8"))

    def test_direct_mode_never_defaults_to_local_proxy_after_unchecking(self):
        for endpoint in (GEMINI_API, XAI_API, "https://example.invalid/v1"):
            api.configure_backend(endpoint, "test-only", "user", background=False)
            self.assertEqual(api.background_destination(), "")
            with self.assertRaises(ValueError):
                api.backend_api("watch")
        api.configure_backend(GEMINI_API, "", GEMINI_FLASH, background=True)
        with self.assertRaises(ValueError):
            api.backend_api("tap")

    def test_native_search_requires_opt_in_and_specific_auth(self):
        self.assertFalse(api.backend_api("review_search").url)
        route = api.backend_api("review_search", environ={"JIKIMAO_WATCH_AUTO_CAST":"1"})
        self.assertEqual(route.url, "https://generativelanguage.googleapis.com/v1beta/models/" + GEMINI_FLASH + ":generateContent")
        self.assertNotIn("Authorization", route.headers)
        self.assertEqual(route.headers["x-goog-api-key"], "test-only")
        self.assertNotIn("test-only", repr(route))
        api.configure_backend(XAI_API, "second", "grok-4.6", background=True)
        self.assertFalse(api.backend_api("review_search", environ={"JIKIMAO_WATCH_AUTO_CAST":"1"}).url)
        api.configure_backend(XAI_API, "second", "grok-4.7", background=True)
        self.assertFalse(api.backend_api("review_search", environ={"JIKIMAO_NATIVE_SEARCH": "1"}).url)

    async def test_effort_only_for_google_and_supported_model(self):
        route = api.backend_api("summary")
        options = json.loads(route.request(b'{"messages":[]}').data)
        self.assertEqual(options["reasoning_effort"], "low")
        payload = {"model": GEMINI_LITE}
        client = AsyncMock()
        await task_budget.post(client, "watch", route.url, json=payload)
        self.assertEqual(client.post.await_args.kwargs["json"]["reasoning_effort"], "minimal")
        await task_budget.post(client, "watch", XAI_API + "/chat/completions", json=payload)
        self.assertNotIn("reasoning_effort", client.post.await_args.kwargs["json"])
        self.assertNotIn("reasoning_effort", payload)

    async def test_role_delta_does_not_mask_first_token_timeout(self):
        first, second = Stream(None, Obj(content=None), asyncio.TimeoutError()), Stream(Obj(content="ok"))
        self.create.side_effect = [first, second]
        self.assertEqual(await self.collect(), ["ok"])
        self.assertEqual(self.create.await_count, 2)
        self.assertEqual(self.create.await_args.kwargs["reasoning_effort"], "low")
        first.close.assert_awaited_once()
        second.close.assert_awaited_once()

    async def test_bad_key_is_not_retried(self):
        response = httpx.Response(401, request=httpx.Request("POST", GEMINI_API))
        self.create.side_effect = APIStatusError("unauthorized", response=response, body={})
        await self.collect()
        self.create.assert_awaited_once()

    async def test_grok_first_timeout_is_visible_without_second_submission(self):
        self.bot.base_url, self.bot.model = XAI_API, "grok-4.7"
        stream = Stream(Obj(content=None), asyncio.TimeoutError())
        self.create.return_value = stream
        self.assertEqual(await self.collect(), ["模型响应超时，请稍后再试。"])
        self.create.assert_awaited_once()
        self.assertEqual(self.create.await_args.kwargs["reasoning_effort"], "low")
        self.assertEqual(self.create.await_args.kwargs["timeout"], llm.GROK_FIRST_CHUNK_TIMEOUT)
        stream.close.assert_awaited_once()

    async def test_parallel_calls_disabled_only_for_direct_grok_with_tools(self):
        offered = [{"type": "function", "function": {"name": "web_search"}}]
        for endpoint, model, support, tools, expected in (
            (XAI_API, "grok-4.7", True, offered, False),
            (XAI_API + "/", "grok-4.7-latest", True, offered, False),
            (XAI_API, "grok-4.7", True, None, None),
            (XAI_API, "grok-4.7", False, offered, None),
            ("https://fixture.invalid/v1", "grok-4.7", True, offered, None),
            (GEMINI_API, GEMINI_FLASH, True, offered, None),
        ):
            with self.subTest(endpoint=endpoint, model=model, support=support, tools=tools):
                self.bot.base_url, self.bot.model, self.bot.support_tools = endpoint, model, support
                self.create.return_value = Stream(Obj(content="answer"))
                events = [item async for item in self.bot.chat_completion([], tools=tools)]
                self.assertEqual(events, ["answer"])
                kwargs = self.create.await_args.kwargs
                if expected is None:
                    self.assertNotIn("parallel_tool_calls", kwargs)
                else:
                    self.assertIs(kwargs["parallel_tool_calls"], expected)

    def test_grok_identity_questions_do_not_attach_desktop_tools(self):
        from jikimao_server import companion_tools as tools
        self.bot.client.base_url = XAI_API + "/"
        self.bot.model = "grok-4.7"
        ctx = Obj(mcp_client=Obj(), agent_engine=Obj(_llm=self.bot))
        actions = [{"function": {"name": "remember"}}, {"function": {"name": "open_local_path"}}]
        for text in ("Who are you?", "你是谁？", "Who’s your dad?", "自己紹介して", "누구세요?"):
            with tools.owner_turn(ctx, text, True):
                self.assertEqual(tools.for_turn(actions), [])
        for text in ("Who are you? Open Downloads.", "打开下载文件夹", "你还记得昨天的事吗？"):
            with tools.owner_turn(ctx, text, True):
                self.assertTrue(tools.for_turn(actions))

    async def test_dual_grok_chat_uses_both_text_and_transcribed_speech(self):
        from jikimao_server import companion_tools as tools
        self.bot.client.base_url = self.bot.base_url = XAI_API + "/"
        self.bot.grok_dual = True
        ctx = Obj(mcp_client=Obj(), agent_engine=Obj(_llm=self.bot))
        offered = [{"function": {"name": "remember"}}]
        for model in ("grok-4.7", "grok-4.7-latest"):
            self.bot.model = model
            for text in ("我回来了", "今天好累啊，想你了", "How are you?", "Tell me a joke.", "ただいま", "안녕하세요"):
                for spoken in (True, False):
                    with self.subTest(model=model, text=text, spoken=spoken):
                        self.create.return_value = Stream(Obj(content="answer"))
                        content = [{"type": "text", "text": text}]
                        if spoken:
                            content.append({"type": "input_audio", "input_audio": {"data": "fixture"}})
                        messages = [{"role": "user", "content": "Open a browser"},
                                    {"role": "assistant", "content": "Done."},
                                    {"role": "user", "content": content}]
                        with tools.owner_turn(ctx, text, True, audio=spoken):
                            events = [x async for x in self.bot.chat_completion(messages, tools=offered)]
                            self.assertEqual(tools._current.get().model, model)
                        self.assertEqual(events, ["answer"])
                        self.assertEqual(self.bot.model, model)
                        sent = self.create.await_args.kwargs
                        self.assertEqual((sent["model"], sent["reasoning_effort"]), ("grok-4.3", "none"))
                        self.assertEqual(sent["messages"][-1]["content"], text)
                        self.assertEqual(sent["messages"][:2], messages[:2])
                        self.assertFalse(sent["parallel_tool_calls"])
                        self.assertEqual(sent["timeout"], llm.GROK_FIRST_CHUNK_TIMEOUT)

    async def test_grok_dual_runs_through_pinned_memory_agent_and_keeps_role_context(self):
        from jikimao_server import companion_tools as tools
        self.bot.client.base_url = self.bot.base_url = XAI_API
        self.bot.model, self.bot.grok_dual = "grok-4.7", True
        self.create.return_value = Stream(Obj(content="Good evening."))
        agent = BasicMemoryAgent(llm=self.bot, system="persona fixture", live2d_model=Mock())
        ctx = Obj(mcp_client=Obj(), agent_engine=agent)
        agent._memory.append({"role": "user", "content": "past conversation fixture"})
        for spoken in (True, False):
            text = "How was your day?"
            batch = BatchInput([TextData(TextSource.INPUT, text)], metadata={"speaker": "owner"})
            with tools.owner_turn(ctx, text, True, audio=spoken):
                self.assertTrue([piece async for piece in inspect.unwrap(agent.chat)(batch)])
            sent = self.create.await_args.kwargs
            self.assertEqual((sent["model"], sent["reasoning_effort"]), ("grok-4.3", "none"))
            self.assertIn("past conversation fixture", str(sent["messages"]))
            self.assertIn("persona fixture", str(sent["messages"]))

    async def test_dual_grok_tasks_and_followups_keep_full_model(self):
        from jikimao_server import companion_tools as tools
        self.bot.client.base_url = self.bot.base_url = XAI_API
        self.bot.model, self.bot.grok_dual = "grok-4.7", True
        ctx = Obj(mcp_client=Obj(), agent_engine=Obj(_llm=self.bot))
        self.create.return_value = Stream(Obj(content="answer"))

        async def full(messages):
            self.assertEqual([x async for x in self.bot.chat_completion(messages)], ["answer"])
            sent = self.create.await_args.kwargs
            self.assertEqual((sent["model"], sent["reasoning_effort"]), ("grok-4.7", "low"))

        for text in ("打开记事本", "关掉浏览器", "查查天气", "请联网查一下 Python 官网", "帮我分析这份报告",
                     "请记住我爱喝咖啡", "Show me the latest news", "Open Chrome", "天気を調べて", "브라우저 닫아 줘"):
            with self.subTest(text=text), tools.owner_turn(ctx, text, True, audio=True):
                await full([{"role": "user", "content": text}])
        msg = [{"role": "user", "content": "hello"}]
        for flags in ({"attached": True}, {"watching": True}, {"direct_player_close": True}):
            with tools.owner_turn(ctx, "hello", True, **flags):
                await full(msg)
        with tools.owner_turn(ctx, "hello", True):
            await full([{"role": "user", "content": [{"type": "image_url", "image_url": {"url": "fixture"}}]}])
            await full([*msg, {"role": "tool", "content": "ok"}])
            tools._current.get().used.add(("web_search", "fixture"))
            await full(msg)
        session = ctx.mcp_client._companion
        session.requested_at = session.number
        with tools.owner_turn(ctx, "sure", True):
            await full([{"role": "user", "content": "sure"}])
        with tools.owner_turn(ctx, "hello", True):
            self.assertTrue(tools.grok_quick_turn(self.bot.client))
            self.assertFalse(tools.grok_quick_turn(Obj()))
            with tools.owner_turn(ctx, "hello", True):
                pass
            await full(msg)  # an outdated turn
        await full(msg)  # no owner turn
        self.bot.grok_dual = False
        with tools.owner_turn(ctx, "hello", True):
            await full(msg)

    async def test_dual_grok_never_rewrites_custom_service_or_retries_slow_chat(self):
        from jikimao_server import companion_tools as tools
        self.bot.grok_dual = True
        ctx = Obj(mcp_client=Obj(), agent_engine=Obj(_llm=self.bot))
        for endpoint, model in (("https://fixture.invalid/v1", "grok-4.7"), (XAI_API, "grok-4.7-custom")):
            self.bot.client.base_url = self.bot.base_url = endpoint
            self.bot.model = model
            self.create.return_value = Stream(Obj(content="answer"))
            with tools.owner_turn(ctx, "hello", True):
                await self.collect()
            sent = self.create.await_args.kwargs
            self.assertEqual(sent["model"], model)
            self.assertNotIn("reasoning_effort", sent)
        self.bot.client.base_url = self.bot.base_url = XAI_API
        self.bot.model = "grok-4.7"
        self.create.reset_mock()
        self.create.side_effect = asyncio.TimeoutError
        with tools.owner_turn(ctx, "hello", True):
            self.assertIn("超时", "".join(await self.collect()))
        self.create.assert_awaited_once()
        self.assertEqual(self.create.await_args.kwargs["model"], "grok-4.3")

    async def test_slow_grok_response_is_accepted_with_one_extended_request(self):
        self.bot.base_url, self.bot.model = XAI_API, "grok-4.7-latest"

        async def slow(**kwargs):
            self.assertEqual(kwargs["timeout"], 1)
            await asyncio.sleep(0.025)
            return Stream(Obj(content=None), Obj(content="late but valid"))

        with patch.object(llm, "FIRST_CHUNK_TIMEOUT", 0.01), patch.object(llm, "GROK_FIRST_CHUNK_TIMEOUT", 1):
            self.create.side_effect = slow
            self.assertEqual(await self.collect(), ["late but valid"])
            self.create.assert_awaited_once()

    async def test_grok_empty_stream_and_network_failure_never_disappear(self):
        self.bot.base_url, self.bot.model = XAI_API, "grok-4.7-latest"
        self.create.side_effect = [Stream(), httpx.ReadTimeout("test"), httpx.ConnectError("test")]
        self.assertIn("没有收到", "".join(await self.collect()))
        self.assertIn("超时", "".join(await self.collect()))
        self.assertIn("连接失败", "".join(await self.collect()))
        self.assertEqual(self.create.await_count, 3)

    async def test_grok_model_options_require_exact_endpoint_and_model(self):
        for root, model in [(XAI_API, "grok-4.7-custom"), ("https://example.invalid/v1", "grok-4.7")]:
            self.bot.base_url, self.bot.model = root, model
            self.create.return_value = Stream(Obj(content="hello"))
            self.assertEqual(await self.collect(), ["hello"])
            self.assertNotIn("reasoning_effort", self.create.await_args.kwargs)
        self.bot.base_url, self.bot.model = XAI_API, "grok-4.7"
        self.create.return_value = Stream(Obj(content="partial"), asyncio.TimeoutError())
        self.assertEqual(await self.collect(), ["partial"])
        self.assertEqual(self.create.await_count, 3)

    async def test_missing_key_sends_nothing(self):
        self.bot.client.api_key = ""
        self.assertIn("密钥", "".join(await self.collect()))
        self.create.assert_not_awaited()

    async def test_proactive_model_and_budget_follow_task(self):
        self.create.return_value = Stream(Obj(content="answer"))
        with task_budget.automatic_turn("peek"):
            self.assertEqual(await self.collect(), ["answer"])
        self.assertEqual(self.create.await_args.kwargs["model"], GEMINI_LITE)
        self.assertEqual(task_budget.snapshot()["tasks"]["peek"]["used"], 1)

    async def test_tool_metadata_survives_stream_assembly(self):
        info = {"google":{"thought_signature":"synthetic"}}
        tool = Obj(index=0, type="function", id="id", extra_content=info,
                   function=Obj(name="remember", arguments="{}"))
        self.create.return_value = Stream(Obj(content=None, tool_calls=[tool], finish="tool_calls"))
        result = await self.collect()
        self.assertEqual(result[0][0].extra_content, info)
        self.assertNotIn("synthetic", repr(result))

    async def test_stranger_does_not_receive_or_replace_private_context(self):
        save_identity(OwnerIdentity(address_as="owner nickname"))
        add_fact("private fact", "core")
        seen = []
        async def fake(messages, system):
            seen.append((str(messages), system))
            yield "ok"
        agent = BasicMemoryAgent(llm=Obj(chat_completion=fake), system="persona", live2d_model=Mock())
        agent._memory.append({"role":"user","content":"private turn"})
        raw = inspect.unwrap(agent.chat)
        for speaker in ("stranger", "owner"):
            batch = BatchInput([TextData(TextSource.INPUT, "hello")], metadata={"speaker":speaker})
            self.assertEqual([part async for part in raw(batch)], ["ok"])
            if speaker == "stranger":
                self.assertEqual(len(agent._memory), 1)
        for marker in ("owner nickname", "private fact", "private turn"):
            self.assertNotIn(marker, str(seen[0]))
            self.assertIn(marker, str(seen[1]))
