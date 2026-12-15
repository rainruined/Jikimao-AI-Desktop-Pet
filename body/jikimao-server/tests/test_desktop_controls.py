"""All tests use fabricated windows, images and in-memory adapters. No real HID or network."""
import asyncio
from contextlib import asynccontextmanager, ExitStack, nullcontext
import ctypes
from dataclasses import replace
import json
import os
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import zlib

from jikimao_server import companion_desktop as controls
from jikimao_server.companion_open import ActionFailure
from jikimao_server.desktop_controls import policy, vision, win32
from jikimao_server.model_policy import GEMINI_API


def window(**kw):
    return replace(policy.Window(
        hwnd=18, pid=200, created="987", path=r"D:\Fake\notepad++.exe", title="hidden-personal-title",
        kind="Notepad++", focus=19, focus_kind="Scintilla", rect=(10, 10, 110, 70),
        screen=(200, 100), protected=False,
    ), **kw)


def picture():
    return vision.Frame(100, 60, b"".join(bytes((x, y, 100, 0)) for y in range(60) for x in range(100)))


class Fake:
    def __init__(self):
        self.win = window()
        self.pointer = (25, 25)
        self.events = []
        self.clip = "仅用于测试"
        self.idle = Mock()
        self.visible = Mock(return_value=True)
        self.frame = picture()

    def current(self):
        return self.win

    def screen(self):
        return self.win.screen

    def cursor(self):
        return self.pointer

    def programs(self):
        return [(True, self.win.exe), (False, "vlc.exe")]

    def _row(self):
        return {
            "hwnd": self.win.hwnd, "pid": self.win.pid, "title": self.win.title,
            "exe": self.win.exe, "app": self.win.app, "cls": self.win.kind,
            "is_foreground": True, "minimized": False,
        }

    def visible_windows(self):
        return [self._row()] if self.win.allowed() else []

    def find_windows(self, query):
        q = policy._fold(query).removesuffix(".exe")
        aliases = set(policy._ALIASES.get(q, (q,))) | {q}
        row = self._row()
        if row["app"] in aliases or q in policy._fold(row["title"]) or q in row["app"]:
            return [row]
        return []

    def find_window(self, query):
        found = self.find_windows(query)
        return found[0] if found else None

    def focus_window(self, hwnd):
        return hwnd == self.win.hwnd

    def post_close(self, hwnd):
        self.events.append(("close", hwnd, False))

    def force_kill_pid(self, pid, app=""):
        self.events.append(("force_kill", pid, app))

    def paste_text(self, value, *, before_send=None):
        if before_send is not None:
            before_send()
        self.text(value)

    def clipboard(self):
        self.events.append("clipboard")
        return self.clip

    def text(self, text):
        self.events.append(("text", text))

    def combo(self, keys, *, before_send=None):
        if before_send is not None:
            before_send()
        self.events.append(("keys", keys))

    def close(self, win, force, guard):
        guard()
        self.events.append(("close", win.hwnd, force))

    def move(self, point):
        self.events.append(("move", point))
        self.pointer = point

    def click(self, flags):
        self.events.append(("click", flags))

    def wheel(self, steps):
        self.events.append(("wheel", steps))

    def capture(self, win):
        self.events.append("frame")
        return self.frame

    def colors(self, win, points):
        return [self.frame.rgb(x - 10, y - 10) for x, y in points]


class DesktopControlsTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.d = Fake()
        stack.enter_context(patch.object(controls, "_device", side_effect=lambda: nullcontext(self.d)))
        stack.enter_context(patch.object(vision, "background_client", side_effect=AssertionError("offline")))
        self.token = controls.target_token()

    async def call(self, name, args=None, **kw):
        options = dict(base_url=GEMINI_API, model="gemini-fiction", api_key="test-credential",
                       expected_token=self.token)
        options.update(kw)
        return await controls.invoke(name, args or {}, **options)

    async def test_private_foreground_and_listing(self):
        self.assertEqual(controls.target_label(), "notepad++.exe")
        self.assertEqual(len(self.token), 64)
        self.assertNotIn("hidden", self.token)
        result = await self.call("list_open_windows")
        self.assertIn("【前台】notepad++.exe", result)
        self.assertIn("vlc.exe", result)
        self.assertNotIn(self.d.win.title, result)
        self.assertNotIn("Fake", result)
        info = await self.call("get_screen_info")
        self.assertIn("200×100", info)
        self.assertIn("(25, 25)", info)
        self.assertFalse(self.d.events)
        self.d.win = window(protected=True)
        self.assertEqual(controls.target_label(), "")
        self.assertEqual(controls.target_token(), "")

    async def test_controls_reject_untrusted_flags_and_invalid_arguments(self):
        bad = [
            ("other", {}), ("get_screen_info", {"allow_force": True}),
            ("close_app", {"name": "current", "force": 1}),
            ("read_clipboard", {"expected_token": self.token}),
            ("type_text", {"text": "123", "send": "true"}),
            ("type_text", {"text": "a", "send_key": "win+r"}),
            ("type_text", {"text": "hi", "window_title": "QQ"}),
            ("press_hotkey", {"keys": "cmd"}), ("press_hotkey", {"keys": "alt+f4"}),
            ("press_hotkey", {"keys": "win+r"}), ("press_hotkey", {"keys": "ctrl+shift+esc"}),
            ("mouse_click", {"x": True, "y": 10}),
            ("mouse_click", {"x": 50, "y": 50, "clicks": 3}),
            ("mouse_click", {"x": 50, "y": 50, "button": "extra"}),
            ("mouse_move", {"x": -1, "y": 10}), ("mouse_move", {"x": 10, "y": 1001}),
            ("mouse_move", {"x": 1.2, "y": 12, "coord_mode": "pixel"}),
            ("mouse_move", {"x": float("inf"), "y": 2}), ("mouse_move", {"x": 50, "y": float("nan")}),
            ("mouse_scroll", {"delta": 3, "x": 30}), ("mouse_scroll", {"delta": 21}),
            ("mouse_scroll", {"delta": True}), ("mouse_scroll", {"delta": 0}),
            ("media_control", {"action": "lock"}), ("media_control", {"action": "mute", "steps": 11}),
            ("click_on_screen", {"target": "播放", "allow_capture": True}),
            ("click_on_screen", {"target": "删除全部文件"}), ("click_on_screen", {"target": "确认支付"}),
        ]
        for name, args in bad:
            with self.subTest(name=name, args=args):
                self.assertIsInstance(await self.call(name, args, allow_capture=True), ActionFailure)
        self.assertFalse(self.d.events)

    async def test_restricted_target_and_snapshot_change_stop_input(self):
        q = {"text": "こんにちは"}
        # Protected OS services, password managers, UAC dialogs, shell chrome and the pet itself stay blocked.
        for changes in (
            {"path": r"D:\Fake\jikimao-pet.exe"}, {"path": r"D:\Fake\taskmgr.exe"},
            {"path": r"D:\Fake\regedit.exe"}, {"path": r"D:\Fake\1password.exe"},
            {"path": r"D:\Fake\bitwarden.exe"}, {"title": "KeePass Vault"},
            {"title": "User Account Control"}, {"protected": True}, {"kind": "Shell_TrayWnd"},
        ):
            with self.subTest(changes=changes):
                self.d.win = window(**changes)
                self.assertIsInstance(await self.call("type_text", q, expected_token=self.d.win.token), ActionFailure)
        # Mouse/pointer actions still require a matching expected_token snapshot.
        self.d.win = window(hwnd=111)
        self.assertIsInstance(await self.call("mouse_click", {"x": 50, "y": 50}), ActionFailure)
        self.d.win = window()
        self.assertFalse(self.d.events)

    async def test_input_is_unicode_only_and_send_is_separate(self):
        text = "你好、さくら 🌙"
        result = await self.call("type_text", {"text": text, "window_title": "Notepad++"})
        self.assertNotIsInstance(result, ActionFailure)
        self.assertEqual(self.d.events, [("text", text)])
        self.d.events.clear()
        await self.call("type_text", {"text": text, "send": True, "send_key": "ctrl+enter"})
        self.assertEqual(self.d.events, [("text", text), ("keys", (17, 13))])
        await self.call("press_hotkey", {"keys": "Ctrl+A"})
        self.assertEqual(self.d.events[-1], ("keys", (17, 65)))

    async def test_no_hidden_returns_commands_or_credentials(self):
        for value in ("", "x\0", "x" * 4001):
            self.assertIsInstance(await self.call("type_text", {"text": value}), ActionFailure)
        # Multi-line text and browsers/editors are supported under open universal typing
        self.d.win = window(path=r"D:\Browser\chrome.exe")
        res = await self.call("type_text", {"text": "line1\nline2", "send": True},
                              expected_token=self.d.win.token)
        self.assertNotIsInstance(res, ActionFailure)
        self.assertEqual(self.d.events, [("text", "line1\nline2"), ("keys", (13,))])

    async def test_focus_drift_after_input_blocks_remaining_text_and_enter(self):
        def changed(value):
            self.d.events.append(("text", value))
            self.d.win = window(focus=20)
        self.d.text = changed
        for n in (1, 200):
            self.d.events.clear()
            self.d.win = window()
            result = await self.call("type_text", {"text": "文" * n, "send": True})
            self.assertIsInstance(result, ActionFailure)
            self.assertEqual(self.d.events, [("text", "文" * n)])

    async def test_clipboard_text_bound_and_secret_refusal(self):
        self.d.clip = "文字" * 2000 + "尾部"
        result = await self.call("read_clipboard")
        self.assertIn("已截断", result)
        self.assertNotIn("尾部", result)
        self.d.clip = "Bearer testing-secret-value"
        result = await self.call("read_clipboard")
        self.assertIsInstance(result, ActionFailure)
        self.assertNotIn("secret-value", result)

    async def test_close_never_falls_back_to_force_or_an_unrelated_window(self):
        for args, allowed in (
            ({"name": "QQ"}, False), ({"name": "notepad++", "force": True}, False),
            ({"name": "当前窗口", "force": True}, True), ({"name": "notepad++", "force": True}, "true"),
        ):
            self.assertIsInstance(await self.call("close_app", args, allow_force=allowed), ActionFailure)
        self.assertFalse(self.d.events)
        await self.call("close_app", {"name": "当前窗口"})
        await self.call("close_app", {"name": "Notepad++.exe", "force": True}, allow_force=True)
        self.assertEqual(self.d.events, [("close", 18, False), ("close", 18, False), ("force_kill", 200, "notepad++")])
        self.d.win = window(path=r"D:\Fake\msedge.exe")
        self.assertIsInstance(await self.call("close_app", {"name": "Edge", "force": True},
                                              expected_token=self.d.win.token, allow_force=True), ActionFailure)
        self.assertEqual(len(self.d.events), 3)

    async def test_media_and_pointer_actions(self):
        await self.call("media_control", {"action": "volume_down"})
        await self.call("media_control", {"action": "next", "steps": 8})
        self.assertEqual(self.d.events, [("keys", (0xAE,)), ("keys", (0xAE,)), ("keys", (0xB0,))])
        self.d.events.clear()
        await self.call("mouse_move", {"x": 500, "y": 500})
        await self.call("mouse_scroll", {"delta": -5})
        await self.call("mouse_click", {"x": 40, "y": 30, "coord_mode": "pixel", "button": "right", "clicks": 2})
        self.assertEqual(self.d.events, [
            ("move", (100, 50)), ("wheel", -5), ("move", (40, 30)), ("click", (8, 16)), ("click", (8, 16)),
        ])

    async def test_click_cannot_reach_another_window_or_user_moved_cursor(self):
        for x, y in ((0, 0), (150, 50), (210, 25)):
            self.assertIsInstance(await self.call("mouse_click", {"x": x, "y": y, "coord_mode": "pixel"}),
                                  ActionFailure)
        self.d.visible.return_value = False
        self.assertIsInstance(await self.call("mouse_scroll", {"delta": -5}), ActionFailure)
        self.d.visible.return_value = True
        self.d.move = lambda point: setattr(self.d, "pointer", (point[0] + 1, point[1]))
        self.assertIsInstance(await self.call("mouse_click", {"x": 500, "y": 500}), ActionFailure)
        self.assertFalse(self.d.events)

    async def test_visual_consent_and_endpoint_are_checked_before_capture(self):
        for kw in (
            {}, {"allow_capture": 1}, {"allow_capture": True, "base_url": "http://127.0.0.1:8317/v1"},
            {"allow_capture": True, "base_url": "https://api.x.ai/v1"},
            {"allow_capture": True, "base_url": GEMINI_API + "?redirect=1"},
            {"allow_capture": True, "model": "grok"}, {"allow_capture": True, "api_key": ""},
        ):
            result = await self.call("click_on_screen", {"target": "播放按钮"}, **kw)
            self.assertIsInstance(result, ActionFailure)
        self.assertFalse(self.d.events)

    def _http(self, raw, *, before=lambda: None, after=lambda: None):
        @asynccontextmanager
        async def fake(url, *, timeout, event_hooks):
            async def post(destination, **kwargs):
                before()
                await event_hooks["request"][0](None)
                self.d.events.append("uploaded")
                self.assertEqual(url, GEMINI_API + "/chat/completions")
                self.assertEqual(destination, url)
                self.assertFalse(kwargs["follow_redirects"])
                self.assertEqual(kwargs["headers"]["Authorization"], "Bearer test-credential")
                payload = json.dumps(kwargs["json"])
                self.assertNotIn("test-credential", payload)
                self.assertNotIn("hidden-personal-title", payload)
                self.assertIn("data:image/png;base64,", payload)
                after()
                return SimpleNamespace(status_code=200, json=lambda: {"choices": [{"message": {"content": raw}}]})
            yield SimpleNamespace(post=post)
        return patch.object(vision, "background_client", fake)

    good = '{"found":true,"safe":true,"ambiguous":false,"box_2d":[250,200,750,600]}'

    async def test_visual_click_one_upload_in_client_coordinates(self):
        with self._http(self.good):
            result = await self.call("click_on_screen", {"target": "播放按钮"}, allow_capture=True)
        self.assertNotIsInstance(result, ActionFailure)
        self.assertEqual(self.d.events, ["frame", "uploaded", ("move", (50, 40)), ("click", (2, 4))])

    async def test_stale_windows_and_invalid_grounding_stop_visual_click(self):
        def swapped():
            self.d.win = window(title="another tab")
        def moved():
            self.d.pointer = (27, 30)
        def changed():
            self.d.colors = lambda win, points: [(255, 255, 255)] * len(points)
        for kw, expected in (
            ({"before": swapped}, ["frame"]),
            ({"after": swapped}, ["frame", "uploaded"]),
            ({"after": moved}, ["frame", "uploaded"]),
            ({"after": changed}, ["frame", "uploaded"]),
        ):
            self.d = Fake()
            with self._http(self.good, **kw):
                out = await self.call("click_on_screen", {"target": "播放"}, allow_capture=True)
            self.assertIsInstance(out, ActionFailure)
            self.assertEqual(self.d.events, expected)
        invalid = [self.good.replace("true", '"true"', 1), self.good.replace("false", "true"),
                   self.good.replace("250", "-1"), self.good.replace("750", "1001"),
                   self.good.replace("600", "10"), self.good.replace("200", "null"),
                   self.good.replace("200", "true"), self.good.replace("250", "0").replace("750", "1000"),
                   self.good.replace('{"found":', '{"found":false,"found":'), "malformed test-credential"]
        for raw in invalid:
            self.d = Fake()
            with self._http(raw):
                out = await self.call("click_on_screen", {"target": "播放"}, allow_capture=True)
            self.assertIsInstance(out, ActionFailure)
            self.assertNotIn("test-credential", out)
            self.assertEqual(self.d.events, ["frame", "uploaded"])

    async def test_permission_revocation_before_upload_or_click(self):
        def revoke():
            nonlocal active
            active = False

        for phase in ("before", "after"):
            self.d = Fake()
            active = True
            with self._http(self.good, **{phase: revoke}):
                result = await self.call("click_on_screen", {"target": "播放"},
                                         allow_capture=True, still_allowed=lambda: active)
            self.assertIsInstance(result, ActionFailure)
            self.assertEqual(self.d.events, ["frame"] if phase == "before" else ["frame", "uploaded"])
        self.d.events.clear()
        self.assertIsInstance(await self.call("read_clipboard", still_allowed=lambda: False), ActionFailure)
        self.assertEqual(self.d.events, [])

    async def test_cancel_does_not_leave_a_queued_click(self):
        started = asyncio.Event()

        async def hold(*args):
            started.set()
            await asyncio.Event().wait()

        with patch.object(vision, "locate", hold):
            task = asyncio.create_task(self.call("click_on_screen", {"target": "播放"}, allow_capture=True))
            await asyncio.wait_for(started.wait(), 2)
            self.assertIsInstance(await self.call("type_text", {"text": "other window"}), ActionFailure)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.assertEqual(self.d.events, ["frame"])
        self.assertNotIsInstance(await self.call("media_control", {"action": "play_pause"}), ActionFailure)


