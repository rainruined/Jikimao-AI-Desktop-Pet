"""Use the owner turn and both device checks without opening any Windows handles."""
from contextlib import ExitStack, nullcontext
from dataclasses import replace
from types import SimpleNamespace as NS
from unittest import IsolatedAsyncioTestCase
from unittest.mock import Mock, patch

from jikimao_server import companion_tools as tools, companion_desktop as desktop, tool_policy as policy
from jikimao_server.desktop_controls.policy import Window, Refused


def window(hwnd, app="notepad", title="测试"):
    return Window(hwnd, hwnd + 500, "start", "D:\\Fake\\" + app + ".exe", title, "AppFrame",
                  0, "", (0, 0, 500, 360), (1200, 900), protected=False)


class BackgroundClose(IsolatedAsyncioTestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.device = Mock()
        self.device.current.side_effect = Refused("模拟桌宠置顶")
        self.windows = [window(20)]
        self.device.app_windows.side_effect = lambda apps: [(w.hwnd, w.app, True) for w in self.windows if w.app in apps]
        self.device._window.side_effect = lambda hwnd: next(w for w in self.windows if w.hwnd == hwnd)
        stack.enter_context(patch.object(desktop, "_device", return_value=nullcontext(self.device)))
        self.opts = policy.Permissions(windows=True)
        stack.enter_context(patch.object(policy, "permissions", return_value=self.opts))
        self.client = NS()
        self.ctx = NS(mcp_client=self.client)

    async def direct(self, text):
        with tools.owner_turn(self.ctx, text, True, audio=True):
            pair = await tools.direct_local_action(self.client)
            self.assertIsNone(await tools.direct_local_action(self.client))
            return pair[1]

    async def test_pet_in_front_and_target_behind_editor(self):
        for line, app in (("关闭记事本", "notepad"), ("关闭后台的微信", "weixin"),
                          ("把后台的网易云音乐关掉", "cloudmusic64")):
            self.windows = [window(20, app)]
            with self.subTest(line=line):
                self.assertIn("已请求关闭", await self.direct(line))
                self.device.close.assert_called_once()
                self.assertEqual(self.device.close.call_args.args[0], self.windows[0])
                self.assertFalse(self.device.close.call_args.kwargs["force"])
                self.device.close.reset_mock()
            self.device.current.side_effect = None
            self.device.current.return_value = window(100, "wordpad", "微信")
        self.device.combo.assert_not_called()

    async def test_ambiguous_never_guesses_or_substitutes_a_different_ordinal(self):
        self.windows.append(window(30))
        self.assertIn("多个窗口", await self.direct("关闭记事本"))
        self.assertIn("没有找到", await self.direct("关闭记事本的第三个窗口"))
        self.device.close.assert_not_called()
        self.assertIn("已请求关闭", await self.direct("关闭记事本的第二个窗口"))
        self.assertEqual(self.device.close.call_args.args[0].hwnd, 30)

    async def test_explicit_background_ignores_foreground_and_rechecks_scope(self):
        self.windows.append(window(30))
        self.device.current.side_effect = None
        self.device.current.return_value = self.windows[0]
        self.device.in_scope.side_effect = lambda hwnd, scope: hwnd == 30 and scope == "background"
        self.assertIn("已请求关闭", await self.direct("关闭后台的记事本"))
        self.assertEqual(self.device.close.call_args.args[0].hwnd, 30)
        self.device.close.reset_mock()
        self.assertIn("没有找到", await self.direct("关闭最小化的记事本"))
        self.device.close.assert_not_called()

    async def test_no_match_on_title_alone_or_protected_process(self):
        self.windows = [window(10, "wordpad", "记事本")]
        self.assertIn("没有找到", await self.direct("关闭记事本"))
        self.windows = [window(20, title="登录")]
        self.assertNotIn("已请求关闭", await self.direct("关闭记事本"))
        self.device.close.assert_not_called()

    async def test_handle_reuse_or_changed_title_stops_execution(self):
        original = self.windows[0]
        for replacement in [replace(original, created="new"), replace(original, pid=333),
                            replace(original, title="其他标题"), replace(original, path="D:\\Other\\notepad.exe")]:
            self.device._window.side_effect = [original, replacement]
            self.assertIn("变化", await self.direct("关闭记事本"))
        self.device.close.assert_not_called()

    async def test_no_ordinal_injection_or_background_force(self):
        for extra in [{"index": 2}, {"name": "微信"}, {"force": True}]:
            with tools.owner_turn(self.ctx, "关闭记事本", True):
                r = await tools.invoke(self.client, "close_app", {"name": "记事本", **extra})
                self.assertEqual(r["content_items"][0]["type"], "error")
        self.opts.windows = False
        self.assertIn("未开启", await self.direct("关闭记事本"))
        self.device.app_windows.assert_not_called()
        self.device.close.assert_not_called()
