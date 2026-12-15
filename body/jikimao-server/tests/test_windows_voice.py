"""Windows SAPI adapter regression tests. All COM objects are fake; no playback."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from pathlib import Path
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch
import wave

from jikimao_server.tts import windows_voice as windows


CHINESE = "MSTTS_V110_zhCN_HuihuiM"
JAPANESE = "MSTTS_V110_jaJP_HarukaM"
ENGLISH = "MSTTS_V110_enUS_ZiraM"
KOREAN = "MSTTS_V110_koKR_HeamiM"
DESKTOP = "TTS_MS_ZH-CN_HUIHUI_11.0"


def token(key, name, locale, vendor="Microsoft", gender="Female"):
    return SimpleNamespace(
        Id="local\\" + key,
        GetAttribute={"Name": name, "Language": locale, "Vendor": vendor, "Gender": gender}.__getitem__,
    )


class SapiTests(unittest.TestCase):
    def setUp(self):
        fixtures = ExitStack()
        self.addCleanup(fixtures.close)
        self.root = Path(fixtures.enter_context(tempfile.TemporaryDirectory()))
        fixtures.enter_context(patch.object(windows, "_CACHE_DIR", self.root))
        self.tokens = {
            "Speech_OneCore": [
                token(CHINESE, "Huihui", "804"), token(JAPANESE, "Haruka", "411"),
                token("MSTTS_V_Male", "Male voice", "411", gender="Male"),
                token(ENGLISH, "Zira", "409"), token(KOREAN, "Heami", "412"),
                token("MSTTS_V_Unsupported", "Other", "407"), token("External", "Custom", "411"),
                token("MSTTS_V_Foreign", "Other", "804", vendor="External"),
            ],
            "Speech": [token(DESKTOP, "Huihui Desktop", "804")],
        }
        self.samples = b"\x00\x00\xff\x20" * 400
        self.speech = []
        self.failures = set()
        self.thread = threading.local()
        self.events = []
        self.com = MagicMock()
        self.com.com_error = type("ComError", (Exception,), {})
        self.com.CoInitializeEx.side_effect = self.enter_com
        self.com.CoUninitialize.side_effect = self.leave_com
        self.com.CoCreateInstance.side_effect = self.create
        fake_client = SimpleNamespace(dynamic=SimpleNamespace(Dispatch=lambda obj: obj))
        fixtures.enter_context(patch.dict(sys.modules, {
            "pythoncom": self.com,
            "win32com": SimpleNamespace(client=fake_client), "win32com.client": fake_client,
        }))
        fixtures.enter_context(patch.object(windows.sys, "platform", "win32"))

    def enter_com(self, mode):
        self.thread.ready = True
        self.events.append(("enter", threading.get_ident()))

    def leave_com(self):
        self.thread.ready = False
        self.events.append(("leave", threading.get_ident()))

    def create(self, prog_id, outer, context, interface):
        if not getattr(self.thread, "ready", False):
            raise AssertionError("COM not initialized in worker")
        if prog_id == "SAPI.SpObjectTokenCategory":
            def select(path, create):
                group.name = path.split("\\")[-2]

            def read():
                items = self.tokens[group.name]
                return SimpleNamespace(Count=len(items), Item=items.__getitem__)

            group = SimpleNamespace(SetId=select, EnumerateTokens=read)
            return group
        if prog_id == "SAPI.SpMemoryStream":
            fmt = SimpleNamespace(FormatTag=1, Channels=1, BitsPerSample=16, SamplesPerSec=22050)
            return SimpleNamespace(
                Format=SimpleNamespace(GetWaveFormatEx=lambda: fmt), GetData=lambda: self.samples
            )
        if prog_id == "SAPI.SpVoice":
            def speak(text, flags):
                # A missing memory sink would otherwise send speech to the user's speaker.
                self.speech.append((speaker.Voice.Id, speaker.AudioOutputStream.Format.Type,
                                    speaker.Rate, text, flags))
                if speaker.Voice.Id.rsplit("\\", 1)[-1] in self.failures:
                    raise OSError("synthetic error")

            speaker = SimpleNamespace(Speak=speak)
            return speaker
        raise AssertionError(prog_id)

    def test_only_usable_local_languages_without_desktop_duplicates(self):
        self.assertEqual(windows.list_voices(), [
            {"id": CHINESE, "label": "Huihui", "language": "zh"},
            {"id": JAPANESE, "label": "Haruka", "language": "ja"},
            {"id": ENGLISH, "label": "Zira", "language": "en"},
            {"id": KOREAN, "label": "Heami", "language": "ko"},
        ])
        self.assertEqual([row[3] for row in self.speech], ["你好", "はい", "Hello", "안녕하세요"])
        self.assertEqual(windows._language("407;404"), "zh")
        self.assertEqual(windows._language("809;404"), "en")
        self.assertEqual(windows._language("0412"), "ko")
        self.assertEqual(windows._language("invalid;0411"), "ja")
        self.assertIsNone(windows._language("407"))

    def test_bad_onecore_voice_falls_back_only_during_discovery(self):
        self.failures.add(CHINESE)
        self.assertEqual({item["id"] for item in windows.list_voices()}, {DESKTOP, JAPANESE, ENGLISH, KOREAN})
        with self.assertRaises(RuntimeError):
            windows.TTSEngine(CHINESE).generate_audio("测试")
        self.assertEqual(self.com.CoUninitialize.call_count, 2)
        self.assertFalse(list(self.root.iterdir()))

    def test_plain_text_to_pcm_and_speed(self):
        text = '<voice name="other">你好</voice>'
        path = windows.TTSEngine(CHINESE, speed=1.4).generate_audio(text, "sample")
        self.assertEqual(Path(path), self.root / "sample.wav")
        with wave.open(path, "rb") as audio:
            self.assertEqual((audio.getnchannels(), audio.getsampwidth(), audio.getframerate()), (1, 2, 22050))
            self.assertEqual(audio.readframes(audio.getnframes()), self.samples)
        self.assertEqual(self.speech, [("local\\" + CHINESE, 22, 3, text, 16)])

    def test_workers_balance_com_and_create_unique_files(self):
        engine = windows.TTSEngine(JAPANESE, speed=0.7)
        with ThreadPoolExecutor(max_workers=3) as pool:
            paths = list(pool.map(engine.generate_audio, ["はい"] * 8))
        self.assertEqual(len(set(paths)), 8)
        self.assertEqual([x[2] for x in self.speech], [-3] * 8)
        self.assertEqual(len(self.events), 16)
        for ident in {item[1] for item in self.events}:
            calls = [op for op, thread in self.events if thread == ident]
            self.assertEqual(calls, ["enter", "leave"] * (len(calls) // 2))

    def test_caller_owned_apartment_is_not_closed(self):
        self.thread.ready = True
        error = self.com.com_error("MTA")
        error.hresult = -2147417850
        self.com.CoInitializeEx.side_effect = error
        self.assertTrue(windows.list_voices())
        self.com.CoUninitialize.assert_not_called()

    def test_missing_voice_fails_without_default_speaker(self):
        with self.assertRaises(ValueError):
            windows.TTSEngine("missing").generate_audio("你好")
        self.assertFalse(self.speech)
        self.assertFalse(list(self.root.iterdir()))

    def test_silence_and_invalid_inputs_are_rejected(self):
        for speed in (0.6, 1.5, True, float("nan")):
            with self.assertRaises(ValueError):
                windows.TTSEngine(CHINESE, speed)
        engine = windows.TTSEngine(CHINESE)
        for name in ("../other", r"D:\outside", "CON", "a/b"):
            with self.assertRaises(ValueError):
                engine.generate_audio("你好", name)
        with self.assertRaises(ValueError):
            engine.generate_audio(" ")
        self.assertFalse(self.speech)
        self.samples = b"\0" * 400
        with self.assertRaises(RuntimeError):
            engine.generate_audio("你好")
        self.assertFalse(list(self.root.iterdir()))

    def test_non_windows_stays_optional(self):
        with patch.object(windows.sys, "platform", "linux"):
            self.assertEqual(windows.list_voices(), [])
            with self.assertRaises(RuntimeError):
                windows.TTSEngine(CHINESE).generate_audio("你好")
        self.com.CoInitializeEx.assert_not_called()
