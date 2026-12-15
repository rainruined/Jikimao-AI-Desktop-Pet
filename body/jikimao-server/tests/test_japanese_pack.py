"""Synthetic fixtures only. No model, network connection or live user settings required."""
from contextlib import ExitStack
from io import BytesIO
import hashlib
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch
import wave

from fastapi import FastAPI
import httpx
from pydantic import ValidationError

from jikimao_server import jikimao_tap as tap
from jikimao_server.tts import japanese_pack as pack
from jikimao_server.tts.japanese_bank import SAMPLES, VOICES, pack_file, verify
from jikimao_server.tts.tts_interface import TTSInterface
from jikimao_server.tts.voice_router import VoiceChoice, VoiceRouter, Voicevox, voice_routes


def pcm(level):
    out = BytesIO()
    with wave.open(out, "wb") as w:
        w.setparams((1, 2, 16000, 0, "NONE", "NONE"))
        w.writeframes(bytes([0, level]) * 2000)
    return out.getvalue()


class JapaneseVoiceTests(IsolatedAsyncioTestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.tmp = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.assets = self.tmp / "pack"
        (self.assets / "samples").mkdir(parents=True)
        self.manifest = self.assets / "voices.json"
        self.manifest.write_text(json.dumps([{"id": key} for key in VOICES]), "utf-8")
        stack.enter_context(patch.dict(os.environ, {
            "JIKIMAO_JAPANESE_VOICES": str(self.assets), "JIKIMAO_MEMORY_DIR": str(self.tmp / "role"),
            "JIKIMAO_AIVIS_HOME": str(self.tmp / "runtime"),
        }))
        stack.enter_context(patch.object(TTSInterface, "generate_cache_file_name",
            side_effect=lambda name, ext: str(self.tmp / f"{name}.{ext}")))
        self.installed = stack.enter_context(patch.object(pack, "_installed", return_value=True))
        self.synth = stack.enter_context(patch.object(pack._worker, "render", return_value=pcm(10)))
        self.router = VoiceRouter(Voicevox(speaker=58, warmup=False))
        self.app = FastAPI()
        self.app.include_router(voice_routes(SimpleNamespace(tts_engine=self.router)))
        self.request = {"provider": "japanese", "language": "ja", "voice": "kono"}

    def client(self):
        return httpx.AsyncClient(base_url="http://fixture", transport=httpx.ASGITransport(app=self.app))

    async def test_pack_is_optional_and_never_supplies_commands_or_paths(self):
        self.manifest.unlink()
        self.assertEqual(pack.catalog(), [])
        self.manifest.write_text("{bad", "utf-8")
        self.assertEqual(pack.catalog(), [])
        self.manifest.write_text(json.dumps([
            {"id": "unknown"}, {"id": "moe", "modelPath": "arbitrary", "speakerId": 9, "label": "fake"},
            {"id": "moe", "samples": ["../outside"]}, {"id": ["kono"]},
        ]), "utf-8")
        async with self.client() as c:
            result = await c.get("/voice/catalog?provider=japanese")
            self.assertEqual([x["id"] for x in result.json()], ["moe"])
            self.assertNotIn("arbitrary", result.text)
            self.assertNotIn("fake", result.text)
            self.assertNotIn(str(self.tmp), result.text)
            self.assertEqual(result.json()[0]["label"], "もえ")
        self.synth.assert_not_called()
        with self.assertRaises(ValueError):
            pack_file(self.assets, "../outside")
        with self.assertRaises(ValueError):
            verify(self.manifest, "0" * 64)
        verify(self.manifest, hashlib.sha256(self.manifest.read_bytes()).hexdigest())

    async def test_only_japanese_female_presets_and_fixed_lines(self):
        self.assertEqual(len(VOICES), 15)
        self.assertEqual(len({v.speaker_uuid for v in VOICES.values()}), len(VOICES))
        for change in [dict(language="zh"), dict(voice="11"), dict(voice="unknown"),
                       dict(model="foo"), dict(expressive=True), dict(cat=True), dict(conversational=True)]:
            with self.assertRaises(ValidationError):
                VoiceChoice(**{**self.request, **change})
        async with self.client() as c:
            self.assertEqual((await c.post("/voice/preview?line=c", json=self.request)).status_code, 422)
            self.assertEqual((await c.post("/voice/preview", json={**self.request, "text": "arbitrary"})).status_code, 422)
        self.synth.assert_not_called()

    async def test_aivis_normal_presets_are_opt_in_and_preview_without_applying(self):
        expected = {"kanon": ("花音", 1325133120), "sakurane": ("桜音", 376644064),
                    "shiroka": ("雪降白華", 39609888)}
        initial = self.router.snapshot()
        for key, (label, speaker) in expected.items():
            self.manifest.write_text(json.dumps([{"id": key}]), "utf-8")
            async with self.client() as client:
                choices = (await client.get("/voice/catalog?provider=japanese")).json()
                self.assertEqual([(v["id"], v["label"]) for v in choices], [(key, label)])
                voice = VOICES[key]
                self.assertEqual((voice.engine, voice.speaker, voice.local_id), ("AivisSpeech", speaker, 0))
                self.assertRegex(voice.sha256, r"^[0-9a-f]{64}$")
                self.assertIn(label, voice.credit)
                request = {**self.request, "voice": key, "speed": 1.05}
                reply = await client.post("/voice/preview?line=b", json=request)
                self.assertEqual(reply.content, pcm(10))
                self.synth.assert_called_with(key, SAMPLES["b"], 1.05)
                self.assertIs(initial, self.router.snapshot())
                self.assertFalse(self.router.path.exists())

    async def test_two_previews_do_not_mutate_or_validate_a_voice(self):
        initial = self.router.snapshot()
        async with self.client() as c:
            for voice in VOICES:
                for letter, level in [("a", 4), ("b", 7)]:
                    path = self.assets / "samples" / f"{voice}-{letter}.wav"
                    path.write_bytes(pcm(level))
                    result = await c.post("/voice/preview", params={"line": letter},
                                          json={**self.request, "voice": voice})
                    self.assertEqual(result.content, pcm(level), voice)
                    self.assertEqual(result.headers["cache-control"], "no-store")
            self.synth.assert_not_called()
            self.synth.return_value = pcm(0)
            result = await c.post("/voice", json=self.request)
            self.assertEqual(result.status_code, 503)
            self.synth.side_effect = RuntimeError("private-user-text")
            result = await c.post("/voice", json=self.request)
            self.assertEqual(result.status_code, 503)
            self.assertNotIn("private-user-text", result.text)
        self.assertIs(initial, self.router.snapshot())
        self.assertFalse(self.router.path.exists())

    async def test_changed_speed_and_missing_or_corrupt_sample_synthesize_locally(self):
        path = self.assets / "samples/kono-b.wav"
        async with self.client() as c:
            for bad in [None, b"RIFF", pcm(0)]:
                if bad:
                    path.write_bytes(bad)
                r = await c.post("/voice/preview?line=b", json=self.request)
                self.assertEqual(r.content, pcm(10))
                self.synth.assert_called_with("kono", SAMPLES["b"], 1.0)
            path.write_bytes(pcm(4))
            r = await c.post("/voice/preview?line=b", json={**self.request, "speed": 1.15})
            self.assertEqual(r.content, pcm(10))
            self.synth.assert_called_with("kono", SAMPLES["b"], 1.15)
        self.assertFalse(self.router.path.exists())
        self.assertFalse(list(self.tmp.glob("*.wav")))

    async def test_apply_snapshots_and_touch_signatures_survive_role_reload(self):
        old = self.router.snapshot()
        original_sig = tap.voice_sig(self.router)
        active = VoiceChoice(**self.request)
        await self.router.apply(active)
        self.synth.assert_called_once()
        self.assertEqual(old.choice, self.router.default)
        self.assertEqual(VoiceRouter(Voicevox(warmup=False)).snapshot().choice, active)
        selected_sig = tap.voice_sig(self.router)
        self.assertNotEqual(original_sig, selected_sig)
        frozen = self.router.snapshot()
        saved = self.router.path.read_bytes()
        self.installed.return_value = False
        with self.assertRaises(ValueError):
            await self.router.apply(active.model_copy(update={"voice": "lida"}))
        self.assertEqual(self.router.path.read_bytes(), saved)
        self.installed.return_value = True
        await self.router.apply(active.model_copy(update={"voice": "alpha"}))
        self.assertNotEqual(selected_sig, tap.voice_sig(self.router))
        output = await frozen.async_generate_audio("もう一話だけ。")
        self.synth.assert_called_with("kono", "もう一話だけ。", 1.0)
        frozen.remove_file(output)

    async def test_voicevox_checks_loopback_identity_before_transmitting_text(self):
        with self.assertRaises(ValueError):
            pack.build("iltan", 1, "https://example.com")
        calls = []
        uuid = "mismatch"

        def request(req):
            calls.append(req.url.path)
            if req.url.path == "/speakers":
                return httpx.Response(200, json=[dict(speaker_uuid=uuid, styles=[{"id": 0}])])
            if req.url.path == "/audio_query":
                return httpx.Response(200, json={})
            self.assertEqual(req.url.params["speaker"], "0")
            self.assertEqual(req.url.params["enable_interrogative_upspeak"], "false")
            self.assertEqual(json.loads(req.content)["pitchScale"], 0)
            return httpx.Response(200, content=pcm(6))

        style = VoiceChoice(**{**self.request, "voice": "metan"})
        engine = self.router.build(style).engine
        with httpx.Client(base_url="http://127.0.0.1:50021", transport=httpx.MockTransport(request)) as c:
            with patch.object(engine, "_pool", return_value=c):
                self.assertIsNone(engine.generate_audio("おかえり。"))
                self.assertEqual(calls, ["/speakers"])
                uuid = VOICES["metan"].speaker_uuid
                out = engine.generate_audio("にゃ。")
                self.assertEqual(Path(out).read_bytes(), pcm(6))
                engine.remove_file(out)
        self.synth.assert_not_called()
