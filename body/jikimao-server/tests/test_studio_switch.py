"""Quick role switching through the local desktop API, with no devices or real credentials."""
import asyncio
from contextlib import ExitStack
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from pydantic import BaseModel

from jikimao_server import backend_api, jikimao_api as api, owner_identity, skin_library as skins
from jikimao_server.config_manager.stateless_llm import OpenAICompatibleConfig
from jikimao_server.desktop_session import DesktopSession
from jikimao_server.memory_scope import current_role, DEFAULT_ROLE
from jikimao_server.role_connections import llm_config
from jikimao_server.role_studio import Profile, RoleStudio

PATH = "/api/jkm/studio/switch"
BODY = {"role_id": "reader", "active_role_id": DEFAULT_ROLE}
TOKEN = {"X-Jikimao-Desktop": "test-session"}


class Template(BaseModel):
    character_config: object


class Cache:
    history_uid = "owner-history"

    def init_tts(self, config, force):
        self.tts_engine = current_role()

    async def init_agent(self, config, prompt, force):
        self.system_prompt = prompt
        self.agent_engine = current_role()


class QuickSwitch(IsolatedAsyncioTestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        use = stack.enter_context
        self.root = Path(use(TemporaryDirectory())).resolve()
        use(patch.dict(os.environ, JIKIMAO_DEV_PREVIEW="1", JIKIMAO_PORTABLE="1",
                       JIKIMAO_MEMORY_DIR=str(self.root / "memory")))
        use(patch.multiple(skins, SERVER=self.root, MANIFEST=self.root / "model_dict.json",
                           CHOICE=self.root / "skin.local.json"))
        use(patch.multiple(api, BACKEND_ROOT=self.root, MODEL_DICT_PATH=skins.MANIFEST))
        use(patch.object(owner_identity, "_role_addresses", {}))
        use(patch.object(backend_api, "_configured", backend_api._Configured()))
        use(patch("jikimao_server.background_settings.load_preferences"))
        skins.save([skins.orbit_model()])
        connection = OpenAICompatibleConfig(base_url="https://example.invalid/v1", model="owner",
                                            llm_api_key="owner-only")
        template = Template(character_config=NS(
            conf_uid=DEFAULT_ROLE, character_name="jikimao", avatar="", persona_prompt="owner-only",
            live2d_model_name=skins.ORBIT_NAME, tts_config="fixture",
            agent_config=NS(llm_configs=NS(openai_compatible_llm=connection))))
        self.cache = Cache()
        self.studio = self.cache.studio = RoleStudio(template, "shared rules")
        self.reader = Profile(id="reader", name="书友", persona="reader-only", address_as="Captain",
                              models=["temporarily-removed", skins.ORBIT_NAME], selected=skins.ORBIT_NAME)
        self.studio.persist(self.reader, DEFAULT_ROLE)
        self.cache.character_config = self.studio.startup().character_config
        self.before = self.studio.path.read_bytes()
        app = FastAPI()
        app.include_router(api.init_jikimao_api_routes(self.cache))
        app.add_middleware(DesktopSession, secret="test-session", portable=True)
        self.http = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
        self.addAsyncCleanup(self.http.aclose)

    async def post(self, **changes):
        return await self.http.post(PATH, json={**BODY, **changes}, headers=TOKEN)

    async def test_switch_uses_only_saved_profile_and_keeps_unavailable_outfit_bindings(self):
        self.assertNotIn(DEFAULT_ROLE, self.studio.profiles)
        result = await self.post()
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json(), {"active": "reader"})
        self.assertEqual(result.headers["cache-control"], "no-store")
        self.assertEqual(self.cache.character_config.conf_uid, "reader")
        self.assertEqual(backend_api.active_role_id(), "reader")
        self.assertIsNone(self.cache.history_uid)
        self.assertEqual((self.cache.tts_engine, self.cache.agent_engine), ("reader", "reader"))
        self.assertIn("reader-only", self.cache.system_prompt)
        self.assertNotIn("owner-only", self.cache.system_prompt)
        self.assertEqual(llm_config(self.cache.character_config).connection_blocked, "key")
        self.assertFalse(llm_config(self.cache.character_config).llm_api_key)
        self.assertEqual(skins.read(self.studio.path)["profiles"], [self.reader.model_dump()])
        result = await self.post(role_id=DEFAULT_ROLE, active_role_id="reader")
        self.assertEqual(result.json(), {"active": DEFAULT_ROLE})
        self.assertEqual(llm_config(self.cache.character_config).llm_api_key, "owner-only")
        self.assertEqual(self.studio.profiles["reader"], self.reader)

    async def test_only_desktop_session_can_switch(self):
        for headers in ({}, {"X-Jikimao-Desktop": "wrong"}):
            self.assertEqual((await self.http.post(PATH, json=BODY, headers=headers)).status_code, 403)
        with patch.object(self.cache, "studio", None):
            self.assertEqual((await self.post()).status_code, 403)
        self.assertEqual(self.studio.path.read_bytes(), self.before)

    async def test_destination_keeps_its_own_session_key_and_invalidates_stale_settings(self):
        cfg = OpenAICompatibleConfig(base_url="https://reader.invalid/v1", model="reader",
                                     llm_api_key="reader-key")
        connections = self.studio.connections
        connections.remember("reader", cfg, background=False, remember_key=False)
        earlier = connections.revision(DEFAULT_ROLE)
        before = connections.path.read_bytes()
        result = await self.post()
        self.assertEqual(result.json(), {"active": "reader"})
        self.assertEqual(llm_config(self.cache.character_config).llm_api_key, "reader-key")
        self.assertNotIn("reader-key", result.text)
        result = await self.post(role_id=DEFAULT_ROLE, active_role_id="reader")
        self.assertEqual(result.json(), {"active": DEFAULT_ROLE})
        self.assertEqual(llm_config(self.cache.character_config).llm_api_key, "owner-only")
        self.assertNotEqual(connections.revision(DEFAULT_ROLE), earlier)
        self.assertEqual(connections.path.read_bytes(), before)

    async def test_strict_json_rejects_ambiguous_or_private_data_without_echo(self):
        for value in ([], {}, "reader", {**BODY, "role_id": "../invalid"}, {**BODY, "role_id": 1},
                      {**BODY, "active_role_id": False}, {**BODY, "persona": "reader-only"},
                      {**BODY, "api_key": "owner-only"}):
            result = await self.http.post(PATH, json=value, headers=TOKEN)
            self.assertEqual(result.status_code, 422)
            self.assertNotIn("-only", result.text)
        for raw in (b"not json", b'{"role_id":"a","role_id":"reader","active_role_id":"jikimao_001"}'):
            result = await self.http.post(PATH, content=raw, headers={**TOKEN, "Content-Type": "application/json"})
            self.assertEqual(result.status_code, 422)
        self.assertEqual((await self.http.post(PATH, data=BODY, headers=TOKEN)).status_code, 415)
        self.assertEqual(self.studio.path.read_bytes(), self.before)

    async def test_missing_stale_or_current_target_never_reinitializes_the_session(self):
        self.assertEqual((await self.post(role_id="unknown")).status_code, 404)
        self.assertEqual((await self.post(active_role_id="reader")).status_code, 409)
        self.assertEqual((await self.post(role_id=DEFAULT_ROLE)).json(), {"active": DEFAULT_ROLE})
        self.cache.character_config.conf_uid = "reader"
        self.assertEqual((await self.post()).status_code, 409)
        self.assertEqual(self.cache.history_uid, "owner-history")
        self.assertEqual(self.studio.path.read_bytes(), self.before)

    async def test_after_lock_wait_second_request_cannot_switch_a_different_desktop(self):
        started, resume = asyncio.Event(), asyncio.Event()
        initialize = Cache.init_agent

        async def slow(cache, *args, **kwargs):
            started.set()
            await resume.wait()
            await initialize(cache, *args, **kwargs)

        with patch.object(Cache, "init_agent", slow):
            first = asyncio.create_task(self.post())
            await asyncio.wait_for(started.wait(), timeout=5)
            second = asyncio.create_task(self.post(role_id=DEFAULT_ROLE))
            await asyncio.sleep(0)
            resume.set()
            self.assertEqual((await first).status_code, 200)
            self.assertEqual((await second).status_code, 409)
        self.assertEqual(self.studio.active, "reader")

    async def test_malformed_active_artwork_never_falls_back_to_another_bound_model(self):
        self.reader.selected = "temporarily-removed"
        self.studio.persist(self.reader, DEFAULT_ROLE)
        before = self.studio.path.read_bytes()
        item = {"name": self.reader.selected, "url": "/live2d-models/sample/avatar.model3.json",
                "emotionMap": {"joy": 0}, "imported": True}
        skins.save([skins.orbit_model(), item])
        self.assertEqual((await self.post()).status_code, 400)
        model = skins.manifest_path(self.root, item)
        model.parent.mkdir(parents=True)
        model.write_text(json.dumps({"Version": 3, "FileReferences": {"Moc": "art.moc3",
                                                                     "Textures": ["face.png"]}}))
        for moc, png in ((b"bad-header", b"\x89PNG\r\n\x1a\n"), (b"MOC3\x06" + bytes(64), b"bad-image")):
            (model.parent / "art.moc3").write_bytes(moc)
            (model.parent / "face.png").write_bytes(png)
            result = await self.post()
            self.assertEqual(result.status_code, 400)
            self.assertNotIn(str(self.root), result.text)
            self.assertEqual(self.studio.path.read_bytes(), before)
        (model.parent / "face.png").write_bytes(b"\x89PNG\r\n\x1a\n")
        doc = skins.read(model)
        doc["FileReferences"]["Expressions"] = [{"Name": "Smile", "File": "smile.exp3.json"}]
        model.write_text(json.dumps(doc))
        expression = model.parent / "smile.exp3.json"
        expression.write_text("broken")
        self.assertEqual((await self.post()).status_code, 400)
        self.assertEqual(self.studio.path.read_bytes(), before)
        expression.write_text("{}")
        self.assertEqual((await self.post()).status_code, 200)
        self.assertEqual(self.cache.live2d_model.live2d_model_name, self.reader.selected)

    async def test_ambiguous_artwork_is_rejected_before_activation(self):
        skins.save([skins.orbit_model(), skins.orbit_model()])
        self.assertEqual((await self.post()).status_code, 400)
        self.assertEqual(self.studio.path.read_bytes(), self.before)
        self.assertEqual(self.studio.active, DEFAULT_ROLE)

    async def test_staging_failure_keeps_old_identity_and_never_exposes_exception(self):
        with patch.object(Cache, "init_agent", side_effect=RuntimeError(f"owner-only {self.root}")):
            result = await self.post()
        self.assertEqual(result.status_code, 500)
        self.assertNotIn("owner-only", result.text)
        self.assertNotIn(str(self.root), result.text)
        self.assertEqual(self.studio.path.read_bytes(), self.before)
        self.assertEqual(self.studio.active, DEFAULT_ROLE)
        self.assertEqual(self.cache.character_config.conf_uid, DEFAULT_ROLE)
        self.assertEqual(self.cache.history_uid, "owner-history")
