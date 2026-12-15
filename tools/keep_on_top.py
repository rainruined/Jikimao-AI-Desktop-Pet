"""Observe full-screen transitions on Windows without taking input.

The pet is already a compact topmost window. On a real foreground/full-screen
transition, wait for the application to settle, then check whether it actually
covered the pet. Never focus, hook, resize or change another application.
"""

import ctypes
import ctypes.wintypes as wt
import sys
import threading
import time

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
dwmapi = ctypes.WinDLL("dwmapi")

EVENT_SYSTEM_FOREGROUND = 0x0003
EVENT_OBJECT_LOCATIONCHANGE = 0x800B
WINEVENT_OUTOFCONTEXT = 0x0000
OBJID_WINDOW = 0
CHILDID_SELF = 0
GA_ROOT = 2
HWND_TOPMOST = wt.HWND(-1)
WS_EX_NOACTIVATE = 0x08000000
GWL_EXSTYLE = -20
# NOSIZE | NOMOVE | NOACTIVATE | NOOWNERZORDER | ASYNCWINDOWPOS
SWP_FLAGS = 0x0001 | 0x0002 | 0x0010 | 0x0200 | 0x4000
GW_HWNDPREV = 3
MONITOR_DEFAULTTONEAREST = 2
WM_QUIT = 0x0012
DWMWA_CLOAKED = 14
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000

# 这些是 Windows 自己的界面（桌面、任务栏、开始菜单、搜索、输入法、通知、Alt+Tab……），
# 就算是全屏大小、就算在前台，也绝不去盖它们。
SYSTEM_CLASSES = {
    "Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd",
    "Windows.UI.Core.CoreWindow", "XamlExplorerHostIslandWindow", "MultitaskingViewFrame",
    "TaskSwitcherWnd", "ForegroundStaging", "NotifyIconOverflowWindow", "TopLevelWindowForOverflowXamlIsland",
    "LockScreenBackstopFrame", "ImmersiveLauncher", "ImmersiveSwitchList",
}
SYSTEM_EXES = {
    "explorer.exe", "searchhost.exe", "searchapp.exe", "startmenuexperiencehost.exe",
    "shellexperiencehost.exe", "shellhost.exe", "textinputhost.exe", "lockapp.exe",
}  # applicationframehost.exe 不排除：UWP 播放器（电影和电视）全屏时也要盖


class MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("rcMonitor", wt.RECT), ("rcWork", wt.RECT), ("dwFlags", wt.DWORD)]


WinEventProc = ctypes.WINFUNCTYPE(None, wt.HANDLE, wt.DWORD, wt.HWND, wt.LONG, wt.LONG, wt.DWORD, wt.DWORD)
user32.SetWinEventHook.restype = wt.HANDLE
user32.SetWinEventHook.argtypes = [wt.DWORD, wt.DWORD, wt.HMODULE, WinEventProc, wt.DWORD, wt.DWORD, wt.DWORD]
user32.GetWindowLongW.argtypes = [wt.HWND, ctypes.c_int]
user32.GetWindowLongW.restype = wt.LONG
user32.IsIconic.argtypes = [wt.HWND]
user32.SetWindowPos.argtypes = [wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.UINT]
user32.GetAncestor.restype = wt.HWND
user32.GetAncestor.argtypes = [wt.HWND, wt.UINT]
user32.GetForegroundWindow.restype = wt.HWND
user32.MonitorFromWindow.restype = wt.HANDLE
user32.MonitorFromWindow.argtypes = [wt.HWND, wt.DWORD]
user32.GetMonitorInfoW.argtypes = [wt.HANDLE, ctypes.POINTER(MONITORINFO)]
user32.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
user32.GetWindow.restype = wt.HWND
user32.GetWindow.argtypes = [wt.HWND, wt.UINT]
user32.IsWindow.argtypes = [wt.HWND]
user32.IsWindowVisible.argtypes = [wt.HWND]
user32.GetClassNameW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
user32.GetAsyncKeyState.restype = ctypes.c_short
kernel32.OpenProcess.restype = wt.HANDLE
kernel32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
kernel32.QueryFullProcessImageNameW.argtypes = [wt.HANDLE, wt.DWORD, wt.LPWSTR, ctypes.POINTER(wt.DWORD)]
kernel32.CloseHandle.argtypes = [wt.HANDLE]
dwmapi.DwmGetWindowAttribute.argtypes = [wt.HWND, wt.DWORD, ctypes.c_void_p, wt.DWORD]

LOG_PATH = None
LOG_MAX = 300


