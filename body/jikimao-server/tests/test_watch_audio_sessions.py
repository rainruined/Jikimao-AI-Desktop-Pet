"""Synthetic loopback samples only. No display, audio device, network or personal files."""
import asyncio
import base64
from collections import deque
from contextlib import ExitStack
import io
import time
from types import SimpleNamespace as NS
import unittest
from unittest.mock import AsyncMock, Mock, patch
import wave

import numpy as np

from jikimao_server import jikimao_desktop_audio as audio, jikimao_watch_memory as watch
from jikimao_server.agent.agents.basic_memory_agent import BasicMemoryAgent
from jikimao_server.agent.input_types import BatchInput, ImageData, ImageSource, TextData, TextSource
from jikimao_server.conversations import conversation_handler as conv
from jikimao_server.memory_scope import bind_role


class WatchAudioTests(unittest.IsolatedAsyncioTestCase):
    uid = "audio-test-1"
    now = 1000.

    def setUp(self):
        stack = self.stack = ExitStack()
        self.addCleanup(stack.close)
        use = stack.enter_context
        self.state = dict(thread=NS(is_alive=lambda: True), last_touch=0., generation=0,
                          play_end=0., cursors={})
        self.blocks = deque()
        use(patch.object(audio, "ENABLED", True))
        use(patch.object(audio, "_state", self.state))
        use(patch.object(audio, "_blocks", self.blocks))
        use(patch.object(audio, "_pet", deque()))
        clock = NS(time=lambda: self.now, monotonic=time.monotonic,
                   strftime=time.strftime, localtime=time.localtime)
        use(patch.object(audio, "time", clock))
        use(patch.object(watch, "time", clock))
        use(patch.object(watch, "ENABLED", True))
        use(patch.object(watch, "_sessions", {}))
        use(patch.object(watch, "_observer_loop", AsyncMock()))
        use(patch.object(watch, "_cast_allowed", return_value=False))
        use(patch.object(watch, "_get_foreground_window_title", return_value=""))
        use(patch.object(watch, "timeline_block", return_value=""))
        use(patch.object(watch.watch_parallel, "exclusion_filter", return_value=lambda _: False))
        use(patch.object(watch.jikimao_anime_memory, "schedule_record_session"))
        use(patch.object(watch.initiative, "watch_parallels", return_value="off"))
        self.agent = BasicMemoryAgent(llm=NS(chat_completion=Mock()), system="test", live2d_model=Mock())

    async def asyncTearDown(self):
        for _, uid in list(watch._sessions):
            watch.cleanup_client(uid)

    def start(self, uid=None):
        uid = uid or self.uid
        watch.start_watching(uid, shared=True)
        return watch._session(uid)

    def feed(self, value, seconds=2.):
        self.now += seconds
        self.blocks.append((self.now, np.full(int(audio.SR * seconds), value, np.float32)))

    def samples(self, blob):
        with wave.open(io.BytesIO(base64.b64decode(blob)), "rb") as wf:
            return np.frombuffer(wf.readframes(wf.getnframes()), dtype="<i2")

    def chat(self, uid=None, **meta):
        batch = BatchInput([TextData(TextSource.INPUT, "继续")],
                           images=[ImageData(ImageSource.SCREEN, "data:image/jpeg;base64,AA==", "image/jpeg")],
                           metadata=dict(client_uid=uid or self.uid, skip_memory=True, **meta))
        msg = self.agent._to_messages(batch, window=([], ""))[-1]
        return [p["input_audio"]["data"] for p in msg["content"] if p["type"] == "input_audio"]

    async def test_cut_inside_single_block_keeps_only_samples_after_episode_boundary(self):
        sess = self.start()
        watch._update_media(sess, "星邮局 第1集 - PotPlayer", self.now)
        self.now += 2
        watch._update_media(sess, "星邮局 第2集 - PotPlayer", self.now)
        self.assertEqual(sess.episode, 2)
        self.now += 2
        n = 2 * audio.SR
        self.blocks.append((self.now, np.r_[-.6 * np.ones(n), .6 * np.ones(n)]))
        # Repeated acknowledgements and same-title frames must not restart the floor.
        self.start()
        watch._update_media(sess, "星邮局 第2集 - PotPlayer", self.now)
        self.assertTrue(np.all(self.samples(self.chat()[0]) > 0))
        self.agent._commit_pending_chat_audio()
        self.assertEqual(self.chat(), [])
        observe = AsyncMock(return_value=("白猫递出信封", 1, "", ""))
        sess.pending_frames.append((self.now, "test-image", True))
        with patch.object(watch, "_call_observer_llm", observe):
            await watch._run_observe_tick(sess)
        played = self.samples(observe.await_args.kwargs["audio_b64"])
        self.assertEqual(len(played), n)
        self.assertTrue(np.all(played > 0))
        self.assertIsNone(audio.peek_clip(sess.watch_audio))

    async def test_clients_and_roles_do_not_share_positions_or_late_commits(self):
        old = self.start()
        old_chat, old_watch = old.chat_audio, old.watch_audio
        self.feed(-.6)
        with bind_role("second-role"):
            second = self.start("audio-test-2")
            self.assertEqual(self.chat("audio-test-2"), [])
        self.feed(.6)
        audio.commit_clip(old_watch, self.now)
        self.chat()
        self.agent._commit_pending_chat_audio()
        self.assertEqual(self.chat(), [])
        with bind_role("second-role"):
            self.assertEqual(self.chat(), [])
            self.assertTrue(np.all(self.samples(self.chat("audio-test-2")[0]) > 0))
            self.assertTrue(np.all(self.samples(audio.peek_clip(second.watch_audio)[0]) > 0))
            self.start()  # same socket changes role
            self.feed(-.6)
            audio.commit_clip(old_chat, self.now)
            audio.commit_clip(old_watch, self.now)
            self.assertIsNone(audio.peek_clip(old_watch))
            self.assertIsNone(audio.peek_clip(old_chat))
            self.assertTrue(np.all(self.samples(self.chat()[0]) < 0))
            watch.cleanup_client(self.uid)
            self.assertTrue(audio.peek_clip(second.watch_audio))
            self.assertFalse(self.state["cursors"])

    async def test_cancelled_thinking_turn_cannot_commit_new_chat_clip(self):
        sess = self.start()
        self.feed(-.6)
        first = sess.chat_audio
        ready, resume = asyncio.Event(), asyncio.Event()

        async def delayed():
            self.assertTrue(self.chat())
            ready.set()
            await resume.wait()
            self.agent._commit_pending_chat_audio()

        task = asyncio.create_task(delayed())
        await asyncio.wait_for(ready.wait(), timeout=2.)
        watch.stop_watching(self.uid)
        self.assertFalse(self.blocks)
        self.assertIsNone(watch.chat_audio_cursor(self.uid))
        self.start()
        self.feed(.6)
        self.assertTrue(np.all(self.samples(self.chat()[0]) > 0))
        resume.set()
        await task
        self.assertIsNone(first.end)
        self.assertTrue(audio.peek_clip(sess.chat_audio))
        self.agent._commit_pending_chat_audio()
        self.assertIsNone(audio.peek_clip(sess.chat_audio))
        self.assertTrue(audio.peek_clip(sess.watch_audio))

    async def test_switch_show_while_observer_is_running_discards_late_result(self):
        sess = self.start()
        watch._update_media(sess, "星邮局 第1集 - PotPlayer", self.now)
        self.feed(-.6)
        sess.pending_frames.append((self.now, "old", True))
        old = sess.watch_audio

        async def observe(**kwargs):
            self.assertTrue(np.all(self.samples(kwargs["audio_b64"]) < 0))
            watch._update_media(sess, "月光塔 第1集 - PotPlayer", self.now)
            self.feed(.6)
            return "上一部的情节", 4, "旧线索", ""

        with patch.object(watch, "_call_observer_llm", observe):
            await watch._run_observe_tick(sess)
        self.assertFalse(sess.notes)
        self.assertIsNone(old.end)
        self.assertTrue(np.all(self.samples(audio.peek_clip(sess.watch_audio)[0]) > 0))
        self.assertTrue(np.all(self.samples(self.chat()[0]) > 0))

    async def test_no_duplicate_or_unrelated_audio(self):
        self.start()
        self.feed(.6)
        self.assertEqual(self.chat(user_audio_b64="owner-audio"), ["owner-audio"])
        self.assertEqual(self.chat(speaker="stranger"), [])
        self.assertEqual(self.chat("not-sharing"), [])
        self.assertEqual(len(self.chat()), 1)
        watch.cleanup_client(self.uid)
        self.assertEqual(self.chat(), [])

    async def test_late_screen_in_mic_input_never_renews_loopback_but_still_filters(self):
        self.start()
        watch.stop_watching(self.uid)
        group = NS(get_client_group=lambda uid: None)
        gate = AsyncMock()
        with patch.object(conv, "_gate_watching_mic_input", gate), patch.object(audio, "touch") as touch:
            await conv.handle_conversation_trigger(
                "mic-audio-end", {"images": [{"source": "screen", "data": "old"}]},
                self.uid, NS(), AsyncMock(), {}, {}, group, {self.uid: np.ones(2000)}, {}, AsyncMock())
            await asyncio.sleep(0)
            touch.assert_not_called()
            gate.assert_awaited_once()
            self.assertTrue(gate.await_args.kwargs["watching_screen"])
        self.assertEqual(self.state["last_touch"], 0.)

    async def test_memory_disabled_or_unconfirmed_sharing_never_touches_the_recorder(self):
        with patch.object(audio, "touch") as touch:
            with patch.object(watch, "ENABLED", False):
                watch.start_watching(self.uid, shared=True)
            watch.push_frame(self.uid, "data:image/jpeg;base64,AA==")
            touch.assert_not_called()
            self.assertIsNone(watch.chat_audio_cursor(self.uid))
            self.start()
            touch.assert_called_once()

    async def test_stop_restart_while_capture_block_is_in_flight(self):
        # Simulate a real half-second WASAPI read which returns after a stop/start.
        self.start()
        observed = []
        recorder = Mock()
        device = Mock()
        device.recorder.return_value.__enter__ = Mock(return_value=recorder)
        device.recorder.return_value.__exit__ = Mock(return_value=False)

        def read(numframes):
            observed.append([float(data[0]) for _, data in self.blocks])
            self.now += numframes / audio.SR
            if len(observed) == 1:
                watch.stop_watching(self.uid)
                self.start()
                return np.full((numframes, 1), -.5, dtype=np.float32)
            if len(observed) >= 3:
                watch.stop_watching(self.uid)
            return np.full((numframes, 1), .5, dtype=np.float32)

        recorder.record.side_effect = read
        with (patch.dict("sys.modules", {"soundcard": NS()}),
              patch.object(audio, "_open_loopback", return_value=("fake", device)),
              patch.object(audio, "warnings")):
            audio._run()
        self.assertEqual(observed, [[], [], [.5]])
        self.assertFalse(self.blocks)

    async def test_timed_out_share_cannot_borrow_audio_kept_alive_by_another_client(self):
        old = self.start()
        cursor = old.chat_audio
        self.now += watch.STALE_WATCH_SEC + 1
        self.start("other-connection")
        self.feed(-.5)
        self.assertEqual(self.chat(), [])
        self.assertTrue(self.chat("other-connection"))
        self.start()
        self.assertIsNone(cursor.end)
        self.assertEqual(self.chat(), [])
        self.feed(.5)
        self.assertTrue(np.all(self.samples(self.chat()[0]) > 0))

    async def test_last_pause_stops_recording_and_next_episode_resumes_on_first_frame(self):
        sess = self.start()
        frame = "data:image/jpeg;base64,AA=="
        window = watch._get_foreground_window_title
        window.return_value = "星邮局 第1集 - PotPlayer"
        watch.push_frame(self.uid, frame)
        self.feed(-.5)
        old = sess.watch_audio
        watch.note_playback(self.uid, "pause")
        self.assertTrue(sess.playback.paused)
        self.assertTrue(watch.is_shared(self.uid))
        self.assertIsNone(old.end)
        self.assertFalse(self.blocks)
        self.assertFalse(self.state["last_touch"])
        watch.push_frame(self.uid, frame)
        self.assertFalse(self.state["last_touch"])
        self.assertIsNone(watch.chat_audio_cursor(self.uid))
        self.now += 5
        window.return_value = "星邮局 第2集 - PotPlayer"
        watch.push_frame(self.uid, frame)
        self.assertFalse(sess.playback.paused)
        self.assertEqual(sess.episode, 2)
        self.assertEqual(self.state["last_touch"], self.now)
        self.feed(.5)
        self.assertTrue(np.all(self.samples(self.chat()[0]) > 0))

    async def test_one_paused_connection_cannot_stop_or_borrow_another_clients_audio(self):
        first = self.start()
        second = self.start("other")
        self.feed(.5)
        watch.note_playback(self.uid, "pause")
        self.assertTrue(self.state["last_touch"])
        self.assertIsNone(first.watch_audio)
        self.assertTrue(audio.peek_clip(second.watch_audio))
        self.feed(-.5)
        watch.note_playback(self.uid, "play")
        self.assertFalse(self.chat())
        self.feed(.5)
        self.assertTrue(np.all(self.samples(self.chat()[0]) > 0))
        watch.note_playback(self.uid, "pause")
        watch.stop_watching("other")
        self.assertFalse(self.state["last_touch"])
        self.assertFalse(self.blocks)

    async def test_renewal_during_thread_retirement_starts_once_and_driver_errors_never_spin(self):
        # Inject a renewal just before the retiring worker acquires the final lock.
        state = self.state
        now = self.now

        class Handoff:
            def __enter__(self):
                state["last_touch"] = now

            def __exit__(self, *args):
                return False

        with (patch.dict("sys.modules", {"soundcard": NS()}),
              patch.object(audio, "warnings"),
              patch.object(audio, "_open_loopback", side_effect=RuntimeError("fake driver")),
              patch.object(audio, "_start_recorder_locked") as start):
            state["thread"] = audio.threading.current_thread()
            with patch.object(audio, "_lock", Handoff()):
                audio._run()
            start.assert_called_once()
            state["thread"] = audio.threading.current_thread()
            audio._run()
            self.assertEqual(start.call_count, 1)
            self.assertIsNone(state["thread"])