class NativeBoundaryTests(unittest.TestCase):
    def test_native_input_arrays_and_png_colors(self):
        seq = win32._unicode("あ🌙")
        self.assertEqual(len(seq), 6)
        self.assertEqual([event.event.keyboard.flags for event in seq], [4, 6] * 3)
        units = b"".join(int(event.event.keyboard.scan).to_bytes(2, "little") for event in seq[::2])
        self.assertEqual(units.decode("utf-16-le"), "あ🌙")
        self.assertEqual([e.event.keyboard.vk for e in win32._combo((17, 13))], [17, 13, 13, 17])
        self.assertEqual(win32._mouse(0x800, -120).event.mouse.data, 2**32 - 120)
        if os.name == "nt":
            self.assertEqual(ctypes.sizeof(win32._Input), 40 if ctypes.sizeof(ctypes.c_void_p) == 8 else 28)
        frame = picture()
        data = frame.png()
        self.assertTrue(data.startswith(b"\x89PNG"))
        start = data.index(b"IDAT")
        length = int.from_bytes(data[start - 4:start], "big")
        scan = zlib.decompress(data[start + 4:start + 4 + length])
        self.assertEqual(scan[:7], bytes((0, 100, 0, 0, 100, 0, 1)))
        self.assertEqual(len(scan), 60 * (100 * 3 + 1))

    def test_partial_input_releases_only_the_outstanding_modifier(self):
        dev = object.__new__(win32.Windows)
        dev.idle = Mock()
        dev.user = Mock()
        dev.user.SendInput.side_effect = [3, 1]
        with self.assertRaises(policy.Refused):
            dev.combo((17, 13))
        self.assertEqual(dev.user.SendInput.call_count, 2)
        count, release, _ = dev.user.SendInput.call_args.args
        self.assertEqual(count, 1)
        self.assertEqual((release[0].event.keyboard.vk, release[0].event.keyboard.flags), (17, 2))

    def test_native_clipboard_only_reads_dummy_buffer_and_releases_handles(self):
        dev = object.__new__(win32.Windows)
        dev.user = Mock()
        dev.kernel = Mock()
        data = ctypes.create_string_buffer("假資料\0hidden".encode("utf-16-le"))
        dev.user.GetClipboardData.return_value = 33
        dev.kernel.GlobalLock.return_value = ctypes.addressof(data)
        dev.kernel.GlobalSize.return_value = ctypes.sizeof(data)
        self.assertEqual(dev.clipboard(), "假資料")
        dev.user.GetClipboardData.assert_called_once_with(13)
        dev.user.CloseClipboard.assert_called_once()
        dev.kernel.GlobalUnlock.assert_called_once()
        dev.kernel.GlobalLock.return_value = 0
        with self.assertRaises(policy.Refused):
            dev.clipboard()
        self.assertEqual(dev.user.CloseClipboard.call_count, 2)

    def test_force_uses_only_verified_process_handle_and_no_title_or_name_search(self):
        dev = object.__new__(win32.Windows)
        win = window()
        dev.current = Mock(return_value=win)
        dev._identity = Mock(return_value=(win.path, win.created))
        with patch.object(win32, "gui", Mock(), create=True) as gui, \
                patch.object(win32, "api", Mock(), create=True) as api, \
                patch.object(win32, "process", Mock(), create=True) as process:
            gui.EnumWindows.side_effect = lambda cb, _: cb(win.hwnd, None)
            gui.IsWindowVisible.return_value = True
            process.GetWindowThreadProcessId.return_value = (123, win.pid)
            dev.close(win, guard=Mock())
            gui.PostMessage.assert_called_once_with(18, 0x10, 0, 0)
            api.OpenProcess.assert_not_called()
            dev.close(win, force=True, guard=Mock())
            api.TerminateProcess.assert_called_once_with(api.OpenProcess.return_value, 1)
            api.OpenProcess.return_value.Close.assert_called_once()
            dev._identity.return_value = (win.path, "pid-reused")
            with self.assertRaises(policy.Refused):
                dev.close(win, force=True, guard=Mock())
            dev._identity.return_value = (win.path, win.created)
            gui.EnumWindows.side_effect = lambda cb, _: [cb(18, None), cb(83, None)]
            with self.assertRaises(policy.Refused):
                dev.close(win, force=True, guard=Mock())
            gui.EnumWindows.side_effect = lambda cb, _: cb(win.hwnd, None)
            with self.assertRaises(policy.Refused):
                dev.close(win, force=True, guard=Mock(side_effect=policy.Refused("撤销")))
            self.assertEqual(api.TerminateProcess.call_count, 1)
            self.assertEqual(api.OpenProcess.return_value.Close.call_count, 4)

    def test_client_capture_frees_only_dummy_gdi_resources_even_on_failure(self):
        win = window()
        data = ctypes.create_string_buffer(picture().raw)
        gdi, user = Mock(), Mock()
        gdi.CreateCompatibleDC.return_value = 101
        gdi.SelectObject.return_value = 102

        def dib(dc, header, mode, ptr, file, offset):
            ptr._obj.value = ctypes.addressof(data)
            return 103

        gdi.CreateDIBSection.side_effect = dib
        with patch.object(vision.c, "WinDLL", create=True, return_value=gdi):
            user.PrintWindow.return_value = 1
            image = vision.capture_client(user, win)
            self.assertEqual(image.raw, picture().raw)
            self.assertEqual(user.PrintWindow.call_args.args[0].value, win.hwnd)
            self.assertEqual(user.PrintWindow.call_args.args[2], 3)
            user.PrintWindow.return_value = 0
            with self.assertRaises(policy.Refused):
                vision.capture_client(user, win)
            self.assertEqual(gdi.DeleteObject.call_count, 2)
            self.assertEqual(gdi.DeleteDC.call_count, 2)
            self.assertEqual(gdi.SelectObject.call_count, 4)
            with self.assertRaises(policy.Refused):
                vision.capture_client(user, window(rect=(10, 10, 201, 70)))
            self.assertEqual(user.PrintWindow.call_count, 2)

    def test_elevation_ui_access_and_untrusted_user_session_fail_closed(self):
        token = Mock()
        token.__int__ = lambda self: 50
        security = SimpleNamespace(
            OpenProcessToken=Mock(return_value=token), GetTokenInformation=Mock(return_value=("same", 0)),
            TokenUser=1, TokenSessionId=12, TokenElevation=20, TokenUIAccess=26, ConvertSidToStringSid=str,
        )
        flags = {12: 3, 20: 0, 26: 0}

        def info(handle, code, value, size, written):
            value._obj.value = flags[code]
            written._obj.value = size
            return True

        with patch.object(win32, "security", security, create=True):
            self.assertEqual(win32._token_info(20, info), ("same", 3))
            for key in (20, 26):
                flags[key] = 1
                with self.assertRaises(policy.Refused):
                    win32._token_info(20, info)
                flags[key] = 0
            with self.assertRaises(policy.Refused):
                win32._token_info(20, lambda *args: 0)
        self.assertEqual(token.Close.call_count, 4)
