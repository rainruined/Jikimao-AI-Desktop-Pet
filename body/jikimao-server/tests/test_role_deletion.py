"""Deleting a character, changing one's mind, and erasing her for good. Temporary folders only."""
import json
import os
import time
from unittest import IsolatedAsyncioTestCase, skipUnless
from unittest.mock import patch

import test_public_grok as preset
from jikimao_server import companion_images as images, role_files, role_studio, skin_library as skins, tool_policy
from jikimao_server.config_manager.stateless_llm import OpenAICompatibleConfig
from jikimao_server.memory_scope import DEFAULT_ROLE, bind_role, history_dir, memory_dir, write_lock
from jikimao_server.role_files import sweep
from jikimao_server.role_studio import GROK_ID, GROK_MODEL, KEEP_DELETED_DAYS, Profile
from jikimao_server.task_budget import usage_folder

DAY = 86400


class Interrupted(BaseException):
    """Simulate process termination, bypassing normal exception rollback."""


class RoleDeletion(IsolatedAsyncioTestCase):
    start = preset.PublicGrok.start

    def setUp(self):
        preset.PublicGrok.setUp(self)
        for change in (patch.dict(os.environ, JIKIMAO_BUDGET_DB=str(self.root / "usage/task_budget.sqlite3")),
                       patch.object(images, "GALLERY_DIR", self.root / "pictures")):
            change.start()
            self.addCleanup(change.stop)
        images.GALLERY_DIR.mkdir()
        self.studio = self.start()

    def add(self, uid, name, model="jikimao"):
        role = Profile(id=uid, name=name, persona=name + "-private", models=[model], selected=model)
        self.studio.persist(role, self.studio.active)
        with bind_role(uid):
            files = [memory_dir() / "diary/2026-12-22.md", history_dir() / "history.sqlite3"]
        files += [usage_folder(uid) / "task_budget.sqlite3",
                  images.GALLERY_DIR / f"20261222_101010_{images._tag(uid)}_{'a' * 32}.png"]
        for file in files:
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(name, "utf-8")
        return files

    async def ask(self, action, uid, active=None, status=200):
        reply = await self.client.post("studio/" + action, json={"role_id": uid, "active_role_id": active or self.studio.active})
        self.assertEqual(reply.status_code, status, reply.text)
        return reply.json()

    async def names(self):
        return [role["name"] for role in (await self.client.get("studio")).raise_for_status().json()["roles"]]

    async def test_a_deleted_character_can_come_back_with_everything(self):
        files = self.add("rain", "小雨")
        self.studio.connections.remember("rain", OpenAICompatibleConfig(
            base_url=preset.LOCAL, model="local", llm_api_key="", local_model=True), background=False, remember_key=False)
        before = self.studio.profiles["rain"].model_dump()
        reply = await self.ask("delete", "rain")
        self.assertEqual((reply["active"], reply["owner"], reply["keep_days"]), (DEFAULT_ROLE, DEFAULT_ROLE, KEEP_DELETED_DAYS))
        self.assertEqual(reply["deleted"], [{"id": "rain", "name": "小雨", "days_left": KEEP_DELETED_DAYS}])
        self.assertNotIn("private", json.dumps(reply))
        self.assertNotIn("小雨", await self.names())
        self.assertTrue(all(file.is_file() for file in files))
        # A restart changes nothing. Only the owner's own request brings her back.
        self.studio = self.start()
        self.assertNotIn("小雨", await self.names())
        self.assertEqual((await self.client.get("studio/roster")).json()["deleted"], reply["deleted"])
        await self.ask("switch", "rain", status=404)
        back = await self.ask("restore", "rain")
        self.assertEqual((back["name"], back["deleted"]), ("小雨", []))
        self.studio = self.start()
        self.assertEqual(self.studio.profiles["rain"].model_dump(), before)
        self.assertEqual(self.studio.connections.entry("rain").model, "local")
        self.assertEqual([file.read_text("utf-8") for file in files], ["小雨"] * 4)
        await self.ask("restore", "rain", status=404)

    async def test_deleting_whoever_is_on_the_desktop_brings_the_original_one(self):
        self.add("rain", "小雨")
        await self.ask("switch", "rain")
        self.assertEqual(self.cache.character_config.conf_uid, "rain")
        reply = await self.ask("delete", "rain")
        self.assertEqual(reply["active"], DEFAULT_ROLE)
        self.assertEqual(self.cache.character_config.conf_uid, DEFAULT_ROLE)
        self.assertEqual(self.start().active, DEFAULT_ROLE)
        self.assertNotIn("小雨", await self.names())

    async def test_failed_handover_keeps_her(self):
        self.add("rain", "小雨")
        await self.ask("switch", "rain")
        before = self.studio.path.read_bytes()
        with patch.object(preset.Cache, "init_agent", side_effect=RuntimeError("private detail")):
            reply = await self.ask("delete", "rain", status=500)
        self.assertNotIn("private", str(reply))
        self.assertEqual((self.studio.active, self.cache.character_config.conf_uid), ("rain", "rain"))
        self.assertEqual(self.studio.path.read_bytes(), before)

    async def test_original_unknown_and_stale_targets_are_refused(self):
        self.add("rain", "小雨")
        before = self.studio.path.read_bytes()
        await self.ask("delete", DEFAULT_ROLE, status=400)
        await self.ask("delete", "nobody", status=404)
        await self.ask("delete", "rain", active="rain", status=409)
        for action in ("restore", "erase"):
            await self.ask(action, "rain", status=404)
            await self.ask(action, DEFAULT_ROLE, status=404)
        for action in ("delete", "restore", "erase"):
            for body in ('{"role_id":"rain"}', '{"role_id":"rain","active_role_id":"x","persona":"secret"}', '[]',
                         '{"role_id":"../rain","active_role_id":"jikimao_001"}', '{"role_id":"a","role_id":"rain","active_role_id":"x"}'):
                reply = await self.client.post("studio/" + action, content=body, headers={"content-type": "application/json"})
                self.assertEqual(reply.status_code, 422)
                self.assertNotIn("secret", reply.text)
            self.assertEqual((await self.client.post("studio/" + action, content="{}")).status_code, 415)
        self.assertEqual(self.studio.path.read_bytes(), before)
        # A profile that shares the original storage id is protected even under another owner.
        self.studio.owner = "someone-else"
        self.studio.profiles[DEFAULT_ROLE] = self.studio.profiles["rain"].model_copy(update={"id": DEFAULT_ROLE})
        self.assertFalse(self.studio.can_delete(DEFAULT_ROLE))
        with self.assertRaises(ValueError):
            self.studio.delete(DEFAULT_ROLE)

    async def test_deleted_preset_stays_away_until_restored(self):
        self.assertIn("Grok 酱", await self.names())
        await self.ask("delete", GROK_ID)
        for _ in range(2):
            self.studio = self.start()
            self.assertNotIn(GROK_ID, self.studio.profiles)
            self.assertFalse(self.studio.builtin_roles)
        # Her artwork must not become an outfit of the cat either.
        self.assertNotIn(GROK_MODEL, {item["name"] for item in self.studio.wardrobe(self.items)})
        await self.ask("restore", GROK_ID)
        self.assertEqual(self.studio.builtin_roles, {GROK_ID})
        self.assertEqual(self.studio.connections.entry(GROK_ID).model, "grok-4.7")
        self.studio = self.start()
        self.assertEqual(self.studio.builtin_roles, {GROK_ID})
        await self.ask("delete", GROK_ID)
        await self.ask("erase", GROK_ID)
        self.assertNotIn(GROK_ID, self.start().profiles)

    async def test_deleting_a_private_lookalike_does_not_summon_the_preset(self):
        self.studio.path.parent.mkdir(parents=True, exist_ok=True)
        role = Profile(id="mine", name="Grok 酱", persona="mine", models=["jikimao"], selected="jikimao")
        self.studio.path.write_text(json.dumps({"active": DEFAULT_ROLE, "profiles": [role.model_dump()]}), "utf-8")
        self.studio = self.start()
        self.assertNotIn(GROK_ID, self.studio.profiles)
        await self.ask("delete", "mine")
        self.assertNotIn(GROK_ID, self.start().profiles)

    async def test_erasing_removes_her_files_and_nobody_elses(self):
        hers, theirs = self.add("rain", "小雨"), self.add("snow", "小雪")
        original = [self.root / "memory/主人的事.md", self.root / "usage/task_budget.sqlite3",
                    images.GALLERY_DIR / "20261222_101010.png", self.root / "history" / DEFAULT_ROLE / "history.sqlite3"]
        for file in original:
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text("original", "utf-8")
        for uid in ("rain", "snow"):
            self.studio.connections.remember(uid, OpenAICompatibleConfig(
                base_url=preset.LOCAL, model=uid, llm_api_key="", local_model=True), background=False, remember_key=False)
        grants = self.root / "characters/permissions.roles.local.json"
        grants.write_text(json.dumps({"rain": {"mouse": True}, "snow": {"mouse": True}}), "utf-8")
        await self.ask("erase", "rain", status=404)  # Never in one step.
        await self.ask("delete", "rain")
        self.assertEqual((await self.ask("erase", "rain"))["deleted"], [])
        self.assertFalse(any(file.exists() for file in hers))
        self.assertFalse((self.root / "memory/roles/rain").exists() or (self.root / "history/rain").exists())
        self.assertFalse(list(self.root.rglob(".removing-*")))
        self.assertTrue(all(file.is_file() for file in [*theirs, *original]))
        self.assertEqual(list(json.loads(grants.read_text("utf-8"))), ["snow"])
        self.assertEqual(list(json.loads(self.studio.connections.path.read_text("utf-8"))), ["snow"])
        self.assertNotIn("小雨", self.studio.path.read_text("utf-8"))
        self.assertIsNone(self.start().connections.entry("rain"))

    @skipUnless(os.name == "nt", "Only Windows refuses to move an open file")
    async def test_a_file_in_use_keeps_everything(self):
        files = self.add("rain", "小雨")
        await self.ask("delete", "rain")
        with files[1].open("rb"):
            await self.ask("erase", "rain", status=409)
            self.assertTrue(all(file.is_file() for file in files))
            self.assertEqual([row["id"] for row in self.studio.deleted_roles()], ["rain"])
        await self.ask("erase", "rain")
        self.assertFalse(any(file.exists() for file in files))

    async def prepared(self):
        files = self.add("rain", "小雨")
        second = files[-1].with_name(files[-1].name.replace("a" * 32, "b" * 32))
        second.write_text("another", "utf-8")
        self.studio.connections.remember("rain", OpenAICompatibleConfig(
            base_url=preset.LOCAL, model="local", llm_api_key="", local_model=True), background=False, remember_key=False)
        grants = self.root / "characters/permissions.roles.local.json"
        grants.write_text(json.dumps({"rain": {"keyboard": True}, "snow": {"mouse": True}}), "utf-8")
        await self.ask("delete", "rain")
        return {path: path.read_bytes() for path in
                [*files, second, self.studio.connections.path, grants, self.studio.path]}

    def unchanged(self, before):
        self.assertEqual({path: path.read_bytes() for path in before}, before)
        self.assertEqual(self.studio.connections.entry("rain").model, "local")
        self.assertIn("rain", self.studio.deleted)
        self.assertFalse(list(self.root.rglob(".jkm-erase-*")))
        self.assertFalse(list(self.root.rglob(".role-erase.local.json")))

    @skipUnless(os.name == "nt", "Windows blocks renaming files held open by readers")
    async def test_busy_pictures_or_shared_files_do_not_partially_erase(self):
        before = await self.prepared()
        for path in before:
            with self.subTest(file=path.name), path.open("rb"):
                await self.ask("erase", "rain", status=409)
                self.unchanged(before)
        self.studio = self.start()
        await self.studio.tidy()
        self.unchanged(before)
        await self.ask("restore", "rain")
        self.assertTrue(all(path.is_file() for path in before))

    async def test_expired_busy_role_keeps_files_and_settings_until_retry(self):
        before = await self.prepared()
        self.studio.deleted["rain"].at = 0
        self.studio._commit(self.studio.profiles, self.studio.active)
        before[self.studio.path] = self.studio.path.read_bytes()
        with write_lock(self.studio.connections.path):
            await self.studio.tidy()
        self.unchanged(before)
        await self.studio.tidy()
        self.assertNotIn("rain", self.studio.deleted)
        self.assertFalse(any(path.exists() for path in before if path.suffix != ".json"))

    async def test_catalog_write_failure_rolls_back_even_when_expired(self):
        before = await self.prepared()
        self.studio.deleted["rain"].at = 0
        self.studio._commit(self.studio.profiles, self.studio.active)
        before[self.studio.path] = self.studio.path.read_bytes()
        with patch.object(role_studio, "atomic_write", side_effect=OSError("busy")):
            await self.studio.tidy()
        self.unchanged(before)
        await self.ask("restore", "rain")
        self.assertTrue(all(path.is_file() for path in before))

    async def test_stale_instance_cannot_erase_a_restored_role_or_restore_an_erased_one(self):
        before = await self.prepared()
        stale = self.start()
        self.studio.restore("rain")
        with self.assertRaises(OSError):
            stale.erase("rain")
        self.assertTrue(all(path.is_file() for path in before))
        self.studio.delete("rain")
        stale = self.start()
        self.studio.erase("rain")
        with self.assertRaises(OSError):
            stale.restore("rain")
        self.studio = self.start()
        self.assertNotIn("rain", self.studio.deleted)
        self.assertNotIn("rain", self.studio.profiles)

    async def test_restart_before_catalog_replacement_restores_settings_and_all_files(self):
        before = await self.prepared()
        with patch.object(role_studio, "atomic_write", side_effect=Interrupted), self.assertRaises(Interrupted):
            self.studio.erase("rain")
        self.assertTrue(list(self.root.rglob(".jkm-erase-*")))
        self.studio = self.start()
        self.unchanged(before)
        await self.ask("restore", "rain")
        self.assertTrue(all(path.is_file() for path in before))

    async def test_interruption_during_settings_replacement_recovers_before_loading_credentials(self):
        before = await self.prepared()
        write = role_files.atomic_write

        def stop(path, text):
            if path == self.studio.connections.path:
                raise Interrupted
            write(path, text)

        with patch.object(role_files, "atomic_write", side_effect=stop), self.assertRaises(Interrupted):
            self.studio.erase("rain")
        self.studio = self.start()
        self.unchanged(before)

    async def test_busy_cleanup_does_not_prevent_startup_or_resurrect_the_erased_role(self):
        await self.prepared()
        with patch.object(role_files, "_finish", side_effect=OSError("temporary lock")):
            await self.ask("erase", "rain")
            self.studio = self.start()
            await self.studio.tidy()
            self.assertNotIn("rain", self.studio.deleted)
            self.assertNotIn("rain", self.studio.profiles)
            self.assertTrue(list(self.root.rglob(".jkm-erase-*")))
        await self.studio.tidy()
        self.assertFalse(list(self.root.rglob(".jkm-erase-*")))

    async def test_invalid_connection_store_preserves_the_role_and_damaged_file(self):
        before = await self.prepared()
        path = self.studio.connections.path
        path.write_bytes(b"{")
        before[path] = b"{"
        await self.ask("erase", "rain", status=409)
        self.unchanged(before)

    async def test_restart_after_commit_finishes_only_the_committed_removal(self):
        before = await self.prepared()
        others = self.add("snow", "小雪")
        with patch.object(role_files, "_finish", side_effect=Interrupted), self.assertRaises(Interrupted):
            self.studio.erase("rain")
        self.assertTrue(list(self.root.rglob(".jkm-erase-*")))
        self.studio = self.start()
        self.assertFalse(list(self.root.rglob(".jkm-erase-*")))
        self.assertFalse(any(path.exists() for path in before if path.suffix != ".json"))
        self.assertNotIn("rain", self.studio.deleted)
        self.assertNotIn("rain", self.studio.profiles)
        self.assertIsNone(self.studio.connections.entry("rain"))
        self.assertTrue(all(path.is_file() for path in others))

    async def test_legacy_staging_restores_only_unambiguous_known_data(self):
        files = self.add("rain", "小雨")
        await self.ask("delete", "rain")
        old = self.root / "memory/roles/.removing-rain"
        files[0].parents[1].rename(old)
        await self.ask("restore", "rain")
        self.assertTrue(files[0].is_file())
        await self.ask("delete", "rain")
        old.mkdir()
        (old / "other.txt").write_text("unverified", "utf-8")
        await self.ask("erase", "rain", status=409)
        await self.studio.tidy()
        self.assertEqual((old / "other.txt").read_text("utf-8"), "unverified")
        self.assertTrue(all(path.exists() for path in files))

    async def test_only_expired_characters_are_erased_at_launch(self):
        old, recent = self.add("rain", "小雨"), self.add("snow", "小雪")
        await self.ask("delete", "rain")
        await self.ask("delete", "snow")
        self.studio.deleted["rain"].at = time.time() - (KEEP_DELETED_DAYS + .1) * DAY
        self.studio.deleted["snow"].at = time.time() - (KEEP_DELETED_DAYS - .5) * DAY
        self.studio._commit(self.studio.profiles, self.studio.active)
        leftover = self.root / "memory/roles/.removing-gone"
        (leftover / "deep").mkdir(parents=True)
        self.studio = self.start()
        self.assertEqual([row["days_left"] for row in self.studio.deleted_roles()], [1, 0])
        await self.studio.tidy()
        self.assertEqual(list(self.start().deleted), ["snow"])
        self.assertTrue(leftover.exists())  # No journal and no known owner. Preserve it.
        self.assertFalse(any(file.exists() for file in old))
        self.assertTrue(all(file.is_file() for file in recent))
        sweep()  # Nothing left to do is fine.

    async def test_the_service_tidies_up_once_after_it_has_started(self):
        from types import SimpleNamespace as NS
        from unittest.mock import AsyncMock
        from jikimao_server.server import WebSocketServer

        self.add("rain", "小雨")
        await self.ask("delete", "rain")
        self.studio.deleted["rain"].at = 0
        cache = NS(studio=self.studio, load_from_config=AsyncMock())
        server = NS(config=NS(character_config=self.cache.character_config), default_context_cache=cache)
        await WebSocketServer.initialize(server)
        cache.load_from_config.assert_awaited_once()
        await server._housekeeping
        self.assertEqual(self.studio.deleted_roles(), [])

    async def test_a_name_that_was_taken_meanwhile_gets_a_number(self):
        self.add("rain", "小雨")
        await self.ask("delete", "rain")
        self.add("other", "小雨")
        self.assertEqual((await self.ask("restore", "rain"))["name"], "小雨 2")
        self.assertEqual(sorted(role.name for role in self.studio.profiles.values() if role.id != GROK_ID), ["小雨", "小雨 2"])
        long = "长" * 32
        self.studio.persist(Profile(id="l1", name=long, persona="x", models=["jikimao"], selected="jikimao"), self.studio.active)
        await self.ask("delete", "l1")
        self.studio.persist(Profile(id="l2", name=long, persona="x", models=["jikimao"], selected="jikimao"), self.studio.active)
        self.assertEqual((await self.ask("restore", "l1"))["name"], "长" * 30 + " 2")

    async def test_her_outfits_wait_for_an_explicit_choice(self):
        private = {**self.items[0], "name": "hand-made", "url": "/live2d-models/hand-made/hand-made.model3.json"}
        private.pop("outfit", None)
        file = skins.manifest_path(self.root, private)
        file.parent.mkdir(parents=True)
        file.write_text(json.dumps({"Version": 3, "FileReferences": {"Moc": "test.moc3", "Textures": ["face.png"]}}), "utf-8")
        for name, data in (("test.moc3", b"MOC3\x06" + b"\0" * 66), ("face.png", b"\x89PNG\r\n\x1a\n")):
            (file.parent / name).write_bytes(data)
        entries = [*self.items, private]
        skins.save(entries)
        self.add("rain", "小雨", "hand-made")
        owned = lambda: {item["name"] for item in self.studio.wardrobe(entries)}  # noqa: E731
        self.assertNotIn("hand-made", owned())
        await self.ask("delete", "rain")
        self.assertNotIn("hand-made", owned())
        await self.ask("erase", "rain")
        self.assertNotIn("hand-made", owned())
        self.studio = self.start()
        self.assertNotIn("hand-made", owned())
        cat = self.studio.catalog(entries)[DEFAULT_ROLE]
        cat.models.append("hand-made")
        self.studio.persist(self.studio.validate(cat, entries), DEFAULT_ROLE)
        self.assertIn("hand-made", owned())

    async def test_roster_needs_the_desktop(self):
        self.cache.studio = None
        self.assertEqual((await self.client.get("studio/roster")).status_code, 403)
        for action in ("delete", "restore", "erase"):
            reply = await self.client.post("studio/" + action, json={"role_id": "rain", "active_role_id": DEFAULT_ROLE})
            self.assertEqual(reply.status_code, 403)

    def test_damaged_entries_are_ignored(self):
        self.add("rain", "小雨")
        data = json.loads(self.studio.path.read_text("utf-8"))
        rain = next(row for row in data["profiles"] if row["id"] == "rain")
        data["deleted"] = [{"at": 1}, "x", {"profile": rain, "at": 5}, {"profile": {**rain, "id": "../x"}, "at": 5},
                           {"profile": {**rain, "id": DEFAULT_ROLE}, "at": 5}, {"profile": {**rain, "id": "ok"}, "at": 5}]
        self.studio.path.write_text(json.dumps(data), "utf-8")
        studio = self.start()
        self.assertEqual(list(studio.deleted), ["ok"])
        self.assertIn("rain", studio.profiles)
        tool_policy.forget(DEFAULT_ROLE)
