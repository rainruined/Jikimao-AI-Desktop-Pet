"""Synthetic, local-only discovery and one-turn selection checks."""
from pathlib import Path
import os
from tempfile import TemporaryDirectory
from unittest import TestCase, IsolatedAsyncioTestCase, skipUnless
from unittest.mock import patch
from types import SimpleNamespace

from jikimao_server.desktop_controls import commands, location_search, locations
from jikimao_server.desktop_controls.name_match import Query
from jikimao_server.desktop_controls.selection import Selection
from jikimao_server.companion_open import ActionFailure
import test_local_turn as pipeline


class Matching(TestCase):
    def test_phonetic_short_names_and_typos(self):
        for q, target in (("乐对", "乐队"), ("海按", "海岸"), ("星晨乐队", "星辰乐队"),
                          ("xcld", "星辰乐队"), ("haian", "海岸"), ("档案", "旅行档案精选"),
                          ("holiady", "Holiday"), ("青空企划", "青空摄影企划"),
                          ("动物世界", "動物世界"), ("新番", "新番小屋")):
            self.assertGreater(Query(q).score(target), 0, q)

    def test_spoken_kana_needs_drive_prefix_and_order(self):
        self.assertTrue(Query("春メモ", spoken_drive=True).score("春风漫漫路"))
        self.assertFalse(Query("春メモ").score("春风漫漫路"))
        self.assertFalse(Query("春メモ", spoken_drive=True).score("春季徒步路线"))
        self.assertFalse(Query("春メモ", spoken_drive=True).score("陌生漫漫路"))

    def test_never_drop_suffix_or_episode_numbers(self):
        for q, name in (("档案bt", "档案"), ("第1话", "第10话"), ("第13集", "第12集"),
                        ("demo2015", "demo2016"), ("唐", "唐人街"), ("", "任意")):
            self.assertEqual(Query(q).score(name), 0)

    def test_scoped_selection(self):
        now = Selection(4, (("alpha",), ("bravo",)))
        self.assertTrue(now.current(5))
        self.assertFalse(now.current(6))
        self.assertFalse(Selection(4, now.matches, expires=0).current(5))
        for q in ("第一个", "1", "1番目", "open the first one"):
            self.assertEqual(now.select(q), ("alpha",))
        for q in ("第二个吧", "二つ目", "选第二个", "选 2"):
            self.assertEqual(now.select(q), ("bravo",))
        for q in ("别打开第一个", "上次第一个", "如何打开第二个", "第三个"):
            self.assertIsNone(now.select(q))


