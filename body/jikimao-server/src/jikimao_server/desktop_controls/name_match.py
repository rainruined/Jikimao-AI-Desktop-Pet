"""Local-only name matching. Scores compare names, never the contents of files."""
from functools import lru_cache
from difflib import SequenceMatcher
from pathlib import Path
import re
import unicodedata

# Short kana sequences sometimes replace Chinese syllables during Japanese ASR.
# Use their consonants only when a shared Han prefix and an explicit drive exist.
_KANA = {c: k for k, row in (
    ("k", "カキクケコ"), ("g", "ガギグゲゴ"), ("s", "サシスセソザジズゼゾ"),
    ("t", "タチツテト"), ("d", "ダヂヅデド"), ("n", "ナニヌネノ"),
    ("h", "ハヒフヘホ"), ("f", "フ"), ("b", "バビブベボ"), ("p", "パピプペポ"),
    ("m", "マミムメモ"), ("y", "ヤユヨ"), ("r", "ラリルレロ"), ("w", "ワヲ"),
) for c in row}
_VARIANT = re.compile(r"(?:bt|backup|copy|old|bak|副本|备份|旧版)\d*$")
_CATEGORIES = (
    ("动漫", "动画", "番剧", "新番", "アニメ", "anime"),
    ("下载", "下载目录", "downloads", "ダウンロード"), ("桌面", "desktop", "デスクトップ"),
    ("照片", "相片", "photos", "pictures", "写真"), ("文档", "documents", "ドキュメント"),
    ("音乐", "music", "音楽"), ("电影", "movies", "映画"), ("视频", "videos", "動画"),
)
_HAN = re.compile(r"[\u3400-\u9fff]")


@lru_cache(maxsize=1)
def readings():
    data = Path(__file__).with_name("phonetic_groups.txt")
    by_char = {}
    for line in data.read_text("utf-8").splitlines():
        if line and not line.startswith("#"):
            syllable, chars = line.split(" ", 1)
            by_char.update(dict.fromkeys(chars, syllable))
    return by_char


def compact(name):
    return "".join(c for c in unicodedata.normalize("NFKC", name).casefold() if c.isalnum())


def _ordered(needle, value):
    it = iter(value)
    return all(c in it for c in needle)


def _one_edit(a, b):
    """One insertion/deletion, substitution, or adjacent transposition."""
    if len(a) > len(b):
        a, b = b, a
    if len(b) > len(a) + 1:
        return False
    i = next((i for i, c in enumerate(a) if c != b[i]), len(a))
    if len(a) < len(b):
        return a[i:] == b[i+1:]
    return (a[i+1:] == b[i+1:] or
            (a[i:i+2] == b[i:i+2][::-1] and a[i+2:] == b[i+2:]))


def spoken_drive_folder(label, folders):
    """Recover a clipped, repeated syllable only among enrolled folder names."""
    # Japanese recognition can use 々 for a repeated Chinese syllable and
    # leave a small kana vowel in place of the preceding consonant.
    key = re.sub(r"([一-鿿])々", r"\1\1", label)
    if not re.fullmatch(r"[一-鿿][一-鿿ァィゥェォ]{1,5}[一-鿿]{2}", key):
        return ""
    sounds = readings()
    vowels = dict(zip("ァィゥェォ", "aiueo"))
    heard = [sounds.get(c, c) for c in key]
    matches = set()
    for name in set(folders.values()):
        # Do not drop suffixes like BT or a version number to force a match.
        if len(name) not in (len(key), len(key) + 1) or not all(c in sounds for c in name):
            continue
        target = [sounds[c] for c in name[:len(key)]]
        if target[-2] != target[-1] or heard[-2] != target[-2]:
            continue
        if all(a == b for a, b in zip(heard[:-1], target[:-1])) and heard[-1][0] == target[-1][0]:
            matches.add(name)
        elif (heard[-1] == target[-1] and sum(a in vowels for a in heard) == 1
              and all(a == b or a in vowels and vowels[a] in b for a, b in zip(heard, target))):
            matches.add(name)
    return matches.pop() if len(matches) == 1 else ""


