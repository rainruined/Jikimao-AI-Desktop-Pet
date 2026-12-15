"""Use synthetic dates, requests, and a fresh SQLite file for every test."""

import os
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from jikimao_server import task_budget as budget


class TaskBudgetTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "临时 #1" / "usage.sqlite3"
        env = {f"JIKIMAO_{name.upper()}_DAILY_LIMIT": "" for name in budget._TASKS}
        env.update(JIKIMAO_BUDGET_DB=str(self.path), JIKIMAO_BG_DAILY_LIMIT="")
        overrides = patch.dict(os.environ, env)
        overrides.start()
        self.addCleanup(overrides.stop)
        today = patch.object(budget, "_today", return_value="2030-04-30")
        self.day = today.start()
        self.addCleanup(today.stop)

    def test_fresh_snapshot_does_not_create_file(self):
        report = budget.snapshot()
        self.assertTrue(report["ok"])
        self.assertEqual(report["day"], "2030-04-30")
        total = report["total"]
        self.assertEqual(total, {"used": 0, "remaining": 600, "limit": 600})
        self.assertEqual(report["tasks"]["watch"]["limit"], 480)
        other = sum(v["limit"] for k, v in report["tasks"].items() if k != "watch")
        self.assertGreater((total["limit"] - other) * 25, 3 * 3600)
        self.assertFalse(self.path.exists())

    def test_limits_are_shared_and_roll_over_on_local_date(self):
        os.environ["JIKIMAO_BG_DAILY_LIMIT"] = "3"
        os.environ["JIKIMAO_TAP_DAILY_LIMIT"] = "2"
        self.assertTrue(budget.reserve("tap"))
        self.assertTrue(budget.reserve("tap"))
        self.assertFalse(budget.reserve("tap"))
        self.assertEqual(budget.snapshot()["tasks"]["watch"]["remaining"], 1)
        self.assertTrue(budget.reserve("watch"))
        self.assertFalse(budget.reserve("peek"))
        self.assertEqual(budget.snapshot()["total"]["used"], 3)
        self.day.return_value = "2030-05-01"
        self.assertEqual(budget.snapshot()["total"]["used"], 0)
        self.assertTrue(budget.reserve("tap"))
        self.assertEqual(budget.snapshot()["tasks"]["tap"]["used"], 1)

    def test_disabled_or_invalid_settings_do_not_touch_database(self):
        for value in ("0", "-2", "1.5", "abc", "9" * 200):
            os.environ["JIKIMAO_TAP_DAILY_LIMIT"] = value
            self.assertFalse(budget.reserve("tap"))
        os.environ["JIKIMAO_BG_DAILY_LIMIT"] = "0"
        for task in budget._TASKS:
            self.assertFalse(budget.reserve(task))
        self.assertTrue(budget.reserve("chat"))
        self.assertTrue(budget.reserve("vision"))
        self.assertFalse(budget.reserve("unknown"))
        self.assertFalse(self.path.exists())

    def test_counts_only_no_content_or_identifiers(self):
        for task in budget._TASKS:
            self.assertTrue(budget.reserve(task))
        with closing(sqlite3.connect(self.path)) as db:
            columns = db.execute("PRAGMA table_info(jikimao_daily_calls)").fetchall()
            self.assertEqual([c[1] for c in columns], ["day", "task", "used"])
            self.assertEqual(
                set(db.execute("SELECT * FROM jikimao_daily_calls")),
                {("2030-04-30", name, 1) for name in budget._TASKS},
            )

    def test_concurrent_connections_respect_total_and_task_caps(self):
        os.environ["JIKIMAO_BG_DAILY_LIMIT"] = "10"
        os.environ["JIKIMAO_WATCH_DAILY_LIMIT"] = "4"
        requests = ["watch", "tap"] * 28
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(budget.reserve, requests))
        self.assertEqual(sum(results), 10)
        self.assertLessEqual(sum(results[::2]), 4)
        report = budget.snapshot()
        self.assertEqual(report["total"]["used"], 10)
        self.assertEqual(report["tasks"]["watch"]["used"], sum(results[::2]))
        self.assertTrue(all(t["remaining"] == 0 for t in report["tasks"].values()))

    def test_corrupt_file_is_preserved_and_foreground_is_available(self):
        self.path.parent.mkdir()
        self.path.write_bytes(b"broken")
        with self.assertLogs(budget._LOG, level="WARNING"):
            self.assertFalse(budget.reserve("watch"))
        self.assertTrue(budget.reserve("chat"))
        self.assertTrue(budget.reserve("vision"))
        self.assertEqual(self.path.read_bytes(), b"broken")
        report = budget.snapshot()
        self.assertFalse(report["ok"])
        self.assertIsNone(report["total"]["used"])
        self.assertEqual(report["tasks"]["tap"]["remaining"], 0)

    def test_write_lock_times_out_without_counting(self):
        self.assertTrue(budget.reserve("peek"))
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("BEGIN IMMEDIATE")
            with self.assertLogs(budget._LOG, level="WARNING"):
                self.assertFalse(budget.reserve("tap"))
            self.assertTrue(budget.reserve("vision"))
        self.assertEqual(budget.snapshot()["total"]["used"], 1)
        self.assertTrue(budget.reserve("tap"))
