"""Desktop actions after owner-turn authorization in companion_tools.

Tool arguments never supply a token, screenshot consent, or permission to
terminate a process. All device calls are short, serialized and off-loop.
"""
import asyncio
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
import hmac
import threading
import time

from .companion_open import ActionFailure
from .desktop_controls import window_targets
from .desktop_controls.policy import (
    BUTTONS, MEDIA_KEYS, TARGETED, Refused, clipboard_text, require, screen_point, validate,
)

_busy = threading.Lock()
# Keep UI Automation and its COM apartment away from the default worker
# pool used by WinRT media sessions. The worker starts only on the first use.
_accessibility = ThreadPoolExecutor(max_workers=1, thread_name_prefix="desktop-ui")
BOUND_ACTIONS = frozenset({"browser_control", "list_open_windows"})


async def _worker(name, func, *args):
    if name not in BOUND_ACTIONS:
        return await asyncio.to_thread(func, *args)
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(_accessibility, copy_context().run, func, *args)


async def bind_target(name, args, guard):
    """Read only while the authorizing owner turn is still current."""
    cancelled = threading.Event()

    def current():
        return not cancelled.is_set() and guard()

    try:
        return await asyncio.wait_for(_worker(name, target_token, name, args, current), 8)
    finally:
        cancelled.set()


def _device():
    from .desktop_controls.win32 import Windows
    return Windows()


def target_token(name="", args=None, guard=lambda: True) -> str:
    """Bind a request to a specific local target, without activating it."""
    try:
        with _device() as device:
            if name == "close_app":
                return window_targets.resolve(device, validate(name, args), guard).token
            if name == "browser_control":
                from .desktop_controls import browser_windows
                return browser_windows.target_token(device, validate(name, args), guard)
            if name in {"type_text", "press_hotkey"}:
                from .desktop_controls import keyboard_target
                return keyboard_target.target_token(device, name, args, guard)
            win = device.current()
            return win.token if win.allowed() else ""
    except Refused:
        if name:
            raise
        return ""
    except Exception:
        return ""


def target_label() -> str:
    """Never send a window title, document name, path or chat recipient to the model."""
    try:
        with _device() as device:
            win = device.current()
            return win.exe if win.allowed() else ""
    except Exception:
        return ""


