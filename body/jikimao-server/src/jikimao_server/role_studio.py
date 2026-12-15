"""Local character profiles. Only the stable id addresses a conversation store."""
import asyncio
import json
from copy import copy
from uuid import uuid4

from pydantic import BaseModel, Field

from . import skin_library as skins
from .memory_scope import atomic_write, bind_role, validate_role
from .owner_identity import Address, DEFAULT_ADDRESS, publish_role_addresses


# The public baseline must not depend on conf.yaml from an older installation.
PUBLIC_PERSONA = (
    "你是 jikimao（极其猫），一位活泼又体贴的桌面伙伴。\n"
    "和用户自然聊天，偶尔在合适的时候轻声说一句「にゃ」。\n"
    "听懂了梗就顺着话题轻轻吐槽一句，不必每次都接梗。拿不准就直说。\n"
    "一起看视频时，聊聊你们亲眼看过的有趣细节。遇到有剧情的作品，留意人物的变化，不剧透。"
)


class Profile(BaseModel):
    id: str = ""
    name: str = Field(max_length=32)
    persona: str = Field(default="", max_length=6000)
    address_as: Address = ""
    models: list[str] = Field(min_length=1, max_length=128)
    selected: str


class RoleStudio:
    def __init__(self, template, instructions, *, default_persona="", owner_instructions=None):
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
        self.lock = asyncio.Lock()
        self.active = self.owner
        self.profiles = {}
        if self.path.exists():
            data = skins.read(self.path)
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
        char = self.template.character_config
        primary = self.profiles.get(self.owner)
        self.picked = None
        # The skin picker and the studio have separate legacy save files.
        # A later picker selection overrides only the owner's current outfit.
        if skins.CHOICE.exists() and (not primary or skins.CHOICE.stat().st_mtime_ns > self.path.stat().st_mtime_ns):
            self.picked = skins.saved_choice()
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
        self._publish_addresses()

    def _publish_addresses(self):
        # A rewritten persona also opts out of the old private nickname.
        publish_role_addresses({uid: row.address_as for uid, row in self.profiles.items()
                                if row.address_as or row.persona})

    @staticmethod
    def _defaults(entries):
        # Older manifests sometimes have no outfit group or an outdated label.
        outfits = [skins.with_outfit(m) for m in entries]
        return [m["name"] for m in sorted(outfits, key=lambda m: m.get("outfit", {}).get("order", 0))
                if m.get("outfit", {}).get("group") == skins.OWNER_NAME and not m.get("imported")]

    def catalog(self, entries):
        installed = {m["name"] for m in entries}
        defaults = self._defaults(entries)
        stock = [m["name"] for m in entries if not m.get("imported")]
        primary = self.profiles.get(self.owner)
        bound = list(dict.fromkeys(defaults + (primary.models if primary else [])))
        preferred = (primary.selected if primary and primary.selected in installed
                     else self.template.character_config.live2d_model_name)
        if preferred == skins.ORBIT_NAME and not primary and not self.picked:
            preferred = skins.live2d_default(entries, verify=True) or preferred
        if preferred in stock and preferred not in bound:
            bound.append(preferred)
        rows = {}
        for uid, role in self.profiles.items():
            if uid != self.owner:
                rows[uid] = role.model_copy(deep=True)
        rows = {self.owner: Profile(id=self.owner, name=self.owner_name, models=bound or stock or list(installed),
                                    selected=preferred,
                                    persona=primary.persona if primary else "",
                                    address_as=primary.address_as if primary else ""), **rows}
        for profile in rows.values():
            profile.models = [key for key in profile.models if key in installed]
            if profile.selected not in profile.models:
                profile.selected = next(iter(profile.models), "")
        return rows

    def wardrobe(self, entries):
        role = self.catalog(entries)[self.active]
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
        config = self.template.model_copy(deep=True)
        char = config.character_config
        char.live2d_model_name = profile.selected
        if current:
            char.agent_config = current.agent_config.model_copy(deep=True)
        if profile.id != self.owner:
            char.conf_uid = profile.id
            char.character_name = char.conf_name = profile.name
            char.avatar = ""
        if profile.id != self.owner or profile.persona:
            rules = self.owner_instructions if profile.id == self.owner else self.instructions
            char.persona_prompt = (
                f"你的名字是{profile.name}。以下是你的角色设定。\n{profile.persona}\n"
                "按自己的身份自然陪伴用户。只回忆自己经历过的事，不借用其他角色的记忆。"
                "逐句按【日】自然简短的日语。【中】对应的简体中文翻译。的格式交替输出。"
                "\n" + rules
            )
        return config

    def startup(self):
        entries = skins.read(skins.MANIFEST) if skins.MANIFEST.exists() else []
        if not entries:
            return self.template.model_copy(deep=True)
        entries = [m for m in entries if skins.is_orbit(m) or skins.manifest_path(skins.SERVER, m).is_file()]
        if not entries:
            return self.template.model_copy(deep=True)
        role = self.catalog(entries)[self.active]
        if not role.selected:
            # Missing files must not silently open another character's history.
            role.selected = self.template.character_config.live2d_model_name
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
            role.models = self._defaults(entries) + role.models
        elif not role.name or not role.persona or any(ord(c) < 32 for c in role.name):
            raise ValueError("请填写角色名和核心设定。")
        if any(p.name.casefold() == role.name.casefold() and p.id != role.id for p in roles.values()):
            raise ValueError("这个名字已经有角色在用了。")
        role.models = list(dict.fromkeys(role.models))
        if role.selected not in role.models or set(role.models) - {m["name"] for m in entries}:
            raise ValueError("请选择已绑定且可用的立绘。")
        selected = next(m for m in entries if m["name"] == role.selected)
        if not skins.is_orbit(selected):
            skins.files(skins.manifest_path(skins.SERVER, selected))
        role.id = role.id or "role_" + uuid4().hex
        return role

    def persist(self, role, active):
        rows = {**self.profiles, role.id: role}
        data = {"active": active, "profiles": [row.model_dump() for row in rows.values()]}
        atomic_write(self.path, json.dumps(data, ensure_ascii=False, indent=2))
        self.profiles, self.active = rows, active
        self._publish_addresses()

    def select(self, name, entries):
        role = self.catalog(entries)[self.active]
        if name not in role.models:
            role.models.append(name)
        role.selected = name
        self.persist(role, role.id)
        if role.id == self.owner:
            skins.select(name)

    async def activate(self, cache, role):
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
        self.persist(role, role.id)
        for field in ("config", "character_config", "live2d_model", "tts_engine", "agent_engine", "system_prompt"):
            setattr(cache, field, getattr(staged, field))
        cache.history_uid = None
