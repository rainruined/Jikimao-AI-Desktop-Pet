"""In-memory desktop, accessibility fields and keystrokes. Never open a real window."""
from contextlib import nullcontext
from dataclasses import replace
import unittest
from unittest.mock import Mock, PropertyMock, patch

from jikimao_server.desktop_controls import keyboard_target as keyboard, keyboard_uia as uia, policy, win32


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
        self.others = []
        self.selected = ["小猫"]
        self.control = 17
        self.focused = True
        self.draft = ""
        self.events = []
        self.allow = True

    def current(self):
        if self.origin:
            raise policy.Refused("桌宠在前台。")
        return self.win

    def pet_foreground(self):
        return self.origin

    def keyboard_windows(self, args):
        return [replace(self.win, focus=0, focus_kind=""), *self.others]

    def activate_keyboard(self, origin, win, guard):
        guard()
        self.events.append(("activate", origin, win.hwnd))
        self.origin = 0

    def keyboard_probe(self, guard):
        return nullcontext(self)

    def document_edit(self, win):
        return True

    def inspect(self, win, recipient):
        peer = keyboard.conversation(win, self.selected, recipient) if win.app in policy._CHAT else ""
        return uia.Field((self.control, peer), self.focused)

    def focus(self, field):
        self.events.append("focus")
        self.focused = True
        self.win = replace(self.win, focus=21)

    def value(self, field):
        return self.draft

    def guard(self):
        policy.require(self.allow, "本次操作已取消。")

    def idle(self):
        pass

    def text(self, content):
        self.events.append(("text", content))
        self.draft += content

    def combo(self, keys):
        self.events.append(("keys", keys))


