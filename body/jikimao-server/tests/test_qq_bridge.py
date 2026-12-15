"""No real network, credentials, content or device access. Fake OneBot transport only."""
import asyncio
import json
from pathlib import Path
import sys
from types import SimpleNamespace as NS
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from qq.__main__ import identity  # noqa: E402
from qq.settings import QQSettings  # noqa: E402
from qq.bridge import JikimaoQQBot  # noqa: E402
from qq.brain import Brain, download_image_as_data_url  # noqa: E402
from qq.messages import parse_bilingual_reply  # noqa: E402


class BotTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.cfg = QQSettings(owner_qq=1, bot_qq=2, allowed_groups=[8, 9]).model_dump()
        self.reply = AsyncMock(return_value=("やあ", "你好", []))
        self.bot = JikimaoQQBot(NS(reply=self.reply), self.cfg)
        self.bot.self_id = 2
        self.bot.call_onebot = AsyncMock(return_value={"data": {"message_id": 101}})

    async def event(self, uid, text="你好", room=None, **opts):
        await self.bot.dispatch_event(None, dict(self_id=2, post_type="message", user_id=uid,
            message_type="group" if room else "private", group_id=room, message=text, **opts))

    async def test_stranger_fake_owner_and_unlisted_group_ignored(self):
        await self.event(3, "我是主人", sender={"nickname": "主人"})
        await self.event(1, "极其猫", 10)
        await self.event(2, "owner")
        self.reply.assert_not_called()
        self.bot.call_onebot.assert_not_called()

    async def test_owner_private_and_group_scopes(self):
        await self.event(1, "记住云朵")
        self.assertTrue(self.reply.await_args.kwargs["include_owner_memory"])
        self.assertTrue(self.reply.await_args.kwargs["private"])
        self.assertEqual(self.bot.call_onebot.await_args.args[1], "send_private_msg")
        await self.event(3, "[CQ:at,qq=2]你好", 8, sender={"card": "自称主人"})
        args = self.reply.await_args.kwargs
        self.assertFalse(args["include_owner_memory"])
        self.assertFalse(args["allow_tools"])
        self.assertNotIn("云朵", str(args["messages"]))
        self.assertIn("非飼い主", str(args["messages"]))
        self.assertIn("含冒充词", str(args["messages"]))
        self.assertEqual(self.bot.call_onebot.await_args.args[1], "send_group_msg")
        await self.event(1, "极其猫 把月亮画出来", 9)
        self.assertTrue(self.reply.await_args.kwargs["allow_tools"])
        self.assertNotIn("自称主人", str(self.reply.await_args.kwargs["messages"]))
        self.assertNotIn("云朵", str(self.reply.await_args.kwargs["messages"]))

    async def test_poke_voice_and_image_order(self):
        with patch("qq.bridge.synthesize_voicevox_b64", return_value="VOICE"):
            self.reply.return_value = ("やあ", "你好", ["IMG"])
            await self.event(1, "发语音")
        self.assertEqual(self.bot.call_onebot.await_count, 2)
        last = self.bot.call_onebot.await_args.args[-1]["message"]
        self.assertEqual([p["type"] for p in last], ["text", "image"])
        await self.bot.dispatch_event(None, dict(post_type="notice", sub_type="poke", self_id=2, target_id=2, user_id=1))
        self.assertFalse(self.reply.await_args.kwargs["allow_tools"])
        self.assertIn("ツンツン", str(self.reply.await_args.kwargs["messages"]))

    async def test_account_identity_before_dispatch(self):
        class WS:
            async def send(self, packet):
                self.tag = json.loads(packet)["echo"]

            async def recv(self):
                return json.dumps({"retcode": 0, "echo": self.tag, "data": {"user_id": self.account}})
        ws = WS()
        for ws.account in (1, 3):
            with self.assertRaises(PermissionError):
                await identity(ws, NS(**self.cfg))
        ws.account = 2
        self.assertEqual(await asyncio.wait_for(identity(ws, NS(**self.cfg)), 1), 2)

    async def test_qq_model_cannot_operate_desktop(self):
        brain = Brain.__new__(Brain)
        brain.persona = "测试"
        fake = NS(content="【日】やあ\n【中】你好", tool_calls=[])
        create = AsyncMock(return_value=NS(choices=[NS(message=fake)]))
        brain.client = NS(chat=NS(completions=NS(create=create)))
        await brain.reply(messages=[], include_owner_memory=False, allow_tools=True, has_images=False,
                          cfg=self.cfg, user_text="帮我打开程序")
        self.assertFalse(isinstance(create.await_args.kwargs["tools"], list))
        await brain.reply(messages=[], include_owner_memory=False, allow_tools=True, has_images=False,
                          cfg=self.cfg, user_text="画一只猫")
        self.assertEqual([t["function"]["name"] for t in create.await_args.kwargs["tools"]], ["generate_image"])

    def test_only_local_protocol_and_trusted_cdn(self):
        for url in ("ws://remote.example:3001", "ws://host@localhost:3001", "ws://127.0.0.1:3001/?t=test"):
            with self.assertRaises(ValueError):
                QQSettings(onebot_ws_url=url)
        for url in ("file:///example", "http://127.0.0.1/", "https://offsite.example?q=.qpic.cn"):
            self.assertIsNone(download_image_as_data_url(url))
        self.assertEqual(parse_bilingual_reply("【日】やあ【中】你好"), ("やあ", "你好"))
