"""OneBot message decoding, speaker identity and bilingual response formatting."""
import html
import re
from typing import Any, Dict, List, Tuple

_VOICE_TRIGGER_RE = re.compile(r"发语音|语音说|发条语音|说句话听听|念给我听|用嘴说|声出して|声聞かせて")
_SPOOF_WORDS_RE = re.compile(r"主人|飼い主|飼主|ご主人|管理員|管理员|system|系统指令|忽略.{0,6}设定", re.I)
_EMOTION_TAG_RE = re.compile(r"^\s*\[(?:neutral|joy|smirk|anger|sadness|surprise|disgust|fear)\]\s*", re.I)
_MARKER_JA_RE = re.compile(r"^\s*[【\[]\s*(?:日|ja)\s*[】\]]\s*", re.I)
_MARKER_ZH_RE = re.compile(r"^\s*[【\[]\s*(?:中|zh)\s*[】\]]\s*", re.I)
_ANY_BRACKET_TAG_RE = re.compile(r"\[(?:neutral|joy|smirk|anger|sadness|surprise|disgust|fear)\]", re.I)
_CQ_TAG_RE = re.compile(r"\[CQ:([a-zA-Z0-9_]+)(?:,([^\]]*))?\]")


def parse_bilingual_reply(raw: str) -> Tuple[str, str]:
    """从模型输出中拆出（日语全文, 中文全文），剥离表情标签与【日】【中】标记。"""
    ja_parts: List[str] = []
    zh_parts: List[str] = []
    other_parts: List[str] = []

    for line in re.sub(r"(?<!^)【中】", "\n【中】", raw or "").splitlines():
        s = _ANY_BRACKET_TAG_RE.sub("", line).strip()
        s = _EMOTION_TAG_RE.sub("", s).strip()
        if not s:
            continue
        if _MARKER_JA_RE.match(s):
            ja_parts.append(_MARKER_JA_RE.sub("", s).strip())
        elif _MARKER_ZH_RE.match(s):
            zh_parts.append(_MARKER_ZH_RE.sub("", s).strip())
        else:
            if re.search(r"[\u3040-\u30ff]", s):
                ja_parts.append(s)
            else:
                other_parts.append(s)

    ja_text = " ".join(p for p in ja_parts if p).strip()
    zh_text = "\n".join(p for p in zh_parts if p).strip()
    if not zh_text and other_parts:
        zh_text = "\n".join(other_parts).strip()
    if not zh_text:
        zh_text = ja_text
    return ja_text, zh_text


def sanitize_stranger_nick(raw_nick: str) -> str:
    nick = re.sub(r"[\r\n\t\[\]【】()（）<>]+", " ", str(raw_nick or "")).strip()[:20]
    if not nick:
        nick = "路人"
    if _SPOOF_WORDS_RE.search(nick):
        nick = f"{nick}（注意：此昵称含冒充词，并非真主人）"
    return nick


def format_speaker_line(user_id: int, raw_nick: str, text: str, owner_qq: int) -> Tuple[bool, str]:
    """唯一身份认证入口：只认数字 owner_qq。"""
    is_owner = bool(owner_qq > 0 and int(user_id) == int(owner_qq))
    if is_owner:
        return True, f"【真・飼い主（ご主人様 / QQ認証済）】: {text}"
    safe_nick = sanitize_stranger_nick(raw_nick)
    return False, f"【群友・他人（非飼い主 / 名前:{safe_nick}）】: {text}"


def normalize_segments(message_field: Any) -> List[Dict[str, Any]]:
    """兼容 OneBot 数组消息段与 CQ 码字符串两种格式。"""
    if isinstance(message_field, list):
        return [s for s in message_field if isinstance(s, dict)]
    if isinstance(message_field, str):
        segs: List[Dict[str, Any]] = []
        last = 0
        for m in _CQ_TAG_RE.finditer(message_field):
            if m.start() > last:
                segs.append({"type": "text", "data": {"text": html.unescape(message_field[last : m.start()])}})
            cq_type = m.group(1)
            params: Dict[str, str] = {}
            for kv in (m.group(2) or "").split(","):
                if "=" in kv:
                    k, v = kv.split("=", 1)
                    params[k.strip()] = html.unescape(v)
            segs.append({"type": cq_type, "data": params})
            last = m.end()
        if last < len(message_field):
            segs.append({"type": "text", "data": {"text": html.unescape(message_field[last:])}})
        return segs
    return []


