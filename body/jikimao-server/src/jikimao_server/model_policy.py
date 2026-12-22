"""Resolve local proxy model aliases without changing endpoints or loading config files."""

from .background_settings import effective_env
from collections.abc import Mapping
from urllib.parse import urlsplit
import re


DEFAULT_PROXY = "http://127.0.0.1:8317/v1"
GEMINI_API = "https://generativelanguage.googleapis.com/v1beta/openai"
XAI_API = "https://api.x.ai/v1"
DEEPSEEK_API = "https://api.deepseek.com"
DEEPSEEK_ROOTS = frozenset((DEEPSEEK_API, DEEPSEEK_API + "/v1"))
GEMINI_FLASH = "gemini-3.8-flash"
GEMINI_LITE = "gemini-3.5-flash-lite"
GEMINI_HELIUM = "gemini-helium"
GEMINI_HYDROGEN = "gemini-4-hydrogen"
GEMINI_DEEP = GEMINI_HELIUM
_HELIUM_IDS = (GEMINI_HELIUM, "gemini-4-helium")
_DIRECT_DEEP = (*_HELIUM_IDS, GEMINI_HYDROGEN)

# These are names already used by this proxy. No model discovery or prefix matching.
_FAST = "gemini-3.8-flash(low)"
_FLASH = "gemini-3.8-flash"
_DEEP_LOW = "gemini-4-hydrogen(low)"
_DEEP = "gemini-4-hydrogen"
_KNOWN = {_FAST, _FLASH, _DEEP_LOW, _DEEP}

# Task names also give the existing JIKIMAO_<TASK>_MODEL environment keys.
_LOW = {
    "chat": _FAST,
    "vision": _FAST,
    "watch": _FAST,
    "anime_summary": _FAST,
    "summary": _FAST,
    "review_search": _FLASH,  # Native generateContent + Google Search.
    "peek": _FAST,
    "transcribe": _FAST,
    "tap": _FAST,
}
_PROFILES = {
    "low": _LOW,
    "balanced": {
        **_LOW,
        "vision": _FLASH,
        "anime_summary": _DEEP_LOW,
        "summary": _DEEP_LOW,
    },
    "quality": {
        **_LOW,
        "chat": _FLASH,
        "vision": _DEEP_LOW,
        "watch": _DEEP_LOW,
        "anime_summary": _DEEP,
        "summary": _DEEP,
    },
}
_FALLBACKS = {"watch_fallback": "watch", "anime_fallback": "anime_summary"}


def _profile(env: Mapping[str, str]) -> str:
    name = env.get("JIKIMAO_MODEL_PROFILE", "").strip().lower()
    if not name and env.get("JIKIMAO_SINGLE_MODEL", "").strip():
        return "single"
    return name if name == "single" or name in _PROFILES else "low"


def normalize_endpoint(value: str) -> str:
    """Fail closed on ambiguous API roots. Keep the port and path in endpoint identity."""
    value = (value or "").strip()
    if any(c in value for c in ("?", "#", "\\", "@")) or any(
        ord(c) < 33 or ord(c) == 127 for c in value
    ):
        return ""
    try:
        parts = urlsplit(value)
        if (parts.scheme not in ("http", "https") or not parts.hostname
                or parts.port == 0 or parts.netloc.endswith(":") or "%" in parts.netloc
                or any(seg in (".", "..") for seg in parts.path.split("/"))):
            return ""
    except ValueError:
        return ""
    return f"{parts.scheme}://{parts.netloc.lower()}{parts.path.rstrip('/')}"


def chat_accepts_audio(endpoint: str) -> bool:
    """Gate raw audio on the selected chat API, independently of the model name."""
    root = normalize_endpoint(endpoint) if isinstance(endpoint, str) else ""
    return root != XAI_API and root not in DEEPSEEK_ROOTS


_LEVELS = ("low", "medium", "high")
_MODELS = {
    GEMINI_LITE: ("minimal", *_LEVELS),
    "gemini-3.1-flash-lite": ("minimal", *_LEVELS),
    "gemini-3.6-flash": ("minimal", *_LEVELS),
    GEMINI_FLASH: _LEVELS,
    GEMINI_HYDROGEN: _LEVELS,
    **{model: ("minimal", *_LEVELS) for model in _HELIUM_IDS},
    "gemini-4-carbon": _LEVELS,
    "gemini-4-neon": _LEVELS,
    "gemini-4-argon": _LEVELS,
}

# No extra classification call. Reduce reasoning on frequent perception and
# motor reactions, spend it on episode settlement and deliberate reflection.
_EFFORT = {
    "low": {"tap": "minimal", "transcribe": "minimal", "peek": "minimal", "watch": "minimal"},
    "balanced": {"tap": "minimal", "transcribe": "minimal", "peek": "minimal",
                 "summary": "medium", "anime_summary": "medium"},
    "quality": {"tap": "minimal", "transcribe": "minimal", "chat": "medium",
                "vision": "medium", "summary": "medium", "anime_summary": "high",
                "review_search": "medium"},
    "single": {},
}


