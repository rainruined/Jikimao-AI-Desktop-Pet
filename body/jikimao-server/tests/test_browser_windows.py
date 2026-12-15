"""No desktop access. Every Win32, UIA and video entry point is simulated."""
from contextlib import nullcontext
import ctypes
from dataclasses import replace
from itertools import count
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from jikimao_server.desktop_controls import browser_windows as browser, windows_uia as uia
from jikimao_server.desktop_controls import browser_batch, browser_launch
from jikimao_server.desktop_controls.policy import Refused, Window
from jikimao_server.desktop_controls.win32 import _caption


class EnumerationTests(unittest.TestCase):
    def test_native_filters_with_fabricated_handles_and_processes(self):
        gui, process, api, dwm, device = (Mock() for _ in range(5))
        handles = list(range(1, 10))
        gui.EnumWindows.side_effect = lambda collect, token: [collect(h, token) for h in handles]
        gui.IsWindowVisible.side_effect = lambda h: h != 2
        gui.GetWindow.side_effect = lambda h, _: h == 3
        gui.GetClassName.side_effect = lambda h: "Notepad" if h == 4 else "Chrome_WidgetWin_1"
        gui.GetWindowLong.side_effect = lambda h, _: 0x80 if h == 5 else 0
        gui.IsWindowEnabled.side_effect = lambda h: h != 8
        dwm.DwmGetWindowAttribute.side_effect = lambda hwnd, *_: -1 if hwnd.value == 6 else 0
        process.GetWindowThreadProcessId.side_effect = lambda h: (0, h)
        api.OpenProcess.side_effect = lambda _rights, _inherit, pid: SimpleNamespaceHandle(pid)

        def query(handle, _flags, buf, _length):
            app = {1: "electron", 7: "chrome", 8: "msedge", 9: "firefox"}[handle.value]
            buf.value = f"D:\\Fixture\\{app}.exe"
            return True

        class SimpleNamespaceHandle(int):
            def Close(self):
                pass

        device.kernel.QueryFullProcessImageNameW.side_effect = query
        with patch.dict("sys.modules", win32gui=gui, win32process=process, win32api=api), \
                patch.object(ctypes, "WinDLL", create=True, return_value=dwm):
            self.assertEqual(list(browser._handles(device)), [(7, "chrome", True), (8, "msedge", False)])
        gui.GetWindowText.assert_not_called()


def _window(hwnd, app="chrome", title="Gallery"):
    kind = "MozillaWindowClass" if app == "firefox" else "Chrome_WidgetWin_1"
    return Window(hwnd, hwnd + 20, "70", f"D:\\Fixture\\{app}.exe", title, kind,
                  0, "", (10, 10, 910, 710), (1280, 720), False)


class _Node:
    serial = count(1)

    def __init__(self, kind, parent, name="", *, selected=False):
        self.kind = kind
        self.owner = parent
        self.pid = parent.pid
        self.name = name
        self.runtime_id = (42, next(self.serial))
        self.items = []
        self.selected = selected
        self.password = False
        self.enabled = self.invokable = True
        self.invoke = Mock()
        if isinstance(parent, _Node):
            parent.items.append(self)

    def parent(self):
        return self.owner

    def children(self):
        return self.items

    def find_all(self, kind, limit=512, *, visible=False):
        items = []
        for child in self.items:
            if child.kind == kind and (not visible or not child.offscreen):
                items.append(child)
            items.extend(child.find_all(kind, limit, visible=visible))
        return items

    def select(self):
        for item in self.owner.items:
            item.selected = item is self


