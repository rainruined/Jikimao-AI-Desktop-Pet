"""Owner microphone/WS ordering with generated samples and a fake assistant."""
import asyncio
from contextlib import ExitStack
import os
import time
from types import SimpleNamespace as NS
import unittest
from unittest.mock import AsyncMock, Mock, patch

import numpy as np

from jikimao_server import background_settings, initiative, jikimao_watch_memory as watch
from jikimao_server import websocket_handler as ws
from jikimao_server.conversations import conversation_handler as conv
from jikimao_server.conversations import single_conversation as single
from jikimao_server.conversations.watch_command import clear_watch_context


class WatchInputPriority(unittest.IsolatedAsyncioTestCase):
    uid = "test-watch-priority"

    async def asyncSetUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        use = self.stack.enter_context
        use(patch.dict(os.environ, JIKIMAO_INITIATIVE="low"))
        use(patch.object(background_settings, "_active", {}))
        use(patch.object(initiative, "_running", {}))
        use(patch.object(initiative, "_last", {}))
        for name in ("_active_turn_states", "_client_task_locks", "_recent_unspoken_turns",
                     "_manual_watch_order", "_mic_inputs"):
            use(patch.object(conv, name, {}))
        use(patch.object(watch, "_sessions", {}))
        use(patch.object(watch, "ENABLED", True))
        use(patch.object(watch, "_observer_loop", AsyncMock()))
        use(patch.object(watch, "jikimao_desktop_audio"))
        use(patch.object(watch.watch_parallel, "exclusion_filter", return_value=lambda _: False))
        use(patch.object(conv.prompt_loader, "load_util", return_value="synthetic_auto"))
        use(patch.object(conv.jikimao_audio_input, "audio_np_to_wav_b64", return_value=None))
        use(patch.object(conv.jikimao_desktop_audio, "note_pet_interrupted"))
        use(patch.object(conv.jikimao_voiceprint, "note_pet_interrupted"))
        use(patch.object(conv.mic_filter, "report", AsyncMock()))
        self.voice = NS(decision="owner", score=.92, threshold=.3, pet_score=0)
        self.classify = use(patch.object(conv.mic_filter, "classify", AsyncMock(return_value=self.voice)))
        self.socket = AsyncMock()
        self.ctx = NS(history_uid=None, system_config=NS(tool_prompts={}), agent_engine=Mock(),
                      asr_engine=NS(async_transcribe_np=AsyncMock()),
                      character_config=NS(human_name="user", conf_uid="test"))
        self.handler = ws.WebSocketHandler(None)
        self.handler.client_contexts[self.uid] = self.ctx
        self.handler.client_connections[self.uid] = self.socket
        self.tasks = self.handler.current_conversation_tasks
        self.calls = []
        self.received = asyncio.Event()
        self.hold = asyncio.Event()
        self.samples = np.full(24000, .05, dtype=np.float32)

        async def answer(**kwargs):
            meta = kwargs["metadata"] or {}
            self.calls.append((kwargs["user_input"], meta.get("_turn_state", {})))
            if meta.get("proactive_speak"):
                self.received.set()
                await self.hold.wait()
            return "ok"

        # These tests isolate scheduling. Actual revocation would remove
        # the shared fixture before the next synthetic automatic offer.
        use(patch.object(conv, "dispatch_watch_stop", AsyncMock(return_value=None)))
        use(patch.object(conv, "process_single_conversation", answer))
        await self.toggle(True)

    async def asyncTearDown(self):
        conv.clear_input_state(self.uid)
        for task in self.tasks.values():
            if task:
                task.cancel()
        await asyncio.gather(*(t for t in self.tasks.values() if t), return_exceptions=True)
        watch.cleanup_client(self.uid)
        clear_watch_context(self.uid)

    async def toggle(self, value):
        await self.handler._handle_jikimao_watch_state(self.socket, self.uid, {"on": value})

    async def send(self, data):
        await self.handler._handle_conversation_trigger(self.socket, self.uid, data)

    async def offer(self):
        sess = watch._session(self.uid)
        sess.last_conversation_at = time.time() - 300
        initiative._last[self.uid] = time.monotonic() - 300
        sess.last_interesting = 4
        sess.notes.append((time.time(), "12:00", "白猫跑到码头帮助伙伴"))
        # An already issued token can come back during classification or ASR.
        sess.pending_comment = ("a"*32, time.monotonic(), initiative.version())
        await self.send(dict(type="ai-speak-signal", token="a"*32))

    async def delayed_mic(self, line, *, classify=False):
        ready, release = asyncio.Event(), asyncio.Event()

        async def suspended(*args, **kwargs):
            ready.set()
            await release.wait()
            return self.voice if classify else line

        self.classify.side_effect = suspended if classify else None
        self.ctx.asr_engine.async_transcribe_np = AsyncMock(
            side_effect=None if classify else suspended, return_value=line)
        gate = asyncio.create_task(conv._gate_watching_mic_input(
            self.samples, None, self.uid, self.ctx, self.socket, self.tasks))
        await asyncio.wait_for(ready.wait(), timeout=2.)
        return release, gate

    async def test_stop_and_pause_win_while_approved_speech_is_being_transcribed(self):
        for line in ("今天就到这里", "今日はここまでね", "停止看屏幕", "暂停一下"):
            release, gate = await self.delayed_mic(line)
            self.assertTrue(conv.owner_asr_pending(self.uid))
            self.assertTrue(self.handler._is_client_busy(self.uid))
            await self.offer()
            self.assertFalse(self.received.is_set())
            release.set()
            await gate
            await self.tasks[self.uid]
            self.assertFalse(conv.owner_asr_pending(self.uid))
            self.assertEqual(self.calls[-1][0], line)
            self.assertTrue(self.calls[-1][1]["local_control" if line == "暂停一下" else "watch_control"])
        self.assertEqual(len(self.calls), 4)

    async def test_automatic_turn_during_classification_does_not_age_out_owner_command(self):
        release, gate = await self.delayed_mic("今天就到这里", classify=True)
        self.assertFalse(conv.owner_asr_pending(self.uid))
        await self.offer()
        await asyncio.wait_for(self.received.wait(), timeout=2.)
        automatic = self.tasks[self.uid]
        release.set()
        await gate
        self.assertIsNot(automatic, self.tasks[self.uid])
        await self.tasks[self.uid]
        self.assertTrue(automatic.cancelled())
        self.assertEqual([text for text, _ in self.calls], ["synthetic_auto", "今天就到这里"])
        self.assertEqual(self.calls[-1][1]["watch_control"], "stop_watching_screen")

    async def test_newer_owner_order_survives_a_completed_automatic_turn(self):
        for old in ("打开共享屏幕", "刚才那个人叫什么"):
            release, gate = await self.delayed_mic(old, classify=True)
            await self.send({"type": "text-input", "text": "今天就到这里"})
            await self.tasks[self.uid]
            owner_order = conv._active_turn_states[self.uid]["input_order"]
            self.hold.set()
            await self.offer()
            await self.tasks[self.uid]
            self.assertEqual(self.calls[-1][0], "synthetic_auto")
            self.assertEqual(conv._active_turn_states[self.uid]["input_order"], owner_order)
            release.set()
            await gate
            await asyncio.sleep(0)
            self.assertNotIn(old, [text for text, _ in self.calls])

    async def test_bad_asr_empty_audio_or_non_owner_cannot_hold_a_slot(self):
        for answer in (RuntimeError("offline"), "", "……"):
            self.ctx.asr_engine.async_transcribe_np = AsyncMock(
                side_effect=answer if isinstance(answer, Exception) else None, return_value=answer)
            await conv._gate_watching_mic_input(self.samples, None, self.uid, self.ctx, self.socket, self.tasks)
            self.assertFalse(conv.owner_asr_pending(self.uid))
        for invalid in ("playback", "unverified", "enrolling", "self", "stranger"):
            self.voice.decision = invalid
            await conv._gate_watching_mic_input(self.samples, None, self.uid, self.ctx, self.socket, self.tasks)
            self.assertFalse(self.handler._is_client_busy(self.uid))
        self.assertFalse(self.calls)
        self.hold.set()
        await self.offer()
        await self.tasks[self.uid]
        self.assertEqual([t for t, _ in self.calls], ["synthetic_auto"])

    async def test_disconnect_discards_running_and_queued_audio(self):
        release, gate = await self.delayed_mic("打开屏幕")
        conv.clear_input_state(self.uid)
        release.set()
        await asyncio.gather(gate, return_exceptions=True)
        self.assertFalse(self.calls)
        self.assertFalse(conv.owner_asr_pending(self.uid))
        self.handler.received_data_buffers[self.uid] = self.samples
        await self.send({"type": "mic-audio-end"})
        conv.clear_input_state(self.uid)
        await asyncio.sleep(0)
        self.assertFalse(self.calls)
        self.assertFalse(conv._mic_inputs)
        self.assertNotIn(self.uid, conv._client_task_locks)

    async def test_click_wins_against_old_watch_control_without_dropping_pause_or_chat(self):
        for line in ("一起来看番吧", "今天就到这里", "暂停一下", "看清那只猫了吗"):
            await self.toggle(True)
            release, gate = await self.delayed_mic(line)
            await self.toggle(False)
            await self.toggle(True)
            release.set()
            await gate
            await asyncio.sleep(0)
        self.assertEqual([t for t, _ in self.calls], ["暂停一下", "看清那只猫了吗"])

    async def test_manual_toggle_during_renderer_frame_only_invalidates_watch_actions(self):
        for line in ("关掉共享屏幕", "打开看屏幕", "暂停一下", "怎么理解这句话"):
            await self.send({"type": "text-input", "text": line, "staleWatch": True})
            if self.tasks.get(self.uid):
                await self.tasks[self.uid]
        self.assertEqual([line for line, _ in self.calls], ["暂停一下", "怎么理解这句话"])
        for line in ("今天就到这里", "打开共享屏幕", "暂停一下", "接下来怎么办"):
            self.ctx.asr_engine.async_transcribe_np.return_value = line
            self.handler.received_data_buffers[self.uid] = self.samples
            await self.send({"type": "mic-audio-end", "staleWatch": True, "ownerOnly": True})
            await asyncio.sleep(0)
            await asyncio.gather(*tuple(conv._mic_inputs.get(self.uid, ())))
            await self.tasks[self.uid]
        self.assertEqual([line for line, _ in self.calls],
                         ["暂停一下", "怎么理解这句话", "暂停一下", "接下来怎么办"])
        conv.dispatch_watch_stop.assert_not_awaited()

    async def test_normal_ungated_mic_rechecks_manual_state_after_asr(self):
        await self.toggle(False)
        order = next(conv._input_order)

        async def recognize(*args, **kwargs):
            await self.toggle(True)
            await self.toggle(False)
            return "一起来看番吧"

        with (patch.object(single, "process_user_input", recognize),
              patch.object(single, "apply_watch_command", AsyncMock()) as apply,
              patch.object(single, "finalize_conversation_turn", AsyncMock()) as finish,
              patch.object(single, "send_conversation_start_signals", AsyncMock()),
              patch.object(single.jikimao_reminders, "bump_owner_turn")):
            result = await single._run_single_turn(
                Mock(), self.ctx, self.socket.send_text, self.uid, self.samples,
                metadata={"_turn_state": {"input_order": order}})
        apply.assert_not_awaited()
        finish.assert_awaited_once()
        self.assertEqual(result, "")

    async def test_auto_interrupt_never_rewrites_previous_chat_or_saves_a_partial(self):
        await self.offer()
        await asyncio.wait_for(self.received.wait(), 2.)
        task = self.tasks[self.uid]
        self.ctx.history_uid = "synthetic-history"
        self.ctx.character_config.character_name = "pet"
        self.ctx.character_config.avatar = None
        with patch.object(conv, "store_message") as store:
            await conv.handle_individual_interrupt(self.uid, self.tasks, self.ctx, "未完的点评")
            await asyncio.gather(task, return_exceptions=True)
            self.assertTrue(task.cancelled())
            self.ctx.agent_engine.handle_interrupt.assert_not_called()
            store.assert_not_called()
            # The same interruption still records ordinary manual dialogue.
            await self.send(dict(type="text-input", text="你怎么看"))
            await self.tasks[self.uid]
            await conv.handle_individual_interrupt(self.uid, self.tasks, self.ctx, "未完的回答")
            self.ctx.agent_engine.handle_interrupt.assert_called_once_with("未完的回答")
            self.assertEqual(store.call_count, 2)

    async def test_tray_stop_also_cancels_unrecognized_start_when_already_off(self):
        await self.toggle(False)
        pending = next(conv._input_order)
        await self.toggle(False)
        self.assertFalse(conv.watch_command_superseded(self.uid, pending))
        for _ in range(2):
            await self.handler._handle_jikimao_watch_state(
                self.socket, self.uid, {"on": False, "manual": True})
            self.assertTrue(conv.watch_command_superseded(self.uid, pending))
            self.assertFalse(watch.is_shared(self.uid))
        self.assertFalse(conv.watch_command_superseded(self.uid, next(conv._input_order)))

    async def test_voice_order_starts_at_ws_receipt_before_gate_is_scheduled(self):
        self.ctx.asr_engine.async_transcribe_np.return_value = "一起来看番吧"
        self.handler.received_data_buffers[self.uid] = self.samples
        await self.send({"type": "mic-audio-end"})
        # No yield before receipt of the next owner's message.
        await self.send({"type": "text-input", "text": "停止看屏幕"})
        await asyncio.sleep(.01)
        await self.tasks[self.uid]
        self.assertEqual([t for t, _ in self.calls], ["停止看屏幕"])

    async def test_newer_accepted_mic_command_supersedes_a_slower_one(self):
        release, first = await self.delayed_mic("打开共享屏幕")
        self.ctx.asr_engine.async_transcribe_np = AsyncMock(return_value="今天就到这里")
        await conv._gate_watching_mic_input(self.samples, None, self.uid, self.ctx, self.socket, self.tasks)
        await self.tasks[self.uid]
        release.set()
        await first
        await asyncio.sleep(0)
        self.assertEqual([t for t, _ in self.calls], ["今天就到这里"])
        self.assertFalse(conv.owner_asr_pending(self.uid))

    async def test_late_playback_rejection_does_not_interrupt_existing_comment(self):
        release, rejected = await self.delayed_mic("停止看屏幕", classify=True)
        await self.offer()
        await asyncio.wait_for(self.received.wait(), 2.)
        task = self.tasks[self.uid]
        self.voice.decision = "playback"
        release.set()
        await rejected
        self.assertFalse(task.done())
        self.ctx.asr_engine.async_transcribe_np.assert_not_awaited()
        self.assertEqual([t for t, _ in self.calls], ["synthetic_auto"])
        self.hold.set()
        await task