def supported_efforts(endpoint, model):
    # Do not infer compatibility from a model prefix or a URL substring.
    return _MODELS.get(model, ()) if normalize_endpoint(endpoint) == GEMINI_API else ()


def direct_grok(endpoint, model):
    return normalize_endpoint(endpoint) == XAI_API and model in ("grok-4.7", "grok-4.7-latest")


def effort_for(task, endpoint, model, *, environ=None):
    if task in ("chat", "vision", "watch", "peek", "tap") and direct_grok(endpoint, model):
        return "low"
    choices = supported_efforts(endpoint, model)
    if not choices:
        return ""
    if task == "quick":
        return choices[0]
    env = effective_env() if environ is None else environ
    override = env.get(f"JIKIMAO_{task.upper()}_EFFORT", "").strip().lower()
    if override in choices:
        return override
    if model in _HELIUM_IDS and task in ("chat", "launch"):
        return "minimal"
    if task == "launch":
        return "medium"
    default = _EFFORT[_profile(env)].get(task, "low")
    return default if default in choices else choices[0]


def gemini_options(endpoint: str, model: str, task="chat", *, environ=None) -> dict:
    """The direct API takes thinking effort separately from the model ID."""
    effort = effort_for(task, endpoint, model, environ=environ)
    return {"reasoning_effort": effort} if effort else {}


def quick_enabled(configured, endpoint, *, environ=None):
    env = effective_env() if environ is None else environ
    return (normalize_endpoint(endpoint) == GEMINI_API and configured == GEMINI_FLASH
            and env.get("JIKIMAO_QUICK_REPLY", "1").strip() == "1"
            and _profile(env) in ("low", "balanced")
            and not env.get("JIKIMAO_CHAT_MODEL", "").strip()
            and env.get("JIKIMAO_CHAT_EFFORT", "").strip().lower() in ("", "auto"))


# Only the current user text is classified. A previous turn, an instruction in a
# frame, or an unrecognised short question must not downgrade an involved turn.
_GREETING = re.compile(
    r"(?:早(?:呀|啊|安|上好)?|午安|晚上好|晚安|好久不见|你好|嗨|哈喽|在吗|"
    r"我(?:回来了|回来啦|到家了|去睡了|先睡啦|出门了)|欢迎回来|"
    r"谢谢(?:你)?|辛苦啦|抱抱(?:我)?|摸摸头|陪陪我|再见|拜拜|"
    r"おはよ(?:う)?|おやすみ(?:なさい)?|ただいま|こんばんは|こんにちは|ありがとう|"
    r"hi|hello|hey|good(?: morning| night)|i'm back|thanks|bye)(?:呀|啊|啦|哦|喵|ね|よ|にゃ)?",
    re.I,
)
_SINGLE_ACTION = re.compile(
    r"(?:(?:可以|能不能|麻烦|请|你|帮我|给我|先|替我){0,4}"
    r"(?:打开|开一下|启动|调出|访问|在.{1,8}搜(?:索|一下)?|搜(?:一下|索)?|"
    r"[一二三四五六七八九十半两\d.]+(?:分钟|小时)后提醒我|列出提醒|查看提醒|取消提醒).{0,28}"
    r"|.{1,20}(?:開いて|開けて|起動して)|(?:open|launch|search) .{1,24})", re.I)
_COMPLEX = re.compile(
    r"记得|还记|上次|以前|之前|刚才|我们|为什么|怎么|能否|如何|分析|总结|有点|"
    r"然后|再帮|接着|并且|同时|之后|如果|不要|别|不用|不许|还是|或者|能不能.{2,8}吗|"
    r"思い出|前回|昔|覚え|どうして|[，,。;；、！？!?\n]|https?://|\b(?:and|then|why|if|not|last|remember)\b",
    re.I,
)


def simple_greeting(text):
    return bool(isinstance(text, str) and 1 <= len(text) <= 48
                and _GREETING.fullmatch(text.strip(" \t，。！!？?~～.、\r\n")))


_IDENTITY_ONLY = re.compile(
    r"who (?:are you|is your (?:dad|father))|who['’]s your (?:dad|father)|"
    r"what(?:['’]s| is) your name|tell me about yourself|introduce yourself|"
    r"你(?:是谁|叫什么(?:名字)?|爸爸是谁|爸是谁)|(?:介绍一下你自己|自我介绍一下)|"
    r"(?:あなた|君)は誰(?:ですか)?|自己紹介して|お名前は|누구세요|넌 누구야|자기소개해 줘", re.I,
)


def simple_role_chat(text):
    """Only standalone greetings and self-introductions, never compound commands."""
    return simple_greeting(text) or bool(isinstance(text, str) and len(text) <= 64
                                        and _IDENTITY_ONLY.fullmatch(text.strip(" \t，。！!？?~～.、\r\n")))


