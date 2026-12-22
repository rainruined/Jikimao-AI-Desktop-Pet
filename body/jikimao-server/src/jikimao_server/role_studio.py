"""Local character profiles. Only the stable id addresses a conversation store."""
import asyncio
import json
import math
import time
from contextlib import nullcontext
from copy import copy
from hashlib import sha256
from uuid import uuid4

from pydantic import BaseModel, Field

from . import role_files, skin_library as skins
from .conversation_language import DEFAULT_REPLY_RULE, LANG_TAGS, initial_reply_language, publish_language_defaults
from .memory_scope import DEFAULT_ROLE, atomic_write, bind_role, history_dir, memory_dir, validate_role
from .model_policy import XAI_API
from .owner_identity import Address, DEFAULT_ADDRESS, publish_role_addresses
from .role_connections import RoleConnections, SavedConnection, llm_config


# The public baseline must not depend on conf.yaml from an older installation.
PUBLIC_PERSONA = (
    "你是极其猫，一位活泼又体贴的桌面伙伴。\n"
    "和用户自然聊天，偶尔在合适的时候轻声说一句「にゃ」。\n"
    "听懂了梗就顺着话题轻轻吐槽一句，不必每次都接梗。拿不准就直说。\n"
    "一起看视频时，聊聊你们亲眼看过的有趣细节。遇到有剧情的作品，留意人物的变化，不剧透。"
)

# The two reviewed outfits in tools/public_live2d.json and the bundled
# lightweight renderer can be shared without taking them away from the owner.
# Display labels, outfit groups and arbitrary local imports are not proof.
_STARTER_URLS = {
    "StarCat_Reactions": "/live2d-models/StarCat_Reactions/StarCat_Reactions.model3.json",
    "jikimao": "/live2d-models/jikimao/Gemini_Chan.model3.json",
    skins.ORBIT_NAME: skins.ORBIT_URL,
}

# This is a separate character, never a shared starter outfit for the cat.
GROK_ID = "grokchan"
GROK_NAME = "Grok 酱"
GROK_MODEL = "GrokChan"
GROK_URL = "/live2d-models/GrokChan/GrokChan.model3.json"
_GROK_PERSONA = "14322587a6e8d5d17596223fdeab0a8ff09ecb9fc6c1d34d9939b00f8ddb9ab6"


# A deleted character can come back for this long. Until then all of her files
# stay where they are, so taking her off the list is one small atomic write.
KEEP_DELETED_DAYS = 30


def _starter_ids(entries):
    eligible = set()
    seen = set()
    for row in entries:
        name = row["name"]
        if name not in _STARTER_URLS:
            continue
        if name in seen or row.get("imported", False) is not False or row.get("url") != _STARTER_URLS[name]:
            eligible.discard(name)
        else:
            eligible.add(name)
        seen.add(name)
    return eligible


class Profile(BaseModel):
    id: str = ""
    name: str = Field(max_length=32)
    persona: str = Field(default="", max_length=6000)
    address_as: Address = ""
    models: list[str] = Field(min_length=1, max_length=128)
    selected: str


class Deleted(BaseModel):
    profile: Profile
    at: float = Field(ge=0, allow_inf_nan=False)
    builtin: bool = False

    def days_left(self, now=None):
        spent = ((time.time() if now is None else now) - self.at) / 86400
        return max(0, min(KEEP_DELETED_DAYS, math.ceil(KEEP_DELETED_DAYS - spent)))


def _resembles_grok(role):
    return (role.id.casefold() == GROK_ID or role.name.casefold() == GROK_NAME.casefold()
            or any(name.casefold() == GROK_MODEL.casefold() for name in [*role.models, role.selected]))


def _grok_artwork(items):
    """An imported rig, duplicated ID or matching display label is insufficient."""
    item, = (row for row in items if row["name"].casefold() == GROK_MODEL.casefold()
             or row.get("url", "").casefold() == GROK_URL.casefold())
    if (item["name"] != GROK_MODEL or item.get("url") != GROK_URL
            or item.get("imported", False) is not False or not isinstance(item.get("emotionMap"), dict)):
        raise ValueError
    manifest = skins.manifest_path(skins.SERVER, item)
    if manifest != skins.SERVER.resolve() / GROK_URL.lstrip("/"):
        raise ValueError
    skins.check_artwork(manifest)