class KeyboardTargetTests(unittest.TestCase):
    def setUp(self):
        self.d = Device()
        self.args = {"recipient": "小猫", "text": "你好 🌏", "send": True, "window_title": "微信"}
        sleep = patch.object(keyboard.time, "sleep")
        sleep.start()
        self.addCleanup(sleep.stop)

    def select(self, name="type_text", args=None):
        return keyboard.target_token(self.d, name, self.args if args is None else args)

    def run_key(self, token=None, *, args=None, name="type_text"):
        args = self.args if args is None else args
        return keyboard.execute(self.d, name, args, token or self.select(name, args), self.d.guard)

    def test_pet_uses_unique_named_target_then_verifies_focus_body_and_send_key(self):
        self.d.origin = 100
        self.d.focused = False
        self.args["send_key"] = "ctrl+enter"
        token = self.select()
        self.assertEqual(len(token), 64)
        self.assertFalse(self.d.events)
        result = self.run_key(token)
        self.assertIn("发送键", result)
        self.assertNotIn("小猫", result + token)
        self.assertNotIn("你好", result + token)
        self.assertEqual(self.d.events, [
            ("activate", 100, 12), "focus", ("text", "你好 🌏"), ("keys", (17, 13)),
        ])

    def test_chat_never_derives_enter_from_literal_text(self):
        self.run_key(args={"text": "{ENTER} ^v + 😀", "recipient": "小猫"})
        self.assertEqual(self.d.events, [("text", "{ENTER} ^v + 😀")])

    def test_plain_typing_cannot_overwrite_a_selected_chat_draft(self):
        self.d.draft = "还没写完"
        with self.assertRaisesRegex(policy.Refused, "草稿"):
            self.run_key(args={"text": "我到了"})
        self.assertFalse(self.d.events)

    def test_turn_token_cannot_change_body_or_upgrade_draft_to_send(self):
        self.args["send"] = False
        token = self.select()
        for override in ({"send": True}, {"send_key": "ctrl+enter"}, {"text": "替换过的消息"}):
            with self.assertRaises(policy.Refused):
                self.run_key(token, args={**self.args, **override})
        self.assertFalse(self.d.events)

    def test_recheck_at_native_dispatch_rejects_changed_foreground(self):
        native = object.__new__(win32.Windows)
        native.user = Mock()
        native.idle = Mock()
        native.current = Mock(return_value=window(focus=77))
        native.bind_keyboard(self.d.win, self.d.guard)
        with self.assertRaises(policy.Refused):
            native.combo((13,))
        native.user.SendInput.assert_not_called()

    def test_cancelled_selection_never_reads_a_window(self):
        self.d.current = Mock(side_effect=AssertionError("cancelled"))
        with self.assertRaises(policy.Refused):
            keyboard.target_token(self.d, "type_text", self.args, lambda: False)
        self.d.current.assert_not_called()

    def test_pet_can_target_an_explicit_editor_but_never_guess_an_unnamed_one(self):
        self.d.origin = 100
        self.d.win = window("notepad", "无标题", focus_kind="RichEditD2DPT")
        with self.assertRaises(policy.Refused):
            self.run_key(args={"text": "手记"})
        self.run_key(args={"window_title": "记事本", "text": "手记"})
        self.assertEqual(self.d.events, [("activate", 100, 12), ("text", "手记")])

    def test_pet_cannot_choose_between_two_windows_or_act_after_a_switch(self):
        self.d.origin = 100
        token = self.select()
        self.d.others = [window(hwnd=22, focus=0, focus_kind="")]
        with self.assertRaises(policy.Refused):
            self.run_key(token)
        self.d.others = []
        self.d.origin = 101
        with self.assertRaises(policy.Refused):
            self.run_key(token)
        self.d.origin = 0
        with self.assertRaises(policy.Refused):
            self.run_key(token)
        self.assertFalse(self.d.events)

    def test_chat_requires_real_program_and_safe_window(self):
        for invalid in (window("notepad"), window("qq"), window("python"), window("chrome"),
                        window(title="登录"), window(title="비밀번호"), window(protected=True)):
            self.d.win = invalid
            with self.assertRaises(policy.Refused):
                self.run_key()
        self.assertFalse(self.d.events)

    def test_refuse_a_native_find_box_even_when_notepad_is_active(self):
        self.d.win = window("notepad", "document", focus_kind="Edit")
        self.d.document_edit = lambda win: False
        with self.assertRaisesRegex(policy.Refused, "输入框"):
            self.run_key(args={"text": "draft"})
        self.assertFalse(self.d.events)

    def test_chat_and_web_pages_cannot_send_via_hotkey_or_paste(self):
        for app in ("weixin", "qq", "chrome", "firefox"):
            self.d.win = window(app)
            for key in ("enter", "return", "ctrl+enter", "ctrl+return", "ctrl+v"):
                with self.assertRaises(policy.Refused):
                    self.run_key(name="press_hotkey", args={"keys": key})
        self.assertFalse(self.d.events)

    def test_no_prefix_substring_folding_or_conflicting_recipient_evidence(self):
        for selected in ([], ["小猫A"], ["大猫"], ["小猫", "大猫"], ["小猫\n上一条消息"]):
            self.d.selected = selected
            with self.assertRaisesRegex(policy.Refused, "收件人"):
                self.run_key()
        self.d.selected = ["小猫"]
        self.d.win = window(title="大猫 - 微信")
        with self.assertRaisesRegex(policy.Refused, "收件人"):
            self.run_key()
        self.assertFalse(self.d.events)
        self.assertEqual(keyboard.conversation(window(title="小猫 - 微信"), [], ""), "小猫")
        with self.assertRaises(policy.Refused):
            keyboard.conversation(window(), ["Ａ君"], "A君")

    def test_opaque_token_tracks_control_and_unnamed_current_conversation(self):
        self.args = {"text": "你好", "chat": True, "send": True}
        token = self.select()
        self.d.selected = ["大猫"]
        with self.assertRaises(policy.Refused):
            self.run_key(token)
        self.d.selected = ["小猫"]
        self.d.control = 100
        with self.assertRaises(policy.Refused):
            self.run_key(token)
        self.assertFalse(self.d.events)

    def test_no_key_after_conversation_focus_field_or_authorization_changes_mid_input(self):
        for attr, new in (("selected", ["大猫"]), ("focused", False), ("control", 99), ("allow", False),
                          ("win", window(pid=222)), ("win", window(focus=77))):
            self.d = Device()
            send = self.d.text

            def drift(text):
                send(text)
                setattr(self.d, attr, new)

            self.d.text = drift
            with self.assertRaises(policy.Refused):
                self.run_key(args={**self.args, "text": "字" * 200})
            self.assertEqual(self.d.events, [("text", "字" * 128)])

    def test_changed_during_final_read_never_sends(self):
        def read(field):
            if self.d.draft:
                self.d.selected = ["大猫"]
            return self.d.draft

        self.d.value = read
        with self.assertRaises(policy.Refused):
            self.run_key()
        self.assertEqual(self.d.events, [("text", "你好 🌏")])

    def test_preexisting_and_altered_drafts_do_not_send(self):
        for existing in ("旧消息", " ", "你好 🌏", None):
            self.d.draft = existing
            with self.assertRaises(policy.Refused):
                self.run_key()
        self.assertFalse(self.d.events)
        for altered in ("", "你好", "你好 🌏 ", "不同内容"):
            self.d = Device()
            self.d.value = lambda field: altered if self.d.events else ""
            with self.assertRaisesRegex(policy.Refused, "完整内容"):
                self.run_key()
            self.assertEqual(self.d.events, [("text", "你好 🌏")])

    def test_pending_unicode_delivery_is_checked_without_retyping(self):
        reads = iter(["", "", "你好", "你好 🌏", "你好 🌏"])
        self.d.value = lambda field: next(reads)
        self.run_key()
        self.assertEqual(self.d.events, [("text", "你好 🌏"), ("keys", (13,))])

    def test_draft_change_during_field_recheck_aborts_input_or_send(self):
        for before_send in (False, True):
            with self.subTest(before_send=before_send):
                self.d = Device()
                inspect = self.d.inspect
                pending_edit = False

                def read(field):
                    nonlocal pending_edit
                    pending_edit = bool(self.d.events) == before_send
                    return self.d.draft

                def edited(win, recipient):
                    if pending_edit:
                        self.d.draft = "编辑中的草稿"
                    return inspect(win, recipient)

                self.d.value = read
                self.d.inspect = edited
                with self.assertRaisesRegex(policy.Refused, "完整内容" if before_send else "草稿"):
                    self.run_key()
                self.assertEqual(self.d.events, [("text", "你好 🌏")] if before_send else [])

    def test_sensitive_search_and_unknown_composer_labels_rejected(self):
        self.assertTrue(uia._suitable("mmui::ChatInputField", "", True))
        self.assertTrue(uia._suitable("", "Write a message…", True))
        for label in ("Search", "密码", "验证码", "口令", "Address", "メッセージ検索", "비밀번호", "API key"):
            self.assertFalse(uia._suitable("ChatInput", label, True))
            self.assertFalse(uia._suitable("Text", label, False))
        self.assertFalse(uia._suitable("richtextbox", "", True))

    def test_disallow_malformed_controls_content_and_recipient(self):
        for bad in ({"chat": 1}, {"recipient": "\n"}, {"recipient": "@everyone"}, {"recipient": "x" * 65},
                    {"text": "a\rb"}, {"text": "\u202ehi"}, {"text": "123456"}, {"send_key": "win+r"}):
            with self.assertRaises(policy.Refused):
                self.run_key(args={**self.args, **bad})
        self.assertFalse(self.d.events)


class LocalChainTests(unittest.IsolatedAsyncioTestCase):
    async def test_owner_literal_and_send_policy_reach_only_the_mock_window(self):
        from jikimao_server import companion_desktop as desktop, tool_policy
        from jikimao_server.desktop_controls.commands import keyboard_command

        request = "在微信里给小猫发消息说我到了"
        cmd = keyboard_command(request)
        device = Device()
        device.origin = 100
        with patch.object(desktop, "_device", side_effect=lambda: nullcontext(device)):
            with self.assertRaises(ValueError):
                tool_policy.authorize(cmd.name, {**cmd.args, "text": "其他内容"}, request, "", desktop)
            tool_policy.authorize(cmd.name, cmd.args, request, "", desktop)
            token = desktop.target_token(cmd.name, cmd.args)
            self.assertFalse(device.events)
            result = await desktop.invoke(cmd.name, cmd.args, base_url="", api_key="", model="",
                                          expected_token=token, still_allowed=lambda: True)
        self.assertIn("已输入文字并按下", result)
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
