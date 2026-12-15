"""The watch status probe may only inspect the foreground window and playback state."""
from contextlib import ExitStack, nullcontext
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

from jikimao_server.desktop_controls import smtc, transport


def window(app="potplayermini64", kind="PotPlayer64", title="测试", token="stable", allowed=True):
    return NS(hwnd=712, app=app, kind=kind, title=title, token=token, allowed=Mock(return_value=allowed))


def session(source, state):
    return NS(source=source, state=Mock(return_value=state), send=Mock())


class ForegroundPlayback(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.device = Mock(spec=["current", "user"])
        self.device.current.return_value = window()
        self.device.user = Mock(spec=["SendMessageTimeoutW"])
        self.api = self.device.user.SendMessageTimeoutW
        self.system = stack.enter_context(patch.object(transport, "os", NS(name="nt")))
        self.adapter = stack.enter_context(patch.object(transport, "_foreground_device",
                                                        return_value=nullcontext(self.device)))
        self.sessions = stack.enter_context(patch.object(smtc, "sessions", return_value=nullcontext([])))
        self.enumerate = stack.enter_context(patch.object(transport, "_pot_players"))
        self.control = stack.enter_context(patch.object(transport, "control"))

    def tearDown(self):
        self.enumerate.assert_not_called()
        self.control.assert_not_called()

    def test_foreground_pot_only_sends_the_bounded_status_query(self):
        for value, expected in ((1, "paused"), (2, "playing"), (0, ""), (3, "")):
            def answer(*args):
                args[-1]._obj.value = value
                return True

            self.api.side_effect = answer
            self.assertEqual(transport.foreground_playback_state(), expected)
            self.api.assert_called_once()
            self.assertEqual([v.value for v in self.api.call_args.args[:-1]],
                             [712, 0x400, 0x5006, 0, 0x22, 350])
            self.api.reset_mock()
        self.api.side_effect = None
        self.api.return_value = 0  # hung or closing window
        self.assertEqual(transport.foreground_playback_state(), "")
        self.sessions.assert_not_called()

    def test_wrong_window_or_unverified_foreground_never_probes_any_session(self):
        for candidate in (
            window("notepad", "Notepad", "哔哩哔哩 - Google Chrome"),
            window("potplayermini64", "Other"), window("chrome", "PotPlayer64"),
            window("chrome", "Chrome_WidgetWin_1", "搜索 bilibili - 网页搜索 - Google Chrome"),
            window("chrome", "Chrome_WidgetWin_1", "notbilibili - Google Chrome"),
            window("chrome", "Chrome_WidgetWin_1", "视频 - 其他网站"),
            window("chrome", "Other", "演示_哔哩哔哩_bilibili - Google Chrome"),
            window(allowed=False),
        ):
            self.device.current.return_value = candidate
            self.assertEqual(transport.foreground_playback_state(), "")
        self.device.current.side_effect = OSError("unavailable")
        self.assertEqual(transport.foreground_playback_state(), "")
        self.sessions.assert_not_called()
        self.api.assert_not_called()

    def test_only_one_session_of_the_foreground_browser_can_supply_a_state(self):
        for app, kind, title, source, status in (
            ("chrome", "Chrome_WidgetWin_1", "第2集_哔哩哔哩_bilibili - Google Chrome", "Chrome.Profile.1", "paused"),
            ("msedge", "Chrome_WidgetWin_1", "第1话-哔哩哔哩 - 个人 - Microsoft Edge", "MSEdge.Profile.3", "playing"),
            ("firefox", "MozillaWindowClass", "测试 - BiliBili — Mozilla Firefox", "Mozilla.Firefox", "paused"),
        ):
            with self.subTest(app=app):
                self.device.current.return_value = window(app, kind, title)
                other = session("Unknown.Chrome", "playing")
                active = session(source, status)
                self.sessions.return_value = nullcontext([other, active])
                self.assertEqual(transport.foreground_playback_state(), status)
                active.state.assert_called_once_with()
                other.state.assert_not_called()
                active.send.assert_not_called()
                other.send.assert_not_called()
        self.api.assert_not_called()

    def test_ambiguity_never_prefers_the_playing_session_and_unknown_status_is_empty(self):
        self.device.current.return_value = window("chrome", "Chrome_WidgetWin_1", "动画_哔哩哔哩_bilibili")
        first, second = session("Chrome", "playing"), session("Chrome.Profile.2", "paused")
        wrong = session("MSEdge", "playing")
        for items in ([], [wrong], [first, second], [first, session("Chrome", "")]):
            self.sessions.return_value = nullcontext(items)
            self.assertEqual(transport.foreground_playback_state(), "")
            for item in items:
                item.state.assert_not_called()
                item.send.assert_not_called()
        first.state.return_value = "stopped"
        self.sessions.return_value = nullcontext([first])
        self.assertEqual(transport.foreground_playback_state(), "")
        first.state.side_effect = OSError()
        self.assertEqual(transport.foreground_playback_state(), "")
        self.sessions.side_effect = OSError()
        self.assertEqual(transport.foreground_playback_state(), "")
        self.api.assert_not_called()

    def test_before_and_after_checks_reject_focus_or_tab_changes(self):
        other = window(token="changed")
        self.device.current.side_effect = [window(), other]
        self.assertEqual(transport.foreground_playback_state(), "")
        self.api.assert_not_called()
        tab = window("chrome", "Chrome_WidgetWin_1", "第1集 - 哔哩哔哩")
        item = session("Chrome", "paused")
        self.sessions.return_value = nullcontext([item])
        self.device.current.side_effect = [tab, other]
        self.assertEqual(transport.foreground_playback_state(), "")
        item.state.assert_not_called()
        self.device.current.side_effect = [tab, tab, other]
        self.assertEqual(transport.foreground_playback_state(), "")
        item.state.assert_called_once_with()
        item.send.assert_not_called()

    def test_other_platforms_do_not_open_device(self):
        self.system.name = "posix"
        self.assertEqual(transport.foreground_playback_state(), "")
        self.adapter.assert_not_called()
        self.sessions.assert_not_called()
