"""End-to-end local capability policies, with all external effects replaced."""
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace as NS
from tempfile import TemporaryDirectory
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

import httpx
from fastapi import FastAPI

from jikimao_server import companion_desktop as desktop, companion_research as research
from jikimao_server import companion_tools as tools, tool_policy as policy
from jikimao_server.desktop_session import DesktopSession
from jikimao_server.mcpp.mcp_client import MCPClient
from jikimao_server.model_policy import GEMINI_API, XAI_API

CASES = {
    "browser_control": ("切换到 Chrome 第二个标签页", {"action": "switch_tab", "browser": "chrome", "index": 2}),
    "media_control": ("帮我暂停视频", {"action": "pause"}),
    "close_app": ("帮我关闭记事本", {"name": "记事本"}),
    "read_clipboard": ("帮我看看剪贴板", {}),
    "list_open_windows": ("列出当前窗口", {}),
    "get_screen_info": ("查询我的屏幕分辨率", {}),
    "type_text": ("帮我输入今天真好", {"text": "今天真好"}),
    "press_hotkey": ("按一下 Ctrl+C", {"keys": "ctrl+c"}),
    "mouse_move": ("把鼠标移到 10,20", {"x": 10, "y": 20}),
    "mouse_click": ("点击坐标 10,20", {"x": 10, "y": 20}),
    "mouse_scroll": ("向上滚动两格", {"delta": 2}),
    "click_on_screen": ("帮我点击播放按钮", {"target": "播放按钮"}),
    "web_search": ("帮我联网查一下东京天气", {"query": "东京天气"}),
    "read_webpage": ("请总结网页 https://example.com/abc", {"url": "https://example.com/abc"}),
    "lookup_anime_characters": ("帮我查一下《星雨》的角色表", {"title": "星雨"}),
    "check_anime_reviews": ("帮我查一下《星雨》第三集的评价", {"title": "星雨", "episode": 3}),
}


