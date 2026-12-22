"""Exercise the fixed offline voice without downloading a model or using a device."""
from contextlib import nullcontext
from io import BytesIO
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch
import wave

from jikimao_server.tts import bundled_brat as voice


class TestBundledBrat(TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.bank = Path(self.tmp.name)
        self.assertFalse(voice.installed(self.bank))
        voice._CACHE.clear()
        self.addCleanup(voice._CACHE.clear)

    def test_invalid_inputs_never_launch(self):
        with patch.object(voice, "_synthesize") as run:
            with self.assertRaises(FileNotFoundError):
                voice.render(self.bank, "Hello", 1)
            with patch.object(voice, "installed", return_value=True):
                for line, speed in (("", 1), (" " * 4, 1), ("👀?!", 1), ("a" * 2001, 1),
                                    ("Hi", .69), ("Hi", 1.41), ("Hi", float("nan"))):
                    with self.assertRaises(ValueError):
                        voice.render(self.bank, line, speed)
            run.assert_not_called()

    def test_sentences_and_untrusted_text(self):
        phrase = "Look. " * 50
        parts = list(voice._segments(phrase))
        self.assertTrue(all(len(s) <= 180 for s in parts))
        self.assertEqual(" ".join(parts), phrase.strip())
        self.assertEqual(list(voice._segments("No\x1a way!\x00\nReally?")), ["No way! Really?"])
        self.assertEqual("".join(voice._segments("X" * 2000)), "X" * 2000)

    def test_timeout_kills_child_and_prompt_stays_out_of_args(self):
        phrase = 'Surprise! --tts-speaker-file "someone.wav"'
        with patch.object(voice, "_pipe", side_effect=[nullcontext(("one", 1)), nullcontext(("two", 2))]), \
                patch.object(voice, "_exchange", side_effect=TimeoutError), \
                patch.object(subprocess, "CREATE_NO_WINDOW", 0, create=True), \
                patch.object(subprocess, "Popen") as spawn, \
                patch.dict(voice.os.environ, {"SYSTEMROOT": "C:/Windows", "DO_NOT_FORWARD": "test"}):
            child = spawn.return_value.__enter__.return_value
            child.poll.return_value = None
            with self.assertRaises(TimeoutError):
                voice._synthesize(self.bank, phrase, 3)
            args = spawn.call_args.args[0]
            self.assertEqual(args[0], str(self.bank / "llama-tts.exe"))
            self.assertIn("--offline", args)
            self.assertNotIn("someone.wav", str(spawn.call_args))
            self.assertNotIn("DO_NOT_FORWARD", spawn.call_args.kwargs["env"])
            self.assertEqual(args[args.index("--tts-speaker-file") + 1], "brat.wav")
            child.kill.assert_called_once()
            child.wait.assert_called_once()

    def test_cache_holds_only_short_audio_and_expires(self):
        pcm = b"\x01\x02" * 24000
        with patch.object(voice, "installed", return_value=True), \
                patch.object(voice, "_synthesize", return_value=pcm) as generate, \
                patch.object(voice.time, "monotonic", return_value=0) as clock, \
                patch.object(voice.threading, "Timer") as timer:
            line = "A secret phrase."
            raw = voice.render(self.bank, line, 1.0)
            self.assertEqual(raw, voice.render(self.bank, line, 1))
            generate.assert_called_once()
            with wave.open(BytesIO(raw)) as audio:
                self.assertEqual(audio.getparams()[:3], (1, 2, 24000))
                self.assertEqual(audio.readframes(24000), pcm)
            self.assertNotIn(line, repr(list(voice._CACHE)))
            timeout, callback, args = timer.call_args.args
            self.assertEqual(timeout, 30)
            callback(*args)
            self.assertFalse(voice._CACHE)
            for i in range(6):
                voice.render(self.bank, f"Line {i}", 1)
            self.assertEqual(len(voice._CACHE), 4)
            clock.return_value = 31
            voice.render(self.bank, "Line 5", 1)
            self.assertEqual(generate.call_count, 8)
            generate.return_value = pcm * 9
            for _ in range(2):
                voice.render(self.bank, "Long sentence", 1)
            self.assertEqual(generate.call_count, 10)

    def test_cancel_pending_operation_on_timeout(self):
        win = Mock(WAIT_OBJECT_0=0, WAIT_TIMEOUT=258)
        win.WaitForMultipleObjects.return_value = win.WAIT_TIMEOUT
        operation = Mock()
        with patch.dict(sys.modules, {"_winapi": win}), self.assertRaises(TimeoutError):
            voice._wait(Mock(_handle=12), operation, deadline=0)
        operation.cancel.assert_called_once()
        operation.GetOverlappedResult.assert_called_once_with(True)

    def test_pipe_reassembles_short_reads_and_rejects_silence(self):
        for pcm in (b"\x00\x01" * 480, b"\x00\x00" * 480):
            buf = BytesIO()
            with wave.open(buf, "wb") as wav:
                wav.setparams((1, 2, 24000, 0, "NONE", ""))
                wav.writeframes(pcm)
            raw = buf.getvalue()
            first, last = Mock(), Mock()
            first.getbuffer.return_value = raw[:24]
            last.getbuffer.return_value = raw[24:]
            win = Mock()
            win.WriteFile.return_value = (Mock(), 0)
            win.ReadFile.side_effect = [(first, 0), (last, 0)]
            child = Mock()
            child.wait.return_value = 0
            with patch.dict(sys.modules, {"_winapi": win}), patch.object(voice, "_connect"), \
                    patch.object(voice, "_wait", side_effect=[4, 24, len(raw) - 24]):
                if any(pcm):
                    self.assertEqual(voice._exchange(child, 1, 2, "Hi!", 5), pcm)
                else:
                    with self.assertRaises(ValueError):
                        voice._exchange(child, 1, 2, "Hi!", 5)
                win.WriteFile.assert_called_once_with(1, b"Hi!\x1a", overlapped=True)
