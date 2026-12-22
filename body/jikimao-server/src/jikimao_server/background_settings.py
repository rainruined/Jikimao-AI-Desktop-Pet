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

from .memory_scope import DEFAULT_ROLE, _role_folder, atomic_write, bind_role, bound_role, memory_root, validate_role

TASKS = ("watch", "anime_summary", "summary", "review_search", "peek", "transcribe", "tap")
_active: dict[str, str] = {}
_role_options: dict[tuple[Path, str], dict[str, str]] = {}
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


def _role():
    from .backend_api import active_role_id
    return bound_role() or active_role_id()


def role_mismatch(uid: str) -> bool:
    """Legacy installations can bind a role before a scoped connection exists."""
    from .backend_api import _configured
    return bool(_configured.role_id and _configured.role_id != uid)


def _check_role(uid, connection=None):
    from .backend_api import _configured
    if role_mismatch(uid) or (connection is not None and connection is not _configured):
        raise ValueError("角色已切换，请重新读取后台设置。")


def _root():
    override = os.getenv("JIKIMAO_SETTINGS_FILE")
    if override and not os.getenv("JIKIMAO_MEMORY_DIR"):
        return Path(override).parent
    return memory_root()


def _path() -> Path:
    uid = _role()
    if uid == DEFAULT_ROLE:
        return Path(os.environ.get("JIKIMAO_SETTINGS_FILE") or
                    Path(__file__).resolve().parents[2] / "background.local.json")
    path = _role_folder(_root(), validate_role(uid), child="roles") / "background.local.json"
    if path.is_symlink():
        raise PermissionError("Role settings cannot use a linked file")
    return path


def _preferences(uid):
    return _active if uid == DEFAULT_ROLE else _role_options.get((_root(), uid), {})


def _launcher(uid):
    # The launcher's API, model, effort and permission overrides belong to its
    # original character. Additional characters use their own saved connection.
    return os.environ if uid == DEFAULT_ROLE else {"JIKIMAO_PORTABLE": os.getenv("JIKIMAO_PORTABLE", "")}


def _selected_models(active, endpoint):
    from .model_policy import XAI_API, GEMINI_API
    chosen = {}
    if not endpoint:
        return chosen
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
    uid = _role()
    if role_mismatch(uid):
        # A background task from the previous connection must not inherit the
        # new character's permissions or acquire any more budget.
        return {"JIKIMAO_INITIATIVE": "quiet", "JIKIMAO_BG_DAILY_LIMIT": "0",
                "JIKIMAO_WATCH_AUTO_CAST": "0", "JIKIMAO_WATCH_FACTS": "0"}
    active = _preferences(uid)
    env = ChainMap(_launcher(uid), active)
    if active:
        from .backend_api import background_destination
        env.maps.append(_selected_models(active, background_destination(environ=env)))
    return env


def _values(options: BackgroundOptions, launcher):
    values = {"JIKIMAO_BG_DAILY_LIMIT": str(options.limit)}
    if not launcher.get("JIKIMAO_SINGLE_MODEL") or launcher.get("JIKIMAO_MODEL_PROFILE"):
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
    return values


def _apply(uid: str, options: BackgroundOptions | None):
    global _active
    values = _values(options, _launcher(uid)) if options else {}
    _check_role(uid)
    if uid == DEFAULT_ROLE:
        _active = values
    else:
        _role_options[_root(), uid] = values
    # A missing file also resets permissions inherited by pending work.
    from .initiative import refresh_permissions
    refresh_permissions()


def load_preferences():
    uid = _role()
    with _guard, bind_role(uid):
        _check_role(uid)
        options = None
        try:
            options = _SavedOptions.model_validate_json(_path().read_bytes())
        except FileNotFoundError:
            pass
        except (OSError, ValidationError):
            logger.warning("Cannot load background.local.json, using defaults")
        _apply(uid, options)


def _profile_locked(launcher):
    return any(launcher.get(name, "").strip() for name in ("JIKIMAO_MODEL_PROFILE", "JIKIMAO_SINGLE_MODEL"))


def _single_locked(launcher):
    from .model_policy import _profile
    return _profile_locked(launcher) and _profile(launcher) == "single"