class BrowserWindowsTests(unittest.TestCase):
    def setUp(self):
        self.wins = {1: _window(1), 2: _window(2, "msedge", "Music")}
        self.trees = {}
        self.tabs(1, "Gallery", "Study notes")
        self.tabs(2, "Music", "哔哩哔哩 首页")
        self.foreground = 99
        self.device = Mock()
        self.device.pet_foreground.return_value = 99
        self.device._window.side_effect = self.wins.__getitem__
        self.device.current.side_effect = lambda: replace(self.wins[self.foreground], focus=20, focus_kind="Pane")
        self.device.focus_window.side_effect = self.focus_hwnd
        self.mock("_recent", None)
        self.mock("_recent_launch", None)
        self.mock("_generation", 0)
        self.mock("_owner", lambda: (None, 0))
        self.handles = self.mock("_handles", Mock(side_effect=lambda _:
                                 [(hwnd, win.app, True) for hwnd, win in self.wins.items()]))
        self.mock("_foreground", lambda: self.foreground)
        self.minimized = self.mock("_minimized", Mock(return_value=False))
        self.post = self.mock("_post_close", Mock())
        self.tree = self.mock("automation", Mock(side_effect=lambda win, _: nullcontext(self.trees[win.hwnd])))
        for name, mock in (("_exists", Mock(side_effect=lambda h: h in self.wins)),
                           ("_ordinary", Mock(return_value=True))):
            harness = patch.object(browser_batch, name, mock)
            self.addCleanup(harness.stop)
            harness.start()
        video = patch("jikimao_server.desktop_controls.browser_video.open_video", return_value="video")
        self.video = video.start()
        self.addCleanup(video.stop)

    def mock(self, attr, value):
        harness = patch.object(browser, attr, value)
        self.addCleanup(harness.stop)
        return harness.start()

    def focus_hwnd(self, hwnd):
        self.foreground = hwnd
        return True

    def tabs(self, hwnd, *titles):
        root = self.trees[hwnd] = _Node(50032, self.wins[hwnd])
        strip = _Node(50018, _Node(50033, root))
        for i, title in enumerate(titles):
            tab = _Node(50019, strip, title, selected=not i)
            _Node(50000, tab, "Close tab (Ctrl+W)")
        return strip.items

    def run_action(self, action, *, expected="", guard=lambda: True, **args):
        return browser.control(self.device, dict(action=action, **args), guard, expected=expected)

    def test_list_tabs_enumerates_windows_and_redacts_secrets(self):
        secret_title = "API_" + "KEY=" + "supersecret12345"
        self.tabs(1, "Gallery", secret_title)
        out = self.run_action("list_tabs")
        self.assertIn("Gallery", out)
        self.assertIn("哔哩哔哩 首页", out)
        self.assertNotIn("supersecret12345", out)
        self.assertIn("[已脱敏]", out)

    def test_background_and_minimized_filter_the_window_set(self):
        self.foreground = 1
        self.run_action("close_window", scope="background")
        self.post.assert_called_once_with(2)
        self.post.reset_mock()
        with self.assertRaises(Refused):
            self.run_action("close_window", browser="chrome", scope="background")
        self.minimized.side_effect = lambda hwnd: hwnd == 2
        self.run_action("close_window", scope="minimized")
        self.post.assert_called_once_with(2)

    def test_app_class_allowlist_and_protected_targets(self):
        self.wins.update({3: _window(3, "firefox"), 4: _window(4, "brave"), 5: _window(5, "opera"),
                          6: _window(6, "vivaldi"), 7: _window(7, "electron"), 8: _window(8, "other"),
                          9: replace(_window(9), kind="MozillaWindowClass"),
                          10: _window(10, "chrome", "KeePass Vault"),
                          11: replace(_window(11), protected=True)})
        self.assertEqual([w.hwnd for w in browser.windows(self.device)], [1, 2, 3, 4, 5, 6])
        self.assertEqual(browser.resolve_window(self.device, browser="edge").hwnd, 2)
        self.assertEqual(browser.resolve_window(self.device, title="musIC").hwnd, 2)
        with self.assertRaises(Refused):
            browser.resolve_window(self.device, browser="electron")

    def test_background_window_and_tab_close(self):
        self.assertIn("请求关闭", self.run_action("close_window"))
        self.post.assert_called_once_with(1)
        self.foreground = 1
        self.run_action("close_window", browser="edge")
        self.post.assert_called_with(2)
        self.assertEqual(self.foreground, 1)

    def test_only_target_tab_close_button_is_invoked(self):
        first, second = self.tabs(2, "Music", "哔哩哔哩 首页")
        second.items[0].name = "关闭标签页"
        res = self.run_action("close_tab", title="B站")
        self.assertIn("哔哩哔哩", res)
        first.items[0].invoke.assert_not_called()
        second.items[0].invoke.assert_called_once_with()
        self.assertEqual(self.foreground, 99)
        self.post.assert_not_called()

    def test_last_tab_closes_window_cleanly_via_wm_close(self):
        last, = self.tabs(1, "ChatGPT")
        res = self.run_action("close_tab", title="ChatGPT")
        self.assertIn("最后一个标签页", res)
        self.post.assert_called_once_with(1)
        last.items[0].invoke.assert_not_called()

    def test_switch_tab_works_even_when_runtime_id_refreshes_or_focus_denied(self):
        self.device.focus_window.return_value = False
        first, second = self.tabs(2, "Docs", "Music")
        # Simulate runtime_id refresh between _tabs() lookup and re-scan inside switch_tab.
        original_nodes = browser._tab_nodes
        calls = [0]

        def refreshed(root, win):
            calls[0] += 1
            if calls[0] >= 2:
                second.runtime_id = (999, 999)
            return original_nodes(root, win)

        with patch.object(browser, "_tab_nodes", side_effect=refreshed):
            res = self.run_action("switch_tab", browser="edge", index=2)
        self.assertIn("Music", res)
        self.assertTrue(second.selected and not first.selected)

    def test_recent_close_binds_new_tab_and_survives_same_origin_redirect(self):
        url = "https://chatgpt.com/auth/login"
        old, = self.tabs(2, "Music")
        before = {h: (browser._identity(w), {t.tab.runtime for t in browser._tabs(self.device, w, lambda: True)})
                  for h, w in self.wins.items()}
        old.selected = False
        gpt = _Node(50019, old.owner, "ChatGPT", selected=True)
        _Node(50000, gpt, "Close")
        browser.note_url_launch(url, "ChatGPT")
        document = SimpleNamespace(value="https://chatgpt.com/", runtime_id=(901,))
        with patch.object(browser_launch, "_document", return_value=(document, None)):
            win, tab, page = browser_launch._find(self.device, before, browser_launch._url_key(url), lambda: True)
            browser._remember(0, win, tab, page=page)
            res = self.run_action("close_tab", recent=True)
        self.assertIn("ChatGPT", res)
        gpt.items[0].invoke.assert_called_once_with()
        # Reference is consumed after close; a repeat must refuse instead of closing an unrelated tab.
        with self.assertRaises(Refused):
            self.run_action("close_tab", recent=True)
        self.device.combo.assert_not_called()
        self.post.assert_not_called()

    def test_recent_launch_without_a_new_tab_cannot_close_a_same_site_document(self):
        old, = self.tabs(1, "Example - work notes")
        browser.note_url_launch("https://example.org/new", "Example")
        with self.assertRaises(Refused):
            self.run_action("close_tab", recent=True)
        self.post.assert_not_called()
        old.items[0].invoke.assert_not_called()
        self.device.combo.assert_not_called()

    def test_replaced_or_disappearing_tab_never_closes_a_different_document(self):
        scan = browser._tabs
        for replacement in (("Home",), ("Home", "Other"), ("Home", "Notes")):
            with self.subTest(replacement=replacement):
                self.tabs(1, "Home", "Notes")
                after = []

                def replace_after_lookup(*args):
                    found = scan(*args)
                    after.extend(self.tabs(1, *replacement))
                    return found

                with patch.object(browser, "_tabs", side_effect=replace_after_lookup):
                    with self.assertRaises(Refused):
                        self.run_action("close_tab", browser="chrome", index=2)
                self.assertTrue(after)
                for node in after:
                    node.items[0].invoke.assert_not_called()
                self.device.combo.assert_not_called()
                self.post.assert_not_called()

    def test_shortcut_requires_readable_active_tab_after_focus(self):
        with patch.object(browser, "automation", side_effect=Refused(browser._UNAVAILABLE)):
            with self.assertRaises(Refused):
                self.run_action("close_tab", browser="chrome")
        self.device.combo.assert_not_called()
        self.post.assert_not_called()

    def test_shortcut_aborts_on_tab_switch_inside_same_window(self):
        first, second = self.tabs(1, "Home", "Notes")
        second.items[0].name = "Other"
        sent = []

        def before_key(keys, *, before_send):
            first.select()
            before_send()
            sent.append(keys)

        self.device.combo.side_effect = before_key
        with self.assertRaises(Refused):
            self.run_action("close_tab", browser="chrome", index=2)
        self.device.combo.assert_called_once()
        self.assertEqual(sent, [])
        self.post.assert_not_called()

    def test_failed_invocation_does_not_trigger_a_second_close(self):
        first, _ = self.tabs(1, "Notes", "Home")
        first.items[0].invoke.side_effect = OSError("button detached")
        with self.assertRaises((Refused, OSError)):
            self.run_action("close_tab", browser="chrome", index=1)
        first.items[0].invoke.assert_called_once()
        self.device.combo.assert_not_called()
        self.post.assert_not_called()

    def test_recent_close_never_closes_unrelated_active_tab_when_missing(self):
        first, second = self.tabs(1, "Work Docs", "Email")
        # 1) No recent launch at all -> refuse, do NOT close "Work Docs".
        with self.assertRaises(Refused):
            self.run_action("close_tab", recent=True)
        # 2) Recent launch for an unrelated site not present in tabs -> refuse, do NOT close "Work Docs".
        browser.note_url_launch("https://example.org/landing", "Example")
        with self.assertRaises(Refused):
            self.run_action("close_tab", recent=True)
        first.items[0].invoke.assert_not_called()
        second.items[0].invoke.assert_not_called()
        self.device.combo.assert_not_called()
        self.post.assert_not_called()

    def test_close_tab_falls_back_to_ctrl_w_when_uia_button_missing(self):
        _, second = self.tabs(1, "Gallery", "Notes")
        second.items[0].name = "Unrelated button"
        res = self.run_action("close_tab", title="Notes")
        self.assertIn("快捷键", res)
        self.device.combo.assert_called_once()
        self.assertEqual(self.device.combo.call_args.args, ((17, ord("W")),))
        self.assertTrue(callable(self.device.combo.call_args.kwargs.get("before_send")))

    def test_ctrl_w_fallback_aborts_if_focus_fails_or_foreground_drifts(self):
        _, second = self.tabs(1, "Gallery", "Notes")
        second.items[0].name = "Unrelated button"
        # 1) focus_window returns False -> refuse, never press Ctrl+W.
        self.device.focus_window.side_effect = None
        self.device.focus_window.return_value = False
        with self.assertRaises(Refused):
            self.run_action("close_tab", title="Notes")
        self.device.combo.assert_not_called()

        # 2) focus_window returns True but another window stays foreground -> refuse, never press Ctrl+W.
        self.device.focus_window.return_value = True
        self.foreground = 99
        with self.assertRaises(Refused):
            self.run_action("close_tab", title="Notes")
        self.device.combo.assert_not_called()

        # 3) Foreground drifts right before SendInput (checked inside before_send) -> refuse.
        def focus_then_drift(hwnd):
            self.foreground = hwnd
            return True

        def drift_before_send(keys, *, before_send=None):
            self.foreground = 99
            if before_send:
                before_send()

        self.device.focus_window.side_effect = focus_then_drift
        self.device.combo.side_effect = drift_before_send
        with self.assertRaises(Refused):
            self.run_action("close_tab", title="Notes")

        # 4) Unselected tab that fails to select must NOT press Ctrl+W on the active tab.
        self.device.combo.reset_mock(side_effect=True)
        first, second = self.tabs(1, "Gallery", "Notes")
        second.items[0].name = "Unrelated button"
        second.select = Mock()  # does not flip second.selected to True
        with self.assertRaises(Refused):
            self.run_action("close_tab", title="Notes")
        self.device.combo.assert_not_called()

    def test_nonexistent_tab_index_never_sends_ctrl_w(self):
        self.tabs(1, "Gallery", "Notes")
        with self.assertRaises(Refused):
            self.run_action("close_tab", browser="chrome", index=5)
        self.device.combo.assert_not_called()
        self.post.assert_not_called()

        # Even if UIA fails completely, an explicit tab index must refuse instead of blindly pressing Ctrl+W.
        with patch.object(browser, "_tabs", side_effect=Refused(browser._UNAVAILABLE)):
            with self.assertRaises(Refused):
                self.run_action("close_tab", browser="chrome", index=2)
        self.device.combo.assert_not_called()
        self.post.assert_not_called()

        # Without index/title, UIA failure still falls back cleanly to verified Ctrl+W on the active tab.
        with patch.object(browser, "_tabs", side_effect=Refused(browser._UNAVAILABLE)):
            res = self.run_action("close_tab", browser="chrome")
        self.assertIn("快捷键", res)
        self.device.combo.assert_called_once()
        self.assertEqual(self.device.combo.call_args.args, ((17, ord("W")),))

    def test_ambiguous_tabs_list_candidates_instead_of_guessing(self):
        self.tabs(1, "Gallery", "Study notes")
        self.tabs(2, "Music", "Study materials")
        res = self.run_action("close_tab", title="Study")
        self.assertIn("多个", res)
        self.assertIn("Study notes", res)
        self.post.assert_not_called()

    def test_independent_parent_and_tab_index(self):
        first, second = self.tabs(2, "Music", "Radio")
        self.run_action("switch_tab", window_index=2, index=2)
        self.assertEqual(self.foreground, 2)
        self.assertTrue(second.selected and not first.selected)
        self.post.assert_not_called()

    def test_minimized_chromium_can_still_expose_native_tabs_in_raw_view(self):
        self.minimized.return_value = True
        root = self.trees[2]
        root.use_raw_view = Mock()
        self.assertEqual(len(browser._tab_nodes(root, self.wins[2])), 2)
        root.use_raw_view.assert_called_once_with()

    def test_no_document_tab_close(self):
        root = self.trees[1]
        doc = _Node(50030, root)
        doc.children = Mock(side_effect=AssertionError("must not enter page"))
        fake = _Node(50019, _Node(50018, doc), "Overview", selected=True)
        close = _Node(50000, fake, "Close")
        with self.assertRaises(Refused):
            self.run_action("close_tab", title="Overview")
        close.invoke.assert_not_called()
        self.post.assert_not_called()

    def test_edge_caption_exception_strips_product_zwsp_only(self):
        title = "Docs - Microsoft\u200b Edge"
        edge = self.wins[2].path
        self.assertEqual(_caption(edge, title), "Docs - Microsoft Edge")
        self.assertTrue(replace(self.wins[2], title=_caption(edge, title)).allowed())
        self.assertEqual(_caption(self.wins[1].path, title), title)
        self.assertFalse(replace(self.wins[2], title="KeePass - Microsoft Edge").allowed())

    def test_edge_nested_tab_region_and_changing_memory_suffix(self):
        root = self.trees[2]
        root.items.clear()
        region = _Node(50018, _Node(50033, root))
        strip = _Node(50018, _Node(50033, region))
        first = _Node(50019, strip, "Docs - 内存使用量 - 19.7 MB", selected=True)
        button = _Node(50000, first, "关闭标签页")
        _Node(50019, strip, "Notes")
        self.run_action("close_tab", browser="edge", title="Docs")
        button.invoke.assert_called_once_with()
        self.assertFalse(browser._in_strip(first, region.runtime_id, root.runtime_id, first.pid))
        self.post.assert_not_called()

    def test_select_noncurrent_site_then_delegate_video_open(self):
        first, second = self.tabs(2, "Music", "哔哩哔哩 首页")
        result = self.run_action("open_video", site="bilibili", number=3)
        self.assertEqual(result, "video")
        self.assertTrue(second.selected and not first.selected)
        device, win, number = self.video.call_args.args
        self.assertIs(device, self.device)
        self.assertEqual((win.hwnd, number, self.video.call_args.kwargs["site"]), (2, 3, "bilibili"))
        self.post.assert_not_called()

    def test_invalid_request_never_enumerates(self):
        for args in ({"index": -1}, {"browser": "email"}, {"number": 99}):
            with self.assertRaises(Refused):
                self.run_action("close_tab", **args)
        self.handles.assert_not_called()

    def test_session_reads_url_only_for_safe_document_or_link(self):
        session = uia._Session(lambda: True, None, SimpleNamespace(ControlViewWalker=None))
        read = Mock(side_effect=lambda k: "" if k == 30045 else "https://example.invalid")
        raw = SimpleNamespace(CurrentControlType=50004, CurrentIsPassword=False, GetCurrentPropertyValue=read)
        node = uia.Node(session, raw)
        self.assertEqual(node.value, "")
        raw.CurrentControlType, raw.CurrentIsPassword = 50005, True
        self.assertEqual(node.value, "")
        read.assert_not_called()
        raw.CurrentIsPassword = False
        self.assertEqual(node.value, "https://example.invalid")
        self.assertEqual([call.args[0] for call in read.mock_calls], [30045, 30093])
        session.close()
        with self.assertRaises(Refused):
            _ = node.kind


if __name__ == "__main__":
    unittest.main()
