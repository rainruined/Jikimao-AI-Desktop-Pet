"""Read-only Windows music status. No capture, media titles, transport or focus changes."""

from contextlib import ExitStack
import ctypes as c
import ntpath
import os
import re
import time
from typing import NamedTuple
from uuid import UUID

from . import smtc

# A browser, a generic video player and the desktop pet itself are never music
# evidence. Account for desktop executable names and packaged application IDs.
_PLAYERS = {
    "cloudmusic": "netease", "cloudmusic64": "netease", "netease.cloudmusic": "netease",
    "neteasecloudmusic": "netease", "neteasemusic": "netease", "网易云音乐": "netease",
    "qqmusic": "qqmusic", "tencent.qqmusic": "qqmusic",
    "kugou": "kugou", "kugoumusic": "kugou", "kuwomusic": "kuwo", "kwmusic": "kuwo",
    "spotify": "spotify", "spotifyab.spotifymusic": "spotify", "foobar2000": "foobar2000",
    "applemusic": "apple", "appleinc.applemusic": "apple", "musicbee": "musicbee",
    "aimp": "aimp", "tidal": "tidal",
}


def _player(source):
    if not isinstance(source, str):
        return ""
    name = ntpath.basename(source).casefold()
    # Unpack only a complete Windows package identity, never a helper or
    # similarly named executable (e.g. spotify_helper.exe).
    packaged = re.fullmatch(r"([a-z0-9]+(?:\.[a-z0-9]+)+)_[a-z0-9]+![a-z0-9.-]+", name)
    if packaged:
        return _PLAYERS.get(packaged[1], "")
    return _PLAYERS.get(name.removesuffix(".exe"), "")


class PlayerOutput(NamedTuple):
    """An active output belonging to one dedicated player. Stays on this PC."""
    player: str
    pid: int


def _executable(pid):
    # Query only the basename of an active output session, never a process list.
    kernel = c.WinDLL("kernel32", winmode=0x800)
    kernel.OpenProcess.restype = c.c_void_p
    handle = c.c_void_p(kernel.OpenProcess(0x1000, False, pid))
    if not handle:
        return ""
    try:
        path = c.create_unicode_buffer(4096)
        length = c.c_uint32(len(path))
        if kernel.QueryFullProcessImageNameW(handle, 0, path, c.byref(length)):
            return ntpath.basename(path.value)
        return ""
    finally:
        kernel.CloseHandle(handle)


def _iid(text):
    return c.c_char_p(UUID(text).bytes_le)


def _active_player(pid, allowed):
    # A Windows app ID and its executable can differ. Compare the canonical
    # player, then keep the PID private to verify continuity across samples.
    executable = _executable(pid) if pid else ""
    if executable.casefold().endswith(".exe"):
        player = _PLAYERS.get(executable[:-4].casefold())
        if player and (allowed is None or player in allowed):
            return PlayerOutput(player, pid)
    return None


def _audible(volume, mute_slot, level_slot):
    # BOOL is 32-bit. Zero, invalid or unreadable levels never authorize motion.
    return (smtc._get(volume, mute_slot, c.c_int32) == 0
            and 0.0 < smtc._get(volume, level_slot, c.c_float) <= 1.0)


def _meter_playing(allowed):
    """Only read levels, never audio samples. Check both the default render
    endpoint and the player session, as a peak can remain visible on mute.
    ABI slots from mmdeviceapi.h, audiopolicy.h, audioclient.h and endpointvolume.h.
    """
    with ExitStack() as stack:
        runtime = smtc._Runtime(stack)
        ole = c.WinDLL("ole32", winmode=0x800)
        devices = c.c_void_p()
        smtc._check(ole.CoCreateInstance(
            _iid("BCDE0395-E52F-467C-8E3D-C4579291692E"), None, 1,
            _iid("A95664D2-9614-4F35-A746-DE8DB63617E6"), c.byref(devices)))
        # IMMDeviceEnumerator::GetDefaultAudioEndpoint(eRender, eMultimedia)
        device = runtime.obj(runtime.own(devices.value), 4, c.c_int(0), c.c_int(1))
        # IAudioEndpointVolume::GetMute and GetMasterVolumeLevelScalar
        volume = runtime.obj(device, 3, _iid("5CDF2C82-841E-4546-9722-0CF74078229A"),
                             c.c_uint32(1), c.c_void_p())
        if not _audible(volume, 15, 9):
            return None
        manager = runtime.obj(device, 3, _iid("77AA99A0-1BD6-484F-8BC7-2C654C9A9B6F"),
                              c.c_uint32(1), c.c_void_p())
        sessions = runtime.obj(manager, 5)
        count = smtc._get(sessions, 3, c.c_int)
        for i in range(min(count, 64)):
            try:
                session = runtime.obj(sessions, 4, c.c_int(i))
                if smtc._get(session, 3, c.c_int) != 1:  # AudioSessionStateActive
                    continue
                meter = runtime.obj(session, 0, _iid("C02216F6-8C67-4B5B-9D00-D008E73E0064"))
                if not .001 < smtc._get(meter, 3, c.c_float) <= 1.0:
                    continue
                control = runtime.obj(session, 0, _iid("BFB7FF88-7239-4FC9-8FA2-07C950BE9C6D"))
                pid = smtc._get(control, 14, c.c_uint32)  # IAudioSessionControl2::GetProcessId
                output = _active_player(pid, allowed)
                if not output:
                    continue
                # ISimpleAudioVolume::GetMute and GetMasterVolume
                app = runtime.obj(session, 0, _iid("87CE5498-68D6-44E5-9215-6DA47EF883D8"))
                if _audible(app, 6, 4):
                    return output
            except OSError:
                continue  # A session may have closed or may not expose its levels.
        return None


_recent_until = 0.0


def _output(allowed):
    global _recent_until
    result = _meter_playing(allowed)
    if (not isinstance(result, PlayerOutput) or not result.pid
            or result.player not in (_PLAYERS.values() if allowed is None else allowed)):
        return None
    _recent_until = time.monotonic() + 2.0
    return result


def playback_active() -> bool:
    """Input guard only. Call on a worker independently of dance subscriptions.

    Audible output from a dedicated player may be lyrics even if that player
    omits SMTC metadata. Bridge short pauses without keeping audio or titles.
    This deliberately broader signal never authorizes dancing.
    """
    if os.name != "nt":
        return False
    if time.monotonic() < _recent_until:
        return True
    try:
        return bool(_output(None))
    except Exception:
        return False


def music_status() -> PlayerOutput | None:
    """Strict dance sample. Never open the audio meter without confirmed music."""
    if os.name != "nt":
        return None
    playing, uncertain = set(), set()
    try:
        with smtc.sessions() as sessions:
            for session in sessions:
                player = _player(session.source)
                if not player:
                    continue
                try:
                    if session.state(music_only=True) == "playing":
                        playing.add(player)
                        continue
                except OSError:
                    pass
                uncertain.add(player)
        # SMTC has no process identifier. Conflicting sessions for the same
        # app cannot be attributed safely to that app's audible process.
        allowed = playing - uncertain
        return _output(allowed) if allowed else None
    except Exception:
        return None
