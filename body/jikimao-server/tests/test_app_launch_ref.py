"""Simulated launches only. No filesystem, permission file, COM or desktop access."""
from concurrent.futures import Future, TimeoutError
from contextlib import nullcontext
from dataclasses import replace
import ntpath
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from jikimao_server.desktop_controls import app_launch_ref as app, browser_windows as browser
from jikimao_server.desktop_controls.policy import Refused, Window, validate


_PATH = r"D:\Fixture\SampleEditor.exe"
_ACTION = {"action": "close_tab", "recent": True}


def _win(hwnd=5, pid=144, created="151", path=_PATH):
    return Window(hwnd, pid, created, path, "Fictional document", "SampleEditor", 0, "",
                  (1, 1, 800, 600), (1280, 720), False)


class AppLaunchReferenceTests(unittest.TestCase):
    def setUp(self):
        self.turn = SimpleNamespace(
            session=SimpleNamespace(role="sample-role", browser_owner=object(), number=1),
            client_uid="sample-client", history_uid="sample-history", number=1, active=True, text="Launch",
        )
        self.windows = {3: _win(3, 111, "2", r"D:\Fixture\OtherApp.exe")}
        self.hidden = set()
        self.disabled = set()
        self.device = Mock()
        self.device._window.side_effect = self.windows.__getitem__
        self.device.close.side_effect = self.close
        self.stub(browser, "_generation", 10)
        self.stub(browser, "_recent", None)
        self.stub(browser, "_owner", lambda: (self.turn.session.browser_owner, self.turn.number))
        self.stub(browser, "_handles", Mock(side_effect=AssertionError("never fall back to browser")))
        self.stub(app, "_reference", None)
        self.stub(app, "_turn", lambda: self.turn)
        self.enabled = self.stub(app, "_enabled", Mock(return_value=True))
        self.submit = self.stub(app, "_submit", Mock(side_effect=self.submit_now))
        self.stub(app, "_device", lambda: nullcontext(self.device))
        self.filetime = self.stub(app, "_filetime", Mock(return_value=100))
        self.stub(app, "_process", self.process)
        self.stub(app.browser_launch, "_top_level_handles", lambda: set(self.windows) | self.hidden)
        self.normal = self.stub(app.browser_batch, "_ordinary", Mock(return_value=True))
        self.stub(app.browser_batch, "_exists", lambda hwnd: hwnd in self.windows)
        self.stub(app.window_targets, "application_handles", self.handles)
        self.stub(app.time, "sleep", Mock())
        self.clock = self.stub(app.time, "monotonic", Mock(return_value=1.0))

    def stub(self, subject, key, value):
        harness = patch.object(subject, key, value)
        self.addCleanup(harness.stop)
        return harness.start()

    @staticmethod
    def submit_now(func, *args):
        future = Future()
        future.set_result(func(*args))
        return future

    def process(self, device, hwnd):
        self.assertIs(device, self.device)
        win = self.windows[hwnd]
        return win.pid, win.created, browser._digest(ntpath.normcase(win.path))

    def handles(self, device):
        self.assertIs(device, self.device)
        return [(h, win.app, h not in self.disabled) for h, win in self.windows.items()]

    def close(self, win, *, force, guard):
        self.assertFalse(force)
        guard()
        self.assertEqual(win, self.windows.pop(win.hwnd))

    def following_turn(self):
        self.turn.number = self.turn.session.number = 2
        self.turn.text = "那关掉吧"

    def bind(self, *, pid=144):
        ticket = app.prepare(_PATH, 10)
        self.assertIsNotNone(ticket)
        self.filetime.return_value = 200
        self.windows[5] = _win()
        app.observe(ticket, pid)
        self.following_turn()
        self.assertTrue(app.matches(_ACTION))
        return ticket

    def token(self):
        return app.target_token(self.device, _ACTION, lambda: True)

    def execute(self, token, guard=lambda: True):
        return app.perform(self.device, _ACTION, guard, token)

    def test_real_dispatch_binds_only_the_new_window_and_consumes_reference(self):
        ticket = self.bind()
        for text in ("sample-client", "sample-role", "sample-history", "SampleEditor", "Fictional document"):
            self.assertNotIn(text, repr((ticket, app._reference)))
        token = browser.target_token(self.device, _ACTION, lambda: None)
        self.assertRegex(token, r"^[0-9a-f]{64}$")
        self.device.close.assert_not_called()
        self.assertEqual(browser.control(self.device, _ACTION, lambda: True, token), app._DONE)
        self.assertEqual(set(self.windows), {3})
        self.assertEqual(browser._generation, 10)
        self.assertFalse(app.matches(_ACTION))
        with self.assertRaises(Refused):
            self.execute(token)
        self.device.close.assert_called_once()
        self.assertTrue(all(c.args == (5,) for c in self.device._window.call_args_list))
        self.device.user.SetForegroundWindow.assert_not_called()
        self.device.current.assert_not_called()
        self.device.combo.assert_not_called()

    def test_no_pid_still_requires_a_new_process_in_launch_interval(self):
        self.bind(pid=None)
        self.assertEqual(self.execute(self.token()), app._DONE)

    def test_only_objectless_followups_in_supported_languages(self):
        self.bind()
        normalized = validate("browser_control", _ACTION)
        for text in ("那关掉吧", "关掉它", "じゃあ、閉めて。", "閉じて", "Then close it.", "그럼 닫아 줘"):
            self.turn.text = text
            with self.subTest(text=text):
                self.assertTrue(app.matches(normalized))
        for text in ("关闭刚才的网页", "关掉刚才打开的那一页", "关闭浏览器", "关闭窗口", "关闭所有窗口",
                     "关掉音乐", "不要关掉", "关掉吗？", "じゃあタブを閉めて", "さっきのページを閉じて",
                     "Close that tab", "Close that page", "Close the window", "브라우저 닫아 줘", ""):
            self.turn.text = text
            with self.subTest(text=text):
                self.assertFalse(app.matches(normalized))
                with self.assertRaises(Refused):
                    self.token()
        self.device.close.assert_not_called()

    def test_other_arguments_are_not_a_generic_followup(self):
        self.bind()
        for key, value in (("browser", "chrome"), ("index", 1), ("title", "A"), ("window_index", 1),
                           ("recent", 1), ("recent", False), ("scope", "background"), ("action", "close_window"),
                           ("force", False), ("index", False), ("site", "youtube"), ("number", 1)):
            with self.subTest(key=key, value=value):
                self.assertFalse(app.matches({**_ACTION, key: value}))
        self.assertFalse(app.matches({"action": "close_tab"}))

    def test_browser_tuple_and_unsafe_launch_are_never_tracked(self):
        for target in (None, (_PATH, "-game"), "example.exe", r"\\host\app.exe", r"D:\Fixture\chrome.exe",
                       r"D:\Fixture\msedge.exe", r"D:\Fixture\firefox.exe", r"D:\Fixture\regedit.exe",
                       r"D:\Fixture\Jikimao.exe", r"D:\Fixture\chrome_proxy.exe"):
            with self.subTest(target=target):
                self.assertIsNone(app.prepare(target, 10))
        self.submit.assert_not_called()

    def test_existing_instance_or_hidden_handle_reuse_is_rejected(self):
        self.windows[4] = _win(4, 222, "1")
        self.assertIsNone(app.prepare(_PATH, 10))
        del self.windows[4]
        self.hidden.add(5)
        ticket = app.prepare(_PATH, 10)
        self.filetime.return_value = 200
        self.windows[5] = _win()
        app.observe(ticket, 144)
        self.assertIsNone(app._reference)
        self.device._window.assert_not_called()

    def test_wrong_path_pid_or_creation_time_rejected_before_reading_caption(self):
        ticket = app.prepare(_PATH, 10)
        self.filetime.return_value = 200
        for win in (_win(path=r"D:\Elsewhere\SampleEditor.exe"), _win(pid=999),
                    _win(created="99"), _win(created="201")):
            self.windows[5] = win
            app.observe(ticket, 144)
            self.assertIsNone(app._reference)
        self.device._window.assert_not_called()

    def test_ambiguous_or_replaced_startup_window_cannot_bind(self):
        ticket = app.prepare(_PATH, 10)
        self.filetime.return_value = 200
        self.windows.update({5: _win(), 6: _win(6)})
        app.observe(ticket, 144)
        self.assertIsNone(app._reference)
        self.windows.pop(6)

        def replace_splash(delay):
            if delay == .2:
                self.windows.pop(5)
                self.windows[6] = _win(6)

        app.time.sleep.side_effect = replace_splash
        app.observe(ticket, 144)
        self.assertIsNone(app._reference)

    def test_same_client_role_history_and_immediately_next_turn_only(self):
        self.bind()
        for obj, field, value in ((self.turn, "active", False), (self.turn, "client_uid", "another"),
                                  (self.turn, "history_uid", "different"), (self.turn.session, "role", "new-role"),
                                  (self.turn.session, "browser_owner", object()), (self.turn.session, "number", 4)):
            with self.subTest(field=field), patch.object(obj, field, value):
                self.assertFalse(app.matches(_ACTION))
                with self.assertRaises(Refused):
                    self.token()
        self.turn.number = self.turn.session.number = 3
        self.assertFalse(app.matches(_ACTION))

    def test_expiry_permission_and_generation_invalidate(self):
        self.bind()
        token = self.token()
        self.clock.return_value = 61
        with self.assertRaises(Refused):
            self.execute(token)
        self.clock.return_value = 2
        self.enabled.return_value = False
        with self.assertRaises(Refused):
            self.execute(token)
        self.enabled.return_value = True
        browser.invalidate_recent()
        with self.assertRaises(Refused):
            self.execute(token)
        self.device.close.assert_not_called()

    def test_browser_action_has_priority_and_late_worker_cannot_replace_it(self):
        ticket = self.bind()
        browser._remember(10)
        self.assertFalse(app.matches(_ACTION))
        with patch.object(app, "_reference", None):
            app.observe(ticket, 144)
            self.assertIsNone(app._reference)

    def test_cancel_before_send_and_changed_caption_abort(self):
        self.bind()
        token = self.token()
        with self.assertRaises(Refused):
            self.execute(token, guard=lambda: not self.device.idle.called)
        self.windows[5] = replace(self.windows[5], title="Changed document")
        with self.assertRaises(Refused):
            self.execute(token)
        self.device.close.assert_not_called()

    def test_replacement_does_not_authorize_reading_the_new_caption(self):
        self.bind()
        self.device._window.reset_mock()
        self.windows[5] = _win(created="999")
        with self.assertRaises(Refused):
            self.token()
        self.device._window.assert_not_called()

    def test_sensitive_popup_disabled_and_duplicate_targets_block_execution(self):
        self.bind()
        token = self.token()
        for change in ({"title": "Sign in"}, {"protected": True}, {"kind": "#32770"}):
            self.windows[5] = replace(_win(), **change)
            with self.assertRaises(Refused):
                self.execute(token)
        self.windows[5] = _win()
        self.normal.return_value = False
        with self.assertRaises(Refused):
            self.execute(token)
        self.normal.return_value = True
        self.disabled.add(5)
        with self.assertRaises(Refused):
            self.execute(token)
        self.disabled.clear()
        self.windows[6] = _win(6)
        with self.assertRaises(Refused):
            self.execute(token)
        self.device.close.assert_not_called()

    def test_tray_or_save_prompt_is_not_success_and_never_retried(self):
        self.bind()
        token = self.token()
        self.device.close.side_effect = None
        with self.assertRaisesRegex(Refused, app._UNCERTAIN):
            self.execute(token)
        with self.assertRaises(Refused):
            self.execute(token)
        self.device.close.assert_called_once()
        self.device.combo.assert_not_called()

    def test_missing_permission_or_observer_timeout_never_blocks_launch(self):
        self.enabled.return_value = False
        self.assertIsNone(app.prepare(_PATH, 10))
        self.submit.assert_not_called()
        self.enabled.return_value = True
        future = Mock()
        future.result.side_effect = TimeoutError
        self.submit.side_effect = lambda *_: future
        self.assertIsNone(app.prepare(_PATH, 10))
        future.cancel.assert_called_once_with()
        app.observe(None)


