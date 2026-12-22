"""Offline regression tests for per-character request limits and timing."""
import asyncio
from collections import defaultdict, deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing
import json
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

import httpx

from jikimao_server import backend_api, performance, task_budget as budget
from jikimao_server.memory_scope import DEFAULT_ROLE, bind_role, bound_role


class RoleUsageTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(TemporaryDirectory()))
        self.db = self.root / "临时 #1" / "usage.sqlite3"
        stack.enter_context(patch.dict(os.environ, {
            "JIKIMAO_MEMORY_DIR": str(self.root / "memory"),
            "JIKIMAO_SETTINGS_FILE": str(self.root / "settings.local.json"),
            "JIKIMAO_BUDGET_DB": str(self.db),
            "JIKIMAO_BG_DAILY_LIMIT": "100",
            "JIKIMAO_WATCH_DAILY_LIMIT": "20",
        }))
        stack.enter_context(patch.object(backend_api, "_configured", backend_api._Configured()))
        stack.enter_context(patch.object(budget, "_today", return_value="2031-03-04"))
        for name in ("_samples", "_audio"):
            stack.enter_context(patch.object(performance, name,
                                             defaultdict(lambda: deque(maxlen=performance.WINDOW))))

    def select(self, uid):
        backend_api.configure_backend("https://fixture.invalid/v1", "fixture-only", "grok-4.7",
                                      role_id=uid, scoped=True, background=True)

    def test_legacy_file_stays_with_default_and_other_files_are_independent(self):
        self.db.parent.mkdir()
        with closing(sqlite3.connect(self.db)) as db:
            db.execute(budget._CREATE)
            db.execute("INSERT INTO jikimao_daily_calls VALUES ('2031-03-04','watch',8)")
            db.commit()
        self.assertEqual(budget.snapshot()["total"]["used"], 8)
        self.select("second")
        self.assertEqual(budget.snapshot()["total"]["used"], 0)
        self.assertFalse(budget._path().exists())
        self.assertTrue(budget.reserve("watch"))
        self.assertEqual(budget._path(), self.db.parent / "roles" / "second" / self.db.name)
        with closing(sqlite3.connect(budget._path())) as db:
            self.assertEqual(db.execute("SELECT * FROM jikimao_daily_calls").fetchall(),
                             [("2031-03-04", "watch", 1)])
        with bind_role(DEFAULT_ROLE):
            self.assertEqual(budget._path(), self.db)
            self.assertEqual(budget.snapshot()["total"]["used"], 8)
        self.select(DEFAULT_ROLE)
        self.assertEqual(budget.snapshot()["total"]["used"], 8)
        self.select("second")
        self.assertEqual(budget.snapshot()["total"]["used"], 1)

    def test_default_path_without_override_and_invalid_ids(self):
        fake = self.root / "src" / "jikimao_server" / "task_budget.py"
        with patch.object(budget, "__file__", str(fake)), patch.dict(os.environ, JIKIMAO_BUDGET_DB=""):
            legacy = self.root / ".runtime" / "task_budget.sqlite3"
            self.assertEqual(budget._path(), legacy)
            with bind_role("second"):
                self.assertEqual(budget._path(), legacy.parent / "roles" / "second" / legacy.name)
            self.assertFalse(legacy.parent.exists())
        self.select("../bad")
        with self.assertLogs(budget._LOG, level="WARNING"):
            self.assertFalse(budget.reserve("watch"))
        self.assertFalse(budget.snapshot()["ok"])
        self.assertFalse(self.db.exists())

    def test_simultaneous_role_limits_and_corrupt_counter_are_isolated(self):
        limits = {"red": 4, "blue": 7}

        def env():
            return {"JIKIMAO_BG_DAILY_LIMIT": str(limits[bound_role()])}

        def attempt(uid):
            with bind_role(uid):
                return budget.reserve("watch")

        with patch.object(budget, "effective_env", side_effect=env):
            with ThreadPoolExecutor(max_workers=8) as pool:
                results = list(pool.map(attempt, list(limits) * 16))
            for index, (role, cap) in enumerate(limits.items()):
                with bind_role(role):
                    self.assertEqual(sum(results[index::2]), cap)
                    self.assertEqual(budget.snapshot()["total"], {"used": cap, "remaining": 0, "limit": cap})
            with bind_role("red"):
                budget._path().write_bytes(b"broken")
                self.assertFalse(budget.snapshot()["ok"])
            with bind_role("blue"):
                self.assertEqual(budget.snapshot()["total"]["used"], limits["blue"])
        self.assertFalse(self.db.exists())

    async def test_late_audio_and_completion_stay_with_the_originating_role(self):
        self.select("first")
        meter = performance.Measurement("chat")
        meter.attempt("grok-4.7", "low")
        meter.usage({"total_tokens": 135})
        with performance.conversation(audio_input=True):
            self.select("second")
            await asyncio.gather(*(asyncio.to_thread(performance.audio_sent) for _ in range(6)))
            await asyncio.gather(*(asyncio.to_thread(meter.finish, True) for _ in range(6)))
        self.assertFalse(performance.snapshot()["rows"])
        self.assertFalse(performance.snapshot()["audio"])
        for _ in range(performance.WINDOW + 6):
            newer = performance.Measurement("chat")
            newer.attempt("grok-4.7", "low")
            newer.usage({"total_tokens": 88})
            newer.finish(True)
        row, = performance.snapshot()["rows"]
        self.assertEqual((row["calls"], row["total_tokens"]), (performance.WINDOW, 88))
        with bind_role("first"):
            report = performance.snapshot()
            item, = report["rows"]
            audio, = report["audio"]
            self.assertEqual((audio["task"], audio["calls"]), ("voice", 1))
            self.assertEqual((item["calls"], item["total_tokens"]), (1, 135))
            self.assertNotIn('"first"', json.dumps(report))
            self.assertNotIn("fixture-only", json.dumps(report))

    async def test_switch_during_a_retry_never_charges_the_new_role(self):
        self.select("first")
        route = SimpleNamespace(model="gemini-3.8-flash", fallback="grok-4.7",
                                url="https://fixture.invalid/v1/chat/completions", reasoning=lambda _: "")

        async def fail_once(*args, **kwargs):
            self.select("second")
            raise httpx.ConnectError("fixture")

        client = SimpleNamespace(post=AsyncMock(side_effect=fail_once))

        async def send(model, meter):
            await budget.post(client, "watch", route.url, route=route, measured=meter,
                              json={"model": model})

        with self.assertRaises(budget.BudgetExhausted):
            await budget.with_fallback("watch", route, send)
        client.post.assert_awaited_once()
        self.assertIsNone(bound_role())
        self.assertFalse(performance.snapshot()["rows"])
        self.assertEqual(budget.snapshot()["total"]["used"], 0)
        with bind_role("first"):
            self.assertEqual(budget.snapshot()["total"]["used"], 1)
            self.assertEqual(performance.snapshot()["rows"][0]["successes"], 0)

    async def test_unbound_stream_is_pinned_and_stops_when_its_connection_changes(self):
        self.select("first")
        with budget.automatic_turn("watch"):
            self.assertTrue(await budget.allow_stream())
            self.select("second")
            self.assertFalse(await budget.allow_stream())
            self.assertEqual(budget.snapshot()["total"]["used"], 1)
        self.assertEqual(budget.snapshot()["total"]["used"], 0)
        self.assertTrue(await budget.allow_stream())

    async def test_switch_inside_sqlite_worker_cannot_start_another_request(self):
        self.select("first")
        reserve = budget.reserve

        def switch_after_commit(task):
            self.assertEqual(bound_role(), "first")
            reserved = reserve(task)
            self.select("second")
            return reserved

        client = SimpleNamespace(post=AsyncMock())
        with patch.object(budget, "reserve", side_effect=switch_after_commit):
            with self.assertRaises(budget.BudgetExhausted):
                await budget.post(client, "watch", "https://fixture.invalid/v1/chat/completions",
                                  json={"model": "gemini-helium"})
        client.post.assert_not_awaited()
        self.assertEqual(budget.snapshot()["total"]["used"], 0)
        with bind_role("first"):
            self.assertEqual(budget.snapshot()["total"]["used"], 1)

    def test_public_helium_label_keeps_private_models_separate(self):
        with bind_role("first"):
            for name in ("gemini-helium-private", "gemini-helium"):
                record = performance.Measurement("chat")
                record.attempt(name)
                record.finish(True)
            row, = performance.snapshot()["rows"]
            self.assertEqual((row["model"], row["calls"]), ("gemini-helium", 1))

    def test_quick_reply_none_is_distinct_from_default_and_low(self):
        with bind_role("first"):
            for task, model, effort, elapsed in (
                ("quick", "grok-4.3", "", 900),
                ("quick", "grok-4.3", "unexpected", 700),
                ("quick", "grok-4.3", "low", 500),
                ("quick", "grok-4.3", "none", 120),
                ("quick", "grok-4.3", "none", 180),
                ("chat", "grok-4.7", "low", 750),
            ):
                meter = performance.Measurement(task)
                meter.attempt(model, effort)
                meter._first = elapsed
                meter.finish(True)
            rows = {row["task"]: row for row in performance.snapshot()["rows"]}
            self.assertEqual(
                {key: (row["model"], row["effort"], row["calls"], row["first_ms"])
                 for key, row in rows.items()},
                {"quick": ("grok-4.3", "none", 2, 150), "chat": ("grok-4.7", "low", 1, 750)},
            )
