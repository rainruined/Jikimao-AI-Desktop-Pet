"""Offline Mandarin for Kokoro 82M v1.0. Its tone marks follow the vowel, before a nasal coda."""

from functools import lru_cache
import re
import unicodedata

# The v1.0 tokenizer uses single affricate symbols and four pitch arrows.
# See https://huggingface.co/onnx-community/Kokoro-82M-v1.0-ONNX/blob/main/tokenizer.json
_INITIALS = dict(zip(
    "b p m f d t n l g k h j q x zh ch sh r z c s".split(),
    "p pʰ m f t tʰ n l k kʰ x ʨ ʨʰ ɕ ꭧ ꭧʰ ʂ ɻ ʦ ʦʰ s".split(),
))
_FINALS = {
    "ao": "au", "e": "ɤ", "en": "ən", "eng": "əŋ", "ang": "aŋ",
    "er": "ɚ", "o": "wo", "ong": "ʊŋ", "ing": "iŋ",
    "ia": "ja", "ian": "jɛn", "iang": "jaŋ", "iao": "jau", "ie": "je",
    "iou": "jou", "iong": "jʊŋ", "ua": "wa", "uai": "wai", "uan": "wan",
    "uang": "waŋ", "uei": "wei", "uen": "wən", "ueng": "wəŋ", "uo": "wo",
    "ü": "y", "üe": "ɥe", "üan": "ɥɛn", "ün": "yn",
}
_SPECIAL = {"m": "m", "n": "n", "ng": "ŋ", "hm": "hm", "hng": "hŋ",
            "o": "ɔ", "ê": "ɛ", "yo": "jɔ"}
_DIGITS = "零一二三四五六七八九"
_DIGIT_MAP = str.maketrans("0123456789", _DIGITS)
_TONES = {"1": "→", "2": "↗", "3": "↓", "4": "↘", "5": ""}
_TOKENS = re.compile(r"[\u3400-\u9fff〇]+|[a-zA-Z]+(?:[ '’-][a-zA-Z]+)*|[.,;:!?…—]+")


@lru_cache(maxsize=512)
def _syllable(base):
    from pypinyin.contrib.tone_convert import to_finals, to_initials

    if base in _SPECIAL:
        return _SPECIAL[base], ""
    initial = to_initials(base, strict=True)
    final = to_finals(base, strict=True, v_to_u=True)
    if not final:
        return "", ""
    rhyme = _FINALS.get(final, final)
    if final == "i" and initial in ("zh", "ch", "sh", "r", "z", "c", "s"):
        rhyme = "ɨ"
    split = -1 if rhyme.endswith(("n", "ŋ")) else len(rhyme)
    return _INITIALS.get(initial, "") + rhyme[:split], rhyme[split:]


def _integer(value, *, leading=True):
    if len(value) > 8 or value.startswith("0"):
        return value.translate(_DIGIT_MAP)
    if len(value) > 4:
        rest = value[-4:]
        head = _integer(value[:-4]) + "万"
        if rest == "0000":
            return head
        return head + ("零" if rest.startswith("0") else "") + _integer(rest.lstrip("0"), leading=False)
    out = ""
    for digit, unit in zip(value, ("千", "百", "十", "")[-len(value):]):
        if digit != "0":
            out += _DIGITS[int(digit)] + unit
        elif not out.endswith("零"):
            out += "零"
    if leading and out.startswith("一十"):
        out = out[1:]
    return out.rstrip("零")


def _numbers(text):
    text = text.replace("°C", "摄氏度").replace("°F", "华氏度")
    text = re.sub(r"(?<![0-9])([0-9]{4})[-/](0?[1-9]|1[0-2])[-/](0?[1-9]|[12][0-9]|3[01])(?![0-9])",
                  lambda m: f"{m[1]}年{int(m[2])}月{int(m[3])}日", text)
    text = re.sub(r"(?<![0-9])([01]?[0-9]|2[0-3]):([0-5][0-9])(?![0-9])",
                  lambda m: str(int(m[1])) + "点" + (m[2] + "分" if m[2] != "00" else "整"), text)
    text = re.sub(r"(?<![0-9])[0-9]{4}(?=年)", lambda m: m[0].translate(_DIGIT_MAP), text)
    text = re.sub(r"(?<=[0-9]),(?=[0-9]{3}(?![0-9]))", "", text)
    text = re.sub(r"(?<![0-9])[-−](?=[0-9])", "负", text)
    text = re.sub(r"(?<=[0-9])[-~](?=[0-9])", "到", text)

    def read(m):
        decimal = m[2].replace(".", "点").translate(_DIGIT_MAP)
        return ("百分之" if m[3] else "") + _integer(m[1]) + decimal

    return re.sub(r"([0-9]+)((?:\.[0-9]+)*)(%)?", read, text)


def _tones(text, readings):
    tones = [s[-1:] for s in readings] + [""]
    # Apply across phrase boundaries too. Keep dates, digit runs and ordinals intact.
    for i, ch in enumerate(text):
        before, after = text[i - 1] if i else "", text[i + 1:i + 2]
        if ch in "一不" and before and before == after:
            tones[i] = "5"
        elif ch == "不" and tones[i + 1] == "4":
            tones[i] = "2"
        elif (ch == "一" and after and before not in ("第", "周", "期", "拜")
              and after not in _DIGITS and tones[i + 1] in ("1", "2", "3", "4")):
            tones[i] = "2" if tones[i + 1] == "4" else "4"
    for i in reversed(range(len(text) - 1)):
        if tones[i] == tones[i + 1] == "3":
            tones[i] = "2"
    return tones[:-1]


def _mandarin(text):
    from pypinyin import Style, lazy_pinyin
    from pypinyin.seg.mmseg import seg

    readings = lazy_pinyin(text, style=Style.TONE3, neutral_tone_with_five=True,
                           errors=lambda unknown: [""] * len(unknown))
    tones = _tones(text, readings)
    start = 0
    for word in seg.cut(text):
        parts = []
        for i in range(start, start + len(word)):
            if tones[i] in _TONES:
                vowel, coda = _syllable(readings[i][:-1])
                if vowel:
                    parts.append(vowel + _TONES[tones[i]] + coda)
        start += len(word)
        if parts:
            yield "".join(parts)


def phonemes(text: str) -> str:
    """Read spoken text. Keep English words on the same local model and voice."""
    text = unicodedata.normalize("NFKC", text).replace("。", ".").replace("、", ",")
    text = _numbers(re.sub("Live2D", "Live two D", text, flags=re.I))
    words = []
    for token in _TOKENS.findall(text):
        if token[0].isascii() and token[0].isalpha():
            if __package__:
                from .bundled_en import phonemes as english
            else:
                from bundled_en import phonemes as english
            word = english(token)
            if word:
                words.append(word)
        elif token[0] in ".,;:!?…—":
            if words:
                words[-1] += "…" if token.startswith("...") else token[:2]
        else:
            words.extend(_mandarin(token))
    return " ".join(words)
