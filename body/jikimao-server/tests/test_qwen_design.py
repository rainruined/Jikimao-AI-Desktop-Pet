"""Exercise the optional English GPU bank without downloading or loading a model."""
from contextlib import ExitStack
from io import BytesIO
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import IsolatedAsyncioTestCase
from unittest.mock import Mock, patch
import wave

from jikimao_server.memory_scope import bind_role
from jikimao_server.tts import qwen_design, qwen_worker
from jikimao_server.tts.voice_router import VoiceChoice, VoiceRouter, Voicevox


class DesignedVoiceTests(IsolatedAsyncioTestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(TemporaryDirectory()))
        self.bank = self.root / "voices" / "qwen3-expressive"
        self.bank.mkdir(parents=True)
        stack.enter_context(patch.dict(os.environ, JIKIMAO_MEMORY_DIR=str(self.root)))
        stack.enter_context(patch.object(qwen_design, "_BANK", self.bank))
        with bind_role("demo"):
            self.router = VoiceRouter(Voicevox(warmup=False))
        self.choice = VoiceChoice(provider="qwen_design", voice="brat", language="en", speed=1.1)

    async def test_listing_never_launches_gpu_and_incomplete_runtime_cannot_replace_voice(self):
        with patch.object(qwen_design._worker, "_start") as start:
            self.assertEqual(await self.router.catalog("qwen_design"), [])
            config = self.bank / "runtime.local.json"
            for malformed in ["{", "null", '{"python":"./python.exe"}', '{"python":12}']:
                config.write_text(malformed)
                self.assertFalse(qwen_design.installed("brat"))
            dummy = self.root / "python.exe"
            dummy.touch()
            config.write_text(json.dumps({"python": str(dummy)}))
            self.assertEqual(qwen_design._python(self.bank), str(dummy))
            self.assertFalse(qwen_design.installed("wry"))
            with self.assertRaises(ValueError):
                await self.router.apply(self.choice)
            self.assertFalse(self.router.path.exists())
            start.assert_not_called()

    def test_reject_cross_provider_or_untrusted_source(self):
        for changes in [dict(voice="../file"), dict(voice="ivy"), dict(provider="pocket"),
                        dict(model="arbitrary"), dict(language="zh"), dict(expressive=True)]:
            with self.assertRaises(ValueError):
                VoiceChoice.model_validate(self.choice.model_dump() | changes)

    async def test_render_preview_commit_and_recover_from_gpu_failure(self):
        buf = BytesIO()
        with wave.open(buf, "wb") as wav:
            wav.setparams((1, 2, 24000, 0, "NONE", ""))
            wav.writeframes(b"\x00" * 4800)
        temp = self.root / "demo.wav"
        with bind_role("demo"), patch.object(qwen_design, "installed", return_value=True), \
                patch.object(qwen_design._worker, "render", return_value=buf.getvalue()) as render, \
                patch.object(qwen_design.TTSEngine, "generate_cache_file_name", return_value=str(temp)):
            before = self.router.snapshot()
            _, preview = await self.router.sample(self.choice, preview=True, line="b")
            self.assertEqual(preview, buf.getvalue())
            render.assert_called_once_with("brat", qwen_design.SAMPLES["b"], 1.1)
            self.assertIs(before, self.router.snapshot())
            self.assertFalse(temp.exists())
            await self.router.apply(self.choice)
            self.assertEqual(VoiceRouter(Voicevox(warmup=False)).snapshot().choice, self.choice)
            saved = self.router.path.read_bytes()
            render.side_effect = RuntimeError("out of VRAM")
            with self.assertRaises(RuntimeError):
                await self.router.apply(self.choice.model_copy(update={"voice": "wry"}))
            self.assertEqual(self.router.path.read_bytes(), saved)
            self.assertEqual(self.router.snapshot().choice, self.choice)
            with bind_role("demo2"):
                self.assertNotEqual(VoiceRouter(Voicevox(warmup=False)).path, self.router.path)

    def test_cold_preview_discards_warmup_and_subsequent_requests_are_not_primed(self):
        out = BytesIO()
        with patch.object(qwen_worker, "synthesize", side_effect=[b"warm", b"one", b"two"]) as create:
            rows = [b'["brat","Hey!",1]', b'["wry","Later.",1]']
            qwen_worker.render_requests(object(), self.bank, rows, out)
        self.assertEqual([c.args[3] for c in create.call_args_list], ["Fine.", "Hey!", "Later."])
        self.assertEqual(out.getvalue(), b"WAV b25l\nWAV dHdv\n")
        with patch.object(qwen_worker, "synthesize", return_value=b"warm") as create:
            qwen_worker.render_requests(object(), self.bank, [b'["brat","Fine.",1]'], BytesIO())
        create.assert_called_once()

    def test_releasing_model_between_turns_does_not_write_a_response_or_skip_priming(self):
        out = BytesIO()
        rows = [b'["brat","Hey!",1]', b"UNLOAD\n", b'["brat","Later!",1]']
        with patch.object(qwen_worker, "synthesize", return_value=b"one") as create, \
                patch.object(qwen_worker, "load_model", side_effect=[object(), object()]) as load, \
                patch.object(qwen_worker, "release_memory") as release:
            qwen_worker.render_requests(None, self.bank, rows, out)
        self.assertEqual(load.call_count, 2)
        release.assert_called_once()
        self.assertEqual([c.args[3] for c in create.call_args_list], ["Fine.", "Hey!", "Fine.", "Later!"])
        self.assertEqual(out.getvalue(), b"WAV b25l\nWAV b25l\n")

    def test_stale_timers_cannot_unload_a_busy_or_replaced_process(self):
        worker = qwen_design._Worker(None, self.bank)
        proc = Mock()
        proc.poll.return_value = None
        worker._idle, worker._process, worker._unloads = Mock(), proc, 0
        timer = worker._idle
        with patch.object(worker, "_schedule_idle") as schedule:
            worker._expire(proc, Mock())
            worker._expire(Mock(), timer)
            proc.stdin.write.assert_not_called()
            worker._expire(proc, timer)
            proc.stdin.write.assert_called_once_with(b"UNLOAD\n")
            self.assertEqual(schedule.call_args.args[1], 240)
            worker._unloads = 3
            worker._expire(proc, timer)
            proc.kill.assert_called_once()
            self.assertIsNone(worker._process)

    def test_long_speech_keeps_short_emotional_turns_and_all_words(self):
        for line in qwen_design.SAMPLES.values():
            self.assertEqual(list(qwen_worker.chunks(line)), [line])
        long = ("Oh, please! You have to be kidding. " * 33).strip()
        parts = list(qwen_worker.chunks(long))
        self.assertEqual(" ".join(parts), long)
        self.assertTrue(all(0 < len(part) <= 200 for part in parts))
        self.assertEqual("".join(qwen_worker.chunks("A" * 601)), "A" * 601)
        for voice, text, speed in [("brat", "A" * 2001, 1), ("wry", " ", 1), ("ivy", "x", 1),
                                   ("brat", "Hello", 2)]:
            with self.assertRaises(ValueError):
                qwen_worker.synthesize(None, self.bank, voice, text, speed)
