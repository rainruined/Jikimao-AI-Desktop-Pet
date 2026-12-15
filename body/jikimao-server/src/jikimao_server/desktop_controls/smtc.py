"""Small synchronous WinRT projection for Windows.Media.Control, used off-loop.

The shipped Python environment has pywin32 but no WinRT package. Keep all COM
references inside one MTA worker and release them before leaving that worker.
Only application IDs, playback state/type and timeline numbers are read, never media titles.
ABI source: Microsoft Windows SDK, Windows.Media.Control.h and Windows.Foundation.h.
"""
import ctypes as c
from contextlib import ExitStack, contextmanager
import time
from uuid import UUID

from .policy import Refused, require

_PTR = c.c_void_p
_I64 = c.c_int64
_MANAGER = "Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager"
_STATICS = "2050c4ee-11a0-57de-aed7-c97c70338245"
_ASYNC_INFO = "00000036-0000-0000-c000-000000000046"
_TICKS = 10_000_000
_EPOCH = 11644473600 * _TICKS
# Slots in IGlobalSystemMediaTransportControlsSession and its playback controls.
_ACTIONS = {
    "play": (10, 6), "pause": (11, 7), "next": (16, 12),
    "prev": (17, 13), "play_pause": (20, 16), "seek": (24, 20),
}


def _check(hr):
    if hr < 0:
        raise OSError("Windows media session is unavailable")


def _method(ptr, slot, *signature):
    table = c.cast(ptr, c.POINTER(c.POINTER(_PTR))).contents
    return c.WINFUNCTYPE(c.c_int32, _PTR, *signature)(table[slot])


def _get(ptr, slot, result_type, *args):
    result = result_type()
    call = _method(ptr, slot, *(type(a) for a in args), c.POINTER(result_type))
    _check(call(ptr, *args, c.byref(result)))
    return result.value


def _release(ptr):
    _method(ptr, 2)(ptr)


class _Runtime:
    def __init__(self, stack):
        self.stack = stack
        self.api = c.WinDLL("combase", winmode=0x800)  # LOAD_LIBRARY_SEARCH_SYSTEM32
        _check(self.api.RoInitialize(1))  # RO_INIT_MULTITHREADED
        stack.callback(self.api.RoUninitialize)
        self.api.WindowsGetStringRawBuffer.restype = _PTR

    def own(self, ptr):
        if not ptr:
            raise OSError("Missing WinRT interface")
        self.stack.callback(_release, ptr)
        return ptr

    def obj(self, ptr, slot, *args):
        return self.own(_get(ptr, slot, _PTR, *args))

    def factory(self):
        name, ptr = _PTR(), _PTR()
        _check(self.api.WindowsCreateString(c.c_wchar_p(_MANAGER), len(_MANAGER), c.byref(name)))
        try:
            _check(self.api.RoGetActivationFactory(name, UUID(_STATICS).bytes_le, c.byref(ptr)))
            return self.own(ptr.value)
        finally:
            self.api.WindowsDeleteString(name)

    def source(self, session):
        name = _PTR(_get(session, 6, _PTR))  # SourceAppUserModelId
        if not name:
            return ""
        try:
            length = c.c_uint32()
            data = self.api.WindowsGetStringRawBuffer(name, c.byref(length))
            return c.wstring_at(data, min(length.value, 512)) if data else ""
        finally:
            self.api.WindowsDeleteString(name)

    def wait(self, operation, *, boolean=False):
        # IAsyncInfo.get_Status and IAsyncOperation<T>.GetResults.
        info = self.obj(operation, 0, c.c_char_p(UUID(_ASYNC_INFO).bytes_le))
        end = time.monotonic() + 1.5
        while (status := _get(info, 7, c.c_int32)) == 0:
            if time.monotonic() >= end:
                raise Refused("媒体会话响应超时，请先核对播放状态。")
            time.sleep(0.01)
        if status != 1:
            raise OSError("WinRT operation failed")
        if boolean:
            return _get(operation, 8, c.c_bool)
        return self.obj(operation, 8)


@contextmanager
def sessions():
    with ExitStack() as stack:
        runtime = _Runtime(stack)
        manager = runtime.wait(runtime.obj(runtime.factory(), 6))  # RequestAsync
        vector = runtime.obj(manager, 7)  # GetSessions
        size = _get(vector, 7, c.c_uint32)
        require(size <= 48, "媒体会话过多，请先关闭多余播放器。")
        yield [Session(runtime, runtime.obj(vector, 6, c.c_uint32(i))) for i in range(size)]


def _destination(args, timeline, rate, now):
    start, end, minimum, maximum, position, updated = timeline
    start = max(0, start, minimum)
    if maximum > start:
        end = min(end, maximum) if end > start else maximum
    require(end > start, "这个媒体没有可跳转的播放进度。")
    if args["action"] == "seek_to":
        position = start + args["seconds"] * _TICKS
    else:
        # Position is a snapshot at LastUpdatedTime, sometimes many seconds old.
        if updated and 0 < rate <= 16:
            position += int(max(0, now - updated) * rate)
        delta = args["seconds"] * _TICKS
        position += delta if args["action"] == "seek_forward" else -delta
    return max(start, min(position, end))


class Session:
    """Never expose COM pointers, source identifiers or exceptions to a model."""
    def __init__(self, runtime, ptr):
        self.runtime = runtime
        self.ptr = ptr
        self.source = runtime.source(ptr)

    def state(self, *, music_only=False):
        info = self.runtime.obj(self.ptr, 9)  # GetPlaybackInfo
        state = {4: "playing", 5: "paused"}.get(_get(info, 7, c.c_int32), "")
        if music_only and state == "playing":
            # IReference<MediaPlaybackType>. Only an explicit Music (1)
            # authorizes a dance. Missing and Unknown (0) are inconclusive.
            kind = _get(info, 8, _PTR)
            if not kind or _get(self.runtime.own(kind), 6, c.c_int32) != 1:
                return ""
        return state

    def send(self, args, guard):
        info = self.runtime.obj(self.ptr, 9)
        controls = self.runtime.obj(info, 6)
        playing = _get(info, 7, c.c_int32) == 4
        seek = args["action"].startswith("seek_")
        method, flag = _ACTIONS["seek" if seek else args["action"]]
        require(_get(controls, flag, c.c_bool), "当前网页或播放器不支持这项媒体操作。")
        params = ()
        if seek:
            timeline = self.runtime.obj(self.ptr, 8)  # GetTimelineProperties
            values = tuple(_get(timeline, slot, _I64) for slot in range(6, 12))
            rate = 0.0
            if playing:
                optional = _get(info, 10, _PTR)  # IReference<double> PlaybackRate
                rate = _get(self.runtime.own(optional), 6, c.c_double) if optional else 1.0
            params = (_I64(_destination(args, values, rate, time.time_ns() // 100 + _EPOCH)),)
        guard()
        operation = self.runtime.obj(self.ptr, method, *params)
        require(self.runtime.wait(operation, boolean=True), "当前网页或播放器没有接受这项操作。")
