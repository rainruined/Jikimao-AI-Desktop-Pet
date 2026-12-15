"""Background and scoped close_app tests via the unified LLM-first tool path."""
from contextlib import ExitStack, nullcontext
from types import SimpleNamespace as NS
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

from jikimao_server import companion_tools as tools, companion_desktop as desktop, tool_policy as policy
from jikimao_server.desktop_controls.policy import _ALIASES, _fold


class FakeDevice:
    def __init__(self, rows):
        self.rows = rows
        self.closed = []
        self.killed = []

    def visible_windows(self):
        return list(self.rows)

    def find_windows(self, query):
        q = _fold(query).removesuffix(".exe")
        aliases = set(_ALIASES.get(q, (q,))) | {q}
        return [w for w in self.rows if w["app"] in aliases or q in _fold(w["title"]) or q in w["app"]]

    def post_close(self, hwnd):
        self.closed.append(hwnd)

    def force_kill_pid(self, pid, app=""):
        self.killed.append((pid, app))


def row(hwnd, app="notepad", title="测试", *, fg=False, minimized=False):
    return {
        "hwnd": hwnd, "pid": hwnd + 500, "title": title,
        "exe": f"{app}.exe", "app": app, "cls": "AppFrame",
        "is_foreground": fg, "minimized": minimized,
    }


class BackgroundClose(IsolatedAsyncioTestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.device = FakeDevice([row(20)])
        stack.enter_context(patch.object(desktop, "_device", side_effect=lambda: nullcontext(self.device)))
        self.opts = policy.Permissions(windows=True)
        stack.enter_context(patch.object(policy, "permissions", side_effect=lambda: self.opts))
        self.client = NS()
        self.ctx = NS(mcp_client=self.client)

    async def invoke_close(self, utterance, **args):
        with tools.owner_turn(self.ctx, utterance, True, audio=True):
            return await tools.invoke(self.client, "close_app", args)

    async def test_pet_in_front_and_target_behind_editor(self):
        for line, name, app in (
            ("关闭记事本", "记事本", "notepad"),
            ("关闭后台的微信", "微信", "weixin"),
            ("把后台的网易云音乐关掉", "网易云音乐", "cloudmusic64"),
        ):
            self.device.rows = [row(20, app)]
            self.device.closed.clear()
            with self.subTest(line=line):
                res = await self.invoke_close(line, name=name)
                self.assertEqual(res["content_items"][0]["type"], "text")
                self.assertEqual(self.device.closed, [20])

    async def test_ordinal_selection_and_out_of_range(self):
        self.device.rows = [row(20, title="文档1"), row(30, title="文档2")]
        bad = await self.invoke_close("关闭记事本的第三个窗口", name="记事本", index=3)
        self.assertEqual(bad["content_items"][0]["type"], "error")
        self.assertEqual(self.device.closed, [])
        ok = await self.invoke_close("关闭记事本的第二个窗口", name="记事本", index=2)
        self.assertEqual(ok["content_items"][0]["type"], "text")
        self.assertEqual(self.device.closed, [30])

    async def test_explicit_background_and_minimized_scopes(self):
        self.device.rows = [row(20, fg=True), row(30, fg=False, minimized=False)]
        ok = await self.invoke_close("关闭后台的记事本", name="记事本", scope="background")
        self.assertEqual(ok["content_items"][0]["type"], "text")
        self.assertEqual(self.device.closed, [30])
        self.device.closed.clear()
        none_min = await self.invoke_close("关闭最小化的记事本", name="记事本", scope="minimized")
        self.assertEqual(none_min["content_items"][0]["type"], "error")
        self.assertEqual(self.device.closed, [])

    async def test_protected_process_never_closes(self):
        self.device.rows = [row(10, "taskmgr", "任务管理器")]
        res = await self.invoke_close("关闭任务管理器", name="taskmgr")
        self.assertEqual(res["content_items"][0]["type"], "error")
        self.assertEqual(self.device.closed, [])

    async def test_no_background_force_or_disabled_permission(self):
        self.device.rows = [row(20, "notepad++", fg=False)]
        res = await self.invoke_close("强制关闭记事本", name="notepad++", force=True)
        self.assertEqual(res["content_items"][0]["type"], "error")
        self.assertEqual(self.device.closed, [])
        self.opts = policy.Permissions(windows=False)
        blocked = await self.invoke_close("关闭记事本", name="记事本")
        self.assertEqual(blocked["content_items"][0]["type"], "error")
        self.assertEqual(self.device.closed, [])

    async def test_close_qq_never_closes_qq_mail_browser_or_qq_notepad(self):
        from jikimao_server.desktop_controls.win32 import Windows

        rows = [
            row(10, "qq", "好友 - QQ", fg=False),
            row(11, "msedge", "QQ邮箱 - Microsoft Edge", fg=True),
            row(12, "notepad", "QQ笔记.txt - 记事本", fg=False),
            row(13, "qqmusic", "QQ音乐", fg=False),
        ]
        # Verify real Windows.find_windows does not leak unrelated apps for known app names.
        fake_win = Windows.__new__(Windows)
        fake_win.visible_windows = lambda: rows
        self.assertEqual([w["hwnd"] for w in fake_win.find_windows("QQ")], [10])

        # Even if a device's find_windows returns fuzzy title hits, window_targets filters strictly to QQ.exe.
        self.device.rows = rows
        res = await self.invoke_close("关闭 QQ", name="QQ")
        self.assertEqual(res["content_items"][0]["type"], "text")
        self.assertEqual(self.device.closed, [10])

        # When QQ.exe is not open, closing QQ must NOT fall back to QQ邮箱 or QQ笔记.txt.
        self.device.rows = rows[1:]
        self.device.closed.clear()
        res2 = await self.invoke_close("关闭 QQ", name="QQ")
        self.assertEqual(res2["content_items"][0]["type"], "error")
        self.assertEqual(self.device.closed, [])

        # Ambiguous title-only close refuses rather than closing multiple unrelated windows.
        self.device.rows = [
            row(21, "notepad", "项目周报.txt - 记事本"),
            row(22, "msedge", "项目周报 - Microsoft Edge"),
        ]
        res3 = await self.invoke_close("关闭项目周报", name="项目周报")
        self.assertEqual(res3["content_items"][0]["type"], "error")
        self.assertEqual(self.device.closed, [])
