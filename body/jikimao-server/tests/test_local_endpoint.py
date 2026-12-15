"""Exercise the real SDK and API against a temporary loopback server only."""
import asyncio
import json
import os
import tempfile
import unittest
from contextlib import ExitStack
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
from fastapi import FastAPI

from jikimao_server import backend_api as api, background_settings, initiative, task_budget
from jikimao_server.agent.stateless_llm.openai_compatible_llm import AsyncLLM
from jikimao_server.background_transport import background_client, close_background_clients
from jikimao_server.config_manager.stateless_llm import OpenAICompatibleConfig
from jikimao_server.jikimao_api import init_jikimao_api_routes
from jikimao_server.local_endpoint import local_endpoint
from jikimao_server.model_policy import DEFAULT_PROXY, GEMINI_API, XAI_API

MODEL = "local/name:7b-q4"
ROOT = "/api/jkm/llm-config"
LIST = "/api/jkm/local-models"


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def respond(self, body, mime="application/json", status=200):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def route(self, data=None):
        self.server.requests.append((self.path, dict(self.headers.items()), data))
        if self.path.startswith("/redirect"):
            self.send_response(307)
            self.send_header("Location", "/unexpected")
            self.end_headers()
            return True
        if self.path.startswith("/no-tools") and data and data.get("tools"):
            self.respond(b'{"error":{"message":"model does not support tools"}}', status=400)
            return True
        if self.path.startswith("/reject"):
            self.respond(b'{"error":{"message":"private server details"}}', status=400)
            return True
        return False

    def do_GET(self):
        if not self.route():
            rows = [{"id": value} for value in (MODEL, None, MODEL, "", "other", "bad\ntext")]
            self.respond(json.dumps({"data": rows}).encode())

    def do_POST(self):
        data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.route(data):
            return
        if data.get("stream"):
            event = {"id": "test", "model": MODEL, "created": 1, "object": "chat.completion.chunk",
                     "choices": [{"index": 0, "delta": {"content": "hello"}, "finish_reason": "stop"}]}
            self.respond(("data: " + json.dumps(event) + "\n\ndata: [DONE]\n\n").encode(), "text/event-stream")
        else:
            self.respond(b'{"choices":[{"message":{"content":"background"}}]}')


class LocalTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.requests = server.requests = []
        worker = Thread(target=server.serve_forever, args=(.01,), daemon=True)
        worker.start()
        stack.callback(server.server_close)
        stack.callback(worker.join)
        stack.callback(server.shutdown)
        self.origin = f"http://127.0.0.1:{server.server_port}"
        self.base = self.origin + "/v1"
        stack.enter_context(patch.dict(os.environ, {
            "JIKIMAO_DEV_PREVIEW": "1", "JIKIMAO_MEMORY_DIR": str(root),
            "JIKIMAO_BUDGET_DB": str(root / "budget.sqlite"),
            "JIKIMAO_SETTINGS_FILE": str(root / "prefs.json"),
            "JIKIMAO_PROXY": self.base, "JIKIMAO_KEY": "proxy-secret",
            "OPENAI_API_KEY": "env-secret", "OPENAI_ORG_ID": "env-org", "OPENAI_PROJECT_ID": "env-project",
            "JIKIMAO_SINGLE_MODEL": "other", "JIKIMAO_WATCH_MODEL": "other",
            "JIKIMAO_WATCH_FALLBACK_MODEL": "other", "JIKIMAO_NATIVE_SEARCH": "1",
            "JIKIMAO_WATCH_AUTO_CAST": "1", "JIKIMAO_WATCH_FACTS": "1",
            "HTTP_PROXY": self.origin, "HTTPS_PROXY": self.origin, "NO_PROXY": "",
        }))
        stack.enter_context(patch.object(api, "_configured", api._Configured()))
        stack.enter_context(patch.object(background_settings, "_active", {}))
        self.cfg = OpenAICompatibleConfig(base_url=GEMINI_API, llm_api_key="cloud-secret", model="cloud")
        self.llm = AsyncLLM(**self.cfg.model_dump(include={"base_url", "model", "llm_api_key"}))
        self.addAsyncCleanup(self.llm.close)
        self.addAsyncCleanup(close_background_clients)
        ctx = SimpleNamespace(character_config=SimpleNamespace(agent_config=SimpleNamespace(
            llm_configs=SimpleNamespace(openai_compatible_llm=self.cfg))),
            agent_engine=SimpleNamespace(_llm=self.llm, prompt_mode_flag=True))
        app = FastAPI()
        app.include_router(init_jikimao_api_routes(ctx))
        self.client = httpx.AsyncClient(base_url="http://test", transport=httpx.ASGITransport(app=app))
        self.addAsyncCleanup(self.client.aclose)

    async def configure(self, **kwargs):
        data = {"local_model": True, "base_url": self.origin, "model": MODEL, **kwargs}
        response = await self.client.post(ROOT, json=data)
        response.raise_for_status()
        return response.json()

    async def test_validation(self):
        self.assertEqual(local_endpoint("http://localhost:1234/"), "http://127.0.0.1:1234/v1")
        self.assertEqual(local_endpoint("http://[::1]:8080/v1/chat/completions"), "http://[::1]:8080/v1")
        for value in ("https://example.invalid:443/v1", "http://127.0.0.1:8317/v1",
                      "http://localhost", "http://127.0.0.1:0", "http://localhost:99999/v1",
                      "http://localhost:5000@remote:8080", "http://localhost:3000/../v1",
                      "http://127.0.0.1:8080/v1?token=forbidden", "http://localhost:8080/%2e%2e",
                      "http://127.0.0.1:8080#secret", "http://[::1]bad:8080"):
            with self.subTest(value=value):
                payload = {"base_url": value, "model": MODEL, "local_model": True}
                for path in (LIST, ROOT):
                    self.assertEqual((await self.client.post(path, json=payload)).status_code, 400)
        self.assertFalse(self.requests)
        self.assertFalse(api.local_model_active())

    async def test_proxy_requires_explicit_consent_and_cannot_authorize_background(self):
        os.environ["JIKIMAO_PORTABLE"] = "1"
        payload = {"base_url": DEFAULT_PROXY, "model": "example"}
        initial = self.llm.client
        for extra in ({}, {"cliproxy_acknowledged": False}, {"cliproxy_acknowledged": "true"},
                      {"cliproxy_acknowledged": 1}, {"cliproxy_acknowledged": True, "use_for_background": True},
                      {"cliproxy_acknowledged": True, "local_model": True}):
            with self.subTest(extra=extra):
                reply = await self.client.post(ROOT, json={**payload, **extra})
                self.assertIn(reply.status_code, (400, 422))
                self.assertIs(self.llm.client, initial)
                self.assertEqual(self.cfg.base_url, GEMINI_API)
        for endpoint in ("http://localhost:8317/v1", "http://[::1]:8317/v1",
                         "http://127.0.0.1:8317/other", "https://example.invalid:8317/v1",
                         "https://example.invalid/v1"):
            reply = await self.client.post(ROOT, json={**payload, "base_url": endpoint,
                                                       "api_key": "proxy-only", "cliproxy_acknowledged": True})
            self.assertEqual(reply.status_code, 400)
        self.assertIs(self.llm.client, initial)
        self.assertEqual((await self.client.post(LIST, json=payload)).status_code, 400)
        self.assertFalse(self.requests)

    async def test_proxy_is_foreground_only_and_starts_with_no_cached_credentials(self):
        for portable in ("0", "1"):
            with self.subTest(portable=portable), patch.dict(os.environ, JIKIMAO_PORTABLE=portable):
                result = await self.configure(local_model=False, base_url=DEFAULT_PROXY, model="example",
                                              cliproxy_acknowledged=True)
                self.assertFalse(result["api_key_masked"])
                self.assertFalse(result["use_for_background"])
                self.assertEqual(self.llm.client.api_key, "")
                self.assertEqual(api.background_destination(), "")
                with self.assertRaises(ValueError):
                    api.backend_api("watch")
                with patch.object(self.llm.client.chat.completions, "create", AsyncMock()) as submit, \
                        task_budget.automatic_turn("watch"):
                    self.assertEqual([msg async for msg in self.llm.chat_completion([])], [])
                    submit.assert_not_awaited()
                # Reapplying also requires a fresh confirmation on the submitted form.
                reply = await self.client.post(ROOT, json={"base_url": DEFAULT_PROXY, "model": "changed"})
                self.assertEqual(reply.status_code, 400)
                self.assertEqual(self.cfg.model, "example")
        self.assertFalse(self.requests)

    async def test_pinned_proxy_client_cannot_use_new_cloud_permission(self):
        os.environ["JIKIMAO_PORTABLE"] = "1"
        await self.configure(local_model=False, base_url=DEFAULT_PROXY, cliproxy_acknowledged=True)
        async with self.llm.pinned() as pinned:
            await self.configure(local_model=False, base_url=GEMINI_API, api_key="fixture",
                                 use_for_background=True)
            self.assertEqual(api.background_destination(), GEMINI_API)
            with patch.object(pinned.client.chat.completions, "create", AsyncMock()) as submit, \
                    task_budget.automatic_turn("watch"):
                self.assertEqual([msg async for msg in pinned.chat_completion([])], [])
                submit.assert_not_awaited()
        self.assertFalse(self.requests)

    async def test_portable_cloud_needs_its_own_key_and_https(self):
        cloud = "https://example.invalid/v1"
        with patch.dict(os.environ, JIKIMAO_PORTABLE="1", JIKIMAO_PROXY=cloud):
            for url in ("http://example.invalid/v1", "https://localhost:8901", "https://127.0.0.2:9800",
                        "https://[::1]/v1", "https://u:p@example.invalid/v1", cloud + "?token=x"):
                reply = await self.client.post(ROOT, json={"base_url": url, "model": "demo", "api_key": "fixture"})
                self.assertEqual(reply.status_code, 400)
            for blank in ("", "****", "已配置"):
                reply = await self.client.post(ROOT, json={"base_url": cloud, "model": "demo", "api_key": blank})
                self.assertEqual(reply.status_code, 400)
            data = await self.configure(local_model=False, base_url=cloud, api_key="fixture")
            self.assertEqual(data["api_key_masked"], "已配置")
            self.assertEqual(self.llm.client.api_key, "fixture")
            self.assertEqual(api.background_destination(), "")
            await self.configure(local_model=False, base_url=cloud, use_for_background=True)
            self.assertEqual(api.backend_api("tap").headers["Authorization"], "Bearer fixture")
            await self.configure(local_model=False, base_url=DEFAULT_PROXY, cliproxy_acknowledged=True,
                                 api_key="proxy-only")
            self.assertEqual(self.llm.client.api_key, "proxy-only")
            self.assertEqual(api.background_destination(), "")
            response = await self.client.post(ROOT, json={"base_url": cloud, "model": "demo"})
            self.assertEqual(response.status_code, 400)
            self.assertEqual(self.cfg.base_url, DEFAULT_PROXY)
        self.assertFalse(self.requests)

    async def test_bad_connection_forms_do_not_echo_any_credentials(self):
        for path, body in ((ROOT, {}), (ROOT, {"base_url": GEMINI_API}), (LIST, {}),
                           (ROOT, {"base_url": DEFAULT_PROXY, "model": "test", "cliproxy_acknowledged": "yes"})):
            reply = await self.client.post(path, json={**body, "api_key": "sensitive-fixture"})
            self.assertEqual(reply.status_code, 422)
            self.assertNotIn("sensitive-fixture", reply.text)
        self.assertFalse(self.requests)

    async def test_loopback_compatible_api_ignores_http_proxy_and_account_headers(self):
        # A stand-in on an ephemeral port. The fixture points HTTP_PROXY at
        # the same server, so an absolute-form proxy request would be visible.
        await self.configure(local_model=False, base_url=self.base)
        self.assertEqual([item async for item in self.llm.chat_completion(
            [{"role": "user", "content": "test"}]
        )], ["hello"])
        self.assertEqual(len(self.requests), 1)
        path, headers, _ = self.requests[0]
        self.assertEqual(path, "/v1/chat/completions")
        self.assertNotIn("OpenAI-Organization", headers)
        self.assertNotIn("OpenAI-Project", headers)
        self.assertEqual(headers["Authorization"], "Bearer proxy-secret")

    async def test_discovery_and_switching(self):
        reply = await self.client.post(LIST, json={"base_url": self.origin, "api_key": "cloud-secret"})
        self.assertEqual(reply.json(), {"base_url": self.base, "models": [MODEL, "other"]})
        self.assertEqual(self.requests[0][0], "/v1/models")
        self.assertNotIn("Authorization", self.requests[0][1])
        self.assertFalse(api.local_model_active())
        data = await self.configure(api_key="cloud-secret")
        self.assertTrue(data["local_model"])
        self.assertFalse(data["api_key_masked"])
        self.assertEqual(self.cfg.llm_api_key, "")
        self.assertEqual(api.background_destination(), "")
        self.assertEqual(len(self.requests), 1)
        self.assertTrue((await self.client.get(ROOT)).json()["local_model"])
        with self.assertRaises(ValueError):
            api.backend_api("watch")
        self.assertFalse(initiative.cast_enabled(True))
        self.assertFalse(initiative.facts_enabled())
        await self.configure(api_key="custom-token")
        await self.client.post(LIST, json={"base_url": self.base})
        self.assertEqual(self.requests[-1][1]["Authorization"], "Bearer custom-token")
        await self.client.post(LIST, json={"base_url": self.origin + "/different"})
        self.assertNotIn("Authorization", self.requests[-1][1])
        blocked = await self.client.post(ROOT, json={"base_url": XAI_API, "model": "grok", "local_model": False})
        self.assertEqual(blocked.status_code, 400)
        self.assertTrue(api.local_model_active())
        apply = await self.configure(base_url=XAI_API, model="grok", local_model=False, api_key="other-secret")
        self.assertFalse(apply["local_model"])
        self.assertNotIn("other-secret", str(apply))
        self.assertFalse(self.llm.local_model)
        self.assertEqual(self.cfg.llm_api_key, "other-secret")

    async def test_stream_background_and_vision(self):
        await self.configure(use_for_background=True)
        content = [{"type": "text", "text": "question"}, {"type": "input_audio", "input_audio": {"data": "private"}}]
        async def read():
            return [chunk async for chunk in self.llm.chat_completion([{"role": "user", "content": content}])]
        self.assertEqual(await read(), ["hello"])
        self.assertEqual(self.requests[-1][2]["messages"][0]["content"], "question")
        content.append({"type": "image_url", "image_url": {"url": "data:image/png;base64,AA=="}})
        self.assertEqual(await read(), ["hello"])
        self.assertEqual(self.requests[-1][2]["messages"][0]["content"][-1]["type"], "image_url")
        self.assertNotIn("private", str(self.requests))
        route = api.backend_api("watch")
        self.assertEqual((route.model, route.fallback, route.effort), (MODEL, "", ""))
        self.assertFalse(api.backend_api("review_search").url)
        with self.assertRaises(ValueError):
            api.backend_api("transcribe")
        async with background_client(route.url, timeout=5) as client:
            await client.post(route.url, json={"model": route.model}, headers=route.headers)
        with patch.object(task_budget, "reserve", return_value=True):
            text = await asyncio.to_thread(task_budget.post_sync, "tap", route, json.dumps({"model": MODEL}).encode(), 5)
        self.assertEqual(text, "background")
        self.assertEqual(len(self.requests), 4)
        for path, headers, payload in self.requests:
            self.assertEqual(path, "/v1/chat/completions")
            self.assertEqual(payload["model"], MODEL)
            self.assertNotIn("reasoning_effort", payload)
            for name in ("Authorization", "OpenAI-Organization", "OpenAI-Project"):
                self.assertNotIn(name, headers)

    async def test_tools_rejected_retry_stays_local(self):
        await self.configure(base_url=self.origin + "/no-tools")
        tools = [{"type": "function", "function": {"name": "clock", "parameters": {"type": "object"}}}]
        questions = [{"role": "user", "content": "what time is it?"}]
        async with self.llm.pinned() as llm:
            reply = [s async for s in llm.chat_completion(questions, tools=tools)]
            self.assertEqual(reply, ["__API_NOT_SUPPORT_TOOLS__"])
            reply = [s async for s in llm.chat_completion(questions, tools=None)]
            self.assertEqual(reply, ["hello"])
        self.assertEqual([r[0] for r in self.requests], ["/no-tools/chat/completions"] * 2)
        self.assertNotIn("tools", self.requests[1][2])
        self.assertTrue(self.llm.support_tools)

    async def test_user_preferences_survive_local_limits_edit(self):
        from jikimao_server import jikimao_anime_memory as anime
        for key in ("JIKIMAO_SINGLE_MODEL", "JIKIMAO_WATCH_MODEL", "JIKIMAO_WATCH_AUTO_CAST",
                    "JIKIMAO_WATCH_FACTS", "JIKIMAO_MODEL_PROFILE", "JIKIMAO_WATCH_REPLY"):
            os.environ.pop(key, None)
        tasks = {task: {"model": "", "limit": 10} for task in background_settings.TASKS}
        tasks["watch"]["model"] = "grok-4.7"
        options = background_settings.BackgroundOptions(
            profile="balanced", limit=100, tasks=tasks, auto_cast=True,
            watch_facts=True, watch_reply="deep", quick_reply=True,
        )
        await self.configure(base_url=XAI_API, local_model=False, api_key="dummy",
                             model="grok-4.6", use_for_background=True)
        background_settings.save_preferences(options)
        await self.configure(use_for_background=True)
        info = background_settings.panel_state()
        self.assertTrue(info["local_model"])
        self.assertEqual(info["profile"], "single")
        self.assertFalse(info["auto_cast"])
        self.assertFalse(info["watch_facts"])
        self.assertEqual(info["tasks"]["watch"]["model"], MODEL)
        self.assertEqual(info["tasks"]["transcribe"]["model"], "")
        self.assertTrue(info["tasks"]["watch"]["model_locked"])
        with patch.object(httpx, "AsyncClient", side_effect=AssertionError("external request")):
            self.assertIsNone(await anime.fetch_and_cache_reviews("sample"))
            self.assertEqual(await anime.refresh_cast_for_unknown_char("sample", "character", "saved"), "saved")
            self.assertEqual((await anime.get_or_fetch_cast_card("sample", force_refresh=True))[1], "")
        background_settings.save_preferences(options.model_copy(update={
            "profile": "single", "auto_cast": False, "watch_facts": False,
            "watch_reply": "auto", "limit": 50, "quick_reply": False,
        }))
        await self.configure(base_url=XAI_API, local_model=False, api_key="dummy",
                             model="grok-4.6", use_for_background=True)
        after = background_settings.panel_state()
        self.assertEqual(after["total"]["limit"], 50)
        self.assertEqual(after["profile"], "balanced")
        self.assertTrue(after["auto_cast"])
        self.assertTrue(after["watch_facts"])
        self.assertEqual(after["watch_reply"], "deep")
        self.assertTrue(after["quick_reply"])
        self.assertEqual(after["tasks"]["watch"]["model"], "grok-4.7")
        self.assertFalse(self.requests)

    async def test_redirects_and_unsupported_images(self):
        for name in ("redirect", "reject"):
            root = self.origin + "/" + name
            reply = await self.client.post(LIST, json={"base_url": root})
            self.assertEqual(reply.status_code, 502)
            self.assertNotIn("private", reply.text)
            await self.configure(base_url=root, use_for_background=True)
            image = [{"type": "image_url", "image_url": {"url": "data:image/png;base64,AA=="}}]
            output = [s async for s in self.llm.chat_completion([{"role": "user", "content": image}])]
            self.assertNotIn("private", str(output))
            if name == "reject":
                self.assertIn("视觉", str(output))
        self.assertEqual([r[0] for r in self.requests],
                         ["/redirect/models", "/redirect/chat/completions", "/reject/models", "/reject/chat/completions"])
