"""In-memory universal keyboard execution, UIA checks and Win32 safety tests."""
from contextlib import nullcontext
from dataclasses import replace
import unittest
from unittest.mock import Mock, PropertyMock, patch

from jikimao_server.desktop_controls import keyboard_target as keyboard, keyboard_uia as uia, policy


def window(app="weixin", title="微信", **changes):
    return replace(policy.Window(
        hwnd=12, pid=345, created="1", path="D:\\Fixture\\" + app + ".exe",
        title=title, kind="MockWindow", focus=13, focus_kind="MockEditor",
        rect=(0, 0, 500, 500), screen=(800, 600), protected=False,
    ), **changes)


class Device:
    def __init__(self):
        self.win = window()
        self.origin = 0
        self.events = []
        self.allow = True

    def _row(self):
        return {
            "hwnd": self.win.hwnd, "pid": self.win.pid, "title": self.win.title,
            "exe": self.win.exe, "app": self.win.app, "cls": self.win.kind,
            "is_foreground": not self.origin, "minimized": False,
        }

    def visible_windows(self):
        return [self._row()] if self.win.allowed() else []

    def find_window(self, query):
        q = policy._fold(query).removesuffix(".exe")
        aliases = set(policy._ALIASES.get(q, (q,))) | {q}
        row = self._row()
        if row["app"] in aliases or q in policy._fold(row["title"]) or q in row["app"]:
            return row
        return None

    def focus_window(self, hwnd):
        if hwnd != self.win.hwnd:
            return False
        if self.origin:
            self.events.append(("activate", self.origin, hwnd))
            self.origin = 0
        return True

    def current(self):
        if self.origin:
            raise policy.Refused("桌宠在前台。")
        return self.win

    def guard(self):
        return self.allow

    def paste_text(self, content, *, before_send=None):
        if before_send is not None:
            before_send()
        self.events.append(("text", content))

    def combo(self, keys, *, before_send=None):
        if before_send is not None:
            before_send()
        self.events.append(("keys", keys))


