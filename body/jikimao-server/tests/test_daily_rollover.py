"""A long-running desktop must respect local days, role ownership and opt-out."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
import os
import unittest
from contextlib import ExitStack
from unittest.mock import Mock, patch

from jikimao_server import jikimao_memory as facts
from jikimao_server.memory_scope import bind_role, current_role


class DailyRollover(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch.dict(os.environ, {"JIKIMAO_DAILY_SUMMARY": "1"}))
        stack.enter_context(patch.object(facts, "_summary_started", {}))
        stack.enter_context(patch.object(facts, "_summary_running", set()))
        self.day = date(2026, 12, 31)
        cal = stack.enter_context(patch.object(facts, "datetime"))
        cal.date.today.side_effect = lambda: self.day
        self.provider = stack.enter_context(patch.object(facts, "backend_api"))
        self.results, self.jobs = [], []
        def summarize(today):
            self.results.append((current_role(), today))
        stack.enter_context(patch.object(facts, "run_daily_summary", side_effect=summarize))

        def spawn(*, target, **kwargs):
            return Mock(start=lambda: self.jobs.append(target))

        # Only replace this module's thread factory. Leave the actual thread
        # pool available for the two-window race below.
        stack.enter_context(patch.object(facts, "threading", Mock(Thread=spawn)))

    def advance(self):
        self.day += timedelta(days=1)

    def test_once_across_windows_and_roles_even_on_new_year(self):
        def start():
            with bind_role("pet"):
                facts.start_daily_summary()
        with ThreadPoolExecutor(max_workers=6) as workers:
            list(workers.map(lambda _: start(), range(12)))
        self.assertEqual(len(self.jobs), 1)
        self.jobs.pop()()
        with bind_role("pet"):
            facts.start_daily_summary(after_turn=True)
            self.assertFalse(self.jobs)
            self.advance()
            facts.start_daily_summary(after_turn=True)
            facts.start_daily_summary(after_turn=True)
        with bind_role("fish"):
            facts.start_daily_summary(after_turn=True)
            self.assertEqual(len(self.jobs), 1)
            facts.start_daily_summary()
        for task in self.jobs:
            task()
        self.assertEqual(self.results, [("pet", date(2026, 12, 31)), ("pet", self.day), ("fish", self.day)])
        self.assertEqual(self.provider.call_count, 3)

    def test_no_overlap_if_yesterdays_job_is_still_pending(self):
        facts.start_daily_summary()
        first = self.day
        self.advance()
        facts.start_daily_summary(after_turn=True)
        self.assertEqual(len(self.jobs), 1)
        self.jobs.pop()()
        self.assertEqual(self.results, [(current_role(), first)])
        facts.start_daily_summary(after_turn=True)
        self.jobs.pop()()
        self.assertEqual(self.results[-1][1], self.day)

    def test_off_missing_credentials_and_launch_failure_are_safe(self):
        with patch.dict(os.environ, {"JIKIMAO_DAILY_SUMMARY": "0"}):
            facts.start_daily_summary()
        self.provider.assert_not_called()
        self.provider.side_effect = ValueError("paused")
        facts.start_daily_summary()
        self.assertFalse(self.jobs)
        self.provider.side_effect = None
        with patch.object(facts.threading, "Thread", side_effect=RuntimeError("worker unavailable")):
            facts.start_daily_summary()
        self.assertFalse(facts._summary_running)
        self.assertFalse(facts._summary_started)
        facts.start_daily_summary()
        self.assertEqual(len(self.jobs), 1)
        self.jobs.pop()()
        self.advance()
        self.provider.side_effect = ValueError("background disabled")
        facts.start_daily_summary(after_turn=True)
        self.assertFalse(self.jobs)
        self.provider.side_effect = None
        facts.start_daily_summary(after_turn=True)
        self.assertEqual(len(self.jobs), 1)
