"""Local reply language. A turn keeps its language even if settings change mid-reply."""
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Literal

from pydantic import BaseModel, ConfigDict, ValidationError

from .memory_scope import atomic_write, memory_root, write_lock


Language = Literal["default", "zh", "ja", "ko", "en"]
_turn: ContextVar[Language | None] = ContextVar("conversation_language", default=None)


class ConversationLanguage(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    language: Language


def _path():
    return memory_root() / "conversation_language.local.json"


def read_language() -> ConversationLanguage:
    try:
        return ConversationLanguage.model_validate_json(_path().read_bytes())
    except (OSError, ValidationError):
        return ConversationLanguage(language="default")


def save_language(value: ConversationLanguage) -> ConversationLanguage:
    path = _path()
    with write_lock(path):
        atomic_write(path, value.model_dump_json())
    return value


def current_language() -> Language:
    return _turn.get() or read_language().language


@contextmanager
def language_turn():
    # Observer and reminder tasks can inherit an older turn's ContextVar.
    # A new turn always takes a fresh snapshot from this installation.
    language = read_language().language
    token = _turn.set(language)
    try:
        yield language
    finally:
        _turn.reset(token)


_REPLY = {
    "zh": "只用自然的简体中文对话。保留用户指定的称呼和专名。",
    "ja": "自然な日本語だけで話す。指定された呼び名と固有名詞をそのまま使う。",
    "ko": "자연스러운 한국어로만 대답하세요. 지정된 호칭과 고유명사는 그대로 쓰세요.",
    "en": "Reply only in natural English. Keep the chosen form of address and proper names as written.",
}


def reply_prompt(system: str, language: Language) -> str:
    """Change only the runtime output rules, never a saved persona or past message."""
    if language == "default":
        return system
    # The public launcher and role editor both supply explicit paired-output
    # instructions. Keep their adjacent tool, privacy and expression rules.
    system = system.replace(
        "会話の形式は過去ログや入力言語に関係なく毎回同じ。必要なら表情タグ一つ、その後に"
        "【日】日本語の台詞を一行、改行して【中】同じ台詞の自然な簡体字訳を一行。"
        "長い時もこの順に短い二行を繰り返す。必ず翻訳を完了する。", ""
    ).replace("逐句按【日】自然简短的日语。【中】对应的简体中文翻译。的格式交替输出。", "")
    return (
        system + "\n\n【本轮对话语言】" + _REPLY[language]
        + " 此设置取代角色、旧对话、语音和陪看提示中的语言及双语格式要求。"
        "只说角色的话，不输出译文、语言标签、思考过程或工具参数。每句话单独一行。"
        "原有表情、工具调用权限、[silent] 和隐私规则保持不变。"
    )
