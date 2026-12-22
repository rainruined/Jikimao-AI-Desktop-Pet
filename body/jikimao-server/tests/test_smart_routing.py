"""Settings, client lifetime and stream safety without real credentials or requests."""
import asyncio
from collections import defaultdict, deque
from contextlib import ExitStack
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace as Obj
import unittest
from unittest.mock import AsyncMock, patch

import httpx
from openai import APIStatusError

from jikimao_server import backend_api as api, background_settings as prefs, performance, task_budget
from jikimao_server import model_policy as policy, companion_tools as tools
from jikimao_server.agent.stateless_llm import openai_compatible_llm as llm
from jikimao_server.jikimao_anime_memory import _review_config
from jikimao_server.model_policy import GEMINI_API, GEMINI_FLASH, GEMINI_LITE, GEMINI_DEEP, XAI_API


class Stream:
    def __init__(self, *events):
        self.events = events
        self.close = AsyncMock()

    async def __aiter__(self):
        for event in self.events:
            if isinstance(event, BaseException):
                raise event
            delta, reason = event
            yield Obj(choices=[Obj(delta=delta, finish_reason=reason)])


def answer(text):
    return Stream((Obj(content=text), "stop"))


def tool(arguments, finish="tool_calls", uid="a"):
    part = Obj(id=uid, index=0, function=Obj(name="open_app", arguments=arguments), type="function")
    return Obj(content=None, tool_calls=[part]), finish


class RoutingTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        stack.enter_context(patch.dict(os.environ))
        for key in list(os.environ):
            if key.startswith("JIKIMAO_"):
                del os.environ[key]
        os.environ.update(JIKIMAO_PROVIDER="gemini", JIKIMAO_SETTINGS_FILE=str(self.root / "settings.json"),
                          JIKIMAO_BUDGET_DB=str(self.root / "usage.sqlite3"), JIKIMAO_MEMORY_DIR=str(self.root))
        stack.enter_context(patch.object(api, "_configured"))
        stack.enter_context(patch.object(prefs, "_active", {}))
        stack.enter_context(patch.object(performance, "_samples", defaultdict(lambda: deque(maxlen=32))))
        api.configure_backend(GEMINI_API, "fake-token", GEMINI_FLASH, background=True)
        self.brain = object.__new__(llm.AsyncLLM)
        self.brain.base_url = GEMINI_API
        self.brain.model = GEMINI_FLASH
        self.brain.temperature, self.brain.support_tools = 1.0, True
        self.create = AsyncMock()
        self.sdk = Obj(api_key="fake-token", base_url=GEMINI_API,
                       chat=Obj(completions=Obj(create=self.create)), close=AsyncMock())
        self.brain.client = self.sdk
        self.ctx = Obj(agent_engine=Obj(_llm=self.brain), mcp_client=Obj())

    def save(self, model="", limit=100, watch=30, profile="low", **options):
        tasks = {name: dict(model="", limit=5) for name in prefs.TASKS}
        tasks["watch"] = dict(model=model, limit=watch)
        prefs.save_preferences(prefs.BackgroundOptions(profile=profile, limit=limit, tasks=tasks, **options))

    async def collect(self, brain=None, messages=None):
        ll = brain or self.brain
        return [p async for p in ll.chat_completion(messages or [{"role": "user", "content": "hello"}])]

    async def test_selected_helium_uses_minimal_chat_even_for_greetings_and_honors_override(self):
        for model in ("gemini-helium", "gemini-4-helium"):
            self.brain.model = model
            api.configure_backend(GEMINI_API, "fake-token", model, background=True)
            for effort, expected in (("auto", "minimal"), ("high", "high")):
                self.save(efforts={"chat": effort})
                panel = prefs.panel_state()
                self.assertEqual(panel["foreground"]["chat"]["effort"], expected)
                self.assertEqual(panel["foreground"]["chat"]["effort_choices"],
                                 ["minimal", "low", "medium", "high"])
                self.assertFalse(panel["quick_active"])
                with tools.owner_turn(self.ctx, "早安", True):
                    self.create.return_value = answer("ok")
                    self.assertEqual(await self.collect(), ["ok"])
                self.assertEqual(self.create.await_args.kwargs["model"], model)
                self.assertEqual(self.create.await_args.kwargs["reasoning_effort"], expected)

    async def test_commentary_upgrades_only_speech_and_retries_flash_before_text(self):
        for profile, expected in (("low", "minimal"), ("balanced", "low"), ("quality", "low")):
            self.save(profile=profile)
            self.assertEqual(api.backend_api("watch").model,
                             GEMINI_FLASH if profile == "quality" else GEMINI_LITE)
            self.create.reset_mock()
            self.create.side_effect = [asyncio.TimeoutError(), answer("ok")]
            with task_budget.automatic_turn("watch"):
                self.assertEqual(await self.collect(), ["ok"])
            self.assertEqual([(call.kwargs["model"], call.kwargs["reasoning_effort"])
                              for call in self.create.await_args_list],
                             [("gemini-helium", expected), (GEMINI_FLASH, "low")])

    def test_auto_direct_deep_tasks_keep_profile_efforts_and_manual_hydrogen(self):
        self.save(profile="quality")
        self.assertEqual(prefs.panel_state()["watch_reply_model"], "gemini-helium")
        for task, effort in (("summary", "medium"), ("anime_summary", "high")):
            route = api.backend_api(task)
            self.assertEqual((route.model, route.effort), ("gemini-helium", effort))
        self.save(profile="balanced")
        self.assertEqual(api.backend_api("summary").model, GEMINI_FLASH)
        self.save(model="gemini-4-hydrogen", profile="quality")
        self.assertEqual(prefs.panel_state()["watch_reply_model"], "gemini-4-hydrogen")
        manual = api.backend_api("summary", environ={"JIKIMAO_SUMMARY_MODEL": "gemini-4-hydrogen",
                                                     "JIKIMAO_MODEL_PROFILE": "quality"})
        self.assertEqual((manual.model, manual.effort), ("gemini-4-hydrogen", "medium"))
        for endpoint in (policy.DEFAULT_PROXY, XAI_API, "https://example.invalid/v1",
                         "http://127.0.0.1:11434/v1"):
            self.assertFalse(policy.gemini_options(endpoint, "gemini-helium"))
            self.assertEqual(policy.watch_reply_models(
                "demo", endpoint, "demo", "", environ={"JIKIMAO_WATCH_REPLY": "deep"}), ("demo", "demo"))

    def test_conservative_local_classifier(self):
        for line in ("早安", "我回来啦！", "你好呀", "おはよう", "thanks", "请帮我打开计算器",
                     "在B站搜小猫", "十分钟后提醒我喝水", "取消提醒"):
            self.assertTrue(policy.quick_candidate(line), line)
        for line in ("你还记得我吗", "早上好，我很难过", "在吗 我心里有点难受", "分析一下", "打开之前的网站",
                     "打开浏览器然后帮我画一张图", "请不要打开设置", "怎么打开软件",
                     "open browser and search wiki", "帮我画一只猫", "打开https://example.com"):
            self.assertFalse(policy.quick_candidate(line), line)
        self.assertFalse(policy.quick_candidate("早安", watch=True))
        self.assertFalse(policy.quick_candidate("晚安", audio=True))

    def test_official_accepts_only_supported_efforts_and_honors_explicit_settings(self):
        self.assertNotIn("minimal", policy.supported_efforts(GEMINI_API, GEMINI_FLASH))
        self.assertIn("minimal", policy.supported_efforts(GEMINI_API, GEMINI_LITE))
        for endpoint, model in [(XAI_API, GEMINI_FLASH), (policy.DEFAULT_PROXY, GEMINI_FLASH),
                                (GEMINI_API + ".invalid", GEMINI_LITE), (GEMINI_API, "custom")]:
            self.assertFalse(policy.gemini_options(endpoint, model))
        self.save(profile="balanced", efforts={"watch": "medium", "chat": "high", "summary": "minimal"})
        prefs.load_preferences()
        panel = prefs.panel_state()
        self.assertEqual(panel["tasks"]["watch"]["effort"], "medium")
        self.assertEqual(panel["foreground"]["chat"]["effort"], "high")
        self.assertEqual(panel["tasks"]["summary"]["effort"], "medium")
        self.assertFalse(panel["quick_active"])
        self.save(profile="quality", efforts={"chat": "auto"})
        self.assertEqual(api.backend_api("anime_summary").model, GEMINI_DEEP)
        self.assertEqual(api.backend_api("anime_summary").effort, "high")

    def test_locked_budget_and_effort_do_not_become_saved_settings(self):
        self.save(model="custom", efforts={"watch": "low"}, quick_reply=True)
        with patch.dict(os.environ, {"JIKIMAO_BG_DAILY_LIMIT": "999999", "JIKIMAO_WATCH_DAILY_LIMIT": "99",
                                     "JIKIMAO_WATCH_EFFORT": "high", "JIKIMAO_WATCH_MODEL": GEMINI_FLASH,
                                     "JIKIMAO_QUICK_REPLY": "0", "JIKIMAO_MODEL_PROFILE": "quality"}):
            panel = prefs.panel_state()
            self.assertTrue(panel["total"]["limit_locked"])
            for name in ("model_locked", "effort_locked", "limit_locked"):
                self.assertTrue(panel["tasks"]["watch"][name])
            self.assertFalse(panel["quick_active"])
            self.save("irrelevant", limit=0, watch=0, profile="single", efforts={"watch": "high"}, quick_reply=False)
        prefs.load_preferences()
        panel = prefs.panel_state()
        self.assertTrue(panel["quick_active"])
        self.assertEqual(panel["profile"], "low")
        self.assertEqual(panel["total"]["limit"], 100)
        self.assertEqual(panel["tasks"]["watch"]["limit"], 30)
        self.assertEqual(panel["tasks"]["watch"]["model"], "custom")
        self.assertEqual(panel["tasks"]["watch"]["effort_override"], "low")

    def test_missing_key_and_custom_endpoint(self):
        api.configure_backend(GEMINI_API, "", GEMINI_FLASH, background=True)
        self.assertFalse(prefs.panel_state()["foreground_ready"])
        self.assertFalse(prefs.panel_state()["quick_active"])
        api.configure_backend("http://127.0.0.1:9911/v1", "", "offline", background=True)
        self.assertTrue(prefs.panel_state()["foreground_ready"])
        self.assertFalse(prefs.panel_state()["quick_active"])

    def test_distinct_services_preserve_overrides_across_switches_and_reload(self):
        self.save(GEMINI_LITE)
        for endpoint, configured, model in [(XAI_API, "grok-4.6", "grok-4.7"),
                                              ("https://example.invalid/v1", "mine", "local-fast")]:
            api.configure_backend(endpoint, "fake-token", configured, background=True)
            self.assertEqual(api.backend_api("watch").model, configured)
            self.save(model)
            self.assertEqual(api.backend_api("watch").model, model)
        api.configure_backend(GEMINI_API, "fake-token", GEMINI_FLASH, background=True)
        prefs.load_preferences()
        self.assertEqual(api.backend_api("watch").model, GEMINI_LITE)
        api.configure_backend(XAI_API, "fake-token", "grok-4.6", background=True)
        self.assertEqual(api.backend_api("watch").model, "grok-4.7")
        file = prefs._path().read_text("utf-8")
        self.assertNotIn("fake-token", file)
        self.assertNotIn("example.invalid", file)

    def test_old_preference_file_migrates_while_using_different_service(self):
        self.save("gemini-3.1-flash-lite")
        old = json.loads(prefs._path().read_text("utf-8"))
        old.pop("services")
        prefs._path().write_text(json.dumps(old), encoding="utf-8")
        api.configure_backend(XAI_API, "fake-token", "grok-4.6", background=True)
        prefs.load_preferences()
        self.assertEqual(api.backend_api("watch").model, "grok-4.6")
        self.save("grok-4.7")
        api.configure_backend(GEMINI_API, "fake-token", GEMINI_FLASH, background=True)
        self.assertEqual(api.backend_api("watch").model, "gemini-3.1-flash-lite")

    async def test_quick_first_deadline_falls_back_without_new_provider(self):
        self.create.side_effect = [asyncio.TimeoutError(), answer("ok")]
        with tools.owner_turn(self.ctx, "我回来啦", True):
            self.assertEqual(await self.collect(), ["ok"])
        self.assertEqual([(c.kwargs["model"], c.kwargs["reasoning_effort"]) for c in
                          self.create.await_args_list], [(GEMINI_LITE, "minimal"), (GEMINI_FLASH, "low")])
        m = performance.snapshot()["rows"][0]
        self.assertEqual((m["task"], m["calls"], m["retries"]), ("quick", 1, 1))

    async def test_quick_disabled_by_manual_model_effort_quality_or_media(self):
        for extra in [{"JIKIMAO_CHAT_MODEL": GEMINI_FLASH}, {"JIKIMAO_CHAT_EFFORT": "medium"},
                      {"JIKIMAO_MODEL_PROFILE": "quality"}, {"JIKIMAO_QUICK_REPLY": "0"}]:
            with patch.dict(os.environ, extra), tools.owner_turn(self.ctx, "你好", True):
                self.create.return_value = answer("ok")
                await self.collect()
                self.assertEqual(self.create.await_args.kwargs["model"], GEMINI_FLASH)
        with tools.owner_turn(self.ctx, "你好", True):
            self.create.return_value = answer("ok")
            await self.collect(messages=[{"role": "user", "content": [{"type": "image_url"}]}])
            self.assertEqual(self.create.await_args.kwargs["model"], GEMINI_FLASH)

    async def test_cut_off_or_bad_tool_calls_never_execute(self):
        for events in [(tool("{}", None),), (tool("{}", "length"),), (tool("[]"),),
                       (tool('{"name":"x"'),), (tool("{}", uid=""),), (tool("{}", None), asyncio.TimeoutError())]:
            self.create.reset_mock()
            s = Stream(*events)
            self.create.return_value = s
            self.assertFalse(any(isinstance(p, list) for p in await self.collect()))
            self.create.assert_awaited_once()
            s.close.assert_awaited_once()

    async def test_no_replay_after_partial_content_and_cancel_closes_stream(self):
        s = Stream((Obj(content="first"), None), asyncio.TimeoutError())
        self.create.return_value = s
        self.assertEqual(await self.collect(), ["first"])
        self.create.assert_awaited_once()
        cancelled = Stream(asyncio.CancelledError())
        self.create.return_value = cancelled
        with self.assertRaises(asyncio.CancelledError):
            await self.collect()
        cancelled.close.assert_awaited_once()

    async def test_full_tool_stream_retains_provider_metadata(self):
        delta, finish = tool('{"name":', None)
        delta.tool_calls[0].extra_content = {"google": {"thought_signature": "ignore-this"}}
        part = Obj(index=0, id=None, function=Obj(name="", arguments='"示例"}'))
        self.create.return_value = Stream((delta, finish), (Obj(tool_calls=[part]), "tool_calls"))
        outputs = await self.collect()
        call = outputs[0][0]
        self.assertEqual(json.loads(call.function.arguments)["name"], "示例")
        self.assertNotIn("ignore-this", repr(call))
        self.assertNotIn("ignore-this", json.dumps(performance.snapshot()))

    async def test_inflight_socket_retains_client_until_final_follow_up(self):
        self.brain._lease = llm._Lease(self.sdk)
        second = Obj(api_key="other", chat=Obj(completions=Obj(create=AsyncMock())), close=AsyncMock())
        self.create.side_effect = [answer("first"), answer("second")]
        async with self.brain.pinned() as turn:
            self.assertEqual(await self.collect(turn), ["first"])
            old = self.brain.replace_client(second)
            self.brain.base_url = XAI_API
            await old.close_if_idle()
            self.sdk.close.assert_not_awaited()
            self.assertEqual(await self.collect(turn), ["second"])
            second.chat.completions.create.assert_not_awaited()
        self.sdk.close.assert_awaited_once()
        await self.brain.close()
        second.close.assert_awaited_once()

    async def test_explicit_rejection_is_never_retried(self):
        for status in (400, 401, 403, 404, 429):
            self.create.reset_mock()
            response = httpx.Response(status, request=httpx.Request("POST", GEMINI_API))
            self.create.side_effect = APIStatusError("reject", response=response, body={})
            await self.collect()
            self.create.assert_awaited_once()

    async def test_background_fallback_uses_frozen_route_and_separate_effort(self):
        with patch.dict(os.environ, {"JIKIMAO_WATCH_FALLBACK_MODEL": GEMINI_FLASH}):
            route = api.backend_api("watch")
        api.configure_backend(XAI_API, "other", "grok-4.6", background=True)
        client = AsyncMock()
        client.post.side_effect = [httpx.ReadError("failed"), httpx.Response(200, json={})]

        async def send(model, meter):
            await task_budget.post(client, "watch", route.url, route=route, measured=meter,
                                   json={"model": model, "max_tokens": 512})
            return "ok"

        self.assertEqual(await task_budget.with_fallback("watch", route, send), "ok")
        args = [c.kwargs["json"] for c in client.post.await_args_list]
        self.assertEqual([b["reasoning_effort"] for b in args], ["minimal", "low"])
        self.assertEqual([b["max_tokens"] for b in args], [512, 1024])
        self.assertEqual(task_budget.snapshot()["tasks"]["watch"]["used"], 2)
        self.assertEqual(performance.snapshot()["rows"][0]["retries"], 1)

    def test_review_config_and_provider_scope(self):
        self.assertEqual(_review_config(Obj(effort="medium"), .2, 200), {
            "thinkingConfig": {"thinkingLevel": "medium"}, "temperature": .2, "maxOutputTokens": 2048})
        self.assertNotIn("thinkingConfig", _review_config(Obj(effort=""), .1, 200))

    def test_metrics_ignore_failures_in_median_and_never_mix_old_models(self):
        def log(name, ms, ok):
            m = performance.Measurement("chat")
            m.attempt(name, "medium")
            m._first = ms
            m.finish(ok)
            m.finish(ok)

        log(GEMINI_LITE, 500, True)
        log(GEMINI_FLASH, 100, True)
        log(GEMINI_FLASH, 10, False)
        log(GEMINI_FLASH, 200, True)
        m = performance.snapshot()["rows"][0]
        self.assertEqual((m["first_ms"], m["calls"], m["successes"]), (150, 3, 2))
        for _ in range(40):
            log("https://name:secret@example.invalid/v1", 50, False)
        row = performance.snapshot()["rows"][0]
        self.assertEqual(row["calls"], performance.WINDOW)
        self.assertIsNone(row["first_ms"])
        self.assertNotIn("secret", str(row))

    def test_token_usage_stream_overwrites_cumulative_counts_and_ignores_raw_fields(self):
        m = performance.Measurement("watch")
        m.attempt(GEMINI_FLASH)
        m.usage(Obj(prompt_tokens=40, total_tokens=50))
        m.usage({"prompt_tokens": 40, "total_tokens": 55, "prompt": "secret"})
        m.usage({"prompt_tokens": False, "total_tokens": "secret"})
        m.finish(True)
        row = performance.snapshot()["rows"][0]
        self.assertEqual((row["reported"], row["prompt_tokens"], row["total_tokens"]), (1, 40, 55))
        self.assertNotIn("secret", str(row))
        m = performance.Measurement("review_search")
        m.attempt(GEMINI_FLASH)
        m.usage({"promptTokenCount": 18, "totalTokenCount": 48})
        m.finish(True)
        self.assertEqual(performance.snapshot()["rows"][-1]["total_tokens"], 48)

    async def test_only_google_opts_into_stream_usage(self):
        for endpoint in (GEMINI_API, XAI_API, policy.DEFAULT_PROXY):
            self.brain.base_url = endpoint
            self.create.return_value = answer("ok")
            await self.collect()
            self.assertEqual("stream_options" in self.create.await_args.kwargs, endpoint == GEMINI_API)

    async def test_one_first_audio_sample_across_child_tasks(self):
        with patch.object(performance, "_audio", defaultdict(lambda: deque(maxlen=32))):
            async def sent():
                performance.audio_sent()

            with performance.conversation():
                performance.note_route("quick")
                await asyncio.gather(sent(), sent(), sent())
            with performance.conversation(audio_input=True):
                performance.note_route("chat")
                await sent()
            with performance.conversation(enabled=False):
                await sent()
            performance.audio_sent()
            stats = performance.snapshot()["audio"]
            self.assertEqual([(r["task"], r["calls"]) for r in stats], [("quick", 1), ("voice", 1)])
