"""Only synthetic folders are enumerated. Real shell execution is forbidden."""
from concurrent.futures import Future
from pathlib import Path
import os
from tempfile import TemporaryDirectory
from threading import Event
from unittest import TestCase, skipUnless
from unittest.mock import patch

from jikimao_server.desktop_controls import commands, known_folders, location_search as search, search_index


def command(label, **flags):
    return commands.LocalCommand("open_local_path", location=label, fuzzy=True, **flags)


class WindowsIndex(TestCase):
    def test_only_literal_drive_and_alphanumeric_fragment_can_enter_query(self):
        sql = search_index._statement(["D:\\", "Y:' OR TRUE", "\\\\machine\\dir"], "晴空测试%' OR 1=1")
        self.assertIn("file:D:\\", sql)
        self.assertIn("LIKE '%晴空测试%'", sql)
        self.assertNotIn("OR", sql)
        self.assertNotIn("machine", sql)
        self.assertIsNone(search_index._statement(["F:\\"], "%___'"))
        self.assertIsNone(search_index._statement([], "演出"))

    def test_slow_provider_does_not_block_and_unavailable_provider_falls_back(self):
        ready, release = Event(), Event()

        def slow(_):
            ready.set()
            release.wait(3)
            raise OSError("disabled")

        with patch.object(search_index, "_indexed_paths", side_effect=slow):
            try:
                result = search_index.probe(["F:\\"], "旅行相册")
                self.assertTrue(ready.wait(1))
                self.assertFalse(result.done())
            finally:
                release.set()
            self.assertEqual(result.result(timeout=1), ())


