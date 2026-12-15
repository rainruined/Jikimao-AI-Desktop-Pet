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
