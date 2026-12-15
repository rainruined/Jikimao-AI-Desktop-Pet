"""Keep a background request's endpoint, model and credentials together."""

from .background_settings import effective_env
from collections.abc import Mapping
from dataclasses import dataclass, field
from urllib.parse import quote
from urllib.request import Request

from .model_policy import (
    DEFAULT_PROXY, GEMINI_API, XAI_API, _FAST, _KNOWN, _profile, endpoint_model, normalize_endpoint, effort_for,
    chat_accepts_audio,
)


@dataclass(frozen=True)
class _Configured:
    endpoint: str = ""
    key: str = field(default="", repr=False)
    model: str = ""
    background: bool = False
    local_model: bool = False
    foreground_only: bool = False


_configured = _Configured()


def configure_backend(base_url: str, llm_api_key: str, model: str, *, background=False,
                      local_model=False, foreground_only=False) -> None:
    """Refresh after loading or updating the foreground OpenAI-compatible config."""
    global _configured
    if local_model:
        from .local_endpoint import local_endpoint, local_key, local_model_id
        _configured = _Configured(local_endpoint(base_url), local_key(llm_api_key or ""),
                                  local_model_id(model), background, True)
    else:
        endpoint = normalize_endpoint(base_url)
        _configured = (_Configured(endpoint, llm_api_key or "", model or "", background and not foreground_only,
                                   foreground_only=foreground_only) if endpoint else _Configured())


def updated_config_key(old_url: str, old_key: str, new_url: str, supplied: str | None) -> str:
    """A blank or masked form entry keeps a key only for an unchanged endpoint."""
    value = (supplied or "").strip()
    if value and value != "已配置" and "..." not in value and value.strip("*"):
        return value
    target = normalize_endpoint(new_url)
    return (old_key or "") if target and target == normalize_endpoint(old_url) else ""


def foreground_auth(
    base_url: str, configured_key: str, *, environ: Mapping[str, str] | None = None
) -> dict:
    """SDK options for a single endpoint. Never let the SDK infer a key from None."""
    env = effective_env() if environ is None else environ
    proxy = normalize_endpoint(env.get("JIKIMAO_PROXY", ""))
    key = configured_key or ""
    if env.get("JIKIMAO_PORTABLE") != "1" and proxy and normalize_endpoint(base_url) == proxy:
        key = env.get("JIKIMAO_KEY", key)
    key = key.strip()
    if key:
        return {"api_key": key}
    from openai import Omit

    return {"api_key": "", "default_headers": {"Authorization": Omit()}}


@dataclass(frozen=True)
class BackendRoute:
    url: str
    model: str
    fallback: str
    _key: str = field(repr=False)
    effort: str = ""
    fallback_effort: str = ""
    local_model: bool = False

    def reasoning(self, model):
        if model == self.model:
            return self.effort
        return self.fallback_effort if model and model == self.fallback else ""

    @property
    def headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self._key:
            if self.url.startswith("https://generativelanguage.googleapis.com/v1beta/models/"):
                headers["x-goog-api-key"] = self._key
            else:
                headers["Authorization"] = "Bearer " + self._key
        return headers

    def request(self, body: bytes) -> Request:
        if self.effort:
            import json
            body = json.dumps({**json.loads(body), "reasoning_effort": self.effort}).encode()
        req = Request(self.url, data=body)
        for name, value in self.headers.items():
            req.add_unredirected_header(name, value)
        return req


def selected_for_background() -> bool:
    return _configured.background


def local_model_active() -> bool:
    return _configured.local_model


def background_destination(cfg=None, environ=None) -> str:
    cfg = _configured if cfg is None else cfg
    # A proxy explicitly accepted in the desktop form is foreground-only,
    # even when a developer has separately configured a background endpoint.
    if cfg.foreground_only:
        return ""
    if cfg.local_model:
        return cfg.endpoint if cfg.background else ""
    env = effective_env() if environ is None else environ
    if cfg.background:
        return cfg.endpoint
    if env.get("JIKIMAO_PORTABLE") == "1":
        return ""
    # Retain an explicitly configured developer service. Never send data
    # from an unrelated foreground endpoint to an implicit proxy.
    if "JIKIMAO_PROXY" not in env and (env.get("JIKIMAO_PROVIDER") == "gemini"
                                      or cfg.endpoint not in ("", DEFAULT_PROXY)):
        return ""
    return normalize_endpoint(env.get("JIKIMAO_PROXY", DEFAULT_PROXY))


