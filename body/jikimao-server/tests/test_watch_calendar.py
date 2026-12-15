"""Synthetic, clock-controlled calendar tests. No devices or service credentials."""
from contextlib import closing, ExitStack
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from jikimao_server import jikimao_anime_memory as anime, jikimao_memory as facts
from jikimao_server import watch_archive as archive, watch_calendar as cal
from jikimao_server.memory_scope import bind_role, memory_dir


class WatchCalendarTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        base = stack.enter_context(tempfile.TemporaryDirectory())
        stack.enter_context(patch.dict(os.environ, {
            "JIKIMAO_MEMORY_DIR": base, "JIKIMAO_MEMORY_FILE": "", "JIKIMAO_ANIME_MEMORY_FILE": "",
            "JIKIMAO_HISTORY_DIR": str(Path(base) / "history"),
        }))
        stack.enter_context(bind_role("calendar"))
        stack.enter_context(patch.object(anime, "backend_api", side_effect=AssertionError("offline")))
        self.db = memory_dir() / "watch.sqlite3"
        self.tz = timezone(timedelta(hours=9))
        self.now = datetime(2026, 12, 14, 14, tzinfo=self.tz)
        self.start = datetime(2026, 12, 12, 23, 57, tzinfo=self.tz).timestamp()

    def put(self, *, start=None, title="灯塔", watch_id="a" * 32, duration=500):
        start = self.start if start is None else start
        notes = ["秋野跳上舞台抢了话筒", "秋野挡在朋友身前"]
        dialogue = [("user", "我觉得秋野在抢风头"), ("assistant", "我也误会秋野了")]
        chosen = archive.excerpts({"scenes": [1, 2], "user": [1], "assistant": [2]}, notes, dialogue)
        archive.record(title, 4, chosen, ["不应出现在无关取回中的原始文本"], started=start,
                       ended=start+duration, note_times=[start+5, start+350],
                       dialogue_times=[start+6, start+375], watch_id=watch_id)

    def browse(self, start="2026-12-12", end="2026-12-13", **kwargs):
        return cal.browse_watch_days(start, end, now=self.now, **kwargs)

    def test_no_db_creation_and_explicit_bounds(self):
        self.assertEqual(self.browse()["days"], [])
        self.assertFalse(self.db.exists())
        for first, last, limit in (("2026-02-29", "2026-03-01", 1), ("2026-12-13", "2026-12-12", 1),
                                   ("2026-01-01", "2026-07-31", 2), ("2026-1-01", "2026-01-02", 5),
                                   ("2026-12-13", "2026-12-13", False), ("2026-12-13", "2026-12-13", 201)):
            with self.subTest(first=first, limit=limit), self.assertRaises(ValueError):
                self.browse(first, last, limit=limit)

    def test_midnight_splits_only_the_evidence_that_happened_then(self):
        self.put()
        original = self.db.read_bytes()
        data = self.browse()
        self.assertTrue(data["available"])
        self.assertFalse(data["truncated"])
        self.assertEqual([d["day"] for d in data["days"]], ["2026-12-13", "2026-12-12"])
        second, first = [d["items"][0] for d in data["days"]]
        self.assertEqual(first["start"], "23:57")
        self.assertIsNone(first["end"])
        self.assertTrue(first["continuesNext"])
        self.assertIn("话筒", str(first["scenes"]))
        self.assertIn("抢风头", str(first["owner"]))
        self.assertNotIn("朋友", str(first))
        self.assertEqual(first["assistant"], [])
        self.assertEqual(second["end"], "00:05")
        self.assertIsNone(second["start"])
        self.assertTrue(second["continuesFromPrevious"])
        self.assertNotIn("话筒", str(second))
        self.assertIn("朋友", str(second["scenes"]))
        self.assertEqual(second["owner"], [])
        self.assertIn("误会", str(second["assistant"]))
        for forbidden in ("a"*32, "watch.sqlite3", "原始文本", "note_times", "pending"):
            self.assertNotIn(forbidden, str(data))
        self.assertEqual(self.db.read_bytes(), original)
        self.assertEqual(self.browse(end="2026-12-12")["newerDay"], "2026-12-13")
        self.assertEqual(self.browse(start="2026-12-13")["olderDay"], "2026-12-12")

    def test_absolute_time_respects_caller_zone_and_excludes_future_lines(self):
        self.put()
        utc = self.browse(tz=timezone.utc)
        self.assertEqual(len(utc["days"]), 1)
        self.assertEqual(utc["days"][0]["items"][0]["start"], "14:57")
        now = datetime.fromtimestamp(self.start+120, self.tz)
        past = cal.browse_watch_days("2026-12-12", "2026-12-12", now=now)
        self.assertIn("话筒", str(past))
        self.assertNotIn("朋友", str(past))
        self.assertIsNone(past["newerDay"])
        self.assertFalse(past["days"][0]["items"][0]["continuesNext"])

    def test_nearest_day_jump_empty_range_future_records_and_truncation(self):
        self.put(start=self.start-45*86400, title="秋天")
        self.put()
        self.put(start=self.now.timestamp()+200, title="日后")
        empty = self.browse("2026-12-01", "2026-12-07")
        self.assertEqual(empty["days"], [])
        self.assertEqual(empty["newerDay"], "2026-12-12")
        self.assertEqual(empty["olderDay"], "2026-10-29")
        recent = self.browse("2026-12-13", "2026-12-13")
        self.assertIsNone(recent["newerDay"])
        self.assertNotIn("日后", str(self.browse(end="2026-12-16")))
        first = self.browse(limit=1)
        self.assertTrue(first["truncated"])
        self.assertEqual(first["days"][0]["day"], "2026-12-13")

    def test_legacy_rows_recover_scene_clock_but_never_impute_dialogue_time(self):
        notes = ["[23:59] 雪停了", "[00:01] 开始划船"]
        items = archive.excerpts({"scenes": [1, 2], "user": [1]}, notes, [("user", "时刻不详")])
        archive.record("小船", 1, items, notes, started=self.start)
        with closing(sqlite3.connect(self.db)) as db:
            db.execute("DROP INDEX by_day")
        days = self.browse()["days"]
        self.assertEqual(len(days), 2)
        self.assertIn("划船", str(days[0]))
        self.assertNotIn("雪停了", str(days[0]))
        self.assertNotIn("时刻不详", str(days))
        with closing(sqlite3.connect(self.db)) as db:
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name='by_day'").fetchone())

    def test_old_late_insert_uses_explicit_day_even_without_the_day_index(self):
        notes = ["剧团在原地等到傍晚"]
        archive.record("夏天", 2, archive.excerpts({}, notes, []), notes,
                       started=self.now.timestamp()-3600, date="2026-12-12")
        for indexed in (True, False):
            if not indexed:
                with closing(sqlite3.connect(self.db)) as db:
                    db.execute("DROP INDEX by_day")
            with self.subTest(indexed=indexed):
                start = self.now.replace(day=12, hour=0).timestamp()
                page = cal.read_page(start, start+86400, now=self.now.timestamp(), key="夏天", tz=self.tz)
                self.assertEqual(len(page.rows), 1)
                self.assertTrue(page.rows[0].day_only)
                self.assertFalse(cal.read_page(start+18*3600, start+86400, now=self.now.timestamp(),
                                               key="夏天", partial=True, tz=self.tz).rows)

    def test_dated_import_and_read_only_legacy_tail(self):
        anime.append_entry("雪国", "第2集信封掉落", "2026-12-12")
        path = memory_dir() / "一起看过的番.md"
        path.write_text("- [2026-12-12] 《夏天》第3集两人在海边遇见\n"
                        "- [2026-12-13] 《夏天》网友说的结局\n"
                        "- 没有日期的随笔\n", encoding="utf-8")
        raw = path.read_bytes()
        result = self.browse()
        items = result["days"][0]["items"]
        self.assertEqual({r["source"] for r in items}, {"archive", "legacy"})
        self.assertTrue(all(r["start"] is None and r["end"] is None for r in items))
        self.assertIn("信封", str(result))
        self.assertIn("海边", str(result))
        self.assertNotIn("结局", str(result))
        self.assertNotIn("随笔", str(result))
        self.assertEqual(path.read_bytes(), raw)

    def test_role_and_forget_filter_each_read_without_changing_sources(self):
        self.put()
        original = self.db.read_bytes()
        with bind_role("different-role"):
            self.assertFalse(self.browse()["days"])
            self.put(title="樱花")
            self.assertNotIn("灯塔", str(self.browse()))
        self.assertNotIn("樱花", str(self.browse()))
        facts.run_memory_tool("forget_memory", {"keyword": "抢风头"})
        filtered = self.browse()
        self.assertIn("话筒", str(filtered))
        self.assertNotIn("抢风头", str(filtered))
        self.assertNotIn("误会", str(filtered))
        facts.run_memory_tool("forget_memory", {"keyword": "灯塔"})
        self.assertEqual(self.browse()["days"], [])
        self.assertEqual(self.db.read_bytes(), original)

    def test_locked_file_filter_and_malformed_rows_fail_closed(self):
        self.put()
        with patch.object(facts, "exclusion_filter", side_effect=PermissionError):
            self.assertFalse(self.browse()["available"])
            self.assertNotIn("灯塔", str(self.browse()))
        with closing(sqlite3.connect(self.db)) as db, db:
            entries = ["{", "[]"*30000, '{"scenes":[{"id":1,"text":"X","at":"fake"}]}']
            for i, content in enumerate(entries):
                db.execute("INSERT INTO sessions VALUES (?,?,?,?,?,?,?,?)",
                           (str(i), self.start, "2026-12-12", "破损", "破损", 4, content, "[]"))
        data = self.browse()
        self.assertTrue(data["available"])
        self.assertIn("灯塔", str(data))
        self.assertNotIn("破损", str(data))
        self.db.write_bytes(b"invalid test fixture")
        self.assertFalse(self.browse()["available"])

    def test_lookback_does_not_consume_capacity_of_the_requested_window(self):
        self.put(start=self.start-10*86400)
        start = self.now.replace(day=7, hour=0).timestamp()
        entries = []
        for n in range(-96, 336):
            stamp = start + n*1800
            day = datetime.fromtimestamp(stamp, self.tz).date().isoformat()
            payload = {"_viewing": {"end": stamp+20}, "scenes": [{"id": 1, "text": "留下两串脚印"}]}
            entries.append((str(n), stamp, day, "冬天", "冬天", n+97, json.dumps(payload), "[]"))
        with closing(sqlite3.connect(self.db)) as db, db:
            db.executemany("INSERT INTO sessions VALUES(?,?,?,?,?,?,?,?)", entries)
        page = cal.read_page(start, start+7*86400, now=self.now.timestamp(), tz=self.tz)
        self.assertEqual(len(page.rows), 336)
        self.assertFalse(page.truncated)
        self.assertEqual(page.rows[0].episode, 432)

    def test_large_library_read_is_bounded_and_never_queries_raw_notes(self):
        self.put()
        with closing(sqlite3.connect(self.db)) as db, db:
            excerpt = json.dumps({"scenes": [{"id": 1, "text": "雪地里留下两串脚印"}]})
            db.executemany("INSERT INTO sessions VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                           ((f"old-{n}", self.start-1000-n, "2026-12-12", "冬天", "冬天", n+1,
                             excerpt, "ignored") for n in range(1500)))
        traced = []
        real = sqlite3.connect

        def connect(*args, **kwargs):
            self.assertIn("mode=ro", args[0])
            db = real(*args, **kwargs)
            db.set_trace_callback(traced.append)
            return db

        with patch.object(cal.sqlite3, "connect", side_effect=connect), patch.object(
                cal, "_decode", wraps=cal._decode) as decode:
            result = self.browse(limit=5)
        self.assertTrue(result["available"])
        self.assertTrue(result["truncated"])
        self.assertLessEqual(decode.call_count, cal.READ_LIMIT + 2*cal._NEIGHBORS + 32)
        self.assertLess(len(traced), 14)
        self.assertFalse(any("notes" in sql.casefold() for sql in traced))
        self.assertEqual(sum(len(d["items"]) for d in result["days"]), 5)


if __name__ == "__main__":
    unittest.main()