def save_preferences(options: BackgroundOptions):
    from .backend_api import _configured as connection
    uid = _role()
    with _guard, bind_role(uid):
        _check_role(uid, connection)
        launcher = _launcher(uid)
        path = _path()
        # Changing a different field must not turn a temporary launcher override
        # into a saved preference, including a temporary screen-sharing choice.
        try:
            old = _SavedOptions.model_validate_json(path.read_bytes())
        except (OSError, ValidationError):
            old = None
        from .backend_api import background_destination, local_model_active
        from .task_budget import _TASKS, _TOTAL
        local = local_model_active()
        # Local mode temporarily locks cloud preferences. Saving a daily limit
        # must not erase those choices when the user switches back.
        destination = "" if local else background_destination()
        slot = _service(destination)
        saved = _selected_models(_preferences(uid), destination)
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
            ("profile", _profile_locked(launcher), "low"),
            ("limit", "JIKIMAO_BG_DAILY_LIMIT" in launcher, _TOTAL),
            ("initiative", "JIKIMAO_INITIATIVE" in launcher, "low"),
            ("auto_cast", "JIKIMAO_WATCH_AUTO_CAST" in launcher, False),
            ("watch_reply", "JIKIMAO_WATCH_REPLY" in launcher, "auto"),
            ("watch_facts", "JIKIMAO_WATCH_FACTS" in launcher, False),
            ("watch_parallels", "JIKIMAO_WATCH_PARALLELS" in launcher, "natural"),
            ("quick_reply", "JIKIMAO_QUICK_REPLY" in launcher, True),
        ):
            if (local and field in {"profile", "auto_cast", "watch_facts", "watch_reply", "quick_reply"}
                    or locked or (field not in options.model_fields_set and old)):
                preserve[field] = getattr(old, field, default)
        previous = old.efforts if old else {}
        preserve["efforts"] = {
            task: previous.get(task, "auto") if local or f"JIKIMAO_{task.upper()}_EFFORT" in launcher
            else options.efforts.get(task, previous.get(task, "auto")) for task in _EFFORT_TASKS
        }
        tasks = {}
        for name, item in options.tasks.items():
            key = "JIKIMAO_" + name.upper()
            before = old.tasks[name] if old else None
            limit = item.limit
            if key + "_DAILY_LIMIT" in launcher:
                limit = before.limit if before else _TASKS[name]
            model = item.model
            if not slot:
                model = before.model if before else ""
            elif key + "_MODEL" in launcher or _single_locked(launcher):
                model = saved.get(key + "_MODEL", "")
            tasks[name] = TaskOptions(model=model, limit=limit)
        if slot:
            services[slot] = {k: v.model for k, v in tasks.items() if v.model}
        data = options.model_dump(include=set(BackgroundOptions.model_fields))
        updated = _SavedOptions(**{**data, **preserve, "tasks": tasks, "services": services})
        _check_role(uid, connection)
        atomic_write(path, json.dumps(updated.model_dump(), ensure_ascii=False, indent=2))
        _apply(uid, updated)


def panel_state():
    from .backend_api import _configured as connection
    uid = _role()
    with _guard, bind_role(uid):
        _check_role(uid, connection)
        state = _panel_state(uid)
        _check_role(uid, connection)
        return state


def _panel_state(uid):
    from .backend_api import backend_api, background_destination, foreground_selection, foreground_ready, local_model_active
    from .model_policy import DEFAULT_PROXY, _profile, effort_for, foreground_models, quick_enabled, supported_efforts
    from .task_budget import snapshot
    from .initiative import mode, cast_enabled, watch_parallels

    state = snapshot()
    env = effective_env()
    active = _preferences(uid)
    launcher = _launcher(uid)
    state["role_id"] = uid
    state["total"]["limit_locked"] = "JIKIMAO_BG_DAILY_LIMIT" in launcher
    local = local_model_active()
    state["local_model"] = local
    state["profile"] = "single" if local else _profile(env)
    state["profile_locked"] = local or _profile_locked(launcher)
    state["initiative"] = mode()
    state["auto_cast"] = cast_enabled()
    state["watch_facts"] = not local and env.get("JIKIMAO_WATCH_FACTS", "0") == "1"
    rule = env.get("JIKIMAO_WATCH_REPLY", "auto")
    state["watch_reply"] = rule if rule in ("auto", "deep", "observe") else "auto"
    state["watch_parallels"] = watch_parallels()
    state["locked"] = {name: key in launcher for name, key in (
        ("initiative", "JIKIMAO_INITIATIVE"), ("auto_cast", "JIKIMAO_WATCH_AUTO_CAST"),
        ("watch_parallels", "JIKIMAO_WATCH_PARALLELS"),
        ("watch_reply", "JIKIMAO_WATCH_REPLY"), ("watch_facts", "JIKIMAO_WATCH_FACTS"),
        ("quick_reply", "JIKIMAO_QUICK_REPLY"))}
    state["destination"] = background_destination(environ=env)
    endpoint, configured = foreground_selection()
    state["foreground_endpoint"] = endpoint
    state["foreground_model"] = configured
    if local:
        state["locked"].update(auto_cast=True, watch_facts=True, watch_reply=True, quick_reply=True)
    state["quick_reply"] = not local and env.get("JIKIMAO_QUICK_REPLY", "1").strip() == "1"
    state["foreground_ready"] = foreground_ready(environ=env)
    state["quick_active"] = not local and state["foreground_ready"] and quick_enabled(configured, endpoint, environ=env)
    overrides = {} if local else _selected_models(active, state["destination"])

    def selection(task, service, model):
        key = f"JIKIMAO_{task.upper()}_EFFORT"
        return {"model": model, "effort": effort_for(task, service, model, environ=env),
                "effort_override": active.get(key, "auto"),
                "effort_choices": list(supported_efforts(service, model)),
                "effort_locked": key in launcher}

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
        usage["limit_locked"] = key + "_DAILY_LIMIT" in launcher
        usage["model_locked"] = local or key + "_MODEL" in launcher or _single_locked(launcher) or not state["destination"]
        usage["override"] = overrides.get(key + "_MODEL", "")
    from .model_policy import watch_reply_models
    primary = state["tasks"]["watch"]["model"]
    reply = ""
    if primary and state["foreground_ready"]:
        if endpoint == state["destination"]:
            reply = primary if local else watch_reply_models(configured, endpoint, primary, "", environ=env)[0]
        elif endpoint != DEFAULT_PROXY:
            # An observer at another service cannot receive the conversation.
            # The spoken comment stays on the foreground vision model.
            reply = state["foreground"]["vision"]["model"]
    state["watch_reply_model"] = reply
    return state