class KeyboardTargetTests(unittest.TestCase):
    def setUp(self):
        self.d = Device()
        self.args = {"text": "你好 🌏", "send": True, "window_title": "微信"}
        sleep = patch.object(keyboard.time, "sleep")
        sleep.start()
        self.addCleanup(sleep.stop)

    def run_key(self, *, args=None, name="type_text"):
        args = self.args if args is None else args
        return keyboard.execute(self.d, name, args, "", self.d.guard)

    def test_focuses_named_window_types_and_sends_with_chosen_send_key(self):
        self.d.win = window(title="小猫 - 微信")
        self.d.origin = 100
        self.args["send_key"] = "ctrl+enter"
        result = self.run_key()
        self.assertIn("输入并发送", result)
        self.assertEqual(self.d.events, [("activate", 100, 12), ("text", "你好 🌏"), ("keys", (17, 13))])

    def test_supports_multiline_editors_browsers_and_terminals_without_sending(self):
        for app, title in (("code", "main.py - Visual Studio Code"), ("msedge", "ChatGPT - Edge"),
                           ("windowsterminal", "Codex"), ("notepad", "无标题")):
            self.d.win = window(app, title, focus=0)
            self.d.events.clear()
            res = self.run_key(args={"text": "line1\nline2", "window_title": title})
            self.assertIn("未按回车", res)
            self.assertEqual(self.d.events, [("text", "line1\nline2")])

    def test_cancelled_guard_never_types(self):
        self.d.allow = False
        with self.assertRaises(policy.Refused):
            self.run_key()
        self.assertEqual(self.d.events, [])

    def test_protected_and_password_windows_stay_blocked(self):
        for invalid in (window("taskmgr", "任务管理器"), window("1password", "1Password"),
                        window("jikimao-pet", "极其猫"), window(title="KeePass Vault"),
                        window(title="User Account Control"), window(protected=True)):
            self.d.win = invalid
            with self.subTest(app=invalid.app, title=invalid.title), self.assertRaises(policy.Refused):
                self.run_key(args={"text": "hello"})
        self.assertFalse(self.d.events)

    def test_focus_or_window_drift_mid_input_blocks_send(self):
        self.d.win = window(title="小猫 - 微信")

        def drift(content, *, before_send=None):
            if before_send:
                before_send()
            self.d.events.append(("text", content))
            self.d.win = window(title="小猫 - 微信", focus=77)

        self.d.paste_text = drift
        with self.assertRaises(policy.Refused):
            self.run_key()
        self.assertEqual(self.d.events, [("text", "你好 🌏")])

    def test_chat_title_switch_mid_input_blocks_send(self):
        self.d.win = window("qq", "小明 - QQ")

        def switch_chat(content, *, before_send=None):
            if before_send:
                before_send()
            self.d.events.append(("text", content))
            # Same hwnd, pid, created, focus — only chat title changed.
            self.d.win = window("qq", "老板 - QQ")

        self.d.paste_text = switch_chat
        with self.assertRaises(policy.Refused):
            self.run_key(args={"text": "下班一起吃饭", "send": True, "window_title": "QQ"})
        self.assertEqual(self.d.events, [("text", "下班一起吃饭")])

    def test_single_window_chat_uia_peer_switch_mid_input_blocks_send(self):
        peer = {"name": "小猫", "rid": (12,)}

        class FakeProbe:
            def chat_snapshot(self, win, recipient=""):
                if recipient and recipient != peer["name"]:
                    raise policy.Refused(keyboard._RECIPIENT)
                return (peer["name"], ((peer["rid"], peer["name"]),), ((50007, peer["rid"], peer["name"]),), (50004, (11,)))

        self.d.win = window("weixin", "微信")
        self.d.keyboard_probe = lambda guard: nullcontext(FakeProbe())

        # Wrong recipient refuses before pasting or sending.
        with self.assertRaises(policy.Refused):
            self.run_key(args={"text": "你好", "send": True, "window_title": "微信", "recipient": "小明"})
        self.assertEqual(self.d.events, [])

        # Switching active chat between paste and Enter aborts send even when title stays "微信".
        def switch_peer(content, *, before_send=None):
            if before_send:
                before_send()
            self.d.events.append(("text", content))
            peer["name"], peer["rid"] = "老板", (99,)

        self.d.paste_text = switch_peer
        with self.assertRaises(policy.Refused):
            self.run_key(args={"text": "秘密消息", "send": True, "window_title": "微信", "recipient": "小猫"})
        self.assertEqual(self.d.events, [("text", "秘密消息")])

    def test_chat_draft_suffix_and_editor_dirty_marker_do_not_false_abort(self):
        # 1) Sidebar "[草稿]" label update on the same session row still allows sending.
        self.assertEqual(uia._clean_session_label("小猫 [草稿] 你好"), "小猫")
        self.assertEqual(uia._clean_session_label("小猫\n[Draft] hi"), "小猫")
        # 2) Editor adding "*" dirty marker after paste still completes cleanly.
        self.d.win = window("notepad", "无标题 - 记事本")

        def mark_dirty(content, *, before_send=None):
            if before_send:
                before_send()
            self.d.events.append(("text", content))
            self.d.win = window("notepad", "*无标题 - 记事本")

        self.d.paste_text = mark_dirty
        res = self.run_key(args={"text": "hello", "send": True, "window_title": "记事本"})
        self.assertIn("输入并发送", res)
        self.assertEqual(self.d.events, [("text", "hello"), ("keys", (13,))])

    def test_unidentified_chat_contact_refuses_send_but_allows_draft_prefill(self):
        class FocusedOnlyProbe:
            def chat_snapshot(self, win, recipient=""):
                # Focused composer alone without a selected contact/session cannot prove the recipient.
                return ("", (), (), (50004, (11,)))

            def check_not_password(self, win):
                pass

        self.d.win = window("weixin", "微信")
        self.d.keyboard_probe = lambda guard: nullcontext(FocusedOnlyProbe())
        with self.assertRaises(policy.Refused):
            self.run_key(args={"text": "我到了", "send": True, "window_title": "微信"})
        self.assertEqual(self.d.events, [])

        # Draft-only prefill (send=False) still works for manual review.
        res = self.run_key(args={"text": "我到了", "send": False, "window_title": "微信"})
        self.assertIn("未按回车", res)
        self.assertEqual(self.d.events, [("text", "我到了")])

    def test_uia_password_field_blocks_even_draft_only_typing_in_chat_and_browser(self):
        class PasswordProbe:
            def chat_snapshot(self, win, recipient=""):
                raise policy.Refused(keyboard._PASSWORD_MSG)

            def check_not_password(self, win):
                raise policy.Refused(keyboard._PASSWORD_MSG)

        self.d.keyboard_probe = lambda guard: nullcontext(PasswordProbe())
        for app, title in (("weixin", "小猫 - 微信"), ("msedge", "登录 - Microsoft Edge")):
            self.d.win = window(app, title)
            self.d.events.clear()
            with self.subTest(app=app), self.assertRaisesRegex(policy.Refused, "密码输入框"):
                self.run_key(args={"text": "hello", "send": False, "window_title": title})
            self.assertEqual(self.d.events, [])

    def test_hotkeys_allow_safe_shortcuts_and_reject_system_hotkeys(self):
        res = self.run_key(name="press_hotkey", args={"keys": "ctrl+shift+t"})
        self.assertIn("ctrl+shift+t", res)
        self.assertEqual(self.d.events, [("keys", (17, 16, ord("T")))])
        for bad in ("alt+f4", "win+r", "ctrl+shift+esc"):
            with self.subTest(bad=bad), self.assertRaises(policy.Refused):
                self.run_key(name="press_hotkey", args={"keys": bad})

    def test_navigation_and_unread_counts_cannot_authorize_enter(self):
        nav = ("", (), ((50019, (77,), "消息"),), (50004, (11,)))
        self.d.keyboard_probe = lambda guard: nullcontext(Mock(chat_snapshot=Mock(return_value=nav)))
        for title in ("QQ", "QQ (2)", "[3] QQ", "消息 - QQ", "联系人", "QQ主面板"):
            self.d.win = window("qq", title)
            with self.subTest(title=title), self.assertRaises(policy.Refused):
                self.run_key(args={"text": "你好", "send": True})
            for keys in ("enter", "return", "ctrl+enter", "Ctrl + Return", "shift+enter", "shift+return"):
                with self.subTest(title=title, keys=keys), self.assertRaises(policy.Refused):
                    self.run_key(name="press_hotkey", args={"keys": keys})
        self.assertEqual(self.d.events, [])

    def test_enter_still_works_in_editors_and_verified_chats(self):
        for app, title in (("notepad", "文档"), ("qq", "小明 - QQ")):
            self.d.win = window(app, title)
            self.run_key(name="press_hotkey", args={"keys": "ctrl+enter"})
        self.assertEqual(self.d.events, [("keys", (17, 13)), ("keys", (17, 13))])

    def test_conversation_matching_and_uia_suitable_helpers(self):
        self.assertEqual(keyboard.conversation(window(title="小猫 - 微信"), [], ""), "小猫")
        with self.assertRaises(policy.Refused):
            keyboard.conversation(window(), ["Ａ君"], "A君")
        self.assertTrue(uia._suitable("mmui::ChatInputField", "", True))
        self.assertTrue(uia._suitable("", "Write a message…", True))
        for label in ("Search", "密码", "验证码", "口令", "Address", "メッセージ検索", "비밀번호", "API key"):
            self.assertFalse(uia._suitable("ChatInput", label, True))

    def test_disallow_malformed_controls_and_inputs(self):
        for bad in ({"chat": 1}, {"recipient": "\n"}, {"recipient": "x" * 65},
                    {"text": ""}, {"text": "a\x00b"}, {"send_key": "win+r"}):
            with self.subTest(bad=bad), self.assertRaises(policy.Refused):
                self.run_key(args={**self.args, **bad})
        self.assertFalse(self.d.events)


