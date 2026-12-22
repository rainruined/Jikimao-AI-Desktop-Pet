"""Role-safe voice selection. No actual model, downloads or microphone needed."""
from contextlib import ExitStack
from io import BytesIO
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch
import wave

from fastapi import FastAPI
import httpx

from jikimao_server.conversation_language import ConversationLanguage, save_language
from jikimao_server.jikimao_tap import _TAP_LINES, _spoken_reaction, warm_up
from jikimao_server.memory_scope import bind_role
from jikimao_server.tts import kokoro_en
from jikimao_server.tts.voice_router import VoiceChoice, VoiceRouter, Voicevox, voice_routes


def audio():
    stream = BytesIO()
    with wave.open(stream, "wb") as output:
        output.setparams((1, 2, 24000, 0, "NONE", ""))
        output.writeframes(b"\0\0" * 640)
    return stream.getvalue()


class TestEnglishVoice(IsolatedAsyncioTestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(TemporaryDirectory()))
        stack.enter_context(patch.dict(os.environ, {"JIKIMAO_MEMORY_DIR": str(self.root)}))
        stack.enter_context(patch.object(kokoro_en.TTSEngine, "generate_cache_file_name",
                                         return_value=str(self.root / "test.wav")))
        self.installed = stack.enter_context(patch.object(kokoro_en, "installed", return_value=True))
        self.render = stack.enter_context(patch.object(kokoro_en._worker, "render", return_value=audio()))
        with bind_role("second"):
            self.router = VoiceRouter(Voicevox(warmup=False))
        self.char = SimpleNamespace(conf_uid="second")
        self.context = SimpleNamespace(tts_engine=self.router, character_config=self.char)
        app = FastAPI()
        app.include_router(voice_routes(self.context))
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")
        self.addAsyncCleanup(self.client.aclose)
        self.choice = dict(provider="kokoro", language="en", voice="midnight", speed=1.1)

    async def test_known_offline_voices_only(self):
        response = await self.client.get("/voice/catalog?provider=kokoro")
        self.assertEqual([v["id"] for v in response.json()], ["midnight", "vale", "sol"])
        for change in [dict(language="ja"), dict(voice="unknown"), dict(model="x"), dict(cat=True)]:
            self.assertEqual((await self.client.post("/voice", json=self.choice | change)).status_code, 422)
        self.installed.return_value = False
        self.assertEqual(await self.router.catalog("kokoro"), [])
        self.assertEqual((await self.client.post("/voice", json=self.choice)).status_code, 503)
        self.assertFalse(self.router.path.exists())
        self.render.assert_not_called()

    async def test_preview_and_apply_persist_only_for_this_role(self):
        response = await self.client.post("/voice/preview?role_id=second&line=b", json=self.choice)
        self.assertEqual(response.content, audio())
        self.render.assert_called_once_with("midnight", kokoro_en.SAMPLES["b"], 1.1)
        self.assertFalse(self.router.path.exists())
        self.assertFalse((self.root / "test.wav").exists())
        response = await self.client.post("/voice?role_id=second", json=self.choice)
        self.assertEqual(response.status_code, 200)
        self.render.assert_called_with("midnight", kokoro_en.SAMPLES["a"], 1.1)
        with bind_role("second"):
            self.assertEqual(VoiceRouter(Voicevox(warmup=False)).snapshot().choice, VoiceChoice(**self.choice))
        self.assertFalse((self.root / "voice.local.json").exists())

    async def test_stale_role_does_not_render_or_write(self):
        for endpoint in ("/voice", "/voice/preview"):
            response = await self.client.post(endpoint + "?role_id=first", json=self.choice)
            self.assertEqual(response.status_code, 409)
        self.render.assert_not_called()

        def switch(*args):
            self.char.conf_uid = "first"
            return audio()

        self.render.side_effect = switch
        for endpoint in ("/voice", "/voice/preview"):
            self.char.conf_uid = "second"
            response = await self.client.post(endpoint + "?role_id=second", json=self.choice)
            self.assertEqual(response.status_code, 409)
        self.assertFalse(self.router.path.exists())
        self.assertNotEqual(self.router.snapshot().choice.provider, "kokoro")

    async def test_preload_only_when_role_and_voice_are_english(self):
        await self.router.apply(VoiceChoice(**self.choice))
        self.render.reset_mock()
        await warm_up(self.context, delay=0)
        self.render.assert_not_called()
        with bind_role("second"):
            save_language(ConversationLanguage(language="en"))
        await warm_up(self.context, delay=0)
        self.render.assert_called_once_with("midnight", "Fine.", 1.1)
        self.assertFalse((self.root / "test.wav").exists())

    async def test_local_touch_replies_do_not_cross_roles_or_accept_directives(self):
        path = self.root / "roles" / "second" / "tap_replies.local.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('{"en":{"head1":["My crown!"],"body1":["[action]"]}}', encoding="utf-8")
        with bind_role("second"):
            self.assertEqual(_spoken_reaction("en", "head1"), "My crown!")
            self.assertIn(_spoken_reaction("en", "body1"), _TAP_LINES["en"]["body1"])
            self.assertIn(_spoken_reaction("ko", "head1"), _TAP_LINES["ko"]["head1"])
        with bind_role("first"):
            self.assertIn(_spoken_reaction("en", "head1"), _TAP_LINES["en"]["head1"])