@skipUnless(os.name == "nt", "Windows metadata")
class LocalDiscovery(TestCase):
    def start(self, p):
        result = p.start()
        self.addCleanup(p.stop)
        return result

    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.desktop = self.root / "私人桌面"
        self.public = self.root / "公共桌面"
        self.downloads = self.root / "download"
        for item in (self.desktop, self.public, self.downloads):
            item.mkdir()
        fixture = {"Desktop": self.desktop, "PublicDesktop": self.public, "Downloads": self.downloads}
        self.start(patch.object(known_folders, "_shell_path",
                                side_effect=lambda name: fixture.get(name, self.root / "missing")))
        self.start(patch.object(os, "startfile", side_effect=AssertionError("unexpected launch")))
        self.index = self.start(patch.object(search_index, "probe", return_value=None))
        token = search.search_session.set(search.SearchSession())
        self.addCleanup(search.search_session.reset, token)

    def lookup(self, label, **kw):
        return search.lookup([self.root.anchor], label.split("\\"), command(label), lambda: True, **kw)

    def test_shell_redirect_and_alias_choose_personal_desktop_first(self):
        for term in ("desktop", "桌面", "デスクトップ", "바탕 화면", "escritorio"):
            hits, partial = self.lookup(term)
            self.assertEqual([h.path for h in hits], [self.desktop])
            self.assertFalse(partial)
        hits, _ = self.lookup("ダウンロード")
        self.assertEqual(hits[0].path, self.downloads)
        self.index.assert_not_called()
        self.assertFalse(known_folders.known_folders(["Z:\\"] if self.root.anchor != "Z:\\" else ["Y:\\"]))

    def test_public_hidden_desktop_is_allowed_but_not_hidden_children(self):
        import win32api
        import win32con
        hidden = self.public / "隐身文件"
        hidden.mkdir()
        for folder in [self.public, hidden]:
            flags = win32api.GetFileAttributes(str(folder))
            win32api.SetFileAttributes(str(folder), flags | win32con.FILE_ATTRIBUTE_HIDDEN)
            self.addCleanup(win32api.SetFileAttributes, str(folder), flags)
        (hidden / "日落.txt").touch()
        (self.downloads / "日落.txt").touch()
        wanted = self.public / "旅行日记.txt"
        wanted.touch()
        self.assertEqual(self.lookup("桌面\\日落")[0], [])
        hits, partial = self.lookup("デスクトップ\\旅行日记")
        self.assertFalse(partial)
        self.assertEqual([h.path for h in hits], [wanted])
        self.index.assert_not_called()

    def test_continue_without_drive_and_keep_other_sessions_separate(self):
        wanted = self.downloads / "2026" / "冬天" / "演奏会.pdf"
        wanted.parent.mkdir(parents=True)
        wanted.touch()
        name = "下载\\演奏会"
        self.assertEqual(self.lookup(name, max_entries=1), ([], True))
        self.assertEqual(self.lookup(name, max_entries=1), ([], True))
        other = search.search_session.set(search.SearchSession())
        try:
            self.assertEqual(self.lookup(name, max_entries=1), ([], True))
        finally:
            search.search_session.reset(other)
        hits, partial = self.lookup(name, max_entries=1)
        self.assertEqual([h.path for h in hits], [wanted])
        self.assertFalse(partial)

    def test_single_letter_in_desktop_matches_full_stem_only(self):
        wanted = self.desktop / "A.docx"
        wanted.touch()
        (self.desktop / "Annual.xlsx").touch()
        hits, partial = self.lookup("Desktop\\A")
        self.assertEqual([h.path for h in hits], [wanted])
        self.assertFalse(partial)

    def test_can_resume_mid_directory_and_move_to_another_keyword(self):
        for number in range(7):
            (self.downloads / f"report{number}.pdf").touch()
        entries = list(self.downloads.iterdir())
        name = "Downloads\\" + entries[-1].stem
        self.assertEqual(self.lookup(name, max_entries=2), ([], True))
        first = "Downloads\\" + entries[0].stem
        self.assertEqual(self.lookup(first, max_entries=2)[0][0].path, entries[0])
        for _ in range(3):
            self.assertEqual(self.lookup(name, max_entries=2), ([], True))
        hits, partial = self.lookup(name, max_entries=2)
        self.assertEqual([h.path for h in hits], [entries[-1]])
        self.assertFalse(partial)

    def test_cursor_cannot_cross_scope_keyword_expiry_or_superseding_request(self):
        session = search.SearchSession()
        rev, _ = session.take("one")
        session.save(rev, "one", (1,))
        self.assertEqual(session.take("two")[1], None)
        session.save(rev, "one", (2,))
        self.assertIsNone(session.take("one")[1])
        with patch.object(search, "monotonic", return_value=0):
            rev, _ = session.take("one")
            session.save(rev, "one", (2,))
        with patch.object(search, "monotonic", return_value=91):
            self.assertIsNone(session.take("one")[1])

    def test_index_hits_must_pass_scope_parent_and_file_policy(self):
        folder = self.downloads / "旅行"
        folder.mkdir()
        wanted = folder / "演奏会.pdf"
        outside = self.public / wanted.name
        wrong_parent = self.downloads / wanted.name
        executable = folder / "演奏会.exe"
        secret = folder / "密码演奏会.txt"
        for f in (wanted, outside, wrong_parent, executable, secret):
            f.touch()
        target = search._Target(["旅行", "演奏会"], command("旅行\\演奏会"))
        target.indexed([outside, wrong_parent, executable, secret, folder / "演奏会.mp3", wanted],
                       [(self.downloads, 0)], lambda: True)
        self.assertEqual(list(target.found), [wanted])

    def test_indexed_result_can_skip_a_long_walk(self):
        base = self.downloads / "演奏" / "上半场"
        base.mkdir(parents=True)
        wanted = base / "音乐片段.mp4"
        wanted.touch()
        result = Future()
        result.set_result((wanted,))
        self.index.return_value = result
        anchor = Path(self.root.anchor)
        original = os.scandir

        def sandbox(path):
            if path == anchor:
                return original(self.desktop)
            if path != self.downloads:
                self.fail("did not use verified index hit")
            return original(path)

        with patch.object(search, "_folders", return_value=[(self.downloads, 0), (anchor, 0)]), \
                patch.object(os, "scandir", side_effect=sandbox):
            hits, partial = self.lookup("音乐片段")
        self.assertEqual([h.path for h in hits], [wanted])
        self.assertFalse(partial)
        self.index.assert_called_once()
