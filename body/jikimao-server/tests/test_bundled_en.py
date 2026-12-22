"""Exercise the portable English frontend without shipping voice files in source."""
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from jikimao_server.tts import bundled_en as en


class TestBundledEnglish(TestCase):
    def test_verified_dictionary_cache_and_precedence(self):
        with TemporaryDirectory() as tmp:
            runtime = Path(tmp) / "runtime"
            data = runtime / "misaki/data"
            data.mkdir(parents=True)
            digests = {}
            for name, example in (("us_silver.json", {"word": "low"}), ("us_gold.json", {"word": "high"})):
                raw = json.dumps(example).encode()
                (data / name).write_bytes(raw)
                digests[name] = sha256(raw).hexdigest()
            with patch.object(sys, "path", [str(runtime), *sys.path]), patch.object(en, "_DICTIONARIES", digests):
                en._lexicon.cache_clear()
                self.addCleanup(en._lexicon.cache_clear)
                self.assertEqual(en._lexicon()["word"], "high")
                (data / "us_gold.json").write_text("{}", encoding="utf8")
                self.assertEqual(en._lexicon()["word"], "high")
                en._lexicon.cache_clear()
                with self.assertRaises(ValueError):
                    en._lexicon()

    def test_dialogue_and_names(self):
        words = {"hi": "hˈI", "I'm": "ˌIm", "grok": "ɡɹˈɑk", "dad": "dˈæd", "that": "ðæt",
                 "no": "nˈO", "A": "ˈA", "P": "pˈi", "I": "ˈI", "cat": "kˈæt", "apple": "ˈæpᵊl"}
        with patch.object(en, "_lexicon", return_value=words):
            self.assertEqual(en.phonemes("‘Hi, I’m Grok-chan!’"), "hˈI, ˌIm ɡɹˈɑk ʧˌɑn!")
            self.assertEqual(en.phonemes("Noooo… that’s Dad’s API!"), "nˈO… ðæts dˈædz ˈApˈiˈI!")
            self.assertEqual(en.phonemes("Yuki, Miku & Neko."), "jˈuki, mˈiku ənd nˈɛkO.")
            self.assertEqual(en.phonemes("The cat, the apple."), "ðə kˈæt, ði ˈæpᵊl.")
            self.assertEqual(en.phonemes("🤔… 。"), "")

    def test_numbers_times_and_abbreviations(self):
        self.assertEqual(list(en._tokens("Dr. A, 7:05 p.m.")), ["doctor", "A", ",", "seven", "oh", "five", "PM"])
        self.assertEqual(list(en._tokens("21st $2.01 8% ０４")), "twenty first two dollars and one cent eight percent zero four".split())
        self.assertEqual(list(en._tokens("Grok 4.7 + Live2D")), "Grok four point seven plus Live two D".split())
        self.assertEqual(list(en._tokens("v0.4.0")), "v zero point four point zero".split())
        self.assertEqual(len(list(en._tokens("1" * 2000))), 2000)
