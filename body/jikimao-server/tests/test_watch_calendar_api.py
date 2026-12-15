from types import SimpleNamespace as Obj
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

import httpx
from fastapi import FastAPI

from jikimao_server import watch_calendar
from jikimao_server.desktop_session import DesktopSession
from jikimao_server.memory_scope import current_role
from jikimao_server.watch_calendar_api import watch_calendar_routes


class WatchDesktopTests(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.cache = Obj(studio=object(), character_config=Obj(conf_uid="other"))
        app = FastAPI()
        app.include_router(watch_calendar_routes(self.cache))
        app.add_middleware(DesktopSession, secret="temporary")
        client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://local.test")
        self.client = client
        self.addAsyncCleanup(client.aclose)
        self.headers = {"X-Jikimao-Desktop": "temporary"}
        self.path = "/api/jkm/watch/calendar?start=2026-12-01&end=2026-12-31"

    async def test_diary_is_local_role_bound_and_rejects_stale_edits(self):
        from tempfile import TemporaryDirectory
        import os
        path = "/api/jkm/watch/diary"
        read = path + "?month=2024-02"
        note = dict(role="other", day="2024-02-29", text="去海边", previous="")
        with TemporaryDirectory() as testdir, patch.dict(os.environ, {"JIKIMAO_MEMORY_DIR": testdir}):
            async def save(**fields):
                return (await self.client.post(path, json={**note, **fields}, headers=self.headers)).status_code
            self.assertEqual((await self.client.post(path, json=note)).status_code, 403)
            self.assertEqual(await save(), 200)
            self.assertEqual(await save(text="旧草稿"), 409)
            response = await self.client.get(read, headers=self.headers)
            self.assertIn("no-store", response.headers["cache-control"])
            self.assertEqual(response.json()["notes"], {"2024-02-29":"去海边"})
            self.assertEqual(await save(day="2023-02-29"), 400)
            self.assertEqual(await save(day="9999-09-09"), 400)
            self.assertEqual(await save(text="x"*2001), 422)
            self.cache.character_config.conf_uid = "another"
            self.assertEqual(await save(previous="去海边"), 409)
            self.assertEqual((await self.client.get(read, headers=self.headers)).json()["notes"], {})
            self.cache.character_config.conf_uid = "other"
            self.assertEqual(await save(previous="去海边", text=""), 200)
            self.assertEqual((await self.client.get(read, headers=self.headers)).json()["notes"], {})

    async def test_no_external_or_inactive_role_queries(self):
        def lookup(*args, **kwargs):
            self.assertEqual(current_role(), "other")
            return {"days": []}
        with patch.object(watch_calendar, "browse_watch_days", side_effect=lookup) as lookup:
            self.assertEqual((await self.client.get(self.path)).status_code, 403)
            response = await self.client.get(self.path + "&role=abc", headers=self.headers)
            self.assertEqual(response.json(), {"days": []})
            self.assertIn("no-store", response.headers["cache-control"])
            self.cache.studio = None
            self.assertEqual((await self.client.get(self.path, headers=self.headers)).status_code, 403)
            lookup.assert_called_once()

    async def test_strict_range(self):
        for bad in ("2026-02-30", "2025-01-01", "2027-01-02", "1-1"):
            resp = await self.client.get(self.path.replace("2026-12-01", bad), headers=self.headers)
            self.assertEqual(resp.status_code, 400)

    async def test_switching_does_not_serve_previous_role_or_disclose_error(self):
        def change(*args, **kwargs):
            self.cache.character_config.conf_uid = "another"
            return {"days": ["not for a new character"]}
        for effect, code in ((change, 409), (OSError("not for a new character"), 503)):
            with patch.object(watch_calendar, "browse_watch_days", side_effect=effect):
                resp = await self.client.get(self.path, headers=self.headers)
            self.assertEqual(resp.status_code, code)
            self.assertNotIn("not for a new character", resp.text)
