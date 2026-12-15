"""Exercise identity settings in real per-turn prompts using fabricated data only."""
import asyncio
import datetime
import time
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

from pydantic import ValidationError

from legacy_identity_fixture import LEGACY_ADDRESS, LEGACY_TRANSLATION, use_preview_address
from jikimao_server import jikimao_memory as memory
from jikimao_server import jikimao_idle_peek as peek
from jikimao_server import jikimao_reminders as reminders
from jikimao_server import jikimao_desktop_audio as desktop_audio
from jikimao_server import jikimao_watch_memory as watch
from jikimao_server.agent.input_types import BatchInput, ImageData, ImageSource, TextData, TextSource
from jikimao_server.agent.agents.basic_memory_agent import BasicMemoryAgent
from jikimao_server.memory_scope import DEFAULT_ROLE, bind_role, facts_path, memory_root
from jikimao_server.owner_identity import (
    _preview_address, OwnerIdentity, owner_address, read_identity, save_identity,
)


class OwnerIdentityTests(unittest.TestCase):
    def setUp(self):
        use_preview_address(self)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        env = patch.dict(os.environ, {
            "JIKIMAO_MEMORY_DIR": temp.name,
            "JIKIMAO_MEMORY_FILE": "",
            "JIKIMAO_ANIME_MEMORY_FILE": "",
        })
        env.start()
        self.addCleanup(env.stop)
        self.path = Path(temp.name) / "owner_identity.local.json"

    def test_installer_never_reads_preview_nickname_even_when_preview_is_enabled(self):
        with patch.dict(os.environ, JIKIMAO_DEV_PREVIEW="1", JIKIMAO_PORTABLE="1"), \
                patch.object(Path, "read_bytes") as read:
            self.assertEqual(_preview_address(), ("", ""))
            read.assert_not_called()

    def test_unconfigured_source_and_invalid_nickname_are_neutral(self):
        with patch.dict(os.environ, JIKIMAO_DEV_PREVIEW="0", JIKIMAO_PORTABLE="0"), \
                patch.object(Path, "read_bytes") as read:
            self.assertEqual(_preview_address(), ("", ""))
            read.assert_not_called()
            os.environ["JIKIMAO_DEV_PREVIEW"] = "1"
            for data in (b"{}", b"invalid", b'{"address":"a\\nb","translation":"test"}'):
                read.return_value = data
                self.assertEqual(_preview_address(), ("", ""))
            read.return_value = json.dumps({"address": LEGACY_ADDRESS, "translation": LEGACY_TRANSLATION}).encode()
            self.assertEqual(_preview_address(), (LEGACY_ADDRESS, LEGACY_TRANSLATION))

    def test_no_implicit_sharing_from_mcp_or_summary(self):
        memory.run_memory_tool("remember", {
            "fact": "主人喜欢的角色叫夜猫", "tier": "core", "address_as": "夜猫",
        })
        memory._commit_summary(datetime.date(2026, 5, 1), {
            "add_profile": ["主人叫雨夜"], "display_name": "雨夜",
        })
        self.assertIn("雨夜", memory.memory_block())
        with bind_role("fish"):
            self.assertEqual(memory.memory_block("夜猫"), "")
            self.assertEqual(read_identity(), OwnerIdentity())
        self.assertFalse(self.path.exists())

    def test_only_explicit_fields_cross_roles_even_without_a_private_file(self):
        memory.add_fact("秘密是风铃", "core")
        with bind_role("fish"):
            owner = OwnerIdentity(display_name=" 雨 ", address_as="小雨")
            self.assertEqual(save_identity(owner), owner)
            self.assertEqual(memory_root(), self.path.parent)
            self.assertFalse(facts_path().exists())
            self.assertIn("小雨", memory.memory_block())
            self.assertNotIn("风铃", memory.memory_block("风铃"))
            memory.add_fact("我们一起看鲸鱼")
        self.assertEqual(json.loads(self.path.read_text("utf-8")),
                         {"display_name": "雨", "address_as": "小雨"})
        self.assertEqual(read_identity(), owner)
        self.assertIn("小雨", memory.memory_block())
        self.assertIn("风铃", memory.memory_block())
        self.assertNotIn("鲸鱼", memory.memory_block("鲸鱼"))
        self.assertEqual(memory.load_facts(), ["秘密是风铃"])

    def test_role_prompt_updates_on_next_turn_without_mutating_core_or_persona(self):
        memory.add_fact("以前叫主人旧名字", "core")
        before = facts_path().read_bytes()
        actor = BasicMemoryAgent(llm=Mock(), system="角色核心不变", live2d_model=Mock())
        self.assertNotIn("新称呼", actor._system)
        save_identity(OwnerIdentity(address_as="新称呼"))
        with bind_role(DEFAULT_ROLE):
            actor._live2d_model = Mock(name="another appearance")
            actor._refresh_long_term_memory(watching=True)
        self.assertTrue(actor._system.startswith("角色核心不变"))
        self.assertLess(actor._system.index("旧名字"), actor._system.index("新称呼"))
        self.assertIn("優先", actor._system)
        save_identity(OwnerIdentity(display_name="新网名"))
        actor._refresh_long_term_memory()
        self.assertNotIn("新称呼", actor._system)
        self.assertIn("新网名", actor._system)
        with bind_role("fish"):
            save_identity(OwnerIdentity())
            self.assertEqual(memory.memory_block(), "")
        actor._refresh_long_term_memory()
        self.assertNotIn("新网名", actor._system)
        self.assertIn("旧名字", actor._system)
        self.assertEqual(before, facts_path().read_bytes())
        self.assertEqual(self.path.read_text("utf-8"), "{}")

    def test_voice_messages_follow_active_role_and_mode_even_after_agent_creation(self):
        actor = BasicMemoryAgent(llm=Mock(), system="离线测试", live2d_model=Mock())
        actor._memory = [{"role": "user", "content": "（別人の声）测试"}]

        def turn(*, screen=False, stranger=False):
            batch = BatchInput(
                [TextData(TextSource.INPUT, "测试")],
                images=[ImageData(ImageSource.SCREEN, "data:image/jpeg;base64,AA==", "image/jpeg")]
                if screen else None,
                metadata={"client_uid": "example", "skip_memory": True,
                          "speaker": "stranger" if stranger else "owner",
                          "user_audio_b64": None if screen else "AA=="},
            )
            with (patch.object(watch, "timeline_block", return_value=""),
                  patch.object(watch, "is_shared", return_value=False),
                  patch.object(watch, "chat_audio_cursor", return_value="fixture"),
                  patch.object(desktop_audio, "peek_clip", return_value=("AA==", 1., 1.))):
                contents = actor._to_messages(batch, window=([], ""))[-1]["content"]
            return "".join(item["text"] for item in contents if item["type"] == "text")

        for portable, role, legacy in (("0", DEFAULT_ROLE, True), ("1", DEFAULT_ROLE, False),
                                       ("0", "new-pet", False), ("1", "new-pet", False)):
            with self.subTest(portable=portable, role=role), bind_role(role), patch.dict(
                    os.environ, JIKIMAO_PORTABLE=portable):
                microphone, clip = turn(), turn(screen=True)
                self.assertIn("肉声", microphone)
                self.assertIn("動画", clip)
                for message in (microphone, clip):
                    self.assertEqual(LEGACY_ADDRESS in message, legacy)
                    self.assertNotIn("{owner}", message)
                guest = turn(stranger=True)
                self.assertNotIn(LEGACY_ADDRESS, guest)
                self.assertIn("ツールも一切使いません", guest)
        with bind_role(DEFAULT_ROLE), patch.dict(os.environ, JIKIMAO_PORTABLE="0"):
            save_identity(OwnerIdentity(address_as="白鹭"))
            self.assertNotIn(LEGACY_ADDRESS, turn())
            self.assertNotIn("白鹭", turn(stranger=True))
            self.assertIn("白鹭", memory.memory_block())
            save_identity(OwnerIdentity())
            self.assertIn(LEGACY_ADDRESS, turn())

    def test_background_prompts_use_the_active_role_without_reading_devices(self):
        async def prompts():
            timer = AsyncMock(side_effect=asyncio.CancelledError())
            with (patch.object(reminders, "_tasks", {}),
                  patch.object(reminders, "_pop_due_reminders", return_value=[{"message": "散步"}]),
                  patch.object(reminders.asyncio, "sleep", new=AsyncMock())):
                reminders.start_client("fixture", timer, lambda _: False)
                await reminders._tasks["fixture"]
            window = peek.Foreground(123, 456, "fixture.exe", "fixture")
            mention = AsyncMock()
            state = peek.PeekState("fixture", enabled=True, speak_cb=mention,
                                   pending=peek.Pending(window, "token", time.monotonic()))
            with (patch.object(peek, "_states", {"fixture": state}),
                  patch.object(peek, "inspect_foreground_window", return_value=window),
                  patch.object(peek, "_active", return_value=True),
                  patch.object(peek, "_judge_peek_frame", new=AsyncMock(return_value=(True, "花火"))),
                  patch.object(peek.initiative, "claim", return_value=True)):
                await peek.handle_peek_frame("fixture", "data:image/jpeg;base64,AA==", "token", "123")
            return timer.await_args.args[1], mention.await_args.args[1]

        for portable, role, legacy in (("0", DEFAULT_ROLE, True), ("1", DEFAULT_ROLE, False),
                                       ("0", "new-pet", False)):
            with self.subTest(portable=portable, role=role), bind_role(role), patch.dict(
                    os.environ, JIKIMAO_PORTABLE=portable):
                timer, peek_prompt = asyncio.run(prompts())
                self.assertIn("散步", timer)
                self.assertIn("花火", peek_prompt)
                self.assertEqual(LEGACY_ADDRESS in timer, legacy)
                self.assertEqual(LEGACY_ADDRESS in peek_prompt, legacy)
        with bind_role(DEFAULT_ROLE), patch.dict(os.environ, JIKIMAO_PORTABLE="0"):
            save_identity(OwnerIdentity(address_as="铃声"))
            self.assertNotIn(LEGACY_ADDRESS, str(asyncio.run(prompts())))

    def test_portable_name_is_never_inferred_from_legacy_or_display_data(self):
        with patch.dict(os.environ, JIKIMAO_PORTABLE="1"):
            self.assertFalse(owner_address().legacy)
            self.assertFalse(owner_address().accepts(LEGACY_ADDRESS))
            save_identity(OwnerIdentity(address_as=LEGACY_ADDRESS))
            self.assertFalse(owner_address().legacy)
            self.assertTrue(owner_address().accepts(LEGACY_ADDRESS))
        with patch.dict(os.environ, JIKIMAO_PORTABLE="0"):
            save_identity(OwnerIdentity(display_name="风铃"))
            self.assertFalse(owner_address().legacy)
            save_identity(OwnerIdentity())
            self.assertTrue(owner_address().legacy)
            self.assertFalse(owner_address("other").legacy)

    def test_invalid_or_expanded_settings_fail_closed(self):
        for bad in ({"display_name": 1}, {"display_name": "A" * 33},
                    {"address_as": "猫" * 25}, {"address_as": "a\nb"},
                    {"display_name": "a\u202eb"}, {"address_as": "\u2028"},
                    {"display_name": "不该注入", "favorites": ["私密偏好"]}):
            with self.subTest(bad=bad), self.assertRaises(ValidationError):
                OwnerIdentity.model_validate(bad)
        self.assertEqual(OwnerIdentity(address_as="   "), OwnerIdentity())
        memory.add_fact("已有记忆")
        plain = memory.memory_block()
        for raw in ('{"display_name":"不该注入","favorites":["私密偏好"]}', '{broken'):
            self.path.write_text(raw, encoding="utf-8")
            self.assertEqual(memory.memory_block(), plain)
            self.assertEqual(self.path.read_text("utf-8"), raw)
