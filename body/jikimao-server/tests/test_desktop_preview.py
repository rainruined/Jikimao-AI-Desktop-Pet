"""Synthetic, offline first-run examples and role-aware connection checks."""
from itertools import permutations
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

import httpx

from jikimao_server import backend_api as api
from jikimao_server.agent.stateless_llm import openai_compatible_llm as compatible
from jikimao_server.desktop_preview import preview_reply, preview_speech
from jikimao_server.model_policy import DEFAULT_PROXY, GEMINI_API, GEMINI_FLASH, XAI_API


class PreviewConnection(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        original = api._configured
        self.addCleanup(setattr, api, "_configured", original)
        env = patch.object(api, "effective_env", return_value={"JIKIMAO_PORTABLE": "1"})
        self.addCleanup(env.stop)
        self.environment = env.start()

    def configure(self, endpoint=GEMINI_API, *, role="demo", key="", local=False, reason=""):
        api.configure_backend(endpoint, key, GEMINI_FLASH, role_id=role, local_model=local, blocked=bool(reason))
        return NS(base_url=endpoint, model=GEMINI_FLASH, local_model=local, connection_blocked=reason,
                  client=NS(base_url=endpoint + "/", api_key=key))

    async def test_fresh_install_and_new_role_match_the_actual_sdk_without_a_request(self):
        for reason in ("", "key"):
            self.configure(reason=reason)
            transport = httpx.MockTransport(lambda _: self.fail("Unexpected network request"))
            async with httpx.AsyncClient(transport=transport) as client:
                with patch.object(compatible, "DefaultAsyncHttpxClient", return_value=client):
                    llm = compatible.AsyncLLM(model=GEMINI_FLASH, base_url=GEMINI_API, llm_api_key="",
                                              connection_blocked=reason, role_scoped=bool(reason))
                    self.assertTrue(api.desktop_key_missing("demo", llm))

    def test_unavailable_or_keyless_is_not_always_unconfigured(self):
        for kwargs in (
            {"key": "fixture"}, {"role": ""}, {"role": "other"}, {"reason": "invalid"},
            {"endpoint": DEFAULT_PROXY}, {"endpoint": DEFAULT_PROXY, "reason": "proxy"},
            {"endpoint": "http://127.0.0.1:11434/v1", "local": True},
            {"endpoint": "http://127.0.0.1:11434/v1", "local": True, "reason": "key"},
            {"endpoint": "https://example.invalid/v1"},
        ):
            with self.subTest(options=kwargs):
                self.assertFalse(api.desktop_key_missing("demo", self.configure(**kwargs)))
        self.assertTrue(api.desktop_key_missing("demo", self.configure(endpoint=XAI_API)))
        self.assertTrue(api.desktop_key_missing("demo", self.configure(
            endpoint="https://example.invalid/v1", reason="key")))
        self.environment.return_value = {"JIKIMAO_PROXY": GEMINI_API, "JIKIMAO_KEY": "fixture"}
        self.assertFalse(api.desktop_key_missing("demo", self.configure()))

    def test_stale_or_incomplete_client_never_intercepts_a_turn(self):
        llm = self.configure()
        self.assertFalse(api.desktop_key_missing("demo", None))
        self.assertFalse(api.desktop_key_missing("demo", NS()))
        for target, attr, value in (
            (llm, "model", "changed"), (llm, "base_url", XAI_API), (llm, "connection_blocked", "proxy"),
            (llm.client, "base_url", XAI_API), (llm.client, "api_key", "fixture"), (llm, "client", None),
        ):
            with patch.object(target, attr, value):
                self.assertFalse(api.desktop_key_missing("demo", llm))


class PreviewReplies(unittest.TestCase):
    def test_only_an_enabled_bundled_voice_can_read_known_short_examples(self):
        rows = preview_reply("你好", "ja-zh")
        for provider, enabled, language in (
                ("bundled", False, "ja"), ("bundled", True, "ko"), ("bundled", True, "en"),
                ("windows", True, "ja"), ("edge", True, "zh"), ("voicevox", True, "ja")):
            voice = NS(choice=NS(provider=provider), enabled=enabled, language=language)
            self.assertEqual(preview_speech(rows, voice), "")
        voice = NS(choice=NS(provider="bundled"), enabled=True, language="ja")
        self.assertEqual(preview_speech(("untrusted text", ""), voice), "")
        self.assertEqual(preview_speech(rows, voice), rows[0])

    def test_greetings_goodbyes_cheers_help_and_unknown_phrases(self):
        for translations in (
            ("zh", "你好", "再见", "给我打打气", "你能做什么", "设置 & API", "时间", "日期"),
            ("en", "Hello!", "goodbye", "Cheer me up!", "What can you do?", "Settings & API", "time", "date"),
            ("ja", "こんにちは", "またね", "応援して", "何ができるの？", "設定 & API", "時刻", "日付"),
            ("ko", "안녕", "또 봐", "응원해 줘", "뭘 할 수 있어요?", "설정 및 API", "시간", "날짜"),
        ):
            code, greeting, bye, cheer, help_text, settings, time, date = translations
            with self.subTest(code=code):
                rows = [preview_reply(text, code) for text in (greeting, bye, cheer, help_text, "???")]
                self.assertEqual(len(set(rows)), len(rows))
                self.assertTrue(all(first and not second for first, second in rows))
                self.assertTrue(all(settings not in first for first, _ in rows[:3]))
                self.assertTrue(all(settings in first for first, _ in rows[3:]))
                self.assertTrue(all(word in rows[3][0] for word in (time, date)))

    def test_explicit_pairs_and_fresh_default(self):
        for first, second in permutations(("ja", "zh", "en", "ko"), 2):
            rows = preview_reply("你好！", f"{first}-{second}")
            self.assertEqual(rows, tuple(preview_reply("こんにちは", code)[0] for code in (first, second)))

    def test_greeting_follows_character_preset_even_when_input_or_menu_language_differs(self):
        for preset in ("default", "ja-en", "ja", "ja-ko", "en-zh", "en", "en-ja", "en-ko"):
            expected = preview_reply("你好", "ja-zh" if preset == "default" else preset)
            for greeting in ("你好", "ＨＥＬＬＯ！", "こんにちは", "안녕!"):
                with self.subTest(preset=preset, greeting=greeting):
                    self.assertEqual(preview_reply(greeting, preset), expected)
                    voice = NS(choice=NS(provider="bundled"), enabled=True,
                               language="en" if preset.startswith("en") else "ja")
                    self.assertEqual(preview_speech(expected, voice), expected[0])

    def test_no_matching_prefixes_or_echoing_input(self):
        expected = preview_reply("?", "zh")
        for text in ("你好，帮我打开软件", "hello, look up this address", "你好" + " " * 200 + "再见", "你好\n你好"):
            self.assertEqual(preview_reply(text, "zh"), expected)
        self.assertEqual(preview_reply("你好", "zh", attachment=True), expected)
