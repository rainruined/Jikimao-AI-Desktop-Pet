"""Exercise the desktop configuration, agent and real OpenAI SDK entirely in memory."""

from contextlib import ExitStack
import json
import os
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

import httpx
from fastapi import FastAPI

from jikimao_server import backend_api, background_settings, jikimao_audio_input as voice
from jikimao_server import jikimao_desktop_audio as desktop, jikimao_watch_memory as watch, task_budget
from jikimao_server.agent.agents import basic_memory_agent as memory
from jikimao_server.agent.input_types import BatchInput, ImageData, ImageSource, TextData, TextSource
from jikimao_server.agent.stateless_llm import openai_compatible_llm as llm
from jikimao_server.config_manager.stateless_llm import OpenAICompatibleConfig
from jikimao_server.jikimao_api import init_jikimao_api_routes
from jikimao_server.model_policy import GEMINI_API, GEMINI_FLASH


BASE = "https://api.deepseek.com"
ROOTS = (BASE, BASE + "/v1")
MODEL = "deepseek-flash"
FRAME = "data:image/jpeg;base64,AA=="
TOOLS = [{"type": "function", "function": {"name": "fixture", "parameters": {"type": "object"}}}]


class DeepSeekCompatibility(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        use = stack.enter_context
        use(patch.dict(os.environ, JIKIMAO_PORTABLE="1", JIKIMAO_DEV_PREVIEW="1", JIKIMAO_PROXY="",
                       JIKIMAO_SINGLE_MODEL="", JIKIMAO_WATCH_MODEL="", JIKIMAO_CHAT_MODEL=""))
        use(patch.object(backend_api, "_configured", backend_api._Configured()))
        use(patch.object(background_settings, "_active", {}))
        use(patch.object(task_budget, "reserve", return_value=True))
        use(patch.object(voice, "BG_TRANSCRIBE_ENABLED", True))
        use(patch.object(memory.BasicMemoryAgent, "_refresh_long_term_memory"))
        use(patch.object(memory, "owner_address", return_value=NS(actor="fixture")))
        use(patch.object(watch, "timeline_block", return_value=""))
        use(patch.object(watch, "is_shared", return_value=False))
        use(patch.object(watch, "chat_audio_cursor", return_value="fixture"))
        use(patch.object(desktop, "peek_clip", return_value=("screen-audio", 2., 2.)))
        self.requests = []
        for module, name in ((llm, "DefaultAsyncHttpxClient"), (watch, "background_client"),
                             (voice, "background_client")):
            use(patch.object(module, name, side_effect=self.transport))
        cfg = OpenAICompatibleConfig(base_url=GEMINI_API, model=GEMINI_FLASH, llm_api_key="")
        self.llm = llm.AsyncLLM(base_url=cfg.base_url, model=cfg.model)
        self.addAsyncCleanup(self.llm.close)
        self.agent = memory.BasicMemoryAgent(self.llm, "test", None, tool_executor=NS(execute_tools=self.execute))
        config = NS(agent_config=NS(llm_configs=NS(openai_compatible_llm=cfg)))
        app = FastAPI()
        app.include_router(init_jikimao_api_routes(NS(character_config=config, agent_engine=self.agent)))
        self.client = httpx.AsyncClient(base_url="http://fixture", transport=httpx.ASGITransport(app=app))
        self.addAsyncCleanup(self.client.aclose)

    def transport(self, *args, **kwargs):
        return httpx.AsyncClient(transport=httpx.MockTransport(self.respond), trust_env=False)

    def respond(self, request):
        body = json.loads(request.content)
        self.requests.append((request, body))
        if not body.get("stream"):
            return httpx.Response(200, json={"choices": [{"message": {"content": '{"summary":"fixture"}'}}]})
        if body.get("tools") and body["messages"][-1]["role"] != "tool":
            call = {"index": 0, "id": "call_fixture", "type": "function",
                    "function": {"name": "fixture", "arguments": "{}"}}
            events = [({"tool_calls": [call]}, None), ({}, "tool_calls")]
        else:
            events = [({"content": "stream"}, None), ({"content": " ok"}, None), ({}, "stop")]
            if not body.get("tools"):
                events.insert(0, ({"reasoning_content": "internal-fixture"}, None))
        chunks = ({"id": "test", "object": "chat.completion.chunk", "model": body["model"], "created": 1,
                   "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}
                  for delta, finish in events)
        data = "".join("data: " + json.dumps(chunk) + "\n\n" for chunk in chunks) + "data: [DONE]\n\n"
        return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, content=data)

    async def execute(self, *, tool_calls, caller_mode):
        self.assertEqual([tool.function.name for tool in tool_calls], ["fixture"])
        yield {"type": "final_tool_results", "results": [
            {"role": "tool", "tool_call_id": tool_calls[0].id, "content": "fixture result"}]}

    async def configure(self, endpoint, *, model=MODEL, background=False):
        response = await self.client.post("/api/jkm/llm-config", json={
            "base_url": endpoint + "/", "model": model, "api_key": "test-only",
            "use_for_background": background,
        })
        response.raise_for_status()
        self.assertEqual(response.json()["base_url"], endpoint)
        self.assertNotIn("test-only", response.text)
        self.requests.clear()

    def messages(self, *, mic=False, screen=False):
        batch = BatchInput([TextData(TextSource.INPUT, "local transcript")],
                           images=[ImageData(ImageSource.SCREEN, FRAME, "image/jpeg")] if screen else None,
                           metadata={"skip_memory": True, "user_audio_b64": "mic-audio" if mic else None})
        return self.agent._to_messages(batch, window=([], ""))

    async def test_plain_stream_keeps_the_selected_model_and_provider_defaults(self):
        for endpoint in ROOTS:
            await self.configure(endpoint)
            self.assertFalse(backend_api.background_destination())
            messages = self.messages(mic=True)
            self.assertNotIn("input_audio", str(messages))
            chunks = [chunk async for chunk in self.llm.chat_completion(messages)]
            self.assertEqual("".join(chunks), "stream ok")
            (request, body), = self.requests
            self.assertEqual(str(request.url), endpoint + "/chat/completions")
            self.assertEqual(request.headers["Authorization"], "Bearer test-only")
            self.assertEqual(body["model"], MODEL)
            self.assertNotIn("thinking", body)
            self.assertNotIn("reasoning_effort", body)
            self.assertIn("local transcript", request.content.decode())
            self.assertNotIn("input_audio", request.content.decode())
            self.assertNotIn("mic-audio", request.content.decode())

    async def test_prepared_audio_from_previous_service_is_removed_before_transmission(self):
        await self.configure(GEMINI_API, model=GEMINI_FLASH)
        previous = self.messages(mic=True, screen=True)
        self.assertIn("mic-audio", str(previous))
        for endpoint in ROOTS:
            await self.configure(endpoint)
            reply = [chunk async for chunk in self.llm.chat_completion(previous)]
            self.assertEqual("".join(reply), "stream ok")
            (_, body), = self.requests
            self.assertNotIn("input_audio", str(body))
            self.assertIn("local transcript", str(body))
            self.assertIn(FRAME, str(body))
            self.assertIn("mic-audio", str(previous))

    async def test_tool_call_and_continuation_disable_thinking_only_at_official_roots(self):
        for endpoint in (*ROOTS, BASE + ".example.invalid", BASE + "/another", GEMINI_API):
            with self.subTest(endpoint=endpoint):
                await self.configure(endpoint, model=GEMINI_FLASH if endpoint == GEMINI_API else MODEL)
                stream = self.agent._openai_tool_interaction_loop(self.messages(), TOOLS, llm=self.llm)
                self.assertEqual("".join([text async for text in stream]), "stream ok")
                self.assertEqual(len(self.requests), 2)
                for _, body in self.requests:
                    self.assertTrue(body["tools"])
                    if endpoint in ROOTS:
                        self.assertEqual(body["thinking"], {"type": "disabled"})
                    else:
                        self.assertNotIn("thinking", body)
                continuation = self.requests[1][1]["messages"]
                self.assertEqual(continuation[-2]["tool_calls"][0]["id"], "call_fixture")
                self.assertEqual(continuation[-1]["tool_call_id"], "call_fixture")
                if endpoint == GEMINI_API:
                    self.assertIn("reasoning_effort", self.requests[0][1])

    async def test_screen_keeps_images_without_desktop_audio_or_background_retranscription(self):
        for endpoint in ROOTS:
            await self.configure(endpoint, background=True)
            parts = self.messages(screen=True)[-1]["content"]
            self.assertIn(FRAME, str(parts))
            self.assertNotIn("input_audio", str(parts))
            await watch._call_observer_llm([FRAME], "screen-audio", 2., [], "")
            self.assertIsNone(await voice.transcribe_wav_b64("mic-audio"))
            (request, body), = self.requests
            self.assertEqual(str(request.url), endpoint + "/chat/completions")
            self.assertEqual(body["model"], MODEL)
            self.assertIn(FRAME, str(body))
            self.assertNotIn("input_audio", str(body))
            self.assertNotIn("screen-audio", str(body))

    async def test_audio_handling_for_other_endpoints_does_not_change(self):
        for endpoint in (BASE + ".example.invalid", BASE + "/another", GEMINI_API):
            await self.configure(endpoint, model=GEMINI_FLASH if endpoint == GEMINI_API else MODEL)
            self.assertIn("mic-audio", str(self.messages(mic=True)))
            self.assertIn("screen-audio", str(self.messages(screen=True)))
