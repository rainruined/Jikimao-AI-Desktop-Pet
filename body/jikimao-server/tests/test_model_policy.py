"""Offline model routing tests. No server, configuration files or SDK client setup."""

import asyncio
import unittest
from functools import partial
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from jikimao_server.agent.stateless_llm import openai_compatible_llm as llm
from jikimao_server.backend_api import (
    backend_api, configure_backend, foreground_auth, updated_config_key,
)
from jikimao_server.model_policy import DEFAULT_PROXY, foreground_models, model_for


FAST = "gemini-3.8-flash(low)"
FLASH = "gemini-3.8-flash"
DEEP_LOW = "gemini-4-hydrogen(low)"
DEEP = "gemini-4-hydrogen"


def front(model=FAST, url=DEFAULT_PROXY, image=False, **env):
    return foreground_models(model, url, has_image=image, environ=env)


class ModelPolicyTests(unittest.TestCase):
    def test_low_and_unknown_do_not_use_hydrogen_by_default(self):
        for profile in ("", "low", "misspelled"):
            env = {"JIKIMAO_MODEL_PROFILE": profile}
            for task in (
                "chat", "vision", "watch", "anime_summary", "summary", "peek",
                "transcribe", "tap", "anime_fallback", "watch_fallback",
            ):
                with self.subTest(profile=profile, task=task):
                    self.assertEqual(model_for(task, environ=env), FAST)
            self.assertEqual(model_for("review_search", environ=env), FLASH)

    def test_balanced_prioritizes_summaries(self):
        env = {"JIKIMAO_MODEL_PROFILE": " Balanced "}
        self.assertEqual(front(**env), (FAST, FAST))
        self.assertEqual(front(image=True, **env), (FLASH, FAST))
        self.assertEqual(model_for("watch", environ=env), FAST)
        for task in ("anime_summary", "summary"):
            self.assertEqual(model_for(task, environ=env), DEEP_LOW)

    def test_quality_keeps_frequent_simple_tasks_fast(self):
        env = {"JIKIMAO_MODEL_PROFILE": "quality"}
        self.assertEqual(front(**env), (FLASH, FAST))
        self.assertEqual(front(image=True, **env), (DEEP_LOW, FAST))
        self.assertEqual(model_for("watch", environ=env), DEEP_LOW)
        for task in ("anime_summary", "summary"):
            self.assertEqual(model_for(task, environ=env), DEEP)
        for task in ("peek", "transcribe", "tap", "watch_fallback", "anime_fallback"):
            self.assertEqual(model_for(task, environ=env), FAST)

    def test_single_overrides_task_settings_and_retry(self):
        env = dict(
            JIKIMAO_MODEL_PROFILE="single", JIKIMAO_SINGLE_MODEL="my-alias",
            JIKIMAO_WATCH_MODEL="other", JIKIMAO_FALLBACK_MODEL="other",
            JIKIMAO_VISION_MODEL="other", JIKIMAO_WATCH_FALLBACK_MODEL="other",
        )
        for task in (
            "chat", "vision", "watch", "anime_summary", "summary", "review_search",
            "peek", "transcribe", "tap", "watch_fallback", "anime_fallback",
        ):
            self.assertEqual(model_for(task, environ=env), "my-alias")
        self.assertEqual(front(image=True, **env), ("my-alias", "my-alias"))
        self.assertEqual(front("custom", JIKIMAO_MODEL_PROFILE="single"), ("custom", "custom"))

    def test_task_keys_and_explicit_fallbacks(self):
        for task in (
            "watch", "anime_summary", "summary", "review_search", "transcribe",
            "peek", "tap", "watch_fallback", "anime_fallback",
        ):
            env = {f"JIKIMAO_{task.upper()}_MODEL": "   Proxy-Alias(low)  "}
            self.assertEqual(model_for(task, environ=env), "Proxy-Alias(low)")
        self.assertEqual(front(JIKIMAO_CHAT_MODEL="text"), ("text", "text"))
        self.assertEqual(
            front(image=True, JIKIMAO_VISION_MODEL="visual", JIKIMAO_FALLBACK_MODEL="b"),
            ("visual", "b"),
        )
        self.assertEqual(front(DEEP, JIKIMAO_FALLBACK_MODEL=""), (DEEP, DEEP))

    def test_anime_fallback_retains_watch_compatibility(self):
        env = {"JIKIMAO_WATCH_FALLBACK_MODEL": "backup"}
        self.assertEqual(model_for("anime_fallback", environ=env), "backup")
        env["JIKIMAO_ANIME_FALLBACK_MODEL"] = ""
        self.assertEqual(model_for("anime_fallback", environ=env), "")
        self.assertEqual(model_for("watch_fallback", environ=env), "backup")
        env["JIKIMAO_WATCH_FALLBACK_MODEL"] = ""
        self.assertEqual(model_for("watch_fallback", environ=env), "")

    def test_no_implicit_switch_from_custom_alias(self):
        custom = "gemini-custom(other)"
        self.assertEqual(front(custom, image=True, JIKIMAO_MODEL_PROFILE="quality"),
                         (custom, custom))
        self.assertEqual(front(DEEP, JIKIMAO_MODEL_PROFILE="low"), (DEEP, FAST))
        self.assertEqual(model_for("watch_fallback", environ={"JIKIMAO_WATCH_MODEL": custom}), "")
        self.assertEqual(model_for("anime_fallback", environ={"JIKIMAO_ANIME_SUMMARY_MODEL": custom}), "")

    def test_only_the_configured_proxy_receives_overrides(self):
        env = dict(
            JIKIMAO_PROXY="http://localhost:9911/v1/",
            JIKIMAO_VISION_MODEL="vision", JIKIMAO_FALLBACK_MODEL="backup",
        )
        for url in ("https://example.invalid/v1", "http://localhost:9911/v1extra", DEFAULT_PROXY):
            self.assertEqual(front(FAST, url, True, **env), (FAST, FAST))
        self.assertEqual(front(FAST, "http://localhost:9911/v1", True, **env),
                         ("vision", "backup"))

    def test_mistyped_task_is_rejected(self):
        with self.assertRaises(ValueError):
            model_for("watchh", environ={})


