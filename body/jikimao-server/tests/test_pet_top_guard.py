"""Windows transition and input policy without moving production windows."""
import importlib.util
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch


@unittest.skipUnless(sys.platform == "win32", "Windows desktop only")
class FullscreenGuardTests(unittest.TestCase):
    def setUp(self):
        source = Path(__file__).resolve().parents[3] / "tools/keep_on_top.py"
        spec = importlib.util.spec_from_file_location("pet_guard_test", source)
        m = self.module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
        with patch.object(m, "user32"):
            self.guard = m.Guard(123)
        g = self.guard
        g.foreground = Mock(return_value=45)
        g.fullscreen_app = Mock(side_effect=lambda window: window in (45, 46))
        g.is_pet_above = Mock(return_value=True)
        g.passive_pet = Mock(return_value=True)
        g.defer = Mock()
        g.publish = Mock()
        g.raise_pet = Mock()

    def test_no_z_order_loop_even_when_position_events_repeat(self):
        g = self.guard
        for _ in range(80):
            g.transition(45)
        self.assertEqual(g.defer.call_count, 2)
        for _delay, fg, rev in (call.args for call in g.defer.call_args_list):
            g.reconcile(fg, rev)
        g.publish.assert_called_once_with("FULLSCREEN", True)
        g.raise_pet.assert_not_called()
        g.transition(None)
        g.publish.assert_called_with("FULLSCREEN", False)

    def test_recheck_late_promotion_and_unsuccessful_first_windowpos(self):
        g = self.guard
        g.transition(45)
        g.reconcile(45, g.revision)
        g.is_pet_above.return_value = False
        g.reconcile(45, g.revision)
        g.raise_pet.assert_called_once()
        g.transition(None)
        g.transition(45)
        g.raise_pet.return_value = False
        g.reconcile(45, g.revision)
        g.reconcile(45, g.revision)
        self.assertEqual(g.raise_pet.call_count, 3)

    def test_stale_timer_switch_to_another_app_unpinned_and_input(self):
        g = self.guard
        g.is_pet_above.return_value = False
        g.transition(45)
        rev = g.revision
        g.transition(46)
        g.reconcile(45, rev)
        g.reconcile(46, g.revision)
        g.foreground.return_value = 46
        g.passive_pet.return_value = False
        g.reconcile(46, g.revision)
        g.passive_pet.return_value = True
        g.pinned = False
        g.reconcile(46, g.revision)
        g.raise_pet.assert_not_called()

    def test_missing_topmost_style_is_repairable_only_on_passive_pet(self):
        m = self.module
        with patch.object(m, "user32") as api, patch.object(m, "window_pid", return_value=self.guard.pet_pid):
            api.IsIconic.return_value = False
            api.GetWindowLongW.return_value = m.WS_EX_NOACTIVATE | 0x20
            self.assertTrue(m.Guard.passive_pet(self.guard))
            api.GetWindowLongW.return_value = 0x20
            self.assertFalse(m.Guard.passive_pet(self.guard))

    def test_only_pet_can_move_and_never_activate(self):
        m = self.module
        with patch.object(m, "user32") as api:
            m.Guard.raise_pet(self.guard)
            args = api.SetWindowPos.call_args.args
            self.assertEqual(args[0].value, 123)
            self.assertEqual(args[2:6], (0,0,0,0))
            self.assertEqual(args[-1] & 0x13, 0x13)
            api.SetForegroundWindow.assert_not_called()
            api.SetFocus.assert_not_called()

    def test_generic_fullscreen_including_browser_not_shell_or_other_monitor(self):
        m = self.module
        with patch.object(m, "user32") as api, patch.object(m, "is_fullscreen", return_value=True), \
                patch.object(m, "is_cloaked", return_value=False), patch.object(m, "class_name", return_value="Video"), \
                patch.object(m, "exe_name") as exe:
            api.GetAncestor.return_value = 45
            api.IsWindowVisible.return_value = True
            api.IsIconic.return_value = False
            api.MonitorFromWindow.return_value = 100
            self.guard.pet_pid = 0
            for program in ["potplayermini64.exe","chrome.exe","editor.exe"]:
                exe.return_value = program
                self.assertTrue(m.Guard.fullscreen_app(self.guard, 45))
            exe.return_value = "explorer.exe"
            self.assertFalse(m.Guard.fullscreen_app(self.guard, 45))
            exe.return_value = "editor.exe"
            api.MonitorFromWindow.side_effect = [100,101]
            self.assertFalse(m.Guard.fullscreen_app(self.guard, 45))
