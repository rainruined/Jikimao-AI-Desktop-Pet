"""Offline VOICEVOX transport, cancellation and voice isolation using HTTPX mocks."""
import asyncio
import io
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
import wave

import httpx

from jikimao_server.tts import voicevox_tts as voice
from jikimao_server.jikimao_tap import voice_sig


def make_wav():
    stream = io.BytesIO()
    with wave.open(stream, "wb") as out:
        out.setparams((1, 2, 24000, 0, "NONE", "NONE"))
        out.writeframes(b"\x00\x00" * 240)
    return stream.getvalue()


WAV = make_wav()


class VoicevoxPipelineTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.requests = []
        self.pools = []
        self.handle = self.normal_response
        client_class = httpx.Client

        def dispatch(request):
            self.requests.append(request)
            return self.handle(request)

        def create_client(**options):
            client = client_class(transport=httpx.MockTransport(dispatch), **options)
            self.pools.append(client)
            return client

        for replacement in (patch.object(voice.httpx, "Client", side_effect=create_client),
                            patch.object(voice, "fix_reading", side_effect=lambda s: s.replace("他の", "ほかの"))):
            replacement.start()
            self.addCleanup(replacement.stop)

    @staticmethod
    def normal_response(request):
        if request.url.path.endswith("/audio_query"):
            return httpx.Response(200, json={"accent_phrases": [], "kana": "テスト"})
        return httpx.Response(200, content=WAV)

    def engine(self, **options):
        options.setdefault("warmup", False)
        instance = voice.TTSEngine(**options)
        self.addCleanup(instance.close)
        instance.new_audio_dir = str(self.root)
        instance.generate_cache_file_name = lambda name, ext: str(self.root / f"{name}.{ext}")
        return instance

    async def test_query_synthesis_and_next_phrase_share_one_pool(self):
        engine = self.engine(speaker=58, speed_scale=1.2, pitch_scale=-0.1,
                             base_url="http://127.0.0.1:50022/speech/")
        self.assertFalse(self.pools)
        first = await engine.async_generate_audio("他の猫 & 魚？", "first")
        second = await engine.async_generate_audio("二番目", "second")
        self.assertEqual(Path(first).read_bytes(), WAV)
        self.assertEqual(Path(second).read_bytes(), WAV)
        self.assertEqual(len(self.pools), 1)
        self.assertEqual([r.url.path for r in self.requests], ["/speech/audio_query", "/speech/synthesis"] * 2)
        self.assertTrue(all(r.url.params["speaker"] == "58" for r in self.requests))
        self.assertEqual(self.requests[0].url.params["text"], "ほかの猫 & 魚？")
        body = json.loads(self.requests[1].content)
        self.assertEqual((body["kana"], body["speedScale"], body["pitchScale"]), ("テスト", 1.2, -0.1))
        self.assertEqual(body["prePhonemeLength"], 0.1)

    async def test_slow_first_query_does_not_hold_event_loop_or_second_request(self):
        engine = self.engine()
        loop = asyncio.get_running_loop()
        started, release = asyncio.Event(), threading.Event()
        worker_threads = []

        def delayed(request):
            worker_threads.append(threading.get_ident())
            if request.url.params.get("text") == "first":
                loop.call_soon_threadsafe(started.set)
                if not release.wait(3):
                    raise TimeoutError
            return self.normal_response(request)

        self.handle = delayed
        first = asyncio.create_task(engine.async_generate_audio("first"))
        try:
            await asyncio.wait_for(started.wait(), 1)
            second = await asyncio.wait_for(engine.async_generate_audio("second"), 1)
            self.assertFalse(first.done())
        finally:
            release.set()
            one = await first
        self.assertNotEqual(one, second)
        self.assertEqual(Path(one).read_bytes(), WAV)
        self.assertEqual(Path(second).read_bytes(), WAV)
        self.assertNotIn(threading.get_ident(), worker_threads)
        self.assertEqual(len(self.pools), 1)

    async def test_cancel_during_query_skips_synthesis_and_write(self):
        engine = self.engine()
        loop = asyncio.get_running_loop()
        started, finished, release = asyncio.Event(), asyncio.Event(), threading.Event()
        generate = engine._generate

        def notify_completion(*args):
            try:
                return generate(*args)
            finally:
                loop.call_soon_threadsafe(finished.set)

        def delayed(request):
            loop.call_soon_threadsafe(started.set)
            release.wait(3)
            return self.normal_response(request)

        self.handle = delayed
        engine._generate = notify_completion
        task = asyncio.create_task(engine.async_generate_audio("cancelled"))
        try:
            await asyncio.wait_for(started.wait(), 1)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
        finally:
            release.set()
            await asyncio.wait_for(finished.wait(), 1)
        self.assertEqual(len(self.requests), 1)
        self.assertFalse(list(self.root.iterdir()))

    async def test_cancel_after_writing_before_result_delivery_releases_file(self):
        engine = self.engine()
        loop, removed = asyncio.get_running_loop(), asyncio.Event()
        generate, remove = engine._generate, engine.remove_file

        def interrupt(*args):
            path = generate(*args)
            loop.call_soon_threadsafe(task.cancel)
            return path

        def cleanup(*args):
            remove(*args)
            loop.call_soon_threadsafe(removed.set)

        engine._generate = interrupt
        engine.remove_file = cleanup
        task = asyncio.create_task(engine.async_generate_audio("late cancel"))
        with self.assertRaises(asyncio.CancelledError):
            await task
        await asyncio.wait_for(removed.wait(), 1)
        self.assertFalse(list(self.root.iterdir()))

    def test_speaker_change_after_query_discards_old_task(self):
        engine = self.engine(speaker=3)

        def change(request):
            engine.speaker = 58
            return self.normal_response(request)

        self.handle = change
        self.assertIsNone(engine.generate_audio("outdated"))
        self.assertEqual(len(self.requests), 1)
        self.assertFalse(list(self.root.iterdir()))
        self.assertTrue(engine.generate_audio("current"))
        self.assertEqual([r.url.params["speaker"] for r in self.requests], ["3", "58", "58"])

    def test_speaker_change_during_synthesis_discards_old_wav(self):
        engine = self.engine(speaker=3)

        def change(request):
            if request.url.path.endswith("/synthesis"):
                engine.speaker = 58
            return self.normal_response(request)

        self.handle = change
        self.assertIsNone(engine.generate_audio("obsolete"))
        self.assertEqual(len(self.requests), 2)
        self.assertFalse(list(self.root.iterdir()))

    def test_bad_response_no_retry_no_text_in_error(self):
        engine = self.engine()
        self.handle = lambda request: httpx.Response(503)
        with patch.object(voice, "logger") as logs:
            self.assertIsNone(engine.generate_audio("private-utterance"))
            self.assertNotIn("private-utterance", str(logs.mock_calls))
        self.assertEqual(len(self.requests), 1)
        self.assertFalse(list(self.root.iterdir()))

    def test_blank_or_invalid_audio_never_written(self):
        engine = self.engine()
        self.assertIsNone(engine.generate_audio("   "))
        self.assertFalse(self.requests)
        self.handle = lambda r: (self.normal_response(r) if r.url.path.endswith("audio_query")
                                 else httpx.Response(200, content=b"<html>failure</html>"))
        self.assertIsNone(engine.generate_audio("test"))
        self.assertFalse(list(self.root.iterdir()))

    def test_warmup_retries_only_transient_failures(self):
        engine = self.engine()

        def booting(request):
            return httpx.Response(503) if len(self.requests) == 1 else self.normal_response(request)

        self.handle = booting
        with patch.object(engine._stop_warmup, "wait", return_value=False) as wait:
            engine._warm_up(tries=3)
            wait.assert_called_once()
        self.assertEqual(len(self.requests), 3)
        self.handle = lambda r: httpx.Response(422)
        with patch.object(engine._stop_warmup, "wait") as wait:
            engine._warm_up(tries=3)
            wait.assert_not_called()
        self.assertEqual(len(self.requests), 4)
        self.assertFalse(list(self.root.iterdir()))

    def test_real_request_and_close_disable_late_warmups(self):
        engine = self.engine()
        self.assertTrue(engine.generate_audio("hello"))
        engine._warm_up()
        self.assertEqual(len(self.requests), 2)
        engine.close()
        engine.close()
        self.assertTrue(self.pools[0].is_closed)
        self.assertIsNone(engine.generate_audio("too late"))
        self.assertEqual(len(self.requests), 2)
        self.assertEqual(len(self.pools), 1)

    def test_voice_cache_is_scoped_to_server_and_speaker(self):
        default = self.engine(speaker=3)
        alternate = self.engine(base_url="http://127.0.0.1:50022", speaker=3)
        self.assertNotEqual(voice_sig(default), voice_sig(alternate))
        self.assertNotIn("127.0.0.1", voice_sig(alternate))
        default.speaker = 58
        self.assertNotEqual(voice_sig(self.engine(speaker=3)), voice_sig(default))