def enrolled_folder(label, reading, text, drive, *, spoken):
    """Compare the model's spelling and independent pronunciation to local vocabulary."""
    from .commands import _folder_aliases
    from .launch_intent import drive_vocabulary

    aliases = _folder_aliases(spoken=True)
    if not aliases:
        return label
    key = compact(label)
    # Keep the explicitly requested variant, even if the recognizer dropped it.
    bt = bool(re.search(r"(?<![a-z])bt(?![a-z])|ビーティー", compact(text)))
    if bt and not key.endswith("bt"):
        label, key = label + "bt", key + "bt"
    if spoken and drive:
        aliases = {**drive_vocabulary(drive, aliases), **aliases}
    def variant(value):
        match = _VARIANT.search(compact(value))
        return match[0] if match else ""

    suffix = variant(key)
    exact = aliases.get(label.casefold())
    if exact and suffix == variant(exact):
        return exact
    sounds = readings()

    def sound(value):
        word = compact(value)
        word = re.sub(r"([一-鿿])々", r"\1\1", word)
        word = "".join(sounds.get(c, c) for c in word)
        word = "".join(chr(ord(c) - 96) if "ァ" <= c <= "ヶ" else c for c in word)
        return word.replace("ー", "").replace("shin", "xin").replace("mya", "mia")

    inputs = {sound(key)}
    if spoken and reading and not re.search(r"\d", key):
        inputs.add(sound(reading))
    # ITN can turn a syllable inside a foreign name into a numeral. Preserve
    # actual episode numbers and compare only enrolled directory pronunciations.
    if spoken and drive and re.fullmatch(r"[一-鿿]+\d[一-鿿]+", key):
        inputs.add(sound(key.translate(str.maketrans("0123456789", "零一二三四五六七八九"))))
    matches = {}
    for alias, name in aliases.items():
        if suffix != variant(name):
            continue
        target = sound(alias)
        for heard in inputs:
            if not heard or not target:
                continue
            if heard == target:
                score = 1.
            elif (spoken and drive and len(heard) >= 6 and len(target) >= 6
                  and heard[:2] == target[:2] and not re.search(r"\d", heard + target)):
                # A clipped ending can be missing the last few syllables.
                prefix = target[:len(heard)]
                score = max(SequenceMatcher(None, heard, target).ratio(),
                            SequenceMatcher(None, heard, prefix).ratio() * .97)
                if score < .84:
                    continue
            else:
                continue
            matches[name] = max(matches.get(name, 0.), score)
    if matches:
        best = max(matches.values())
        top = [name for name, score in matches.items() if best - score < .05]
        if len(top) == 1:
            return top[0]
    return label


# Japanese ASR may render the same Chinese reduplication using different
# kanji (e.g. 美美 as 未未). Only use this on spoken, drive-scoped names.
# Require the first syllable, position and consonant of a doubled syllable,
# and the rest of the onset sequence to agree. Never invent a path.
def _spoken_stem(key, sounds):
    matched = re.fullmatch(r"([\u3400-\u9fff]{2,6})([\u3400-\u9fff])\2[\u3400-\u9fff]{0,2}[ぁ-ゖ]{0,4}", key)
    if not matched:
        return None
    head, repeat = matched.groups()
    if any(c not in sounds for c in head + repeat):
        return None
    # ば / ぱ / は or ふ can alternate in the rendering of the middle syllable.
    middle = "".join(sounds[c][0] for c in head[1:]).translate(str.maketrans("bpf", "hhh"))
    # Japanese on-readings of these characters start with /m/ even when
    # the Mandarin reading starts with w (e.g. 未 = mi, 味 = mi).
    initial = "m" if repeat in "未味微万無舞望" else sounds[repeat][0]
    return sounds[head[0]], middle, initial


