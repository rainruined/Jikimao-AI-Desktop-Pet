"""Conservative delivery cues for Japanese chat. Retain no request text between lines."""
import re
import unicodedata


_QUIET_REQUEST = re.compile(
    r"小[声聲](?:一?[点點]|些|说|說|聊)|[轻輕][声聲](?:[点點]|说|說|聊)|说悄悄话|低声说|别吵醒|別吵醒|"
    r"小声で|声を落として|静かに話|ささやいて|囁いて|起こさないで"
)
_CANCEL_QUIET = re.compile(r"不用小声|别小声|不要小声|不用轻声|不用说悄悄话|普通に話|ささやかないで")
_SOFT = re.compile(
    r"おやすみ(?:なさい)?(?:[。!…ねっ〜ー]|$)|そっと眠|いい夢|静かにね|起こさないように|"
    r"ここだけの(?:話|秘密)|ないしょだよ|内緒だよ|ぎゅっ?てして|もう少しだけ[、…]*そばにいて|"
    r"もうちょっとだけ[、…]*[撫な]でて|眠くなってきた"
)
_SURPRISE = re.compile(r"^(?:ええ?っ|えええ+|うそっ?|ひゃっ?|わっ|まさか|ほんとにっ|嘘でしょ)[!?、…]|^びっくりした[!。]")
_SAD = re.compile(r"(?:さみしい|寂しい|かなしい|悲しい|泣きそう|置いていかないで|行かないで)(?:よ|ね|な|にゃ|かも|[。…]|$)")
_SULK = re.compile(r"^(?:むー+|もうっ|ふんっ?|ずるい|知らないもん|べつに.+ないし)[!。…、]|勘違いしないでよ")
_BRIGHT = re.compile(r"^(?:えへへ|やった[ぁーっ]*|わーい|ふふっ|ただいまっ)|(?:うれしい|嬉しい|大好き)(?:よ|ね|な|にゃ|[!。…]|$)")


def quiet_request(text):
    if not isinstance(text, str):
        return False
    line = re.sub(r"\s+", "", text[:512])
    return bool(_QUIET_REQUEST.search(line) and not _CANCEL_QUIET.search(line))


def delivery_cue(text, *, quiet=False, explicit=False):
    """Quiet speech is compatible with a smile. Otherwise prefer the model's emotion."""
    if quiet:
        return "soft"
    line = re.sub(r"\s+", "", unicodedata.normalize("NFKC", text[:256])).lstrip(".…。「『")
    if _SOFT.search(line):
        return "soft"
    if explicit:
        return None
    # Do not use a sudden interjection style for an entire long explanation.
    if len(line) <= 22 and _SURPRISE.search(line):
        return "reaction"
    for pattern, key in ((_SAD, "sad"), (_SULK, "sulk"), (_BRIGHT, "bright")):
        if pattern.search(line):
            return key
    return None
