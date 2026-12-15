"""No GUI, account, network, microphone, model, playback or private memory."""
import asyncio
from contextlib import ExitStack
import json
import os
import time
import unittest
from unittest.mock import AsyncMock, patch

from jikimao_server import background_settings, initiative
from jikimao_server import jikimao_idle_peek as peek
from jikimao_server import jikimao_watch_memory as watch
from jikimao_server import websocket_handler as ws


class InitiativeTests(unittest.IsolatedAsyncioTestCase):
    uid = "offline-pet"

    def setUp(self):
        stack = self.stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch.dict(os.environ))
        for key in ("JIKIMAO_INITIATIVE", "JIKIMAO_WATCH_AUTO_CAST",
                    "JIKIMAO_WATCH_SPEAK_MIN_SEC", "JIKIMAO_WATCH_SPEAK_MAX_SEC"):
            os.environ.pop(key, None)
        self.settings = stack.enter_context(patch.object(background_settings, "_active", {}))
        stack.enter_context(patch.object(initiative, "_running", {}))
        stack.enter_context(patch.object(initiative, "_last", {}))
        stack.enter_context(patch.object(initiative, "_speech_version", 0))
        stack.enter_context(patch.object(initiative, "_cast_version", 0))
        stack.enter_context(patch.object(watch, "_sessions", {}))
        stack.enter_context(patch.object(peek, "_states", {}))
        stack.enter_context(patch.object(watch, "ENABLED", True))
        self.audio = stack.enter_context(patch.object(watch, "jikimao_desktop_audio"))
        self.audio.peek_clip.return_value = None
        stack.enter_context(patch.object(watch, "_get_foreground_window_title", return_value=""))
        stack.enter_context(patch.object(peek, "inspect_foreground_window", return_value=None))
        stack.enter_context(patch.object(watch.jikimao_anime_memory, "anime_memory_block", return_value=""))
        stack.enter_context(patch.object(watch.jikimao_anime_memory, "schedule_record_session"))
        self.socket = AsyncMock()
        self.handler = ws.WebSocketHandler(None)
        self.handler.client_connections[self.uid] = self.socket
        self.handler.client_contexts[self.uid] = object()

    async def asyncTearDown(self):
        watch.cleanup_client(self.uid)
        peek.cleanup_client(self.uid)

    def options(self, **kwargs):
        self.settings.update({"JIKIMAO_" + key.upper(): value for key, value in kwargs.items()})
        initiative.refresh_permissions()

    async def sharing(self):
        await self.handler._handle_jikimao_watch_state(self.socket, self.uid, {"on": True})
        sess = watch._session(self.uid)
        sess.last_conversation_at = time.time() - 300
        sess.last_interesting = 5
        sess.notes.append((time.time(), "12:01", "模拟名场面"))
        sess.last_frame_data = "data:image/jpeg;base64,fixture"
        return sess

    def test_low_default_activity_and_environment(self):
        self.assertEqual(initiative.mode(), "low")
        self.assertFalse(initiative.watch_due(49, 5))
        self.assertTrue(initiative.watch_due(50, 4))
        self.assertTrue(initiative.watch_due(71, 3, jitter=1.))
        self.assertTrue(initiative.watch_due(93, 2, jitter=1.))
        self.assertFalse(initiative.watch_due(600, 1))
        self.options(initiative="active")
        self.assertTrue(initiative.watch_due(50, 3))
        self.assertFalse(initiative.watch_due(60, 2, jitter=.5))
        self.assertTrue(initiative.watch_due(70, 2))
        self.assertFalse(initiative.watch_due(600, 1))
        os.environ["JIKIMAO_INITIATIVE"] = "quiet"
        self.assertFalse(initiative.watch_due(600, 5))
        self.assertFalse(initiative.available(self.uid, None))
        os.environ["JIKIMAO_INITIATIVE"] = "active"
        os.environ["JIKIMAO_WATCH_SPEAK_MIN_SEC"] = "90"
        self.assertFalse(initiative.watch_due(70, 5))
        self.assertTrue(initiative.watch_due(90, 5))

    async def test_quiet_keeps_authorized_observations_and_manual_conversation(self):
        self.options(initiative="quiet")
        sess = await self.sharing()
        await self.handler._handle_jikimao_watch_frame(
            self.socket, self.uid, {"image": "data:image/jpeg;base64,fixture"})
        with patch.object(watch, "_call_observer_llm", return_value=("过桥", 5, "转折", "")):
            await watch._run_observe_tick(sess)
        self.assertIn("过桥", sess.full_notes[-1])
        await watch._comment_tick(sess, time.time())
        self.socket.send_text.assert_not_awaited()
        with patch.object(ws, "handle_conversation_trigger", new=AsyncMock()) as run:
            for kind in ("text-input", "mic-audio-end", "ai-speak-signal"):
                await self.handler._handle_conversation_trigger(self.socket, self.uid, {"type": kind})
            self.assertEqual([c.kwargs["msg_type"] for c in run.await_args_list],
                             ["text-input", "mic-audio-end"])

    async def test_late_frames_cannot_start_or_restart_sharing(self):
        frame = {"image": "data:image/jpeg;base64,fixture"}
        for on in ("false", None, False):
            await self.handler._handle_jikimao_watch_state(self.socket, self.uid, {"on": on})
            await self.handler._handle_jikimao_watch_frame(self.socket, self.uid, frame)
        self.audio.touch.assert_not_called()
        sess = await self.sharing()
        await watch._comment_tick(sess, time.time())
        token = watch.pending_token(self.uid)
        self.assertTrue(token)
        await self.handler._handle_jikimao_watch_state(self.socket, self.uid, {"on": False})
        await self.handler._handle_jikimao_watch_frame(self.socket, self.uid, frame)
        self.assertFalse(watch.is_watching(self.uid))
        await self.sharing()
        self.assertFalse(watch.consume_comment(self.uid, token))

    async def test_one_reply_per_request_and_shared_cooldown(self):
        sess = await self.sharing()
        sess.is_busy_cb = lambda uid: True
        await watch._comment_tick(sess, time.time())
        self.socket.send_text.assert_not_awaited()
        sess.is_busy_cb = lambda uid: False
        await watch._comment_tick(sess, time.time())
        token = json.loads(self.socket.send_text.await_args.args[0])["token"]
        async def deliver(**_kwargs):
            task = asyncio.create_task(asyncio.sleep(0, result="いまの、見た？\n刚才看到了吗？"))
            self.handler.current_conversation_tasks[self.uid] = task
            return task

        with patch.object(ws, "handle_conversation_trigger", side_effect=deliver) as run:
            for value in (None, "other", token, token):
                await self.handler._handle_conversation_trigger(
                    self.socket, self.uid, {"type": "ai-speak-signal", "token": value})
            run.assert_awaited_once()
            await self.handler.current_conversation_tasks[self.uid]
            await asyncio.sleep(0)
            self.assertEqual(len(sess.cadence.recent), 1)
        watch.stop_watching(self.uid)
        st = peek.PeekState(client_uid=self.uid, enabled=True)
        peek._states[self.uid] = st
        self.assertFalse(peek._active(st, st.revision, initiative.version()))
        self.assertTrue(initiative.available("another-client", None))
        with patch.object(initiative.time, "monotonic", return_value=time.monotonic() + 181):
            self.assertTrue(peek._active(st, st.revision, initiative.version()))

    async def test_renderer_decline_prevents_old_frame_fallback_without_reserving(self):
        sess = await self.sharing()
        await watch._comment_tick(sess, time.time())
        token = watch.pending_token(self.uid)
        for value in ("not-current", token):
            await self.handler._handle_conversation_trigger(self.socket, self.uid, {
                "type":"ai-speak-signal", "token":value, "declined":True,
            })
            self.assertEqual(watch.pending_token(self.uid), token if value != token else "")
        self.assertFalse(watch.consume_comment(self.uid, token))
        self.assertTrue(initiative.available(self.uid, None))
        await watch._comment_tick(sess, time.time()+5)
        self.assertFalse(watch.pending_token(self.uid))
        await watch._comment_tick(sess, time.time()+16)
        self.assertTrue(watch.pending_token(self.uid))

    async def test_pending_comment_no_renewal_no_cooldown_after_busy_or_failed_attempt(self):
        sess = await self.sharing()
        sess.request_comment_cb = AsyncMock()
        now = time.time()
        before = sess.last_conversation_at
        await watch._comment_tick(sess, now)
        await watch._comment_tick(sess, now)
        sess.request_comment_cb.assert_awaited_once()
        token = watch.pending_token(self.uid)
        self.assertEqual(sess.last_conversation_at, before)
        with patch.object(watch.time, "monotonic", return_value=time.monotonic()+10):
            await watch._comment_tick(sess, now + 10)
            new = watch.pending_token(self.uid)
            self.assertTrue(new and new != token)
            self.assertFalse(watch.consume_comment(self.uid, token))
            self.assertTrue(watch.consume_comment(self.uid, new))
            active = watch.active_comment(self.uid, new)
            watch.finish_comment(self.uid, active, "")
        self.assertEqual(sess.last_conversation_at, before)
        self.assertTrue(initiative.available(self.uid, None))
        await watch._comment_tick(sess, now+15)
        self.assertFalse(watch.pending_token(self.uid))
        await watch._comment_tick(sess, now+25)
        self.assertTrue(watch.pending_token(self.uid))

    async def test_actual_websocket_automatic_turn_can_deliver_then_be_revoked(self):
        from jikimao_server.conversations import conversation_handler as conv
        from types import SimpleNamespace
        sess = await self.sharing()
        sess.pending_hook = "这回居然自己上场"
        self.handler.client_contexts[self.uid] = SimpleNamespace(
            system_config=SimpleNamespace(tool_prompts={}))
        self.handler.received_data_buffers[self.uid] = []
        forwarded = []
        async def speak(**kwargs):
            forwarded.append(kwargs["metadata"])
            return "今の、見た？\n刚才看见了吗？"
        with patch.object(conv, "process_single_conversation", side_effect=speak), \
                patch.object(conv.prompt_loader, "load_util", return_value="shot"), \
                patch.object(conv.jikimao_desktop_audio, "touch"):
            await watch._comment_tick(sess, time.time())
            request = {"type": "ai-speak-signal", "token": watch.pending_token(self.uid)}
            await self.handler._handle_conversation_trigger(self.socket, self.uid, request)
            await self.handler.current_conversation_tasks[self.uid]
            await asyncio.sleep(0)
            self.assertEqual(len(forwarded), 1)
            self.assertEqual(forwarded[0]["watch_hook"], "这回居然自己上场")
            self.assertTrue(forwarded[0]["proactive_speak"])
            self.assertIn("刚才看见了吗", watch.previous_comments(self.uid))
            self.assertFalse(initiative.available(self.uid, None))
            self.assertIsNone(sess.cadence.active)
            await self.handler._handle_conversation_trigger(self.socket, self.uid, request)
            self.assertEqual(len(forwarded), 1)

    async def test_late_observation_requires_new_motion_and_a_frame_to_recheck(self):
        from jikimao_server.watch_timing import topic
        for desc in ("片尾字幕正在滚动", "画面中是播放器的暂停菜单", "暂停画面显示菜单",
                     "广告时间还没结束", "正在播放片头曲", "当前是ED画面", "视频进入缓冲中"):
            self.assertFalse(topic(desc), desc)
        for desc in ("暂停了训练的男孩递给队友一瓶水", "片尾的反转让她想起了约定", "EDGAR 跌倒"):
            self.assertTrue(topic(desc), desc)
        sess = await self.sharing()
        sess.request_comment_cb = AsyncMock()
        now = time.time()
        sess.notes.clear()
        sess.notes.append((now-43, "12:00", "她把伞偷偷留在门边"))
        sess.pending_hook = "嘴硬心软"
        sess.last_active_media_at = now-10
        sess.last_frame_at = now-16
        sess.cadence.arrived = now-1
        await watch._comment_tick(sess, now)
        self.assertFalse(watch.pending_token(self.uid))
        sess.last_frame_at = now-10
        sess.cadence.arrived = now-20
        await watch._comment_tick(sess, now)
        self.assertFalse(watch.pending_token(self.uid))
        sess.cadence.arrived = now-1
        await watch._comment_tick(sess, now)
        self.assertTrue(watch.pending_token(self.uid))
        self.assertIn("最新の画面",watch.pop_pending_hook(self.uid))
        sess.pending_comment = None
        sess.notes[-1] = now-56, "12:00", "已经太旧"
        sess.cadence.arrived = now
        await watch._comment_tick(sess, now)
        self.assertFalse(watch.pending_token(self.uid))

    async def test_speech_pause_retracts_permission_without_ending_the_episode(self):
        sess = await self.sharing()
        sess.request_comment_cb = AsyncMock()
        await watch._comment_tick(sess, time.time())
        token = watch.pending_token(self.uid)
        self.assertTrue(token)
        before = watch.segment_token(self.uid)
        watch.note_playback(self.uid, "pause")
        self.assertTrue(sess.playback.paused)
        self.assertFalse(watch.consume_comment(self.uid, token))
        self.assertEqual(watch.segment_token(self.uid), before)
        self.assertTrue(watch.is_shared(self.uid))
        watch.push_frame(self.uid, "data:image/jpeg;base64,paused")
        self.assertFalse(sess.pending_frames)
        self.assertEqual(sess.last_frame_data, "data:image/jpeg;base64,paused")
        with patch.object(watch, "_call_observer_llm", new_callable=AsyncMock) as observe:
            await watch._run_observe_tick(sess)
            observe.assert_not_called()
        await watch._comment_tick(sess, time.time()+11)
        self.assertEqual(sess.request_comment_cb.await_count, 1)
        watch.note_playback("another-user", "play")
        self.assertTrue(sess.playback.paused)
        watch.note_playback(self.uid, "play")
        self.assertFalse(sess.playback.paused)
        self.assertFalse(sess.last_interesting)
        self.assertEqual(sess.notes[-1][-1], "模拟名场面")
        watch.push_frame(self.uid, "data:image/jpeg;base64,fresh")
        self.assertEqual([x[1] for x in sess.pending_frames], ["data:image/jpeg;base64,fresh"])

    async def test_system_pause_preempts_poll_and_committed_scene_wont_be_repeated(self):
        from jikimao_server.desktop_controls import transport
        sess = await self.sharing()
        sess.playback.candidate = True
        sess.request_comment_cb = AsyncMock()
        now = time.time()
        await watch._comment_tick(sess, now)
        token = watch.pending_token(self.uid)
        self.assertTrue(watch.consume_comment(self.uid, token))
        turn = watch.active_comment(self.uid, token)
        with patch.object(transport, "foreground_playback_state", side_effect=["paused", "playing"], create=True) as probe:
            await watch._check_playback(sess, now)
            self.assertTrue(sess.playback.paused)
            self.assertIsNone(watch.active_comment(self.uid, token))
            watch.finish_comment(self.uid, turn, "已经过期")
            self.assertNotIn("已经过期", watch.previous_comments(self.uid))
            await watch._check_playback(sess, now+3)
            self.assertEqual(probe.call_count, 1)
            await watch._check_playback(sess, now+10)
            self.assertFalse(sess.playback.paused)
            self.assertEqual(probe.call_count, 2)

    async def test_manual_resume_observed_via_motion_only_when_no_transport_state(self):
        sess = await self.sharing()
        now = time.time()
        watch.note_playback(self.uid, "pause")
        for offset, changed, expected in [(5, True, True), (15, False, True), (30, True, True), (45, True, False)]:
            sess.playback.frame(changed, now+offset)
            await watch._check_playback(sess, now+offset)
            self.assertEqual(sess.playback.paused, expected)
        self.assertFalse(sess.last_interesting)

    async def test_old_player_status_cannot_override_an_owner_or_segment_change(self):
        from jikimao_server.desktop_controls import transport
        sess = await self.sharing()
        sess.playback.candidate = True
        now = time.time()
        async def delayed(_):
            watch.note_playback(self.uid, "pause")
            await asyncio.sleep(0)
            return "playing"
        with patch.object(transport, "foreground_playback_state", create=True), patch.object(watch.asyncio, "to_thread", delayed):
            await watch._check_playback(sess, now)
        self.assertTrue(sess.playback.paused)
        with patch.object(transport, "foreground_playback_state", side_effect=OSError(), create=True):
            await watch._check_playback(sess, now+10)
        self.assertTrue(sess.playback.paused)
        watch._update_media(sess, "小猫物语 第01话.mkv - PotPlayer", now+11)
        watch._update_media(sess, "小猫物语 第02话.mkv - PotPlayer", now+21)
        self.assertFalse(sess.playback.paused)

    async def test_regular_episode_including_pause_repeat_owner_speech_and_credits(self):
        from random import Random
        from jikimao_server import watch_timing
        sess = await self.sharing()
        sess.request_comment_cb = AsyncMock()
        sess.notes.clear()
        baseline = time.time()
        sess.last_conversation_at = baseline
        offsets = []
        rng = Random(511)
        sess.cadence.jitter = rng.random()
        # A hundred-plus ticks with no 4/5 scenes used to mean total silence.
        # Simulated time uses a local clock to avoid disrupting the asyncio loop.
        from types import SimpleNamespace
        clock = SimpleNamespace(time=lambda: baseline + step, monotonic=lambda: 2000. + step)
        with patch.object(watch, "time", clock), patch.object(initiative, "time", clock), \
                patch.object(watch_timing, "random", side_effect=rng.random):
            for step in range(0, 1441, 5):
                now = baseline + step
                paused = 390 <= step < 520
                static = 900 <= step < 1075
                sess.last_frame_at = now
                if step == 700:
                    watch.note_conversation_activity(self.uid)
                if step % 25 == 0 or step == 390:
                    value = f"桥边两人商量怎么回家{step}" if step % 50 else f"邮差递给伙伴一封信{step}"
                    value = ("正在播放片头曲" if step < 100 else "片尾字幕" if step >= 1350
                             else "暂停菜单" if paused else "同一镜头的两人还坐在路边" if static else value)
                    sess.last_interesting = 3 if step % 3 else 2
                    sess.last_active_media_at = now
                    if not (static or paused or step < 100 or step >= 1350):
                        # Distinct content, not just a changing time stamp.
                        value += "".join(rng.choices("车路天桥信鸽船帽树花衣书伞门猫水云", k=8))
                    sess.notes.append((now,"12:00",value))
                await watch._comment_tick(sess, now)
                token = watch.pending_token(self.uid)
                if token:
                    self.assertTrue(watch.consume_comment(self.uid, token))
                    turn = watch.active_comment(self.uid, token)
                    watch.finish_comment(self.uid, turn, f"短い感想{step}")
                    offsets.append(step)
        self.assertTrue(10 <= len(offsets) <= 18, offsets)
        self.assertTrue(all(100 <= t < 1350 and not (390 <= t < 525 or 700 <= t < 750) for t in offsets))
        self.assertLessEqual(sum(900 <= t < 1075 for t in offsets), 1)
        self.assertGreaterEqual(min(b-a for a, b in zip(offsets,offsets[1:])), 55)
        self.assertLessEqual(len(sess.cadence.recent), 3)

    async def test_expired_busy_or_revoked_comment_is_not_spoken(self):
        sess = await self.sharing()
        callback = sess.request_comment_cb = AsyncMock()
        await watch._comment_tick(sess, time.time())
        callback.assert_awaited_once()
        token = watch.pending_token(self.uid)
        with patch.object(watch.time, "monotonic", return_value=time.monotonic() + 20):
            self.assertFalse(watch.consume_comment(self.uid, token))
        sess = await self.sharing()
        await watch._comment_tick(sess, time.time())
        token = watch.pending_token(self.uid)
        self.options(initiative="quiet")
        self.options(initiative="active")
        self.assertFalse(watch.consume_comment(self.uid, token))
        sess = await self.sharing()
        await watch._comment_tick(sess, time.time())
        token = watch.pending_token(self.uid)
        sess.is_busy_cb = lambda uid: True
        self.assertFalse(watch.consume_comment(self.uid, token))
        self.assertTrue(initiative.available(self.uid, None))

    async def test_quiet_denies_peek_and_rejects_late_judgment_after_unmute(self):
        peek.start_client(self.uid, AsyncMock(), AsyncMock(), lambda uid: False)
        st = peek._states[self.uid]
        self.options(initiative="active")
        self.assertFalse(peek.is_enabled(self.uid))
        peek.set_enabled(self.uid, True)
        target = peek.Foreground(101, 99, "example.exe", "example")
        async def decide(*args):
            self.options(initiative="quiet")
            self.options(initiative="active")
            return True, "do not say"
        async def submit():
            st.pending = peek.Pending(target, "token", time.monotonic())
            await peek.handle_peek_frame(self.uid, "data:image/jpeg;base64,fixture", "token", "101")
        with patch.object(peek, "inspect_foreground_window", return_value=target), \
                patch.object(peek, "_judge_peek_frame", side_effect=decide) as judge:
            await submit()
            self.options(initiative="quiet")
            await submit()
            judge.assert_awaited_once()
            st.speak_cb.assert_not_awaited()

    async def test_settings_thread_cancels_automatic_task_only(self):
        await self.sharing()
        task = asyncio.create_task(asyncio.sleep(10))
        self.handler.current_conversation_tasks[self.uid] = task
        self.handler._track_automatic(self.uid, "watch", initiative.version())
        manual = asyncio.create_task(asyncio.sleep(10))
        self.handler.current_conversation_tasks[self.uid] = manual
        try:
            await asyncio.to_thread(self.options, initiative="quiet")
            await asyncio.sleep(0)
            self.assertTrue(task.cancelled())
            self.assertFalse(manual.done())
            self.socket.send_text.assert_not_awaited()
        finally:
            task.cancel()
            manual.cancel()
            await asyncio.gather(task, manual, return_exceptions=True)

    async def test_disabling_peek_stops_generated_reply_and_resets_ui(self):
        from jikimao_server.conversations import single_conversation as conversation

        peek._states[self.uid] = peek.PeekState(client_uid=self.uid, enabled=True)
        started = asyncio.Event()
        async def pending(**kwargs):
            started.set()
            await asyncio.sleep(10)
        with patch.object(conversation, "process_single_conversation", side_effect=pending):
            await self.handler._speak_idle_peek(self.uid, "fixture", "image")
            await asyncio.wait_for(started.wait(), 1)
            task = self.handler.current_conversation_tasks[self.uid]
            peek.set_enabled(self.uid, False)
            await asyncio.gather(task, return_exceptions=True)
            await asyncio.sleep(0)
            self.assertTrue(task.cancelled())
            self.assertEqual(json.loads(self.socket.send_text.await_args.args[0])["type"],
                             "interrupt-signal")

    async def test_revoking_cast_stops_tasks_and_removes_hints(self):
        sess = await self.sharing()
        title = "星邮局 第3集 - PotPlayer"
        started = asyncio.Event()
        async def lookup(_title):
            started.set()
            await asyncio.sleep(10)
            return "星邮局", "late"
        with patch.object(watch.jikimao_anime_memory, "get_or_fetch_cast_card", side_effect=lookup) as call:
            watch._update_media(sess, title, time.time())
            self.assertIsNone(sess.cast_task)
            self.options(watch_auto_cast="1")
            watch._update_media(sess, title, time.time())
            await asyncio.wait_for(started.wait(), 1)
            sess.cast_card = "external notes"
            self.assertIn("external notes", watch.timeline_block(self.uid))
            await asyncio.to_thread(self.options, watch_auto_cast="0")
            await asyncio.gather(sess.cast_task, return_exceptions=True)
            self.assertTrue(sess.cast_task.cancelled())
            self.assertNotIn("external notes", watch.timeline_block(self.uid))
            watch._update_media(sess, title, time.time())
            call.assert_awaited_once()
