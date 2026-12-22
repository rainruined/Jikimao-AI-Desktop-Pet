"""Read expression controls on assistant text only, before language segmentation."""
from collections.abc import Mapping
import re

# Keep inactive outfit tags recognizable when replaying an older conversation.
_COMMON = frozenset("""
anger awakened blush cheek disgust embarrassed fear giggle joy neutral queen sadness shy
skeptical sleepy smile smirk star stunned surprise wink_l wink_r happy angry sad surprised
shocked laughing wink cry crying curious confused thinking grin pout proud tired annoyed
""".split())
_LANGS = frozenset("""
英 英文 英语 英語 日 日本語 日语 日文 中 中文 中国語 韩 韓 韩语 韩文 韓国語 한국어
en english ja jp japanese zh zh-cn chinese ko kr korean
""".split())
_RESERVED = _LANGS.union({"think", "thinking_internal", "analysis", "tool", "system", "assistant", "user", "silent"})
_LABEL = r"[\[【［][ \t]*(?:" + "|".join(sorted(_LANGS)) + r")[ \t]*[\]】］]"
_NEXT_LABEL = re.compile(_LABEL, re.I)
_KEY = r"\w[\w .-]{0,62}[\w-]|\w"
_WRAPPED = re.compile(
    r"(?P<link>(?:https?://|www\.)\S+)|"
    r"(?<!\\)(?:\*{1,2})?(?P<open>[\[【［](?:[ \t]*[\[【［])?)[ \t]*"
    r"(?:(?P<explicit>emotion|expression|表情)[ \t]*[:：][ \t]*|[:：][ \t]*)?(?P<key>" + _KEY + r")"
    r"[ \t]*(?P<close>[\]】］](?:[ \t]*[\]】］])?)(?:\*{1,2})?(?!\()", re.I)
# Some models use role-play notation instead. Only accept these variants at
# the beginning of an utterance, never emphasis or parentheses inside prose.
_STAGE = re.compile(
    r"(?im)(?P<label>" + _LABEL + r"|^)[ \t]*(?P<open>[(（<]|\*{1,2})[ \t]*"
    r"(?P<key>" + _KEY + r")[ \t]*(?P<close>[)）>]|\*{1,2})")
_PAIRS = {"(": ")", "（": "）", "<": ">", "*": "*", "**": "**"}
_BARE = re.compile(
    r"(?im)(?P<label>" + _LABEL + r"|^)[ \t]*(?P<key>[\w-]{1,64})[ \t]*"
    r"(?:(?P<colon>[:：])[ \t]*|(?=\r?$)|(?=" + _LABEL + r"))")
# Private delimiters separate controls from ordinary brackets, links and language
# labels during parsing. They never leave the parser or enter a conversation.
CONTROL = re.compile("\ue100([^\ue100\ue101\n]{1,64})\ue101")
TRAILING = re.compile(CONTROL.pattern + r"\s*$")


def _keys(model):
    mapping = getattr(model, "emo_map", None)
    if not isinstance(mapping, Mapping):
        return _COMMON
    return _COMMON.union(k.lower() for k in mapping if isinstance(k, str) and re.fullmatch(_KEY, k))


def tokenize_tags(text: str, model=None, *, final=True) -> str:
    """Separate tag variants from dialogue without mangling normal punctuation."""
    if not text:
        return text
    keys = _keys(model)
    text = text.replace("\ue100", "").replace("\ue101", "")

    def replace(m):
        if m.re is _WRAPPED:
            if m["link"] or (len(m["open"]) == 1) != (len(m["close"]) == 1):
                return m[0]
            if m["explicit"] and m["key"].lower() not in keys:
                # A fabricated [expression:...] is still a silent instruction.
                return ""
        key = m["key"].strip().lower()
        if key in _RESERVED or key not in keys:
            return m[0]
        control = "\ue100" + key + "\ue101"
        if m.re is _STAGE:
            return m["label"] + control if _PAIRS[m["open"]] == m["close"] else m[0]
        if m.re is _BARE:
            if m["label"] and not m["colon"]:
                # An explicitly labelled one-word translation is speech. Wait
                # for the next row before scheduling speculative synthesis.
                rest = m.string[m.end():].lstrip()
                if (not rest and final) or _NEXT_LABEL.match(rest):
                    return m[0]
            return m["label"] + control
        return control

    text = _WRAPPED.sub(replace, text)
    if any(c in text for c in "（(<*"):
        text = _STAGE.sub(replace, text)
    # Recognize a bare control line or a leading "smirk:" label, never a
    # matching word inside a sentence. Preserve a one-word spoken answer.
    if any(c in text for c in "\n:：【［["):
        text = _BARE.sub(replace, text)
    return text


def normalize_tags(text: str, model=None) -> str:
    return CONTROL.sub(r"[\1]", tokenize_tags(text, model))


def strip_tags(text: str, model=None) -> str:
    marked = tokenize_tags(text, model)
    if marked == text:
        return text
    # Keep the row count, including a blank slot in a bilingual pair.
    return "\n".join(CONTROL.sub("", line).strip(" \t") if "\ue100" in line else line
                     for line in marked.split("\n"))
