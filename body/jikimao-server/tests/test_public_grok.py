"""Public starter role. Synthetic Live2D files and local, in-memory requests only."""
import json
import os
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from pydantic import BaseModel

from jikimao_server import backend_api, conversation_language as language, jikimao_api as api
from jikimao_server import owner_identity, skin_library as skins, tool_policy
from jikimao_server.config_manager.stateless_llm import OpenAICompatibleConfig
from jikimao_server.memory_scope import DEFAULT_ROLE, bind_role, current_role, history_dir, memory_dir
from jikimao_server.model_policy import XAI_API
from jikimao_server.role_connections import llm_config
from jikimao_server.role_studio import GROK_ID, GROK_MODEL, GROK_URL, Profile, RoleStudio, public_grok

ROOT = Path(__file__).resolve().parents[3]
DOC = "docs/characters/grok-chan.en.txt"
LOCAL = "http://127.0.0.1:11434/v1"
CATS = {"jikimao", "StarCat_Reactions"}


class Template(BaseModel):
    character_config: object


class Cache:
    history_uid = "private-history"
    asr_engine = "private-speech"

    def init_asr(self, config):
        self.asr_engine = config.asr_model

    def init_tts(self, _, force):
        self.tts_engine = current_role()

    async def init_agent(self, _, prompt, force):
        self.system_prompt = prompt
        self.agent_engine = current_role()


