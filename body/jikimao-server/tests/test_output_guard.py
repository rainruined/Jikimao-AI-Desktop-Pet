"""Synthetic playback checks. No hardware, sessions, player or microphone needed."""

from contextlib import ExitStack
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from jikimao_server import output_guard as guard


class PlaybackChecks(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.now = 10.0
        clock = SimpleNamespace(monotonic=lambda: self.now, sleep=self.advance)
        stack.enter_context(patch.object(guard, "time", clock))
        stack.enter_context(patch.object(guard, "os", SimpleNamespace(name="nt")))
        stack.enter_context(patch.object(guard, "_quiet_after", 0.0))
        self.runtime = stack.enter_context(patch.object(guard.smtc, "_Runtime")).return_value
        self.get = stack.enter_context(patch.object(guard.smtc, "_get", return_value=0.0))

    def advance(self, delay):
        self.now += delay

    def check(self, meters=(10, 20), idle=True):
        with patch.object(guard, "_render_meters", return_value=meters), \
                patch.object(guard, "_media_idle", return_value=idle):
            return guard.playback_quiet()

    def test_no_sessions_and_negligible_levels_allow_reaction(self):
        self.get.return_value = .00001
        self.assertTrue(self.check())
        self.assertEqual([call.args[0] for call in self.get.call_args_list], [10, 20] * guard._READS)
        self.assertAlmostEqual(self.now - 10, .120)

    def test_later_peak_on_another_device_blocks_through_brief_gap(self):
        self.get.side_effect = [0, 0, 0, .01]
        self.assertFalse(self.check())
        self.get.side_effect = None
        self.advance(.75)
        self.assertFalse(self.check())
        self.assertEqual(self.get.call_count, 4)
        self.advance(.3)
        self.assertTrue(self.check())

    def test_unknown_loud_or_invalid_levels_fail_closed(self):
        self.assertFalse(self.check(meters=()))
        for reading in (-1, float("nan"), 1.1, .001, OSError("driver")):
            with self.subTest(reading=reading):
                self.advance(2.)
                self.get.side_effect = [reading]
                self.assertFalse(self.check())
        self.get.side_effect = None
        self.assertFalse(self.check(idle=False))

    def test_missing_platform_or_stalled_driver_does_not_allow_reaction(self):
        with patch.object(guard.os, "name", "posix"):
            self.assertFalse(self.check())
        self.runtime.factory.assert_not_called()
        self.get.side_effect = lambda *args: self.advance(guard._BUDGET) or 0
        self.assertFalse(self.check())
        self.assertEqual(self.get.call_count, 1)

    def test_media_state_covers_silent_scenes_without_fetching_identifiers(self):
        for states, expected in (([], True), ([0, 1, 3, 5], True), ([5, 4], False),
                                 ([2], False), ([99], False)):
            with self.subTest(states=states):
                self.get.side_effect = [1, len(states), *states]
                self.assertIs(guard._media_idle(self.runtime, 42, self.now + .25), expected)
        self.runtime.source.assert_not_called()

    def test_stalled_or_failed_media_query(self):
        for status in (0, 2, 3):
            self.get.return_value = status
            start = self.now
            self.assertFalse(guard._media_idle(self.runtime, 42, start + .025))
            self.assertLess(self.now - start, .032)

    def test_enumerates_active_render_devices_only(self):
        ole = Mock()
        ole.CoCreateInstance.return_value = 0
        self.runtime.obj.side_effect = ["outputs", "device1", "meter1", "device2", "meter2"]
        self.get.return_value = 2
        with patch.object(guard.c, "WinDLL", create=True, return_value=ole):
            self.assertEqual(guard._render_meters(self.runtime, self.now + .28), ["meter1", "meter2"])
        enum, first, _, second, _ = self.runtime.obj.call_args_list
        self.assertEqual(enum.args[1], 3)
        self.assertEqual([arg.value for arg in enum.args[2:]], [0, 1])
        self.assertEqual([first.args[2].value, second.args[2].value], [0, 1])
