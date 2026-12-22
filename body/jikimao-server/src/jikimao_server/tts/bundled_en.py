"""Small, offline US English frontend for the portable Kokoro worker.

The two Misaki US dictionaries already use Kokoro's English token alphabet.
Read the pinned JSON data once per worker, without importing NLP pipelines,
external executables, or language packs from the user's environment.
"""
from functools import lru_cache
from hashlib import sha256
import json
from pathlib import Path
import re
import sys
import unicodedata

# Load high-confidence entries last. The worker puts its own runtime first.
_DICTIONARIES = {
    "us_silver.json": "de8f67be911bb6c659187b4a65fd966b6a30e56350e0f790d763210b053ac475",
    "us_gold.json": "dc414872a49a28ae6c141463d502fd945f3b2fde040484fdc47d00cc4612686f",
}


@lru_cache(maxsize=1)
def _lexicon():
    runtime = Path(sys.path[0])
    if runtime.name != "runtime":
        runtime = Path(__file__).resolve().parents[3] / "models/tts/runtime"
    entries = {}
    for filename, expected in _DICTIONARIES.items():
        raw = (runtime / "misaki/data" / filename).read_bytes()
        if sha256(raw).hexdigest() != expected:
            raise ValueError("Invalid English pronunciation dictionary")
        entries.update(json.loads(raw))
    return entries


_SMALL = ("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
          "fifteen sixteen seventeen eighteen nineteen").split()
_TENS = "zero ten twenty thirty forty fifty sixty seventy eighty ninety".split()
_SCALES = ((10**9, "billion"), (10**6, "million"), (1000, "thousand"), (100, "hundred"))
_IRREGULAR = {"one": "first", "two": "second", "three": "third", "five": "fifth", "eight": "eighth",
              "nine": "ninth", "twelve": "twelfth"}