def hwnd_value(h):
    return h if isinstance(h, int) or h is None else h.value


def is_fullscreen(hwnd):
    """这个窗口是不是正好盖满它所在的那块屏幕（播放器全屏就是这样）。"""
    rect = wt.RECT()
    if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
        return False
    mi = MONITORINFO()
    mi.cbSize = ctypes.sizeof(MONITORINFO)
    mon = user32.MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST)
    if not mon or not user32.GetMonitorInfoW(mon, ctypes.byref(mi)):
        return False
    m = mi.rcMonitor
    # Per-monitor scale conversions can round the client edge by a pixel.
    return (rect.left <= m.left + 2 and rect.top <= m.top + 2
            and rect.right >= m.right - 2 and rect.bottom >= m.bottom - 2)


def class_name(hwnd):
    buf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, buf, 256)
    return buf.value


def window_pid(hwnd):
    pid = wt.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


def exe_name(hwnd):
    h = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, window_pid(hwnd))
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(520)
        n = wt.DWORD(520)
        if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)):
            return buf.value.rsplit("\\", 1)[-1].lower()
        return ""
    finally:
        kernel32.CloseHandle(h)


def is_cloaked(hwnd):
    v = wt.DWORD(0)
    return dwmapi.DwmGetWindowAttribute(hwnd, DWMWA_CLOAKED, ctypes.byref(v), ctypes.sizeof(v)) == 0 and v.value != 0


