"""End-to-end owner open/launch workflow with OS boundaries intercepted."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, Mock, patch

from jikimao_server import app_catalog, companion_open as apps, companion_tools as tools
from jikimao_server.desktop_controls import commands, homepages, locations
from jikimao_server.desktop_controls.name_match import Query


class OpenWorkflow(IsolatedAsyncioTestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.ctx = NS(mcp_client=NS(), agent_engine=NS(_llm=None))
        self.client = self.ctx.mcp_client
        for mod, attr, value in (
            (apps, "memory_dir", lambda: Path(temp.name)),
            (apps, "_config", lambda: {"apps": {}, "trusted_domains": ["chatgpt.com", "bilibili.com"],
                                       "search_sites": apps._SITES, "search_aliases": {}}),
            (apps, "_resolve_app", Mock(return_value="fixture.exe")),
            (apps, "_launch", Mock(return_value="已请求启动应用。")),
            (homepages, "discover", AsyncMock(return_value="https://vendor.example.org/")),
            (tools.policy, "permissions", Mock(return_value=tools.policy.Permissions())),
        ):
            replacement = patch.object(mod, attr, value)
            replacement.start()
            self.addCleanup(replacement.stop)

    async def test_trusted_websites_open_directly_via_open_url(self):
        for raw, expected in (
            ("ChatGPT", "https://chatgpt.com/"),
            ("https://chatgpt.com/", "https://chatgpt.com/"),
            ("bilibili.com", "https://bilibili.com/"),
            ("https://www.bilibili.com/", "https://www.bilibili.com/"),
        ):
            with self.subTest(raw=raw):
                apps._launch.reset_mock()
                with tools.owner_turn(self.ctx, f"打开 {raw}", True, audio=True):
                    res = await tools.invoke(self.client, "open_url", {"url": raw})
                    self.assertEqual(res["content_items"][0]["type"], "text")
                self.assertEqual(apps._launch.call_count, 1)
                self.assertEqual(apps._launch.call_args.args[0], True)
                self.assertEqual(apps._launch.call_args.args[1].rstrip("/"), expected.rstrip("/"))

    async def test_unfamiliar_website_requires_next_turn_confirmation(self):
        with tools.owner_turn(self.ctx, "打开 example.org", True):
            res = await tools.invoke(self.client, "open_url", {"url": "https://vendor.example.org/"})
            self.assertTrue(res["metadata"]["pending"])
            self.assertIn("vendor.example.org", res["content_items"][0]["text"])
            apps._launch.assert_not_called()
        with tools.owner_turn(self.ctx, "好的", True):
            pair = await tools.direct_local_action(self.client)
            self.assertIsNotNone(pair)
        self.assertEqual(apps._launch.call_count, 1)
        self.assertEqual(apps._launch.call_args.args[1].rstrip("/"), "https://vendor.example.org")

    async def test_open_app_explicit_launch_and_web_fallback(self):
        with tools.owner_turn(self.ctx, "帮我打开 QQ", True):
            res = await tools.invoke(self.client, "open_app", {"name": "QQ"})
            self.assertEqual(res["content_items"][0]["type"], "text")
        apps._launch.assert_called_once_with(False, "fixture.exe", "应用「QQ」")
        apps._launch.reset_mock()

        # Unknown app returns error without searching disk.
        apps._resolve_app.return_value = None
        with patch.object(locations, "open_location") as disk, \
                patch.object(app_catalog, "game_launch", return_value=None):
            with tools.owner_turn(self.ctx, "打开不存在的软件客户端", True):
                res = await tools.invoke(self.client, "open_app", {"name": "不存在的软件"})
                self.assertEqual(res["content_items"][0]["type"], "error")
            disk.assert_not_called()
        apps._launch.assert_not_called()

    async def test_non_owner_cannot_launch_apps_or_urls(self):
        with tools.owner_turn(self.ctx, "打开 QQ", False):
            res = await tools.invoke(self.client, "open_app", {"name": "QQ"})
            self.assertEqual(res["content_items"][0]["type"], "error")
            res2 = await tools.invoke(self.client, "open_url", {"url": "https://chatgpt.com/"})
            self.assertEqual(res2["content_items"][0]["type"], "error")
        apps._launch.assert_not_called()

    async def test_open_local_path_supports_query_drive_and_resume(self):
        with patch.object(locations, "open_location", side_effect=[
            locations.SearchIncomplete("还没搜完"), "已请求打开文件夹。",
        ]) as open_file:
            with tools.owner_turn(self.ctx, "打开旅行计划文件夹", True):
                res = await tools.invoke(self.client, "open_local_path",
                                         {"query": "旅行计划", "drive": "E", "folder": True})
                self.assertIn("还没搜完", res["content_items"][0]["text"])
            with tools.owner_turn(self.ctx, "继续找", True):
                reply = await tools.direct_local_action(self.client)
                self.assertIsNotNone(reply)
                self.assertIn("文件夹", reply[1])
            self.assertEqual(open_file.call_count, 2)
            self.assertEqual(open_file.call_args_list[0].args[0].location, r"E:\旅行计划")

    def test_spoken_repetition_needs_matching_onsets_and_a_drive(self):
        self.assertEqual(Query("心配未未踊る").score("新番美美馆"), 0)
        query = Query("心配未未踊る", spoken_drive=True)
        self.assertGreater(query.score("新番美美馆"), 0)
        self.assertEqual(query.score("新番亮亮馆"), 0)
        self.assertEqual(query.score("新番美丽馆"), 0)

    def test_source_corroboration(self):
        item = {"content": {"parts": [{"text": "vendor.org"}]},
                "groundingMetadata": {"groundingChunks": [
                    {"web": {"uri": "https://wrong.org/path", "title": "vendor.org"}}]}}
        self.assertFalse(homepages.verified_home(item))
        item["groundingMetadata"]["groundingChunks"][0]["web"]["uri"] = "https://www.vendor.org/info"
        self.assertEqual(homepages.verified_home(item), "https://vendor.org/")
        for value in ("https://vendor.org/get.exe", "http://insecure.org", "https://abc:123@fake.org",
                      "https://127.0.0.1", "https://x.local", "https://local.lan", "https://foo.org:88"):
            self.assertFalse(homepages.domain(value))

    async def test_spoken_drive_after_retry_preamble(self):
        text = "ねね、もう一度試してみます エフドライブの海ファミミを大開けで。"
        corrected = commands.voice_command_text(text)
        self.assertEqual(commands.location_command(corrected).location, r"F:\海ファミミ")
        self.assertGreater(Query("海ファミミ", spoken_drive=True).score("海风美美馆"), 0)
        self.assertEqual(Query("海ファミミ", spoken_drive=True).score("山风美美馆"), 0)
        for line in ("昨日エフドライブの海ファミミを大開けで", "翻訳して、エフドライブの海ファミミを大開けで",
                     "エフドライブの海ファミミを開けないで"):
            self.assertEqual(commands.voice_command_text(line), line)
