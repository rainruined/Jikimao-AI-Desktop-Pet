"""Synthetic Win32 windows and UIA trees. No real desktop or browser access."""
from contextlib import nullcontext
from dataclasses import replace
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from jikimao_server.desktop_controls import browser_batch as batch, browser_windows as browser
from jikimao_server.desktop_controls.policy import Refused, Window


def _win(hwnd, app="chrome", title="Example page"):
    kind = "MozillaWindowClass" if app == "firefox" else "Chrome_WidgetWin_1"
    return Window(hwnd, 10 + hwnd, "100", f"D:\\Fixture\\{app}.exe", title, kind, 0, "",
                  (0, 0, 800, 600), (1280, 720), False)


def _tab(win, index):
    return SimpleNamespace(kind=50019, pid=win.pid, runtime_id=(win.hwnd, 2, index), name=f"Page {index}",
                           enabled=True, password=False, selected=index == 0, offscreen=True)


class BrowserBatchTests(unittest.TestCase):
    def setUp(self):
        self.args = {"action": "close_all_windows"}
        self.wins = {1: _win(1), 2: _win(2, "msedge"), 3: _win(3, "firefox")}
        self.disabled = set()
        self.device = Mock()
        self.device._window.side_effect = self.wins.__getitem__
        self.strips = {}
        self.automation = self.mock(browser, "automation", Mock(side_effect=self.accessibility))
        self.mock(browser, "_generation", 0)
        self.mock(browser, "_minimized", Mock(return_value=False))
        self.mock(browser, "_recent", None)
        self.handles = self.mock(browser, "_handles", Mock(side_effect=self.handles_for))
        self.post = self.mock(browser, "_post_close", Mock(side_effect=self.wins.pop))
        self.foreground = self.mock(browser, "_foreground", Mock(side_effect=AssertionError))
        self.ordinary = self.mock(batch, "_ordinary", Mock(return_value=True))
        self.exists = self.mock(batch, "_exists", Mock(side_effect=lambda h: h in self.wins))
        self.sleep = self.mock(batch.time, "sleep", Mock())

    def mock(self, module, name, value):
        harness = patch.object(module, name, value)
        self.addCleanup(harness.stop)
        return harness.start()

    def handles_for(self, _device):
        return [(hwnd, w.app, hwnd not in self.disabled) for hwnd, w in self.wins.items()]

    def accessibility(self, win, _guard):
        if win.hwnd not in self.strips:
            tabs = [_tab(win, 0), _tab(win, 1)]
            self.strips[win.hwnd] = SimpleNamespace(kind=50018, pid=win.pid, runtime_id=(win.hwnd, 1),
                                                    children=lambda: tabs, offscreen=True)
        return nullcontext(SimpleNamespace(children=lambda: [self.strips[win.hwnd]]))

    def token(self):
        return batch.target_token(self.device, self.args, lambda: True)

    def execute(self, token, guard=lambda: None):
        return batch.perform(self.device, self.args, guard, expected=token)

    def test_public_api_verifies_original_windows_without_activation(self):
        token = browser.target_token(self.device, self.args, lambda: None)
        self.assertRegex(token, r"^[0-9a-f]{64}$")
        self.post.assert_not_called()
        self.wins[1] = self.wins.pop(1)  # reorder without changing set membership
        self.assertEqual(token, self.token())
        result = browser.control(self.device, self.args, lambda: True, expected=token)
        self.assertEqual(result, batch._DONE)
        self.assertFalse(self.wins)
        self.assertCountEqual([call.args[0] for call in self.post.call_args_list], [1, 2, 3])
        self.assertFalse(browser._recent.window)
        self.foreground.assert_not_called()
        self.device.current.assert_not_called()
        self.device.close.assert_not_called()
        self.device.combo.assert_not_called()
        self.device.user.SetForegroundWindow.assert_not_called()

    def test_brand_filters_before_caption_checks_and_binds_to_consent(self):
        self.args["browser"] = "edge"
        self.wins[1] = replace(self.wins[1], title="Private browsing")
        self.disabled.add(3)
        token = self.token()
        self.assertEqual(self.execute(token), batch._DONE)
        self.post.assert_called_once_with(2)
        self.assertEqual(set(self.wins), {1, 3})
        self.assertTrue(all(c.args == (2,) for c in self.device._window.call_args_list))

    def test_minimized_native_strips_are_checked_linearly_without_restoring(self):
        self.wins.update({4: _win(4, "brave"), 5: _win(5, "opera"), 6: _win(6, "vivaldi")})
        self.wins[1] = replace(self.wins[1], rect=(-32000, -32000, -32000, -32000))
        self.assertEqual(self.execute(self.token()), batch._DONE)
        # Bind, validate the entire authorized set, then inspect just each
        # recipient once more immediately before posting.
        visits = [c.args[0].hwnd for c in self.automation.call_args_list]
        self.assertCountEqual(visits, [1, 2, 4, 5, 6] * 3)
        self.device.user.ShowWindowAsync.assert_not_called()
        self.device.user.SetForegroundWindow.assert_not_called()

    def test_web_app_without_native_strip_is_never_closed_or_read(self):
        document = SimpleNamespace(kind=50030, pid=self.wins[2].pid,
                                   children=Mock(side_effect=AssertionError("must not enter the DOM")))
        self.strips[2] = document
        with self.assertRaisesRegex(Refused, batch._BLOCKED):
            self.token()
        document.children.assert_not_called()
        self.post.assert_not_called()

    def test_inaccessible_or_sensitive_native_tabs_block_whole_batch(self):
        token = self.token()
        self.strips[2].children()[1].name = "Sign in"
        with self.assertRaisesRegex(Refused, batch._BLOCKED):
            self.execute(token)
        self.automation.side_effect = Refused(browser._UNAVAILABLE)
        with self.assertRaisesRegex(Refused, batch._BLOCKED):
            self.execute(token)
        self.post.assert_not_called()

    def test_unchanged_caption_does_not_authorize_new_or_replaced_tabs(self):
        token = self.token()
        tabs = self.strips[2].children()
        tabs.append(_tab(self.wins[2], 2))
        with self.assertRaisesRegex(Refused, browser._CHANGED):
            self.execute(token)
        tabs.pop()
        tabs[1].runtime_id = (2, 2, 88)
        with self.assertRaisesRegex(Refused, browser._CHANGED):
            self.execute(token)
        self.post.assert_not_called()

    def test_strip_change_after_first_close_stops_remaining_requests(self):
        token = self.token()

        def change_strip(hwnd):
            self.wins.pop(hwnd)
            self.strips[2].runtime_id = (2, 777)

        self.post.side_effect = change_strip
        with self.assertRaisesRegex(Refused, batch._INCOMPLETE):
            self.execute(token)
        self.post.assert_called_once_with(1)
        self.assertEqual(set(self.wins), {2, 3})

    def test_scope_token_cannot_be_reused_for_identical_current_set(self):
        self.wins.pop(2)
        self.wins.pop(3)
        self.args["browser"] = "chrome"
        token = self.token()
        del self.args["browser"]
        with self.assertRaises(Refused):
            self.execute(token)
        self.post.assert_not_called()

    def test_no_unbound_execution_or_non_default_selectors(self):
        for value in ("", None, "fake", "A" * 64, b"0" * 64):
            with self.subTest(value=value), self.assertRaises(Refused):
                self.execute(value)
        for arg, value in (("action", "close_window"), ("browser", "auto"), ("browser", "msedge"),
                           ("browser", None), ("title", "news"), ("index", 1), ("index", False),
                           ("window_title", "a"), ("window_index", 2), ("recent", True), ("force", False),
                           ("scope", "background"), ("site", "youtube"), ("number", 1), ("unknown", "")):
            with self.subTest(arg=arg), self.assertRaises(Refused):
                batch.target_token(self.device, {**self.args, arg: value}, lambda: True)
        self.handles.assert_not_called()
        self.post.assert_not_called()

    def test_no_targets_has_no_success_receipt(self):
        self.args["browser"] = "brave"
        with self.assertRaisesRegex(Refused, browser._NO_WINDOW):
            self.token()
        self.post.assert_not_called()

    def test_disabled_protected_or_unreadable_window_blocks_entire_batch(self):
        self.disabled.add(2)
        with self.assertRaisesRegex(Refused, batch._BLOCKED):
            self.token()
        self.disabled.clear()
        for change in ({"protected": True}, {"kind": "Untrusted"}, {"title": "支付"},
                       {"title": "Private Window"}, {"title": "개인정보 보호 창"},
                       {"title": "シークレット"}, {"title": "無痕模式"}):
            self.wins[2] = replace(_win(2, "msedge"), **change)
            with self.subTest(change=change), self.assertRaisesRegex(Refused, batch._BLOCKED):
                self.token()
        self.device._window.side_effect = OSError("raw path should not escape")
        with self.assertRaisesRegex(Refused, batch._BLOCKED):
            self.token()
        self.post.assert_not_called()

    def test_popup_or_duplicate_handle_aborts_before_first_request(self):
        token = self.token()
        self.ordinary.side_effect = lambda h: h != 3
        with self.assertRaisesRegex(Refused, batch._BLOCKED):
            self.execute(token)
        self.ordinary.side_effect = None
        self.handles.side_effect = lambda d: self.handles_for(d) + [(1, "chrome", True)]
        with self.assertRaisesRegex(Refused, batch._BLOCKED):
            self.token()
        self.post.assert_not_called()

    def test_new_window_disappearance_or_changed_identity_rejects_old_token(self):
        token = self.token()
        self.wins[4] = _win(4)
        with self.assertRaises(Refused):
            self.execute(token)
        self.wins.pop(4)
        removed = self.wins.pop(3)
        with self.assertRaises(Refused):
            self.execute(token)
        for change in ({"created": "101"}, {"title": "Different"}, {"pid": 70},
                       {"path": r"D:\Elsewhere\firefox.exe"}, {"rect": (0, 10, 800, 610)}):
            self.wins[3] = replace(removed, **change)
            with self.subTest(change=change), self.assertRaises(Refused):
                self.execute(token)
        self.post.assert_not_called()

    def test_launch_invalidation_and_permission_revocation(self):
        token = self.token()
        browser.invalidate_recent()
        with self.assertRaises(Refused):
            self.execute(token)
        token = self.token()
        with self.assertRaises(Refused):
            self.execute(token, guard=lambda: not self.device.idle.called)
        self.post.assert_not_called()

    def test_post_waits_for_actual_destruction_before_next(self):
        pending = set()

        def post(hwnd):
            self.assertFalse(pending)
            pending.add(hwnd)

        def settle(_duration):
            self.wins.pop(pending.pop())

        self.post.side_effect = post
        self.sleep.side_effect = settle
        self.assertEqual(self.execute(self.token()), batch._DONE)
        self.assertEqual(self.sleep.call_count, 3)
        self.assertFalse(self.wins)

    def test_save_prompt_hidden_to_tray_or_post_error_is_not_success(self):
        for result in ("prompt", "tray", "error"):
            with self.subTest(result=result):
                self.post.reset_mock()
                self.post.side_effect = OSError("private failure") if result == "error" else None
                self.exists.side_effect = lambda h: True
                token = self.token()
                if result == "tray":
                    self.post.side_effect = self.wins.pop
                with self.assertRaisesRegex(Refused, batch._INCOMPLETE):
                    self.execute(token)
                self.assertEqual(self.post.call_count, 1)

    def test_partial_cancellation_stops_without_next_post(self):
        token = self.token()
        with self.assertRaisesRegex(Refused, batch._INCOMPLETE):
            self.execute(token, guard=lambda: not self.post.called)
        self.post.assert_called_once_with(1)
        self.assertEqual(set(self.wins), {2, 3})

    def test_remaining_set_changed_during_execution(self):
        def close_first(hwnd):
            self.wins.pop(hwnd)
            self.wins[20] = _win(20)

        self.post.side_effect = close_first
        with self.assertRaisesRegex(Refused, batch._INCOMPLETE):
            self.execute(self.token())
        self.post.assert_called_once_with(1)
        self.assertEqual(set(self.wins), {2, 3, 20})

    def test_reused_handle_or_late_window_invalidates_final_receipt(self):
        def close_and_replace(hwnd):
            self.wins.pop(hwnd)
            if not self.wins:
                self.wins[1] = replace(_win(1), created="new")

        self.post.side_effect = close_and_replace
        with self.assertRaisesRegex(Refused, batch._INCOMPLETE):
            self.execute(self.token())
        self.assertEqual(self.post.call_count, 3)
        self.assertEqual(set(self.wins), {1})


class Win32StyleTests(unittest.TestCase):
    def test_style_and_enabled_popup_filters(self):
        gui = Mock()
        gui.IsWindowVisible.return_value = gui.IsWindowEnabled.return_value = True
        with patch.dict("sys.modules", win32gui=gui):
            for style, ex, owner, popup, ordinary in (
                (0x00CF0000, 0, 0, 1, True), (0x20CF0000, 0, 0, 1, True),
                (0x80CF0000, 0, 0, 1, False), (0x00CF0000, 0x80, 0, 1, False),
                (0x00CF0000, 0, 2, 1, False), (0x00CF0000, 0, 0, 3, False),
            ):
                gui.GetWindowLong.side_effect = lambda _h, i: style if i == -16 else ex
                gui.GetWindow.side_effect = lambda _h, i: owner if i == 4 else popup
                self.assertEqual(batch._ordinary(1), ordinary)


if __name__ == "__main__":
    unittest.main()