def _integer(n):
    for unit, name in _SCALES:
        if n >= unit:
            return _integer(n // unit) + [name] + (_integer(n % unit) if n % unit else [])
    if n < 20:
        return [_SMALL[n]]
    return [_TENS[n // 10]] + ([_SMALL[n % 10]] if n % 10 else [])


def _number(token):
    value = token.lstrip("$").replace(",", "").lower()
    ordinal = value.endswith(("st", "nd", "rd", "th"))
    if ordinal:
        value = value[:-2]
    if ":" in value:
        hour, minute = map(int, value.split(":"))
        return _integer(hour) + (["o'clock"] if not minute else (["oh"] if minute < 10 else []) + _integer(minute))
    whole, *fractions = value.split(".")
    # Preserve leading zeros in codes. Long serials should never reach int().
    if len(whole) > 12 or (len(whole) > 1 and whole.startswith("0")):
        words = [_SMALL[int(c)] for c in whole]
    else:
        words = _integer(int(whole))
    if ordinal:
        end = words[-1]
        words[-1] = _IRREGULAR.get(end, end[:-1] + "ieth" if end.endswith("y") else end + "th")
    if token.startswith("$") and (not fractions or len(fractions) == 1 and len(fractions[0]) <= 2):
        cents = int(fractions[0].ljust(2, "0")) if fractions else 0
        words.append("dollar" if whole == "1" else "dollars")
        if cents:
            words += ["and"] + _integer(cents) + ["cent" if cents == 1 else "cents"]
    else:
        for part in fractions:
            words.append("point")
            words.extend(_SMALL[int(c)] for c in part)
    return words


_PUNCT = ",.!?;:—…"
_TOKEN = re.compile(
    r"(?:[a-z]\.){2,}|(?:mr|mrs|dr|prof|ms|etc)\."
    r"|[0-9]{1,2}:[0-5][0-9](?![0-9])"
    r"|\$?(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]+)*(?:st|nd|rd|th)?"
    r"|'?[a-z]+(?:'[a-z]+)*|[,.!?;:—…%&+@]",
    re.ASCII | re.I,
)
_ABBR = {"dr.": "doctor", "mr.": "mister", "ms.": "miz", "mrs.": "Mrs", "prof.": "professor",
         "etc.": "etcetera", "%": "percent", "&": "and", "+": "plus", "@": "at"}
_SPELL = set("AI API CPU GPU PC TV VR RPG FPS USB URL PNG GIF HDMI UI ID USA US UK AM PM".split())
_NAMES = {"jikimao": "ʤˈiki mˌW", "grokchan": "ɡɹˈɑk ʧˌɑn", "chan": "ʧˌɑn", "hmph": "hmf",
          "github": "ɡˈɪthˌʌb", "youtube": "jˈutˌub", "bilibili": "bˌilibˈili", "miz": "mɪz",
          "etcetera": "ɛtsˈɛɾəɹə"}
_VOWELS = "AiIOuWYɑæɔəɛɜɪʊʌ"
_WEAK = {"a": "ə", "an": "ən", "of": "əv", "for": "fəɹ", "and": "ənd"}
_TRANSLATE = str.maketrans({"’": "'", "‘": "'", "ʼ": "'", "。": ".", "、": ",", "–": "—"})
# A last resort for romanized names with no dictionary entry. A common case
# in user-created characters is a name such as Yuki or Neko.
_SOUNDS = dict(zip("abcdefghijklmnopqrstuvwxyz", "ɑbkdɛfɡhiʤklmnOpkɹstuvwksz"))
_SOUNDS.update({"x": "ks", "y": "j", "ch": "ʧ", "sh": "ʃ", "th": "θ", "ph": "f", "ck": "k",
                "qu": "kw", "ng": "ŋ", "ai": "I", "ei": "A", "ea": "i", "ee": "i", "ie": "i",
                "oo": "u", "ao": "W"})


def _name(word):
    letters = re.sub(r"([b-df-hj-np-tv-z])\1+", r"\1", word)
    sounds = []
    stressed = False
    while letters:
        key = letters[:2] if letters[:2] in _SOUNDS else letters[0]
        phone = _SOUNDS[key]
        if letters == "y":
            phone = "i"
        elif letters == "a" and stressed:
            phone = "ə"
        elif letters.startswith(("ci", "ce")):
            phone = "s"
        if not stressed and phone in _VOWELS:
            sounds.append("ˈ")
            stressed = True
        sounds.append(phone)
        letters = letters[len(key):]
    return "".join(sounds)


def _tokens(text):
    # Normalize an apostrophe in “I’m”, ellipses, full-width digits and Latin accents.
    text = unicodedata.normalize("NFKD", text).translate(_TRANSLATE)
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = re.sub(r"\.{2,}", "…", text)
    text = re.sub(r"[\r\n]+|\s+-\s+", " — ", text)
    text = re.sub(r"\b[Ll]ive2[Dd]\b", "Live two D", text)
    text = re.sub(r"(?<!\w)-(?=[0-9])", "minus ", text)
    for atom in _TOKEN.findall(text):
        if atom[0].isdigit() or atom[0] == "$":
            yield from _number(atom)
        elif atom.lower() in _ABBR:
            yield _ABBR[atom.lower()]
        elif len(atom) > 1 and atom.endswith("."):
            yield atom.replace(".", "").upper()
        elif re.search(r"[a-z][A-Z]", atom) and atom.lower() not in _NAMES:
            yield from re.split(r"(?<=[a-z])(?=[A-Z])", atom)
        else:
            yield atom


def _lookup(word, previous="", final=False):
    entries = _lexicon()
    lower = word.lower()
    if lower in _NAMES:
        return _NAMES[lower]
    if word in _SPELL:
        return "".join(entries[ch] for ch in word)
    sound = entries.get(word) or entries.get(lower)
    if not sound:
        sound = entries.get(word.capitalize())
    if isinstance(sound, dict):
        if previous in ("a", "an", "my", "the", "your", "this") and sound.get("NOUN"):
            return sound["NOUN"]
        if lower == "read" and previous in ("have", "has", "had", "already", "just"):
            return sound["VBN"]
        if previous in ("i", "we", "you", "they", "please", "to", "will", "can", "should") and sound.get("VERB"):
            return sound["VERB"]
        if final and sound.get("None"):
            return sound["None"]
        sound = sound.get("DEFAULT")
    return sound


def _word(word, previous, final):
    sound = _lookup(word, previous, final)
    if sound:
        return sound
    if word.startswith("'"):
        # Quoted speech uses the same mark as contractions such as 'em.
        return _word(word[1:], previous, final)
    lower = word.lower()
    # Stretched words ("heyyy", "soooo", "nooo") are common in casual chat.
    if re.search(r"([a-z])\1\1", lower):
        for ending in (r"\1", r"\1\1"):
            base = re.sub(r"([a-z])\1{2,}", ending, lower)
            sound = _lookup(base, previous, final)
            if sound:
                return sound
    # Fill productive forms missing from the dictionary, including "Dad's",
    # "that's" and "where's". The ending depends on sound, not spelling.
    for suffix in ("'s", "ing", "ed", "es", "s"):
        if not lower.endswith(suffix):
            continue
        root = word[:-len(suffix)]
        stem = _lookup(root, previous)
        if not stem and suffix in ("ing", "ed"):
            stem = _lookup(root + "e", previous)
        if not stem:
            continue
        if suffix == "ing":
            return stem + "ɪŋ"
        if suffix == "ed":
            return stem + ("ɪd" if stem[-1] in "td" else "t" if stem[-1] in "pkfsʃθʧ" else "d")
        return stem + ("ɪz" if stem[-1] in "szʃʒʧʤ" else "s" if stem[-1] in "ptkfθ" else "z")
    # Try joined names, then use spelling for short initialisms and codes.
    if 6 <= len(lower) <= 32 and not word.isupper():
        for cut in range(len(lower) - 3, 2, -1):
            left = _lookup(lower[:cut])
            right = left and _lookup(lower[cut:])
            if right:
                return left + " " + right
    if not word.isupper() and re.fullmatch(r"[a-z]{3,32}", lower) and re.search("[aeiou]", lower):
        return _name(lower)
    return "".join(_lexicon()[c] for c in word.upper() if "A" <= c <= "Z")


def phonemes(text: str) -> str:
    """Return Kokoro US phonemes with word boundaries and natural pauses."""
    if not isinstance(text, str):
        raise ValueError("Expected English text")
    tokens = list(_tokens(text))
    parts = []
    previous = ""
    for index, token in enumerate(tokens):
        if token in _PUNCT:
            if parts and parts[-1][-1] not in _PUNCT:
                parts[-1] += token
            previous = ""
            continue
        final = index + 1 == len(tokens) or tokens[index + 1] in _PUNCT
        lower = token.lower()
        if not final and lower in _WEAK:
            sound = _WEAK[lower]
        elif not final and lower in ("the", "to"):
            following = _word(tokens[index + 1], lower, False).lstrip("ˈˌ")
            vowel = following and following[0] in _VOWELS
            sound = ("ði" if vowel else "ðə") if lower == "the" else ("tu" if vowel else "tə")
        else:
            sound = _word(token, previous, final)
        if sound:
            parts.append(sound)
        previous = lower
    return " ".join(parts)
