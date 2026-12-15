"""Simulated classic QQ and Edge accessibility trees. No native UI or input."""
from contextlib import nullcontext
from dataclasses import replace
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from jikimao_server.desktop_controls import keyboard_fields as fields, keyboard_target as keyboard
from jikimao_server.desktop_controls import keyboard_uia as uia
from jikimao_server.desktop_controls.policy import Refused, Window


def node(kind, identity, label="", parent=None):
    return SimpleNamespace(
        CurrentProcessId=22, CurrentControlType=kind, CurrentName=label, CurrentIsEnabled=True,
        CurrentIsOffscreen=False, CurrentIsPassword=False, CurrentHasKeyboardFocus=False,
        CurrentIsKeyboardFocusable=False, CurrentAutomationId="", CurrentClassName="",
        CurrentBoundingRectangle=SimpleNamespace(left=105, top=180, right=490, bottom=250),
        identity=identity, parent=parent,
    )


class Desktop:
    """Use the production UIA inspector over synthetic descendants and conditions."""

    def __init__(self, *, web=False, minimized=False):
        app = "msedge" if web else "qq"
        self.win = Window(
            hwnd=11, pid=22, created="123", path=f"D:\\Fixture\\{app}.exe",
            title="Demo page - Microsoft Edge" if web else "演示联系人",
            kind="Chrome_WidgetWin_1" if web else "TXGuiFoundation",
            focus=11, focus_kind="Chrome_RenderWidgetHostHWND" if web else "TXGuiFoundation",
            rect=(100, 100, 500, 300), screen=(800, 600), protected=False,
        )
        self.args = {"window_title": "Edge" if web else "QQ", "text": "演示 🌱 {ENTER}"}
        self.root = node(50032, (1,))
        self.root.CurrentNativeWindowHandle = self.win.hwnd
        self.document = node(50030, (2,), parent=self.root)
        self.edit = node(50004, (3,) if web else None, "Message" if web else "输入",
                         self.document if web else self.root)
        self.button = node(50000, (4,), "发送(&S)", self.root)
        self.button.Invoke = Mock(side_effect=AssertionError("the send button must never be invoked"))
        self.items = [self.document, self.edit] if web else [self.edit, self.button]
        self.role = 42
        self.edit.CurrentHasKeyboardFocus = not minimized
        self.edit.CurrentIsKeyboardFocusable = web
        self.edit.CurrentIsOffscreen = self.button.CurrentIsOffscreen = minimized
        self.edit.GetCurrentPropertyValue = lambda key: {30095: self.role, 30043: True}[key]
        self.edit.GetCurrentPattern = self._pattern
        self.edit.SetFocus = Mock(side_effect=lambda: setattr(self.edit, "CurrentHasKeyboardFocus", True))
        self.reader = SimpleNamespace(CurrentIsReadOnly=False, CurrentValue="")
        self.reader.SetValue = Mock(side_effect=lambda value: setattr(self.reader, "CurrentValue", value))
        self.origin = 44 if minimized else 0
        self.iconic = minimized
        self.events = []
        self.after_restore = lambda: None
        for item in [self.root, *self.items]:
            item.GetRuntimeId = lambda i=item: i.identity
        self.root.FindAll = self._find
        api = SimpleNamespace(
            CreatePropertyCondition=lambda key, value: ((key, value),),
            CreateOrCondition=lambda first, second: first + second,
            ElementFromHandle=lambda hwnd: self.root if hwnd == self.win.hwnd else None,
            ControlViewWalker=SimpleNamespace(GetParentElement=lambda item: item.parent),
        )
        self.probe = uia._Automation(SimpleNamespace(IUIAutomationValuePattern=object()), api, lambda: None)

    def _pattern(self, key):
        assert key == 10002
        return SimpleNamespace(QueryInterface=lambda _: self.reader)

    def _find(self, scope, conditions):
        assert scope == 4
        matches = [item for item in self.items if any(
            {30003: item.CurrentControlType, 30005: item.CurrentName}[key] == value
            for key, value in conditions)]
        return SimpleNamespace(Length=len(matches), GetElement=matches.__getitem__)

    def keyboard_probe(self, guard):
        self.probe.guard = guard
        return nullcontext(self.probe)

    def current(self):
        if self.origin:
            raise Refused("桌宠在前台。")
        return self.win

    def pet_foreground(self):
        return self.origin

    def keyboard_windows(self, args):
        return [replace(self.win, focus=0, focus_kind="", rect=(-32000, -32000, -31980, -31980))]

    def minimized(self, hwnd):
        assert hwnd == self.win.hwnd
        return self.iconic

    def activate_keyboard(self, origin, win, guard):
        guard()
        self.events.append(("restore", origin, win.hwnd))
        self.origin = 0
        self.iconic = self.edit.CurrentIsOffscreen = self.button.CurrentIsOffscreen = False
        self.after_restore()

    def idle(self):
        pass

    def text(self, value):
        self.events.append(("type", value))
        self.reader.CurrentValue += value

    def combo(self, keys):
        self.events.append(("keys", keys))

    def select(self):
        return keyboard.target_token(self, "type_text", self.args)

    def execute(self, token=None):
        return keyboard.execute(self, "type_text", self.args, token or self.select(), lambda: True)