def foreground_selection() -> tuple[str, str]:
    cfg = _configured
    return cfg.endpoint, cfg.model


def foreground_ready(*, environ=None) -> bool:
    cfg = _configured
    return bool(cfg.model and cfg.endpoint and (cfg.endpoint not in (GEMINI_API, XAI_API)
                or foreground_auth(cfg.endpoint, cfg.key, environ=environ)["api_key"]))


def foreground_endpoint() -> str:
    return _configured.endpoint


def backend_api(task: str, *, environ: Mapping[str, str] | None = None) -> BackendRoute:
    """Resolve once per operation, including fallback attempts across live updates."""
    cfg = _configured
    if cfg.local_model:
        # Never consult CLIProxy keys, task overrides, native search or cloud fallbacks.
        if not cfg.background:
            raise ValueError("尚未启用本机模型的后台任务")
        if task == "transcribe":
            raise ValueError("本机聊天接口不接收原始音频")
        if task == "review_search":
            return BackendRoute("", "", "", "")
        return BackendRoute(cfg.endpoint + "/chat/completions", cfg.model, "", cfg.key, local_model=True)
    env = effective_env() if environ is None else environ
    default = normalize_endpoint(env.get("JIKIMAO_PROXY", DEFAULT_PROXY))
    endpoint = background_destination(cfg, env)
    if not endpoint:
        raise ValueError("JIKIMAO_PROXY 需要有效的 HTTP(S) API 根地址")
    same = cfg.endpoint == endpoint
    key = cfg.key if same else ""
    if endpoint == default and env.get("JIKIMAO_PORTABLE") != "1":
        key = env.get("JIKIMAO_KEY", key)
    key = key.strip()
    if endpoint in (GEMINI_API, XAI_API) and not key:
        raise ValueError("请先在设置中填写 API 密钥")
    configured = cfg.model.strip() if same else ""
    model = endpoint_model(task, configured, endpoint, env)
    effort = effort_for(task, endpoint, model, environ=env)
    if task == "transcribe" and not chat_accepts_audio(endpoint):
        raise ValueError("当前聊天接口不接收原始音频")
    if task == "review_search":
        # Google Search needs a different protocol; never probe a custom service.
        search_enabled = endpoint == DEFAULT_PROXY and model in _KNOWN
        if endpoint == GEMINI_API:
            search_enabled = env.get("JIKIMAO_WATCH_AUTO_CAST") == "1"
        default = "1" if search_enabled else "0"
        if env.get("JIKIMAO_NATIVE_SEARCH", default).strip() != "1":
            return BackendRoute("", "", "", "")
        if model and endpoint == GEMINI_API:
            # The native protocol uses a different URL and auth header.
            return BackendRoute(f"https://generativelanguage.googleapis.com/v1beta/models/{quote(model, safe='-._~')}:generateContent", model, "", key, effort)
        if model:
            root = endpoint.removesuffix("/v1")
            url = f"{root}/v1beta/models/{quote(model, safe='()-._~')}:generateContent"
            return BackendRoute(url, model, "", key)
    if not model:
        raise ValueError("请为后台 API 设置 JIKIMAO_SINGLE_MODEL 或对应的任务模型")

    fallback = ""
    if task in ("watch", "anime_summary") and _profile(env) != "single":
        name = "JIKIMAO_WATCH_FALLBACK_MODEL"
        if task == "anime_summary" and "JIKIMAO_ANIME_FALLBACK_MODEL" in env:
            name = "JIKIMAO_ANIME_FALLBACK_MODEL"
        default = _FAST if endpoint == DEFAULT_PROXY and model in _KNOWN else ""
        fallback = env.get(name, default).strip()
    return BackendRoute(endpoint + "/chat/completions", model, fallback, key,
                        effort, effort_for(task, endpoint, fallback, environ=env))
