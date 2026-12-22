"""Role-pinned wardrobe requests using an in-memory app and synthetic outfits."""
import asyncio
from contextlib import ExitStack
import json
from pathlib import Path
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import Mock, patch

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from jikimao_server import jikimao_api as api
import test_public_grok as preset
from jikimao_server import owner_identity, role_studio, skin_library as skins, studio_api
from jikimao_server.memory_scope import DEFAULT_ROLE, bind_role, current_role
from jikimao_server.service_context import ServiceContext


class WardrobeScope(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.studio = SimpleNamespace(active="new", lock=asyncio.Lock(), wardrobe=lambda items: items, select=Mock())
        self.cache = SimpleNamespace(
            studio=self.studio, character_config=SimpleNamespace(conf_uid="new", live2d_model_name="initial"),
            init_live2d=Mock(), live2d_model=SimpleNamespace(model_info={"name": "shared"}),
        )
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch.object(api, "_available_models", return_value=[
            {"name": "shared", "url": "/live2d-models/shared/shared.model3.json"}]))
        stack.enter_context(patch.object(api.skins, "check_artwork"))
        stack.enter_context(patch.object(api, "_read_model_expressions", return_value=[]))
        app = FastAPI()
        app.include_router(api.init_jikimao_api_routes(self.cache))
        self.client = AsyncClient(transport=ASGITransport(app=app), base_url="http://fixture/api/jkm/")
        self.addAsyncCleanup(self.client.aclose)

    async def test_wrong_window_cannot_select_even_a_shared_outfit(self):
        self.assertEqual((await self.client.get("models", params={"role_id": "old"})).status_code, 409)
        for fields in ({}, {"role_id": "old"}):
            response = await self.client.post("switch-model", json={"name": "shared", "persist": True, **fields})
            self.assertEqual(response.status_code, 409)
        self.cache.init_live2d.assert_not_called()
        self.studio.select.assert_not_called()
        self.assertEqual(self.cache.character_config.live2d_model_name, "initial")

    async def test_transition_lock_and_current_role(self):
        change = {"name": "shared", "persist": True, "role_id": "new"}
        async with self.studio.lock:
            self.assertEqual((await self.client.get("models", params={"role_id": "new"})).status_code, 409)
            self.assertEqual((await self.client.post("switch-model", json=change)).status_code, 409)
        self.studio.active = "other"
        self.assertEqual((await self.client.post("switch-model", json=change)).status_code, 409)
        self.studio.active = "new"
        listed = (await self.client.get("models", params={"role_id": "new"})).raise_for_status().json()
        self.assertEqual(listed["role_id"], "new")
        changed = (await self.client.post("switch-model", json=change)).raise_for_status().json()
        self.assertEqual(changed["role_id"], "new")
        self.cache.init_live2d.assert_called_once_with("shared")
        self.studio.select.assert_called_once()

    async def test_legacy_unscoped_read_and_single_character_switch(self):
        self.assertEqual((await self.client.get("models")).status_code, 200)
        self.cache.studio = None
        response = await self.client.post("switch-model", json={"name": "shared", "persist": False})
        self.assertEqual(response.status_code, 200)
        self.cache.init_live2d.assert_called_once_with("shared")

    async def test_catalog_defaults_follow_each_edited_role_and_respect_shared_address(self):
        self.studio.owner = DEFAULT_ROLE
        self.studio.default_persona = "fixture"
        self.studio.catalog = lambda _: {DEFAULT_ROLE: {"id": DEFAULT_ROLE}, "new": {"id": "new"}}
        languages = {DEFAULT_ROLE: "ja", "new": "zh-en"}
        with (patch.object(studio_api, "read_identity", return_value=owner_identity.OwnerIdentity()) as identity,
              patch.object(studio_api, "describe", side_effect=lambda item: item),
              patch.object(owner_identity, "current_language", side_effect=lambda: languages[current_role()]),
              bind_role(DEFAULT_ROLE)):
            data = (await self.client.get("studio")).raise_for_status().json()
            self.assertEqual(data["default_address"], "Master")
            self.assertEqual(data["default_addresses"], {DEFAULT_ROLE: "ご主人様", "new": "Master"})
            self.assertEqual(current_role(), DEFAULT_ROLE)
            identity.return_value = owner_identity.OwnerIdentity(address_as="Captain")
            data = (await self.client.get("studio")).raise_for_status().json()
            self.assertEqual(data["default_addresses"], {DEFAULT_ROLE: "Captain", "new": "Captain"})