class ClassicQqTests(unittest.TestCase):
    def test_windowless_edit_no_runtime_id_or_focusable_flag_drafts_only(self):
        d = Desktop()
        self.assertIsNone(d.edit.GetRuntimeId())
        self.assertFalse(d.edit.CurrentIsKeyboardFocusable)
        field = d.probe.inspect(d.win, "")
        self.assertTrue(field.focused)
        self.assertEqual(field.identity, d.probe.inspect(d.win, d.win.title).identity)
        self.assertIn("没有发送", d.execute())
        self.assertEqual(d.events, [("type", d.args["text"])])
        d.reader.SetValue.assert_not_called()
        d.edit.SetFocus.assert_not_called()
        d.button.Invoke.assert_not_called()

    def test_caption_and_executable_must_identify_the_right_conversation(self):
        d = Desktop()
        self.assertTrue(fields.classic_qq(d.win))
        self.assertFalse(fields.classic_qq(replace(d.win, kind="Chrome_WidgetWin_1")))
        self.assertFalse(fields.classic_qq(replace(d.win, path=r"D:\Fixture\other.exe")))
        for title in ("QQ", "腾讯QQ", "QQ主面板", "消息管理器", "QQ设置", "登录"):
            with self.subTest(title=title), self.assertRaises(Refused):
                d.probe.inspect(replace(d.win, title=title), "")
        with self.assertRaises(Refused):
            d.probe.inspect(d.win, "演示")

    def test_requires_one_correct_edit_and_one_same_process_send_label(self):
        for key, attr, bad in (
            ("root", "CurrentNativeWindowHandle", 33), ("root", "CurrentProcessId", 33),
            ("root", "identity", ()), ("edit", "CurrentIsPassword", True),
            ("edit", "CurrentIsOffscreen", True), ("edit", "CurrentIsEnabled", False),
            ("edit", "CurrentName", "搜索"), ("edit", "CurrentControlType", 50030),
            ("edit", "CurrentProcessId", 33), ("button", "CurrentProcessId", 33),
            ("button", "CurrentIsOffscreen", True), ("button", "CurrentControlType", 50020),
            ("button", "CurrentName", "发送"), ("reader", "CurrentIsReadOnly", True),
        ):
            d = Desktop()
            setattr(getattr(d, key), attr, bad)
            with self.subTest(key=key, attr=attr), self.assertRaises(Refused):
                d.execute()
            self.assertEqual(d.events, [])
        for change in ("duplicate edit", "duplicate button", "wrong role", "outside"):
            d = Desktop()
            if change == "wrong role":
                d.role = 41
            elif change == "outside":
                d.edit.CurrentBoundingRectangle.right = d.win.rect[2] + 1
            else:
                d.items.append(d.edit if change == "duplicate edit" else d.button)
            with self.subTest(change=change), self.assertRaises(Refused):
                d.select()
            self.assertEqual(d.events, [])

    def test_minimized_selection_only_prepares_a_draft_and_rechecks_after_restore(self):
        d = Desktop(minimized=True)
        with self.assertRaises(Refused):
            d.probe.inspect(d.win, "")
        token = d.select()
        self.assertEqual(d.events, [])
        d.edit.SetFocus.assert_not_called()
        self.assertIn("没有发送", d.execute(token))
        self.assertEqual(d.events, [("restore", 44, 11), ("type", d.args["text"])])
        d.reader.SetValue.assert_not_called()
        d.button.Invoke.assert_not_called()

        d = Desktop(minimized=True)
        d.args["send"] = True
        with self.assertRaises(Refused):
            d.execute()
        self.assertEqual(d.events, [])

    def test_restoration_does_not_authorize_a_different_hidden_or_unfocused_control(self):
        for change in ("caption", "root", "app", "hidden", "bounds", "focus", "draft", "foreground"):
            d = Desktop(minimized=True)

            def drift():
                if change == "caption":
                    d.win = replace(d.win, title="其他会话")
                elif change == "root":
                    d.root.identity = (99,)
                elif change == "app":
                    d.win = replace(d.win, created="999")
                elif change == "hidden":
                    d.edit.CurrentIsOffscreen = True
                elif change == "bounds":
                    d.edit.CurrentBoundingRectangle.left = 1
                elif change == "focus":
                    d.edit.SetFocus.side_effect = None
                elif change == "draft":
                    d.reader.CurrentValue = "已有草稿"
                elif change == "foreground":
                    d.origin = 78

            d.after_restore = drift
            with self.subTest(change=change), self.assertRaises(Refused):
                d.execute()
            self.assertEqual(d.events, [("restore", 44, 11)])
            d.button.Invoke.assert_not_called()

    def test_existing_draft_is_untouched_even_without_explicit_chat_flag(self):
        d = Desktop()
        d.reader.CurrentValue = "原有内容"
        with self.assertRaisesRegex(Refused, "草稿"):
            d.execute()
        self.assertEqual(d.reader.CurrentValue, "原有内容")
        self.assertEqual(d.events, [])

    def test_draft_added_during_focus_recheck_stops_qq_before_typing(self):
        d = Desktop()
        with patch.object(d.probe, "value", side_effect=["", "刚输入的文字"]):
            with self.assertRaisesRegex(Refused, "草稿"):
                d.execute()
        self.assertFalse(d.events)

    def test_same_window_cannot_continue_after_qq_changes_conversation(self):
        d = Desktop()
        d.args["text"] = "字" * 200
        original = d.text

        def change_conversation(text):
            original(text)
            d.win = replace(d.win, title="其他会话")

        d.text = change_conversation
        with self.assertRaises(Refused):
            d.execute()
        self.assertEqual(d.events, [("type", "字" * 128)])
        d.button.Invoke.assert_not_called()


