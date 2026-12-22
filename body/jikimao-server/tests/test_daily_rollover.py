"""A long-running desktop must respect local days, role ownership and opt-out."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
import os
import unittest
from contextlib import ExitStack
from unittest.mock import Mock, patch

from jikimao_server import backend_api as routes, jikimao_memory as facts
from jikimao_server.memory_scope import bind_role, current_role


class DailyRollover(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch.dict(os.environ, {"JIKIMAO_DAILY_SUMMARY": "1"}))
        stack.enter_context(patch.object(facts, "_summary_started", {}))
        stack.enter_context(patch.object(facts, "_summary_running", set()))
        stack.enter_context(patch.object(routes, "_configured", routes._Configured()))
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

    def test_switch_requires_a_bound_turn_and_explicit_authorization_for_the_active_role(self):
        def select(**options):
            args = dict(role_id="reader", scoped=True, background=True, local_model=True)
            routes.configure_backend("http://127.0.0.1:11434/v1", "", "local", **{**args, **options})

        select()
        facts.start_daily_summary(after_turn=True)  # unbound callbacks cannot opt in
        with bind_role("reader"):
            for condition in ({"role_id": "other"}, {"scoped": False}, {"background": False}, {"blocked": True}):
                select(**condition)
                facts.start_daily_summary(after_turn=True)
            routes.configure_backend("https://fixture.invalid/v1", "", "cloud",
                                     role_id="reader", scoped=True, background=True)
            facts.start_daily_summary(after_turn=True)
            self.provider.assert_not_called()
            select()
            for _ in range(2):
                facts.start_daily_summary(after_turn=True)
        self.assertEqual(len(self.jobs), 1)
        self.jobs.pop()()
        self.assertEqual(self.results, [("reader", self.day)])

    def test_queued_summary_cannot_use_a_different_roles_connection(self):
        def select(uid):
            routes.configure_backend("http://127.0.0.1:11434/v1", "", uid, role_id=uid,
                                     scoped=True, background=True, local_model=True)

        # Exercise the real route lookup after reading a transcript. Replace
        # the transport and use a synthetic prompt instead of reading files.
        with (patch.object(facts, "backend_api", routes.backend_api),
              patch.object(facts.task_budget, "post_sync") as send):
            facts.run_daily_summary.side_effect = lambda today: facts._ask_brain(current_role())
            select("reader")
            with bind_role("reader"):
                facts.start_daily_summary(after_turn=True)
            select("visitor")
            with bind_role("visitor"):
                self.jobs.pop()()
                send.assert_not_called()
                facts.start_daily_summary(after_turn=True)
            self.jobs.pop()()
            send.assert_called_once()
            self.assertEqual(send.call_args.args[1].model, "visitor")
            self.assertNotIn(b"reader", send.call_args.args[2])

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
