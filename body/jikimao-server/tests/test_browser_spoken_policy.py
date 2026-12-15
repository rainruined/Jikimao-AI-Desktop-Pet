"""Offline browser tool permission, schema and session-isolation checks."""
from contextlib import ExitStack
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
import unittest
from unittest.mock import AsyncMock, Mock, patch

from jikimao_server import companion_desktop, companion_tools as tools
from jikimao_server import tool_policy as policy
from jikimao_server.desktop_controls import browser_windows, commands, launch_intent
from jikimao_server.desktop_controls.policy import Refused, validate
from jikimao_server.memory_scope import bind_role
from jikimao_server.model_policy import GEMINI_API


ALL = "ブラウザー 全部 閉め て くれ 。"
RECENT = "じゃあ閉めて。"
ALL_DONE = "已核实，当前桌面上指定的浏览器窗口已全部关闭。"


class BrowserSpokenPolicy(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        use = stack.enter_context
        tmp = Path(use(TemporaryDirectory()))
        use(patch.dict(os.environ, JIKIMAO_MEMORY_DIR=str(tmp / "memory"),
                       JIKIMAO_HISTORY_DIR=str(tmp / "chat"), JIKIMAO_DEV_PREVIEW="0"))
        use(patch.object(commands, "_ALIAS_FILE", tmp / "aliases.json"))
        use(patch.object(launch_intent, "_VOICE_FILE", tmp / "voice.json"))
        self.settings = policy.Permissions(windows=True)
        use(patch.object(policy, "permissions", side_effect=lambda: self.settings))
        self.run_action = use(patch.object(companion_desktop, "invoke", AsyncMock(return_value=ALL_DONE)))
        self.client = NS()
        model = NS(client=NS(base_url=GEMINI_API, api_key=""), chat_completion=Mock())
        self.context = NS(mcp_client=self.client, agent_engine=NS(_llm=model))

    def spoken(self, text, **kwargs):
        return tools.owner_turn(self.context, text, True, audio=True, wav="fixture", **kwargs)

    async def test_spoken_browser_requests_flow_to_llm_when_windows_enabled(self):
        for text, args in (
            (ALL, {"action": "close_all_windows"}),
            ("Close all Chrome windows", {"action": "close_all_windows", "browser": "chrome"}),
            (RECENT, {"action": "close_tab", "recent": True}),
            ("看看有哪些标签页", {"action": "list_tabs"}),
        ):
            self.run_action.reset_mock()
            with self.subTest(text=text), self.spoken(text, watching=True):
                self.assertIsNone(await tools.direct_local_action(self.client))
                self.assertIn("browser_control", tools._current.get().names)
                res = await tools.invoke(self.client, "browser_control", args)
                self.assertEqual(res["content_items"][0]["type"], "text")
                self.run_action.assert_awaited_once()

    async def test_disabled_windows_hides_and_blocks_browser_control(self):
        self.settings = policy.Permissions(windows=False)
        with self.spoken(ALL):
            self.assertNotIn("browser_control", tools._current.get().names)
            res = await tools.invoke(self.client, "browser_control", {"action": "close_all_windows"})
            self.assertEqual(res["content_items"][0]["type"], "error")
        self.run_action.assert_not_awaited()

    async def test_invalid_browser_arguments_are_rejected(self):
        for bad in (
            {"action": "close_all_windows", "force": True},
            {"action": "close_tab", "recent": 1},
            {"action": "unknown_action"},
            {"action": "close_tab", "index": -5},
            {"action": "open_video", "number": 0},
        ):
            with self.subTest(bad=bad), self.assertRaises(Refused):
                validate("browser_control", bad)

    def test_browser_owner_is_anonymous_and_session_local(self):
        with self.spoken(ALL):
            owner = self.client._companion.browser_owner
            self.assertNotIn("browser_owner", repr(self.client._companion))
        with self.spoken(RECENT):
            self.assertIs(self.client._companion.browser_owner, owner)
        with bind_role("second-role"), self.spoken(RECENT):
            self.assertIsNot(self.client._companion.browser_owner, owner)
        self.context.mcp_client = NS()
        with self.spoken(RECENT):
            self.assertIsNot(self.context.mcp_client._companion.browser_owner, owner)

    def test_disabling_windows_forgets_previous_tab_even_after_reenable(self):
        write = next(r.endpoint for r in policy.tool_routes().routes if "POST" in r.methods)
        with (patch.object(policy, "atomic_write"), patch.object(browser_windows, "_recent", object()),
              patch.object(browser_windows, "_generation", 42)):
            write(policy.Permissions(windows=True))
            self.assertIsNotNone(browser_windows._recent)
            write(policy.Permissions(windows=False))
            write(policy.Permissions(windows=True))
            self.assertIsNone(browser_windows._recent)
            self.assertEqual(browser_windows._generation, 43)