class PublicGrok(IsolatedAsyncioTestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        use = stack.enter_context
        root = self.root = Path(use(TemporaryDirectory())).resolve()
        use(patch.dict(os.environ, JIKIMAO_PORTABLE="1", JIKIMAO_DEV_PREVIEW="1", JIKIMAO_PROXY=XAI_API,
                       JIKIMAO_KEY="owner-only", JIKIMAO_MEMORY_DIR=str(root / "memory"),
                       JIKIMAO_HISTORY_DIR=str(root / "history"), JIKIMAO_SETTINGS_FILE=str(root / "prefs.json")))
        use(patch.multiple(skins, SERVER=root, MANIFEST=root / "model_dict.json", CHOICE=root / "skin.local.json"))
        use(patch.multiple(api, BACKEND_ROOT=root, MODEL_DICT_PATH=skins.MANIFEST))
        use(patch.multiple(tool_policy, _FILE=root / "permissions.local.json", _studio=None))
        use(patch.object(owner_identity, "_role_addresses", {}))
        use(patch.object(language, "_defaults", {}))
        use(patch.object(backend_api, "_configured", backend_api._Configured()))
        use(patch("jikimao_server.background_settings.load_preferences"))
        use(patch("jikimao_server.jikimao_memory.start_daily_summary"))
        doc = root / DOC
        doc.parent.mkdir(parents=True)
        doc.write_bytes((ROOT / DOC).read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
        models = skins.read(ROOT / "tools/public_live2d.json")["models"]
        self.items = [item for item in models if item["name"] in CATS]
        self.grok, = (item for item in models if item["name"] == "GrokChan")
        self.assertEqual(self.grok["url"], "/live2d-models/GrokChan/GrokChan.model3.json")
        self.items.append(self.grok)
        for item in self.items:
            file = skins.manifest_path(root, item)
            file.parent.mkdir(parents=True)
            file.write_text(json.dumps({"Version": 3, "FileReferences": {
                "Moc": "test.moc3", "Textures": ["face.png"]}}), "utf-8")
            (file.parent / "test.moc3").write_bytes(b"MOC3\x06" + b"\0" * 66)
            (file.parent / "face.png").write_bytes(b"\x89PNG\r\n\x1a\n")
        skins.save(self.items)
        self.cache = Cache()
        owner = OpenAICompatibleConfig(base_url=XAI_API, model="grok-4.7", llm_api_key="owner-only",
                                       grok_voice=True, grok_dual=False, project_id="private-project")
        self.template = Template(character_config=NS(
            conf_uid=DEFAULT_ROLE, character_name="jikimao", human_name="private-owner",
            live2d_model_name="StarCat_Reactions", tts_config="private-voice", avatar="private-art",
            asr_config=NS(asr_model="azure_asr"), persona_prompt="private-prompt",
            agent_config=NS(llm_configs=NS(openai_compatible_llm=owner))))
        app = FastAPI()
        app.include_router(api.init_jikimao_api_routes(self.cache))
        self.client = AsyncClient(transport=ASGITransport(app=app), base_url="http://fixture/api/jkm/")
        self.addAsyncCleanup(self.client.aclose)

    def start(self, install_language=None):
        studio = self.cache.studio = RoleStudio(self.template, "shared rules", starter=public_grok(self.root),
                                               install_language=install_language)
        self.cache.character_config = studio.startup().character_config
        studio.connections.activate(self.cache.character_config)
        return studio

    async def test_installer_translates_each_starter_without_changing_the_spoken_language(self):
        for locale, cat, grok in (
            ("zh", "default", "en-zh"), ("en", "ja-en", "en"),
            ("ja", "ja", "en-ja"), ("ko", "ja-ko", "en-ko"),
        ):
            with self.subTest(install_language=locale):
                studio = self.start(locale)
                self.assertEqual(studio.active, DEFAULT_ROLE)
                response = await self.client.get("conversation-language")
                self.assertEqual(response.raise_for_status().json(), {
                    "role_id": DEFAULT_ROLE, "language": cat, "default_language": cat,
                })
                for uid, expected in ((DEFAULT_ROLE, cat), ("new_role", cat), (GROK_ID, grok)):
                    with bind_role(uid):
                        self.assertEqual(language.current_language(), expected)
                        self.assertFalse((memory_dir() / "conversation_language.local.json").exists())
                for target, previous, expected in ((GROK_ID, DEFAULT_ROLE, grok), (DEFAULT_ROLE, GROK_ID, cat)):
                    (await self.client.post("studio/switch", json={
                        "role_id": target, "active_role_id": previous,
                    })).raise_for_status()
                    self.assertEqual((await self.client.get("conversation-language")).json(), {
                        "role_id": target, "language": expected, "default_language": expected,
                    })

    async def test_saved_reply_has_priority_across_restart_and_reset_is_scoped(self):
        self.start("en")
        for uid, choice, preset in ((DEFAULT_ROLE, "ko-ja", "ja-en"), (GROK_ID, "zh-ko", "en")):
            if uid == GROK_ID:
                (await self.client.post("studio/switch", json={
                    "role_id": GROK_ID, "active_role_id": DEFAULT_ROLE,
                })).raise_for_status()
            body = {"role_id": uid, "language": choice}
            want = {**body, "default_language": preset}
            self.assertEqual((await self.client.post("conversation-language", json=body)).raise_for_status().json(), want)
            self.start("en")
            self.assertEqual((await self.client.get("conversation-language")).json(), want)
        reset = await self.client.post("conversation-language", json={"role_id": GROK_ID, "language": "en"})
        self.assertEqual(reset.raise_for_status().json()["language"], "en")
        with bind_role(DEFAULT_ROLE):
            self.assertEqual(language.current_language(), "ko-ja")

    async def test_new_install_two_roles_independent_language_credentials_and_grants(self):
        studio = self.start()
        self.assertEqual(studio.active, DEFAULT_ROLE)
        self.assertFalse(studio.path.exists())
        self.assertFalse(studio.connections.path.exists())
        self.assertEqual({item["name"] for item in studio.wardrobe(self.items)}, CATS)
        catalog = studio.catalog(self.items)
        self.assertEqual(list(catalog), [DEFAULT_ROLE, "grokchan"])
        self.assertEqual(set(catalog[DEFAULT_ROLE].models), CATS)
        self.assertEqual(catalog[GROK_ID].models, ["GrokChan"])
        self.assertEqual(catalog[GROK_ID].persona, (ROOT / DOC).read_text("utf-8").strip())
        permissions = tool_policy.Permissions(windows=True, keyboard=True, vision=True)
        tool_policy._FILE.write_text(permissions.model_dump_json(), "utf-8")
        tool_policy.initialize_permissions(studio)
        info = (await self.client.get("llm-config")).raise_for_status().json()
        self.assertIn({"id": "grokchan", "name": "Grok 酱", "model": "grok-4.7",
                       "grok_dual": True, "needs_setup": True}, info["connection_roles"])
        switch = await self.client.post("studio/switch", json={"role_id": GROK_ID, "active_role_id": DEFAULT_ROLE})
        self.assertEqual(switch.raise_for_status().json(), {"active": GROK_ID})
        self.assertIsNone(self.cache.history_uid)
        self.assertEqual([item["name"] for item in studio.wardrobe(self.items)], [GROK_MODEL])
        self.assertEqual(tool_policy.permissions(), tool_policy.Permissions())
        self.assertFalse(backend_api.foreground_ready())
        self.assertFalse(backend_api.background_destination())
        char = self.cache.character_config
        self.assertNotIn("private-", char.model_dump_json())
        self.assertNotIn("owner-only", char.model_dump_json())
        self.assertIn("Grok-chan", char.persona_prompt)
        self.assertEqual(char.asr_config.asr_model, "sherpa_onnx_asr")
        self.assertEqual(self.cache.asr_engine, "sherpa_onnx_asr")
        cfg = llm_config(char)
        self.assertEqual((cfg.base_url, cfg.model, cfg.connection_blocked, cfg.llm_api_key),
                         (XAI_API, "grok-4.7", "key", ""))
        self.assertTrue(cfg.grok_dual and cfg.role_scoped)
        self.assertFalse(cfg.grok_voice)
        info = (await self.client.get("llm-config")).raise_for_status().json()
        self.assertEqual((info["needs_key"], info["key_storage"], info["grok_voice"]), (True, "none", False))
        self.assertEqual((await self.client.get("conversation-language")).json()["language"], "en-zh")
        with bind_role(GROK_ID):
            self.assertEqual((memory_dir().name, history_dir().name), (GROK_ID, GROK_ID))
            prompt = language.reply_prompt(char.persona_prompt, language.current_language())
            self.assertIn("【英】", prompt)
            self.assertNotIn("【日】", prompt)
            language.save_language(language.ConversationLanguage(language="ko-en"))
        with bind_role(DEFAULT_ROLE):
            self.assertEqual(language.current_language(), "default")
        self.assertEqual(self.start().active, GROK_ID)
        self.assertEqual((await self.client.get("conversation-language")).json()["language"], "ko-en")
        self.assertEqual(llm_config(self.cache.character_config).base_url, XAI_API)
        back = await self.client.post("studio/switch", json={"role_id": DEFAULT_ROLE, "active_role_id": GROK_ID})
        self.assertEqual(back.raise_for_status().json(), {"active": DEFAULT_ROLE})
        self.assertEqual(llm_config(self.cache.character_config).llm_api_key, "owner-only")
        self.assertEqual(self.cache.asr_engine, "azure_asr")

    async def test_missing_bundled_rig_after_activation_preserves_settings_and_opens_the_cat(self):
        studio = self.start()
        draft = Profile(name="other", persona="other", models=[GROK_MODEL], selected=GROK_MODEL)
        with self.assertRaises(ValueError):
            studio.validate(draft, self.items)
        await studio.activate(self.cache, studio.profiles[GROK_ID])
        saved = studio.path.read_bytes()
        (self.root / GROK_URL.lstrip("/")).unlink()
        restored = self.start()
        self.assertEqual(restored.active, DEFAULT_ROLE)
        self.assertEqual(self.cache.character_config.conf_uid, DEFAULT_ROLE)
        self.assertEqual(restored.path.read_bytes(), saved)
        self.assertEqual(restored.profiles[GROK_ID].selected, GROK_MODEL)

    async def test_inactive_connection_can_be_changed_before_first_switch_and_survives_restart(self):
        with patch.dict(os.environ, JIKIMAO_PORTABLE="0"):
            studio = self.start()
            form = (await self.client.get("llm-config", params={"role_id": GROK_ID})).raise_for_status().json()
            self.assertEqual((form["base_url"], form["model"], form["api_key_masked"]), (XAI_API, "grok-4.7", ""))
            self.assertTrue(form["needs_key"] and form["grok_dual"])
            guard = {key: form[key] for key in ("role_id", "active_role_id", "connection_revision")}
            missing = await self.client.post("llm-config", json={**guard, "base_url": XAI_API, "model": "grok-4.7"})
            self.assertEqual(missing.status_code, 400)
            self.assertFalse(studio.path.exists())
            applied = await self.client.post("llm-config", json={
                **guard, "base_url": LOCAL, "model": "my-local", "api_key": "", "local_model": True})
            self.assertEqual(applied.raise_for_status().json()["model"], "my-local")
            self.assertNotIn("owner-only", studio.connections.path.read_text("utf-8"))
            restored = self.start()
            self.assertEqual(restored.active, DEFAULT_ROLE)
            draft = restored.connections.detached(GROK_ID)
            self.assertEqual((draft.base_url, draft.model, draft.connection_blocked), (LOCAL, "my-local", ""))
            self.assertFalse(draft.grok_voice)
            self.assertEqual(llm_config(self.cache.character_config).llm_api_key, "owner-only")

    async def test_missing_or_unreviewed_assets_do_not_take_over_the_cat(self):
        for replacement in ([], [dict(self.grok, imported=True)], [dict(self.grok, url="/unknown")],
                            [self.grok, self.grok], [dict(self.grok, name="other")]):
            skins.save(self.items[:-1] + replacement)
            self.assertIsNone(public_grok(self.root))
        skins.save(self.items)
        doc = self.root / DOC
        original = doc.read_bytes()
        doc.write_text("Do not publish", "utf-8")
        self.assertIsNone(public_grok(self.root))
        self.assertEqual({m["name"] for m in self.start().wardrobe(self.items)}, CATS)
        doc.write_bytes(original)
        art = self.root / GROK_URL.lstrip("/")
        (art.parent / "face.png").unlink()
        self.assertIsNone(public_grok(self.root))
        art.unlink()
        self.assertEqual(list(self.start().catalog(self.items)), [DEFAULT_ROLE])
        self.assertEqual(self.cache.character_config.live2d_model_name, "StarCat_Reactions")

    async def test_keep_existing_ids_models_names_and_personal_configuration(self):
        previous = RoleStudio(self.template, "rules")
        for uid, name, model in ((GROK_ID, "Private", "jikimao"), ("GrokChan", "Legacy", "jikimao"),
                                 ("manual", "Manual", GROK_MODEL), ("custom", "Grok 酱", "jikimao")):
            with self.subTest(uid=uid):
                role = Profile(id=uid, name=name, persona="My own", models=[model], selected=model)
                previous.persist(role, uid)
                before = previous.path.read_bytes()
                restored = self.start()
                self.assertFalse(restored.builtin_roles)
                self.assertEqual(restored.active, uid)
                self.assertEqual(restored.profiles[uid].persona, "My own")
                self.assertEqual(restored.path.read_bytes(), before)
                self.assertEqual((await self.client.get("conversation-language")).json()["language"], "default")
                self.assertNotIn(GROK_ID, restored.connections.presets)
                previous.profiles.clear()

    async def test_never_adopt_orphaned_role_data(self):
        for path in (self.root / "memory/roles/grokchan", self.root / "history/grokchan"):
            path.mkdir(parents=True)
            self.assertFalse(self.start().profiles)
            path.rmdir()
        folder = self.root / "characters"
        folder.mkdir(exist_ok=True)
        for name, data in (("permissions.roles.local.json", {GROK_ID: {"keyboard": True}}),
                           ("connections.local.json", {GROK_ID: {"base_url": XAI_API, "model": "existing"}})):
            file = folder / name
            file.write_text(json.dumps(data), "utf-8")
            self.assertFalse(self.start().profiles)
            self.assertEqual(skins.read(file), data)
            file.unlink()