@skipUnless(os.name == "nt", "Windows identity checks")
class LocalSearch(IsolatedAsyncioTestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.enter(patch.object(locations, "_roots", return_value=[self.base.anchor]))
        self.scope = self.enter(patch.object(location_search, "_folders", return_value=[(self.base, 0)]))
        self.launch = self.enter(patch.object(os, "startfile"))

    def enter(self, patcher):
        value = patcher.start()
        self.addCleanup(patcher.stop)
        return value

    def run_search(self, name, **kwargs):
        return locations.open_location(commands.LocalCommand("open_local_path", location=name, fuzzy=True, **kwargs),
                                       lambda: True)

    def test_nested_folder_hint_and_file_extension(self):
        base = self.base / "旅行相册" / "冬日出行" / "照片整理"
        base.mkdir(parents=True)
        target = base / "海岸的早晨 01.mkv"
        target.touch()
        target.with_suffix(".mp4").touch()
        (self.base/"海岸 01.mkv").touch()
        (self.base/"海岸 02.mkv").touch()
        self.assertNotIsInstance(self.run_search("旅行\\海岸01.mkv", file_only=True), ActionFailure)
        self.launch.assert_called_once_with(str(target), "open")

    def test_disallowed_names_and_documents_do_not_become_open_candidates(self):
        for name in ("海岸.exe", "海岸.lnk", "海岸文档.ps1", "海岸.url", "海岸密码.txt", "海岸.html"):
            (self.base/name).touch()
        (self.base/"海岸").mkdir()
        (self.base/".hidden").mkdir()
        (self.base/".hidden"/"海岸.txt").touch()
        self.assertIsInstance(self.run_search("海岸", file_only=True), ActionFailure)
        for invalid in ("..\\海岸", "海岸.ps1", "海岸.lnk", "海岸*.txt", r"\\server\share"):
            self.assertIsInstance(self.run_search(invalid), ActionFailure)
        self.launch.assert_not_called()

    def test_suffixed_sibling_and_explicit_qualifier(self):
        for folder in ("星光旅途", "星光旅途bt"):
            (self.base/folder).mkdir()
        for q, expected in (("星光", "星光旅途"), ("星光bt", "星光旅途bt")):
            self.run_search(q, folder=True)
            self.launch.assert_called_once_with(str(self.base/expected), "open")
            self.launch.reset_mock()

    def test_no_drive_widening_and_bounded_scans(self):
        (self.base/"演奏会").mkdir()
        self.assertIsInstance(self.run_search("Z:\\演奏会"), ActionFailure)
        self.scope.assert_not_called()
        c = commands.LocalCommand("open_local_path", location="演奏", fuzzy=True)
        self.assertEqual(location_search.lookup([], ["演奏"], c, lambda:True, max_entries=0), ([], True))
        self.assertEqual(location_search.lookup([], ["演奏"], c, lambda:False), ([], True))
        self.launch.assert_not_called()

    def test_choice_rechecks_identity(self):
        for folder in ("冬日旅行", "冬日演出"):
            (self.base/folder).mkdir()
        result = self.run_search("冬日", folder=True)
        self.assertIsInstance(result, locations.LocationChoices)
        frozen = result.matches[0]
        frozen[0].rename(self.base/"renamed")
        frozen[0].mkdir()
        self.assertIsInstance(locations.dispatch(frozen, lambda:True), ActionFailure)
        self.assertIsInstance(locations.dispatch(result.matches[1], lambda:False), ActionFailure)
        self.launch.assert_not_called()

    def conversation(self):
        original = locations.open_location
        c = pipeline.LocalTurn()
        # Share this test's async cleanup stack, so the microphone fixture
        # cannot leave a mocked dispatcher installed for the next test.
        c.addCleanup = self.addCleanup
        c.setUp()
        self.addCleanup(c.tearDown)
        self.enter(patch.object(locations, "open_location", original))
        return c

    async def test_application_miss_finds_plain_name_without_rerouting_explicit_launch(self):
        from jikimao_server import companion_open, companion_tools as tools

        client = SimpleNamespace()
        ctx = SimpleNamespace(mcp_client=client)
        (self.base/"晴空旅行").mkdir()
        with patch.object(companion_open, "_resolve_app", return_value=None):
            with tools.owner_turn(ctx, "启动晴空应用", True):
                res = await tools.invoke(client, "open_app", {"name": "晴空"})
                self.assertEqual(res["content_items"][0]["type"], "error")
                self.launch.assert_not_called()
            with tools.owner_turn(ctx, "打开晴空文件夹", True):
                res = await tools.invoke(client, "open_local_path", {"query": "晴空", "folder": True})
                self.assertEqual(res["content_items"][0]["type"], "text")
        self.launch.assert_called_once_with(str(self.base/"晴空旅行"), "open")

    async def test_choose_never_leaks_paths_to_memory_or_another_client(self):
        from jikimao_server import companion_tools as tools

        client = SimpleNamespace()
        ctx = SimpleNamespace(mcp_client=client)
        for folder in ("春游记录", "春游照片"):
            (self.base/folder).mkdir()
        with tools.owner_turn(ctx, "打开春游文件夹", True):
            res = await tools.invoke(client, "open_local_path", {"query": "春游", "folder": True})
            self.assertIn("第几个", res["content_items"][0]["text"])
            self.launch.assert_not_called()
        session = client._companion
        picked = session.selection.matches[1][0]
        with tools.owner_turn(ctx, "第二个", True):
            pair = await tools.direct_local_action(client)
            self.assertIsNotNone(pair)
        self.launch.assert_called_once_with(str(picked), "open")
        self.assertIsNone(session.selection)
        # Re-open choices on client, then confirm another client cannot consume them.
        with tools.owner_turn(ctx, "打开春游文件夹", True):
            await tools.invoke(client, "open_local_path", {"query": "春游", "folder": True})
        other = SimpleNamespace()
        with tools.owner_turn(SimpleNamespace(mcp_client=other), "第一个", True):
            self.assertIsNone(await tools.direct_local_action(other))
        self.launch.assert_called_once()