class Query:
    """Prefer exact, stem, partial, phonetic, then approximate matches, in that order."""
    def __init__(self, text, *, spoken_drive=False, scoped=False):
        self.key = compact(text)
        self.single = scoped and bool(_HAN.fullmatch(self.key))
        self.digits = re.findall(r"\d+", self.key)
        self.sounds = readings()
        self.sound = "".join(self.sounds.get(c, c) for c in self.key)
        self.variant = _VARIANT.search(self.key)
        self.categories = next((group for group in _CATEGORIES if self.key in group), ())
        self.doubled = (_spoken_stem(self.key, self.sounds)
                        if spoken_drive and re.search(r"[ぁ-ゖ]", self.key) else None)
        self.kana = ""
        if spoken_drive and re.fullmatch(r"[\u3400-\u9fff]+[ァ-ヺぁ-ゖー]{2,}[\u3400-\u9fff]?", self.key):
            self.prefix = re.match(r"[\u3400-\u9fff]+", self.key)[0]
            self.tail = self.key[-1] if _HAN.fullmatch(self.key[-1]) else ""
            self.kana = "".join(_KANA.get(chr(ord(c)+96) if "ぁ" <= c <= "ゖ" else c, "")
                                for c in self.key)

    def score(self, name):
        """Return zero if the candidate lacks enough evidence to open or offer."""
        q = self.key
        if not q:
            return 0
        t = compact(name)
        if t == q:
            return 120
        if self.single:
            return 90 if q in t else 0
        if len(q) < 2 or not t:
            return 0
        if self.digits and not all(d in re.findall(r"\d+", t) for d in self.digits):
            return 0
        if self.variant and not t.endswith(self.variant[0]):
            return 0
        if q in t:
            return (104 if t.startswith(q) else 98) + round(6 * len(q) / len(t))
        if self.categories and any(t.startswith(word) for word in self.categories):
            return 88
        if len(q) > 2 and len(t) >= len(q) and len(t) <= 2 * len(q) + 4 and _ordered(q, t):
            return 92 if t.startswith(q[0]) else 85
        if len(q) >= 4 and abs(len(q) - len(t)) <= 1 and _one_edit(q, t):
            return 89
        if not _HAN.search(t) or len(t) > 3 * len(q) + 10:
            return 0
        # Avoid phonetic work on unrelated entries in large directories.
        if _HAN.match(q) and q[0] not in t and self.sounds.get(q[0], q[0]) != self.sounds.get(t[0], t[0]):
            if not any(self.sounds.get(c) == self.sounds.get(q[0], q[0]) for c in t):
                return 0
        pronunciations = [self.sounds.get(c, c) for c in t]
        sound = "".join(pronunciations)
        if self.sound == sound:
            return 108
        if self.doubled and _spoken_stem(_VARIANT.sub("", t), self.sounds) == self.doubled:
            return 85
        if len(self.sound) >= 4 and self.sound in sound:
            return 100 if sound.startswith(self.sound) else 96
        initials = "".join(p[0] for p in pronunciations)
        if self.kana and len(self.kana) >= 2 and t.startswith(self.prefix) and (not self.tail or t.endswith(self.tail)):
            rest = initials[len(self.prefix):]
            if len(rest) <= len(self.kana) + 2 and _ordered(self.kana, rest):
                return 84
        if q.isascii() and q.isalpha() and len(q) >= 3:
            if q == initials:
                return 99
            if len(q) >= 4 and initials.startswith(q):
                return 91
        if len(self.sound) >= 6 and abs(len(self.sound)-len(sound)) <= 1 and _one_edit(self.sound, sound):
            return 88
        if len(q) >= 4 and _HAN.match(q) and t.startswith(q[0]) and len(t) <= len(q)+2:
            q_heads = "".join(self.sounds.get(c, c)[0] for c in q)
            if initials.startswith(q_heads):
                return 86
        return 0


def is_copy(name, other):
    """Only break a tie between a base and its own suffixed sibling."""
    key = compact(name)
    return key != compact(other) and _VARIANT.sub("", key) == compact(other)
