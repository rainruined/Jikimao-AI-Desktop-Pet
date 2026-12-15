"""Local, non-secret options shared by the settings panel and the task routers."""
from collections import ChainMap
from hashlib import sha256
import json
import os
from pathlib import Path
import threading
from typing import Literal

from loguru import logger
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from .memory_scope import atomic_write

TASKS = ("watch", "anime_summary", "summary", "review_search", "peek", "transcribe", "tap")
_active: dict[str, str] = {}
_guard = threading.Lock()
_EFFORT_TASKS = ("chat", "vision", *TASKS)
Effort = Literal["auto", "minimal", "low", "medium", "high"]


class TaskOptions(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    model: str = Field(default="", max_length=150, pattern=r"^[A-Za-z0-9_./:()@+-]*$")
    limit: int = Field(ge=0, le=100000)


class BackgroundOptions(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    profile: Literal["low", "balanced", "quality", "single"]
    limit: int = Field(ge=0, le=100000)
    tasks: dict[str, TaskOptions]
    initiative: Literal["quiet", "low", "active"] = "low"
    auto_cast: bool = False
    watch_facts: bool = False
    watch_reply: Literal["auto", "observe", "deep"] = "auto"
    watch_parallels: Literal["natural", "asked", "off"] = "natural"
    quick_reply: bool = True
    efforts: dict[str, Effort] = Field(default_factory=dict)

    @field_validator("efforts")
    @classmethod
    def known_efforts(cls, efforts):
        if set(efforts).difference(_EFFORT_TASKS):
            raise ValueError("Unknown effort task")
        return efforts

    @field_validator("tasks")
    @classmethod
    def exact_tasks(cls, tasks):
        if set(tasks) != set(TASKS):
            raise ValueError("Expected the seven background task names")
        return tasks


class _SavedOptions(BackgroundOptions):
    # Never persist URLs, credentials or user-controlled map keys from panel requests.
    services: dict[str, dict[str, str]] = Field(default_factory=dict)


def _service(endpoint):
    return sha256(endpoint.encode("utf-8")).hexdigest()[:24] if endpoint else ""


def _path() -> Path:
    return Path(os.environ.get("JIKIMAO_SETTINGS_FILE") or
                Path(__file__).resolve().parents[2] / "background.local.json")


def _selected_models(active, endpoint):
    from .model_policy import XAI_API, GEMINI_API
    chosen = {}
    slot = _service(endpoint)
    for task in TASKS:
        key = f"JIKIMAO_{task.upper()}_MODEL"
        value = active.get(f"{slot}/{key}", active.get(f"legacy/{key}", ""))
        # Unscoped preferences from older versions may contain another official
        # service's model, or a local-only reasoning suffix.
        if (endpoint == XAI_API and value.lower().startswith("gemini-")) or (
            endpoint == GEMINI_API and (value.lower().startswith("grok-") or "(" in value)
        ):
            continue
        if value:
            chosen[key] = value
    return chosen


def effective_env():
    # Resolve lazily: settings may be loaded before the foreground client exists.
    active = _active
    env = ChainMap(os.environ, active)
    if active:
        from .backend_api import background_destination
        env.maps.append(_selected_models(active, background_destination(environ=env)))
    return env


def _apply(options: BackgroundOptions):
    global _active
    values = {"JIKIMAO_BG_DAILY_LIMIT": str(options.limit)}
    if not os.environ.get("JIKIMAO_SINGLE_MODEL") or os.environ.get("JIKIMAO_MODEL_PROFILE"):
        values["JIKIMAO_MODEL_PROFILE"] = options.profile
    for name, item in options.tasks.items():
        key = "JIKIMAO_" + name.upper()
        values[key + "_DAILY_LIMIT"] = str(item.limit)
        if item.model and not getattr(options, "services", None):
            values["legacy/" + key + "_MODEL"] = item.model
    for slot, names in getattr(options, "services", {}).items():
        for name, model in names.items():
            if name in TASKS and model:
                values[f"{slot}/JIKIMAO_{name.upper()}_MODEL"] = model
    values["JIKIMAO_INITIATIVE"] = options.initiative
    values["JIKIMAO_WATCH_PARALLELS"] = options.watch_parallels
    values["JIKIMAO_WATCH_FACTS"] = "1" if options.watch_facts else "0"
    values["JIKIMAO_WATCH_REPLY"] = options.watch_reply
    values["JIKIMAO_WATCH_AUTO_CAST"] = "1" if options.auto_cast else "0"
    values["JIKIMAO_QUICK_REPLY"] = "1" if options.quick_reply else "0"
    for name, level in options.efforts.items():
        if level != "auto":
            values[f"JIKIMAO_{name.upper()}_EFFORT"] = level
    _active = values
    from .initiative import refresh_permissions
    refresh_permissions()


def load_preferences():
    global _active
    with _guard:
        _active = {}
        try:
            _apply(_SavedOptions.model_validate_json(_path().read_bytes()))
        except FileNotFoundError:
            return
        except (OSError, ValidationError):
            logger.warning("Cannot load background.local.json, using defaults")


def _profile_locked():
    return any(os.getenv(name, "").strip() for name in ("JIKIMAO_MODEL_PROFILE", "JIKIMAO_SINGLE_MODEL"))


def _single_locked():
    from .model_policy import _profile
    return _profile_locked() and _profile(effective_env()) == "single"


def save_preferences(options: BackgroundOptions):
    with _guard:
        # Changing a different field must not turn a temporary launcher override
        # into a saved preference, including a temporary screen-sharing choice.
        try:
            old = _SavedOptions.model_validate_json(_path().read_bytes())
        except (OSError, ValidationError):
            old = None
        from .backend_api import background_destination, local_model_active
        from .task_budget import _TASKS, _TOTAL
        local = local_model_active()
        # Local mode temporarily locks cloud preferences. Saving a daily limit
        # must not erase those choices when the user switches back.
        destination = "" if local else background_destination()
        slot = _service(destination)
        saved = _selected_models(_active, destination)
        services = dict(old.services) if old else {}
        if old and not services and slot:
            # Migrate unbound, recognizable old model names before saving from
            # a different service for the first time. Never copy credentials.
            from .model_policy import GEMINI_API, XAI_API, DEFAULT_PROXY
            for name, item in old.tasks.items():
                provider = destination
                if item.model.lower().startswith("gemini-"):
                    provider = DEFAULT_PROXY if "(" in item.model else GEMINI_API
                elif item.model.lower().startswith("grok-"):
                    provider = XAI_API
                if item.model and provider != destination:
                    services.setdefault(_service(provider), {})[name] = item.model
        preserve = {}
        for field, locked, default in (
            ("profile", _profile_locked(), "low"),
            ("limit", "JIKIMAO_BG_DAILY_LIMIT" in os.environ, _TOTAL),
            ("initiative", "JIKIMAO_INITIATIVE" in os.environ, "low"),
            ("auto_cast", "JIKIMAO_WATCH_AUTO_CAST" in os.environ, False),
            ("watch_reply", "JIKIMAO_WATCH_REPLY" in os.environ, "auto"),
            ("watch_facts", "JIKIMAO_WATCH_FACTS" in os.environ, False),
            ("watch_parallels", "JIKIMAO_WATCH_PARALLELS" in os.environ, "natural"),
            ("quick_reply", "JIKIMAO_QUICK_REPLY" in os.environ, True),
        ):
            if (local and field in {"profile", "auto_cast", "watch_facts", "watch_reply", "quick_reply"}
                    or locked or (field not in options.model_fields_set and old)):
                preserve[field] = getattr(old, field, default)
        previous = old.efforts if old else {}
        preserve["efforts"] = {
            task: previous.get(task, "auto") if local or f"JIKIMAO_{task.upper()}_EFFORT" in os.environ
            else options.efforts.get(task, previous.get(task, "auto")) for task in _EFFORT_TASKS
        }
        tasks = {}
        for name, item in options.tasks.items():
            key = "JIKIMAO_" + name.upper()
            before = old.tasks[name] if old else None
            limit = item.limit
            if key + "_DAILY_LIMIT" in os.environ:
                limit = before.limit if before else _TASKS[name]
            model = item.model
            if not slot:
                model = before.model if before else ""
            elif key + "_MODEL" in os.environ or _single_locked():
                model = saved.get(key + "_MODEL", "")
            tasks[name] = TaskOptions(model=model, limit=limit)
        if slot:
            services[slot] = {k: v.model for k, v in tasks.items() if v.model}
        updated = _SavedOptions(**{**options.model_dump(), **preserve, "tasks": tasks, "services": services})
        atomic_write(_path(), json.dumps(updated.model_dump(), ensure_ascii=False, indent=2))
        _apply(updated)


def panel_state():
    from .backend_api import backend_api, background_destination, foreground_selection, foreground_ready, local_model_active
    from .model_policy import (_profile, effort_for, foreground_models, quick_enabled, supported_efforts)
    from .task_budget import snapshot
    from .initiative import mode, cast_enabled, watch_parallels

    state = snapshot()
    env = effective_env()
    state["total"]["limit_locked"] = "JIKIMAO_BG_DAILY_LIMIT" in os.environ
    local = local_model_active()
    state["local_model"] = local
    state["profile"] = "single" if local else _profile(env)
    state["profile_locked"] = local or _profile_locked()
    state["initiative"] = mode()
    state["auto_cast"] = cast_enabled()
    state["watch_facts"] = not local and env.get("JIKIMAO_WATCH_FACTS", "0") == "1"
    rule = env.get("JIKIMAO_WATCH_REPLY", "auto")
    state["watch_reply"] = rule if rule in ("auto", "deep", "observe") else "auto"
    state["watch_parallels"] = watch_parallels()
    state["locked"] = {name: key in os.environ for name, key in (
        ("initiative", "JIKIMAO_INITIATIVE"), ("auto_cast", "JIKIMAO_WATCH_AUTO_CAST"),
        ("watch_parallels", "JIKIMAO_WATCH_PARALLELS"),
        ("watch_reply", "JIKIMAO_WATCH_REPLY"), ("watch_facts", "JIKIMAO_WATCH_FACTS"),
        ("quick_reply", "JIKIMAO_QUICK_REPLY"))}
    state["destination"] = background_destination(environ=env)
    endpoint, configured = foreground_selection()
    if local:
        state["locked"].update(auto_cast=True, watch_facts=True, watch_reply=True, quick_reply=True)
    state["quick_reply"] = not local and env.get("JIKIMAO_QUICK_REPLY", "1").strip() == "1"
    state["foreground_ready"] = foreground_ready(environ=env)
    state["quick_active"] = not local and state["foreground_ready"] and quick_enabled(configured, endpoint, environ=env)
    overrides = {} if local else _selected_models(_active, state["destination"])

    def selection(task, service, model):
        key = f"JIKIMAO_{task.upper()}_EFFORT"
        return {"model": model, "effort": effort_for(task, service, model, environ=env),
                "effort_override": _active.get(key, "auto"),
                "effort_choices": list(supported_efforts(service, model)),
                "effort_locked": key in os.environ}

    state["foreground"] = {}
    for task in ("chat", "vision"):
        model = configured if local else foreground_models(configured, endpoint, has_image=task == "vision", environ=env)[0]
        state["foreground"][task] = selection(task, endpoint, model)
    for task, usage in state["tasks"].items():
        try:
            model = backend_api(task, environ=env).model
        except ValueError:
            model = ""
        usage.update(selection(task, state["destination"], model))
        key = "JIKIMAO_" + task.upper()
        usage["limit_locked"] = key + "_DAILY_LIMIT" in os.environ
        usage["model_locked"] = local or key + "_MODEL" in os.environ or _single_locked() or not state["destination"]
        usage["override"] = overrides.get(key + "_MODEL", "")
    from .model_policy import watch_reply_models
    primary = state["tasks"]["watch"]["model"]
    state["watch_reply_model"] = (
        watch_reply_models(configured, endpoint, primary, "", environ=env)[0]
        if not local and endpoint and endpoint == state["destination"] and primary else primary
    )
    return state
