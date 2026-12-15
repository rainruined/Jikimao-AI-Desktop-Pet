"""Only synthetic sessions and observations. No audio capture or media commands."""
import asyncio
from contextlib import nullcontext
import json
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from jikimao_server import jikimao_watch_memory as watch, music_dance as cues
from jikimao_server.desktop_controls import music
from jikimao_server.memory_scope import bind_role
from jikimao_server.websocket_handler import WebSocketHandler


class MusicSources(unittest.TestCase):
    def test_player_identity(self):
        for sample in (r"C:\Programs\cloudmusic.exe", "CloudMusic", "网易云音乐",
                       "NetEase.CloudMusic_123!App", "qqmusic.exe",
                       "SpotifyAB.SpotifyMusic_123!Spotify", "foobar2000.exe"):
            self.assertTrue(music._player(sample), sample)
        for sample in ("chrome.exe", "PotPlayerMini64", "TTS", "notcloudmusic",
                       "cloudmusic.example", "bilibili", "msedge", "cloudmusic.exe.backup", "spotify_helper.exe", "qqmusic!Helper",
                       "cloudmusic_Chromium!Video", "chrome_123!spotify", "msedge.exe",
                       "PotPlayerMini64.exe", "firefox.exe", "vlc.exe", "electron.exe", None):
            self.assertFalse(music._player(sample), sample)

    def setUp(self):
        for change in (patch.object(music, "os", SimpleNamespace(name="nt")),
                       patch.object(music, "_recent_until", 0.0)):
            change.start()
            self.addCleanup(change.stop)

    def test_transport_is_read_only_and_pause_wins(self):
        browser = SimpleNamespace(source="Chrome", state=Mock(return_value="playing"))
        player = SimpleNamespace(source="CloudMusic.exe", state=Mock(return_value="playing"), send=Mock())
        duplicate = SimpleNamespace(source="NetEase.CloudMusic_123!App", state=Mock(return_value="paused"))
        sessions = [browser, player]
        output = music.PlayerOutput("netease", 42)
        with patch.object(music.smtc, "sessions", side_effect=lambda: nullcontext(sessions)), \
                patch.object(music, "_meter_playing", return_value=output) as meter:
            self.assertEqual(music.music_status(), output)
            player.state.assert_called_once_with(music_only=True)
            meter.assert_called_once_with({"netease"})
            for meter.return_value in (None, "playing", music.PlayerOutput("spotify", 55)):
                self.assertIsNone(music.music_status())
            meter.reset_mock()
            meter.return_value = output
            sessions.append(duplicate)
            self.assertIsNone(music.music_status())
            sessions.pop()
            player.state.return_value = "paused"
            self.assertIsNone(music.music_status())
            player.state.return_value = ""
            self.assertIsNone(music.music_status())
            player.state.side_effect = OSError
            self.assertIsNone(music.music_status())
            meter.assert_not_called()
            browser.state.assert_not_called()
            player.send.assert_not_called()

    def test_transport_accepts_only_explicit_music_and_playing(self):
        runtime = Mock()
        runtime.source.return_value = "CloudMusic.exe"
        session = music.smtc.Session(runtime, 101)
        output = music.PlayerOutput("netease", 42)
        with patch.object(music.smtc, "sessions", side_effect=lambda: nullcontext([session])), \
                patch.object(music, "_meter_playing", return_value=output) as meter:
            # GetPlaybackStatus, optional PlaybackType, its enum value.
            for values in ([4, None], [4, 123, 0], [4, 123, 2], [4, 123, 3], [5], [3], [4, 123, 1]):
                with patch.object(music.smtc, "_get", side_effect=values) as read:
                    self.assertEqual(music.music_status(), output if values == [4, 123, 1] else None, values)
                    self.assertEqual([call.args[1] for call in read.call_args_list], [7, 8, 6][:len(values)])
            meter.assert_called_once_with({"netease"})
        # Explicit play/pause controls remain usable for video too.
        with patch.object(music.smtc, "_get", return_value=4) as read:
            self.assertEqual(session.state(), "playing")
            self.assertEqual(read.call_count, 1)

    def test_silent_inactive_muted_or_wrong_session_fails(self):
        runtime = Mock()
        runtime.own.return_value = "devices"
        ole = Mock()
        ole.CoCreateInstance.return_value = 0
        levels = {("volume", 15): 0, ("volume", 9): .7, ("sessions", 3): 1,
                  ("session", 3): 1, ("meter", 3): .05, ("control", 14): 42,
                  ("app", 6): 0, ("app", 4): .7}

        def probe(allowed, overrides=None):
            runtime.obj.side_effect = ["device", "volume", "manager", "sessions",
                                       "session", "meter", "control", "app"]
            values = {**levels, **(overrides or {})}
            with patch.object(music.smtc, "_get", side_effect=lambda ptr, slot, tp: values[ptr, slot]):
                return music._meter_playing(allowed)

        with patch.object(music.c, "WinDLL", create=True, return_value=ole), \
                patch.object(music.smtc, "_Runtime", return_value=runtime), \
                patch.object(music, "_executable", return_value="CloudMusic64.exe"):
            self.assertEqual(probe({"netease"}), music.PlayerOutput("netease", 42))
            self.assertIsNone(probe({"spotify"}))
            for slot, value in ((("volume", 15), 1), (("volume", 9), 0), (("sessions", 3), 0),
                                (("session", 3), 0), (("meter", 3), 0), (("meter", 3), .0009),
                                (("meter", 3), 1.01), (("meter", 3), float("nan")),
                                (("control", 14), 0), (("app", 6), 1), (("app", 4), 0)):
                self.assertIsNone(probe({"netease"}, {slot: value}), (slot, value))

    def test_input_guard_does_not_need_smtc_or_dance_but_never_grants_motion(self):
        clock = SimpleNamespace(monotonic=Mock(return_value=11.0))
        with patch.object(music, "time", clock), \
                patch.object(music.smtc, "sessions", side_effect=OSError) as sessions, \
                patch.object(music, "_meter_playing", return_value=music.PlayerOutput("spotify", 55)) as meter:
            self.assertIsNone(music.music_status())
            meter.assert_not_called()
            self.assertTrue(music.playback_active())
            meter.assert_called_once_with(None)
            sessions.assert_called_once_with()
            meter.side_effect = OSError
            clock.monotonic.return_value = 12.9
            self.assertTrue(music.playback_active())
            self.assertIsNone(music.music_status())
            meter.assert_called_once_with(None)
            clock.monotonic.return_value = 13.1
            self.assertFalse(music.playback_active())
            self.assertEqual(meter.call_count, 2)

    def test_process_name_and_player_must_match(self):
        with patch.object(music, "_executable", return_value="CloudMusic64.exe") as exe:
            self.assertIsNone(music._active_player(0, {"netease"}))
            exe.assert_not_called()
            self.assertIsNone(music._active_player(42, {"spotify"}))
            self.assertEqual(music._active_player(42, {"netease"}), music.PlayerOutput("netease", 42))
            for exe.return_value in ("chrome.exe", "firefox.exe", "PotPlayerMini64.exe", "vlc.exe",
                                     "spotify_helper.exe", "Spotify", "QQMusic.exe.bak", "极其猫.exe", ""):
                self.assertIsNone(music._active_player(42, None), exe.return_value)

    def test_browser_and_video_sessions_are_never_music(self):
        sessions = [SimpleNamespace(source=source, state=Mock(return_value="playing"))
                    for source in ("Chrome", "msedge.exe", "PotPlayerMini64.exe", "VLC", "electron.exe")]
        with patch.object(music.smtc, "sessions", return_value=nullcontext(sessions)), \
                patch.object(music, "_meter_playing", return_value=music.PlayerOutput("spotify", 55)) as meter:
            self.assertIsNone(music.music_status())
            meter.assert_not_called()
        for session in sessions:
            session.state.assert_not_called()


