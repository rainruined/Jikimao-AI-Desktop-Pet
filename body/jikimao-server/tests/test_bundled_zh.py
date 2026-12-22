"""Portable Kokoro Mandarin text processing. The full model is not required."""
from importlib.util import find_spec
import unittest
from unittest.mock import patch

from jikimao_server.tts import bundled_zh as zh


class MandarinTests(unittest.TestCase):
    def test_spoken_numbers(self):
        self.assertEqual(zh._numbers("2026-12-03 08:05"), "二零二六年十二月三日 八点零五分")
        self.assertEqual(zh._numbers("12:00 提醒我看第10集"), "十二点整 提醒我看第十集")
        self.assertEqual(zh._numbers("0.4.0 001 10,010 101 12.5%"), "零点四点零 零零一 一万零一十 一百零一 百分之十二点五")
        self.assertEqual(zh._numbers("-3 到 15°C"), "负三 到 十五摄氏度")
        self.assertEqual(zh._numbers("3" * 5000), "三" * 5000)

    def test_connected_speech(self):
        for text, syllables, expected in (
            ("你好", "ni3 hao3", "23"),
            ("一杯", "yi1 bei1", "41"),
            ("一次", "yi1 ci4", "24"),
            ("第一季", "di4 yi1 ji4", "414"),
            ("下周一见", "xia4 zhou1 yi1 jian4", "4114"),
            ("不是", "bu4 shi4", "24"),
            ("看一看", "kan4 yi1 kan4", "454"),
            ("想不想", "xiang3 bu4 xiang3", "353"),
        ):
            with self.subTest(text=text):
                self.assertEqual("".join(zh._tones(text, syllables.split())), expected)

    def test_english_and_punctuation(self):
        with patch.object(zh, "_mandarin", return_value=("ni↗xau↓",)), \
                patch("jikimao_server.tts.bundled_en.phonemes", return_value="ɡɹˈɑk") as english:
            self.assertEqual(zh.phonemes("你好，Grok！"), "ni↗xau↓, ɡɹˈɑk!")
            english.assert_called_once_with("Grok")
        self.assertEqual(zh.phonemes("🙂 …！？"), "")

    @unittest.skipUnless(find_spec("pypinyin"), "requires the Windows voice worker's pypinyin")
    def test_v1_vowels_nasal_codas_and_polyphones(self):
        self.assertEqual(zh.phonemes("你好呀！"), "ni↗xau↓ ja!")
        self.assertEqual(zh.phonemes("重庆银行"), "ꭧʰʊ↗ŋʨʰi↘ŋ i↗nxa↗ŋ")
        self.assertEqual(zh.phonemes("中国"), "ꭧʊ→ŋkwo↗")
        self.assertEqual(zh.phonemes("去！"), "ʨʰy↘!")