class Access(IsolatedAsyncioTestCase):
    def setUp(self):
        ctx = ExitStack()
        self.addCleanup(ctx.close)
        self.path = Path(ctx.enter_context(TemporaryDirectory())) / "test.json"
        ctx.enter_context(patch.object(policy, "_FILE", self.path))
        self.all = policy.Permissions(**dict.fromkeys(policy.Permissions.model_fields, True))
        self.path.write_text(self.all.model_dump_json(), "utf8")
        self.token = ctx.enter_context(patch.object(desktop, "target_token", return_value="a"*64))
        ctx.enter_context(patch.object(desktop, "target_label", return_value="editor.exe"))
        self.desktop = ctx.enter_context(patch.object(desktop, "invoke", AsyncMock(return_value="done")))
        self.lookup = ctx.enter_context(patch.object(research, "invoke", AsyncMock(return_value="data")))
        self.client = NS(_uses_local_catalog=lambda: True)
        self.ctx = NS(mcp_client=self.client, agent_engine=NS(_llm=NS(
            model="gemini-3.8-flash", client=NS(base_url=GEMINI_API, api_key="fixture"))))

    def scope(self, text, enabled=True):
        return tools.owner_turn(self.ctx, text, enabled, client_uid="scope-test")

    async def call(self, name, args):
        result = await MCPClient.call_tool(self.client, "jikimao", name, args)
        return result["content_items"][0]

    async def test_entire_new_catalog_through_mcp(self):
        self.assertEqual(len(tools.catalog()), 31)
        self.assertEqual(set(CASES), set(policy.RULES))
        for name, (text, args) in CASES.items():
            with self.subTest(tool=name), self.scope(text):
                self.assertIn(name, tools.offered(text))
                result = await self.call(name, args)
                self.assertEqual(result["type"], "text", result)
                # Identical repeated call in the same turn is deduplicated.
                self.assertEqual((await self.call(name, args))["type"], "error")
                # Reading external content taints the turn and strips desktop/write tools.
                if name in policy.RESEARCH or name == "read_clipboard":
                    self.assertEqual((await self.call("type_text", {"text": "injected"}))["type"], "error")
                    self.assertEqual((await self.call("open_app", {"name": "calc"}))["type"], "error")
        self.assertEqual(self.desktop.await_count, 12)
        self.assertEqual(self.lookup.await_count, 4)
        self.assertFalse(hasattr(policy, "_confirm"))
        self.assertTrue(self.desktop.await_args.kwargs["allow_capture"])
        self.assertFalse(self.desktop.await_args.kwargs["still_allowed"]())

    async def test_grok_web_search_keeps_foreground_model_and_answer_only_even_on_failure(self):
        self.ctx.agent_engine._llm = NS(model="grok-4.7", client=NS(base_url=XAI_API + "/", api_key="role-fixture"))
        text, args = CASES["web_search"]
        for failure in (None, research.ResearchError("联网查询超时，请稍后再试。")):
            self.lookup.reset_mock()
            self.lookup.side_effect = failure
            with patch("jikimao_server.background_settings.effective_env", return_value={
                "JIKIMAO_REVIEW_SEARCH_MODEL": "gemini-helium",
            }), self.scope(text):
                result = await self.call("web_search", args)
                self.assertEqual(result["type"], "error" if failure else "text")
                self.lookup.assert_awaited_once_with("web_search", args, base_url=XAI_API + "/",
                                                     api_key="role-fixture", model="grok-4.7")
                self.assertEqual(tools.for_turn([{"name": "web_search"}, {"name": "remember"}]), [])
                self.assertEqual((await self.call("web_search", {"query": "东京明日天气"}))["type"], "error")
                self.assertEqual((await self.call("open_app", {"name": "calc"}))["type"], "error")
                self.assertEqual(self.lookup.await_count, 1)

    async def test_disable_in_flight_and_wrong_speaker(self):
        for name, (text, args) in CASES.items():
            with self.scope(text, False):
                self.assertEqual((await self.call(name, args))["type"], "error")
            self.path.write_text(self.all.model_dump_json(), "utf8")
            with self.scope(text):
                self.path.write_text("invalid", "utf8")
                self.assertEqual((await self.call(name, args))["type"], "error")
        self.desktop.assert_not_awaited()
        self.lookup.assert_not_awaited()

    async def test_no_generated_approval_or_wrong_target(self):
        # Schema rejects untrusted injected flags, credentials in search queries, and non-HTTP URLs.
        for line, name, args in [
            ("帮我点击播放", "click_on_screen", {"target": "播放", "allow_capture": True}),
            ("读一下网页", "read_webpage", {"url": "file:///etc/passwd"}),
            ("帮我查一下", "web_search", {"query": "AIzaSyA12345678901234567890"}),
        ]:
            with self.subTest(line=line), self.scope(line):
                self.assertEqual((await self.call(name, args))["type"], "error")
        self.desktop.assert_not_awaited()
        self.lookup.assert_not_awaited()

    async def test_current_episode_only(self):
        with patch("jikimao_server.jikimao_watch_memory.current_work", return_value=("星雨", 3)) as work:
            with self.scope("帮我查一下这集的评价"):
                result = await self.call("check_anime_reviews", {"title": "这部番", "episode": 0})
                self.assertEqual(result["type"], "text", result)
            work.assert_called_once_with("scope-test")
            query = self.lookup.await_args.args[1]
            self.assertEqual((query["title"], query["episode"]), ("星雨", 3))

    async def test_media_requires_matching_request(self):
        for line, key in (("调低音量", "volume_down"), ("下一首", "next"), ("帮我把声音调大", "volume_up")):
            with self.scope(line):
                self.assertEqual((await self.call("media_control", {"action": key}))["type"], "text", line)
        self.path.write_text(policy.Permissions(media=False).model_dump_json(), "utf8")
        with self.scope("暂停视频"):
            self.assertNotIn("media_control", tools.offered("暂停视频"))
            self.assertEqual((await self.call("media_control", {"action": "pause"}))["type"], "error")

    async def test_desktop_auth_and_switches(self):
        app = FastAPI()
        app.include_router(policy.tool_routes(), prefix="/api/jkm")
        app.add_middleware(DesktopSession, secret="test-session")
        async with httpx.AsyncClient(base_url="http://test", transport=httpx.ASGITransport(app=app)) as client:
            path = "/api/jkm/tool-permissions"
            self.assertEqual((await client.get(path)).status_code, 403)
            client.headers["X-Jikimao-Desktop"] = "test-session"
            self.assertEqual((await client.get(path)).json(), self.all.model_dump())
            self.assertEqual((await client.post(path, json={"arbitrary": True})).status_code, 422)
            self.assertEqual((await client.post(path, json={})).status_code, 200)
            self.assertFalse(policy.allowed("type_text"))
            self.assertTrue(policy.allowed("web_search"))
            self.assertTrue(policy.allowed("media_control"))
        send = AsyncMock()
        await app({"type": "websocket", "path": "/client-ws", "headers": []}, AsyncMock(), send)
        send.assert_awaited_once_with({"type": "websocket.close", "code": 1008})