class Signals(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.uid = "synthetic-dance-socket"
        self.role = "test-role"
        self.handler = WebSocketHandler(None)
        self.handler.client_contexts[self.uid] = SimpleNamespace(
            character_config=SimpleNamespace(conf_uid=self.role))
        self.signals = self.handler.music_dance
        self.events = []

        async def send(payload):
            self.events.append(json.loads(payload))

        self.ws = SimpleNamespace(send_text=send)
        sessions = patch.object(watch, "_sessions", {})
        sessions.start()
        self.addCleanup(sessions.stop)
        self.addAsyncCleanup(self.stop)

    async def stop(self):
        task = self.signals.task
        self.signals.remove(self.uid)
        if task:
            await asyncio.gather(task, return_exceptions=True)

    async def toggle(self, enabled):
        await self.handler._route_message(self.ws, self.uid, {
            "type": "music-dance-toggle", "enabled": enabled})

    async def subscribe(self):
        # Manually poll to control the clock; suppress automatic background checks.
        with patch.object(self.signals, "_run", new=asyncio.Event().wait):
            await self.toggle(True)

    def session(self):
        now = time.time()
        with bind_role(self.role):
            sess = watch._get_session(self.uid)
        sess.shared = sess.watching = True
        sess.started_at = sess.media_since = now - 30
        sess.last_active_media_at = sess.last_frame_at = now
        sess.confirmed_frames.append(now)
        sess.notes.append((now - 4, "18:00", "片头曲正在播放"))
        return sess

    async def test_no_poller_before_subscribing_duplicate_and_disable(self):
        await self.toggle("true")
        self.assertIsNone(self.signals.task)
        delays, ready = [], asyncio.Event()
        scheduler = Mock(wraps=asyncio)

        async def step(delay):
            delays.append(delay)
            if len(delays) == 4:
                ready.set()
                await asyncio.Event().wait()

        scheduler.sleep = step
        output = music.PlayerOutput("netease", 42)
        with patch.object(cues, "music_status", side_effect=[None, output, output, output]) as read, \
                patch.object(cues, "asyncio", scheduler):
            await self.toggle(True)
            task = self.signals.task
            await self.toggle(True)
            self.assertIs(task, self.signals.task)
            await asyncio.wait_for(ready.wait(), timeout=2)
            self.assertEqual(delays, [3.0, .75, .75, .75])
            self.assertEqual(self.events, [{"type": "music-dance-state", "active": True,
                                            "source": "player", "ttl_ms": 3000}])
            await self.toggle(False)
            await asyncio.gather(task, return_exceptions=True)
            self.assertFalse(self.events[-1]["active"])
            self.assertFalse(self.signals.listeners)
            self.assertIsNone(self.signals.task)
            self.assertEqual(read.call_count, 4)

    async def test_no_dance_until_same_executable_has_sustained_output(self):
        await self.subscribe()
        first = music.PlayerOutput("netease", 42)
        other = music.PlayerOutput("netease", 43)
        with patch.object(cues, "music_status", return_value=first) as probe:
            for sample in (first, first, "", first, first, other, first, first):
                probe.return_value = sample
                await self.signals._poll()
                self.assertFalse(self.events)
            self.signals._last_sample -= 5  # Wake from sleep.
            for _ in range(2):
                await self.signals._poll()
                self.assertFalse(self.events)
            await self.signals._poll()
            self.assertEqual(self.events, [{"type": "music-dance-state", "active": True,
                                            "source": "player", "ttl_ms": 3000}])
            self.signals.listeners[self.uid].issued -= 2.1
            await self.signals._poll()
            self.assertEqual(len(self.events), 2)
            probe.return_value = ""
            await self.signals._poll()
            self.assertEqual(self.events[-1], {"type": "music-dance-state", "active": False,
                                                "source": "", "ttl_ms": 0})

    async def test_video_opening_music_singing_and_system_peaks_cannot_grant_playback(self):
        sess = self.session()
        await self.subscribe()
        with patch.object(cues, "music_status", return_value="") as probe, \
                patch.object(watch.jikimao_desktop_audio, "touch", side_effect=AssertionError), \
                patch.object(watch.jikimao_desktop_audio, "peek_clip", side_effect=AssertionError):
            for scene in ("片头曲正在播放", "正在演唱", "片尾曲响起"):
                sess.notes.append((time.time(), "18:02", scene))
                for status in ("", "meter", "watch", "singing", "rhythm", "playing"):
                    probe.return_value = status
                    await self.signals._poll()
                    self.assertFalse(self.events)
            probe.return_value = music.PlayerOutput("netease", 42)
            for _ in range(3):
                await self.signals._poll()
            self.assertEqual(self.events[-1]["source"], "player")
            probe.return_value = ""
            await self.signals._poll()
            self.assertFalse(self.events[-1]["active"])
            self.assertTrue(sess.watching)