class RecentAppInvokeFlowTests(unittest.IsolatedAsyncioTestCase):
    async def test_companion_tools_invoke_binds_token_for_recent_app_close(self):
        from jikimao_server import companion_desktop as desktop, companion_tools as tools, tool_policy as tpolicy

        windows = {3: _win(3, 111, "2", r"D:\Fixture\OtherApp.exe")}
        device = Mock()
        device._window.side_effect = windows.__getitem__

        def do_close(win, *, force, guard):
            self.assertFalse(force)
            guard()
            windows.pop(win.hwnd)

        device.close.side_effect = do_close
        client = SimpleNamespace()
        ctx = SimpleNamespace(mcp_client=client, history_uid="h1", agent_engine=None)

        def submit_now(func, *args):
            fut = Future()
            fut.set_result(func(*args))
            return fut

        def process_info(dev, hwnd):
            win = windows[hwnd]
            return win.pid, win.created, browser._digest(ntpath.normcase(win.path))

        def handles_info(dev):
            return [(h, w.app, True) for h, w in windows.items()]

        filetime = Mock(return_value=100)
        with patch.object(tpolicy, "permissions", return_value=tpolicy.Permissions(windows=True)), \
                patch.object(desktop, "_device", side_effect=lambda: nullcontext(device)), \
                patch.object(app, "_device", side_effect=lambda: nullcontext(device)), \
                patch.object(app, "_reference", None), \
                patch.object(app, "_submit", side_effect=submit_now), \
                patch.object(app, "_filetime", filetime), \
                patch.object(app, "_process", side_effect=process_info), \
                patch.object(app.browser_launch, "_top_level_handles", side_effect=lambda: set(windows)), \
                patch.object(app.browser_batch, "_ordinary", return_value=True), \
                patch.object(app.browser_batch, "_exists", side_effect=lambda h: h in windows), \
                patch.object(app.window_targets, "application_handles", side_effect=handles_info), \
                patch.object(app.time, "sleep"), \
                patch.object(browser, "_generation", 10), \
                patch.object(browser, "_recent", None):
            with tools.owner_turn(ctx, "帮我打开 SampleEditor", True, client_uid="c1"):
                ticket = app.prepare(_PATH, 10)
                self.assertIsNotNone(ticket)
                filetime.return_value = 200
                windows[5] = _win()
                app.observe(ticket, 144)
            with tools.owner_turn(ctx, "那关掉吧", True, client_uid="c1"):
                res = await tools.invoke(client, "browser_control", {"action": "close_tab", "recent": True})
        self.assertEqual(res["content_items"][0]["type"], "text")
        self.assertEqual(res["content_items"][0]["text"], app._DONE)
        self.assertEqual(set(windows), {3})
        device.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()
