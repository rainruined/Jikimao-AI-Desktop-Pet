"""No desktop access. Every Win32, UIA and video entry point is simulated."""
from contextlib import nullcontext
import ctypes
from dataclasses import replace
from itertools import count
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from jikimao_server.desktop_controls import browser_windows as browser, windows_uia as uia
from jikimao_server.desktop_controls import browser_batch, browser_launch as launch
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
        self.foreground = 99  # verified desktop companion
        self.device = Mock()
        self.device.pet_foreground.return_value = 99
        self.device._window.side_effect = self.wins.__getitem__
        self.device.current.side_effect = lambda: replace(self.wins[self.foreground], focus=20, focus_kind="Pane")
        self.device.user.SetForegroundWindow.side_effect = self.focus
        self.mock("_recent", None)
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

    def focus(self, hwnd):
        self.foreground = hwnd.value
        return True

    def tabs(self, hwnd, *titles):
        root = self.trees[hwnd] = _Node(50032, self.wins[hwnd])
        strip = _Node(50018, _Node(50033, root))
        for i, title in enumerate(titles):
            tab = _Node(50019, strip, title, selected=not i)
            _Node(50000, tab, "Close tab (Ctrl+W)")
        return strip.items

    def document(self, hwnd, url="https://chatgpt.com/", *, parent=None):
        doc = _Node(50030, parent or self.trees[hwnd])
        doc.value = url
        doc.rect = (15, 130, 900, 680)
        doc.offscreen = False
        doc.pid += 100
        return doc

    @staticmethod
    def remove(tab):
        tab.owner.items.remove(tab)
        if tab.selected:
            tab.owner.items[0].selected = True

    def run_action(self, action, *, expected="", guard=lambda: None, **args):
        return browser.control(self.device, dict(action=action, **args), guard, expected=expected)

    def test_background_and_minimized_filter_the_window_set(self):
        from jikimao_server.desktop_controls.browser_intent import browser_command
        self.foreground = 1
        command = browser_command("关闭后台的浏览器")
        self.run_action(**command.args)
        self.post.assert_called_once_with(2)
        self.post.reset_mock()
        with self.assertRaises(Refused):
            self.run_action(**browser_command("把后台的 Chrome 关掉").args)
        self.foreground = 99
        with self.assertRaises(Refused):
            self.run_action(**command.args)
        self.post.assert_not_called()
        self.minimized.side_effect = lambda hwnd: hwnd == 2
        self.run_action(**browser_command("关闭最小化的浏览器").args)
        self.post.assert_called_once_with(2)

    def test_app_class_allowlist_and_sensitive_targets(self):
        self.wins.update({3: _window(3, "firefox"), 4: _window(4, "brave"), 5: _window(5, "opera"),
                          6: _window(6, "vivaldi"), 7: _window(7, "electron"), 8: _window(8, "other"),
                          9: replace(_window(9), kind="MozillaWindowClass"), 10: _window(10, "chrome", "Sign in"),
                          11: replace(_window(11), protected=True)})
        self.assertEqual([w.hwnd for w in browser.windows(self.device)], [1, 2, 3, 4, 5, 6])
        self.assertEqual(browser.resolve_window(self.device, browser="edge").hwnd, 2)
        self.assertEqual(browser.resolve_window(self.device, title="musIC").hwnd, 2)
        with self.assertRaises(Refused):
            browser.resolve_window(self.device, browser="electron")

    def test_disabled_or_protected_current_does_not_fall_through(self):
        self.wins[1] = replace(self.wins[1], title="Passwords")
        for args in ({}, {"index": 1}):
            with self.assertRaises(Refused):
                self.run_action("close_window", **args)
        self.post.assert_not_called()
        self.run_action("close_window", index=2)
        self.post.assert_called_once_with(2)

    def test_companion_on_top_and_explicit_background_close(self):
        self.assertIn("请求关闭", self.run_action("close_window"))
        self.post.assert_called_once_with(1)
        self.foreground = 1
        self.run_action("close_window", browser="edge")
        self.post.assert_called_with(2)
        self.assertEqual(self.foreground, 1)
        self.tree.assert_not_called()
        self.device.user.SetForegroundWindow.assert_not_called()

    def test_unnamed_foreground_ambiguity(self):
        self.foreground = 55  # unrelated application
        with self.assertRaises(Refused):
            self.run_action("close_window")
        del self.wins[2]
        with self.assertRaises(Refused):
            self.run_action("close_tab")
        self.run_action("close_window")
        self.post.assert_called_once_with(1)

    def test_recent_no_fallback_after_target_disappears(self):
        self.run_action("switch_window", index=2)
        self.foreground = 99
        self.run_action("close_window", recent=True)
        self.post.assert_called_once_with(2)
        del self.wins[2]
        with self.assertRaises(Refused):
            self.run_action("close_window", recent=True)
        self.post.assert_called_once_with(2)

    def test_recent_without_reference_never_guesses_between_background_windows(self):
        for foreground in (55, 99):  # unrelated app or the pet
            self.foreground = foreground
            for action in ("close_window", "close_tab"):
                with self.subTest(action=action, foreground=foreground), self.assertRaises(Refused):
                    self.run_action(action, recent=True)
        self.tree.assert_not_called()
        self.post.assert_not_called()
        self.foreground = 1
        self.run_action("close_window", recent=True)
        self.post.assert_called_once_with(1)

    def test_recent_without_reference_requires_current_browser_even_when_only_one(self):
        del self.wins[2]
        self.foreground = 55
        for action in ("close_window", "close_tab"):
            with self.assertRaises(Refused):
                self.run_action(action, recent=True)
        self.post.assert_not_called()
        self.foreground = 99
        first, _ = self.tabs(1, "Gallery", "Notes")
        with self.assertRaises(Refused):
            self.run_action("close_tab", recent=True)
        first.items[0].invoke.assert_not_called()

    def test_recent_tab_uses_opaque_key_and_refuses_replacement(self):
        self.run_action("switch_tab", title="Study")
        self.assertNotIn("Study", repr(browser._recent))
        self.tabs(1, "Gallery", "Study notes")
        with self.assertRaises(Refused):
            self.run_action("close_tab", recent=True)
        self.post.assert_not_called()

    def test_recent_rejects_stale_caption_timeout_and_repeated_close(self):
        self.run_action("switch_window", index=2)
        old = self.wins[2]
        self.wins[2] = replace(old, title="New page")
        with self.assertRaises(Refused):
            self.run_action("close_window", recent=True)
        self.wins[2] = old
        with patch.object(browser.time, "monotonic", return_value=browser._recent.expires + 1):
            with self.assertRaises(Refused):
                self.run_action("close_window", recent=True)
        self.post.assert_not_called()
        self.run_action("close_window", recent=True)
        with self.assertRaises(Refused):
            self.run_action("close_window", recent=True)
        self.post.assert_called_once_with(2)

    def test_launch_or_session_change_invalidates_target_and_confirmation(self):
        self.run_action("switch_window", index=2)
        args = {"action": "close_window", "recent": True}
        token = browser.target_token(self.device, args, lambda: True)
        browser.invalidate_recent()
        self.assertIsNone(browser._recent)
        self.wins[1] = self.wins.pop(1)  # window 2 now leads Z order
        with self.assertRaises(Refused):
            self.run_action("close_window", expected=token, recent=True)
        self.post.assert_not_called()
        self.run_action("close_window", recent=True)
        self.post.assert_called_once_with(2)

    def test_confirmation_binds_action_window_and_tab_identity(self):
        args = {"action": "close_tab", "index": 2}
        token = browser.target_token(self.device, args, lambda: True)
        self.assertRegex(token, "^[0-9a-f]{64}$")
        self.device.user.SetForegroundWindow.assert_not_called()
        self.post.assert_not_called()
        with self.assertRaises(Refused):
            self.run_action("close_window", expected=token)
        replacement = self.tabs(1, "Gallery", "Study notes")
        with self.assertRaises(Refused):
            self.run_action("close_tab", expected=token, index=2)
        replacement[1].items[0].invoke.assert_not_called()
        window_token = browser.target_token(self.device, {"action": "close_window"}, lambda: None)
        self.wins[1] = replace(self.wins[1], created="71")
        with self.assertRaises(Refused):
            self.run_action("close_window", expected=window_token)
        self.post.assert_not_called()

    def test_ambiguous_window_and_tab_titles(self):
        self.wins[2] = replace(self.wins[2], title="Gallery - Music")
        self.tabs(2, "Music", "Study materials")
        for action, title in (("close_window", "Galle"), ("close_tab", "Study")):
            with self.assertRaisesRegex(Refused, "多个"):
                self.run_action(action, title=title)
        self.post.assert_not_called()
        self.run_action("switch_tab", window_title="Music", title="Study")
        self.assertEqual(self.foreground, 2)

    def test_only_target_tab_close_button_is_invoked(self):
        first, second = self.tabs(2, "Music", "哔哩哔哩 首页")
        second.items[0].name = "关闭标签页"
        second.items[0].invoke.side_effect = lambda: self.remove(second)
        self.assertEqual(self.run_action("close_tab", title="B站"), "已关闭指定网页。")
        first.items[0].invoke.assert_not_called()
        second.items[0].invoke.assert_called_once_with()
        self.assertEqual(self.foreground, 99)
        self.post.assert_not_called()

    def test_independent_parent_and_tab_index(self):
        first, second = self.tabs(2, "Music", "Radio")
        self.run_action("switch_tab", window_index=2, index=2)
        self.assertEqual(self.foreground, 2)
        self.assertTrue(second.selected and not first.selected)
        self.post.assert_not_called()

    def test_restore_only_the_requested_window(self):
        self.minimized.side_effect = [True, False, False]
        self.run_action("switch_window", index=2)
        hwnd, command = self.device.user.ShowWindowAsync.call_args.args
        self.assertEqual((hwnd.value, command, self.foreground), (2, 9, 2))
        self.device.combo.assert_not_called()

    def test_denied_foreground_can_select_one_bound_browser_tab_only(self):
        self.device.user.SetForegroundWindow.side_effect = lambda _: False
        first, second = self.tabs(2, "Docs", "Music")
        self.assertIn("后台", self.run_action("switch_tab", browser="edge", index=2))
        self.assertEqual(self.foreground, 99)
        self.assertTrue(second.selected and not first.selected)
        self.run_action("close_tab", recent=True)
        second.items[0].invoke.assert_called_once_with()
        self.device.combo.assert_not_called()
        with self.assertRaises(Refused):
            self.run_action("switch_window", browser="edge")

    def test_minimized_chromium_can_still_expose_native_tabs_in_raw_view(self):
        self.minimized.return_value = True
        root = self.trees[2]
        root.use_raw_view = Mock()
        self.assertEqual(len(browser._tab_nodes(root, self.wins[2])), 2)
        root.use_raw_view.assert_called_once_with()
        self.device.user.ShowWindowAsync.assert_not_called()

    def test_reordered_or_disappearing_tabs_abort_before_close(self):
        for change in ("reorder", "pop"):
            with self.subTest(change=change):
                tabs = self.tabs(1, "Gallery", "Notes", "Weather")
                target = tabs[1]
                args = {"action": "close_tab", "index": 2}
                token = browser.target_token(self.device, args, lambda: True)
                if change == "reorder":
                    tabs[1], tabs[2] = tabs[2], tabs[1]
                else:
                    tabs.pop(1)
                with self.assertRaises(Refused):
                    self.run_action("close_tab", index=2, expected=token)
                target.items[0].invoke.assert_not_called()
        self.post.assert_not_called()

    def test_no_document_tab_or_floating_window_close(self):
        root = self.trees[1]
        doc = _Node(50030, root)
        doc.children = Mock(side_effect=AssertionError("must not enter page"))
        fake = _Node(50019, _Node(50018, doc), "Overview", selected=True)
        close = _Node(50000, fake, "Close")
        with self.assertRaises(Refused):
            self.run_action("close_tab", title="Overview")
        close.invoke.assert_not_called()
        self.post.assert_not_called()

    def test_last_tab_has_no_close_fallback(self):
        last, = self.tabs(1, "Gallery")
        self.document(1)
        for args in ({}, {"index": 1}, {"browser": "chrome"}, {"window_title": "Gallery"}):
            with self.assertRaisesRegex(Refused, "最后"):
                self.run_action("close_tab", **args)
        last.items[0].invoke.assert_not_called()
        self.post.assert_not_called()

    def test_named_single_edge_page_uses_exact_top_level_host_and_confirms_destruction(self):
        for title, url in (("ChatGPT", "https://chatgpt.com/"), ("GPT", "https://www.chatgpt.com/c/demo"),
                           ("gpt", "https://chat.openai.com:443/"), ("Chat GPT", "https://CHATGPT.com/")):
            with self.subTest(url=url):
                self.wins[2] = _window(2, "msedge", _caption(
                    r"D:\Fixture\msedge.exe", "ChatGPT - Microsoft\u200b Edge"))
                tab, = self.tabs(2, "ChatGPT - 内存使用量 - 12 MB")
                doc = self.document(2, url)
                self.document(2, "https://iframe.example/", parent=doc)
                self.post.reset_mock()
                self.post.side_effect = self.wins.pop
                args = {"action": "close_tab", "title": title}
                token = browser.target_token(self.device, args, lambda: True)
                self.assertRegex(token, "^[0-9a-f]{64}$")
                self.post.assert_not_called()
                self.assertEqual(self.run_action(**args, expected=token), "已关闭指定网页。")
                self.post.assert_called_once_with(2)
                tab.items[0].invoke.assert_not_called()
                self.assertIn(1, self.wins)
                self.device.combo.assert_not_called()
                self.device.user.SetForegroundWindow.assert_not_called()

    def test_spoofed_or_unverifiable_chatgpt_site_is_not_closed(self):
        tab, = self.tabs(2, "ChatGPT")
        doc = self.document(2)
        self.document(2, parent=doc)  # an iframe is never the authority
        for url in ("", "file:///chatgpt.com", "http://chatgpt.com/", "https://a.chatgpt.com",
                    "https://chatgpt.com.invalid", "https://invalid.example/?host=chatgpt.com",
                    "https://example.invalid@chatgpt.com/", "https://chatgpt.com@example.invalid/",
                    "https://chatgpt.com:0/", "https://chatgpt.com:444/", "https://chatgpt.com./",
                    "https://chatgpt.com\\@evil.example", "https://chatgpt.com\n/"):
            doc.value = url
            with self.subTest(url=url), self.assertRaisesRegex(Refused, launch._ADDRESS):
                self.run_action("close_tab", title="GPT")
        doc.value = "https://chatgpt.com/"
        self.document(2, "https://second.example/")
        with self.assertRaisesRegex(Refused, launch._ADDRESS):
            self.run_action("close_tab", title="ChatGPT")
        self.post.assert_not_called()
        tab.items[0].invoke.assert_not_called()

    def test_unique_conversation_subject_uses_verified_chatgpt_document_only(self):
        del self.wins[1]
        self.tabs(2, "Weekend plans")
        doc = self.document(2, "https://example.org/chatgpt.com")
        args = {"action": "close_tab", "title": "ChatGPT"}
        with self.assertRaisesRegex(Refused, launch._ADDRESS):
            browser.target_token(self.device, args, lambda: True)
        doc.value = "https://chatgpt.com/c/123"
        token = browser.target_token(self.device, args, lambda: True)
        doc.value = "https://chatgpt.com/c/456"
        with self.assertRaisesRegex(Refused, browser._CHANGED):
            self.run_action(**args, expected=token)
        self.post.assert_not_called()
        self.post.side_effect = self.wins.pop
        result = self.run_action(**args, expected=browser.target_token(self.device, args, lambda: True))
        self.assertEqual(result, "已关闭指定网页。")
        self.post.assert_called_once_with(2)

    def test_address_fallback_never_scans_other_windows_or_non_chatgpt_targets(self):
        self.tabs(2, "Weekend plans")
        self.document(2)
        with patch.object(launch, "_document", side_effect=AssertionError("unrelated document")) as lookup:
            with self.assertRaisesRegex(Refused, browser._NO_TAB):
                self.run_action("close_tab", title="ChatGPT")
            self.wins[1] = replace(self.wins[1], protected=True)
            with self.assertRaisesRegex(Refused, browser._NO_TAB):
                self.run_action("close_tab", title="ChatGPT")
            del self.wins[1]
            with self.assertRaisesRegex(Refused, browser._NO_TAB):
                self.run_action("close_tab", title="YouTube")
            self.tabs(2, "Weekend plans", "News")
            with self.assertRaisesRegex(Refused, browser._NO_TAB):
                self.run_action("close_tab", title="GPT")
            lookup.assert_not_called()
        self.post.assert_not_called()

    def test_multiple_matches_never_prefer_an_exact_caption_over_another_match(self):
        for query, caption in (("ChatGPT", "ChatGPT - conversation"), ("Study", "Study notes")):
            self.tabs(1, query)
            self.tabs(2, caption)
            with self.subTest(query=query), self.assertRaisesRegex(Refused, browser._MULTI_TAB):
                self.run_action("close_tab", title=query)
        self.post.assert_not_called()

    def test_gpt_inactive_tab_cannot_borrow_selected_documents_url(self):
        first, gpt = self.tabs(2, "Music", "ChatGPT")
        self.document(2)
        with self.assertRaisesRegex(Refused, launch._ADDRESS):
            self.run_action("close_tab", title="GPT")
        self.assertTrue(first.selected)
        gpt.items[0].invoke.assert_not_called()
        self.post.assert_not_called()

    def test_named_multi_tab_close_preserves_sibling_and_verifies_removal(self):
        tab, other = self.tabs(2, "ChatGPT", "Music")
        self.document(2)
        tab.items[0].invoke.side_effect = lambda: self.remove(tab)
        self.assertEqual(self.run_action("close_tab", title="ChatGPT"), "已关闭指定网页。")
        tab.items[0].invoke.assert_called_once_with()
        self.assertEqual(other.owner.items, [other])
        self.post.assert_not_called()

    def test_named_last_tab_cannot_escalate_from_multi_tab_confirmation(self):
        first, sibling = self.tabs(2, "ChatGPT", "Music")
        self.document(2)
        args = {"action": "close_tab", "title": "ChatGPT"}
        token = browser.target_token(self.device, args, lambda: True)
        self.remove(sibling)
        with self.assertRaisesRegex(Refused, browser._CHANGED):
            self.run_action(**args, expected=token)
        first.items[0].invoke.assert_not_called()
        self.post.assert_not_called()

    def test_named_last_tab_rechecks_control_count_identity_url_and_document(self):
        for change in ("url", "document", "strip", "tab", "caption", "extra", "popup", "process"):
            with self.subTest(change=change):
                self.wins[2] = _window(2, "msedge", "ChatGPT")
                tab, = self.tabs(2, "ChatGPT")
                doc = self.document(2)
                browser_batch._ordinary.return_value = True

                def mutate():
                    if change == "url":
                        doc.value = "https://chatgpt.com/other"
                    elif change == "document":
                        doc.runtime_id = (400,)
                    elif change == "strip":
                        tab.owner.runtime_id = (401,)
                    elif change == "tab":
                        tab.runtime_id = (402,)
                    elif change == "caption":
                        tab.name = ""
                    elif change == "extra":
                        _Node(50019, tab.owner, "Other")
                    elif change == "popup":
                        browser_batch._ordinary.return_value = False
                    elif change == "process":
                        self.wins[2] = replace(self.wins[2], created="another")

                self.device.idle.side_effect = mutate
                with self.assertRaises(Refused):
                    self.run_action("close_tab", title="GPT")
                tab.items[0].invoke.assert_not_called()
        self.post.assert_not_called()

    def test_named_site_or_title_requires_http_document_before_window_close(self):
        self.tabs(2, "Reading list")
        doc = self.document(2, "edge://settings")
        with self.assertRaisesRegex(Refused, launch._ADDRESS):
            self.run_action("close_tab", title="Reading list")
        doc.value = "https://example.org/study"
        self.post.side_effect = self.wins.pop
        self.assertEqual(self.run_action("close_tab", title="Reading list"), "已关闭指定网页。")
        self.post.assert_called_once_with(2)

    def test_named_window_or_tab_that_remains_is_not_success(self):
        for titles in (("ChatGPT",), ("ChatGPT", "Notes")):
            self.tabs(2, *titles)
            self.document(2)
            with patch.object(launch.time, "sleep"), self.assertRaisesRegex(Refused, launch._UNCERTAIN):
                self.run_action("close_tab", title="GPT")
        self.post.assert_called_once_with(2)

    def test_edge_caption_exception_is_product_suffix_only(self):
        title = "Docs - Microsoft\u200b Edge"
        edge = self.wins[2].path
        self.assertTrue(replace(self.wins[2], title=_caption(edge, title)).allowed())
        for path, unsafe in ((self.wins[1].path, title), (edge, title + " page"),
                             (edge, "Do\u200bcs - Microsoft\u200b Edge"),
                             (edge, "Sign in - Microsoft\u200b Edge")):
            self.assertFalse(replace(self.wins[2], title=_caption(path, unsafe)).allowed())

    def test_edge_nested_tab_region_and_changing_memory_suffix(self):
        root = self.trees[2]
        root.items.clear()
        region = _Node(50018, _Node(50033, root))
        strip = _Node(50018, _Node(50033, region))
        first = _Node(50019, strip, "Docs - 内存使用量 - 19.7 MB", selected=True)
        button = _Node(50000, first, "关闭标签页")
        _Node(50019, strip, "Notes")
        button.invoke.side_effect = lambda: self.remove(first)
        self.device.idle.side_effect = lambda: setattr(first, "name", "Docs - 内存使用量 - 22 MB")
        self.run_action("close_tab", browser="edge", title="Docs")
        button.invoke.assert_called_once_with()
        self.assertFalse(browser._in_strip(first, region.runtime_id, root.runtime_id, first.pid))
        self.post.assert_not_called()

    def launch_fixture(self, *, new_window=False):
        del self.wins[1]
        initial, = self.tabs(2, "Old")
        doc = SimpleNamespace(runtime_id=(8, 9), value="https://example.org/")
        document = patch.object(launch, "_document", return_value=(doc, ()))
        document.start()
        self.addCleanup(document.stop)
        with patch.object(launch, "_top_level_handles", return_value={2, 99}):
            before = launch._snapshot(self.device, lambda: True)
        if new_window:
            self.wins[3] = _window(3, "msedge", "New")
            added, = self.tabs(3, "New")
        else:
            initial.selected = False
            added = _Node(50019, initial.owner, "New", selected=True)
            _Node(50000, added, "Close tab")
        owner = object()
        self.mock("_owner", lambda: (owner, 2))
        requested = launch._url_key("https://example.org")
        win, tab, page = launch._find(self.device, before, requested, lambda: True)
        browser._remember(browser._generation, win, tab, page=page, owner=owner, turn=1)
        return before, requested, initial, added, doc

    def test_url_follow_up_closes_only_proven_new_page_and_consumes_reference(self):
        before, _, old, added, _ = self.launch_fixture()
        self.assertNotIn("example.org", repr(browser._recent))
        self.assertIsNone(before[99])
        self.assertFalse(browser._recent.page.new_window)
        button = added.items[0]

        def remove():
            added.owner.items.remove(added)
            old.selected = True

        button.invoke.side_effect = remove
        added.name = "Final title"
        self.wins[2] = replace(self.wins[2], title="Final title")
        with patch.object(browser_batch, "_exists", return_value=True):
            result = self.run_action("close_tab", recent=True)
            self.assertEqual(result, "已关闭刚才打开的网页。")
            with self.assertRaises(Refused):
                self.run_action("close_tab", recent=True)
        self.assertEqual(added.owner.items, [old])
        button.invoke.assert_called_once_with()
        self.post.assert_not_called()

    def test_url_follow_up_rejects_other_session_or_intervening_turn(self):
        _, _, _, added, _ = self.launch_fixture()
        for scope in ((object(), 2), (browser._recent.owner, 3), (None, 0)):
            with patch.object(browser, "_owner", return_value=scope), self.assertRaises(Refused):
                self.run_action("close_tab", recent=True)
        added.items[0].invoke.assert_not_called()
        self.post.assert_not_called()

    def test_url_follow_up_rechecks_document_and_never_closes_existing_window(self):
        _, _, _, added, doc = self.launch_fixture()
        with self.assertRaises(Refused):
            self.run_action("close_window", recent=True)
        for destination in ("https://example.org/elsewhere", "https://example.org.other.example/"):
            doc.value = destination
            with self.assertRaises(Refused):
                self.run_action("close_tab", recent=True)
        doc.value = "https://example.org/"
        self.device.idle.side_effect = lambda: setattr(doc, "runtime_id", (8, 10))
        with self.assertRaises(Refused):
            self.run_action("close_tab", recent=True)
        added.items[0].invoke.assert_not_called()
        self.post.assert_not_called()

    def test_url_follow_up_single_tab_only_if_window_was_also_created(self):
        before, requested, _, _, _ = self.launch_fixture(new_window=True)
        self.assertTrue(browser._recent.page.new_window)
        with self.assertRaises(Refused):
            launch._find(self.device, {**before, 3: None}, requested, lambda: True)
        with patch.object(browser_batch, "_ordinary", return_value=True), \
                patch.object(browser_batch, "_exists", return_value=False):
            self.assertEqual(self.run_action("close_tab", recent=True), "已关闭刚才打开的网页。")
        self.post.assert_called_once_with(3)

    def test_url_handoff_does_not_assume_reused_or_ambiguous_tab(self):
        before, requested, old, added, _ = self.launch_fixture()
        with patch.object(launch, "_top_level_handles", return_value={2}):
            unchanged = launch._snapshot(self.device, lambda: True)
        _Node(50019, old.owner, "Extra")
        for snapshot in (unchanged, before):
            with self.assertRaises(Refused):
                launch._find(self.device, snapshot, requested, lambda: True)
        added.items[0].invoke.assert_not_called()
        self.post.assert_not_called()

    def test_url_follow_up_does_not_claim_success_if_the_page_remains(self):
        _, _, _, added, _ = self.launch_fixture()
        with patch.object(browser_batch, "_exists", return_value=True), patch.object(launch.time, "sleep"), \
                self.assertRaisesRegex(Refused, "还不能确认"):
            self.run_action("close_tab", recent=True)
        added.items[0].invoke.assert_called_once_with()
        self.post.assert_not_called()

    def test_close_aborts_when_a_live_tab_or_strip_moves_to_another_window(self):
        for moved in ("sibling", "target", "strip"):
            with self.subTest(moved=moved):
                target, sibling = self.tabs(1, "Gallery", "Other")
                other, = self.tabs(2, "Music")
                args = {"action": "close_tab", "index": 1}
                token = browser.target_token(self.device, args, lambda: True)

                def drag():
                    item = {"target": target, "sibling": sibling, "strip": target.owner}[moved]
                    item.owner.items.remove(item)
                    item.owner = other.owner.owner if moved == "strip" else other.owner
                    item.owner.items.append(item)

                self.device.idle.side_effect = drag
                with self.assertRaises(Refused):
                    self.run_action(**args, expected=token)
                target.items[0].invoke.assert_not_called()
                self.post.assert_not_called()

    def test_unsafe_ambiguous_and_reparented_controls(self):
        for mode in ("disabled", "missing", "duplicate", "foreign", "reparented", "sensitive", "second_strip"):
            with self.subTest(mode=mode):
                first, second = self.tabs(1, "Gallery", "Other")
                button = second.items[0]
                if mode == "disabled":
                    button.enabled = False
                elif mode == "missing":
                    button.name = "Close group"
                elif mode == "duplicate":
                    _Node(50000, second, "Close")
                elif mode == "foreign":
                    button.pid += 1
                elif mode == "reparented":
                    button.owner = first
                elif mode == "sensitive":
                    second.name = "登录"
                elif mode == "second_strip":
                    _Node(50019, _Node(50018, self.trees[1]), "Overlay")
                with self.assertRaises(Refused):
                    self.run_action("close_tab", index=2)
                button.invoke.assert_not_called()
        self.post.assert_not_called()

    def test_guard_cancellation_even_after_selection(self):
        _, tab = self.tabs(1, "Gallery", "Study")
        def guard():
            return not self.device.idle.called

        with self.assertRaises(Refused):
            self.run_action("close_tab", index=2, guard=guard)
        tab.items[0].invoke.assert_not_called()
        self.post.assert_not_called()

    def test_select_noncurrent_site_then_delegate_with_active_identity(self):
        first, second = self.tabs(2, "Music", "哔哩哔哩 首页")
        result = self.run_action("open_video", site="bilibili", number=3)
        self.assertEqual(result, "video")
        self.assertTrue(second.selected and not first.selected)
        device, win, number = self.video.call_args.args
        self.assertIs(device, self.device)
        self.assertEqual((win.hwnd, win.focus, number, self.video.call_args.kwargs["site"]), (2, 20, 3, "bilibili"))
        self.post.assert_not_called()

    def test_video_foreground_failure_no_keyboard_retry(self):
        self.device.user.SetForegroundWindow.side_effect = lambda _: False
        with self.assertRaises(Refused):
            self.run_action("open_video", number=2)
        self.device.user.SetForegroundWindow.assert_called_once()
        self.device.combo.assert_not_called()
        self.video.assert_not_called()

    def test_invalid_request_never_enumerates(self):
        for args in ({"index": -1}, {"title": "Study", "index": 2}, {"browser": "email"}, {"site": "youtube"}):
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