class _Action:
    def __init__(self, name, args, expected, still_allowed, chat_draft=None):
        self.chat_draft = chat_draft
        self.name = name
        self.args = args
        self.expected = expected
        self.still_allowed = still_allowed
        self.cancelled = threading.Event()

    def active(self):
        require(not self.cancelled.is_set(), "本次操作已取消。")
        if self.still_allowed is not None:
            require(self.still_allowed() is True, "会话或权限已变化，已停止本次操作。")

    def check(self, device):
        self.active()
        win = device.current()
        if self.expected:
            require(hmac.compare_digest(self.expected, win.token), "前台窗口或输入焦点已变化，本次操作已取消。")
        win.check(self.name, self.args)
        device.idle()
        self.active()
        return win

    def _mouse(self, device, point, *, move=True):
        x, y = point

        def check():
            win = self.check(device)
            left, top, right, bottom = win.rect
            require(0 <= x < win.screen[0] and 0 <= y < win.screen[1] and left <= x < right and top <= y < bottom
                    and device.visible(win, point), "坐标不在当前前台应用的可见客户区。")

        check()
        if move:
            device.move(point)
            if self.name == "mouse_move":
                require(device.cursor() == point, "鼠标未到指定位置。")
                return f"鼠标已移动到 ({x}, {y})。"
            time.sleep(0.035)
        for index in range(self.args.get("clicks", 1)):
            if index:
                time.sleep(0.06)
            check()
            require(device.cursor() == point, "鼠标已移动，已停止后续操作。")
            if self.name == "mouse_scroll":
                delta = self.args["delta"]
                device.wheel(delta)
                return f"已向{'上' if delta > 0 else '下'}滚动 {abs(delta)} 格。"
            device.click(BUTTONS[self.args["button"]])
        return f"已在 ({x}, {y}) 点击 {self.args['clicks']} 次。"

    def local(self):
        self.active()
        with _device() as device:
            if self.name == "read_clipboard":
                result = clipboard_text(device.clipboard())
                self.active()
                return result
            if self.name == "list_open_windows":
                programs = device.programs()
                self.active()
                sections = []
                if programs:
                    lines = []
                    for entry in programs[:25]:
                        if len(entry) == 3:
                            fg, title, exe = entry
                            lines.append(f"- {'【前台】' if fg else ''}{title}" + (f" ({exe})" if exe else ""))
                        else:
                            fg, exe = entry
                            lines.append(f"- {'【前台】' if fg else ''}{exe}")
                    sections.append("当前可见窗口：\n" + "\n".join(lines))
                try:
                    from .desktop_controls import browser_windows
                    tabs = browser_windows.list_tabs(device, guard=self.active)
                    if tabs and "没有打开的浏览器" not in tabs:
                        sections.append("浏览器标签页：\n" + tabs)
                except Exception:
                    pass
                return "\n\n".join(sections) if sections else "当前没有检测到可见的普通应用窗口。"
            if self.name == "get_screen_info":
                w, h = device.screen()
                x, y = device.cursor()
                self.active()
                where = (f"归一化 ({round(1000 * x / max(1, w - 1))}, {round(1000 * y / max(1, h - 1))})"
                         if 0 <= x < w and 0 <= y < h else "不在主屏内")
                return f"主屏幕 {w}×{h}，鼠标像素坐标 ({x}, {y})，{where}。"
            if self.name == "media_control":
                command = self.args["action"]
                system_volume = command in ("mute", "volume_down", "volume_up")
                if not system_volume and (self.args["target"] or command not in MEDIA_KEYS):
                    from .desktop_controls.transport import control
                    return control(device, self.args, self.active)
                count = self.args["steps"] if command.startswith("volume_") else 1
                for _ in range(count):
                    self.active()
                    device.combo((MEDIA_KEYS[command],))
                return f"已发送媒体键 {command}，共 {count} 次。"

            if self.name == "browser_control":
                from .desktop_controls import browser_windows
                return browser_windows.control(device, self.args, self.active, expected=self.expected)
            if self.name in {"type_text", "press_hotkey"}:
                from .desktop_controls import keyboard_target
                return keyboard_target.execute(device, self.name, self.args, self.expected, self.active,
                                               draft=self.chat_draft)
            if self.name == "close_app":
                return window_targets.close(device, self.args, self.active)
            win = self.check(device)
            if self.name == "mouse_scroll" and self.args["x"] == -1:
                return self._mouse(device, device.cursor(), move=False)
            return self._mouse(device, screen_point(self.args, win.screen))

    def _capture(self):
        with _device() as device:
            win = self.check(device)
            cursor = device.cursor()
            frame = device.capture(win)
            self.check(device)
            return cursor, frame, frame.png()

    def _still(self, device, cursor):
        win = self.check(device)
        require(cursor == device.cursor(), "识别期间鼠标已移动，已取消。")
        return win

    def _before_upload(self, cursor):
        with _device() as device:
            self._still(device, cursor)

    def _commit_click(self, cursor, frame, box):
        with _device() as device:
            win = self._still(device, cursor)
            point = frame.verify(device, win, box)
            self._still(device, cursor)
            return self._mouse(device, point)

    async def visual(self, base_url, api_key, model):
        from .desktop_controls import vision
        vision.validate_provider(base_url, api_key, model)
        cursor, frame, png = await asyncio.wait_for(asyncio.to_thread(self._capture), 5)

        async def before_send(_request):
            await asyncio.to_thread(self._before_upload, cursor)

        box = await asyncio.wait_for(
            vision.locate(self.args["target"], png, base_url, api_key, model, before_send), 20)
        return await asyncio.to_thread(self._commit_click, cursor, frame, box)


async def invoke(
    name: str, args: dict, *, base_url: str, api_key: str, model: str,
    expected_token: str = "", allow_capture: bool = False, allow_force: bool = False,
    still_allowed: Callable[[], bool] | None = None, chat_draft=None,
) -> str:
    """Execute only a validated, owner-authorized request. Never queue stale input."""
    try:
        values = validate(name, args)
        if values.get("force"):
            require(allow_force is True, "需要明确要求强制关闭。")
        if name == "click_on_screen":
            require(allow_capture is True, "本轮未请求视觉定位。")
        action = _Action(name, values, expected_token, still_allowed, chat_draft)
        require(_busy.acquire(blocking=False), "另一项桌面操作尚未结束。")
        try:
            if name == "click_on_screen":
                return await action.visual(base_url, api_key, model)
            return await _worker(name, action.local)
        finally:
            action.cancelled.set()
            _busy.release()
    except Refused as exc:
        return ActionFailure(str(exc))
    except (TimeoutError, asyncio.TimeoutError):
        return ActionFailure("桌面操作超时，已停止后续操作。")
    except Exception:
        # HTTP, API and Win32 exceptions may contain a secret or private data.
        return ActionFailure("桌面操作未完成，请检查窗口与本地设置，勿自动重试。")