def public_grok(root):
    """Only the reviewed, redistributable persona and an intact stock model qualify."""
    try:
        _grok_artwork(skins.read(skins.MANIFEST))
        path = root.resolve() / "docs" / "characters" / "grok-chan.en.txt"
        if path.resolve() != path or path.stat().st_size > 8192:
            return None
        text = path.read_bytes().replace(b"\r\n", b"\n")
        if sha256(text).hexdigest() != _GROK_PERSONA:
            return None
        return Profile(id=GROK_ID, name=GROK_NAME, persona=text.decode().strip(),
                       models=[GROK_MODEL], selected=GROK_MODEL)
    except (ValueError, OSError, KeyError, TypeError, AttributeError, RuntimeError):
        # The cat remains usable when the optional public assets are missing.
        return None


def _independent_character(profile, connection, *, builtin):
    # Only the role's own provider and the local speech pipeline belong here.
    # Legacy templates may point the agent at a different provider entirely,
    # with its own credentials, cloud speech services and extra MCP servers.
    from .config_manager.character import CharacterConfig
    return CharacterConfig.model_validate({
        "conf_uid": profile.id, "conf_name": profile.name, "character_name": profile.name,
        "live2d_model_name": profile.selected, "persona_prompt": profile.persona or profile.name,
        "human_name": profile.address_as or ("Master" if builtin else "User"),
        "agent_config": {
            "conversation_agent_choice": "basic_memory_agent",
            "agent_settings": {"basic_memory_agent": {
                "llm_provider": "openai_compatible_llm", "use_mcpp": True, "mcp_enabled_servers": ["jikimao"],
            }},
            "llm_configs": {"openai_compatible_llm": connection},
        },
        "asr_config": {"asr_model": "sherpa_onnx_asr", "sherpa_onnx_asr": {
            "model_type": "sense_voice", "sense_voice": "./models/asr-models/model.int8.onnx",
            "tokens": "./models/asr-models/tokens.txt", "num_threads": 4, "use_itn": True, "provider": "cpu"}},
        "tts_config": {"tts_model": "voicevox_tts", "voicevox_tts": {
            "base_url": "http://127.0.0.1:50021", "speaker": 58, "speed_scale": 1.03}},
        "tts_preprocessor_config": {"remove_special_char": True, "translator_config": {
            "translate_audio": False, "translate_provider": "deeplx"}},
        "vad_config": {"vad_model": None},
    })


