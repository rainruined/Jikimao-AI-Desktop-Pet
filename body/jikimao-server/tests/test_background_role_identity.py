"""Private, synthetic role contexts. Never start a model, capture a screen or play a sound."""
from contextlib import ExitStack
from datetime import date, datetime, timedelta, timezone
import json
import os
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace as NS
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, MagicMock, patch

from jikimao_server import chat_history_manager as history, conversation_language as lang
from jikimao_server import jikimao_idle_peek as peek, jikimao_memory as memory
from jikimao_server import jikimao_tap as tap, owner_identity as identity
from jikimao_server.conversations import single_conversation as single
from jikimao_server.jikimao_tts_prefetch import SpeechTurn
from jikimao_server.memory_scope import DEFAULT_ROLE, bind_role, memory_dir
from jikimao_server.time_answer import clock_reply


class BackgroundRoles(IsolatedAsyncioTestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        stack.enter_context(patch.dict(os.environ, {
            "JIKIMAO_MEMORY_DIR": str(root / "memory"), "JIKIMAO_HISTORY_DIR": str(root / "history"),
            "JIKIMAO_MEMORY_FILE": "", "JIKIMAO_DEV_PREVIEW": "0", "JIKIMAO_PORTABLE": "1",
        }))
        stack.enter_context(patch.object(identity, "_role_addresses", {}))
        stack.enter_context(bind_role("private-role-id"))
        self.choose("zh-en")

    def choose(self, code):
        lang.save_language(lang.ConversationLanguage(language=code))

    def test_identity_follows_role_and_respects_explicit_names(self):
        ctx = NS(character_config=NS(human_name="old name"))
        for language, name in (("en", "Master"), ("zh-en", "Master"), ("en-zh", "Master"),
                               ("ko-zh", "주인님"), ("zh", "主人"), ("zh-ko", "主人")):
            with self.subTest(language=language):
                self.choose(language)
                self.assertEqual(single._speaker_name(ctx), name)
                block = identity.identity_block()
                self.assertIn(name, block)
                self.assertNotRegex(block, "[ぁ-ゖァ-ヺ]|old name")
        self.choose("zh-en")
        with bind_role(DEFAULT_ROLE):
            self.choose("zh-en")
            self.assertIn("ご主人様", identity.identity_block())
        identity.save_identity(identity.OwnerIdentity(address_as="Captain"))
        self.assertEqual(single._speaker_name(ctx), "Captain")
        identity.publish_role_addresses({"private-role-id": "先生"})
        self.assertEqual(single._speaker_name(ctx), "先生")
        with bind_role(DEFAULT_ROLE):
            self.assertEqual(identity.owner_address().identity.address_as, "Captain")

    def test_summary_uses_generic_labels_and_does_not_export_profile_fields(self):
        identity.save_identity(identity.OwnerIdentity(display_name="hidden name", address_as="Captain"))
        uid = history.create_new_history("private-role-id")
        history.store_message("private-role-id", uid, "human", "I like chess.", "old name")
        history.store_message("private-role-id", uid, "ai", "Me too!", "old character")
        history.store_message("private-role-id", uid, "human", "Guest request", "别人")
        history.store_message("private-role-id", uid, "ai", "Private response")
        with patch.object(memory, "_ask_brain", return_value='{"add_profile":["用户喜欢国际象棋"]}') as ask:
            memory.run_daily_summary(date.today() + timedelta(days=1))
        prompt = ask.call_args.args[0]
        self.assertIn("用户: I like chess.\n当前角色: Me too!", prompt)
        self.assertIn("当前角色说的话", prompt)
        for hidden in ("private-role-id", "极其猫", "主人", "hidden name", "old character",
                       "old name", "Captain", "Guest request", "Private response"):
            self.assertNotIn(hidden, prompt)
        system = memory.memory_block()
        self.assertIn("用户喜欢国际象棋", system)
        self.assertIn("Captain", system)
        self.assertNotRegex(system, "[ぁ-ゖァ-ヺ]")

    async def test_peek_preserves_privacy_without_prescribing_the_cats_voice(self):
        for role in (DEFAULT_ROLE, "private-role-id"):
            target = peek.Foreground(123, 456, "fixture.exe", "private title")
            speak = AsyncMock()
            state = peek.PeekState("fixture", enabled=True, speak_cb=speak,
                                   pending=peek.Pending(target, "one", time.monotonic()))
            response = MagicMock()
            response.json.return_value = {"choices": [{"message": {
                "content": '{"speak":true,"reason":"sunset"}'}}]}
            with (self.subTest(role=role), bind_role(role), patch.object(peek, "_states", {"fixture": state}),
                  patch.object(peek, "inspect_foreground_window", return_value=target),
                  patch.object(peek, "_active", return_value=True),
                  patch.object(peek.initiative, "claim", return_value=True),
                  patch.object(peek, "backend_api", return_value=NS(url="fixture", model="fixture", headers={})),
                  patch.object(peek, "background_client", return_value=MagicMock()),
                  patch.object(peek.task_budget, "post", new=AsyncMock(return_value=response)) as post):
                await peek.handle_peek_frame("fixture", "data:image/jpeg;base64,AA==", "one", "123")
                judge = post.await_args.kwargs["json"]["messages"][0]["content"][0]["text"]
                prompt = speak.await_args.args[1]
                self.assertIn("sunset", prompt)
                self.assertIn("密码", judge)
                self.assertIn("私密聊天", judge)
                self.assertNotIn("private title", judge)
                self.assertEqual("极其猫" in judge, role == DEFAULT_ROLE)
                self.assertEqual("吃醋" in judge, role == DEFAULT_ROLE)
                self.assertEqual("ヤキモチ" in prompt, role == DEFAULT_ROLE)

    async def test_english_chinese_touch_wait_and_clock_have_no_japanese_rows(self):
        with bind_role("private-role-id"):
            settings = memory_dir() / "tap_replies.local.json"
        settings.write_text(json.dumps({"zh": {"head1": ["早安"]}, "en": {"head1": ["おはよう"]}}), "utf8")
        ctx = NS(character_config=NS(character_name="New", avatar="", conf_uid="private-role-id"),
                 live2d_model=None, agent_engine=NS(_memory=[]), tts_engine=NS(language="en"))
        for language in ("en-zh", "zh-en"):
            with bind_role("private-role-id"):
                self.choose(language)
            with (self.subTest(language=language), lang.language_turn("private-role-id"), SpeechTurn(ctx.tts_engine).bind(),
                  patch.object(tap, "load_lines", side_effect=AssertionError("read cat lines")),
                  patch.object(tap, "_memo", {}), patch.object(tap.asyncio, "sleep", new=AsyncMock()),
                  patch.object(tap, "audio_for", new=AsyncMock(return_value=None)) as render):
                send = AsyncMock()
                await tap.react(ctx, send, "head", 1)
                self.assertIn(render.await_args.args[1], tap._TAP_LINES["en"]["head1"])
                caption = json.loads(send.await_args_list[1].args[0])["display_text"]["text"]
                self.assertNotRegex(caption + str(ctx.agent_engine._memory), "[ぁ-ゖァ-ヺ]|喵")
                manager = NS(speak=AsyncMock())
                await single._say_before_tool(ctx, manager, send, "open_url")
                ticket = manager.speak.await_args.kwargs
                self.assertEqual(ticket["tts_text"], "Just a moment!")
                self.assertCountEqual(ticket["display_text"].text.splitlines(), ["Just a moment!", "稍等一下。"])
                when = datetime(2026, 1, 1, 8, 30, tzinfo=timezone.utc)
                rows = single._localized(clock_reply("现在几点", now=when, tz=timezone.utc))
                self.assertCountEqual(rows, ["现在是 08:30。", "It's 08:30."])
