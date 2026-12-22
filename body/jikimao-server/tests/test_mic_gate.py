"""Synthetic microphone turns only. No devices, voiceprints, model or desktop access."""
import asyncio
from contextlib import ExitStack
import json
import time
from types import SimpleNamespace as NS
import unittest
from unittest.mock import AsyncMock, Mock, patch

import numpy as np

from jikimao_server import jikimao_voiceprint as voice, mic_filter as mic
from jikimao_server.conversations import conversation_handler as handler
from jikimao_server.conversations.conversation_utils import process_user_input


class MicGate(unittest.IsolatedAsyncioTestCase):
    uid = "mic-gate-synthetic"

    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        use = stack.enter_context
        for name in ("_active_turn_states", "_recent_unspoken_turns", "_mic_inputs",
                     "_client_task_locks", "_manual_watch_order"):
            use(patch.object(handler, name, {}))
        self.speaker = use(patch.object(voice, "check", return_value=voice.VoiceCheck("off")))
        self.echo = use(patch.object(voice, "is_text_echo", return_value=False))
        self.reference = use(patch.object(mic.desktop, "recent_playback", return_value=None))
        self.quiet = use(patch.object(mic, "playback_quiet", return_value=False))
        self.encode = use(patch.object(handler.jikimao_audio_input, "audio_np_to_wav_b64", return_value=None))
        self.reply = use(patch.object(handler, "process_single_conversation", AsyncMock()))
        self.stop = use(patch.object(handler, "dispatch_watch_stop", AsyncMock()))
        self.interrupt = use(patch.object(handler, "handle_individual_interrupt", AsyncMock()))
        self.asr = AsyncMock(return_value="他刚才说了什么？")
        self.ctx = NS(asr_engine=NS(async_transcribe_np=self.asr))
        self.send = AsyncMock()
        self.socket = NS(send_text=self.send)
        self.rng = np.random.default_rng(901)
        self.line = self.rng.normal(0, .04, 32000).astype(np.float32)
        self.tasks = {}

    async def gate(self, audio=None, *, watching=True, music=False):
        await handler._gate_watching_mic_input(
            self.line if audio is None else audio, None, self.uid, self.ctx, self.socket, self.tasks,
            watching_screen=watching,
            music_playing=music,
        )
        self.assertFalse(handler.owner_asr_pending(self.uid))

    def assert_silent(self):
        self.reply.assert_not_awaited()
        self.interrupt.assert_not_awaited()
        self.encode.assert_not_called()
        self.assertTrue(all(json.loads(c.args[0])["type"] == "jikimao-mic-status"
                            for c in self.send.await_args_list))

    async def test_music_discards_lyrics_without_interrupting_or_sending_audio(self):
        self.asr.return_value = "记忆里有一首很久以前的歌"
        with patch.object(mic, "local_recognizer", return_value=True):
            await self.gate(watching=False, music=True)
            self.speaker.return_value = voice.VoiceCheck("stranger", .2, .44)
            await self.gate(watching=False, music=True)
        self.asr.assert_awaited_once()
        self.reference.assert_not_called()
        self.assert_silent()

    async def test_music_does_not_use_remote_asr_for_unverified_audio(self):
        self.asr.return_value = "极其猫，你好"
        await self.gate(watching=False, music=True)
        self.asr.assert_not_awaited()
        self.assert_silent()

    async def test_music_during_screen_sharing_never_opens_grok_voice(self):
        with (patch.object(handler.grok_voice, "capture") as capture,
              patch.object(handler, "_gate_watching_mic_input", AsyncMock()) as gate):
            await handler.handle_conversation_trigger(
                "mic-audio-end", {"musicPlaying": True, "images": [{"source": "screen"}]},
                self.uid, self.ctx, self.socket, {}, {}, NS(get_client_group=lambda _: None),
                {self.uid: self.line}, self.tasks, AsyncMock())
            await asyncio.sleep(0)
        capture.assert_not_called()
        gate.assert_awaited_once()
        self.assertTrue(gate.await_args.kwargs["watching_screen"])
        self.assertIsNone(gate.await_args.kwargs["voice_route"])

    async def test_music_owner_still_talks_without_wav_or_merge_buffer(self):
        self.speaker.return_value = voice.VoiceCheck("owner", .75, .44)
        self.asr.return_value = "这首歌好听吗"
        await self.gate(watching=False, music=True)
        await self.tasks[self.uid]
        self.encode.assert_not_called()
        args = self.reply.await_args.kwargs
        self.assertEqual(args["user_input"], self.asr.return_value)
        self.assertNotIn("user_audio_b64", args["metadata"])
        self.assertIsNone(args["metadata"]["_turn_state"]["audio_buf"])
        self.assertEqual(args["metadata"]["speaker"], "owner")

    async def test_music_no_voiceprint_accepts_direct_address_and_player_control(self):
        self.asr.return_value = "极其猫，帮我打开浏览器"
        with patch.object(mic, "local_recognizer", return_value=True):
            await self.gate(watching=False, music=True)
        await self.tasks[self.uid]
        self.assertEqual(self.reply.await_args.kwargs["user_input"], "帮我打开浏览器")
        self.encode.assert_not_called()
        for line in ("暂停播放", "下一首", "音量调低两格"):
            self.assertEqual(mic.addressed_during_music(line), line)
        for line in ("我喜欢极其猫", "下一拍轮到我", "把你的微信发给我", "打开浏览器"):
            self.assertFalse(mic.addressed_during_music(line))

    async def test_player_detection_is_local_and_independent_of_dance_subscription(self):
        with patch("jikimao_server.desktop_controls.music.playback_active", return_value=True):
            self.assertTrue(await mic.music_in_background())
        with patch("jikimao_server.desktop_controls.music.playback_active", side_effect=OSError):
            self.assertFalse(await mic.music_in_background())
        self.assert_silent()
        self.reference.assert_not_called()

    async def test_non_speech_never_becomes_an_audio_turn_or_transcript(self):
        for identity in ("owner", "off", "stranger"):
            self.speaker.return_value = voice.VoiceCheck(identity, .68, .44)
            for empty in (None, "", " \n……！🎶", "[BLANK_AUDIO]", "<|zh|><|NEUTRAL|><|Speech|>",
                          "< | EMO _ UNKNOWN | > [no speech]", "（音乐）", "[noise] <unk>", "【音楽】"):
                self.asr.return_value = empty
                metadata = {}
                self.assertIsNone(await process_user_input(
                    self.line, self.ctx.asr_engine, self.send, metadata=metadata), empty)
                self.assertEqual(metadata, {})
        self.assert_silent()
        self.quiet.assert_not_called()
        self.reference.assert_not_called()

    async def test_unregistered_normal_mic_keeps_short_or_tagged_speech_and_typing(self):
        for line in ("嗯", "はい", "네!", "1", "Music", "[Music] 打开音乐", "<|en|>OK"):
            self.asr.return_value = line
            self.assertEqual(await process_user_input(self.line, self.ctx.asr_engine, self.send), line)
        self.assertEqual(await process_user_input("[Music]", self.ctx.asr_engine, self.send), "[Music]")
        self.quiet.assert_not_called()
        self.reference.assert_not_called()

    async def test_empty_packets_skip_asr_and_group_protocol_keeps_its_text_contract(self):
        await handler.handle_conversation_trigger(
            "mic-audio-end", {}, self.uid, self.ctx, self.socket, {}, {},
            NS(get_client_group=lambda _: None), {self.uid: self.line[:0]}, self.tasks, AsyncMock())
        self.asr.assert_not_awaited()
        self.assertFalse(self.tasks)
        self.asr.return_value = ""
        self.assertEqual(await process_user_input(
            self.line, self.ctx.asr_engine, self.send, check_voice=False), "")

    async def test_blank_follow_up_cannot_replay_interrupted_request(self):
        self.asr.return_value = "[BLANK_AUDIO]"
        handler._recent_unspoken_turns[self.uid] = {"ts": time.time(), "audio_buf": self.line}
        with patch.object(handler.jikimao_audio_input, "concat_audio_clips") as merge:
            await handler.handle_conversation_trigger(
                "mic-audio-end", {}, self.uid, self.ctx, self.socket, {}, {},
                NS(get_client_group=lambda _: None), {self.uid: self.line}, self.tasks, AsyncMock())
            merge.assert_not_called()
        self.assertFalse(self.tasks)
        self.assert_silent()

    async def test_enrolled_owner_does_not_need_a_reference_but_still_needs_speech(self):
        self.speaker.return_value = voice.VoiceCheck("owner", .83, .43)
        self.asr.return_value = "[MUSIC]"
        await self.gate()
        self.assert_silent()
        self.asr.return_value = "暂停一下"
        await self.gate()
        await self.tasks[self.uid]
        self.reply.assert_awaited_once()
        self.assertEqual(self.reply.await_args.kwargs["metadata"]["speaker"], "owner")
        self.quiet.assert_not_called()

    async def test_unregistered_reflections_are_rejected_before_asr_and_early_interrupt(self):
        # Several delayed reflections obscure the direct path at a consistent lag.
        mixed = self.line.copy()
        for lag in (123, 523, 899, 1327):
            mixed[lag:] += self.line[:-lag]
        self.reference.return_value = self.line
        self.assertFalse(mic.matches_playback(mixed, self.line))
        self.assertFalse(await mic.confirm_barge_in(mixed[-16384:].tolist(), watching=True))
        await self.gate(mixed)
        self.asr.assert_not_awaited()
        self.quiet.assert_not_called()
        self.assert_silent()

    async def test_unregistered_live_distinct_voice_and_quiet_fallback_are_allowed(self):
        self.reference.return_value = self.rng.normal(0, .1, len(self.line))
        await self.gate()
        await self.tasks[self.uid]
        self.quiet.assert_not_called()
        self.reference.return_value = None
        self.quiet.return_value = True
        await self.gate()
        await self.tasks[self.uid]
        self.quiet.assert_called_once()
        self.assertEqual(self.reply.await_count, 2)
        self.assertNotIn("speaker", self.reply.await_args.kwargs["metadata"])

    async def test_unknown_output_or_incomplete_reference_cannot_take_over_a_turn(self):
        running = Mock()
        running.done.return_value = False
        self.tasks[self.uid] = running
        for ref in (None, self.line[:50], np.zeros_like(self.line), self.line * .0001):
            self.reference.return_value = ref
            for line in ("今天就到这里", "打开浏览器", "停止共享屏幕，顺便关闭 PotPlayer", "えっ？"):
                self.asr.return_value = line
                await self.gate()
        self.quiet.side_effect = TimeoutError
        await self.gate()
        self.stop.assert_not_awaited()
        running.cancel.assert_not_called()
        self.assertIs(self.tasks[self.uid], running)
        self.assert_silent()

    async def test_unknown_output_allows_only_local_unambiguous_revocation(self):
        self.asr.return_value = "停止共享屏幕"
        self.echo.return_value = True
        await self.gate()
        self.stop.assert_not_awaited()
        self.echo.return_value = False
        await self.gate()
        self.stop.assert_awaited_once()
        self.assertFalse(self.tasks)
        self.assert_silent()

    async def test_renderer_without_watch_memory_or_frame_never_borrows_loopback(self):
        with patch.object(handler, "watch_context", return_value=True):
            await self.gate(watching=False)
        self.assert_silent()
        self.quiet.assert_called_once()
        with patch.object(handler, "watch_context", return_value=False):
            await self.gate(watching=False)
        await self.tasks[self.uid]
        self.reply.assert_awaited_once()
        self.quiet.assert_called_once()
        self.reference.assert_not_called()