class InstalledWardrobe(IsolatedAsyncioTestCase):
    """Real manifest loader, isolated portable settings and an in-memory desktop API."""
    start = preset.PublicGrok.start

    def setUp(self):
        preset.PublicGrok.setUp(self)
        self.template.character_config.agent_config.llm_configs.openai_compatible_llm.llm_api_key = ""
        loader = patch.object(preset.Cache, "init_live2d", ServiceContext.init_live2d, create=True)
        loader.start()
        self.addCleanup(loader.stop)
        self.studio = self.start()
        self.cache.init_live2d(self.cache.character_config.live2d_model_name)

    async def switch(self, name, expected=200):
        reply = await self.client.post("switch-model", json={
            "name": name, "role_id": self.studio.active, "persist": True})
        self.assertEqual(reply.status_code, expected, reply.text)
        if expected != 200:
            self.assertNotIn("private", reply.text)
            self.assertNotIn(str(self.root), reply.json()["detail"])
            return
        self.assertEqual(reply.json()["model_info"]["name"], name)
        self.assertEqual(self.cache.live2d_model.model_info["name"], name)
        self.assertEqual(self.cache.character_config.live2d_model_name, name)
        self.assertEqual(self.studio.profiles[self.studio.active].selected, name)
        data = (await self.client.get("models")).raise_for_status().json()
        self.assertEqual([item["name"] for item in data["models"] if item["active"]], [name])

    async def test_empty_key_switches_both_ways_outside_server_cwd_and_restarts(self):
        self.assertNotEqual(Path.cwd(), skins.SERVER)
        for name in ("jikimao", "StarCat_Reactions", "jikimao"):
            await self.switch(name)
        self.assertFalse(self.studio.connections.path.exists())
        self.studio = self.start()
        self.assertEqual(self.cache.character_config.live2d_model_name, "jikimao")
        await self.switch("GrokChan", 404)
        response = await self.client.post("studio/switch", json={"role_id": "grokchan", "active_role_id": DEFAULT_ROLE})
        self.assertEqual(response.status_code, 200)
        await self.switch("jikimao", 404)
        self.assertEqual(self.cache.live2d_model.model_info["name"], "GrokChan")

    async def test_broken_metadata_and_missing_texture_keep_the_working_outfit(self):
        await self.switch("jikimao")
        before = self.studio.path.read_bytes()
        target = next(m for m in self.items if m["name"] == "StarCat_Reactions")
        with patch.dict(target):
            del target["emotionMap"]
            skins.save(self.items)
            await self.switch(target["name"], 400)
        skins.save(self.items)
        (skins.manifest_path(self.root, target).parent / "face.png").unlink()
        await self.switch(target["name"], 400)
        self.assertEqual(self.studio.path.read_bytes(), before)
        self.assertEqual(self.cache.live2d_model.model_info["name"], "jikimao")
        self.assertEqual(self.cache.character_config.live2d_model_name, "jikimao")

    async def test_catalog_failure_and_legacy_picker_failure(self):
        await self.switch("jikimao")
        with patch.object(role_studio, "atomic_write", side_effect=PermissionError("private folder")):
            await self.switch("StarCat_Reactions", 500)
        self.assertEqual(self.cache.live2d_model.model_info["name"], "jikimao")
        self.assertEqual(self.cache.character_config.live2d_model_name, "jikimao")
        self.assertEqual(self.studio.profiles[DEFAULT_ROLE].selected, "jikimao")
        with patch.object(skins, "select", side_effect=PermissionError("private picker")):
            await self.switch("StarCat_Reactions")
        self.studio = self.start()
        self.assertEqual(self.cache.character_config.live2d_model_name, "StarCat_Reactions")

    async def test_outfit_switch_preserves_a_temporarily_missing_import(self):
        external = self.root / "导入测试"
        external.mkdir()
        refs = {"Moc": "test.moc3", "Textures": ["pic.png"]}
        (external / "新装.model3.json").write_text(json.dumps({"Version": 3, "FileReferences": refs}), "utf-8")
        (external / "test.moc3").write_bytes(b"MOC3\x06" + b"\0" * 66)
        (external / "pic.png").write_bytes(b"\x89PNG\r\n\x1a\n")
        imported = (await self.client.post("studio/import", json={"path": str(external)})).raise_for_status().json()
        name = imported["model"]
        profile = {"name": "小雨", "persona": "主播", "models": [name, "jikimao", "StarCat_Reactions"],
                   "selected": "jikimao"}
        (await self.client.post("studio/save", json={"profile": profile, "activate": True})).raise_for_status()
        await self.switch(name)
        await self.switch("jikimao")
        manifest = skins.manifest_path(self.root, imported["item"])
        parked = manifest.rename(manifest.with_suffix(".tmp"))
        await self.switch("StarCat_Reactions")
        parked.rename(manifest)
        self.studio = self.start()
        self.assertIn(name, self.studio.profiles[self.studio.active].models)
        await self.switch(name)
