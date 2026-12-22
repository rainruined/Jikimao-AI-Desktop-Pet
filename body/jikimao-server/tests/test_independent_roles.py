"""Character Studio must not copy alternative legacy services into a new role."""
from contextlib import ExitStack
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

import httpx
from fastapi import FastAPI

from jikimao_server import backend_api, conversation_language, owner_identity, skin_library as skins, tool_policy
from jikimao_server.agent.stateless_llm import openai_compatible_llm
from jikimao_server.config_manager.main import Config
from jikimao_server.config_manager.stateless_llm import GeminiConfig
from jikimao_server.jikimao_api import init_jikimao_api_routes
from jikimao_server.memory_scope import DEFAULT_ROLE, bind_role, memory_dir
from jikimao_server.model_policy import GEMINI_API
from jikimao_server.role_connections import llm_config
from jikimao_server.role_studio import Profile, RoleStudio
from jikimao_server.service_context import ASRFactory, ServiceContext, TranslateFactory, TTSFactory
from jikimao_server.tts.voicevox_tts import TTSEngine as Voicevox


def legacy_template():
    return Config.model_validate({
        "system_config": {"conf_version": "test", "host": "127.0.0.1", "port": 12345,
                          "config_alts_dir": "characters", "tool_prompts": {}},
        "character_config": {
            "conf_uid": DEFAULT_ROLE, "conf_name": "owner", "character_name": "owner",
            "human_name": "private-name", "persona_prompt": "private-persona", "live2d_model_name": skins.ORBIT_NAME,
            "agent_config": {
                "conversation_agent_choice": "basic_memory_agent",
                "agent_settings": {"basic_memory_agent": {"llm_provider": "deepseek_llm", "use_mcpp": True,
                                                          "mcp_enabled_servers": ["private-tools"]}},
                "llm_configs": {
                    "openai_compatible_llm": {"base_url": GEMINI_API, "model": "demo", "llm_api_key": "private-a"},
                    "deepseek_llm": {"model": "deepseek-flash", "llm_api_key": "private-b"},
                },
            },
            "asr_config": {"asr_model": "azure_asr", "azure_asr": {"api_key": "private-c", "region": "west"}},
            "tts_config": {"tts_model": "azure_tts", "azure_tts": {
                "api_key": "private-d", "region": "west", "voice": "demo", "pitch": "0", "rate": "0"}},
            "tts_preprocessor_config": {"remove_special_char": True, "translator_config": {
                "translate_audio": True, "translate_provider": "deeplx",
                "deeplx": {"deeplx_target_lang": "JA", "deeplx_api_endpoint": "https://private-a.invalid"}}},
            "vad_config": {"vad_model": None},
        },
    })