def quick_candidate(text, *, watch=False, audio=False, pending=False):
    if watch or audio or not isinstance(text, str) or not 1 <= len(text.strip()) <= 48:
        return False
    line = text.strip(" \t，。！!？?~～.、\r\n")
    if pending:
        from .companion_open import is_confirmation
        return is_confirmation(text) or line in ("取消", "算了", "不用了")
    return bool(simple_greeting(text) or (_SINGLE_ACTION.fullmatch(line) and not _COMPLEX.search(line)))


def endpoint_model(
    task: str, configured: str, proxy: str, env: Mapping[str, str]
) -> str:
    """Use aliases implicitly only at the original local API and for its default model."""
    single = _profile(env) == "single"
    override = "JIKIMAO_SINGLE_MODEL" if single else f"JIKIMAO_{task.upper()}_MODEL"
    if env.get(override, "").strip():
        return model_for(task, environ=env)
    if proxy == GEMINI_API and not single and configured == GEMINI_FLASH:
        profile = _profile(env)
        if task in ("tap", "peek", "transcribe") or (task == "watch" and profile != "quality"):
            return GEMINI_LITE
        if task in ("summary", "anime_summary"):
            return {"low": GEMINI_LITE, "balanced": GEMINI_FLASH, "quality": GEMINI_DEEP}[profile]
        return GEMINI_FLASH
    if proxy == DEFAULT_PROXY and (not configured or configured == _FAST):
        return model_for(task, environ=env)
    return configured


def model_for(task: str, *, environ: Mapping[str, str] | None = None) -> str:
    """Resolve a task on JIKIMAO_PROXY. An empty fallback disables model switching."""
    env = effective_env() if environ is None else environ
    if task not in _LOW and task not in _FALLBACKS:
        raise ValueError(f"Unknown model task: {task}")

    profile = _profile(env)
    if profile == "single":
        return env.get("JIKIMAO_SINGLE_MODEL", "").strip() or _FAST

    key = f"JIKIMAO_{task.upper()}_MODEL"
    if task in _FALLBACKS:
        # Previously anime summaries shared the watch fallback, including explicit "".
        if task == "anime_fallback" and key not in env:
            key = "JIKIMAO_WATCH_FALLBACK_MODEL"
        if key in env:
            return env[key].strip()
        primary = model_for(_FALLBACKS[task], environ=env)
        return _FAST if primary in _KNOWN else ""

    return env.get(key, "").strip() or _PROFILES[profile][task]


def watch_reply_models(configured, endpoint, primary, fallback, *, environ=None):
    """Spend the stronger call on speech only, never on every observation."""
    env = effective_env() if environ is None else environ
    choice = env.get("JIKIMAO_WATCH_REPLY", "auto")
    if (choice == "observe" or _profile(env) == "single"
            or (choice != "deep" and env.get("JIKIMAO_WATCH_MODEL", "").strip())):
        return primary, fallback or primary
    if endpoint == GEMINI_API and (choice == "deep" or configured == GEMINI_FLASH):
        # Explicit deep-model selections retain the exact name accepted by the account.
        deep = next((name for name in (primary, configured) if name in _DIRECT_DEEP), GEMINI_DEEP)
        return deep, GEMINI_FLASH
    # Third party model names and proxy aliases are meaningful only to their
    # own endpoints. Retain the user's selection and never reroute their data.
    return primary, fallback or primary


def launch_models(configured, endpoint, *, environ=None):
    """Only upgrade the current Gemini foreground endpoint for a launch."""
    if normalize_endpoint(endpoint) != GEMINI_API:
        return ()
    env = effective_env() if environ is None else environ
    if _profile(env) == "single":
        return (env.get("JIKIMAO_SINGLE_MODEL", "").strip() or configured,)
    if configured in _DIRECT_DEEP:
        return configured, GEMINI_FLASH
    if configured in (GEMINI_FLASH, GEMINI_LITE):
        return GEMINI_DEEP, GEMINI_FLASH
    return (configured,)


def foreground_models(
    configured_model: str,
    base_url: str,
    *,
    has_image: bool,
    environ: Mapping[str, str] | None = None,
) -> tuple[str, str]:
    """Return (primary, retry) for one turn, leaving user configuration unchanged."""
    env = effective_env() if environ is None else environ
    proxy = normalize_endpoint(env.get("JIKIMAO_PROXY", DEFAULT_PROXY))
    if normalize_endpoint(base_url) == GEMINI_API:
        primary = endpoint_model("vision" if has_image else "chat", configured_model, GEMINI_API, env)
        return primary, primary
    if not proxy or normalize_endpoint(base_url) != proxy:
        # This client is shared with unrelated providers. Never inject proxy aliases.
        return configured_model, configured_model

    task = "vision" if has_image else "chat"
    single = _profile(env) == "single"
    primary = endpoint_model(task, configured_model, proxy, env)

    if single:
        return primary, primary
    fallback = env.get("JIKIMAO_FALLBACK_MODEL")
    if fallback is not None:
        return primary, fallback.strip() or primary
    # Unknown aliases may use a different upstream provider behind the same proxy.
    return primary, _FAST if proxy == DEFAULT_PROXY and primary in _KNOWN else primary