class EdgeFieldTests(unittest.TestCase):
    def test_one_focused_edit_under_one_document_allows_plain_text_only(self):
        d = Desktop(web=True)
        d.args["text"] *= 30  # Even a long value must use a single direct write.
        self.assertTrue(d.probe.inspect(d.win, "").focused)
        self.assertIn("未按发送键", d.execute())
        d.reader.SetValue.assert_called_once_with(d.args["text"])
        self.assertEqual(d.reader.CurrentValue, d.args["text"])
        self.assertFalse(d.events)
        d.args["send"] = True
        with self.assertRaises(Refused):
            d.execute()
        d.reader.SetValue.assert_called_once_with(d.args["text"])
        self.assertFalse(d.events)
        with self.assertRaises(Refused):
            d.probe.inspect(d.win, "联系人")
        with self.assertRaises(Refused):
            d.probe.inspect(d.win, "", minimized=True)

    def test_write_rechecks_live_edit_and_empty_value_after_selection(self):
        for change in ("stale", "focus", "password", "hidden", "disabled", "readonly", "draft", "pattern"):
            d = Desktop(web=True)
            box = d.probe.inspect(d.win, "")
            if change == "stale":
                d.probe.inspect(d.win, "")
            elif change == "focus":
                d.edit.CurrentHasKeyboardFocus = False
            elif change == "password":
                d.edit.CurrentIsPassword = True
            elif change == "hidden":
                d.edit.CurrentIsOffscreen = True
            elif change == "disabled":
                d.edit.CurrentIsEnabled = False
            elif change == "readonly":
                d.reader.CurrentIsReadOnly = True
            elif change == "draft":
                d.reader.CurrentValue = "刚刚输入的文字"
            elif change == "pattern":
                d.edit.GetCurrentPropertyValue = lambda _: False
            with self.subTest(change=change), self.assertRaises(Refused):
                d.probe.fill_web(box, "代填文字")
            d.reader.SetValue.assert_not_called()
            self.assertFalse(d.events)

    def test_failed_direct_write_never_falls_back_to_global_keys(self):
        d = Desktop(web=True)
        d.reader.SetValue.side_effect = OSError("mock provider unavailable")
        with self.assertRaises(Refused):
            d.execute()
        d.reader.SetValue.assert_called_once_with(d.args["text"])
        self.assertFalse(d.events)

    def test_address_search_password_hidden_or_unfocused_fields_are_refused(self):
        for attr, value in (
            ("CurrentName", "地址栏"), ("CurrentName", "Search"), ("CurrentAutomationId", "urlbar"),
            ("CurrentClassName", "OmniboxView"), ("CurrentIsPassword", True),
            ("CurrentIsOffscreen", True), ("CurrentIsEnabled", False), ("CurrentProcessId", 99),
            ("CurrentHasKeyboardFocus", False), ("CurrentIsKeyboardFocusable", False),
            ("CurrentControlType", 50030),
        ):
            d = Desktop(web=True)
            setattr(d.edit, attr, value)
            with self.subTest(attr=attr, value=value), self.assertRaises(Refused):
                d.execute()
            self.assertEqual(d.events, [])
            d.reader.SetValue.assert_not_called()

    def test_unlabelled_edit_cannot_hide_its_purpose_in_accessibility_hints(self):
        for attr, value in (
            ("CurrentAriaRole", "searchbox"),
            ("CurrentHelpText", "请输入短信验证码"),
            ("CurrentHelpText", "Enter your password"),
            ("CurrentLocalizedControlType", "検索ボックス"),
            ("CurrentLocalizedControlType", "검색창"),
        ):
            d = Desktop(web=True)
            d.edit.CurrentName = ""
            setattr(d.edit, attr, value)
            with self.subTest(attr=attr, value=value), self.assertRaises(Refused):
                d.execute()
            self.assertFalse(d.events)
            d.reader.SetValue.assert_not_called()
        d = Desktop(web=True)
        d.edit.CurrentName = ""
        d.edit.CurrentAriaRole = "textbox"
        d.edit.CurrentHelpText = None
        d.edit.CurrentLocalizedControlType = "编辑框"
        d.execute()
        d.reader.SetValue.assert_called_once_with(d.args["text"])
        self.assertFalse(d.events)

    def test_rejects_address_chrome_iframe_unrelated_or_unreachable_root(self):
        for change in ("no document", "iframe", "hidden", "masked", "other process", "cycle", "two focused"):
            d = Desktop(web=True)
            if change == "no document":
                d.edit.parent = d.root
            elif change == "iframe":
                frame = node(50030, (88,), parent=d.document)
                frame.GetRuntimeId = lambda: frame.identity
                d.edit.parent = frame
            elif change == "hidden":
                d.document.CurrentIsOffscreen = True
            elif change == "masked":
                d.document.CurrentIsPassword = True
            elif change == "other process":
                d.document.CurrentProcessId = 99
            elif change == "cycle":
                d.edit.parent = d.edit
            elif change == "two focused":
                d.document.CurrentHasKeyboardFocus = True
            with self.subTest(change=change), self.assertRaises(Refused):
                d.execute()
            self.assertEqual(d.events, [])
            d.reader.SetValue.assert_not_called()

    def test_authorization_is_invalid_if_the_document_or_edit_changes(self):
        for attr in ("root", "document", "edit"):
            d = Desktop(web=True)
            token = d.select()
            getattr(d, attr).identity = (99,)
            with self.subTest(attr=attr), self.assertRaises(Refused):
                d.execute(token)
            self.assertFalse(d.events)
            d.reader.SetValue.assert_not_called()

    def test_restored_edge_still_requires_focus_inside_a_safe_page(self):
        d = Desktop(web=True, minimized=True)
        token = d.select()
        self.assertFalse(d.events)
        d.after_restore = lambda: setattr(d.edit, "CurrentHasKeyboardFocus", True)
        d.execute(token)
        self.assertEqual(d.events, [("restore", 44, 11)])
        d.reader.SetValue.assert_called_once_with(d.args["text"])

        d = Desktop(web=True, minimized=True)
        token = d.select()

        def wrong_focus():
            d.edit.CurrentHasKeyboardFocus = True
            d.edit.parent = d.root

        d.after_restore = wrong_focus
        with self.assertRaises(Refused):
            d.execute(token)
        self.assertEqual(d.events, [("restore", 44, 11)])
        d.edit.SetFocus.assert_not_called()
        d.reader.SetValue.assert_not_called()

    def test_no_overwrite_and_no_success_if_the_page_rewrites_the_value(self):
        d = Desktop(web=True)
        d.reader.CurrentValue = "已有文字"
        with self.assertRaisesRegex(Refused, "已有内容"):
            d.execute()
        self.assertFalse(d.events)
        d.reader.SetValue.assert_not_called()
        d.reader.CurrentValue = ""
        d.reader.SetValue.side_effect = lambda _: setattr(d.reader, "CurrentValue", "变更")
        with self.assertRaisesRegex(Refused, "核对输入框"):
            d.execute()
        d.reader.SetValue.assert_called_once_with(d.args["text"])
        self.assertFalse(d.events)