class Guard:
    def __init__(self, pet, log_path=None, *, pinned=True):
        self.pet = wt.HWND(pet)
        self.pet_pid = window_pid(self.pet) if user32.IsWindow(self.pet) else 0
        self.pinned = pinned
        self.fullscreen = None
        self.revision = 0
        self.lock = threading.RLock()
        self.thread_id = 0
        self.foreground = lambda: hwnd_value(user32.GetForegroundWindow())  # 测试里可替换
        self.log_path = log_path
        self.log_lines = 0
        if log_path:
            try:
                open(log_path, "w", encoding="utf-8").close()
            except OSError:
                self.log_path = None

    def log(self, text):
        if not self.log_path or self.log_lines >= LOG_MAX:
            return
        self.log_lines += 1
        try:
            with open(self.log_path, "a", encoding="utf-8") as fh:
                fh.write(time.strftime("%H:%M:%S ") + text + "\n")
        except OSError:
            pass

    def is_pet_above(self, other_hwnd):
        """检查桌宠在 Z 序里是不是已经排在 other_hwnd 上面了，已在上面就不重复刷 SetWindowPos。"""
        if not other_hwnd or other_hwnd == self.pet.value:
            return True
        cur = user32.GetWindow(wt.HWND(other_hwnd), GW_HWNDPREV)
        steps = 0
        while cur and steps < 200:
            if hwnd_value(cur) == self.pet.value:
                return True
            cur = user32.GetWindow(cur, GW_HWNDPREV)
            steps += 1
        # Incomplete enumeration is not evidence of occlusion.
        return bool(cur)

    def raise_pet(self):
        return bool(user32.SetWindowPos(self.pet, HWND_TOPMOST, 0, 0, 0, 0, SWP_FLAGS))

    def fullscreen_app(self, hwnd):
        """An ordinary, visible full-screen app on the same display as the pet."""
        if not hwnd or hwnd == self.pet.value:
            return None
        if hwnd_value(user32.GetAncestor(hwnd, GA_ROOT)) != hwnd or not user32.IsWindowVisible(hwnd):
            return None
        if (user32.IsIconic(hwnd) or not is_fullscreen(hwnd) or is_cloaked(hwnd)
                or user32.MonitorFromWindow(self.pet, MONITOR_DEFAULTTONEAREST)
                != user32.MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST)):
            return None
        cls = class_name(hwnd)
        if cls in SYSTEM_CLASSES:
            return None
        if self.pet_pid and window_pid(hwnd) == self.pet_pid:
            return None
        exe = exe_name(hwnd)
        if not exe or exe in SYSTEM_EXES:
            return None
        return True

    def on_event(self, _hook, event, hwnd, id_object, id_child, _thread, _time):
        if not user32.IsWindow(self.pet):  # 桌宠窗口没了：客户端已经退出
            user32.PostThreadMessageW(self.thread_id, WM_QUIT, 0, 0)
            return
        if event == EVENT_OBJECT_LOCATIONCHANGE and (id_object != OBJID_WINDOW or id_child != CHILDID_SELF):
            return  # 光标、输入法插入符之类的小对象
        fg = self.foreground()
        # 位置变化只关心前台窗口本身（播放器进全屏时它就是前台）；后台窗口变大变小不管
        if event == EVENT_OBJECT_LOCATIONCHANGE and hwnd != fg:
            return
        self.transition(fg)

    def transition(self, fg):
        # Called on foreground and geometry changes, never on a periodic timer.
        current = fg if self.fullscreen_app(fg) else None
        with self.lock:
            if current == self.fullscreen:
                return
            previous = self.fullscreen
            self.fullscreen = current
            self.revision += 1
            generation = self.revision
            if bool(current) != bool(previous):
                self.publish("FULLSCREEN", bool(current))
            if self.pinned and current:
                # Some apps promote the video surface *after* entering fullscreen.
                # Two bounded checks, including the late transition, then stop.
                for delay in (.28, 1.15):
                    self.defer(delay, current, generation)

    @staticmethod
    def publish(key, state):
        try:
            print(key, int(state), flush=True)
        except (OSError, ValueError):
            pass

    def defer(self, delay, hwnd, generation):
        timer = threading.Timer(delay, self.reconcile, args=(hwnd, generation))
        timer.daemon = True
        timer.start()

    def passive_pet(self):
        if (not user32.IsWindow(self.pet) or window_pid(self.pet) != self.pet_pid
                or user32.IsIconic(self.pet) or not user32.IsWindowVisible(self.pet)):
            return False
        style = user32.GetWindowLongW(self.pet, GWL_EXSTYLE)
        # WS_EX_TOPMOST may itself be lost during the transition. The
        # launch flag controls intent; never require the bit we are restoring.
        return bool(style & WS_EX_NOACTIVATE)

    def reconcile(self, hwnd, generation):
        with self.lock:
            if (not self.pinned or generation != self.revision or hwnd != self.fullscreen
                    or self.foreground() != hwnd or not self.fullscreen_app(hwnd)
                    or not self.passive_pet() or self.is_pet_above(hwnd)):
                return
            if self.foreground() == hwnd and self.passive_pet():
                self.raise_pet()

    def run(self):
        self.thread_id = kernel32.GetCurrentThreadId()
        proc = WinEventProc(self.on_event)  # 保持引用，不然回调会被回收
        hooks = [
            user32.SetWinEventHook(EVENT_SYSTEM_FOREGROUND, EVENT_SYSTEM_FOREGROUND, None, proc, 0, 0, WINEVENT_OUTOFCONTEXT),
            user32.SetWinEventHook(EVENT_OBJECT_LOCATIONCHANGE, EVENT_OBJECT_LOCATIONCHANGE, None, proc, 0, 0, WINEVENT_OUTOFCONTEXT),
        ]
        if not all(hooks):
            return 1
        self.log("启动，桌宠窗口 %s" % self.pet.value)
        self.transition(self.foreground())
        threading.Thread(target=self._gaze_watch_loop, daemon=True).start()
        msg = wt.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
        for h in hooks:
            user32.UnhookWinEvent(h)
        return 0

    def _gaze_watch_loop(self):
        """全局监听鼠标左右键按下/按住拖动状态，通知 Electron 驱动猫猫视线追踪鼠标。"""
        VK_LBUTTON = 0x01
        VK_RBUTTON = 0x02
        was_down = False
        modifier = False
        while user32.IsWindow(self.pet):
            try:
                # State only. Do not register a shortcut or consume key input.
                held = bool(user32.GetAsyncKeyState(0x11) & 0x8000 and
                            user32.GetAsyncKeyState(0x12) & 0x8000)
                if held != modifier:
                    self.publish("INTERACT", held)
                    modifier = held
                l_down = bool(user32.GetAsyncKeyState(VK_LBUTTON) & 0x8000)
                r_down = bool(user32.GetAsyncKeyState(VK_RBUTTON) & 0x8000)
                is_down = l_down or r_down
                if is_down:
                    sys.stdout.write("GAZE 1\n")
                    sys.stdout.flush()
                    was_down = True
                elif was_down:
                    sys.stdout.write("GAZE 0\n")
                    sys.stdout.flush()
                    was_down = False
            except Exception:
                break
            time.sleep(0.033)


def main():
    try:
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))  # 窗口和屏幕坐标统一用物理像素
    except (AttributeError, OSError):
        pass
    if len(sys.argv) < 2:
        return 2
    pet = int(sys.argv[1])
    if not user32.IsWindow(wt.HWND(pet)):
        return 3
    return Guard(pet, LOG_PATH, pinned="--unpinned" not in sys.argv[2:]).run()


if __name__ == "__main__":
    sys.exit(main())
