"""Synthetic owner turns only. No UI automation, real settings or model requests."""
from contextlib import ExitStack
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
import unittest
from unittest.mock import AsyncMock, Mock, patch

from jikimao_server import companion_desktop as desktop, companion_tools as tools
from jikimao_server import tool_policy as policy
from jikimao_server.companion_open import ActionFailure
from jikimao_server.desktop_controls import commands, keyboard_target as target, launch_intent
from jikimao_server.desktop_controls.policy import Refused
from jikimao_server.memory_scope import bind_role
from jikimao_server.model_policy import GEMINI_API


BODY = "A B C を 入力 し て"
BROWSER = "この ブラウザー だ よ。"
UNCLEAR = "えっと 、 何か アルファベット を 入力 し て 。"
CONFLICT = "この QQ の ブラウザー だ よ。"
TYPED = "已输入文字，未按发送键。"


class SpokenTypingPolicy(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        use = stack.enter_context
        tmp = Path(use(TemporaryDirectory()))
        use(patch.dict(os.environ, JIKIMAO_MEMORY_DIR=str(tmp / "memory"),
                       JIKIMAO_HISTORY_DIR=str(tmp / "chat"), JIKIMAO_DEV_PREVIEW="0"))
        use(patch.object(commands, "_ALIAS_FILE", tmp / "aliases.json"))
        use(patch.object(launch_intent, "_VOICE_FILE", tmp / "voice.json"))
        self.settings = policy.Permissions(keyboard=True, windows=True)
        use(patch.object(policy, "permissions", return_value=self.settings))
        use(patch.object(policy, "_keyboard_grant", object()))
        self.clock = use(patch.object(policy, "monotonic", return_value=20))
        self.bind = use(patch.object(desktop, "bind_target", AsyncMock(return_value="a" * 64)))
        self.execute = use(patch.object(desktop, "invoke", AsyncMock(return_value=TYPED)))
        use(patch.object(desktop, "target_token", return_value="a" * 64))
        self.decide = use(patch.object(tools.gemini_launch, "decide", AsyncMock(return_value=None)))
        self.rewrite = use(patch.object(tools.open_request, "interpret", AsyncMock(return_value=None)))
        model = NS(client=NS(base_url=GEMINI_API, api_key=""), chat_completion=Mock())
        self.client = NS()
        self.ctx = NS(mcp_client=self.client, agent_engine=NS(_llm=model), history_uid="first")

    def spoken(self, text, *, uid="synthetic", enabled=True, **kwargs):
        return tools.owner_turn(self.ctx, text, enabled, client_uid=uid, audio=True, wav="fixture", **kwargs)

    async def response(self, text, **kwargs):
        with self.spoken(text, **kwargs):
            pair = await tools.direct_local_action(self.client)
            self.assertTrue(pair and pair[0], text)
            self.assertIsNone(await tools.direct_local_action(self.client))
            return pair[1]

    async def ask(self, text=BODY, refusal=target._MISSING):
        self.bind.side_effect = Refused(refusal)
        self.assertIn("一分钟", await self.response(text))
        self.bind.side_effect = None
        self.assertNotIn(text, repr(self.client._companion))
        return self.client._companion.typing_draft

    async def test_unclear_wording_and_qq_browser_are_local_questions(self):
        for text in (UNCLEAR, CONFLICT):
            with self.subTest(text=text):
                self.assertFalse(policy.candidates(text))
                self.assertFalse(tools.offered(text))
                self.assertIn("原文和目标窗口", await self.response(text))
                self.assertIsNone(self.client._companion.typing_draft)
        self.bind.assert_not_awaited()
        for dest in (CONFLICT, "在 Chrome 和 Firefox 里", "在 PowerShell 里"):
            await self.ask()
            self.bind.reset_mock()
            self.assertIn("原文和目标窗口", await self.response(dest))
            self.assertIsNone(self.client._companion.typing_draft)
            self.bind.assert_not_awaited()
        self.execute.assert_not_awaited()
        self.decide.assert_not_awaited()
        self.rewrite.assert_not_awaited()

    async def test_permissions_precede_clarification_and_ordinary_input(self):
        self.settings.keyboard = False
        for text in (UNCLEAR, CONFLICT, BODY, "输入测试"):
            with self.subTest(text=text):
                self.assertIn("文字输入和快捷键", await self.response(text))
                self.assertIsNone(self.client._companion.typing_draft)
        self.bind.assert_not_awaited()
        self.execute.assert_not_awaited()
        self.decide.assert_not_awaited()

    async def test_only_the_next_destination_can_fill_the_exact_literal(self):
        for dest, win, chat, refusal in (
            (BROWSER, "browser", False, target._MISSING), ("Edge", "edge", False, target._EDIT),
            ("QQ", "qq", True, target._FIELD), ("当前聊天", "", True, target._FIELD),
            ("在 AcmeNotes 里", "acmenotes", False, target._EDIT),
            ("在 Telegram 里", "Telegram", True, target._FIELD),
            ("在 Chrome 里", "chrome", False, target._EDIT),
            ("在窗口“Team Notes”里", "title=Team Notes", False, target._MISSING),
            ("这里", "", False, target._EDIT),
        ):
            with self.subTest(dest=dest):
                draft = await self.ask(refusal=refusal)
                with self.spoken(dest):
                    self.assertEqual(tools.for_turn([{"name": "type_text"}, {"name": "external"}]), [])
                    self.assertEqual((await tools.direct_local_action(self.client))[1], TYPED)
                    self.assertIsNone(await tools.direct_local_action(self.client))
                self.assertFalse(draft.original)
                self.assertIsNone(self.client._companion.typing_draft)
                self.execute.assert_awaited_once()
                self.assertEqual(self.execute.await_args.args, ("type_text", {
                    "text": "A B C", "window_title": win, "send": False,
                    "send_key": "enter", "chat": chat, "recipient": "",
                }))
                self.execute.reset_mock()
        self.decide.assert_not_awaited()
        self.rewrite.assert_not_awaited()

    async def test_chat_only_stays_in_a_chat(self):
        for dest in (BROWSER, "在 AcmeNotes 里", "在窗口“Team Notes”里"):
            await self.ask("そのチャットにABって打って")
            self.assertIn("原文和目标窗口", await self.response(dest))
        self.execute.assert_not_awaited()
        for dest in ("QQ", "在 Telegram 里"):
            await self.ask("そのチャットにABって打って")
            self.assertEqual(await self.response(dest), TYPED)
            self.assertTrue(self.execute.await_args.args[1]["chat"])
            self.assertFalse(self.execute.await_args.args[1]["send"])

    async def test_explicit_title_is_not_a_process_or_a_partial_title(self):
        for altered in ("Team Notes", "title=Team", "title=Other Notes", "teamnotes", ""):
            await self.ask()
            with self.subTest(altered=altered), self.spoken("在窗口“Team Notes”里"):
                self.assertEqual(tools._current.get().names, {"type_text"})
                result = await tools.invoke(self.client, "type_text", {"text": "A B C", "window_title": altered})
                self.assertEqual(result["content_items"][0]["type"], "error")
        self.execute.assert_not_awaited()

    async def test_model_cannot_change_characters_target_or_send(self):
        for extra in ({"send": True}, {"send_key": "ctrl+enter"}, {"text": "ABC"},
                      {"recipient": "someone"}, {"window_title": "edge"}, {"chat": True}):
            await self.ask()
            with self.subTest(extra=extra), self.spoken(BROWSER):
                args = {"text": "A B C", "window_title": "browser", **extra}
                result = await tools.invoke(self.client, "type_text", args)
                self.assertEqual(result["content_items"][0]["type"], "error")
                self.assertIsNone(await tools.direct_local_action(self.client))
        self.execute.assert_not_awaited()

    async def test_destination_requires_one_clear_target_and_no_extra_action(self):
        for phrase in ("", "那个", "随便一个软件", "QQ か Edge", "QQ 然后发送", "请帮忙选一个窗口",
                       "QQ 的浏览器", "在 Chrome 和 Firefox 里", "在 PowerShell 里", "yes", "thanks", "cancel"):
            draft = await self.ask()
            with self.subTest(phrase=phrase), self.spoken(phrase):
                self.assertIsNone(draft.command(phrase))
                self.assertNotIn("type_text", getattr(tools._current.get(), "names", set()))
            self.assertFalse(draft.original)
        self.execute.assert_not_awaited()

    async def test_intervening_question_attachment_or_stranger_discards_text(self):
        for text, options in (("今天怎么样", {}), (BROWSER, {"attached": True}),
                              (BROWSER, {"enabled": False}), (BROWSER, {"uid": "different"})):
            draft = await self.ask()
            with self.subTest(text=text, options=options), self.spoken(text, **options):
                self.assertNotIn("type_text", getattr(tools._current.get(), "names", set()))
            self.assertFalse(draft.original)
            with self.spoken(BROWSER):
                self.assertNotIn("type_text", tools._current.get().names)
        await self.ask()
        with bind_role("different"), self.spoken(BROWSER):
            self.assertNotIn("type_text", tools._current.get().names)
        await self.ask()
        self.ctx.history_uid = "second"
        with self.spoken(BROWSER):
            self.assertNotIn("type_text", tools._current.get().names)
        await self.ask()
        with self.spoken(BROWSER):
            self.ctx.history_uid = "third"
            self.assertNotEqual((await tools.direct_local_action(self.client))[1], TYPED)
        self.execute.assert_not_awaited()

    async def test_does_not_keep_named_sent_secret_or_partial_input(self):
        self.bind.side_effect = Refused(target._MISSING)
        for text in ("在这里打字ABC", "在浏览器输入ABC", "输入“hello”并发送", "输入“123456”"):
            with self.subTest(text=text):
                self.assertNotIn("一分钟", await self.response(text))
                self.assertIsNone(self.client._companion.typing_draft)
        self.bind.side_effect = None
        self.execute.return_value = ActionFailure(target._PARTIAL)
        self.assertIn("部分", await self.response(BODY))
        self.assertIsNone(self.client._companion.typing_draft)

    async def test_expiry_and_revocation_also_apply_during_binding(self):
        await self.ask()
        self.clock.return_value = 80
        self.assertIn("原文和目标窗口", await self.response(BROWSER))
        draft = await self.ask()
        write = next(r.endpoint for r in policy.tool_routes().routes if "POST" in r.methods)
        with patch.object(policy, "atomic_write"):
            write(policy.Permissions(windows=True, keyboard=False))
            self.assertFalse(draft.original)
            write(policy.Permissions(windows=True, keyboard=True))
        self.assertIn("原文和目标窗口", await self.response(BROWSER))
        await self.ask()

        async def expire(name, args, current):
            self.assertTrue(current())
            self.clock.return_value += 60
            self.assertFalse(current())
            return "a" * 64

        self.bind.side_effect = expire
        self.assertNotEqual(await self.response(BROWSER), TYPED)
        self.execute.assert_not_awaited()

    async def test_browser_title_close_has_its_own_route(self):
        await self.ask()
        self.execute.return_value = "已请求关闭指定浏览器标签页，请留意保存提示。"
        self.assertIn("标签页", await self.response("じゃあ 、 閉め て その GBT の ブラウザ 。"))
        name, args = self.execute.await_args.args
        self.assertEqual(name, "browser_control")
        self.assertEqual(args["title"], "ChatGPT")
        self.assertEqual(args["action"], "close_tab")
        self.assertFalse(args["recent"])
