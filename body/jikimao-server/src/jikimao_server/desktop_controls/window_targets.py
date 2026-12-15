"""Match and gently close normal application windows (preserving unsaved-work dialogs)."""
import time

from .policy import (
    Refused, _ALIASES, _BLOCKED_APPS, _CURRENT, _FORCE_APPS, _GROUPS, _NO_KILL_APPS, _fold, require,
)

_MISSING = "没有找到指定应用的可操作窗口。"
_MULTI = "这个应用有多个窗口，请指定第几个，或先选中要关的窗口。"
_CHANGED = "目标应用的窗口已变化，这次没有关闭。"

_EXTRA_APP_GROUPS = (
    ("vscode", "visual studio code", "code"),
    ("浏览器", "browser", "chrome", "msedge", "firefox", "brave", "vivaldi", "opera"),
    ("资源管理器", "文件资源管理器", "文件夹", "explorer"),
    ("终端", "terminal", "windowsterminal", "wt", "powershell", "pwsh", "cmd"),
    ("discord",), ("slack",), ("line",), ("whatsapp",), ("typora",), ("obsidian",),
    ("cursor",), ("sumatrapdf",), ("notepad++",), ("vlc",), ("mpv",), ("excel",),
    ("腾讯会议", "wemeet", "wemeetapp"), ("剪映", "capcut", "jianyingpro"),
)
_KNOWN_APP_EXES: dict[str, frozenset[str]] = {}
for _group in (*_GROUPS, *_EXTRA_APP_GROUPS):
    _folded = frozenset(_fold(name).removesuffix(".exe") for name in _group)
    for _key in _folded:
        _KNOWN_APP_EXES[_key] = _KNOWN_APP_EXES.get(_key, frozenset()) | _folded


def named_close(args):
    return not args.get("force") and _fold(args.get("name", "")) not in _CURRENT | {""}


def application_handles(device, *, classes=None, applications=None):
    """Enumerate normal top-level windows in Z order, including minimized ones."""
    import ctypes as c
    from ctypes import wintypes as wt
    import ntpath
    import win32api
    import win32gui as gui
    import win32process

    handles = []
    gui.EnumWindows(lambda hwnd, _: handles.append(hwnd) or True, None)
    dwm = c.WinDLL("dwmapi", winmode=0x800)
    for hwnd in handles:
        try:
            if not gui.IsWindowVisible(hwnd) or gui.GetWindow(hwnd, 4):
                continue
            kind = gui.GetClassName(hwnd).casefold()
            if classes and kind not in classes.values():
                continue
            if gui.GetWindowLong(hwnd, -20) & 0x08000080:
                continue  # WS_EX_NOACTIVATE / WS_EX_TOOLWINDOW
            cloaked = wt.DWORD()
            if (dwm.DwmGetWindowAttribute(wt.HWND(hwnd), 14, c.byref(cloaked), c.sizeof(cloaked)) < 0
                    or cloaked.value):
                continue
            pid = win32process.GetWindowThreadProcessId(hwnd)[1]
            proc = win32api.OpenProcess(0x1000, False, pid)
            try:
                buf, size = c.create_unicode_buffer(32768), wt.DWORD(32768)
                if not device.kernel.QueryFullProcessImageNameW(wt.HANDLE(int(proc)), 0, buf, c.byref(size)):
                    continue
                app = ntpath.basename(buf.value).casefold().removesuffix(".exe")
            finally:
                proc.Close()
            if classes and classes.get(app) != kind:
                continue
            if applications and app not in applications:
                continue
            yield hwnd, app, gui.IsWindowEnabled(hwnd)
        except (OSError, win32api.error):
            continue


def resolve(device, args, guard):
    """Resolve one matching window for legacy callers expecting a Window object."""
    name = _fold(args["name"]).removesuffix(".exe")
    wanted = set(_ALIASES.get(name, (name,)))
    require(name and not wanted.intersection(_BLOCKED_APPS), _MISSING)
    index = args.get("index", 0)
    require(guard() is not False, _CHANGED)
    scope = args.get("scope")
    matches, _ = _match_windows(device, args)
    require(matches, _MISSING)
    if index:
        require(1 <= index <= len(matches), _MISSING)
        chosen = matches[index - 1]
    else:
        chosen = matches[0]
    return device._window(chosen["hwnd"])


def _match_windows(device, args):
    raw_name = (args.get("name") or "").strip()
    low = _fold(raw_name).removesuffix(".exe")
    scope = args.get("scope") or ""
    exact_app = False
    if low in _CURRENT:
        wins = [w for w in device.visible_windows() if w["is_foreground"]]
        exact_app = True
    elif low.startswith("title="):
        title_q = low[6:].strip()
        wins = [w for w in device.visible_windows() if title_q and title_q in _fold(w["title"])]
    elif low in _KNOWN_APP_EXES:
        allowed_exes = _KNOWN_APP_EXES[low]
        wins = [w for w in device.find_windows(raw_name)
                if _fold(w["app"]).removesuffix(".exe") in allowed_exes]
        exact_app = True
    else:
        wins = device.find_windows(raw_name)
        exe_hits = [w for w in wins if _fold(w["app"]).removesuffix(".exe") == low]
        if exe_hits:
            wins = exe_hits
            exact_app = True
    if scope == "minimized":
        wins = [w for w in wins if w["minimized"]]
    elif scope == "background":
        wins = [w for w in wins if not w["is_foreground"]]
    wins = [w for w in wins if w["app"] not in _BLOCKED_APPS]
    return wins, exact_app


def close(device, args, guard):
    """Close matching normal window(s) via WM_CLOSE (or TerminateProcess if force=True)."""
    require(guard() is not False, "本次操作已取消。")
    matches, exact_app = _match_windows(device, args)
    require(matches, f"现在没有找到正在运行的「{args.get('name', '')}」窗口。")
    index = int(args.get("index") or 0)
    if index:
        require(1 <= index <= len(matches), f"只找到 {len(matches)} 个匹配窗口，没有第 {index} 个。")
        targets = [matches[index - 1]]
    else:
        distinct_apps = {w["app"] for w in matches}
        if len(distinct_apps) > 1 or (not exact_app and len(matches) > 1):
            listing = "、".join(f"{i}.{w['title'] or w['exe']}" for i, w in enumerate(matches[:5], 1))
            raise Refused(f"匹配到多个窗口（{listing}），请指定第几个或更具体的窗口名。")
        targets = matches

    force = bool(args.get("force"))
    if force:
        require(len(targets) == 1 and targets[0].get("is_foreground"),
                "强制关闭仅支持当前前台的唯一窗口，请先切换到目标窗口或使用普通关闭。")
        require(targets[0]["app"] in _FORCE_APPS and targets[0]["app"] not in _NO_KILL_APPS,
                "该应用不支持强制关闭，请使用普通关闭。")
    closed = []
    pids = []
    for w in targets:
        require(guard() is not False, "本次操作已取消。")
        device.post_close(w["hwnd"])
        closed.append(w["title"] or w["exe"])
        if force and w["pid"]:
            pids.append((w["pid"], w["app"]))

    if force and pids:
        time.sleep(0.25)
        for pid, app in dict.fromkeys(pids):
            try:
                device.force_kill_pid(pid, app)
            except Exception:
                pass

    summary = "、".join(dict.fromkeys(closed[:3]))
    if len(closed) > 3:
        summary += f" 等 {len(closed)} 个窗口"
    mode = "强制关闭" if force else "请求关闭"
    return f"已{mode}：{summary}" + ("" if force else "（如有未保存内容请留意保存提示）")
