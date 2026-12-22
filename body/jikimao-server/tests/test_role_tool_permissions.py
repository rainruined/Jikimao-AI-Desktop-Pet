"""Offline checks for desktop permissions, migration and role switches."""
import asyncio
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch
from weakref import WeakSet

from fastapi import FastAPI
import httpx

from jikimao_server import backend_api, tool_policy as policy
from jikimao_server.memory_scope import DEFAULT_ROLE, bind_role


class RoleToolPermissions(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        use = stack.enter_context
        self.path = Path(use(TemporaryDirectory())) / "permissions.local.json"
        use(patch.multiple(policy, _FILE=self.path, _studio=None, _role_grants={},
                           _keyboard_grant=object(), _held_drafts=WeakSet()))
        use(patch.object(backend_api, "_configured", backend_api._Configured()))
        self.studio = NS(owner=DEFAULT_ROLE, profiles={DEFAULT_ROLE: None, "second": None},
                         active=DEFAULT_ROLE, lock=asyncio.Lock())
        self.context = NS()
        self.select(DEFAULT_ROLE)
        self.previous = policy.Permissions(research=False, media=False, windows=True, keyboard=True)
        self.path.write_text(self.previous.model_dump_json(), encoding="utf8")
        app = FastAPI()
        app.include_router(policy.tool_routes(self.context))
        # The launcher attaches the studio after mounting the routes.
        self.context.studio = self.studio
        self.api = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://fixture")
        self.addAsyncCleanup(self.api.aclose)

    def select(self, uid):
        self.studio.active = uid
        self.context.character_config = NS(conf_uid=uid, character_name="name-" + uid)
        backend_api._configured = backend_api._Configured(role_id=uid)

    async def test_existing_roles_snapshot_old_grants_and_denials_only_once(self):
        original = self.path.read_bytes()
        policy.initialize_permissions(self.studio)
        self.assertEqual(self.path.read_bytes(), original)
        self.select("second")
        self.assertEqual(policy.permissions(), self.previous)
        res = await self.api.get("/tool-permissions?role_id=second")
        self.assertEqual(res.json(), {**self.previous.model_dump(), "role_id": "second", "role_name": "name-second"})
        changed = await self.api.post("/tool-permissions?role_id=second", json={"keyboard": False})
        self.assertEqual(changed.status_code, 200)
        self.assertFalse(changed.json()["research"])
        self.assertFalse(changed.json()["media"])
        self.assertFalse(policy.allowed("type_text"))
        self.assertEqual(self.path.read_bytes(), original)
        self.select(DEFAULT_ROLE)
        self.assertTrue(policy.allowed("type_text"))
        saved = await self.api.post("/tool-permissions", params={"role_id": DEFAULT_ROLE}, json={"clipboard": True})
        self.assertTrue(saved.json()["clipboard"])
        self.studio.profiles["later"] = None
        policy.initialize_permissions(self.studio)
        self.select("second")
        self.assertFalse(policy.permissions().keyboard)
        self.assertFalse(policy.permissions().clipboard)
        self.select("later")
        self.assertEqual(policy.permissions(), policy.Permissions())

    def test_empty_snapshot_does_not_inherit_future_grants(self):
        self.path.unlink()
        self.studio.profiles = {}
        policy.initialize_permissions(self.studio)
        self.path.write_text(self.previous.model_dump_json(), encoding="utf8")
        self.studio.profiles["second"] = None
        policy.initialize_permissions(self.studio)
        self.select("second")
        self.assertEqual(policy.permissions(), policy.Permissions())

    async def test_switch_and_unguarded_writes_rejected_without_changing_any_profile(self):
        policy.initialize_permissions(self.studio)
        old = self.path.read_bytes(), policy._role_file().read_bytes()
        self.select("second")
        for method, uid in [("GET", DEFAULT_ROLE), ("POST", DEFAULT_ROLE), ("POST", None)]:
            res = await self.api.request(method, "/tool-permissions",
                                         params={"role_id": uid} if uid else {}, json={"keyboard": False})
            self.assertEqual(res.status_code, 409)
        async with self.studio.lock:
            response = await self.api.post("/tool-permissions?role_id=second", json={"mouse": True})
            self.assertEqual(response.status_code, 409)
        self.assertEqual((self.path.read_bytes(), policy._role_file().read_bytes()), old)

    async def test_read_during_switch_does_not_return_stale_permissions(self):
        policy.initialize_permissions(self.studio)
        def load(_uid):
            self.select("second")
            return self.previous

        with patch.object(policy, "_read", side_effect=load):
            response = await self.api.get("/tool-permissions", params={"role_id": DEFAULT_ROLE})
        self.assertEqual(response.status_code, 409)
        self.assertNotIn("keyboard", response.json())

    async def test_outdated_bound_task_cannot_use_new_roles_grants(self):
        policy.initialize_permissions(self.studio)
        with bind_role(DEFAULT_ROLE):
            self.assertTrue(policy.allowed("type_text"))
            self.select("second")
            self.assertFalse(any(policy.permissions().model_dump().values()))
        # A worker outside a WebSocket follows the selected role.
        self.assertTrue(await asyncio.to_thread(policy.allowed, "type_text"))
        await self.api.post("/tool-permissions?role_id=second", json={"keyboard": False})
        self.assertFalse(await asyncio.to_thread(policy.allowed, "type_text"))
        self.assertTrue(policy.Permissions.model_validate_json(self.path.read_bytes()).keyboard)

    async def test_keyboard_grants_and_draft_revocation_are_role_local(self):
        policy.initialize_permissions(self.studio)
        def hold():
            grant = policy.keyboard_grant()
            draft = policy.TypingDraft("private fixture", "session", "history", 1, grant, 0)
            policy._held_drafts.add(draft)
            return draft

        owner = hold()
        self.select("second")
        other = hold()
        self.assertIsNot(owner.grant, other.grant)
        await self.api.post("/tool-permissions?role_id=second", json={"keyboard": False})
        await self.api.post("/tool-permissions?role_id=second", json={"keyboard": True})
        self.assertIsNot(other.grant, policy.keyboard_grant())
        self.assertEqual(other.original, "")
        self.select(DEFAULT_ROLE)
        self.assertIs(owner.grant, policy.keyboard_grant())
        self.assertTrue(owner.original)

    async def test_corrupt_settings_fail_closed_and_keep_other_records_intact(self):
        self.path.write_text("malformed", encoding="utf8")
        policy.initialize_permissions(self.studio)
        self.select("second")
        self.assertFalse(any(policy.permissions().model_dump().values()))
        policy._role_file().write_bytes(b"damaged")
        self.assertFalse(any(policy.permissions().model_dump().values()))
        result = await self.api.post("/tool-permissions?role_id=second", json={"keyboard": True})
        self.assertEqual(result.status_code, 500)
        self.assertEqual(policy._role_file().read_bytes(), b"damaged")