class LocalChainTests(unittest.IsolatedAsyncioTestCase):
    async def test_desktop_invoke_runs_universal_typing_with_permission(self):
        from jikimao_server import companion_desktop as desktop, tool_policy

        device = Device()
        device.win = window(title="小猫 - 微信")
        device.origin = 100
        args = {"text": "我到了", "window_title": "微信", "send": True}
        with patch.object(desktop, "_device", side_effect=lambda: nullcontext(device)), \
                patch.object(tool_policy, "permissions", return_value=tool_policy.Permissions(keyboard=True)):
            tool_policy.authorize("type_text", args, "发消息说我到了", "", desktop)
            result = await desktop.invoke("type_text", args, base_url="", api_key="", model="",
                                          still_allowed=lambda: True)
        self.assertIn("输入并发送", result)
        self.assertEqual(device.events, [("activate", 100, 12), ("text", "我到了"), ("keys", (13,))])


class AccessibilityTests(unittest.TestCase):
    """Exercise accessibility filters with stand-in COM objects only."""
    def setUp(self):
        self.api = Mock()
        self.box = uia._Automation(Mock(), self.api, lambda: None)
        self.api.ElementFromHandle.return_value = Mock(
            CurrentProcessId=345, CurrentNativeWindowHandle=12, CurrentIsEnabled=True)
        self.item = Mock(CurrentClassName="ChatInputField", CurrentAutomationId="", CurrentProcessId=345,
                         CurrentIsPassword=False, CurrentHasKeyboardFocus=True, CurrentIsOffscreen=False,
                         CurrentIsEnabled=True, CurrentIsKeyboardFocusable=True)
        self.item.GetRuntimeId.return_value = (11,)
        self.label = PropertyMock(return_value="消息")
        type(self.item).CurrentName = self.label
        self.item.GetCurrentPropertyValue.return_value = True
        self.reader = self.item.GetCurrentPattern.return_value.QueryInterface.return_value
        self.reader.CurrentIsReadOnly = False
        self.peer = Mock(CurrentProcessId=345, CurrentClassName="SessionListItem", CurrentAutomationId="",
                         CurrentControlType=50007, CurrentIsOffscreen=False, CurrentName="小猫")
        self.peer.GetRuntimeId.return_value = (12,)
        self.box._find = Mock(side_effect=lambda _, query: [self.item] if query is self.box.editors else [self.peer])

    def test_editor_and_selected_chat_accessibility_ids_are_both_bound(self):
        field = self.box.inspect(window(), "小猫")
        self.assertEqual(field.identity, ((11,), ("小猫", (12,))))
        self.reader.GetText = None
        self.reader.CurrentValue = "当前草稿"
        self.assertEqual(self.box.value(field), "当前草稿")

    def test_masked_hidden_disabled_or_other_process_never_reaches_text_reader(self):
        for key, value in (("CurrentIsPassword", True), ("CurrentIsOffscreen", True),
                           ("CurrentIsEnabled", False), ("CurrentIsKeyboardFocusable", False),
                           ("CurrentProcessId", 999)):
            with patch.object(self.item, key, value):
                with self.assertRaises(policy.Refused):
                    self.box.inspect(window(), "小猫")
                self.label.assert_not_called()

    def test_read_only_control_and_duplicate_composers_refused(self):
        self.reader.CurrentIsReadOnly = True
        with self.assertRaises(policy.Refused):
            self.box.inspect(window(), "小猫")
        self.reader.CurrentIsReadOnly = False
        self.box._find = Mock(return_value=[self.item, self.item])
        with self.assertRaises(policy.Refused):
            self.box.inspect(window(), "小猫")

    def test_password_flag_is_rechecked_even_after_field_identification(self):
        field = self.box.inspect(window(), "小猫")
        self.item.CurrentIsPassword = True
        with self.assertRaises(policy.Refused):
            self.box.value(field)
        self.reader.GetText.assert_not_called()

    def test_only_an_explicitly_writable_text_pattern_may_replace_an_unavailable_value_pattern(self):
        self.item.GetCurrentPropertyValue.side_effect = lambda prop: prop == 30040
        document = self.reader.DocumentRange
        for state in (True, None):
            document.GetAttributeValue.return_value = state
            with self.assertRaises(policy.Refused):
                self.box.inspect(window(), "小猫")
        document.GetAttributeValue.return_value = False
        document.GetText.return_value = "测试"
        first = self.box.inspect(window(), "小猫")
        current = self.box.inspect(window(), "小猫")
        with self.assertRaises(policy.Refused):
            self.box.value(first)
        self.assertEqual(self.box.value(current), "测试")

    def test_only_a_chat_row_can_identify_a_peer_in_a_generic_window(self):
        self.api.GetFocusedElement.return_value = None
        for kind, label, cls in ((50019, "消息", "NavigationTab"), (50023, "小猫", "Folder"),
                                 (50007, "小猫", "Item"), (50007, "消息", "SessionListItem")):
            self.peer.CurrentControlType = kind
            self.peer.CurrentName = label
            self.peer.CurrentClassName = cls
            with self.subTest(kind=kind, cls=cls), self.assertRaises(policy.Refused):
                keyboard._chat_key(window(), self.box.chat_snapshot(window()), "")
        self.peer.CurrentName = "小猫"
        self.assertTrue(keyboard._chat_key(window(), self.box.chat_snapshot(window()), ""))

    def test_chat_snapshot_tracks_selected_peer_and_focused_control(self):
        focused = Mock(CurrentProcessId=345, CurrentIsPassword=False, CurrentControlType=50004)
        focused.GetRuntimeId.return_value = (11,)
        self.api.GetFocusedElement.return_value = focused
        snap1 = self.box.chat_snapshot(window(), "小猫")
        # Draft suffix on the same contact keeps the snapshot stable.
        self.peer.CurrentName = "小猫 [草稿] 你好"
        self.assertEqual(self.box.chat_snapshot(window(), "小猫"), snap1)
        # Switching to another contact changes the snapshot and rejects the old recipient.
        self.peer.CurrentName = "老板"
        self.peer.GetRuntimeId.return_value = (99,)
        self.assertNotEqual(self.box.chat_snapshot(window()), snap1)
        with self.assertRaises(policy.Refused):
            self.box.chat_snapshot(window(), "小猫")
        # Password focus is rejected immediately.
        focused.CurrentIsPassword = True
        with self.assertRaises(policy.Refused):
            self.box.chat_snapshot(window())
