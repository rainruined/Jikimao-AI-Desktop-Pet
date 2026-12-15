"""Synthetic PCM/MP3 fixtures and fake Edge streams. No network or speakers."""
import asyncio
import json
from contextlib import ExitStack
from io import BytesIO
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, Mock, patch

import httpx
import numpy as np
from pydantic import ValidationError
import soundfile as sf

from jikimao_server import jikimao_tts_prefetch as speech, jikimao_tap as tap, tap_queue
from jikimao_server.tts import aivis_runtime, edge_tts as edge, hybrid_tts
from jikimao_server.tts.voice_router import LocalSpeech, VoiceChoice, VoiceRouter, Voicevox, voice_routes, windows_voice


class VoiceTests(IsolatedAsyncioTestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        stack.enter_context(patch.dict(os.environ, {"JIKIMAO_MEMORY_DIR": str(self.root)}))
        stack.enter_context(patch.object(edge.TTSInterface, "generate_cache_file_name",
            side_effect=lambda name, ext: str(self.root / f"{name}.{ext}")))
        self.router = VoiceRouter(Voicevox(speaker=58, warmup=False))
        self.tone = (np.sin(np.arange(3200)) * .25).astype(np.float32)

    async def test_catalog_offline_and_choices_validate_before_render(self):
        with patch("edge_tts.Communicate") as service:
            voices = await self.router.catalog("edge")
            for item in voices:
                self.router.build(VoiceChoice(provider="edge", language=item["language"], voice=item["id"]))
            service.assert_not_called()
        self.assertEqual({item["language"] for item in voices}, {"zh", "ja", "en", "ko", "multi"})
        self.assertEqual(len({item["id"] for item in voices}), len(voices))
        self.assertEqual({v["id"] for v in voices}, {
            "ja-JP-NanamiNeural", "zh-CN-XiaoxiaoNeural", "zh-CN-XiaoyiNeural",
            "en-US-AvaMultilingualNeural", "en-US-JennyNeural", "ko-KR-SunHiNeural",
        })
        self.assertEqual(self.router.snapshot().choice.provider, "voicevox")
        for provider, language, key in [
            ("edge", "ja", edge.CHINESE), ("edge", "zh", "custom-voice"),
            ("edge", "en", "ko-KR-SunHiNeural"), ("edge", "ko", "en-US-JennyNeural"),
            ("voicevox", "ko", "58"), ("aivis", "en", "58"), ("hybrid", "ko", "58"),
            ("local", "both", "id"), ("hybrid", "auto", "not-a-style"), ("hybrid", "ja", "10")]:
            with self.assertRaises(ValidationError):
                VoiceChoice(provider=provider, language=language, voice=key)

    async def test_english_and_korean_samples_use_the_selected_language_without_applying(self):
        original = self.router.snapshot()
        for language, preset, greeting in [
            ("en", "en-US-JennyNeural", "Welcome back! Want to watch something together?"),
            ("ko", "ko-KR-SunHiNeural", "어서 와! 오늘은 같이 뭐 볼까?"),
        ]:
            for provider, engine in [("edge", edge.TTSEngine), ("windows", windows_voice.TTSEngine),
                                     ("local", LocalSpeech)]:
                choice = VoiceChoice(provider=provider, language=language, voice=preset if provider == "edge" else "test",
                                     model="demo" if provider == "local" else "")
                path = self.root / "test.wav"
                sf.write(path, self.tone, 24000)
                with (patch.object(windows_voice, "list_voices", return_value=[{"id": "test", "language": language}]),
                      patch.object(engine, "generate_audio", return_value=str(path)) as sample):
                    _, wav = await self.router.sample(choice, preview=True)
                    self.assertEqual(wav[:4], b"RIFF")
                    self.assertEqual(sample.call_args.args[0], greeting)
                self.assertIs(original, self.router.snapshot())
                self.assertFalse(path.exists())
                self.assertFalse(self.router.path.exists())

    async def test_aivis_cached_audition_never_authorizes_apply(self):
        directory = self.root / "preview"
        directory.mkdir()
        (directory / "catalog.json").write_text(
            '[{"name":"コハク","styles":[{"id":11,"name":"ノーマル"}]}]', encoding="utf-8")
        wav = directory / "11.wav"
        sf.write(wav, self.tone, 16000)
        choice = VoiceChoice(provider="aivis", language="ja", voice="11")
        original = self.router.snapshot()
        with (patch.dict(os.environ, {"JIKIMAO_AIVIS_HOME": str(self.root)}),
              patch.object(aivis_runtime.AivisEngine, "generate_audio", return_value=None) as render):
            _, sample = await self.router.sample(choice, preview=True)
            self.assertEqual(sample, wav.read_bytes())
            render.assert_not_called()
            self.assertFalse(self.router.path.exists())
            with self.assertRaises(ValueError):
                await self.router.apply(choice)
            render.assert_called_once()
            self.assertIs(original, self.router.snapshot())
            self.assertFalse(self.router.path.exists())
            with self.assertRaises(ValueError):
                await self.router.sample(choice.model_copy(update={"speed": 1.1}), preview=True)
            self.assertEqual(render.call_count, 2)
            with self.assertRaises(ValueError):
                await self.router.sample(choice.model_copy(update={"voice": "99"}), preview=True)
            self.assertEqual(render.call_count, 2)

    def personal(self):
        folder = self.root / "preview"
        folder.mkdir()
        ids = [str(i) for i in range(80, 86)]
        tags = ["neutral", "sulk", "bright", "sad", "soft", "reaction"]
        styles = [{"name": t, "id": int(k)} for k, t in zip(ids, tags)]
        speaker = dict(name="Test", speaker_uuid="sample", styles=styles)
        profile = dict(name="Test", speaker_uuid="sample", default="80", detail="sample",
                       tones={k: dict(label=t, intensity=1 if k == "85" else 1.08)
                              for k, t in zip(ids, tags)},
                       expressions={"4": "82", "8": "83", "3": "85", "10": "81"},
                       touch={"headN:4": "84"}, cues=dict(zip(tags[1:], ids[1:])))
        (folder / "catalog.json").write_text(json.dumps([speaker]), encoding="utf-8")
        (folder / "profiles.local.json").write_text(json.dumps([profile]), encoding="utf-8")
        self.enter_env = patch.dict(os.environ, {"JIKIMAO_AIVIS_HOME": str(self.root)})
        self.enter_env.start()
        self.addCleanup(self.enter_env.stop)
        return VoiceChoice(provider="aivis", language="ja", voice="80", expressive=True)

    def test_tone_bindings_are_scoped_to_one_local_speaker(self):
        choice = self.personal()
        v = self.router.build(choice)
        self.assertEqual(v.select_engine(4).speaker, 82)
        self.assertEqual(v.select_engine(4, "headN").speaker, 84)
        self.assertAlmostEqual(v.select_engine(3).intonation_scale, 1)
        self.assertAlmostEqual(v.select_engine(4).intonation_scale, 1.08)
        with self.assertRaises(ValueError):
            self.router.build(choice.model_copy(update={"voice":"81"}))
        manual = self.router.build(choice.model_copy(update={"voice":"81","expressive":False}))
        self.assertEqual(manual.select_engine(4, "headN", quiet=True).speaker, 81)
        catalog = self.root / "preview" / "catalog.json"
        catalog.write_text(catalog.read_text(encoding="utf-8").replace("sample", "other"), encoding="utf-8")
        self.assertEqual(aivis_runtime.personal_voices(), [])
        with self.assertRaises(ValueError):
            self.router.build(choice)
        with self.assertRaises(ValidationError):
            VoiceChoice(provider="voicevox", language="ja", voice="58", expressive=True)

    def test_softened_tone_limits_and_cache_signature(self):
        choice = self.personal()
        self.router._active = self.router.build(choice)
        original = self.router.voice_id
        path = self.root / "preview/profiles.local.json"
        profiles = json.loads(path.read_text(encoding="utf-8"))
        profiles[0]["tones"]["82"].update(pitch=-.08, volume=.65, tempo=.9, intensity=.7, short_limit=10)
        path.write_text(json.dumps(profiles), encoding="utf-8")
        self.router._active = active = self.router.build(choice)
        self.assertNotEqual(original, self.router.voice_id)
        query = {}
        active.select_engine(4, text="やった！")._configure_query(query)
        self.assertEqual((query["pitchScale"], query["volumeScale"], query["tempoDynamicsScale"],
                          query["intonationScale"]), (0, .65, .9, .7))
        self.assertAlmostEqual(query["speedScale"] * .92, choice.speed)
        for face in (4, None):
            self.assertEqual(active.select_engine(face, text="やった！ちょっと長い説明を聞いてね。").speaker, 80)
        self.assertEqual(active.select_engine(4, text="やった！", quiet=True).speaker, 84)
        cat = self.router.build(choice.model_copy(update={"cat":True}))
        cat.select_engine(4, text="やった！")._configure_query(query)
        self.assertEqual(query["pitchScale"], 0)
        self.assertAlmostEqual(query["speedScale"] * .92, choice.speed)
        self.assertEqual(query["volumeScale"], .65)
        for change in (dict(volume=1.1), dict(pitch=-1), dict(short_limit=-1), dict(tempo=3)):
            with self.assertRaises(ValidationError):
                aivis_runtime.Tone(label="test", **change)

    def test_local_delivery_cues_conservative_for_chat(self):
        from jikimao_server.tts.delivery import quiet_request
        v = self.router.build(self.personal())
        for line, style in [
            ("今日のごはん、どうする？", 80), ("明日もよろしく！", 80), ("おやすみ。", 84),
            ("やったー！", 82), ("ひゃっ！", 85), ("寂しいな。", 83), ("ふんっ！", 81),
            ("えっ、でも明日までに宿題を全部終わらせないといけないんだよね。", 80),
            ("悲しい映画のタイトルは何だっけ？", 80), ("うそじゃないよ。", 80),
        ]:
            self.assertEqual(v.select_engine(text=line).speaker, style, line)
        self.assertEqual(v.select_engine(10, text="やったー！").speaker, 81)
        self.assertEqual(v.select_engine(4, text="おやすみ。").speaker, 84)
        self.assertTrue(quiet_request("小声点，別吵醒她。"))
        self.assertTrue(quiet_request("小声でお願い"))
        self.assertFalse(quiet_request("不用小声说了。"))

    async def test_parallel_speech_reuses_only_the_matching_tone(self):
        from jikimao_server.conversations.tts_manager import TTSTaskManager
        self.router._active = v = self.router.build(self.personal())
        for name, engine in v.variants.items():
            engine.async_generate_audio = AsyncMock(return_value=name)
        with speech.SpeechTurn(self.router).bind() as turn:
            speech.start("そう。", 3)
            speech.start("そう。", 8)
            self.assertEqual(await turn.synthesize("そう。", 8), "83")
            self.assertEqual(await turn.synthesize("そう。", 3), "85")
            self.assertFalse(turn.pending)
        manager = TTSTaskManager()
        with manager.turn(self.router, request_text="请小声一点"):
            speech.start("いいよ。", 4)
            self.assertEqual(await manager._turn.synthesize("いいよ。", 4), "84")
            self.assertFalse(manager._turn.pending)
        with manager.turn(self.router):
            self.assertEqual(await manager._turn.synthesize("いいよ。", 4), "82")
        for name in ("82", "83", "84", "85"):
            v.variants[name].async_generate_audio.assert_awaited_once()

    async def test_private_voice_load_does_not_need_uncached_touch_lines(self):
        self.router._active = v = self.router.build(self.personal())
        ctx = SimpleNamespace(tts_engine=self.router, character_config=SimpleNamespace())
        with (patch.object(v.engine, "preload") as preload, patch.object(tap, "load_lines", return_value={})):
            await tap.warm_up(ctx, delay=0)
            preload.assert_called_once_with()

    async def test_same_tap_line_has_separate_tone_caches(self):
        self.router._active = v = self.router.build(self.personal())
        for name, engine in v.variants.items():
            f = self.root / (name + ".wav")
            sf.write(f, self.tone, 16000)
            engine.async_generate_audio = AsyncMock(return_value=str(f))
        with patch.object(tap, "CACHE_DIR", self.root / "tap"):
            a = await tap.audio_for(self.router, "にゃ", expr=4, cat="head1")
            b = await tap.audio_for(self.router, "にゃ", expr=4, cat="headN")
            self.assertTrue(a and b and a != b)
            self.assertEqual(b, await tap.audio_for(self.router, "にゃ", expr=4, cat="headN"))
            v.variants["84"].async_generate_audio.assert_awaited_once()
            sig = tap.voice_sig(self.router)
            path = await tap.audio_for(self.router, "にゃ", "gen-", expr=8, cat="body1")
            self.assertEqual(Path(path).name, tap_queue._expected_name(
                {"ja":"にゃ", "sig":sig, "tone":83}))
            self.assertNotEqual(Path(path).name, tap_queue._expected_name(
                {"ja":"にゃ", "sig":sig, "tone":82}))

    def test_bii_delivery_preserves_voice_and_has_distinct_touch_cache(self):
        from jikimao_server.tts.bii_prosody import BII_STYLES

        for style in BII_STYLES:
            with self.subTest(style=style):
                plain = VoiceChoice(provider="voicevox", language="ja", voice=style, speed=1.05)
                current = self.router.build(plain.model_copy(update={"conversational": True})).engine
                self.addCleanup(current.close)
                baseline = self.router.build(plain).engine
                self.addCleanup(baseline.close)
                self.assertEqual((current.speaker, current.speed_scale), (int(style), 1.05))
                self.assertNotEqual(tap.voice_sig(baseline), tap.voice_sig(current))
                query = {"accent_phrases": []}
                current._configure_query(query)
                self.assertEqual(query["pitchScale"], baseline.pitch_scale)
                self.assertEqual(query["speedScale"], 1.05)
        for provider, style in [("voicevox","57"), ("voicevox","3058"), ("aivis","58")]:
            with self.assertRaises(ValidationError):
                VoiceChoice(provider=provider, voice=style, language="ja", conversational=True)

    def test_bii_timing_keeps_question_and_unvoiced_moras(self):
        from jikimao_server.tts.bii_prosody import shape_phrases

        lead = {"text":"ネ","pitch":5.9,"vowel_length":.21}
        silent = {"text":"ッ","pitch":0,"vowel_length":.067}
        end = {"text":"タ","pitch":5.57,"vowel_length":.167}
        phrases = [
            {"moras":[lead],"pause_mora":{"vowel_length":.62},"accent":1},
            {"moras":[silent,end],"is_interrogative":True,"accent":1},
        ]
        shape_phrases(phrases)
        self.assertTrue(.2 < phrases[0]["pause_mora"]["vowel_length"] < .35)
        self.assertEqual(end, {"text":"タ","pitch":5.57,"vowel_length":.167})
        self.assertEqual(silent["pitch"], 0)
        self.assertEqual(phrases[0]["accent"], 1)
        self.assertEqual(lead["text"], "ネ")

    def test_aivis_output_rate_preserves_pcm_and_pitch_without_world(self):
        import threading
        from jikimao_server.tts.aivis_runtime import AivisEngine, Tone, _adjust_playback_rate

        sr = 44100
        for rate in (1, .95, .925, 1.023):
            # Simulate acceleration by the engine, then verify final pitch and duration.
            times = np.arange(round(sr * rate)) / sr
            wave = np.column_stack((.62 * np.sin(2 * np.pi * 420 * times), np.zeros_like(times)))
            buf = BytesIO()
            sf.write(buf, wave, sr, format="WAV", subtype="PCM_16")
            source = buf.getvalue()
            engine = AivisEngine(80, 1.0, tone=Tone(label="test", pitch=rate-1))
            query = {}
            engine._configure_query(query)
            self.assertEqual(query["pitchScale"], 0)
            self.assertAlmostEqual(query["speedScale"] * rate, 1)
            with (patch.object(aivis_runtime, "ensure_running"),
                  patch.object(Voicevox, "_render", return_value=source)):
                result = engine._render("テスト", 80, threading.Event())
                event = threading.Event()
                event.set()
                self.assertIsNone(engine._render("テスト", 80, event))
            samples, hz = sf.read(BytesIO(result))
            self.assertEqual(hz, sr)
            self.assertLessEqual(abs(len(samples) - sr), 2)
            self.assertTrue(np.all(samples[:, 1] == 0))
            self.assertLessEqual(np.abs(samples).max(), .621)
            peak = np.argmax(abs(np.fft.rfft(samples[:, 0]))) * hz / len(samples)
            self.assertAlmostEqual(peak, 420 * rate, delta=1.1)
            if rate == 1:
                self.assertEqual(result, source)
        silent = BytesIO()
        sf.write(silent, np.zeros(1000), sr, format="WAV")
        changed = _adjust_playback_rate(silent.getvalue(), 930)
        self.assertFalse(sf.read(BytesIO(changed))[0].any())

    def test_cat_delivery_keeps_the_original_voice_and_manual_speed(self):
        choice = VoiceChoice(provider="aivis", language="ja", voice="11", speed=.95, cat=True)
        style = self.router.build(choice).engine
        query = {}
        style._configure_query(query)
        self.assertEqual((style.speaker, query["pitchScale"]), (11, 0))
        self.assertAlmostEqual(query["speedScale"] * 1.023, choice.speed)
        self.assertGreater(query["tempoDynamicsScale"], 1)
        original = self.router.build(choice.model_copy(update={"cat": False})).engine
        baseline = {}
        original._configure_query(baseline)
        self.assertNotIn("tempoDynamicsScale", baseline)
        self.assertEqual(baseline["pitchScale"], 0)
        with self.assertRaises(ValidationError):
            VoiceChoice(provider="voicevox", language="ja", voice="58", cat=True)

    def test_aivis_runtime_is_optional_and_reuses_an_existing_engine(self):
        with (patch.dict(os.environ, {}, clear=True),
              patch.object(aivis_runtime, "_child", None),
              patch.object(aivis_runtime, "_launch") as launch,
              patch.object(aivis_runtime.httpx, "Client") as client):
            aivis_runtime.ensure_running()
            client.assert_not_called()
            os.environ["JIKIMAO_AIVIS_HOME"] = str(self.root)
            aivis_runtime.ensure_running()
            client.return_value.__enter__.return_value.get.assert_called_once_with("/speakers")
            launch.assert_not_called()

    async def test_voice_preview_never_applies_a_voice_or_uses_system_fallback(self):
        from fastapi import FastAPI

        server = FastAPI()
        server.include_router(voice_routes(SimpleNamespace(tts_engine=self.router)))
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server), base_url="http://fixture") as client:
            initial = (await client.get("/voice")).json()["current"]
            with (patch.object(edge.TTSEngine, "render", return_value=self.tone) as synth,
                  patch("jikimao_server.tts.voice_router.windows_voice.TTSEngine") as system):
                voices = (await client.get("/voice/catalog?provider=edge")).json()
                synth.assert_not_called()
                for voice in voices:
                    body = dict(provider="edge", language=voice["language"], voice=voice["id"])
                    response = await client.post("/voice/preview", json=body)
                    self.assertEqual(response.content[:4], b"RIFF")
                synth.side_effect = TimeoutError("private-url")
                for path in ("/voice/preview", "/voice"):
                    response = await client.post(path, json=body)
                    self.assertEqual(response.status_code, 503)
                    self.assertIn("Edge", response.json()["detail"])
                    self.assertNotIn("private-url", response.text)
                system.assert_not_called()
            self.assertEqual((await client.get("/voice")).json()["current"], initial)
            self.assertFalse(self.router.path.exists())
            self.assertFalse(list(self.root.glob("*.wav")))

    async def test_synthetic_mp3_stream_becomes_wav_and_only_uses_sample_text(self):
        if "MP3" not in sf.available_formats():
            self.skipTest("MP3 unavailable in this libsndfile build")
        binary = BytesIO()
        sf.write(binary, self.tone, 24000, format="MP3")
        async def stream():
            yield {"type": "WordBoundary", "text": "not audio"}
            yield {"type": "audio", "data": binary.getvalue()}
        choice = VoiceChoice(provider="edge", language="zh", voice=edge.CHINESE, speed=1.15)
        with patch("edge_tts.Communicate", return_value=SimpleNamespace(stream=stream)) as service:
            _, data = await self.router.sample(choice)
        service.assert_called_once_with("回来啦，要一起看点什么吗？", edge.CHINESE, rate="+15%",
                                        connect_timeout=6, receive_timeout=15)
        self.assertEqual(data[:4], b"RIFF")
        pcm, rate = sf.read(BytesIO(data))
        self.assertEqual(rate, 24000)
        self.assertGreater(np.std(pcm), .05)
        self.assertFalse(list(self.root.iterdir()))

    async def test_japanese_and_chinese_do_not_cross_provider_boundaries(self):
        ja = Mock(speaker=58, base_url="http://127.0.0.1:50021")
        engine = hybrid_tts.TTSEngine(japanese=ja)
        with patch.object(engine.chinese, "generate_audio") as chinese:
            engine.generate_audio("東京\n")
            engine.generate_audio("楽しいね\n好开心")
            self.assertEqual([call.args[0] for call in ja.generate_audio.call_args_list], ["東京", "楽しいね"])
            chinese.assert_not_called()
            engine.generate_audio("\n今天说おはよう")
            engine.generate_audio("纯中文")
            self.assertEqual([call.args[0] for call in chinese.call_args_list], ["今天说おはよう", "纯中文"])

    async def test_hybrid_preview_validates_both_and_failure_preserves_current(self):
        choice = VoiceChoice(provider="hybrid", language="auto", voice="58", speed=.9)
        def japanese(engine, text, name=None):
            path = self.root / "local.wav"
            sf.write(path, self.tone, 16000)
            return str(path)
        with (patch.object(self.router, "catalog", AsyncMock(return_value=[{"id":"58", "language":"ja"}])),
              patch.object(Voicevox, "generate_audio", japanese),
              patch.object(edge.TTSEngine, "render", return_value=self.tone) as remote):
            _, wav = await self.router.sample(choice)
            remote.assert_called_once_with("回来啦，要一起看点什么吗？")
            pcm, rate = sf.read(BytesIO(wav))
            self.assertEqual((rate, len(pcm)), (24000, 4800 + 3600 + 3200))
            self.assertFalse(list(self.root.iterdir()))
            await self.router.apply(choice)
            original = self.router.path.read_bytes()
            remote.side_effect = TimeoutError()
            with self.assertRaises(TimeoutError):
                await self.router.apply(choice.model_copy(update={"language":"both"}))
            self.assertEqual(self.router.path.read_bytes(), original)
            self.assertEqual(self.router.snapshot().choice, choice)
            self.assertFalse(list(self.root.glob("*.wav")))
            self.assertEqual(VoiceRouter(Voicevox(warmup=False)).snapshot().choice, choice)

    async def test_language_snapshot_preserves_prefetch_and_touch_cache_keys(self):
        for lang, line in [("ja", "東京"), ("zh", "东京"), ("multi", "東京"),
                           ("auto", "東京\n"), ("both", "東京\n东京")]:
            engine = SimpleNamespace(language=lang, async_generate_audio=AsyncMock(return_value="ok"), remove_file=Mock())
            with speech.SpeechTurn(engine).bind() as turn:
                speech.start("東京")
                self.assertEqual(speech.spoken_line("東京\n东京"), line)
                self.assertEqual(tap._spoken(engine, "東京", "东京"), line)
                item = {"sig":"voice", "ja":"東京", "zh":"东京", "language":lang}
                self.assertEqual(tap_queue._expected_name(item), tap_queue.wav_name("voice", line))
                await turn.synthesize(line)
                await asyncio.sleep(0)
                engine.async_generate_audio.assert_awaited_once()
        self.assertEqual(speech.spoken_pair("multi", "", "中文"), "中文")
        self.assertEqual(speech.spoken_pair("auto", "", "中文"), "\n中文")
