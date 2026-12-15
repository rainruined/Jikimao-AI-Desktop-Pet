"""API/role integration with in-memory HTTP, synthetic text and no real model calls."""
import os
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import AsyncMock, Mock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from jikimao_server import background_settings as settings, backend_api, task_budget
from jikimao_server.agent.agents.basic_memory_agent import BasicMemoryAgent
from jikimao_server.conversations import single_conversation as turn
from jikimao_server.jikimao_api import init_jikimao_api_routes
from jikimao_server.memory_scope import DEFAULT_ROLE, current_role


class RuntimeTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        stack = self.stack = ExitStack()
        self.addCleanup(stack.close)
        root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        stack.enter_context(patch.dict(os.environ, {
            "JIKIMAO_MEMORY_DIR": str(root),
            "JIKIMAO_MEMORY_FILE": "",
            "JIKIMAO_ANIME_MEMORY_FILE": "",
            "JIKIMAO_SETTINGS_FILE": str(root / "options.json"),
            "JIKIMAO_BUDGET_DB": str(root / "counts.sqlite"),
            "JIKIMAO_KEY": "dummy-only",
            "JIKIMAO_PROXY": "http://127.0.0.1:8317/v1",
        }))
        for k in list(os.environ):
            if k.startswith("JIKIMAO_") and k.endswith(("_MODEL", "_PROFILE", "_DAILY_LIMIT")):
                os.environ.pop(k)
        stack.enter_context(patch.object(settings, "_active", {}))
        stack.enter_context(patch.object(backend_api, "_configured", backend_api._Configured()))
        self.root = root

    async def test_limits_saved_and_applied_before_http(self):
        app = FastAPI()
        app.include_router(init_jikimao_api_routes(SimpleNamespace()))
        with TestClient(app) as client:
            route = "/api/jkm/background"
            initial = client.get(route).json()
            self.assertEqual(initial["profile"], "low")
            data = {
                "profile": "balanced", "limit": 20,
                "tasks": {k: {"model": "", "limit": v["limit"]} for k,v in initial["tasks"].items()},
            }
            data["tasks"]["watch"] = {"model": "custom-fast", "limit": 1}
            update = client.post(route, json=data)
            self.assertEqual(update.status_code, 200)
            self.assertEqual(update.json()["tasks"]["watch"]["model"], "custom-fast")
            self.assertNotIn("dummy-only", (self.root / "options.json").read_text("utf-8"))
            settings._active = {}
            settings.load_preferences()
            self.assertEqual(backend_api.backend_api("watch").model, "custom-fast")
            sender = AsyncMock()
            await task_budget.post(sender, "watch", "https://example.invalid")
            with self.assertRaises(task_budget.BudgetExhausted):
                await task_budget.post(sender, "watch", "https://example.invalid")
            sender.post.assert_awaited_once()
            self.assertEqual(client.get("/api/jkm/usage").json()["total"]["used"], 1)
            data["tasks"]["bad"] = {"model": "bad", "limit": -1}
            self.assertEqual(client.post(route, json=data).status_code, 422)
            self.assertEqual(client.get(route).json()["tasks"]["watch"]["limit"], 1)

    async def test_single_conversation_routes_to_role_and_skips_private_replies(self):
        seen = []
        async def chat(batch):
            seen.append(current_role())
            yield turn.SentenceOutput(turn.DisplayText("answer"), "answer", None)
        ctx = SimpleNamespace(
            character_config=SimpleNamespace(conf_uid="fish", human_name="human",
                                             character_name="second", avatar=""),
            agent_engine=SimpleNamespace(chat=chat), history_uid="test",
            asr_engine=None, tts_engine=None, live2d_model=None, translate_engine=None,
        )
        store = self.stack.enter_context(patch.object(turn, "store_message"))
        notes = self.stack.enter_context(patch.object(turn.jikimao_watch_memory, "note_dialogue"))
        self.stack.enter_context(patch.object(turn.jikimao_reminders, "bump_owner_turn"))
        self.stack.enter_context(patch.object(turn, "process_agent_output", AsyncMock(return_value="answer")))
        self.stack.enter_context(patch.object(turn, "finalize_conversation_turn", AsyncMock()))
        for private in (False, True):
            response = await turn.process_single_conversation(ctx, AsyncMock(), "client", "hello",
                metadata={"skip_memory":private, "skip_history":private,
                          "proactive_speak":private, "idle_peek":private})
            self.assertEqual(response, "answer")
        self.assertEqual(seen, ["fish", "fish"])
        self.assertEqual(current_role(), DEFAULT_ROLE)
        self.assertEqual([c.kwargs["role"] for c in store.call_args_list], ["human", "ai"])
        self.assertEqual([c.args for c in notes.call_args_list],
                         [("client","user","hello"), ("client","assistant","answer")])

    def test_agent_sessions_do_not_reuse_short_term_memory(self):
        first = BasicMemoryAgent(llm=Mock(), system="offline", live2d_model=Mock())
        first._memory.append({"role":"user", "content":"old role"})
        second = first.for_session(None, None)
        self.assertEqual(second._memory, [])
        self.assertIsNot(second.chat, first.chat)
        self.assertIs(second._llm, first._llm)
        self.assertIsNot(second._json_detector, first._json_detector)
        self.assertEqual(len(first._memory), 1)

    def test_explicit_background_endpoint_preserves_key_boundary(self):
        cfg = SimpleNamespace(base_url="http://127.0.0.1:8317/v1", model="original",
                              llm_api_key="old-key", temperature=0.8)
        ctx = SimpleNamespace(character_config=SimpleNamespace(agent_config=SimpleNamespace(
            llm_configs=SimpleNamespace(openai_compatible_llm=cfg))), agent_engine=None)
        os.environ["JIKIMAO_DEV_PREVIEW"] = "1"
        app = FastAPI()
        app.include_router(init_jikimao_api_routes(ctx))
        with TestClient(app) as client:
            payload = {"base_url":"https://example.invalid/v1","model":"other","api_key":"new-only",
                       "use_for_background":True}
            response = client.post("/api/jkm/llm-config", json=payload)
            self.assertEqual(response.status_code, 200)
            self.assertNotIn("new-only", response.text)
            route = backend_api.backend_api("tap")
            self.assertEqual(route.url, payload["base_url"]+"/chat/completions")
            self.assertEqual(route.headers["Authorization"], "Bearer new-only")
            self.assertEqual(route.model, "other")
            self.assertTrue(client.get("/api/jkm/llm-config").json()["use_for_background"])
            payload = {"base_url":"https://second.invalid/v1","model":"custom"}
            client.post("/api/jkm/llm-config", json=payload).raise_for_status()
            self.assertEqual(cfg.llm_api_key, "")
            self.assertNotIn("new-only", str(backend_api.backend_api("tap").headers))
            self.assertFalse(client.get("/api/jkm/llm-config").json()["use_for_background"])

    async def test_background_off_does_not_block_foreground(self):
        os.environ["JIKIMAO_BG_DAILY_LIMIT"] = "0"
        with task_budget.automatic_turn("watch"):
            self.assertFalse(await task_budget.allow_stream())
        with task_budget.automatic_turn("peek"):
            self.assertFalse(await task_budget.allow_stream())
        self.assertTrue(await task_budget.allow_stream())

    def test_reminder_turn_ids_belong_to_one_role(self):
        from jikimao_server.jikimao_reminders import bump_owner_turn
        from jikimao_server.memory_scope import bind_role
        self.assertEqual(bump_owner_turn(), 1)
        with bind_role("second"):
            self.assertEqual(bump_owner_turn(), 1)
            self.assertEqual(bump_owner_turn(), 2)
        self.assertEqual(bump_owner_turn(), 2)