class BackendTests(unittest.TestCase):
    def setUp(self):
        configure_backend("", "", "")
        self.addCleanup(configure_backend, "", "", "")

    def test_original_defaults_and_no_embedded_key(self):
        route = backend_api("watch", environ={})
        self.assertEqual(route.url, DEFAULT_PROXY + "/chat/completions")
        self.assertEqual(route.model, FAST)
        self.assertNotIn("Authorization", route.headers)
        native = backend_api("review_search", environ={})
        self.assertTrue(native.url.endswith("/v1beta/models/" + FLASH + ":generateContent"))

    def test_foreground_env_restricted_to_explicit_proxy(self):
        env = {"JIKIMAO_PROXY": "https://example.invalid/v1/", "JIKIMAO_KEY": "fixture"}
        self.assertEqual(foreground_auth("https://EXAMPLE.invalid/v1", "local", environ=env),
                         {"api_key": "fixture"})
        self.assertEqual(foreground_auth(DEFAULT_PROXY, "local", environ=env), {"api_key": "local"})
        self.assertEqual(foreground_auth(DEFAULT_PROXY, "local", environ={"JIKIMAO_KEY": "fixture"}),
                         {"api_key": "local"})
        unauthenticated = foreground_auth(DEFAULT_PROXY, None, environ={})
        self.assertEqual(unauthenticated["api_key"], "")
        self.assertIn("Authorization", unauthenticated["default_headers"])

    def test_live_update_never_carries_old_key_to_new_address(self):
        new = "https://example.invalid/v1"
        for value in ("", None, "old...mask", "****", "已配置"):
            self.assertEqual(updated_config_key(DEFAULT_PROXY, "old", new, value), "")
            self.assertEqual(updated_config_key(DEFAULT_PROXY, "old", DEFAULT_PROXY + "/", value), "old")
        self.assertEqual(updated_config_key(DEFAULT_PROXY, "old", new, " fresh "), "fresh")

    def test_foreground_constructor_uses_endpoint_auth(self):
        env = {"JIKIMAO_PROXY": "https://example.invalid/v1", "JIKIMAO_KEY": "fixture"}
        with patch.object(llm, "foreground_auth", partial(foreground_auth, environ=env)), \
                patch.object(llm, "AsyncOpenAI") as sdk, patch.object(llm, "logger"):
            llm.AsyncLLM("custom", env["JIKIMAO_PROXY"], "stored")
            self.assertEqual(sdk.call_args.kwargs["api_key"], "fixture")
            llm.AsyncLLM("custom", DEFAULT_PROXY, "stored")
            self.assertEqual(sdk.call_args.kwargs["api_key"], "stored")

    def test_share_only_matching_endpoint_and_preserve_custom_model(self):
        configure_backend("https://EXAMPLE.invalid/service/v1/", "fixture-one", "custom")
        env = {"JIKIMAO_PROXY": "https://example.invalid/service/v1"}
        route = backend_api("watch", environ=env)
        self.assertEqual(route.model, "custom")
        self.assertEqual(route.fallback, "")
        self.assertEqual(route.headers["Authorization"], "Bearer fixture-one")
        self.assertNotIn("fixture-one", repr(route))
        self.assertEqual(backend_api("review_search", environ=env).url, "")
        for endpoint in (
            "https://example.invalid/v1", "https://example.invalid:9999/service/v1",
            "http://example.invalid/service/v1", "https://example.invalid.evil/service/v1",
        ):
            isolated = backend_api("tap", environ={
                "JIKIMAO_PROXY": endpoint, "JIKIMAO_SINGLE_MODEL": "custom",
            })
            self.assertNotIn("Authorization", isolated.headers)
        # Without a separately configured background service, unchecking a
        # custom endpoint now pauses the request before any proxy is consulted.
        with self.assertRaises(ValueError):
            backend_api("watch", environ={})

    def test_explicit_key_precedence_and_atomic_hot_update(self):
        configure_backend(DEFAULT_PROXY, "old", "custom-one")
        old = backend_api("summary", environ={})
        configure_backend(DEFAULT_PROXY, "new", "custom-two")
        self.assertEqual(old.model, "custom-one")
        self.assertEqual(old.headers["Authorization"], "Bearer old")
        route = backend_api("summary", environ={"JIKIMAO_KEY": "explicit"})
        self.assertEqual(route.model, "custom-two")
        self.assertEqual(route.headers["Authorization"], "Bearer explicit")
        request = route.request(b"{}")
        self.assertEqual(request.get_header("Authorization"), "Bearer explicit")
        self.assertNotIn("Authorization", request.headers)
        self.assertNotIn("Authorization", backend_api("summary", environ={"JIKIMAO_KEY": ""}).headers)

    def test_external_service_requires_explicit_model_and_does_not_assume_aliases(self):
        env = {"JIKIMAO_PROXY": "https://example.invalid/v1"}
        with self.assertRaises(ValueError):
            backend_api("tap", environ=env)
        self.assertEqual(front(DEEP, env["JIKIMAO_PROXY"], True, **env), (DEEP, DEEP))
        env["JIKIMAO_SINGLE_MODEL"] = "user-model"
        self.assertEqual(front(DEEP, env["JIKIMAO_PROXY"], True, **env), ("user-model", "user-model"))
        for task in ("tap", "watch", "anime_summary", "peek", "transcribe", "summary"):
            self.assertEqual(backend_api(task, environ=env).model, "user-model")

    def test_native_search_requires_opt_in_and_preserves_prefix(self):
        env = dict(JIKIMAO_PROXY="https://example.invalid/v1proxy/v1/",
                   JIKIMAO_REVIEW_SEARCH_MODEL="test/a?b", JIKIMAO_NATIVE_SEARCH="1")
        self.assertEqual(
            backend_api("review_search", environ=env).url,
            "https://example.invalid/v1proxy/v1beta/models/test%2Fa%3Fb:generateContent",
        )
        self.assertFalse(backend_api("review_search", environ={"JIKIMAO_NATIVE_SEARCH": "0"}).url)

    def test_reject_ambiguous_endpoints(self):
        for value in ("", "/v1", "ftp://example.invalid", "http://u:p@host/v1",
                      "http://host:port/v1", "https://host/path?key=x", "https://host/../v1"):
            with self.assertRaises(ValueError):
                backend_api("tap", environ={"JIKIMAO_PROXY": value})


