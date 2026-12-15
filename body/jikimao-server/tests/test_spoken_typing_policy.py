"""Offline permission, draft-revocation and session checks for keyboard tools."""
from contextlib import ExitStack
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
import unittest
from unittest.mock import AsyncMock, Mock, patch

from jikimao_server import companion_desktop as desktop, companion_tools as tools
from jikimao_server import tool_policy as policy
from jikimao_server.desktop_controls import commands, launch_intent
from jikimao_server.model_policy import GEMINI_API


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
        use(patch.object(policy, "permissions", side_effect=lambda: self.settings))
        use(patch.object(policy, "_keyboard_grant", object()))
        self.execute = use(patch.object(desktop, "invoke", AsyncMock(return_value="已输入文字。")))
        model = NS(client=NS(base_url=GEMINI_API, api_key=""), chat_completion=Mock())
        self.client = NS()
        self.ctx = NS(mcp_client=self.client, agent_engine=NS(_llm=model), history_uid="first")

    def spoken(self, text, *, uid="synthetic", enabled=True, **kwargs):
        return tools.owner_turn(self.ctx, text, enabled, client_uid=uid, audio=True, wav="fixture", **kwargs)

    async def test_keyboard_tools_follow_permission_and_owner_gate(self):
        with self.spoken("帮我在 VS Code 里输入测试"):
            self.assertIsNone(await tools.direct_local_action(self.client))
            self.assertIn("type_text", tools._current.get().names)
            self.assertIn("press_hotkey", tools._current.get().names)
            res = await tools.invoke(self.client, "type_text", {"text": "测试", "window_title": "VS Code"})
            self.assertEqual(res["content_items"][0]["type"], "text")
        self.execute.assert_awaited_once()
        self.execute.reset_mock()

        # Non-owner turn cannot invoke typing even when permission is on.
        with self.spoken("输入测试", enabled=False):
            res = await tools.invoke(self.client, "type_text", {"text": "测试"})
            self.assertEqual(res["content_items"][0]["type"], "error")
        self.execute.assert_not_awaited()

    async def test_disabled_keyboard_hides_and_blocks_typing(self):
        self.settings = policy.Permissions(keyboard=False, windows=True)
        for text in ("A B C を 入力 し て", "输入测试", "在 QQ 里发消息说你好"):
            with self.subTest(text=text), self.spoken(text):
                self.assertNotIn("type_text", tools._current.get().names)
                self.assertNotIn("press_hotkey", tools._current.get().names)
                res = await tools.invoke(self.client, "type_text", {"text": "ABC"})
                self.assertEqual(res["content_items"][0]["type"], "error")
        self.execute.assert_not_awaited()

    async def test_revoking_keyboard_rotates_grant_and_clears_drafts(self):
        before = policy.keyboard_grant()
        write = next(r.endpoint for r in policy.tool_routes().routes if "POST" in r.methods)
        with patch.object(policy, "atomic_write"):
            write(policy.Permissions(windows=True, keyboard=False))
            self.assertIsNot(policy.keyboard_grant(), before)
            write(policy.Permissions(windows=True, keyboard=True))

    async def test_external_taint_blocks_keyboard_in_same_turn(self):
        with patch("jikimao_server.companion_research.invoke", AsyncMock(return_value="网页内容")), \
                self.spoken("读一下 https://example.com"):
            await tools.invoke(self.client, "read_webpage", {"url": "https://example.com"})
            self.assertNotIn("type_text", tools._current.get().names)
            res = await tools.invoke(self.client, "type_text", {"text": "injected", "send": True})
            self.assertEqual(res["content_items"][0]["type"], "error")
        self.execute.assert_not_awaited()
