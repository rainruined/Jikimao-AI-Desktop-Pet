"""Exercise the isolated VOICEVOX bridge without a real voice, service or microphone."""
from contextlib import nullcontext
from io import BytesIO
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, call, patch
import wave

from jikimao_server.tts import bundled_bii as bii


def clip(rate=24000):
    buf = BytesIO()
    with wave.open(buf, "wb") as dst:
        dst.setparams((1, 2, rate, 0, "NONE", ""))
        dst.writeframes(b"\x00\x12" * 50)
    return buf.getvalue()


class TestBii(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.bank = Path(temp.name) / "言語 音声 한국어"
        self.addCleanup(bii._synthesizer.cache_clear)

    def _files(self):
        for name in bii._REQUIRED:
            path = self.bank / "bii" / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"test")
        dictionary = self.bank / "runtime/pyopenjtalk/dictionary"
        dictionary.mkdir(parents=True)
        for name in ("sys.dic", "matrix.bin", "unk.dic", "char.bin"):
            (dictionary / name).write_bytes(b"test")
        return dictionary

    def test_missing_or_incomplete_bank(self):
        self.assertFalse(bii.installed(self.bank))
        dictionary = self._files()
        self.assertTrue(bii.installed(self.bank))
        (dictionary / "sys.dic").write_bytes(b"")
        self.assertFalse(bii.installed(self.bank))
        with self.assertRaises(FileNotFoundError):
            bii.render(self.bank, "ご主人様", 1.05)

    def test_private_cpu_runtime_loads_only_when_requested_and_reuses_model(self):
        dictionary = self._files()
        api = Mock()
        model = SimpleNamespace(metas=[SimpleNamespace(name="猫使ビィ", styles=[SimpleNamespace(id=58)])])
        api.VoiceModelFile.open.return_value = nullcontext(model)
        synth = api.Synthesizer.return_value
        synth.synthesis.return_value = clip()
        old_path = sys.path[:]
        with patch.dict(sys.modules, {"voicevox_core.blocking": api}):
            self.assertTrue(bii.installed(self.bank))
            api.Onnxruntime.load_once.assert_not_called()
            self.assertEqual(bii.render(self.bank, "ご主人様、１４：３０だよ。", 1.05), clip())
            query = synth.create_audio_query.return_value
            self.assertEqual(query.speed_scale, 1.05)
            synth.create_audio_query.assert_called_once_with("ご主人様、14時30分だよ。", 58)
            synth.synthesis.assert_called_once_with(query, 58)
            bii.render(self.bank, "おやすみ。", 0.9)
        self.assertEqual(sys.path, old_path)
        api.Onnxruntime.load_once.assert_called_once_with(filename=str(self.bank / "bii/voicevox_onnxruntime.dll"))
        api.OpenJtalk.assert_called_once_with(dictionary)
        self.assertEqual(api.Synthesizer.call_args.kwargs["acceleration_mode"], "CPU")
        api.VoiceModelFile.open.assert_called_once_with(self.bank / "bii/13.vvm")
        synth.load_voice_model.assert_called_once_with(model)

    def test_wrong_voice_is_not_used(self):
        self._files()
        api = Mock()
        model = SimpleNamespace(metas=[SimpleNamespace(name="猫使ビィ", styles=[SimpleNamespace(id=59)])])
        api.VoiceModelFile.open.return_value = nullcontext(model)
        with patch.dict(sys.modules, {"voicevox_core.blocking": api}), self.assertRaises(ValueError):
            bii.render(self.bank, "ご主人様", 1.05)
        api.Synthesizer.assert_not_called()

    def test_long_reply_joins_pcm_at_sentence_boundaries(self):
        part = "こんにちは" * 12 + "。"
        with patch.object(bii, "_synthesizer") as factory:
            synth = factory.return_value
            synth.synthesis.return_value = clip()
            wav = bii.render(self.bank, part * 2, 1.05)
            self.assertEqual(synth.create_audio_query.call_args_list, [call(part, 58)] * 2)
            with wave.open(BytesIO(wav)) as stream:
                self.assertEqual(stream.getparams()[:4], (1, 2, 24000, 100))
            synth.synthesis.return_value = clip(8000)
            with self.assertRaises(ValueError):
                bii.render(self.bank, "おやすみ", 1.05)

    def test_invalid_requests_do_not_start_native_runtime(self):
        with patch.object(bii, "_synthesizer") as factory:
            for text, speed in [("", 1), ("…？", 1), ("猫" * 2001, 1), ("猫", float("nan")), ("猫", 1.5)]:
                with self.subTest(text=text[:5], speed=speed), self.assertRaises(ValueError):
                    bii.render(self.bank, text, speed)
            factory.assert_not_called()
