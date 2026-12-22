"""Japanese speech tests that require neither voice downloads nor user data."""
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from jikimao_server.tts import bundled_ja as ja
from jikimao_server.tts.kokoro_ja import _word


def token(surface, reading="", join=False):
    return {"string": surface, "pron": reading, "mora_size": len(reading), "chain_flag": int(join)}


class TestBundledJapanese(TestCase):
    def test_number_clock_and_names(self):
        text = ja._normalize("Ｇｒｏｋちゃん、Ｇｅｍｉｎｉと１２：０５にLive2DのAPIを見て。")
        self.assertEqual(text, "グロックちゃん、ジェミニと12時5分にライブツーディーのAPIを見て。")
        self.assertEqual(ja._normalize("18:00、3.8と5〜6"), "18時、3.8と5から6")
        self.assertEqual(ja._normalize("元気？\nおーい〜！"), "元気?\nおーいー!")
        self.assertEqual(ja._normalize("眠い……"), "眠い…")

    def test_accent_phrases_and_decimal_point(self):
        tokens = [
            token("ご", "ゴ"), token("主人", "シュジン", True), token("様", "サマ", True), token("、"),
            token("三", "サン"), token("．", "テン", True), token("八", "ハチ"), token("倍", "バイ", True),
            token("？"), token("？"), token("！"),
        ]
        with patch.object(ja, "_reader") as reader:
            reader.return_value.run_frontend.return_value = tokens
            self.assertEqual(ja.phonemes("ご主人様、３．８倍？？！"), "ɡoɕɨʥiɴsama, saɴteɴ haʨibai?!")
            reader.return_value.run_frontend.assert_called_once_with(
                "ご主人様、3.8倍??!", modify_numeral_reading=False
            )

    def test_kana_and_reactions(self):
        self.assertEqual(_word("グロックチャン"), "ɡɯɾoʔkɯʨaɴ")
        self.assertEqual(_word("キョーワ"), "kʲoːβa")
        self.assertEqual(_word("ウィイェティ"), "βijetʲi")
        self.assertEqual(_word("バンパイア"), "bampaia")
        self.assertEqual(_word("ヮヰヱ"), "βaie")
        with patch.object(ja, "_reader") as reader:
            reader.return_value.run_frontend.return_value = [
                token("！"), token("きゃ", "キャ"), token("っ", "ッ"), token("…"), token("…"),
                token("わ", "ワ"), token("〜", "ー", True), token("！"), token("？"),
            ]
            self.assertEqual(ja.phonemes("きゃっ……わ〜!?"), "kʲaʔ… βaː!?")

    def test_no_words_or_dictionary(self):
        with patch.object(ja, "_reader") as reader:
            self.assertEqual(ja.phonemes("　"), "")
            reader.assert_not_called()
            reader.return_value.run_frontend.return_value = [token("？"), token("…")]
            self.assertEqual(ja.phonemes("？…"), "")
        binding = SimpleNamespace(__file__=__file__)
        ja._reader.cache_clear()
        with patch.dict("sys.modules", {"pyopenjtalk": SimpleNamespace(openjtalk=binding)}):
            with self.assertRaises(FileNotFoundError):
                ja.phonemes("おかえり")
