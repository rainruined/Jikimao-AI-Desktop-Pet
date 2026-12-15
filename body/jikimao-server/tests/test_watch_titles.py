"""A local nickname can locate a work, never invent an episode or a shared event."""
from contextlib import closing
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from jikimao_server import jikimao_memory as memory, watch_archive as archive, watch_titles as titles
from jikimao_server.memory_scope import bind_role, memory_dir


class TitleLookup(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, JIKIMAO_MEMORY_DIR=tmp.name, JIKIMAO_MEMORY_FILE="")
        env.start()
        self.addCleanup(env.stop)
        self.file = Path(tmp.name) / "watch.sqlite3"
        with closing(sqlite3.connect(self.file)) as db, db:
            db.execute("CREATE TABLE sessions (title_key TEXT, started REAL, notes TEXT)")
            db.execute("CREATE INDEX by_title ON sessions(title_key,started DESC)")
        self.add("風之島裡的千歲同學")
        self.add("風之島裡的千歲同學 第二季")
        self.add("剧场版 風之島裡的千歲同學")
        self.add("風之島裡的千歲同學 外傳")
        self.add("绝密的千岁同学", started=500)

    def add(self, *titles_, started=20):
        with closing(sqlite3.connect(self.file)) as db, db:
            db.executemany("INSERT INTO sessions VALUES(?, ?, '不要读全文')",
                           [(archive.title_key(name), started) for name in titles_])

    def match(self, q, topic=""):
        return titles.resolve_title(q, topic=topic, now=100)

    def test_unique_short_and_full_names_do_not_overwrite_old_keys(self):
        original = self.file.read_bytes()
        for query, topic in [
                ("上次看《千岁同学》有什么名场面？", ""),
                ("《风之岛里的千岁同学》", ""),
                ("我们一起看过的千岁同学", "千岁同学")]:
            reference = self.match(query, topic)
            self.assertTrue(reference.matched)
            self.assertFalse(reference.ambiguous)
            self.assertEqual(reference.key, "風之島裡的千歲同學")
            self.assertEqual(reference.mention, topic)
        self.assertEqual(self.file.read_bytes(), original)
        self.assertFalse(self.match("《千岁》").matched)
        self.assertEqual(titles.topic_forms("千歲同學"), ("千岁同学", "千岁"))
        self.assertEqual(titles.topic_forms("小君"), ("小君",))
        self.assertEqual(titles.fold("🌙千歲同學"), "🌙千岁同学")

    def test_edition_and_season_do_not_cross(self):
        self.assertEqual(self.match("《千岁同学》S02").key, "風之島裡的千歲同學第二季")
        for q in ("《千岁同学》第三季", "剧场版《千岁同学》", "《千岁同学》外传", "《千岁同学》OVA"):
            self.assertFalse(self.match(q).matched)
        self.assertFalse(self.match("千岁同学第二季", "千岁同学").matched)
        self.assertTrue(self.match("《千岁同学》跟《千岁同学外传》").ambiguous)
        self.assertEqual(titles.equivalent_key("千岁同学", now=100), "千岁同学")
        self.assertEqual(titles.equivalent_key("风之岛里的千岁同学", now=100), "風之島裡的千歲同學")

    def test_ambiguity_exact_match_and_upper_bound(self):
        self.add("春天的千岁同学")
        got = self.match("《千岁同学》")
        self.assertTrue(got.ambiguous)
        self.assertFalse(got.matched)
        self.add("千岁同学")
        self.assertTrue(self.match("《千岁同学》").matched)
        self.assertEqual(self.match("《千岁同学》").key, "千岁同学")
        with patch.object(titles, "_MAX_TITLES", 1):
            self.assertFalse(self.match("《千岁同学》").matched)

    def test_forgetting_and_role_switch(self):
        with bind_role("guest-role"):
            self.assertFalse(self.match("《千岁同学》").matched)
            self.assertFalse(memory_dir().exists())
        memory.archive_matching("千岁同学")
        self.assertFalse(self.match("《千岁同学》").matched)
        self.assertTrue(memory.exclusion_filter()("别提千歲同學的事情"))
        other = memory._ArchiveFilter({"archive": [("归档 / 忘记=千歲同學", "例")]})
        self.assertTrue(other.excludes("千岁同学"))
        self.assertFalse(other.excludes("千岁山"))

    def test_no_eager_lookup_for_generic_time_questions(self):
        with patch.object(titles, "_catalog", side_effect=AssertionError("must not read index")):
            self.assertIsNone(self.match("上个月看了什么？").key)
            self.assertIsNone(self.match("上次看了什么？", "其他人").key)
        self.assertEqual(titles._catalog(float("nan")), ())
        with patch.object(sqlite3, "connect", side_effect=sqlite3.OperationalError):
            self.assertFalse(self.match("《千岁同学》").matched)
