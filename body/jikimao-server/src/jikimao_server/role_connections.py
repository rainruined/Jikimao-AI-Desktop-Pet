"""Private, role-bound connection settings for the desktop studio."""
from copy import deepcopy
import json
import os
from urllib.parse import urlsplit
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, FiniteFloat

from . import role_vault
from .config_manager.agent import AgentConfig, BasicMemoryAgentConfig
from .config_manager.stateless_llm import GrokDual, GrokVoice, OpenAICompatibleConfig, StatelessLLMConfigs
from .local_endpoint import is_loopback, local_endpoint, local_model_id
from .memory_scope import atomic_write, validate_role, write_lock
from .model_policy import DEEPSEEK_ROOTS, DEFAULT_PROXY, GEMINI_API, GEMINI_FLASH, XAI_API, direct_grok, normalize_endpoint


class SavedConnection(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    base_url: str = Field(max_length=2048)
    model: str = Field(min_length=1, max_length=512)
    temperature: FiniteFloat = 0.8
    local_model: bool = False
    grok_dual: GrokDual = Field(default=True, validate_default=True)
    grok_voice: GrokVoice = False
    use_for_background: bool = False
    needs_auth: bool = False
    installed_key: bool = False
    protected_key: str = Field(default="", repr=False, max_length=16384)

    def record(self):
        # Store both choices explicitly only on supported connections. A
        # different provider's disabled state is not a Grok opt-out.
        data = self.model_dump(exclude_defaults=True, exclude={"grok_dual"})
        if direct_grok(self.base_url, self.model):
            data["grok_dual"] = self.grok_dual
        return data

    def check(self):
        url = self.base_url
        if not normalize_endpoint(url) or normalize_endpoint(url) != url or not self.model.isprintable():
            raise ValueError("Invalid connection settings")
        if self.local_model:
            if local_endpoint(url) != url or local_model_id(self.model) != self.model:
                raise ValueError("Invalid local model")
        elif url == DEFAULT_PROXY:
            if self.use_for_background or self.protected_key or self.installed_key:
                raise ValueError("Proxy requires fresh consent")
        elif (urlsplit(url).port == 8317 or not url.startswith("https://") or is_loopback(url)):
            raise ValueError("Use the local model or proxy settings for local addresses")
        return self


def llm_config(char):
    agent = getattr(char, "agent_config", None)
    configs = getattr(agent, "llm_configs", None)
    if isinstance(agent, AgentConfig) and agent.conversation_agent_choice == "basic_memory_agent":
        # AgentFactory reads the selected slot. A legacy template can contain a
        # completely unrelated (and separately authenticated) generic provider.
        basic = agent.agent_settings.basic_memory_agent
        selected = getattr(configs, basic.llm_provider, None) if basic else None
        if isinstance(selected, OpenAICompatibleConfig):
            return selected
    return getattr(configs, "openai_compatible_llm", None)


class ConnectionChanged(ValueError):
    """Another instance has already committed a different record for this role."""


class RoleConnections:
    """Keep access tokens out of the role catalog and out of other characters."""

    def __init__(self, folder, template):
        self.path = folder / "connections.local.json"
        self.owner = template.conf_uid
        self.original = deepcopy(llm_config(template))
        self.presets = {}
        self.sessions = {}
        self._unreadable = set()
        self._active = self.owner
        self._revisions = {}
        self.invalid = False
        try:
            self.saved = self._read()
        except (OSError, ValueError, RecursionError):
            # Never silently overwrite a damaged vault or route its conversations
            # through a different, working provider.
            self.saved = {}
            self.invalid = True

    def _read(self):
        if self.path.is_symlink():
            raise ValueError("Invalid connections file")
        try:
            data = json.loads(self.path.read_bytes())
        except FileNotFoundError:
            return {}
        if not isinstance(data, dict):
            raise ValueError("Invalid connections file")
        rows = {}
        for uid, entry in data.items():
            validate_role(uid)
            row = SavedConnection.model_validate(entry).check()
            if row.installed_key and (uid != self.owner or row.base_url != GEMINI_API or row.protected_key):
                raise ValueError("Invalid installed credential reference")
            rows[uid] = row
        return rows

    def revision(self, uid):
        # Opaque per-form version. Never derive it from an endpoint or a key.
        if uid not in self._revisions:
            self._revisions[uid] = uuid4().hex
        return self._revisions[uid]

    def entry(self, uid):
        # Presets have no credentials. Saving a connection always takes precedence
        # and compares revisions against the actual on-disk records only.
        return self.saved.get(uid, self.presets.get(uid))

    def detached(self, uid):
        """Build only a connection draft, without starting a client or changing the active role."""
        # A secondary role needs no fields from the installation's provider,
        # even when a legacy template has no OpenAI-compatible connection.
        initial = uid == self.owner and uid not in self.saved and not self.invalid
        cfg = (deepcopy(self.original) if initial else
               OpenAICompatibleConfig(base_url=GEMINI_API, model=GEMINI_FLASH, llm_api_key=""))
        if cfg is not None:
            self._restore_config(cfg, uid)
        return cfg

    def key_storage(self, uid, cfg):
        if not cfg.llm_api_key:
            return "none"
        row = self.saved.get(uid)
        if row and row.protected_key:
            return "protected"
        if (row is None or row.installed_key) and self._installed(uid, cfg.base_url) == cfg.llm_api_key:
            return "installed"
        return "session"

    def _installed(self, uid, url):
        if (uid == self.owner and self.original and
                normalize_endpoint(url) == GEMINI_API == normalize_endpoint(self.original.base_url)):
            return self.original.llm_api_key or ""
        return ""

    def _blocked_reason(self, row, *, session, has_key):
        if self.invalid:
            return "invalid"
        if row.base_url == DEFAULT_PROXY and not session:
            return "proxy"
        if not has_key and (row.needs_auth or row.protected_key or row.base_url in (GEMINI_API, XAI_API)
                            or (not row.local_model and row.base_url != DEFAULT_PROXY)):
            return "key"
        return ""

    def needs_setup(self, uid):
        """Check saved settings without opening other roles' protected credentials."""
        row = self.entry(uid)
        if row is None:
            cfg = self.original if uid == self.owner else None
            return (self.invalid or cfg is None or bool(cfg.connection_blocked) or not cfg.model.strip()
                    or not cfg.base_url or not (cfg.local_model or cfg.llm_api_key or cfg.base_url == DEFAULT_PROXY))
        session = self.sessions.get(uid)
        confirmed = bool(session and session[0] == row.base_url)
        if confirmed:
            has_key = bool(session[1])
        elif row.protected_key:
            # Only an explicit form read or activation can detect a moved Windows account.
            has_key = role_vault.available() and uid not in self._unreadable
        else:
            has_key = bool(row.installed_key and self._installed(uid, row.base_url))
        return not row.model.strip() or bool(self._blocked_reason(row, session=confirmed, has_key=has_key))

    def remember(self, uid, cfg, *, background, remember_key):
        """Commit only after the new provider and client have passed validation."""
        if self.invalid:
            raise OSError("Invalid connections.local.json")
        validate_role(uid)
        url, key = cfg.base_url, cfg.llm_api_key or ""
        if remember_key and url == DEFAULT_PROXY:
            raise ValueError("CLIProxy credentials are session only")
        blob = role_vault.seal(key, uid, url) if remember_key and key else ""
        row = SavedConnection(
            base_url=url, model=cfg.model, temperature=cfg.temperature,
            local_model=cfg.local_model, use_for_background=background,
            grok_dual=getattr(cfg, "grok_dual", True),
            grok_voice=getattr(cfg, "grok_voice", False),
            needs_auth=bool(key), protected_key=blob,
            installed_key=bool(key and not blob and key == self._installed(uid, url)),
        ).check()
        # A stale process may edit a different role. Merge that row without
        # replacing newer data on disk or hot-swapping its live credentials.
        with write_lock(self.path).acquire(timeout=0):
            pending = self._read()
            if pending.get(uid) != self.saved.get(uid):
                raise ConnectionChanged
            pending[uid] = row
            data = {k: v.record() for k, v in pending.items()}
            atomic_write(self.path, json.dumps(data, ensure_ascii=False, indent=2))
        self.saved[uid] = row
        self.sessions[uid] = (url, key)
        self._unreadable.discard(uid)
        self._revisions.pop(uid, None)
        cfg.role_scoped = True
        cfg.connection_blocked = ""

    def forget(self, uid):
        """Drop in-memory credentials only after role_files commits the on-disk change."""
        if uid == self.owner:
            return
        for store in (self.saved, self.sessions, self._revisions, self.presets):
            store.pop(uid, None)
        self._unreadable.discard(uid)

    def restore(self, char):
        # Once a desktop connection is saved, use it in the agent as well as
        # the editor. A damaged vault also takes precedence over legacy keys.
        # Only the in-memory copy changes. Keep the original installation intact.
        agent = getattr(char, "agent_config", None)
        if isinstance(agent, AgentConfig) and (self.invalid or char.conf_uid in self.saved):
            agent.conversation_agent_choice = "basic_memory_agent"
            basic = agent.agent_settings.basic_memory_agent
            if basic is None:
                agent.agent_settings.basic_memory_agent = BasicMemoryAgentConfig(llm_provider="openai_compatible_llm")
            else:
                basic.llm_provider = "openai_compatible_llm"
            agent.llm_configs = StatelessLLMConfigs(openai_compatible_llm=self.detached(char.conf_uid))
            return
        cfg = llm_config(char)
        if cfg is not None:
            self._restore_config(cfg, char.conf_uid)

    def _restore_config(self, cfg, uid):
        row = self.entry(uid)
        if row is None and uid == self.owner and not self.invalid:
            if normalize_endpoint(cfg.base_url) in DEEPSEEK_ROOTS and not cfg.llm_api_key.strip():
                cfg.connection_blocked = "key"
            return  # Original installation or an untouched first-run template.
        if row is None:
            row = SavedConnection(base_url=GEMINI_API, model=GEMINI_FLASH)
        url = row.base_url
        key = ""
        session = self.sessions.get(uid)
        if session and session[0] == url:
            key = session[1]
        elif row.protected_key:
            try:
                key = role_vault.unseal(row.protected_key, uid, url)
                self._unreadable.discard(uid)
            except ValueError:
                self._unreadable.add(uid)  # A moved installation must ask again, never reuse another key.
        elif row.installed_key:
            key = self._installed(uid, url)
        cfg.role_scoped = True
        cfg.connection_blocked = self._blocked_reason(row, session=bool(session), has_key=bool(key))
        cfg.base_url, cfg.model, cfg.llm_api_key = url, row.model, key
        cfg.local_model = row.local_model
        cfg.grok_dual = row.grok_dual
        cfg.grok_voice = row.grok_voice
        cfg.local_background = row.local_model and row.use_for_background and not cfg.connection_blocked
        cfg.temperature = row.temperature
        cfg.organization_id = cfg.project_id = None

    def background_enabled(self, uid, cfg):
        if cfg.connection_blocked:
            return False
        row = self.saved.get(uid)
        if row is not None:
            return row.use_for_background
        direct = os.getenv("JIKIMAO_PROVIDER") == "gemini" and cfg.base_url == GEMINI_API
        return (cfg.local_background if cfg.local_model else direct) and (
            uid == self.owner and os.getenv("JIKIMAO_PORTABLE") != "1")

    def activate(self, char):
        from .backend_api import configure_backend
        from .background_settings import load_preferences
        from .memory_scope import bind_role

        cfg, uid = llm_config(char), char.conf_uid
        if uid != self._active:
            # A previously opened form must not survive switching away and back.
            self._active = uid
            self._revisions.clear()
        if cfg is None:
            # A legacy agent without an editable provider must still retire the
            # previous role's background route and invalidate its open forms.
            configure_backend("", "", "", role_id=uid, scoped=True, blocked=True)
            return
        blocked = bool(cfg.connection_blocked)
        configure_backend(cfg.base_url, cfg.llm_api_key, cfg.model, local_model=cfg.local_model,
                          background=self.background_enabled(uid, cfg), role_id=uid,
                          scoped=cfg.role_scoped, blocked=blocked,
                          foreground_only=cfg.role_scoped and cfg.base_url == DEFAULT_PROXY)
        with bind_role(uid):
            load_preferences()
