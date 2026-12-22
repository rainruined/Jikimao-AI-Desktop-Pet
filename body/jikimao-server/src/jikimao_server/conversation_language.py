"""Local reply language. A turn keeps its language even if settings change mid-reply."""
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Literal, cast

from pydantic import BaseModel, ConfigDict, ValidationError

from .memory_scope import atomic_write, bind_role, current_role, memory_dir, memory_root, write_lock


Language = Literal[
    "default", "zh", "ja", "ko", "en",
    "zh-ja", "zh-ko", "zh-en",
    "ja-zh", "ja-ko", "ja-en",
    "ko-zh", "ko-ja", "ko-en",
    "en-zh", "en-ja", "en-ko",
]
LANG_TAGS = {"ja": "【日】", "zh": "【中】", "en": "【英】", "ko": "【韩】"}
_PAIRS = {f"{a}-{b}": (a, b) for a in LANG_TAGS for b in LANG_TAGS if a != b}
_turn: ContextVar[tuple[str, Language] | None] = ContextVar("conversation_language", default=None)
_defaults = {}


def initial_reply_language(spoken: Literal["ja", "en"], installed: str | None) -> Language:
    """Keep the character's spoken language. Translate only when needed."""
    subtitles = installed if installed in LANG_TAGS else "zh"
    if spoken == subtitles:
        return spoken
    if spoken == "ja" and subtitles == "zh":
        # Existing Chinese installations show the translation above the original.
        return "default"
    return cast(Language, f"{spoken}-{subtitles}")


def publish_language_defaults(defaults: dict[str, Language], *, fallback: Language = "default") -> None:
    """Scope starter settings and the new-character fallback to this installation."""
    global _defaults
    root = memory_root()
    _defaults = {(root, None): fallback, **{(root, uid): value for uid, value in defaults.items()}}


def default_language() -> Language:
    root = memory_root()
    return _defaults.get((root, current_role()), _defaults.get((root, None), "default"))


def language_pair(language: str) -> tuple[str, str] | None:
    """Explicit speaker/subtitle pairs only. Legacy default keeps its own pipeline."""
    return _PAIRS.get(language)


def primary_language(language: str) -> str:
    pair = language_pair(language)
    return pair[0] if pair else language


class ConversationLanguage(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    language: Language


def _path():
    return memory_dir() / "conversation_language.local.json"


def read_language() -> ConversationLanguage:
    try:
        return ConversationLanguage.model_validate_json(_path().read_bytes())
    except (OSError, ValidationError):
        return ConversationLanguage(language=default_language())


def save_language(value: ConversationLanguage) -> ConversationLanguage:
    path = _path()
    with write_lock(path):
        atomic_write(path, value.model_dump_json())
    return value


def current_language() -> Language:
    snapshot = _turn.get()
    if snapshot is not None and snapshot[0] == current_role():
        return snapshot[1]
    return read_language().language


@contextmanager
def language_turn(role: str | None = None):
    # Observer and reminder tasks can inherit an older turn's ContextVar.
    # Pin the language of the character that owns this particular turn.
    with bind_role(current_role() if role is None else role):
        language = read_language().language
        token = _turn.set((current_role(), language))
        try:
            yield language
        finally:
            _turn.reset(token)


_LANG_NAMES = {"zh": "Simplified Chinese", "ja": "Japanese", "ko": "Korean", "en": "English"}
_REPLY = {code: f"Reply only in natural {name}." for code, name in _LANG_NAMES.items()}


def _paired_reply(first: str, second: str) -> str:
    spoken, subtitle = _LANG_NAMES[first], _LANG_NAMES[second]
    return (
        f"Speak in {spoken} and translate each sentence into {subtitle}. "
        "Write two lines per sentence in this order, including the markers.\n"
        f"{LANG_TAGS[first]}Write one short sentence in natural {spoken}, in your own voice.\n"
        f"{LANG_TAGS[second]}Translate that sentence into natural {subtitle}, keeping its meaning and tone.\n"
        "Always finish the translation before starting another pair. If you use an expression tag, "
        "place it once before the first marker of the pair. If your profile gives your name in "
        "different languages, use the corresponding name on each line. Keep other names and the "
        "user's chosen form of address as written on both lines."
    )


# BasicMemoryAgent detects the original bilingual mode from these two markers
# before a turn starts. Explicit choices replace the whole rule for that turn.
DEFAULT_REPLY_RULE = _paired_reply("ja", "zh")
_BASE_REPLY_RULES = (
    DEFAULT_REPLY_RULE,
    "会話の形式は過去ログや入力言語に関係なく毎回同じ。必要なら表情タグ一つ、その後に"
    "【日】日本語の台詞を一行、改行して【中】同じ台詞の自然な簡体字訳を一行。"
    "長い時もこの順に短い二行を繰り返す。必ず翻訳を完了する。",
    "逐句按【日】自然简短的日语。【中】对应的简体中文翻译。的格式交替输出。",
)


def reply_prompt(system: str, language: Language) -> str:
    """Change only the runtime output rules, never a saved persona or past message."""
    if language == "default":
        return system
    for rule in _BASE_REPLY_RULES:
        system = system.replace(rule, "")
    pair = language_pair(language)
    output = _paired_reply(*pair) if pair else (
        f"{_REPLY[language]} Use one sentence per line without translations or language labels. "
        "Keep names, the user's chosen form of address and any expression tags as written."
    )
    return (
        f"{system.rstrip()}\n\n[Reply language for this turn]\n"
        "Follow this language setting even if the persona, chat history, voice or screen prompts "
        "use a different language or translation format.\n"
        f"{output}\n"
        "Speak in character. Keep private reasoning and tool arguments out of the dialogue. "
        "All tool permissions and privacy rules still apply. When silence is required, output only [silent]."
    )
