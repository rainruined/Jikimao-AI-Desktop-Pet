"""Offline character boundaries during asynchronous history and gallery reads."""
import asyncio
from contextlib import ExitStack
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

from fastapi import FastAPI
import httpx

from jikimao_server import companion_images, jikimao_api as api
from jikimao_server.memory_scope import DEFAULT_ROLE


class RoleFeed(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        use = stack.enter_context
        self.studio = NS(owner=DEFAULT_ROLE, active=DEFAULT_ROLE, lock=asyncio.Lock())
        self.cache = NS(studio=self.studio, character_config=NS(conf_uid=DEFAULT_ROLE, character_name="Alpha"))
        self.history = use(patch.object(api, "get_history_list", return_value=[{"uid": "thread"}]))
        self.messages = use(patch.object(api, "get_recent_history", return_value=[{"role": "human", "content": "fixture"}]))
        self.gallery = use(patch.object(companion_images, "gallery_files", return_value=[]))
        app = FastAPI()
        app.include_router(api.init_jikimao_api_routes(self.cache))
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://fixture/api/jkm/")
        self.addAsyncCleanup(self.client.aclose)

    def switch(self):
        self.studio.active = "second"
        self.cache.character_config = NS(conf_uid="second", character_name="Beta")

    async def test_compatible_reads_report_owner_including_empty_results(self):
        response = await self.client.get("recent-messages?limit=21")
        self.assertEqual(response.json(), {"role_id": DEFAULT_ROLE, "history_uid": "thread",
                                           "messages": self.messages.return_value})
        self.messages.assert_called_once_with(DEFAULT_ROLE, "thread", limit=21)
        self.switch()
        self.history.return_value = []
        for route, key in [("recent-messages", "messages"), ("gallery", "images")]:
            response = await self.client.get(route, params={"role_id": "second"})
            self.assertEqual(response.json(), {"role_id": "second", key: []})
        self.gallery.assert_called_once_with("second")

    async def test_wrong_role_or_transition_never_starts_a_read(self):
        for route in ["recent-messages", "gallery"]:
            response = await self.client.get(route, params={"role_id": "second"})
            self.assertEqual(response.status_code, 409)
            async with self.studio.lock:
                self.assertEqual((await self.client.get(route)).status_code, 409)
        self.history.assert_not_called()
        self.gallery.assert_not_called()
        self.messages.assert_not_called()

    async def test_switch_during_history_index_stops_message_read(self):
        def load(_uid):
            self.switch()
            return [{"uid": "thread"}]

        self.history.side_effect = load
        response = await self.client.get("recent-messages")
        self.assertEqual(response.status_code, 409)
        self.messages.assert_not_called()

    async def test_switch_during_message_read_does_not_relabel_or_return_text(self):
        def load(*args, **kwargs):
            self.switch()
            return [{"role": "ai", "name": api.skins.OWNER_NAME, "content": "private fixture"}]

        self.messages.side_effect = load
        response = await self.client.get("recent-messages", params={"role_id": DEFAULT_ROLE})
        self.assertEqual(response.status_code, 409)
        self.assertNotIn("private fixture", response.text)

    async def test_switch_during_gallery_scan_never_returns_previous_owners_files(self):
        def scan(_uid):
            self.switch()
            return [NS(name="private.png", stat=lambda: NS(st_mtime=0, st_size=1))]

        self.gallery.side_effect = scan
        response = await self.client.get("gallery", params={"role_id": DEFAULT_ROLE})
        self.assertEqual(response.status_code, 409)
        self.assertNotIn("private.png", response.text)
