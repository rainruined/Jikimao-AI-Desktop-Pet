"""Simulated classic QQ / Edge UIA inspectors and universal keyboard execution."""
from contextlib import nullcontext
from dataclasses import replace
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from jikimao_server.desktop_controls import keyboard_fields as fields, keyboard_target as keyboard
from jikimao_server.desktop_controls import keyboard_uia as uia
from jikimao_server.desktop_controls.policy import Refused, Window, _ALIASES, _fold


def node(kind, identity, label="", parent=None):
    return SimpleNamespace(
        CurrentProcessId=22, CurrentControlType=kind, CurrentName=label, CurrentIsEnabled=True,
        CurrentIsOffscreen=False, CurrentIsPassword=False, CurrentHasKeyboardFocus=False,
        CurrentIsKeyboardFocusable=False, CurrentAutomationId="", CurrentClassName="",
        CurrentBoundingRectangle=SimpleNamespace(left=105, top=180, right=490, bottom=250),
        identity=identity, parent=parent,
    )


class Desktop:
    """Use the production UIA inspector over synthetic descendants and universal Win32 adapter."""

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

    def _row(self):
        return {
            "hwnd": self.win.hwnd, "pid": self.win.pid, "title": self.win.title,
            "exe": self.win.exe, "app": self.win.app, "cls": self.win.kind,
            "is_foreground": not self.origin, "minimized": self.iconic,
        }

    def visible_windows(self):
        return [self._row()]

    def find_window(self, query):
        q = _fold(query).removesuffix(".exe")
        aliases = set(_ALIASES.get(q, (q,))) | {q}
        row = self._row()
        if row["app"] in aliases or q in _fold(row["title"]) or q in row["app"]:
            return row
        return None

    def focus_window(self, hwnd):
        if hwnd != self.win.hwnd:
            return False
        if self.origin:
            self.events.append(("restore", self.origin, hwnd))
            self.origin = 0
            self.iconic = False
            self.after_restore()
        return True

    def current(self):
        if self.origin:
            raise Refused("桌宠在前台。")
        return self.win

    def paste_text(self, value, *, before_send=None):
        if before_send is not None:
            before_send()
        self.events.append(("type", value))
        self.reader.CurrentValue += value

    def combo(self, keys, *, before_send=None):
        if before_send is not None:
            before_send()
        self.events.append(("keys", keys))

    def execute(self, args=None):
        with patch.object(keyboard.time, "sleep"):
            return keyboard.execute(self, "type_text", args or self.args, "", lambda: True)


class ClassicQqTests(unittest.TestCase):
    def test_classic_qq_uia_inspector_and_universal_draft(self):
        d = Desktop()
        self.assertTrue(fields.classic_qq(d.win))
        self.assertFalse(fields.classic_qq(replace(d.win, kind="Chrome_WidgetWin_1")))
        self.assertFalse(fields.classic_qq(replace(d.win, path=r"D:\Fixture\other.exe")))
        field = d.probe.inspect(d.win, "")
        self.assertTrue(field.focused)
        self.assertEqual(field.identity, d.probe.inspect(d.win, d.win.title).identity)
        self.assertIn("未按回车", d.execute())
        self.assertEqual(d.events, [("type", d.args["text"])])
        d.button.Invoke.assert_not_called()

    def test_classic_qq_inspector_rejects_generic_captions_and_bad_controls(self):
        d = Desktop()
        for title in ("QQ", "腾讯QQ", "QQ主面板", "消息管理器", "QQ设置"):
            with self.subTest(title=title), self.assertRaises(Refused):
                d.probe.inspect(replace(d.win, title=title), "")
        for key, attr, bad in (
            ("edit", "CurrentIsPassword", True), ("edit", "CurrentIsOffscreen", True),
            ("edit", "CurrentIsEnabled", False), ("edit", "CurrentName", "搜索"),
            ("reader", "CurrentIsReadOnly", True),
        ):
            d = Desktop()
            setattr(getattr(d, key), attr, bad)
            with self.subTest(key=key, attr=attr), self.assertRaises(Refused):
                d.probe.inspect(d.win, "")

    def test_minimized_qq_restores_and_rechecks_window_before_typing(self):
        d = Desktop(minimized=True)
        self.assertIn("未按回车", d.execute())
        self.assertEqual(d.events, [("restore", 44, 11), ("type", d.args["text"])])
        # If window becomes protected/changed right after restore, typing is aborted.
        d2 = Desktop(minimized=True)
        d2.after_restore = lambda: setattr(d2, "win", replace(d2.win, protected=True))
        with self.assertRaises(Refused):
            d2.execute()
        self.assertEqual(d2.events, [("restore", 44, 11)])


class EdgeFieldTests(unittest.TestCase):
    def test_web_inspector_rechecks_live_edit_and_empty_value(self):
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

    def test_web_inspector_rejects_address_search_password_and_iframe(self):
        for attr, value in (
            ("CurrentName", "地址栏"), ("CurrentName", "Search"), ("CurrentAutomationId", "urlbar"),
            ("CurrentClassName", "OmniboxView"), ("CurrentIsPassword", True),
            ("CurrentIsOffscreen", True), ("CurrentIsEnabled", False),
        ):
            d = Desktop(web=True)
            setattr(d.edit, attr, value)
            with self.subTest(attr=attr, value=value), self.assertRaises(Refused):
                d.probe.inspect(d.win, "")

    def test_universal_typing_supports_edge_draft_and_send(self):
        d = Desktop(web=True)
        res = d.execute({"window_title": "Edge", "text": "hello\nworld", "send": True})
        self.assertIn("输入并发送", res)
        self.assertEqual(d.events, [("type", "hello\nworld"), ("keys", (13,))])