class FakeStream:
    def __init__(self, timeout=False):
        self.timeout = timeout
        self.close = AsyncMock()

    async def __aiter__(self):
        if self.timeout:
            raise asyncio.TimeoutError()
        delta = SimpleNamespace(content="ok")
        yield SimpleNamespace(choices=[SimpleNamespace(delta=delta)])


class FrontendTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.bot = object.__new__(llm.AsyncLLM)
        self.bot.model = FAST
        self.bot.base_url = DEFAULT_PROXY
        self.bot.temperature = 0.5
        self.bot.support_tools = True
        self.create = AsyncMock()
        self.bot.client = SimpleNamespace(
            chat=SimpleNamespace(completions=SimpleNamespace(create=self.create))
        )
        self.messages = [{"role": "user", "content": [{"type": "image_url"}]}]
        self.env = {"JIKIMAO_MODEL_PROFILE": "quality"}

    async def collect(self):
        route = partial(foreground_models, environ=self.env)
        with patch.object(llm, "foreground_models", route), patch.object(llm, "logger"):
            return [part async for part in self.bot.chat_completion(self.messages)]

    async def test_only_last_user_turn_controls_vision(self):
        self.messages.append({"role": "user", "content": "text"})
        self.create.return_value = FakeStream()
        self.assertEqual(await self.collect(), ["ok"])
        params = self.create.await_args.kwargs
        self.assertEqual(params["model"], FLASH)
        self.assertEqual(params["messages"], self.messages)
        self.assertTrue(params["stream"])
        self.assertEqual(params["temperature"], 0.5)
        self.assertEqual(self.bot.model, FAST)

    async def test_first_chunk_timeout_retries_and_closes_both_streams(self):
        first, second = FakeStream(timeout=True), FakeStream()
        self.create.side_effect = [first, second]
        self.assertEqual(await self.collect(), ["ok"])
        self.assertEqual([c.kwargs["model"] for c in self.create.await_args_list], [DEEP_LOW, FAST])
        first.close.assert_awaited_once()
        second.close.assert_awaited_once()

    async def test_open_then_read_timeout_does_not_create_a_third_request(self):
        self.create.side_effect = [asyncio.TimeoutError(), FakeStream(timeout=True)]
        self.assertEqual(await self.collect(), [])
        self.assertEqual(self.create.await_count, 2)

    async def test_live_endpoint_change_does_not_redirect_retry(self):
        async def open_stream(**kwargs):
            if self.create.await_count == 1:
                self.bot.client = None
                self.bot.base_url = "https://example.invalid/v1"
                raise asyncio.TimeoutError()
            return FakeStream()

        self.create.side_effect = open_stream
        self.assertEqual(await self.collect(), ["ok"])
        self.assertEqual(self.create.await_count, 2)
