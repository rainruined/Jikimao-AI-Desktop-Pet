"""Offline ASGI checks for stale panels, role changes during synthesis and legacy clients."""
import asyncio
from contextlib import ExitStack
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch
from urllib.parse import quote

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
import httpx

from jikimao_server.jikimao_api import init_jikimao_api_routes
from jikimao_server.memory_scope import bind_role
from jikimao_server.tts import voice_router as voices


class VoiceRoleGuard(IsolatedAsyncioTestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(TemporaryDirectory()))
        stack.enter_context(patch.dict(os.environ, {
            "JIKIMAO_PORTABLE": "1", "JIKIMAO_MEMORY_DIR": str(self.root),
            "JIKIMAO_HISTORY_DIR": str(self.root / "history"),
        }))
        for module in (voices.local_sovits, voices.japanese_pack, *voices._ENGLISH.values()):
            stack.enter_context(patch.object(module, "catalog", return_value=[]))
        stack.enter_context(patch.object(voices.aivis_runtime, "personal_voices", return_value=[]))
        self.uid = "角色 1"
        self.query = {"role_id": self.uid}
        self.studio = NS(active=self.uid, lock=asyncio.Lock())
        raw = self.raw = voices.Voicevox(speaker=58, warmup=False)
        self.addCleanup(raw.close)
        with bind_role(self.uid):
            self.engine = voices.VoiceRouter(raw)
        self.choice = self.engine.default.model_dump()
        self.engine.sample = AsyncMock(return_value=(voices.ActiveVoice(self.engine.default, raw), b"sample"))
        self.engine.catalog = AsyncMock(return_value=[{"id": "58", "label": "Synthetic", "language": "ja"}])
        self.cache = NS(tts_engine=self.engine, character_config=NS(conf_uid=self.uid, tts_config=NS()),
                        studio=self.studio)
        app = FastAPI()
        app.add_middleware(CORSMiddleware, allow_origins=["null"], allow_methods=["*"], allow_headers=["*"])
        app.include_router(init_jikimao_api_routes(self.cache))
        self.api = httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                     base_url="http://fixture/api/jkm/", headers={"Origin": "null"})
        self.addAsyncCleanup(self.api.aclose)

    async def test_scoped_voice_preserves_payloads_and_exposes_encoded_id_to_electron(self):
        current = await self.api.get("voice", params=self.query)
        self.assertEqual(current.json()["role_id"], self.uid)
        catalog = await self.api.get("voice/catalog", params={**self.query, "provider": "voicevox"})
        self.assertEqual(catalog.json(), self.engine.catalog.return_value)
        preview = await self.api.post("voice/preview", params=self.query, json=self.choice)
        self.assertEqual(preview.content, b"sample")
        self.assertFalse(self.engine.path.exists())
        applied = await self.api.post("voice", params=self.query, json=self.choice)
        self.assertEqual(applied.json(), self.choice)
        self.assertTrue(self.engine.path.is_file())
        self.assertFalse((self.root / self.engine.path.name).exists())
        for response in (catalog, preview, applied):
            self.assertEqual(response.headers["access-control-allow-origin"], "null")
            self.assertIn("X-Jikimao-Role-Id", response.headers["access-control-expose-headers"])
            self.assertEqual(response.headers["x-jikimao-role-id"], quote(self.uid, safe=""))
            self.assertEqual(response.headers["cache-control"], "no-store")

    async def test_voice_settings_read_only_this_roles_reply_language_without_enabling_speech(self):
        initial = await self.api.get("voice", params=self.query)
        self.assertEqual(initial.json()["reply_language"], "default")
        self.assertFalse(self.engine.path.parent.exists())
        saved = await self.api.post("conversation-language", json={**self.query, "language": "ko-en"})
        self.assertEqual(saved.status_code, 200)
        with bind_role("other"):
            current = await self.api.get("voice", params=self.query)
        self.assertEqual(current.json()["reply_language"], "ko-en")
        self.assertFalse(current.json()["enabled"])
        self.assertFalse(self.engine.path.exists())
        self.engine.sample.assert_not_called()
        self.engine.catalog.assert_not_called()

    async def test_role_changed_during_language_read_drops_the_entire_voice_response(self):
        def switch():
            self.studio.active = "other"
            return NS(language="en-ko")
        with patch.object(voices, "read_language", side_effect=switch):
            response = await self.api.get("voice", params=self.query)
        self.assertEqual(response.status_code, 409)
        self.assertNotIn("reply_language", response.json())
        self.assertNotIn("current", response.json())

    async def test_caption_mode_keeps_the_voice_for_this_role_without_building_or_playing_on_reload(self):
        choice = voices.VoiceChoice(provider="edge", voice="en-US-JennyNeural", language="en", speed=1.17)
        self.engine.sample.return_value = voices.ActiveVoice(choice, self.raw), b"sample"
        data = choice.model_dump()
        applied = await self.api.post("voice", params=self.query, json=data)
        self.assertEqual(applied.json(), data)
        self.engine.sample.reset_mock()
        with bind_role("other"):
            other = voices.VoiceRouter(self.raw)
            other.path.parent.mkdir(parents=True, exist_ok=True)
            other.path.write_text(other.default.model_dump_json(), encoding="utf-8")
            muted = await self.api.post("voice/captions", params=self.query, json=data)
        self.assertEqual(muted.headers["x-jikimao-role-id"], quote(self.uid, safe=""))
        self.assertEqual(muted.json(), {"enabled": False, "muted": True, "current": data})
        self.assertEqual(self.engine.voice_id, "captions-only")
        self.engine.sample.assert_not_called()
        with patch.object(voices.VoiceRouter, "build", side_effect=AssertionError) as build:
            for portable in ("0", "1"):
                with patch.dict(os.environ, {"JIKIMAO_PORTABLE": portable}), bind_role(self.uid):
                    reloaded = self.cache.tts_engine = voices.VoiceRouter(self.raw)
                    self.assertEqual(reloaded.language, "captions")
                    self.assertIsNone(await reloaded.async_generate_audio("silent"))
                    payload = (await self.api.get("voice", params=self.query)).json()
                    self.assertTrue(payload["muted"])
                    self.assertFalse(payload["enabled"])
                    self.assertEqual(payload["current"], data)
            build.assert_not_called()
        with bind_role("other"):
            self.assertTrue(voices.VoiceRouter(self.raw).snapshot().enabled)
        reloaded.sample = self.engine.sample
        restored = await self.api.post("voice", params=self.query, json=data)
        reloaded.sample.assert_awaited_once_with(choice)
        self.assertEqual(restored.json(), data)
        self.assertTrue(reloaded.snapshot().enabled)
        self.assertFalse(reloaded.muted)
        self.assertEqual(voices.VoiceChoice.model_validate_json(reloaded.path.read_bytes()), choice)
        self.assertEqual(other.path.read_text(encoding="utf-8"), other.default.model_dump_json())

    async def test_caption_mode_rejects_stale_or_unsaved_choices_and_keeps_voice_on_failure(self):
        async def mute(data):
            return await self.api.post("voice/captions", params=self.query, json=data)
        self.assertEqual((await mute(self.choice)).status_code, 412)
        self.assertFalse(self.engine.path.exists())
        await self.api.post("voice", params=self.query, json=self.choice)
        before = self.engine.path.read_bytes()
        self.assertEqual((await mute({**self.choice, "speed": 1.31})).status_code, 412)
        async with self.studio.lock:
            self.assertEqual((await mute(self.choice)).status_code, 409)
        with patch.object(voices, "atomic_write", side_effect=OSError):
            self.assertEqual((await mute(self.choice)).status_code, 503)
        self.cache.studio = None
        self.assertEqual((await mute(self.choice)).status_code, 409)
        self.assertEqual(self.engine.path.read_bytes(), before)
        self.assertTrue(self.engine.snapshot().enabled)
        self.assertFalse(self.engine.muted)

    async def test_caption_commit_rechecks_role_after_waiting_for_an_existing_save(self):
        await self.api.post("voice", params=self.query, json=self.choice)
        before = self.engine.path.read_bytes()
        entered = asyncio.Event()
        commit = self.engine.captions_only

        async def waiting(*args, **kwargs):
            entered.set()
            return await commit(*args, **kwargs)

        with patch.object(self.engine, "captions_only", new=waiting):
            async with self.engine._lock:
                pending = asyncio.create_task(self.api.post("voice/captions", params=self.query, json=self.choice))
                await asyncio.wait_for(entered.wait(), timeout=2)
                self.studio.active = self.cache.character_config.conf_uid = "another"
            self.assertEqual((await pending).status_code, 409)
        self.assertEqual(self.engine.path.read_bytes(), before)
        self.assertTrue(self.engine.snapshot().enabled)

    async def test_unbound_and_stale_writes_never_reach_an_engine(self):
        for endpoint in ("voice", "voice/preview", "voice/captions"):
            for params in ({}, {"role_id": ""}, {"role_id": "other"}):
                response = await self.api.post(endpoint, params=params, json=self.choice)
                self.assertEqual(response.status_code, 409)
        self.assertEqual((await self.api.post("voice-speaker", json={"speaker": 2})).status_code, 409)
        self.assertEqual((await self.api.get("voice", params={"role_id": "other"})).status_code, 409)
        params = {"provider": "voicevox", "role_id": "other"}
        self.assertEqual((await self.api.get("voice/catalog", params=params)).status_code, 409)
        self.engine.sample.assert_not_called()
        self.engine.catalog.assert_not_called()
        self.assertFalse(self.engine.path.exists())

    async def test_old_engine_cannot_be_used_for_a_new_role(self):
        self.cache.character_config.conf_uid = self.studio.active = "other"
        other = {"role_id": "other"}
        self.assertEqual((await self.api.get("voice", params=other)).status_code, 409)
        self.assertEqual((await self.api.post("voice", params=other, json=self.choice)).status_code, 409)
        self.engine.sample.assert_not_called()

    async def test_switch_during_request_discards_catalog_sample_and_pending_save(self):
        async def switch(*args, **kwargs):
            self.cache.character_config.conf_uid = self.studio.active = "other"
            return self.engine.sample.return_value
        self.engine.sample.side_effect = switch
        self.engine.catalog.side_effect = switch
        for path in ("voice/catalog", "voice/preview", "voice"):
            self.cache.character_config.conf_uid = self.studio.active = self.uid
            if path.endswith("catalog"):
                response = await self.api.get(path, params={**self.query, "provider": "voicevox"})
            else:
                response = await self.api.post(path, params=self.query, json=self.choice)
            self.assertEqual(response.status_code, 409)
            self.assertNotIn(b"sample", response.content)
        self.assertFalse(self.engine.path.exists())
        self.assertFalse(self.engine.snapshot().enabled)

    async def test_voice_writes_and_language_changes_check_the_studio_lock(self):
        body = {**self.query, "language": "ko-en"}
        async with self.studio.lock:
            self.assertEqual((await self.api.get("voice", params=self.query)).status_code, 409)
            self.assertEqual((await self.api.post("voice", params=self.query, json=self.choice)).status_code, 409)
            self.assertEqual((await self.api.get("conversation-language", params=self.query)).status_code, 409)
            self.assertEqual((await self.api.post("conversation-language", json=body)).status_code, 409)
        self.engine.sample.assert_not_called()
        for params, data in ((self.query, {"language": "en"}), ({"role_id": "other"}, body),
                             (self.query, {"role_id": "other", "language": "en"})):
            result = await self.api.post("conversation-language", params=params, json=data)
            self.assertEqual(result.status_code, 409)
        wrong = await self.api.get("conversation-language", params={"role_id": "other"})
        self.assertEqual(wrong.status_code, 409)
        result = await self.api.post("conversation-language", params=self.query, json=body)
        self.assertEqual(result.json(), body)
        self.assertEqual((await self.api.get("conversation-language", params=self.query)).json(), body)
        self.assertTrue((self.engine.path.parent / "conversation_language.local.json").exists())
        self.assertFalse((self.root / "conversation_language.local.json").exists())

    async def test_legacy_without_studio_can_still_select_a_speaker(self):
        self.cache.studio = None
        self.cache.tts_engine = NS(speaker=58)
        response = await self.api.post("voice-speaker", json={"speaker": 2})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.cache.tts_engine.speaker, 2)
        legacy = await self.api.get("conversation-language")
        self.assertEqual(legacy.json(), {"language": "default"})
        scoped = await self.api.get("conversation-language", params=self.query)
        self.assertEqual(scoped.json(), {**self.query, "language": "default"})
