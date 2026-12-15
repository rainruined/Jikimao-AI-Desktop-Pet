"""Read-only playback check for optional reactions. Run on an MTA worker."""

from contextlib import ExitStack
import ctypes as c
import os
import time

from .desktop_controls import smtc
from .desktop_controls.music import _iid


_PEAK = .001  # -60 dBFS
_INTERVAL = .015
_READS = 9
_BUDGET = .280
_quiet_after = 0.0


def _render_meters(runtime, deadline):
    # mmdeviceapi.h: IMMDeviceEnumerator::EnumAudioEndpoints(eRender, DEVICE_STATE_ACTIVE).
    # The default endpoint alone misses players routed to another output.
    ole = c.WinDLL("ole32", winmode=0x800)
    devices = c.c_void_p()
    smtc._check(ole.CoCreateInstance(
        _iid("BCDE0395-E52F-467C-8E3D-C4579291692E"), None, 1,
        _iid("A95664D2-9614-4F35-A746-DE8DB63617E6"), c.byref(devices)))
    outputs = runtime.obj(runtime.own(devices.value), 3, c.c_int(0), c.c_uint32(1))
    count = smtc._get(outputs, 3, c.c_uint32)
    if not 1 <= count <= 32:
        raise OSError("Cannot check all render devices")
    meters = []
    for index in range(count):
        if time.monotonic() >= deadline:
            raise TimeoutError
        device = runtime.obj(outputs, 4, c.c_uint32(index))
        # IMMDevice::Activate(IAudioMeterInformation). No audio client or capture stream.
        meters.append(runtime.obj(device, 3, _iid("C02216F6-8C67-4B5B-9D00-D008E73E0064"),
                                  c.c_uint32(1), c.c_void_p()))
    return meters


def _media_idle(runtime, operation, deadline):
    # Poll RequestAsync with our shorter deadline. Read only PlaybackStatus,
    # skipping the Session wrapper which would also fetch an application ID.
    info = runtime.obj(operation, 0, _iid(smtc._ASYNC_INFO))
    while (status := smtc._get(info, 7, c.c_int32)) == 0:
        if time.monotonic() >= deadline:
            return False
        time.sleep(.005)
    if status != 1:
        return False
    manager = runtime.obj(operation, 8)
    sessions = runtime.obj(manager, 7)
    count = smtc._get(sessions, 7, c.c_uint32)
    if count > 48:
        return False
    for index in range(count):
        if time.monotonic() >= deadline:
            return False
        session = runtime.obj(sessions, 6, c.c_uint32(index))
        playback = runtime.obj(session, 9)
        # Closed, opened, stopped and paused are benign. Playing, changing or
        # unknown status block a reaction even during a silent part of a film.
        if smtc._get(playback, 7, c.c_int32) not in (0, 1, 3, 5):
            return False
    return True


def playback_quiet() -> bool:
    """Allow a reaction only after all outputs and playback states look quiet.

    The budget limits polling. Callers should also time out the worker in case
    a synchronous device driver call stalls.
    """
    global _quiet_after
    start = time.monotonic()
    if os.name != "nt" or start < _quiet_after:
        return False
    deadline = start + _BUDGET
    try:
        with ExitStack() as stack:
            runtime = smtc._Runtime(stack)
            meters = _render_meters(runtime, deadline)
            if not meters or time.monotonic() >= deadline:
                return False
            # Let the Windows media manager initialize while checking the meters.
            operation = runtime.obj(runtime.factory(), 6)
            for index in range(_READS):
                if index:
                    time.sleep(_INTERVAL)
                for meter in meters:
                    if time.monotonic() >= deadline:
                        return False
                    if not 0 <= smtc._get(meter, 3, c.c_float) < _PEAK:
                        # Carry a recent peak across brief gaps in non-SMTC playback.
                        _quiet_after = time.monotonic() + 1.0
                        return False
            if time.monotonic() >= deadline or not _media_idle(runtime, operation, deadline):
                return False
        return _quiet_after <= start and time.monotonic() < deadline
    except Exception:
        return False
