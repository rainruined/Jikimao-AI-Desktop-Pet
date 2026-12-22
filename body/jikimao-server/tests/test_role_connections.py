"""Exercise desktop role changes, not just serialization of the preference file."""
import json
import os
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

import httpx
from fastapi import FastAPI
from pydantic import BaseModel

from jikimao_server import backend_api as routes, role_vault, skin_library as skins
from jikimao_server.agent.stateless_llm_factory import LLMFactory
from jikimao_server.agent.stateless_llm import openai_compatible_llm as llm
from jikimao_server.config_manager.stateless_llm import OpenAICompatibleConfig
from jikimao_server.jikimao_api import init_jikimao_api_routes
from jikimao_server.memory_scope import bind_role, DEFAULT_ROLE
from jikimao_server.model_policy import DEFAULT_PROXY, GEMINI_API, GEMINI_FLASH, XAI_API
from jikimao_server.role_connections import llm_config
from jikimao_server.role_studio import RoleStudio, Profile

OTHER = "role_new"
LOCAL = "http://127.0.0.1:11434/v1"


class Agent(BaseModel):
    llm_configs: object


class Character(BaseModel):
    conf_uid: str = DEFAULT_ROLE
    character_name: str = "jikimao"
    conf_name: str = "jikimao"
    avatar: str = ""
    persona_prompt: str = "first"
    tts_config: str = ""
    live2d_model_name: str = skins.ORBIT_NAME
    agent_config: Agent


class Template(BaseModel):
    character_config: Character


class Cache:
    def init_tts(self, _, force):
        self.tts_engine = None

    async def init_agent(self, agent, prompt, force):
        self.system_prompt = prompt
        cfg = agent.llm_configs.openai_compatible_llm
        model = LLMFactory.create_llm("openai_compatible_llm", **cfg.model_dump())
        self.clean(model.close)
        self.agent_engine = NS(_llm=model)


class RoleConnectionsTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        use = stack.enter_context
        self.root = Path(use(tempfile.TemporaryDirectory())).resolve()
        use(patch.multiple(skins, SERVER=self.root, MANIFEST=self.root / "model_dict.json",
                           CHOICE=self.root / "skin.local.json"))
        use(patch.dict(os.environ, JIKIMAO_PROVIDER="gemini", JIKIMAO_PORTABLE="0",
                       JIKIMAO_MEMORY_DIR=str(self.root / "memory"),
                       JIKIMAO_SETTINGS_FILE=str(self.root / "settings.json"),
                       JIKIMAO_BUDGET_DB=str(self.root / "counts.db"),
                       JIKIMAO_PROXY=DEFAULT_PROXY, JIKIMAO_KEY="unrelated-proxy-key"))
        use(patch.object(routes, "_configured", routes._Configured()))
        use(patch("jikimao_server.jikimao_memory.start_daily_summary"))
        use(patch.object(llm, "DefaultAsyncHttpxClient", side_effect=lambda **kw:
                         httpx.AsyncClient(transport=httpx.MockTransport(self.respond))))
        self.sent = []
        skins.save([skins.orbit_model()])
        source = OpenAICompatibleConfig(base_url=GEMINI_API, model=GEMINI_FLASH, llm_api_key="owner-only")
        self.template = Template(character_config=Character(
            agent_config=Agent(llm_configs=NS(openai_compatible_llm=source))))
        self.studio = RoleStudio(self.template, "")
        self.other = Profile(id=OTHER, name="Other", models=[skins.ORBIT_NAME],
                             selected=skins.ORBIT_NAME, persona="second")
        self.cache = Cache()
        self.cache.clean = self.addAsyncCleanup
        self.cache.character_config = self.studio.startup().character_config
        self.cache.studio = self.studio
        app = FastAPI()
        app.include_router(init_jikimao_api_routes(self.cache))
        self.http = httpx.AsyncClient(base_url="http://test/api/jkm/", transport=httpx.ASGITransport(app=app))
        self.addAsyncCleanup(self.http.aclose)
        await self.switch(self.other)

    def respond(self, request):
        payload = json.loads(request.content)
        self.sent.append((str(request.url), request.headers.get("authorization"), payload))
        chunk = {"id": "fixture", "object": "chat.completion.chunk", "model": payload["model"], "created": 1,
                 "choices": [{"index": 0, "delta": {"content": "ok"}, "finish_reason": "stop"}]}
        return httpx.Response(200, headers={"Content-Type": "text/event-stream"},
                              content="data: " + json.dumps(chunk) + "\n\ndata: [DONE]\n\n")

    async def switch(self, role=None):
        role = role or self.studio.catalog([skins.orbit_model()])[DEFAULT_ROLE]
        await self.studio.activate(self.cache, role)
        return llm_config(self.cache.character_config)

    async def save(self, **changes):
        body = dict(role_id=self.studio.active, base_url=XAI_API, model="grok-4.7", api_key="other-only")
        return await self.http.post("llm-config", json={**body, **changes})

    async def chat(self):
        return [s async for s in self.cache.agent_engine._llm.chat_completion([{"role": "user", "content": "Hi"}])]

    async def form(self, role):
        response = (await self.http.get("llm-config", params={"role_id": role})).raise_for_status()
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        info = response.json()
        self.assertEqual((info["role_id"], info["active_role_id"]), (role, self.studio.active))
        return info

    async def pending(self, role=None):
        info = await self.form(role or self.studio.active)
        return {entry["id"]: entry["needs_setup"] for entry in info["connection_roles"]}

    @staticmethod
    def guard(info):
        return {key: info[key] for key in ("role_id", "active_role_id", "connection_revision")}

    async def test_inactive_owner_edit_preserves_live_session_and_uses_only_original_key(self):
        current = (await self.save(use_for_background=True)).raise_for_status().json()
        self.assertEqual(current["key_storage"], "session")
        owner = await self.form(DEFAULT_ROLE)
        self.assertEqual(owner["key_storage"], "installed")
        client = self.cache.agent_engine._llm.client
        live = routes._configured
        with (patch.object(llm, "new_client", side_effect=AssertionError("created live client")),
              patch("jikimao_server.jikimao_memory.start_daily_summary") as start):
            result = await self.save(**self.guard(owner), base_url=GEMINI_API, api_key="",
                                     model="gemini-helium", use_for_background=True)
            result.raise_for_status()
            start.assert_not_called()
        changed = result.json()
        self.assertEqual((changed["role_id"], changed["active_role_id"]), (DEFAULT_ROLE, OTHER))
        self.assertEqual(changed["key_storage"], "installed")
        self.assertNotEqual(changed["connection_revision"], owner["connection_revision"])
        self.assertEqual(self.guard(await self.form(OTHER)), self.guard(current))
        self.assertIs(self.cache.agent_engine._llm.client, client)
        self.assertIs(routes._configured, live)
        self.assertEqual(self.studio.active, OTHER)
        self.assertEqual(self.studio.connections.detached(DEFAULT_ROLE).llm_api_key, "owner-only")
        self.assertNotIn("owner-only", result.text)
        self.assertNotIn("other-only", result.text)
        self.assertFalse(self.sent)
        self.assertEqual(await self.chat(), ["ok"])
        self.assertEqual(self.sent.pop()[1], "Bearer other-only")
        restored = await self.switch()
        self.assertEqual((restored.model, restored.llm_api_key), ("gemini-helium", "owner-only"))

    async def test_never_activated_role_has_no_key_and_session_secret_does_not_survive_restart(self):
        third = self.other.model_copy(update={"id": "third", "name": "Third"})
        self.studio.persist(third, OTHER)
        initial = await self.form("third")
        self.assertEqual((initial["role_name"], initial["key_storage"]), ("Third", "none"))
        self.assertTrue(initial["needs_key"])
        self.assertFalse(initial["use_for_background"])
        missing = await self.save(**self.guard(initial), base_url=GEMINI_API, model=GEMINI_FLASH, api_key="")
        self.assertEqual(missing.status_code, 400)
        self.assertFalse(self.studio.connections.path.exists())
        applied = await self.save(**self.guard(initial), api_key="third-only", use_for_background=True)
        self.assertEqual(applied.raise_for_status().json()["key_storage"], "session")
        self.assertFalse(routes.foreground_ready())
        self.assertFalse(routes.background_destination())
        self.assertTrue((await self.form(OTHER))["needs_key"])
        self.assertEqual((await self.switch(third)).llm_api_key, "third-only")
        self.assertEqual((await self.form("third"))["key_storage"], "session")
        fresh = self.restarted()
        self.assertEqual((fresh.base_url, fresh.model), (XAI_API, "grok-4.7"))
        self.assertEqual((fresh.llm_api_key, fresh.connection_blocked), ("", "key"))
        self.assertNotIn("third-only", self.studio.connections.path.read_text())

    async def test_stale_or_incomplete_forms_cannot_write_another_role(self):
        info = await self.form(DEFAULT_ROLE)
        expected = self.guard(info)
        for payload in ({key: value for key, value in expected.items() if key != omit}
                        for omit in ("connection_revision", "active_role_id")):
            self.assertEqual((await self.save(**payload)).status_code, 409)
        async with self.studio.lock:
            self.assertEqual((await self.http.get("llm-config")).status_code, 409)
        self.assertEqual((await self.http.get("llm-config?role_id=unknown")).status_code, 409)
        self.assertFalse(self.studio.connections.path.exists())
        observer = await self.form(OTHER)
        fresh = (await self.save(**self.guard(observer))).raise_for_status().json()
        first = self.studio.connections.path.read_bytes()
        self.assertEqual((await self.save(**self.guard(observer), model="stale")).status_code, 409)
        self.assertEqual((await self.form(DEFAULT_ROLE))["connection_revision"], expected["connection_revision"])
        await self.switch()
        await self.switch(self.other)
        for old in (self.guard(fresh), expected):
            self.assertEqual((await self.save(**old, model="stale")).status_code, 409)
        self.assertEqual(self.studio.connections.path.read_bytes(), first)
        self.assertEqual((await self.form(OTHER))["model"], "grok-4.7")

    async def test_inactive_local_listing_uses_its_own_endpoint_and_rejects_stale_reply(self):
        await self.switch()
        initial = self.guard(await self.form(OTHER))
        result = (await self.save(**initial, local_model=True, base_url=LOCAL, api_key="loopback-only",
                                  model="test", use_for_background=True)).raise_for_status().json()
        self.assertTrue(result["local_model"] and result["use_for_background"])
        self.assertFalse(routes.local_model_active())
        body = {**self.guard(result), "base_url": LOCAL}
        with patch("jikimao_server.local_endpoint.discover_models", return_value=["test"]) as discover:
            stale = await self.http.post("local-models", json={**initial, "base_url": LOCAL})
            self.assertEqual(stale.status_code, 409)
            discover.assert_not_called()
            models = await self.http.post("local-models", json=body)
            self.assertEqual(models.raise_for_status().json()["models"], ["test"])
            discover.assert_awaited_once_with(LOCAL, "loopback-only")
            alternate = LOCAL.replace("11434", "11435")
            await self.http.post("local-models", json={**body, "base_url": alternate})
            discover.assert_awaited_with(alternate, "")

        async def change(url, key):
            (await self.save(**self.guard(result), model="new", api_key="other-only")).raise_for_status()
            return ["stale-result"]

        with patch("jikimao_server.local_endpoint.discover_models", change):
            stale = await self.http.post("local-models", json=body)
            self.assertEqual(stale.status_code, 409)
            self.assertNotIn("stale-result", stale.text)
        self.assertEqual((await self.form(DEFAULT_ROLE))["key_storage"], "installed")
        self.assertFalse(self.sent)

    @unittest.skipUnless(role_vault.available(), "Windows DPAPI")
    async def test_inactive_protected_key_survives_blank_edit_and_restart_without_crossing_roles(self):
        await self.switch()
        form = self.guard(await self.form(OTHER))
        protected = (await self.save(**form, remember_key=True, api_key="role-secret")).raise_for_status().json()
        self.assertEqual(protected["key_storage"], "protected")
        # Older clients omit the remember flag during model-only edits.
        edited = await self.save(**self.guard(protected), api_key="", model="grok-4.7-latest")
        self.assertEqual(edited.raise_for_status().json()["key_storage"], "protected")
        self.assertNotIn("role-secret", self.studio.connections.path.read_text())
        reopened = RoleStudio(self.template, "")
        self.assertEqual(reopened.active, DEFAULT_ROLE)
        detached = reopened.connections.detached(OTHER)
        self.assertEqual((detached.llm_api_key, detached.model), ("role-secret", "grok-4.7-latest"))
        self.assertEqual(llm_config(reopened.startup().character_config).llm_api_key, "owner-only")
        with patch.object(role_vault, "unseal", side_effect=ValueError):
            blocked = reopened.connections.detached(OTHER)
        self.assertEqual((blocked.llm_api_key, blocked.connection_blocked), ("", "key"))
        self.assertEqual((await self.save(role_id=OTHER, active_role_id=DEFAULT_ROLE,
                                         connection_revision=reopened.connections.revision(OTHER))).status_code, 409)

    async def test_multiple_instances_merge_disjoint_roles_and_refuse_overwrite(self):
        other_instance = RoleStudio(self.template, "").connections
        info = self.guard(await self.form(OTHER))
        cfg = other_instance.detached(OTHER)
        cfg.base_url, cfg.model, cfg.llm_api_key = XAI_API, "fresh-model", "other-instance"
        other_instance.remember(OTHER, cfg, background=False, remember_key=False)
        conflict = await self.save(**info, model="stale-model")
        self.assertEqual(conflict.status_code, 409)
        owner = self.guard(await self.form(DEFAULT_ROLE))
        (await self.save(**owner, base_url=GEMINI_API, model=GEMINI_FLASH, api_key="")).raise_for_status()
        disk = json.loads(self.studio.connections.path.read_bytes())
        self.assertEqual(disk[OTHER]["model"], "fresh-model")
        self.assertTrue(disk[DEFAULT_ROLE]["installed_key"])
        self.assertNotIn("other-instance", json.dumps(disk))

    async def test_switcher_lists_public_connection_fields_without_opening_inactive_credentials(self):
        third = self.other.model_copy(update={"id": "third", "name": "Third", "persona": "private persona"})
        self.studio.persist(third, OTHER)
        changed = (await self.save(model="grok-4.7-latest")).raise_for_status().json()
        models = {item["id"]: item["model"] for item in changed["connection_roles"]}
        self.assertEqual(models, {DEFAULT_ROLE: GEMINI_FLASH, OTHER: "grok-4.7-latest", "third": ""})
        await self.switch()
        with (patch.object(self.studio.connections, "detached", side_effect=AssertionError("opened inactive config")),
              patch.object(role_vault, "unseal", side_effect=AssertionError("opened inactive credentials"))):
            listed = (await self.http.get("llm-config")).raise_for_status().json()
        self.assertEqual(listed["connection_roles"], changed["connection_roles"])
        self.assertTrue(all(set(item) == {"id", "name", "model", "grok_dual", "needs_setup"}
                            for item in listed["connection_roles"]))
        self.assertEqual(await self.pending(), {DEFAULT_ROLE: False, OTHER: False, "third": True})
        self.assertEqual({item["id"] for item in listed["connection_roles"] if item["grok_dual"]}, {OTHER})
        for hidden in ("other-only", "owner-only", "private persona", XAI_API):
            self.assertNotIn(hidden, json.dumps(listed))
        with patch.object(self.studio, "profiles", {}):
            self.assertEqual([entry["id"] for entry in (await self.form(DEFAULT_ROLE))["connection_roles"]],
                             [DEFAULT_ROLE])

    async def test_switcher_distinguishes_missing_keys_from_configured_models_on_restart(self):
        # Two roles, identical service and model, only one has an installed key.
        (await self.save(base_url=GEMINI_API, model=GEMINI_FLASH)).raise_for_status()
        await self.switch()
        (await self.save(base_url=GEMINI_API, model=GEMINI_FLASH, api_key="")).raise_for_status()
        self.assertEqual(await self.pending(), {DEFAULT_ROLE: False, OTHER: False})
        self.studio = self.cache.studio = RoleStudio(self.template, "")
        expected = {DEFAULT_ROLE: False, OTHER: True}
        live = routes._configured
        self.assertEqual(await self.pending(), expected)
        self.assertEqual(await self.pending(OTHER), expected)
        self.assertIs(routes._configured, live)
        self.assertEqual(self.studio.connections.sessions, {})
        await self.switch(self.other)
        self.assertEqual(await self.pending(), expected)
        self.assertFalse(self.sent)

    async def test_switcher_first_run_and_legacy_single_connection(self):
        llm_config(self.template.character_config).llm_api_key = ""
        with patch.dict(os.environ, JIKIMAO_PORTABLE="1", JIKIMAO_PROXY=GEMINI_API):
            self.studio = self.cache.studio = RoleStudio(self.template, "")
            await self.switch()
            self.assertEqual(await self.pending(), {DEFAULT_ROLE: True, OTHER: True})
            await self.switch(self.other)
            self.assertEqual(await self.pending(), {DEFAULT_ROLE: True, OTHER: True})
        with patch.object(self.cache, "studio", None):
            legacy = (await self.http.get("llm-config")).raise_for_status().json()
            self.assertNotIn("connection_roles", legacy)
            self.assertNotIn("needs_setup", legacy)

    async def test_switcher_does_not_unlock_inactive_roles_and_remembers_a_failed_unlock(self):
        with (patch.object(role_vault, "available", return_value=True),
              patch.object(role_vault, "seal", return_value="protected-fixture"),
              patch.object(role_vault, "unseal", side_effect=ValueError) as unlock):
            (await self.save(remember_key=True)).raise_for_status()
            await self.switch()
            self.studio = self.cache.studio = RoleStudio(self.template, "")
            self.assertFalse((await self.pending())[OTHER])
            unlock.assert_not_called()
            self.assertTrue((await self.pending(OTHER))[OTHER])
            self.assertTrue((await self.pending())[OTHER])
            unlock.assert_called_once()
            self.assertFalse(self.sent)

    async def test_missing_art_manifest_preserves_the_selected_connection_on_restart(self):
        (await self.save(use_for_background=True)).raise_for_status()
        with patch.object(skins, "MANIFEST", self.root / "absent.json"):
            character = RoleStudio(self.template, "").startup().character_config
        self.assertEqual(character.conf_uid, OTHER)
        self.assertEqual(character.live2d_model_name, skins.ORBIT_NAME)
        cfg = llm_config(character)
        self.assertEqual((cfg.base_url, cfg.model), (XAI_API, "grok-4.7"))
        self.assertEqual((cfg.llm_api_key, cfg.connection_blocked), ("", "key"))

    async def test_new_role_is_immediately_listed_and_independent_before_activation(self):
        active = await self.form(OTHER)
        self.assertEqual(active["model"], "")
        self.assertFalse(active["grok_dual"])
        self.assertFalse(active["grok_voice"])
        self.assertEqual(next(row["model"] for row in active["connection_roles"] if row["id"] == OTHER), "")
        (await self.save(grok_voice=True)).raise_for_status()
        current = self.cache.agent_engine._llm
        self.assertTrue(current.grok_dual)
        self.assertTrue(current.grok_voice)
        profile = self.other.model_copy(update={"id": "", "name": "Third"})
        with patch("jikimao_server.jikimao_api._load_model_dict", return_value=[skins.orbit_model()]):
            created = await self.http.post("studio/save", json={"activate": False, "profile": profile.model_dump()})
        uid = created.raise_for_status().json()["id"]
        listed = (await self.form(OTHER))["connection_roles"]
        self.assertIn({"id": uid, "name": "Third", "model": "", "grok_dual": False, "needs_setup": True}, listed)
        draft = await self.form(uid)
        self.assertEqual((draft["model"], draft["api_key_masked"], draft["key_storage"]), ("", "", "none"))
        self.assertFalse(draft["grok_dual"])
        self.assertFalse(draft["grok_voice"])
        self.assertEqual((await self.save(**self.guard(draft), api_key="")).status_code, 400)
        result = await self.save(**self.guard(draft), api_key="third-only", grok_dual=False)
        saved = result.raise_for_status().json()
        self.assertIn({"id": uid, "name": "Third", "model": "grok-4.7", "grok_dual": False, "needs_setup": False},
                      saved["connection_roles"])
        self.assertTrue((await self.form(OTHER))["grok_dual"])
        self.assertIs(self.cache.agent_engine._llm, current)
        self.assertTrue(current.grok_dual)
        self.assertEqual((await self.switch(self.studio.profiles[uid])).llm_api_key, "third-only")
        self.assertFalse(self.cache.agent_engine._llm.grok_dual)
        self.assertFalse(self.cache.agent_engine._llm.grok_voice)
        self.assertEqual((await self.switch(self.other)).llm_api_key, "other-only")
        self.assertTrue(self.cache.agent_engine._llm.grok_dual)
        self.assertTrue(self.cache.agent_engine._llm.grok_voice)
        self.assertFalse(self.sent)

    async def test_grok_voice_requires_explicit_consent_and_survives_same_service_edits(self):
        initial = (await self.save()).raise_for_status().json()
        self.assertTrue(initial["grok_dual"])
        self.assertFalse(initial["grok_voice"])
        self.assertFalse(self.cache.agent_engine._llm.grok_voice)
        self.assertFalse(self.restarted().grok_voice)
        for bad in (1, "true", "false", None):
            self.assertEqual((await self.save(grok_voice=bad)).status_code, 422)
        self.assertFalse(self.restarted().grok_voice)
        enabled = await self.save(**self.guard(initial), grok_voice=True, grok_dual=False)
        self.assertTrue(enabled.raise_for_status().json()["grok_voice"])
        self.assertTrue(self.cache.agent_engine._llm.grok_voice)
        self.assertFalse(self.cache.agent_engine._llm.grok_dual)
        self.assertTrue(self.restarted().grok_voice)
        self.assertTrue(json.loads(self.studio.connections.path.read_bytes())[OTHER]["grok_voice"])
        legacy = await self.save(base_url=XAI_API + "/", model="grok-4", api_key="")
        self.assertTrue(legacy.raise_for_status().json()["grok_voice"])
        self.assertTrue((await self.form(OTHER))["grok_voice"])
        self.assertTrue(self.restarted().grok_voice)
        with patch("jikimao_server.role_connections.atomic_write", side_effect=OSError):
            self.assertEqual((await self.save(grok_voice=False)).status_code, 400)
        self.assertTrue(self.cache.agent_engine._llm.grok_voice)
        self.assertTrue(self.restarted().grok_voice)
        disabled = await self.save(grok_voice=False)
        self.assertFalse(disabled.raise_for_status().json()["grok_voice"])
        self.assertFalse(self.cache.agent_engine._llm.grok_voice)
        self.assertFalse(self.restarted().grok_voice)
        stale = await self.save(**self.guard(initial), grok_voice=True)
        self.assertEqual(stale.status_code, 409)
        self.assertFalse((await self.form(OTHER))["grok_voice"])
        self.assertFalse(self.sent)

    async def test_grok_voice_does_not_follow_a_role_to_other_services_or_back(self):
        for index, dest in enumerate((
            {"base_url": GEMINI_API},
            {"base_url": "https://api.x.ai.example.invalid/v1", "grok_voice": True},
            {"base_url": XAI_API + "/shadow", "grok_voice": True},
            {"base_url": LOCAL, "local_model": True, "grok_voice": True},
            {"base_url": DEFAULT_PROXY, "cliproxy_acknowledged": True, "grok_voice": True},
        )):
            with self.subTest(dest=dest):
                (await self.save(grok_voice=True)).raise_for_status()
                self.assertTrue(self.cache.agent_engine._llm.grok_voice)
                moved = await self.save(**dest, api_key=f"elsewhere-{index}")
                self.assertFalse(moved.raise_for_status().json()["grok_voice"])
                self.assertFalse(self.cache.agent_engine._llm.grok_voice)
                self.assertFalse(self.restarted().grok_voice)
                self.assertNotIn("grok_voice", json.loads(self.studio.connections.path.read_bytes())[OTHER])
                returned = await self.save()
                self.assertFalse(returned.raise_for_status().json()["grok_voice"])
                self.assertFalse(self.cache.agent_engine._llm.grok_voice)
        self.assertFalse(self.sent)

    async def test_grok_voice_inactive_approval_is_local_to_the_target_role(self):
        (await self.save()).raise_for_status()
        owner = await self.form(DEFAULT_ROLE)
        self.assertFalse(owner["grok_voice"])
        approved = await self.save(**self.guard(owner), api_key="owner-xai", grok_voice=True)
        self.assertTrue(approved.raise_for_status().json()["grok_voice"])
        self.assertTrue((await self.form(DEFAULT_ROLE))["grok_voice"])
        self.assertFalse((await self.form(OTHER))["grok_voice"])
        self.assertFalse(self.cache.agent_engine._llm.grok_voice)
        await self.switch()
        self.assertTrue(self.cache.agent_engine._llm.grok_voice)
        self.assertTrue(self.restarted().grok_voice)
        await self.switch(self.other)
        self.assertFalse(self.cache.agent_engine._llm.grok_voice)
        self.assertFalse(self.restarted().grok_voice)
        self.assertFalse(self.sent)

    async def test_grok_dual_default_toggle_alias_legacy_forms_and_restart(self):
        enabled = (await self.save()).raise_for_status().json()
        self.assertTrue(enabled["grok_dual"])
        self.assertTrue(self.restarted().grok_dual)
        self.assertTrue(json.loads(self.studio.connections.path.read_bytes())[OTHER]["grok_dual"])
        self.assertTrue(self.cache.agent_engine._llm.grok_dual)
        disabled = await self.save(**self.guard(enabled), api_key="", grok_dual=False)
        self.assertFalse(disabled.raise_for_status().json()["grok_dual"])
        self.assertFalse(json.loads(self.studio.connections.path.read_bytes())[OTHER]["grok_dual"])
        self.assertFalse(self.cache.agent_engine._llm.grok_dual)
        self.assertFalse(self.restarted().grok_dual)
        stale = await self.save(**self.guard(enabled), grok_dual=True)
        self.assertEqual(stale.status_code, 409)
        legacy = await self.save(model="grok-4.7-latest", api_key="")
        self.assertFalse(legacy.raise_for_status().json()["grok_dual"])
        self.assertFalse(self.restarted().grok_dual)
        for invalid in ("false", 0, None):
            self.assertEqual((await self.save(grok_dual=invalid)).status_code, 422)
        self.assertFalse(self.cache.agent_engine._llm.grok_dual)
        with patch("jikimao_server.role_connections.atomic_write", side_effect=OSError):
            self.assertEqual((await self.save(grok_dual=True)).status_code, 400)
        self.assertFalse(self.cache.agent_engine._llm.grok_dual)
        self.assertFalse(self.restarted().grok_dual)
        (await self.save(model="grok-4.7-latest", api_key="", grok_dual=True)).raise_for_status()
        self.assertTrue(self.cache.agent_engine._llm.grok_dual)
        self.assertTrue(self.restarted().grok_dual)
        self.assertFalse(self.sent)

    async def test_cloning_and_activating_never_inherits_the_source_connection(self):
        (await self.save(use_for_background=True, grok_voice=True)).raise_for_status()
        profile = self.other.model_copy(update={"id": "", "name": "Clone"})
        with patch("jikimao_server.jikimao_api._load_model_dict", return_value=[skins.orbit_model()]):
            created = await self.http.post("studio/save", json={"activate": True, "profile": profile.model_dump()})
        uid = created.raise_for_status().json()["id"]
        self.assertEqual(self.studio.active, uid)
        self.assertNotIn(uid, self.studio.connections.saved)
        self.assertNotIn(uid, self.studio.connections.sessions)
        active = await self.form(uid)
        self.assertTrue(active["needs_key"])
        self.assertFalse(active["use_for_background"])
        self.assertFalse(active["grok_voice"])
        self.assertEqual((active["model"], active["api_key_masked"], active["key_storage"]), ("", "", "none"))
        self.assertIn({"id": uid, "name": "Clone", "model": "", "grok_dual": False, "needs_setup": True},
                      active["connection_roles"])
        self.assertIn({"id": OTHER, "name": "Other", "model": "grok-4.7", "grok_dual": True, "needs_setup": False},
                      active["connection_roles"])
        for cfg in (llm_config(self.cache.character_config), self.restarted()):
            self.assertEqual((cfg.llm_api_key, cfg.connection_blocked, cfg.grok_dual), ("", "key", False))
            self.assertFalse(cfg.grok_voice)
        self.assertFalse(routes.foreground_ready())
        self.assertFalse(routes.background_destination())
        self.assertFalse(self.cache.agent_engine._llm.grok_dual)
        self.assertFalse(self.cache.agent_engine._llm.grok_voice)
        self.assertFalse(self.sent)

    async def test_preference_is_limited_to_direct_grok_and_does_not_leak_to_another_provider(self):
        for index, options in enumerate((
            {"model": "grok-4.7-fast"},
            {"base_url": "https://third-party.invalid/v1"},
            {"base_url": XAI_API + "/shadow"},
            {"base_url": GEMINI_API},
            {"base_url": LOCAL, "local_model": True},
            {"base_url": DEFAULT_PROXY, "cliproxy_acknowledged": True},
        )):
            with self.subTest(options=options):
                result = await self.save(**options, api_key=f"fixture-{index}", grok_dual=True)
                self.assertFalse(result.raise_for_status().json()["grok_dual"])
                self.assertNotIn("grok_dual", json.loads(self.studio.connections.path.read_bytes())[OTHER])
                self.assertFalse(self.cache.agent_engine._llm.grok_dual)
                self.assertFalse(self.restarted().grok_dual)
                direct = await self.save(model="grok-4.7-latest")
                self.assertTrue(direct.raise_for_status().json()["grok_dual"])
                self.assertTrue(self.cache.agent_engine._llm.grok_dual)
        self.assertFalse(self.sent)

    async def test_existing_direct_grok_configuration_defaults_on_without_rewriting_the_file(self):
        path = self.studio.connections.path
        path.parent.mkdir(parents=True, exist_ok=True)
        old = json.dumps({OTHER: {"base_url": XAI_API, "model": "grok-4.7-latest"}})
        path.write_text(old, encoding="utf-8")
        restored = self.restarted()
        self.assertTrue(restored.grok_dual)
        self.assertFalse(restored.grok_voice)
        self.assertEqual(restored.connection_blocked, "key")
        self.assertEqual(path.read_text(encoding="utf-8"), old)
        for url, model, options, expected in (
            (XAI_API, "grok-4.7", {}, True),
            (XAI_API, "grok-4.7-latest", {"grok_dual": False}, False),
            (XAI_API, "grok-4", {"grok_dual": True}, False),
            (GEMINI_API, "grok-4.7", {"grok_dual": True}, False),
            (LOCAL, "grok-4.7", {"grok_dual": True, "local_model": True}, False),
        ):
            values = {"base_url": url, "model": model, "llm_api_key": "", **options}
            self.assertEqual(OpenAICompatibleConfig(**values).grok_dual, expected)
            with patch("jikimao_server.agent.stateless_llm_factory.OpenAICompatibleLLM") as construct:
                LLMFactory.create_llm("openai_compatible_llm", **values)
            self.assertEqual(construct.call_args.kwargs["grok_dual"], expected)

    async def test_grok_voice_config_factory_and_client_recheck_official_endpoint(self):
        template = self.template.model_copy(deep=True)
        template.character_config.agent_config.llm_configs.openai_compatible_llm = OpenAICompatibleConfig(
            base_url=XAI_API, model="grok-4.7", llm_api_key="owner-only", grok_voice=True)
        studio = RoleStudio(template, "")
        self.assertTrue(studio.connections.detached(DEFAULT_ROLE).grok_voice)
        self.assertFalse(studio.connections.detached(OTHER).grok_voice)
        self.assertFalse(llm_config(studio.startup().character_config).grok_voice)
        for url, options, expected in (
            (XAI_API, {}, False),
            (XAI_API, {"grok_voice": True}, True),
            (XAI_API + "/", {"grok_voice": True}, True),
            (XAI_API + "/proxy", {"grok_voice": True}, False),
            (GEMINI_API, {"grok_voice": True}, False),
            (LOCAL, {"grok_voice": True, "local_model": True}, False),
        ):
            values = {"base_url": url, "model": "grok-4", "llm_api_key": "", **options}
            self.assertEqual(OpenAICompatibleConfig(**values).grok_voice, expected)
            with patch("jikimao_server.agent.stateless_llm_factory.OpenAICompatibleLLM") as construct:
                LLMFactory.create_llm("openai_compatible_llm", **values)
            self.assertEqual(construct.call_args.kwargs["grok_voice"], expected)
            client = llm.AsyncLLM(**values)
            self.addAsyncCleanup(client.close)
            self.assertEqual(client.grok_voice, expected)
        self.assertFalse(self.sent)

    async def test_local_key_missing_after_restart_cannot_silently_downgrade_to_no_auth(self):
        (await self.save(base_url=LOCAL, model="local", local_model=True, api_key="secret")).raise_for_status()
        await self.switch()
        self.studio = self.cache.studio = RoleStudio(self.template, "")
        self.assertTrue((await self.pending())[OTHER])
        new = await self.form(OTHER)
        self.assertTrue(new["needs_key"])
        self.assertEqual(new["key_storage"], "none")
        with patch("jikimao_server.local_endpoint.discover_models") as discover:
            for url in ("local-models", "llm-config"):
                response = await self.http.post(url, json={
                    **self.guard(new), "base_url": LOCAL, "model": "local", "api_key": "", "local_model": True,
                })
                self.assertEqual(response.status_code, 400)
            discover.assert_not_called()
        self.assertTrue(self.studio.connections.saved[OTHER].needs_auth)

    async def test_partial_vault_parse_never_loads_a_credential_from_the_valid_prefix(self):
        self.studio.connections.path.write_text(json.dumps({
            DEFAULT_ROLE: dict(base_url=GEMINI_API, model=GEMINI_FLASH, installed_key=True),
            OTHER: dict(base_url="invalid", model="invalid"),
        }), encoding="utf-8")
        reopened = RoleStudio(self.template, "")
        self.assertTrue(reopened.connections.invalid)
        self.assertFalse(reopened.connections.saved)
        blocked = reopened.connections.detached(DEFAULT_ROLE)
        self.assertEqual((blocked.connection_blocked, blocked.llm_api_key), ("invalid", ""))
        self.studio = self.cache.studio = reopened
        self.assertEqual(await self.pending(), {DEFAULT_ROLE: True, OTHER: True})

    async def test_background_panel_follows_connection_and_refuses_edits_from_old_role(self):
        from jikimao_server import background_settings as prefs
        with patch.object(prefs, "_active", {}), patch.object(prefs, "_role_options", {}):
            (await self.save()).raise_for_status()
            info = (await self.http.get("background")).raise_for_status().json()
            self.assertEqual((info["role_id"], info["foreground_model"]), (OTHER, "grok-4.7"))
            self.assertEqual(info["foreground"]["chat"]["effort"], "low")
            self.assertFalse(info["destination"])
            self.assertFalse(info["watch_reply_model"])
            body = {"profile": "low", "limit": 29, "initiative": "quiet",
                    "tasks": {task: {"limit": 12} for task in info["tasks"]}}
            self.assertEqual((await self.http.post("background", json=body)).status_code, 409)
            path = f"background?role_id={OTHER}"
            saved = (await self.http.post(path, json=body)).raise_for_status().json()
            self.assertEqual(saved["total"]["limit"], 29)
            self.assertFalse(saved["destination"])
            self.assertFalse(self.sent)
            (await self.save(use_for_background=True)).raise_for_status()
            enabled = (await self.http.get(path)).raise_for_status().json()
            self.assertEqual(enabled["watch_reply_model"], "grok-4.7")
            self.assertEqual(enabled["destination"], XAI_API)
            self.assertNotIn("other-only", json.dumps(enabled))
            async with self.studio.lock:
                self.assertEqual((await self.http.post(path, json=body)).status_code, 409)
            await self.switch()
            self.assertEqual((await self.http.post(path, json=body)).status_code, 409)
            for name in ("background", "performance", "usage"):
                self.assertEqual((await self.http.get(f"{name}?role_id={OTHER}")).status_code, 409)
            owner = (await self.http.get("background")).raise_for_status().json()
            self.assertEqual(owner["role_id"], DEFAULT_ROLE)
            self.assertNotEqual(owner["total"]["limit"], 29)
            self.assertNotEqual(owner["foreground_model"], "grok-4.7")
            await self.switch(self.other)
            again = (await self.http.get(path)).raise_for_status().json()
            self.assertEqual(again["total"]["limit"], 29)
            self.assertEqual(again["initiative"], "quiet")
            self.assertFalse(self.sent)

    def restarted(self):
        return llm_config(RoleStudio(self.template, "").startup().character_config)

    async def test_no_inherited_key_or_credential_in_responses(self):
        first = (await self.http.get("llm-config")).json()
        self.assertEqual(first["role_id"], OTHER)
        self.assertTrue(first["needs_key"])
        self.assertFalse(first["api_key_masked"])
        self.assertFalse(routes.foreground_ready())
        await self.chat()
        self.assertFalse(self.sent)
        response = (await self.save(use_for_background=True)).raise_for_status()
        self.assertNotIn("other-only", response.text)
        self.assertNotIn("other-only", self.studio.connections.path.read_text())
        self.assertNotIn("other-only", self.studio.path.read_text())
        self.assertEqual(await self.chat(), ["ok"])
        url, auth, body = self.sent.pop()
        self.assertEqual((url, auth, body["model"]), (XAI_API + "/chat/completions", "Bearer other-only", "grok-4.7"))
        self.assertEqual(body["reasoning_effort"], "low")
        self.assertNotIn("owner-only", json.dumps(body))
        self.assertEqual(routes.backend_api("summary").headers["Authorization"], "Bearer other-only")
        with bind_role(DEFAULT_ROLE), self.assertRaises(ValueError):
            routes.backend_api("summary")
        owner = await self.switch()
        self.assertEqual((owner.base_url, owner.llm_api_key), (GEMINI_API, "owner-only"))
        self.assertEqual(await self.chat(), ["ok"])
        self.assertEqual(self.sent.pop()[1], "Bearer owner-only")
        await self.switch(self.other.model_copy(update={"name": "renamed"}))
        self.assertEqual(await self.chat(), ["ok"])
        self.assertEqual(self.sent.pop()[1], "Bearer other-only")
        self.assertEqual(self.restarted().connection_blocked, "key")
        self.assertEqual(self.restarted().llm_api_key, "")

    async def test_stale_role_and_failed_save_do_not_replace_live_client(self):
        (await self.save()).raise_for_status()
        for role_id in (None, DEFAULT_ROLE):
            self.assertEqual((await self.save(role_id=role_id)).status_code, 409)
            res = await self.http.post("local-models", json={"role_id": role_id, "base_url": LOCAL})
            self.assertEqual(res.status_code, 409)
        async with self.studio.lock:
            self.assertEqual((await self.save()).status_code, 409)
        with patch("jikimao_server.role_connections.atomic_write", side_effect=OSError):
            self.assertEqual((await self.save(api_key="changed")).status_code, 400)
        self.assertEqual(await self.chat(), ["ok"])
        self.assertEqual(self.sent.pop()[1], "Bearer other-only")

    async def test_local_model_and_proxy_consent_lifetime(self):
        (await self.save(base_url=LOCAL, local_model=True, model="llama", api_key="",
                         use_for_background=True)).raise_for_status()
        self.assertTrue(self.restarted().local_background)
        self.assertEqual(await self.chat(), ["ok"])
        self.assertIsNone(self.sent.pop()[1])
        await self.switch()
        (await self.save(base_url=DEFAULT_PROXY, model="proxy", api_key="", cliproxy_acknowledged=True)).raise_for_status()
        self.assertFalse(routes.background_destination())
        self.assertEqual(await self.chat(), ["ok"])
        self.assertIsNone(self.sent.pop()[1])
        self.assertEqual(self.restarted().connection_blocked, "proxy")
        self.assertTrue((await self.switch(self.other)).local_model)
        self.assertEqual(await self.pending(), {DEFAULT_ROLE: False, OTHER: False})
        self.assertTrue(routes.backend_api("summary").local_model)
        self.assertFalse((await self.switch()).connection_blocked)
        self.studio = self.cache.studio = RoleStudio(self.template, "")
        await self.switch(self.other)
        self.assertEqual(await self.pending(), {DEFAULT_ROLE: True, OTHER: False})
        await self.switch()
        self.assertEqual(await self.pending(), {DEFAULT_ROLE: True, OTHER: False})
        self.assertTrue((await self.http.get("llm-config")).json()["needs_proxy_ack"])
        await self.chat()
        self.assertFalse(self.sent)
        self.assertEqual((await self.save(base_url=DEFAULT_PROXY, cliproxy_acknowledged=True,
                                          remember_key=True)).status_code, 400)

    @unittest.skipUnless(role_vault.available(), "Windows DPAPI")
    async def test_local_vault_restart_wrong_user_and_forget(self):
        (await self.save(remember_key=True)).raise_for_status()
        self.assertEqual(self.restarted().llm_api_key, "other-only")
        self.assertNotIn("other-only", self.studio.connections.path.read_text())
        with patch.object(role_vault, "unseal", side_effect=ValueError):
            self.assertEqual(self.restarted().connection_blocked, "key")
        (await self.save(api_key="", remember_key=False)).raise_for_status()
        self.assertEqual(self.restarted().llm_api_key, "")
        self.assertNotIn("protected_key", self.studio.connections.path.read_text())

    async def test_damaged_file_fails_closed(self):
        self.studio.connections.path.write_text("{", encoding="utf-8")
        self.assertEqual(self.restarted().connection_blocked, "invalid")
        self.assertFalse(self.restarted().llm_api_key)
