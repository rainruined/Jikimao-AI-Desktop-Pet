"""Offline owner-turn checks. Every browser, desktop and model boundary is mocked."""
from contextlib import ExitStack
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
import unittest
from unittest.mock import AsyncMock, Mock, patch

from jikimao_server import companion_desktop, companion_open, companion_tools as tools
from jikimao_server import tool_policy as policy
from jikimao_server.desktop_controls import browser_windows, commands, launch_intent
from jikimao_server.desktop_controls.policy import Refused, validate
from jikimao_server.memory_scope import bind_role
from jikimao_server.model_policy import GEMINI_API


ALL = "ブラウザー 全部 閉め て くれ 。"
RECENT = "じゃあ閉めて。"
ALL_DONE = "已核实，当前桌面上指定的浏览器窗口已全部关闭。"
NO_PAGE = "没有能确认的上一个网页，请指定浏览器或标签页。"
NOT_VERIFIED = "无法确认全部浏览器窗口已关闭，请检查剩余窗口和保存提示。"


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
        use(patch.object(policy, "permissions", return_value=self.settings))
        self.bind = use(patch.object(companion_desktop, "bind_target", AsyncMock(return_value="a" * 64)))
        self.run_action = use(patch.object(companion_desktop, "invoke", AsyncMock(return_value=ALL_DONE)))
        use(patch.object(companion_desktop, "target_token", return_value="b" * 64))
        self.open_url = use(patch.object(companion_open.DesktopActions, "open_url", return_value="已请求打开网站。"))
        self.eligible = use(patch.object(tools.gemini_launch, "eligible", wraps=tools.gemini_launch.eligible))
        self.decide = use(patch.object(tools.gemini_launch, "decide", AsyncMock(return_value=None)))
        self.rewrite = use(patch.object(tools.open_request, "interpret", AsyncMock(return_value=None)))
        self.client = NS()
        model = NS(client=NS(base_url=GEMINI_API, api_key=""), chat_completion=Mock())
        self.context = NS(mcp_client=self.client, agent_engine=NS(_llm=model))

    def spoken(self, text, **kwargs):
        return tools.owner_turn(self.context, text, True, audio=True, wav="fixture", **kwargs)

    async def test_original_asr_goes_to_local_browser_once(self):
        cases = (
            (ALL, {"action": "close_all_windows"}, ALL_DONE),
            ("Close all Chrome windows", {"action": "close_all_windows", "browser": "chrome"}, ALL_DONE),
            (RECENT, {"action": "close_tab", "recent": True}, "已关闭刚才打开的网页。"),
        )
        for text, expected, receipt in cases:
            self.bind.reset_mock()
            self.run_action.reset_mock()
            self.run_action.return_value = receipt
            with self.subTest(text=text), self.spoken(text, watching=True):
                self.assertEqual(policy.candidates(text), {"browser_control"})
                self.assertEqual(tools._current.get().names, {"browser_control"})
                ja, zh = await tools.direct_local_action(self.client)
                self.assertTrue(ja)
                self.assertEqual(zh, receipt)
                self.assertIsNone(await tools.direct_local_action(self.client))
                again = await tools.invoke(self.client, "browser_control", expected)
                self.assertEqual(again["content_items"][0]["type"], "error")
                self.bind.assert_awaited_once()
                self.run_action.assert_awaited_once()
                name, args = self.run_action.await_args.args
                self.assertEqual(name, "browser_control")
                self.assertEqual({k: v for k, v in validate(name, args).items() if v}, expected)
        self.eligible.assert_not_called()
        self.decide.assert_not_awaited()
        self.rewrite.assert_not_awaited()

    async def test_refused_or_unverified_is_a_local_reply(self):
        self.bind.side_effect = Refused(NO_PAGE)
        with self.spoken(RECENT):
            self.assertEqual((await tools.direct_local_action(self.client))[1], NO_PAGE)
        self.run_action.assert_not_awaited()
        self.bind.side_effect = None
        self.run_action.return_value = companion_open.ActionFailure(NOT_VERIFIED)
        with self.spoken(ALL):
            self.assertEqual((await tools.direct_local_action(self.client))[1], NOT_VERIFIED)
        self.run_action.side_effect = RuntimeError("private diagnostic")
        with self.spoken(ALL):
            reply = await tools.direct_local_action(self.client)
            self.assertTrue(reply)
            self.assertNotIn("private diagnostic", str(reply))
            self.assertNotIn(ALL_DONE, reply)
        self.eligible.assert_not_called()
        self.rewrite.assert_not_awaited()

    async def test_no_permission_and_permission_changes_do_not_trigger_a_model(self):
        self.settings.windows = False
        for enabled_later in (False, True):
            with self.spoken(ALL):
                self.settings.windows = enabled_later
                self.assertIn("未开启", (await tools.direct_local_action(self.client))[1])
        self.bind.assert_not_awaited()

        async def revoke(name, args, still_allowed):
            self.assertTrue(still_allowed())
            self.settings.windows = False
            return "a" * 64

        self.bind.side_effect = revoke
        with self.spoken(ALL):
            reply = await tools.direct_local_action(self.client)
            self.assertTrue(reply)
            self.assertNotIn(ALL_DONE, reply)
        self.run_action.assert_not_awaited()
        self.eligible.assert_not_called()
        self.rewrite.assert_not_awaited()

    async def test_only_explicit_imperatives_get_a_clarification(self):
        for text in ("全部关掉", "すべて閉めて", "关闭所有浏览器标签页", "ブラウザーのタブを全部閉じて"):
            with self.subTest(text=text), self.spoken(text):
                self.assertIn("请明确", (await tools.direct_local_action(self.client))[1])
        for text in ("ブラウザー 全部 閉め ないで 。", "「ブラウザー 全部 閉め て くれ 。」",
                     "浏览器全部关了会怎样？", "不要关闭所有浏览器", "Do not close all Chrome windows",
                     "「じゃあ閉めて」って言った", "那关掉吧？", "全部关掉吗", "不要全部关掉", "Don’t close it",
                     "我说的是“关闭所有浏览器标签页”", "ブラウザーのタブを全部閉じないで"):
            with self.subTest(text=text), self.spoken(text):
                self.assertEqual(policy.candidates(text), set())
                self.assertEqual(tools.for_turn([{"name": "browser_control"}, {"name": "external"}]), [])
                self.assertIsNone(await tools.direct_local_action(self.client))
        self.bind.assert_not_awaited()
        self.run_action.assert_not_awaited()
        self.eligible.assert_not_called()
        self.rewrite.assert_not_awaited()

    async def test_model_cannot_change_scope_or_drop_the_browser_filter(self):
        bulk = {"action": "close_all_windows"}
        for text, args in (
            (RECENT, bulk), ("关闭浏览器", bulk), ("Close all Chrome windows", bulk),
            (RECENT, {"action": "close_tab"}), (RECENT, {"action": "close_tab", "recent": 1}),
            (ALL, dict(bulk, browser="edge")), (ALL, dict(bulk, force=True)),
            (ALL, dict(bulk, title="target")), (ALL, dict(bulk, recent=0)),
            (ALL, dict(bulk, scope="background")), (ALL, dict(bulk, index=1)),
            (ALL, dict(bulk, window_index=2)), (ALL, dict(bulk, number=3)),
        ):
            with self.subTest(text=text, args=args), self.spoken(text):
                with self.assertRaises(ValueError):
                    policy.authorize("browser_control", args, text, "", companion_desktop)
                result = await tools.invoke(self.client, "browser_control", args)
                self.assertEqual(result["content_items"][0]["type"], "error")
        with self.assertRaises(ValueError):
            policy.authorize("close_app", {"name": "Chrome"}, ALL, "b" * 64, companion_desktop)
        self.bind.assert_not_awaited()
        self.run_action.assert_not_awaited()

    async def test_close_is_not_created_by_a_launch_rewrite_or_attachment(self):
        with patch.object(tools.open_request, "localized", return_value=ALL), self.spoken("天气不错"):
            self.assertNotIn("browser_control", tools._current.get().names)
            self.assertIsNone(await tools.direct_local_action(self.client))
        with self.spoken(ALL, attached=True):
            self.assertNotIn("browser_control", tools._current.get().names)
            self.assertIsNone(await tools.direct_local_action(self.client))
        self.bind.assert_not_awaited()
        self.run_action.assert_not_awaited()

    async def test_website_request_still_reaches_the_launch_decider(self):
        url = "https://example.invalid"
        self.decide.return_value = commands.LocalCommand("open_url", {"url": url})
        with self.spoken("それじゃ GPT のブラウザー を開けて。"):
            self.assertTrue(tools._current.get().model_launch)
            self.assertTrue(await tools.direct_local_action(self.client))
        self.decide.assert_awaited_once()
        self.open_url.assert_called_once_with(url=url, turn=1)
        self.run_action.assert_not_awaited()

    def test_other_specific_desktop_commands_precede_launch(self):
        self.eligible.return_value = True
        for text, name in (("ポット プレイヤー を 閉め て 。", "close_app"),
                           ("メモ帳を閉じてください", "close_app"), ("暂停浏览器视频", "media_control")):
            with self.subTest(text=text), self.spoken(text):
                self.assertEqual(tools._current.get().names, {name})
        self.eligible.assert_not_called()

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
