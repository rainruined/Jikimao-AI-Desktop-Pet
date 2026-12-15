"""Local synthetic microphone and desktop playback fixtures. No audio devices or APIs."""
import asyncio
from collections import deque
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace as Obj
import unittest
from unittest.mock import AsyncMock, Mock, patch

import numpy as np

from jikimao_server import jikimao_voiceprint as voice, jikimao_desktop_audio as desktop, mic_filter as mic
from jikimao_server.conversations import conversation_handler as handler
from jikimao_server.conversations.conversation_utils import process_user_input


class MicFilter(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.rng = np.random.default_rng(20)
        self.line = self.rng.normal(0, .07, 32000).astype("float32")
        self.reference = np.pad(self.line, (36000, 17000))
        self.reverb = np.pad(self.line + .28 * np.roll(self.line, 91), (10240, 18432))
        self.send = AsyncMock()
        self.asr = AsyncMock(return_value="风铃呢？")
        self.ctx = Obj(asr_engine=Obj(async_transcribe_np=self.asr))
        self.ws = Obj(send_text=self.send)

    def test_alignment_handles_room_delay_and_noise_not_a_different_source(self):
        noise = self.rng.normal(0, .002, len(self.reverb))
        self.assertTrue(mic.matches_playback(.38 * self.reverb + noise, self.reference))
        self.assertTrue(mic.matches_playback(-self.reverb, self.reference))
        other = self.rng.normal(0, .08, len(self.reverb))
        self.assertFalse(mic.matches_playback(other + .35 * self.reverb, self.reference))
        self.assertFalse(mic.matches_playback(self.reverb, None))
        self.assertFalse(mic.matches_playback(self.reverb, self.line[:12]))
        self.assertFalse(mic.matches_playback(self.reverb, np.zeros_like(self.reference)))
        self.assertFalse(mic.matches_playback(np.zeros_like(self.line), self.reference))
        self.assertFalse(mic.matches_playback(self.reverb, np.pad(self.reference, (0, 90000))))

    def test_watch_clip_is_fresh_authorized_and_not_consumed(self):
        state = {"last_touch": 99., "cursors": {"watch": 92.}}
        buf = deque([(99.5, self.line[:8000]), (100., self.line[8000:16000])])
        with (patch.object(desktop, "ENABLED", True), patch.object(desktop, "_blocks", buf),
              patch.object(desktop, "_state", state), patch.object(desktop, "is_recording", return_value=True),
              patch.object(desktop.time, "time", return_value=100.1), patch.object(desktop, "touch") as capture):
            np.testing.assert_array_equal(desktop.recent_playback(3), self.line[:16000])
            self.assertEqual(state["cursors"], {"watch": 92.})
            self.assertEqual(len(buf), 2)
            with patch.object(desktop, "ENABLED", False):
                self.assertIsNone(desktop.recent_playback(3))
            with patch.object(desktop.time, "time", return_value=102.):
                self.assertIsNone(desktop.recent_playback(3))
            state["last_touch"] = 0.
            self.assertIsNone(desktop.recent_playback(3))
            capture.assert_not_called()

    def test_enrolled_errors_never_fall_through_as_unregistered(self):
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "missing"
            with (patch.object(voice, "FLAG", path), patch.object(voice, "MODEL", path),
                  patch.object(voice, "_load_print", return_value=(None, None)) as load):
                self.assertEqual(voice.verify(self.line).decision, "off")
                load.return_value = (np.ones(2), .47)
                self.assertEqual(voice.verify(self.line).decision, "unverified")
                path.with_suffix(".model").touch()
                with (patch.object(voice, "MODEL", path.with_suffix(".model")),
                      patch.object(voice, "embed", return_value=None)):
                    self.assertEqual(voice.verify(self.line).decision, "unverified")
                    self.assertEqual(voice.verify(self.line[:64]).decision, "unverified")
                load.side_effect = PermissionError("test")
                self.assertEqual(voice.verify(self.line).decision, "unverified")

    def test_short_audio_cannot_lower_strict_owner_threshold(self):
        with (patch.object(voice, "FLAG", Mock(exists=lambda: False)),
              patch.object(voice, "MODEL", Mock(is_file=lambda: True)),
              patch.object(voice, "_load_print", return_value=(np.array([1., 0.]), .47)),
              patch.object(voice, "embed", return_value=np.array([.41, .91]))):
            self.assertEqual(voice.verify(self.line[:8000]).decision, "owner")
            result = voice.verify(self.line[:8000], strict=True)
            self.assertEqual(result.decision, "stranger")
            self.assertEqual(result.threshold, .47)

    async def test_margin_can_only_tighten_matching(self):
        with (patch.object(voice, "check", return_value=voice.VoiceCheck("owner", .5, .47)),
              patch.object(desktop, "recent_playback") as playback):
            for margin in (-.5, "0.1", True, float("nan"), .11, 0):
                result = await mic.classify(self.line, watching=False, strict=True, margin=margin)
                self.assertEqual(result.decision, "owner")
                self.assertEqual(result.threshold, .47)
            result = await mic.classify(self.line, watching=False, strict=True, margin=.05)
            self.assertEqual(result.decision, "stranger")
            self.assertAlmostEqual(result.threshold, .52)
            playback.assert_not_called()

    async def test_early_probe_uses_strict_voice_threshold_and_live_margin(self):
        samples = self.line[:4608].tolist()
        with (patch.object(voice, "check", return_value=voice.VoiceCheck("owner", .5, .47)) as check,
              patch.object(desktop, "recent_playback") as playback):
            self.assertTrue(await mic.confirm_barge_in(samples, watching=False))
            self.assertTrue(check.await_args.kwargs["strict"])
            self.assertFalse(await mic.confirm_barge_in(samples, watching=False, margin=.05))
            for decision in ("off", "self", "unverified", "stranger", "enrolling"):
                check.return_value = voice.VoiceCheck(decision)
                self.assertFalse(await mic.confirm_barge_in(samples, watching=False))
            playback.assert_not_called()

    async def test_early_watch_probe_rejects_speaker_audio_and_stale_refs(self):
        samples = self.line[:9216].tolist()
        ref = np.pad(self.line[:9216], (1000, 1300))
        with (patch.object(voice, "check", return_value=voice.VoiceCheck("owner", .7, .47)) as check,
              patch.object(desktop, "recent_playback", return_value=ref) as playback):
            self.assertFalse(await mic.confirm_barge_in(samples, watching=True))
            check.return_value = voice.VoiceCheck("off")
            self.assertFalse(await mic.confirm_barge_in(samples, watching=True))
            playback.return_value = None
            self.assertFalse(await mic.confirm_barge_in(samples, watching=True))
            playback.return_value = self.rng.normal(0, .04, len(ref))
            self.assertTrue(await mic.confirm_barge_in(samples, watching=True))

    async def test_early_probe_is_bounded_and_separate_from_normal_input(self):
        from jikimao_server.websocket_handler import WebSocketHandler
        buffers = {"test": self.line}
        stub = Obj(received_data_buffers=buffers)
        with (patch.object(voice, "check", return_value=voice.VoiceCheck("owner", .7, .47)) as check,
              patch.object(handler.jikimao_watch_memory, "is_watching", return_value=False)):
            for bad in (None, [], [1] * 20000, [float("nan")] * 4608, [0] * 4608):
                self.assertFalse(await mic.confirm_barge_in(bad, watching=False))
            check.assert_not_awaited()
            data = dict(id=32, watching=False, audio=self.line[:4608].tolist())
            await WebSocketHandler._handle_barge_in(stub, self.ws, "test", data)
            self.assertIs(buffers["test"], self.line)
            self.assertEqual(json.loads(self.send.await_args.args[0]),
                             dict(type="mic-barge-in-result", id=32, confirmed=True))
            data["watching"] = True
            await WebSocketHandler._handle_barge_in(stub, self.ws, "test", data)
            self.assertFalse(json.loads(self.send.await_args.args[0])["confirmed"])
            check.assert_awaited_once()

    async def test_matching_playback_even_if_recognized_as_owner_does_not_interrupt(self):
        for result in [voice.VoiceCheck("owner", .7, .47), voice.VoiceCheck("off"),
                       voice.VoiceCheck("stranger", .2, .47), voice.VoiceCheck("unverified"),
                       voice.VoiceCheck("self", .12, .47, .92)]:
            with (patch.object(voice, "check", return_value=result),
                  patch.object(desktop, "recent_playback", return_value=self.reference),
                  patch.object(handler, "handle_individual_interrupt") as interrupt,
                  patch.object(handler, "process_single_conversation") as reply):
                active = Mock()
                active.done.return_value = False
                tasks = {"client": active}
                await handler._gate_watching_mic_input(self.reverb, None, "client", self.ctx, self.ws, tasks)
                self.asr.assert_not_awaited()
                interrupt.assert_not_awaited()
                reply.assert_not_awaited()
                active.cancel.assert_not_called()
                self.assertIs(tasks["client"], active)
                status = json.loads(self.send.await_args.args[0])
                self.assertEqual(set(status), {"type", "decision", "threshold", "score"})
                if result.decision in ("owner", "off"):
                    self.assertEqual(status["decision"], "playback")

    async def test_owner_speaking_over_background_starts_one_turn(self):
        audio = self.line + .18 * np.roll(self.line, 250)
        other = self.rng.normal(0, .04, len(self.reference))
        with (patch.object(voice, "check", return_value=voice.VoiceCheck("owner", .72, .47)),
              patch.object(desktop, "recent_playback", return_value=other),
              patch.object(handler, "_active_turn_states", {}), patch.object(handler, "_client_task_locks", {}),
              patch.object(handler, "process_single_conversation") as reply):
            tasks = {}
            await handler._gate_watching_mic_input(audio, None, "client", self.ctx, self.ws, tasks)
            await tasks["client"]
            self.asr.assert_awaited_once()
            reply.assert_awaited_once()
            self.assertEqual(reply.await_args.kwargs["metadata"]["speaker"], "owner")

    async def test_mic_only_never_acquires_loopback_and_ignores_guest(self):
        with (patch.object(voice, "check", return_value=voice.VoiceCheck("stranger", .15, .47)),
              patch.object(desktop, "touch") as capture, patch.object(desktop, "recent_playback") as playback,
              patch.object(handler.jikimao_watch_memory, "is_watching", return_value=False)):
            buffers = {"client": self.line}
            await handler.handle_conversation_trigger(
                "mic-audio-end", {"ownerOnly": True}, "client", self.ctx, self.ws, {}, {},
                Obj(get_client_group=lambda _: None), buffers, {}, AsyncMock())
            await asyncio.sleep(0)
            self.assertEqual(len(buffers["client"]), 0)
            self.assertEqual(json.loads(self.send.await_args.args[0])["decision"], "stranger")
            playback.assert_not_called()
            capture.assert_not_called()
            self.asr.assert_not_awaited()

    async def test_explicit_guest_mode_stays_guest(self):
        with (patch.object(voice, "check", return_value=voice.VoiceCheck("stranger", .15, .47)),
              patch.object(voice, "is_text_echo", return_value=False)):
            metadata = {}
            text = await process_user_input(self.line, self.ctx.asr_engine, self.send, metadata=metadata)
            self.assertEqual(text, "风铃呢？")
            self.assertEqual(metadata["speaker"], "stranger")

    async def test_gemini_request_contains_actual_wav_and_text_reference(self):
        import base64
        import io
        import inspect
        import os
        import wave
        from jikimao_server import jikimao_audio_input, model_policy
        from jikimao_server.agent.agents.basic_memory_agent import BasicMemoryAgent
        from jikimao_server.conversations.conversation_utils import create_batch_input
        sent = []

        async def transmit(messages, system):
            sent.append(messages[-1]["content"])
            yield "ok"

        with (tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {
              "JIKIMAO_MEMORY_DIR": tmp, "JIKIMAO_HISTORY_DIR": tmp, "JIKIMAO_MEMORY_FILE": "",
              "JIKIMAO_ANIME_MEMORY_FILE": ""}), patch.object(jikimao_audio_input, "NATIVE_AUDIO_ENABLED", True),
              patch.object(voice, "check", return_value=voice.VoiceCheck("owner", .73, .47)),
              patch.object(desktop, "recent_playback", return_value=None),
              patch.object(handler, "_active_turn_states", {}), patch.object(handler, "_client_task_locks", {}),
              patch.object(handler, "process_single_conversation") as reply):
            tasks = {}
            await handler._gate_watching_mic_input(self.line, None, "client", self.ctx, self.ws, tasks)
            await tasks["client"]
            kwargs = reply.await_args.kwargs
            for url in (model_policy.GEMINI_API, model_policy.XAI_API):
                agent = BasicMemoryAgent(llm=Obj(base_url=url, chat_completion=transmit),
                                         system="synthetic", live2d_model=Mock())
                batch = create_batch_input(kwargs["user_input"], None, "me", dict(kwargs["metadata"]))
                self.assertEqual([x async for x in inspect.unwrap(agent.chat)(batch)], ["ok"])
                self.assertNotIn("input_audio", str(agent._memory))
                self.assertTrue(any(part.get("text") == "风铃呢？" for part in sent[-1]))
            self.assertFalse(any(v["type"] == "input_audio" for v in sent[1]))
            audio, = [part["input_audio"] for part in sent[0] if part["type"] == "input_audio"]
            self.assertEqual(audio["format"], "wav")
            with wave.open(io.BytesIO(base64.b64decode(audio["data"]))) as stream:
                self.assertEqual((stream.getframerate(), stream.getnchannels(), stream.getnframes()), (16000, 1, 32000))
                pcm = np.frombuffer(stream.readframes(stream.getnframes()), dtype="<i2")
            self.assertGreater(np.corrcoef(self.line, pcm)[0, 1], .999)
