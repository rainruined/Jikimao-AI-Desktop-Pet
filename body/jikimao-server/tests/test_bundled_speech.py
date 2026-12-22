"""Installer voice routing with a fake local inventory, PCM pipe and in-process ASGI app."""
import asyncio
from contextlib import ExitStack
from io import BytesIO
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
import unittest
from unittest.mock import AsyncMock, Mock, patch
import wave

from fastapi import FastAPI
import httpx

from jikimao_server import conversation_language as language, jikimao_tts_prefetch as speech
from jikimao_server.jikimao_api import init_jikimao_api_routes
from jikimao_server.memory_scope import DEFAULT_ROLE, bind_role
from jikimao_server.role_studio import GROK_ID, RoleStudio
from jikimao_server.tts import bundled_speech as pack, voice_router as voices


def sample():
    buf = BytesIO()
    with wave.open(buf, "wb") as wav:
        wav.setparams((1, 2, 24000, 0, "NONE", ""))
        wav.writeframes(b"\x02\x00" * 80)
    return buf.getvalue()


class BundledSpeech(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(TemporaryDirectory()))
        stack.enter_context(patch.dict(os.environ, {
            "JIKIMAO_PORTABLE": "1", "JIKIMAO_MEMORY_DIR": str(self.root / "memory"),
            "JIKIMAO_HISTORY_DIR": str(self.root / "history"),
        }))
        stack.enter_context(patch.object(language, "_defaults", {}))
        self.installed = stack.enter_context(patch.object(pack, "_installed", return_value=tuple(pack.VOICES)))
        self.render = stack.enter_context(patch.object(pack._worker, "render", return_value=sample()))
        self.start = stack.enter_context(patch.object(pack._worker, "_start", side_effect=AssertionError))
        stack.enter_context(patch.object(pack.TTSEngine, "generate_cache_file_name",
                                         side_effect=lambda name, ext: str(self.root / f"{name}.{ext}")))
        self.net = Mock(side_effect=AssertionError("Unexpected voice connection"))
        stack.enter_context(patch.object(httpx.HTTPTransport, "handle_request", self.net))
        stack.enter_context(patch.object(httpx.AsyncHTTPTransport, "handle_async_request", self.net))
        for module in (voices.local_sovits, voices.japanese_pack, voices.kokoro_en,
                       voices.pocket_en, voices.qwen_design):
            stack.enter_context(patch.object(module, "catalog", return_value=[]))
        stack.enter_context(patch.object(voices.aivis_runtime, "personal_voices", return_value=[]))
        self.original = Mock(speaker=58, speed_scale=1.03, async_generate_audio=AsyncMock(side_effect=AssertionError))
        studio = NS(lock=asyncio.Lock(), builtin_roles={GROK_ID}, connections=NS(presets={}), install_language="zh")
        RoleStudio._publish_presets(studio)
        self.ctx = NS(studio=studio, character_config=NS())
        self.switch(DEFAULT_ROLE)
        app = FastAPI()
        app.include_router(init_jikimao_api_routes(self.ctx))
        self.api = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://fixture/api/jkm/")
        self.addAsyncCleanup(self.api.aclose)

    def tearDown(self):
        self.original.async_generate_audio.assert_not_awaited()
        self.original.generate_audio.assert_not_called()
        self.net.assert_not_called()
        self.start.assert_not_called()
        self.assertFalse(list(self.root.glob("*.wav")))

    def switch(self, uid):
        self.ctx.studio.active = self.ctx.character_config.conf_uid = uid
        with bind_role(uid):
            self.ctx.tts_engine = voices.VoiceRouter(self.original)
        return self.ctx.tts_engine

    async def change_language(self, code):
        body = {"role_id": self.ctx.studio.active, "language": code}
        response = await self.api.post("conversation-language", json=body)
        self.assertEqual(response.status_code, 200)
        preset = "en-zh" if body["role_id"] == GROK_ID else "default"
        self.assertEqual(response.json(), {**body, "default_language": preset})

    def assert_automatic(self, code, name, speed=1.0):
        router = self.ctx.tts_engine
        active = router.snapshot()
        self.assertTrue(router.builtin_default)
        self.assertFalse(router.muted)
        self.assertFalse(router.path.exists())
        self.assertTrue(active.enabled)
        self.assertEqual(active.choice.provider, "bundled")
        self.assertEqual(active.language, code)
        self.assertEqual(active.choice.voice, name)
        self.assertEqual(active.choice.speed, speed)
        self.assertIsInstance(active.engine, pack.TTSEngine)
        self.assertEqual(active.engine.voice, active.choice.voice)
        self.assertEqual(active.engine.speed, active.choice.speed)

    async def test_installed_presets_and_settings_reads_do_not_start_speech(self):
        router = self.ctx.tts_engine
        self.assert_automatic("ja", "vv_bii_58", 1.05)
        settings = (await self.api.get("voice")).json()
        rows = (await self.api.get("voice/catalog", params={"provider": "bundled"})).json()
        self.assertTrue(settings["builtin_default"])
        self.assertEqual(settings["reply_language"], "default")
        self.assertEqual(settings["current"], router.snapshot().choice.model_dump())
        self.assertEqual(settings["bundled"], rows)
        self.assertEqual(len(rows), len(pack.VOICES))
        self.assertTrue(all(row["installed"] and row["label"] for row in rows))
        self.assertEqual({row["id"]: row["language"] for row in rows},
                         {name: meta[0] for name, meta in pack.VOICES.items()})
        self.assertIsNone(await router.async_generate_audio("  "))
        self.render.assert_not_called()

    async def test_only_the_original_cat_gets_faster_japanese_and_render_is_lazy(self):
        for role, speed in ((DEFAULT_ROLE, 1.05), ("imported", 1.0)):
            with self.subTest(role=role):
                router = self.switch(role)
                self.assert_automatic("ja", "vv_bii_58", speed)
                self.render.assert_not_called()
                path = await router.async_generate_audio("おはよう！")
                try:
                    self.assertEqual(Path(path).read_bytes(), sample())
                    self.render.assert_called_once_with("vv_bii_58", "おはよう！", speed)
                finally:
                    router.remove_file(path)
                self.render.reset_mock()

    async def test_role_language_drives_live_and_restarted_defaults_without_remote_fallback(self):
        router = self.switch(GROK_ID)
        self.assert_automatic("en", "qwen_brat")
        self.assertEqual((await self.api.get("voice")).json()["reply_language"], "en-zh")
        with language.language_turn(GROK_ID), speech.SpeechTurn(router).bind() as pinned:
            self.assertEqual(speech.spoken_line("Hello!\n你好！"), "Hello!")
            await self.change_language("zh-en")
            self.assert_automatic("zh", "zf_xiaoxiao")
            self.assertEqual(pinned.engine.language, "en")
        self.switch(GROK_ID)
        self.assert_automatic("zh", "zf_xiaoxiao")
        await self.change_language("zh")
        self.assert_automatic("zh", "zf_xiaoxiao")
        for code in ("ko", "ko-en"):
            await self.change_language(code)
            for router in (self.ctx.tts_engine, self.switch(GROK_ID)):
                self.assertTrue(router.builtin_default)
                self.assertFalse(router.snapshot().enabled)
                self.assertIsNone(await router.async_generate_audio("안녕하세요"))
                self.assertFalse(router.path.exists())
        await self.change_language("en-zh")
        self.assert_automatic("en", "qwen_brat")
        await self.change_language("ja-en")
        self.assert_automatic("ja", "vv_bii_58")
        self.switch(DEFAULT_ROLE)
        self.assert_automatic("ja", "vv_bii_58", 1.05)
        self.render.assert_not_called()

    async def test_preview_or_worker_failure_cannot_commit_a_voice(self):
        router = self.ctx.tts_engine
        current = router.snapshot()
        body = {"provider": "bundled", "voice": "af_nova", "language": "en"}
        params = {"role_id": DEFAULT_ROLE}
        preview = await self.api.post("voice/preview", params=params, json=body)
        self.assertEqual(preview.content, sample())
        self.assertEqual(self.render.call_count, 1)
        self.assertIs(current, router.snapshot())
        self.assertFalse(router.path.exists())
        self.render.side_effect = RuntimeError("Speech not ready")
        apply = await self.api.post("voice", params=params, json=body)
        self.assertEqual(apply.status_code, 503)
        self.assertIs(current, router.snapshot())
        self.assertTrue(router.builtin_default)
        self.assertFalse(router.path.exists())

    async def test_legacy_saved_default_is_still_explicit_and_invalid_settings_stay_silent(self):
        router = self.ctx.tts_engine
        router.path.parent.mkdir(parents=True, exist_ok=True)
        router.path.write_text(router.default.model_dump_json(), encoding="utf-8")
        saved = self.switch(DEFAULT_ROLE)
        self.assertFalse(saved.builtin_default)
        self.assertIs(saved.snapshot().engine, self.original)
        await self.change_language("zh")
        self.assertEqual(saved.snapshot().choice, router.default)
        router.path.write_text("{broken", encoding="utf-8")
        damaged = self.switch(DEFAULT_ROLE)
        self.assertFalse(damaged.builtin_default)
        self.assertFalse(damaged.snapshot().enabled)
        await self.change_language("ja")
        self.assertIsNone(await damaged.async_generate_audio("こんにちは"))
        self.assertEqual(router.path.read_text(encoding="utf-8"), "{broken")
        self.render.assert_not_called()

    async def test_explicit_choice_and_mute_survive_restart_and_are_role_local(self):
        cat = self.ctx.tts_engine
        choice = voices.VoiceChoice(provider="bundled", language="ja", voice="jf_tebukuro", speed=0.93)
        response = await self.api.post("voice", params={"role_id": DEFAULT_ROLE}, json=choice.model_dump())
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), choice.model_dump())
        self.assertEqual(self.render.call_count, 1)
        name, phrase, speed = self.render.call_args.args
        self.assertEqual((name, speed), ("jf_tebukuro", 0.93))
        self.assertRegex(phrase, "[ぁ-ん]")
        await self.change_language("zh")
        self.assertFalse(cat.builtin_default)
        self.assertEqual(cat.snapshot().choice, choice)
        grok = self.switch(GROK_ID)
        self.assertNotEqual(grok.path, cat.path)
        automatic = grok.snapshot().choice
        muted = await self.api.post("voice/captions", params={"role_id": GROK_ID}, json=automatic.model_dump())
        self.assertEqual(muted.status_code, 200)
        await self.change_language("ja")
        for router in (grok, self.switch(GROK_ID)):
            self.assertTrue(router.muted)
            self.assertFalse(router.builtin_default)
            self.assertFalse(router.snapshot().enabled)
            self.assertEqual(router.snapshot().choice, automatic)
            self.assertIsNone(await router.async_generate_audio("テスト"))
        restarted = self.switch(DEFAULT_ROLE)
        self.assertFalse(restarted.builtin_default)
        self.assertTrue(restarted.snapshot().enabled)
        self.assertEqual(restarted.snapshot().choice, choice)
        stale = await self.api.post("voice", params={"role_id": GROK_ID}, json=automatic.model_dump())
        self.assertEqual(stale.status_code, 409)
        self.assertEqual(self.render.call_count, 1)

    async def test_trial_clips_match_only_exact_lines_style_and_rate(self):
        from jikimao_server.desktop_preview import preview_reply
        from jikimao_server.tts.qwen_design import SAMPLES

        folder = self.root / "models" / "tts" / "brat"
        folder.mkdir(parents=True)
        sources = Path(__file__).resolve().parents[3] / "tools/windows/samples"
        with patch.object(pack, "BANK", folder.parent):
            greeting = preview_reply("Hello!", "en-zh")[0]
            self.assertIn(greeting, pack._DEMOS)
            self.assertIn(SAMPLES["a"], pack._DEMOS)
            for line, (name, _) in pack._DEMOS.items():
                expected = (sources / name).read_bytes()
                (folder / name).write_bytes(expected)
                self.assertEqual(pack._demo("qwen_brat", line, 1.0), expected)
                self.assertIsNone(pack._demo("qwen_brat", line + " extra", 1.0))
                self.assertIsNone(pack._demo("qwen_brat", line, 1.1))
                self.assertIsNone(pack._demo("af_bella", line, 1.0))
                (folder / name).write_bytes(b"wrong clip")
                self.assertIsNone(pack._demo("qwen_brat", line, 1.0))

    async def test_restore_automatic_is_scoped_and_persists(self):
        cat = self.ctx.tts_engine
        selected = cat.snapshot().choice.model_dump()
        muted = await self.api.post("voice/captions", params={"role_id": DEFAULT_ROLE}, json=selected)
        self.assertEqual(muted.status_code, 200)
        self.assertTrue(cat.path.exists())
        self.switch(GROK_ID)
        self.assertEqual((await self.api.post("voice/automatic", params={"role_id": DEFAULT_ROLE})).status_code, 409)
        self.assertTrue(cat.path.exists())
        self.switch(DEFAULT_ROLE)
        await self.change_language("ko")
        self.assertIsNone((await self.api.get("voice")).json()["automatic_voice"])
        self.assertEqual((await self.api.post("voice/automatic", params={"role_id": DEFAULT_ROLE})).status_code, 412)
        self.assertTrue(cat.path.exists())
        await self.change_language("zh")
        recommended = (await self.api.get("voice")).json()["automatic_voice"]
        self.assertEqual(recommended["voice"], "zf_xiaoxiao")
        self.assertEqual((await self.api.post("voice/automatic")).status_code, 409)
        restored = await self.api.post("voice/automatic", params={"role_id": DEFAULT_ROLE})
        self.assertEqual(restored.status_code, 200)
        self.assertEqual(restored.headers["X-Jikimao-Role-Id"], DEFAULT_ROLE)
        self.assertEqual(restored.json(), {"current": recommended, "enabled": True, "muted": False, "builtin_default": True})
        self.assertFalse(cat.path.exists())
        self.switch(DEFAULT_ROLE)
        self.assert_automatic("zh", "zf_xiaoxiao")
        await self.change_language("en-zh")
        self.assert_automatic("en", "af_bella")
        self.switch(GROK_ID)
        self.assert_automatic("en", "qwen_brat")
        self.render.assert_not_called()

    async def test_failure_to_reset_keeps_manual_voice(self):
        router = self.switch(GROK_ID)
        selected = router.snapshot().choice.model_dump()
        await self.api.post("voice/captions", params={"role_id": GROK_ID}, json=selected)
        before = router.path.read_bytes()
        with patch.object(Path, "unlink", side_effect=OSError):
            result = await self.api.post("voice/automatic", params={"role_id": GROK_ID})
        self.assertEqual(result.status_code, 503)
        self.assertTrue(router.muted)
        self.assertFalse(router.builtin_default)
        self.assertEqual(before, router.path.read_bytes())
        self.render.assert_not_called()

    async def test_missing_design_pack_prefers_a_local_english_voice(self):
        self.installed.return_value = ("vv_bii_58", "af_bella")
        self.switch(GROK_ID)
        self.assert_automatic("en", "af_bella")
        self.render.assert_not_called()

    async def test_unknown_or_unavailable_presets_never_reach_the_worker(self):
        before = self.ctx.tts_engine.snapshot()
        params = {"role_id": DEFAULT_ROLE}
        valid = {"provider": "bundled", "language": "en", "voice": "af_bella"}
        for bad in ({"voice": "../af_bella"}, {"voice": "af_unknown"}, {"name": "af_bella"},
                    {"language": "zh"}, {"language": "ko"}, {"language": "en-zh"},
                    {"voice": "vv_bii_58"}, {"voice": "vv_bii_59", "language": "ja"},
                    {"model": "external"}, {"speed": 1.5}):
            for path in ("voice", "voice/preview"):
                with self.subTest(path=path, update=bad):
                    response = await self.api.post(path, params=params, json={**valid, **bad})
                    self.assertEqual(response.status_code, 422)
        self.installed.return_value = ("jf_alpha",)
        missing = await self.api.post("voice", params=params, json=valid)
        self.assertEqual(missing.status_code, 503)
        self.assertIs(self.ctx.tts_engine.snapshot(), before)
        self.assertFalse(self.ctx.tts_engine.path.exists())
        with self.assertRaises(ValueError):
            pack.TTSEngine("af_bella")
        with self.assertRaises(ValueError):
            before.engine.generate_audio("a" * 2001)
        self.assertFalse(self.switch(GROK_ID).snapshot().enabled)
        self.render.assert_not_called()
