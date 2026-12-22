"""Offline text processing for the bundled Japanese Kokoro voices."""
from functools import lru_cache
from pathlib import Path
import re
import unicodedata

if __package__:
    from .kokoro_ja import _PUNCT, _word
else:
    from kokoro_ja import _PUNCT, _word


@lru_cache(maxsize=1)
def _reader():
    # The portable runtime ships only the Open JTalk extension and its dictionary.
    # Do not invoke the convenience API, which may download additional resources.
    from pyopenjtalk import openjtalk

    dictionary = Path(openjtalk.__file__).parent / "dictionary"
    if not all((dictionary / file).is_file() for file in ("char.bin", "matrix.bin", "sys.dic", "unk.dic")):
        raise FileNotFoundError("Bundled Japanese pronunciation dictionary is incomplete")
    return openjtalk.OpenJTalk(dn_mecab=str(dictionary).encode("utf-8"))


# Preserve ordinary initialisms such as PC/API. The dictionary spells unknown
# Latin brands letter by letter, which can turn a short reply into a monologue.
_NAMES = {
    "grok": "グロック", "jikimao": "とてもねこ", "gemini": "ジェミニ",
    "chatgpt": "チャットジーピーティー", "deepseek": "ディープシーク", "github": "ギットハブ",
    "discord": "ディスコード", "bilibili": "ビリビリ", "tiktok": "ティックトック", "steam": "スチーム",
    "live2d": "ライブツーディー",
}
_NAMES_RE = re.compile(r"(?<![a-z])(" + "|".join(_NAMES) + r")(?![a-z])", re.I | re.ASCII)


def _normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).strip()
    text = re.sub(r"(?<![、。,.!?])[\r\n]+", "、", text.replace("\r\n", "\n"))
    text = re.sub(r"\.{2,}", "…", text)
    text = re.sub(r"(?<=\d)[~〜](?=\d)", "から", text)
    text = re.sub(r"(?<=[ぁ-んァ-ンー])[~〜]+", "ー", text)
    text = re.sub(r"(?<![a-zA-Z])w{2,}(?![a-zA-Z.])", "", text)
    text = re.sub(r"(?<![\d:])([01]?\d|2[0-3]):([0-5]\d)(?![\d:])",
                  lambda m: f"{int(m[1])}時" + (f"{int(m[2])}分" if int(m[2]) else ""), text)
    return _NAMES_RE.sub(lambda m: _NAMES[m[0].lower()], text)


def phonemes(text: str) -> str:
    """Return Kokoro IPA with spaces between Japanese accent phrases."""
    text = _normalize(text)
    if not text:
        return ""
    # Keep the core counter and numeral readings. The optional adjustment
    # pass in pyopenjtalk-plus imports extra dictionaries excluded from the app.
    tokens = _reader().run_frontend(text, modify_numeral_reading=False)
    parts = []
    for token in tokens:
        surface = token["string"].strip()
        if token["mora_size"] > 0:  # includes the spoken decimal point in 3.8
            sound = _word(token["pron"])
            if parts and (token.get("chain_flag") == 1 or sound.startswith(("ʔ", "ː"))):
                parts[-1] += sound
            elif sound:
                parts.append(sound)
        elif parts and surface in _PUNCT:
            pause = _PUNCT[surface]
            if not parts[-1].endswith(pause):
                parts[-1] += pause
    return re.sub(r"ː+", "ː", re.sub(r"ʔ +", "ʔ", " ".join(parts)))
