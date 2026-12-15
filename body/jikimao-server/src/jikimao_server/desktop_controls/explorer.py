"""Read-only, bounded observation of the requested Explorer directory."""
import asyncio
from pathlib import PureWindowsPath
from time import monotonic, sleep


def _matching_window(shell, gui, target):
    for window in shell.Windows():
        try:
            hwnd = int(window.HWND)
            if (gui.GetClassName(hwnd) in ("CabinetWClass", "ExploreWClass")
                    and gui.IsWindowVisible(hwnd) and not gui.IsIconic(hwnd)
                    and PureWindowsPath(window.Document.Folder.Self.Path) == target):
                return True
        except Exception:
            # The user can navigate away or close a tab during enumeration.
            continue
    return False


def visible(path, current, seconds=1.8):
    """Never focus, reopen, or navigate any window during verification."""
    import pythoncom
    import win32gui
    from win32com.client.dynamic import Dispatch

    target = PureWindowsPath(path)
    deadline = monotonic() + seconds
    pythoncom.CoInitialize()
    try:
        shell = Dispatch("Shell.Application")
        while current():
            if _matching_window(shell, win32gui, target):
                return True
            if monotonic() >= deadline:
                break
            sleep(.1)
        return False
    finally:
        pythoncom.CoUninitialize()


async def verify(result, current):
    from .locations import FolderRequest
    if not isinstance(result, FolderRequest):
        return result
    try:
        if await asyncio.wait_for(asyncio.to_thread(visible, result.path, current), 2.2):
            return "已核对文件夹窗口。"
    except Exception:
        # COM may be unavailable, even when ShellExecute succeeded.
        pass
    return "未确认文件夹窗口。"