class IndependentRoles(IsolatedAsyncioTestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        use = stack.enter_context
        root = Path(use(TemporaryDirectory())).resolve()
        use(patch.dict(os.environ, JIKIMAO_PORTABLE="1", JIKIMAO_MEMORY_DIR=str(root / "memory"),
                       JIKIMAO_HISTORY_DIR=str(root / "history"), JIKIMAO_SETTINGS_FILE=str(root / "prefs.json")))
        use(patch.multiple(skins, SERVER=root, MANIFEST=root / "model_dict.json", CHOICE=root / "skin.local.json"))
        use(patch.multiple(tool_policy, _FILE=root / "permissions.local.json", _studio=None))
        use(patch.object(owner_identity, "_role_addresses", {}))
        use(patch.object(conversation_language, "_defaults", {}))
        use(patch.object(backend_api, "_configured", backend_api._Configured()))
        use(patch("jikimao_server.background_settings.load_preferences"))
        use(patch.object(ASRFactory, "get_asr_system", side_effect=lambda name, **_: name))
        use(patch.object(TranslateFactory, "get_translator", return_value="private-translation"))
        use(patch.object(TTSFactory, "get_tts_engine", side_effect=lambda name, **_: (
            Voicevox(warmup=False) if name == "voicevox_tts" else name)))
        self.sent = []
        use(patch.object(openai_compatible_llm, "DefaultAsyncHttpxClient", side_effect=lambda **_:
                         httpx.AsyncClient(transport=httpx.MockTransport(self.sent.append))))
        self.items = [skins.orbit_model()]
        skins.save(self.items)
        self.template = legacy_template()
        self.studio = RoleStudio(self.template, "shared rules")
        tool_policy._FILE.write_text(tool_policy.Permissions(keyboard=True, windows=True).model_dump_json(), "utf-8")
        tool_policy.initialize_permissions(self.studio)
        self.role = self.studio.validate(Profile(name="Reader", persona="Reads aloud", models=[skins.ORBIT_NAME],
                                                 selected=skins.ORBIT_NAME), self.items)
        self.cache = ServiceContext()
        self.cache.config = self.studio.startup()
        self.cache.character_config = self.cache.config.character_config
        self.cache.system_config = self.cache.config.system_config
        self.cache.asr_engine = "azure_asr"
        self.cache.translate_engine = "private-translation"

    async def activate(self, profile):
        await self.studio.activate(self.cache, profile)
        llm = self.cache.agent_engine._llm
        self.addAsyncCleanup(llm.close)
        return llm

    def test_gemini_alias_trailing_slash_preserves_only_the_owner_installed_key(self):
        agent = self.template.character_config.agent_config
        agent.agent_settings.basic_memory_agent.llm_provider = "gemini_llm"
        agent.llm_configs.gemini_llm = GeminiConfig(model="original", llm_api_key="private-g")
        vault = RoleStudio(self.template, "shared rules").connections
        cfg = vault.detached(DEFAULT_ROLE)
        self.assertEqual(vault.key_storage(DEFAULT_ROLE, cfg), "installed")
        cfg.base_url, cfg.model = GEMINI_API, "edited"
        vault.remember(DEFAULT_ROLE, cfg, background=False, remember_key=False)
        self.assertNotIn("private-", vault.path.read_text("utf-8"))
        reopened = RoleStudio(self.template, "shared rules").connections
        self.assertEqual(reopened.detached(DEFAULT_ROLE).llm_api_key, "private-g")
        self.assertFalse(reopened.detached(self.role.id).llm_api_key)
        agent.llm_configs.gemini_llm.base_url = GEMINI_API + "/other"
        changed = RoleStudio(self.template, "shared rules").connections.detached(DEFAULT_ROLE)
        self.assertEqual((changed.llm_api_key, changed.connection_blocked), ("", "key"))

    def test_unavailable_legacy_agent_retires_preceding_role_and_background_access(self):
        vault = self.studio.connections
        backend_api.configure_backend(GEMINI_API, "private-a", "demo", role_id=DEFAULT_ROLE, scoped=True,
                                      background=True)
        revision = vault.revision(DEFAULT_ROLE)
        vault.activate(SimpleNamespace(conf_uid=self.role.id))
        self.assertEqual(backend_api.active_role_id(), self.role.id)
        self.assertFalse(backend_api.foreground_ready())
        self.assertFalse(backend_api.background_destination())
        self.assertFalse(backend_api.role_background_authorized(DEFAULT_ROLE))
        self.assertNotEqual(revision, vault.revision(DEFAULT_ROLE))
        self.assertFalse(self.sent)

    async def test_legacy_owner_editor_follows_active_provider_and_restores_new_settings(self):
        source = self.template.model_dump()
        self.cache.studio = self.studio
        owner = self.studio.catalog(self.items)[DEFAULT_ROLE]
        initial = await self.activate(owner)
        app = FastAPI()
        app.include_router(init_jikimao_api_routes(self.cache))
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://fixture/api/jkm/") as ui:
            info = (await ui.get("llm-config")).raise_for_status()
            self.assertNotIn("private-", info.text)
            self.assertEqual(info.json()["model"], initial.model)
            self.assertEqual(info.json()["base_url"], initial.base_url)
            self.assertEqual(initial.client.api_key, "private-b")
            form = {k: info.json()[k] for k in ("role_id", "active_role_id", "connection_revision")}
            # A blank key cannot bring either legacy credential to a different cloud.
            denied = await ui.post("llm-config", json={**form, "base_url": GEMINI_API, "model": "other"})
            self.assertEqual(denied.status_code, 400)
            self.assertNotIn("private-", denied.text)
            reply = (await ui.post("llm-config", json={
                **form, "base_url": "http://127.0.0.1:11434/v1", "model": "offline", "local_model": True,
            })).raise_for_status()
            self.assertNotIn("private-", reply.text)
            self.assertTrue(initial.local_model)
            self.assertEqual(initial.client.api_key, "")
        self.assertNotIn("private-", self.studio.connections.path.read_text("utf-8"))
        self.studio = RoleStudio(self.template, "shared rules")
        await self.activate(self.role)
        restored = await self.activate(owner)
        self.assertTrue(restored.local_model)
        self.assertEqual((restored.model, restored.client.api_key), ("offline", ""))
        self.assertEqual(self.template.model_dump(), source)
        self.assertFalse(self.sent)

    async def test_broken_vault_and_missing_alias_key_do_not_fall_back_to_legacy_credentials(self):
        self.template.character_config.agent_config.llm_configs.deepseek_llm.llm_api_key = ""
        empty = RoleStudio(self.template, "shared rules").startup().character_config
        self.assertEqual(llm_config(empty).connection_blocked, "key")
        self.template = legacy_template()
        await self.activate(self.role)
        self.studio.connections.path.write_text("{", "utf-8")
        self.studio = RoleStudio(self.template, "shared rules")
        owner = await self.activate(self.studio.catalog(self.items)[DEFAULT_ROLE])
        self.assertEqual((owner.connection_blocked, owner.client.api_key), ("invalid", ""))
        self.assertFalse(backend_api.foreground_ready())
        self.assertFalse(backend_api.background_destination())
        self.assertTrue([s async for s in owner.chat_completion([{"role": "user", "content": "hi"}])])
        self.assertFalse(self.sent)
        self.assertEqual(self.studio.connections.path.read_text("utf-8"), "{")

    async def test_new_role_and_restart_have_no_legacy_cloud_engine_or_grants(self):
        llm = await self.activate(self.role)
        self.assertTrue(backend_api.desktop_key_missing(self.role.id, llm))
        self.assertEqual([chunk async for chunk in llm.chat_completion([{"role": "user", "content": "hi"}])],
                         ["请先在设置里填写当前服务的 API 密钥。"])
        self.assertFalse(self.sent)
        self.assertEqual(self.cache.asr_engine, "sherpa_onnx_asr")
        self.assertIsNone(self.cache.translate_engine)
        self.assertEqual(self.cache.tts_engine.role_id, self.role.id)
        self.assertFalse(self.cache.tts_engine.snapshot().enabled)
        self.assertFalse(tool_policy.permissions().keyboard or tool_policy.permissions().windows)
        restored = RoleStudio(self.template, "shared rules").startup().character_config
        for char in (self.cache.character_config, restored):
            self.assertNotIn("private-", char.model_dump_json())
            self.assertIn("Reads aloud", char.persona_prompt)
            self.assertEqual(char.agent_config.agent_settings.basic_memory_agent.llm_provider, "openai_compatible_llm")
            self.assertEqual(llm_config(char).connection_blocked, "key")
        original = await self.activate(self.studio.catalog(self.items)[DEFAULT_ROLE])
        self.assertEqual(original.client.api_key, "private-b")
        self.assertEqual(self.cache.asr_engine, "azure_asr")
        self.assertEqual(self.cache.tts_engine, "azure_tts")
        self.assertEqual(self.cache.translate_engine, "private-translation")
        self.assertTrue(tool_policy.permissions().keyboard)

    async def test_inactive_local_profile_reopens_with_its_own_voice_language_and_model(self):
        self.studio.persist(self.role, DEFAULT_ROLE)
        with bind_role(self.role.id):
            conversation_language.save_language(conversation_language.ConversationLanguage(language="ko-en"))
            (memory_dir() / "voice.local.json").write_text(json.dumps({"enabled": False, "choice": {
                "provider": "voicevox", "language": "ja", "voice": "7", "speed": 1.22}}), "utf-8")
        cfg = self.studio.connections.detached(self.role.id)
        cfg.local_model, cfg.base_url, cfg.model = True, "http://127.0.0.1:11434/v1", "reader-model"
        self.studio.connections.remember(self.role.id, cfg, background=False, remember_key=False)
        llm = await self.activate(self.role)
        self.assertTrue(llm.local_model)
        self.assertEqual((llm.model, llm.client.api_key), ("reader-model", ""))
        self.assertFalse(self.cache.tts_engine.snapshot().enabled)
        self.assertEqual(self.cache.tts_engine.snapshot().choice.voice, "7")
        self.assertEqual(self.cache.tts_engine.snapshot().choice.speed, 1.22)
        restored = RoleStudio(self.template, "shared rules").startup().character_config
        self.assertEqual(llm_config(restored).model, "reader-model")
        self.assertTrue(llm_config(restored).local_model)
        self.assertFalse(llm_config(restored).connection_blocked)
        with bind_role(self.role.id):
            self.assertEqual(conversation_language.current_language(), "ko-en")
        self.assertFalse(self.sent)