class RoleStudio:
    def __init__(self, template, instructions, *, default_persona="", owner_instructions=None, starter=None,
                 install_language: str | None = None):
        self.install_language = install_language if install_language in LANG_TAGS else None
        self.template = template.model_copy(deep=True)
        self.owner = self.template.character_config.conf_uid
        self.instructions = instructions
        self.owner_instructions = owner_instructions or instructions
        # Never derive the public editor text from a private character config.
        self.default_persona = default_persona.strip()
        if self.default_persona:
            # The same clean baseline backs first launch, reset and missing assets.
            char = self.template.character_config
            char.persona_prompt = self.default_persona + "\n\n" + self.owner_instructions
            char.human_name = DEFAULT_ADDRESS
        self.path = skins.SERVER / "characters" / "studio.local.json"
        with role_files.catalog_lock(self.path, self.owner, startup=True) as text:
            self._version = role_files.version(text)
            self.connections = RoleConnections(self.path.parent, self.template.character_config)
        self.lock = asyncio.Lock()
        self.active = self.owner
        self.profiles = {}
        self.builtin_roles = set()
        self.deleted = {}
        self.retired_models = set()
        self.starter_declined = False
        self._pending_starter = None
        if text is not None:
            data = json.loads(text)
            # IDs are generated locally. Also check hand-edited or restored profiles
            # before an active role can bind another Windows memory directory.
            ids = {self.owner.casefold(): self.owner}
            for row in data["profiles"]:
                profile = Profile.model_validate(row)
                uid = validate_role(profile.id)
                if ids.setdefault(uid.casefold(), uid) != uid or uid in self.profiles:
                    raise ValueError("角色标识重复，请核对角色配置。")
                self.profiles[uid] = profile
            if data["active"] in self.profiles:
                self.active = data["active"]
            # An ID or a model label alone cannot identify a public preset. A
            # pre-existing developer role with the same ID keeps all its settings.
            if data.get("builtin_roles") == [GROK_ID] and GROK_ID in self.profiles and GROK_ID != self.owner:
                self.builtin_roles.add(GROK_ID)
            for row in data.get("deleted", []):
                try:
                    gone = Deleted.model_validate(row)
                    uid = validate_role(gone.profile.id)
                except ValueError:
                    continue
                # Whoever is still listed wins over an entry left by another version.
                if ids.setdefault(uid.casefold(), uid) == uid and uid != self.owner and uid not in self.profiles:
                    self.deleted[uid] = gone
            self.retired_models = {name for name in data.get("retired_models", []) if isinstance(name, str)}
            self.starter_declined = data.get("starter_declined") is True
        char = self.template.character_config
        primary = self.profiles.get(self.owner)
        self.picked = None
        # The skin picker and the studio have separate legacy save files.
        # A later picker selection overrides only the owner's current outfit.
        if skins.CHOICE.exists() and (not primary or skins.CHOICE.stat().st_mtime_ns > self.path.stat().st_mtime_ns):
            self.picked = skins.saved_choice()
            if self.picked and self.picked in self._other_models():
                self.picked = None
            if self.picked:
                char.live2d_model_name = self.picked
            if primary and self.picked:
                primary.selected = self.picked
                if self.picked not in primary.models:
                    primary.models.append(self.picked)
        self.owner_name = skins.owner_name(primary.name if primary else None)
        if not self.default_persona and self.owner_name == skins.OWNER_NAME:
            self.owner_name = skins.owner_name(getattr(char, "character_name", ""))
        if hasattr(char, "character_name"):
            char.character_name = char.conf_name = self.owner_name
        if self.default_persona == PUBLIC_PERSONA:
            if self.owner_name == skins.OWNER_NAME:
                # Keep the internal wardrobe and storage name out of Chinese dialogue.
                char.persona_prompt += (
                    "\nYour name is 极其猫 in Chinese dialogue and subtitles, including translations. "
                    "Use jikimao for your name in other languages. Never give both names on one line."
                )
            else:
                # Restored profiles may have a custom name even if the persona was reset.
                char.persona_prompt = char.persona_prompt.replace("你是极其猫，", f"你是{self.owner_name}，", 1)
        if starter and self._can_add_starter(starter):
            self.profiles[GROK_ID] = starter.model_copy(deep=True)
            self.builtin_roles.add(GROK_ID)
            self._pending_starter = GROK_ID
        self._publish_presets()
        self._publish_addresses()

    def _publish_presets(self):
        if GROK_ID in self.builtin_roles:
            self.connections.presets[GROK_ID] = SavedConnection(
                base_url=XAI_API, model="grok-4.7", needs_auth=True, grok_dual=True, grok_voice=False)
        publish_language_defaults(
            {uid: initial_reply_language("en", self.install_language) for uid in self.builtin_roles},
            fallback=initial_reply_language("ja", self.install_language),
        )

    def _can_add_starter(self, starter):
        # Someone who was deleted must not be back after the next launch.
        if self.starter_declined:
            return False
        if (starter.id != GROK_ID or self.connections.invalid or self.owner.casefold() == GROK_ID
                or self.template.character_config.live2d_model_name.casefold() == GROK_MODEL.casefold()
                or self.owner_name.casefold() == starter.name.casefold()):
            return False
        if any(_resembles_grok(role) for role in self.profiles.values()):
            return False
        # Don't attach an old history, connection, grants or local preferences
        # to a new identity when only part of a previous installation remains.
        try:
            permissions = self.path.parent / "permissions.roles.local.json"
            if permissions.is_symlink() or self.path.parent.is_symlink():
                return False
            grants = skins.read(permissions) if permissions.exists() else {}
            if not isinstance(grants, dict) or any(uid.casefold() == GROK_ID for uid in (*grants, *self.connections.saved)):
                return False
            with bind_role(GROK_ID):
                return not (memory_dir().exists() or history_dir().exists())
        except (ValueError, OSError, RuntimeError):
            return False

    def _publish_addresses(self):
        # A rewritten persona also opts out of the old private nickname.
        publish_role_addresses({uid: row.address_as for uid, row in self.profiles.items()
                                if row.address_as or row.persona})

    def _other_models(self, entries=None):
        """Protect every other role's models except stock and explicit shared bindings."""
        reserved = {key for uid, role in self.profiles.items() if uid != self.owner for key in role.models}
        # The outfits of a deleted character wait to be chosen by someone. They
        # never turn into extra outfits of the cat by themselves.
        reserved |= self.retired_models.union(*(gone.profile.models for gone in self.deleted.values()))
        if self.owner in self.profiles:
            reserved.difference_update(self.profiles[self.owner].models)
        if reserved.isdisjoint(_STARTER_URLS):
            return reserved
        if entries is None:
            entries = skins.read(skins.MANIFEST)
        return reserved - _starter_ids(entries)

    def _owner_entries(self, entries):
        reserved = self._other_models(entries)
        # Never turn an unclaimed public character into an extra cat outfit,
        # even when its profile failed verification or the model is damaged.
        primary = self.profiles.get(self.owner)
        if (not (primary and GROK_MODEL in primary.models)
                and self.template.character_config.live2d_model_name != GROK_MODEL
                and any(m["name"] == GROK_MODEL and m.get("url") == GROK_URL and not m.get("imported")
                        for m in entries)):
            reserved.add(GROK_MODEL)
        return [m for m in entries if m["name"] not in reserved]

    @staticmethod
    def _defaults(entries):
        # Older manifests sometimes have no outfit group or an outdated label.
        outfits = [skins.with_outfit(m) for m in entries]
        return [m["name"] for m in sorted(outfits, key=lambda m: m.get("outfit", {}).get("order", 0))
                if m.get("outfit", {}).get("group") == skins.OWNER_NAME and not m.get("imported")]

    def catalog(self, entries):
        installed = {m["name"] for m in entries}
        available = self._owner_entries(entries)
        owner_models = [m["name"] for m in available]
        defaults = self._defaults(available)
        stock = [m["name"] for m in available if not m.get("imported")]
        primary = self.profiles.get(self.owner)
        bound = list(dict.fromkeys(defaults + (primary.models if primary else [])))
        preferred = (primary.selected if primary and primary.selected in installed
                     else self.template.character_config.live2d_model_name)
        if preferred == skins.ORBIT_NAME and not primary and not self.picked:
            preferred = skins.live2d_default(available, verify=True) or preferred
        if preferred in stock and preferred not in bound:
            bound.append(preferred)
        rows = {}
        for uid, role in self.profiles.items():
            if uid != self.owner:
                rows[uid] = role.model_copy(deep=True)
        # Saved profiles require a model. Like missing files, an empty wardrobe
        # is represented only in this filtered view, never persisted.
        rows = {self.owner: Profile(id=self.owner, name=self.owner_name,
                                    models=bound or stock or owner_models or [preferred],
                                    selected=preferred,
                                    persona=primary.persona if primary else "",
                                    address_as=primary.address_as if primary else ""), **rows}
        for profile in rows.values():
            allowed = owner_models if profile.id == self.owner else installed
            profile.models = [key for key in profile.models if key in allowed]
            if profile.selected not in profile.models:
                profile.selected = next(iter(profile.models), "")
        return rows

    def wardrobe(self, entries):
        role = self.catalog(entries)[self.active]
        if role.id == self.owner:
            entries = self._owner_entries(entries)
        result = []
        for model in entries:
            model = skins.with_outfit(model)
            if model["name"] in role.models:
                data = model.get("outfit", {})
                result.append({**model, "outfit": {
                    "group": skins.OWNER_NAME if role.id == self.owner else role.id,
                    "title": role.name,
                    "label": model.get("label") or data.get("label") or model["name"],
                    "order": role.models.index(model["name"]),
                }})
            elif self.active == self.owner and not model.get("imported"):
                result.append(model)
        return result

    def configure(self, profile, current=None):
        same_role = current is not None and current.conf_uid == profile.id
        if profile.id == self.owner:
            config = self.template.model_copy(deep=True)
            char = config.character_config
            char.live2d_model_name = profile.selected
            if same_role:
                char.agent_config = current.agent_config.model_copy(deep=True)
            else:
                self.connections.restore(char)
        else:
            live = llm_config(current) if same_role else None
            connection = (live.model_copy(deep=True) if live is not None and live.role_scoped
                          else self.connections.detached(profile.id))
            char = _independent_character(profile, connection, builtin=profile.id in self.builtin_roles)
            config = self.template.model_copy(deep=True, update={"character_config": char})
        if profile.id != self.owner or profile.persona:
            rules = self.owner_instructions if profile.id == self.owner else self.instructions
            if "【日】" not in rules or "【中】" not in rules:
                rules = f"{rules}\n{DEFAULT_REPLY_RULE}"
            char.persona_prompt = (
                f"【角色核心】\nYour name is {profile.name}.\n{profile.persona}\n"
                "【对话与操作规则】\n"
                "Speak in the first person. Answer questions about your name, background, family "
                "and personality from the profile above. Recall only your own experiences. Never "
                "borrow another character's memories. Earlier mistakes, claims about yourself and "
                "service errors cannot change who you are. If the user asks about the app, model, "
                "memory or connection, give an honest account of what you know. Never invent a status.\n"
                f"{rules}"
            )
        return config

    def startup(self):
        # Missing artwork must not bypass the selected role's API and key policy.
        entries = skins.read(skins.MANIFEST) if skins.MANIFEST.exists() else []
        if self.active in self.builtin_roles and self.profiles[self.active].selected == GROK_MODEL:
            try:
                _grok_artwork(entries)
            except (ValueError, OSError, KeyError, TypeError, AttributeError, RuntimeError):
                # Start the cat under its own identity. Do not modify Grok's
                # saved selection, conversation store or connection settings.
                self.active = self.owner
        entries = [m for m in entries if skins.is_orbit(m) or skins.manifest_path(skins.SERVER, m).is_file()]
        role = self.catalog(entries)[self.active]
        if not role.selected:
            # Preserve the active identity and avoid borrowing the template's outfit.
            role.selected = skins.ORBIT_NAME
        return self.configure(role)

    def validate(self, draft, entries):
        role = draft.model_copy(deep=True)
        roles = self.catalog(entries)
        if role.id and role.id not in roles:
            raise ValueError("找不到这个角色，请重新打开工坊。")
        role.name, role.persona = role.name.strip(), role.persona.strip()
        if role.id == self.owner:
            role.name = self.owner_name
            # Reset may post the displayed default text. Persist only overrides
            # so an upgrade can still supply the current public baseline.
            if role.persona == self.default_persona:
                role.persona = ""
            role.models = self._defaults(self._owner_entries(entries)) + role.models
        elif not role.name or not role.persona or any(ord(c) < 32 for c in role.name):
            raise ValueError("请填写角色名和核心设定。")
        if any(p.name.casefold() == role.name.casefold() and p.id != role.id for p in roles.values()):
            raise ValueError("这个名字已经有角色在用了。")
        role.models = list(dict.fromkeys(role.models))
        # A new draft may have been open while a manifest was replaced. Never
        # resolve a stock choice to an imported model with a matching name.
        if not role.id and (set(role.models) & _STARTER_URLS.keys()) - _starter_ids(entries):
            raise ValueError("内置立绘已变化，请重新打开角色工坊。")
        if GROK_ID in self.builtin_roles and role.id != GROK_ID and GROK_MODEL in role.models:
            raise ValueError("这套立绘属于 Grok 酱，请切换到她的衣橱。")
        if role.selected not in role.models or set(role.models) - {m["name"] for m in entries}:
            raise ValueError("请选择已绑定且可用的立绘。")
        selected = next(m for m in entries if m["name"] == role.selected)
        if not skins.is_orbit(selected):
            skins.files(skins.manifest_path(skins.SERVER, selected))
        role.id = role.id or "role_" + uuid4().hex
        return role

    def persist(self, role, active):
        self._commit({**self.profiles, role.id: role}, active)

    def _commit(self, profiles, active, *, erasing=None, restoring=None, **changes):
        before = self._version
        state = {key: changes.get(key, getattr(self, key))
                 for key in ("builtin_roles", "deleted", "retired_models", "starter_declined")}
        data = {"active": active, "profiles": [row.model_dump() for row in profiles.values()]}
        if state["builtin_roles"]:
            data["builtin_roles"] = sorted(state["builtin_roles"])
        if state["deleted"]:
            data["deleted"] = [row.model_dump() for row in state["deleted"].values()]
        if state["retired_models"]:
            data["retired_models"] = sorted(state["retired_models"])
        if state["starter_declined"]:
            data["starter_declined"] = True
        text = json.dumps(data, ensure_ascii=False, indent=2)
        after = role_files.version(text)
        with role_files.catalog_lock(self.path, self.owner) as current:
            if role_files.version(current) != before or self._version != before:
                # A second process may already have restored the same role.
                raise OSError("Character catalog has changed. Reload before writing.")
            if restoring is not None:
                role_files.restore_legacy(restoring)
            staging = (role_files.erase_files(erasing, self.path, self.connections, before, after)
                       if erasing is not None else nullcontext())
            with staging:
                atomic_write(self.path, text)
            self.profiles, self.active = profiles, active
            for key, value in state.items():
                setattr(self, key, value)
            self._pending_starter = None
            self._version = after
            self._publish_addresses()

    def can_delete(self, uid):
        # The original character owns the files outside any role folder.
        return uid in self.profiles and uid not in (self.owner, DEFAULT_ROLE)

    def delete(self, uid, *, successor=None):
        """Take someone off the list. Her files stay in place until she is erased."""
        if not self.can_delete(uid) or (uid == self.active and successor is None):
            raise ValueError("这个角色不能删除。")
        role = self.profiles[uid]
        rows = {key: row for key, row in self.profiles.items() if key != uid}
        if successor is not None:
            rows[successor.id] = successor
        self._commit(rows, self.active if successor is None else successor.id,
                     builtin_roles=self.builtin_roles - {uid},
                     deleted={**self.deleted, uid: Deleted(profile=role, at=time.time(), builtin=uid in self.builtin_roles)},
                     starter_declined=self.starter_declined or _resembles_grok(role))

    def restore(self, uid):
        gone = self.deleted[uid]
        role = gone.profile.model_copy(deep=True)
        taken = {self.owner_name.casefold(), *(row.name.casefold() for row in self.profiles.values())}
        name, number = role.name, 2
        while role.name.casefold() in taken:
            suffix = f" {number}"
            role.name, number = name[:32 - len(suffix)] + suffix, number + 1
        self._commit({**self.profiles, uid: role}, self.active, restoring=uid,
                     deleted={key: row for key, row in self.deleted.items() if key != uid},
                     builtin_roles=self.builtin_roles | ({uid} if gone.builtin else set()))
        self._publish_presets()
        return role

    def erase(self, uid):
        """Delete what belonged to her alone. Nothing changes if one of her files is still in use."""
        from . import tool_policy

        gone = self.deleted[uid]
        if uid in self.profiles or uid in (self.owner, self.active, DEFAULT_ROLE):
            raise ValueError("这个角色不能删除。")
        self._commit(self.profiles, self.active, erasing=uid,
                     retired_models=self.retired_models | set(gone.profile.models),
                     deleted={key: row for key, row in self.deleted.items() if key != uid})
        self.connections.forget(uid)
        tool_policy.forget(uid)

    def deleted_roles(self):
        rows = sorted(self.deleted.items(), key=lambda item: item[1].at, reverse=True)
        return [{"id": uid, "name": gone.profile.name, "days_left": gone.days_left()} for uid, gone in rows]

    async def tidy(self):
        """Once per launch. Whoever was deleted long enough ago is erased for good."""
        async with self.lock:
            try:
                await asyncio.to_thread(role_files.sweep, self.path, self.owner, (*self.profiles, *self.deleted))
            except OSError:
                return  # A previous deletion still needs cleanup.
            for uid in [uid for uid, gone in self.deleted.items() if not gone.days_left()]:
                try:
                    await asyncio.to_thread(self.erase, uid)
                except (OSError, ValueError, KeyError):
                    continue  # In use or unreadable. Try again on the next launch.

    def persist_starter(self, uid):
        if uid == self._pending_starter:
            self.persist(self.profiles[uid], self.active)

    def select(self, name, entries):
        # catalog() filters missing files. Changing one outfit must not erase
        # bindings to a temporarily unavailable import.
        saved = self.profiles.get(self.active)
        role = saved.model_copy(deep=True) if saved else self.catalog(entries)[self.active]
        if name not in role.models:
            role.models.append(name)
        role.selected = name
        self.persist(role, role.id)
        if role.id == self.owner:
            # The catalog is authoritative. A busy legacy picker file cannot
            # turn an already committed selection into a failed switch.
            try:
                skins.select(name)
            except OSError:
                pass

    async def activate(self, cache, role, *, deleting=None):
        """Stage the new identity first. Existing sockets retain their own context."""
        from .live2d_model import Live2dModel

        next_config = self.configure(role, cache.character_config)
        char = next_config.character_config
        staged = copy(cache)
        staged.config, staged.character_config = next_config, char
        staged.live2d_model = Live2dModel(role.selected, str(skins.MANIFEST))
        with bind_role(role.id):
            same_role = cache.character_config.conf_uid == role.id
            if not same_role:
                # Reuse identical local recognition models. Never carry an
                # owner's speech or translation service into a different role.
                previous_asr = getattr(cache.character_config, "asr_config", None)
                if hasattr(staged, "init_asr") and previous_asr != char.asr_config:
                    staged.asr_engine = None
                    staged.init_asr(char.asr_config)
                if hasattr(staged, "init_translate"):
                    staged.translate_engine = None
                    staged.init_translate(char.tts_preprocessor_config.translator_config)
                if hasattr(staged, "init_vad"):
                    staged.vad_engine = None
                    staged.init_vad(char.vad_config)
                staged.init_tts(char.tts_config, force=True)
            if same_role and hasattr(getattr(cache, "agent_engine", None), "for_session"):
                # Preserve the live API transport so in-session provider changes
                # still reach the open WebSocket after a wardrobe edit.
                staged.system_prompt = await staged.construct_system_prompt(char.persona_prompt)
                staged.agent_engine = cache.agent_engine.for_session(
                    cache.tool_manager, cache.tool_executor,
                    live2d_model=staged.live2d_model, system=staged.system_prompt)
            else:
                await staged.init_agent(char.agent_config, char.persona_prompt, force=True)
        # One write both brings the next character and takes the last one off the list.
        if deleting is None:
            self.persist(role, role.id)
        else:
            self.delete(deleting, successor=role)
        for field in ("config", "character_config", "live2d_model", "tts_engine", "agent_engine", "system_prompt"):
            setattr(cache, field, getattr(staged, field))
        for field in ("asr_engine", "translate_engine", "vad_engine"):
            if hasattr(staged, field):
                setattr(cache, field, getattr(staged, field))
        cache.history_uid = None
        self.connections.activate(char)
