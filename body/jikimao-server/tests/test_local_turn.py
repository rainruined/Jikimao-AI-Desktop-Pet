"""Real conversation/speech pipeline with synthetic microphones and no real devices."""
import asyncio
import base64
from contextlib import ExitStack
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace as NS
import unittest
from unittest.mock import AsyncMock, Mock, patch
import wave

import numpy as np

from jikimao_server import companion_desktop as desktop, companion_tools as tools, tool_policy as policy
from jikimao_server import backend_api, conversation_language as languages
from jikimao_server.model_policy import GEMINI_API, GEMINI_FLASH
from jikimao_server import grok_voice as gv
from jikimao_server import companion_open as applications, jikimao_memory, jikimao_watch_memory as watch
from jikimao_server.companion_open import ActionFailure
from jikimao_server.conversations import conversation_handler as handler, conversation_utils as utils
from jikimao_server.conversations import single_conversation as single, watch_command
from jikimao_server.desktop_controls import commands, launch_intent, locations
from jikimao_server.tts.voice_router import ActiveVoice
from jikimao_server.utils import stream_audio

UID = "test-controls"
LOCAL = {
    "open_local_path": {}, "media_control": {"action": "pause"},
    "open_app": {"name": "QQ"}, "close_app": {"name": "QQ", "force": False},
    "press_hotkey": {"keys": "space"}, "type_text": {"text": "测试"},
}


def image(source="screen"):
    return {"source": source, "data": "data:image/jpeg;base64,ZmFrZQ==", "mime_type": "image/jpeg"}


def voice(decision):
    return NS(decision=decision, score=.91, threshold=.42, pet_score=.0)


class PreviewRouter:
    def __init__(self, engine, language="ja", provider="bundled"):
        self.active = ActiveVoice(NS(provider=provider, language=language), engine)
        self.snapshots = 0

    def snapshot(self):
        self.snapshots += 1
        return self.active


class LocalTurn(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)

        def replace(obj, name, value):
            return stack.enter_context(patch.object(obj, name, value))

        aliases = Path(stack.enter_context(TemporaryDirectory())) / "aliases.local.json"
        aliases.write_text('{"folders":{"番剧屋":["番句屋"],"番剧屋bt":["番剧乌bt"]}}', encoding="utf-8")
        replace(commands, "_ALIAS_FILE", aliases)
        spoken = aliases.with_name("spoken.local.json")
        spoken.write_text(json.dumps({
            "computer_folders": {"仮三面": "番剧屋"}, "drive_folders": {"別画面": "番剧屋"},
            "drive_E": {"架空画面": "番剧屋", "アニメ": "番剧屋"},
            "app_request_sha256": {sha256("ちょっと僕の救急あけで".encode("utf-8")).hexdigest(): "QQ"},
        }), encoding="utf-8")
        replace(launch_intent, "_VOICE_FILE", spoken)
        replace(policy, "_FILE", aliases.with_name("permissions.local.json"))
        replace(applications, "_config", Mock(return_value={"apps": {}}))
        replace(applications, "_resolve_app", Mock(return_value="fake.exe"))
        self.launch = replace(applications, "_launch", Mock(return_value="已请求启动应用。"))
        self.events, self.chats, self.offers, self.rejected = [], [], [], []
        self.samples = np.ones(16000, dtype=np.float32) * .05

        async def chat(batch):
            self.chats.append(batch)
            visible = tools.for_turn([{"name": t.name} for t in tools.catalog()])
            self.offers.append({item["name"] for item in visible})
            if False:
                yield None

        self.ctx = NS(
            mcp_client=NS(), live2d_model=None, translate_engine=None, history_uid="",
            character_config=NS(conf_uid="test-controls", human_name="主人", character_name="猫", avatar=""),
            agent_engine=NS(chat=chat, remember_local_reply=Mock(), handle_interrupt=Mock()),
            tts_engine=NS(language="ja", async_generate_audio=AsyncMock(return_value=None), remove_file=Mock()),
            asr_engine=NS(async_transcribe_np=AsyncMock(return_value="暂停一下")),
        )
        for name in ("_active_turn_states", "_client_task_locks", "_recent_unspoken_turns"):
            replace(handler, name, {})
        replace(handler, "jikimao_voiceprint", Mock())
        replace(handler, "jikimao_desktop_audio", Mock())
        replace(stream_audio, "jikimao_voiceprint", Mock())
        replace(stream_audio, "jikimao_desktop_audio", Mock())
        replace(watch_command, "_opening", {})
        replace(watch_command, "_live", {})
        self.shared = replace(watch, "is_shared", Mock(return_value=False))
        self.watching = replace(watch, "is_watching", Mock(return_value=False))
        for name in ("note_dialogue", "note_conversation_activity", "segment_token"):
            replace(watch, name, Mock(return_value=None))
        replace(single.jikimao_idle_peek, "note_activity", Mock())
        replace(single.jikimao_reminders, "bump_owner_turn", Mock())
        replace(single.companion_images, "latest_image_name", Mock(return_value=None))
        self.watch = replace(single, "apply_watch_command", AsyncMock(return_value=("stopped", [])))
        self.backfill = replace(single.jikimao_audio_input, "schedule_transcript_backfill", Mock())
        self.store = replace(single, "store_message", Mock(return_value=101))
        replace(jikimao_memory, "start_daily_summary", Mock())
        replace(utils.message_handler, "wait_for_response", AsyncMock(return_value=True))
        replace(utils.jikimao_voiceprint, "note_pet_playback_done", Mock())
        replace(utils.jikimao_voiceprint, "is_text_echo", Mock(return_value=False))
        self.classify = replace(utils.mic_filter, "classify", AsyncMock(return_value=voice("owner")))
        replace(utils.mic_filter, "report", AsyncMock())
        self.perms = replace(policy, "permissions", Mock(return_value=policy.Permissions(keyboard=True)))
        self.focus = replace(desktop, "target_token", Mock(return_value="x" * 64))
        self.desktop = replace(desktop, "invoke", AsyncMock(return_value="已向播放器发送请求。"))
        self.open = replace(locations, "open_location", Mock(return_value="已请求打开文件夹。"))

    async def send(self, raw):
        self.events.append(json.loads(raw))

    async def turn(self, line, images=None, **metadata):
        return await single.process_single_conversation(
            self.ctx, self.send, UID, line, images=images, metadata=metadata,
        )

    def tearDown(self):
        self.assertEqual([e for e in self.events if e["type"] == "error"], [])

    def actions(self):
        return [(c.args[1]["action"], c.args[1]["target"]) for c in self.desktop.await_args_list]

    def enable_grok_voice(self):
        stack = ExitStack()

        async def cleanup():
            stack.close()
        self.addAsyncCleanup(cleanup)
        use = stack.enter_context
        use(gv.memory_scope.bind_role(UID))
        use(patch.object(gv.backend_api, "active_role_id", return_value=UID))
        use(patch.object(gv.jikimao_audio_input, "NATIVE_AUDIO_ENABLED", True))
        use(patch.object(utils.mic_filter, "local_recognizer", return_value=True))
        use(patch.object(utils.voice_cues, "describe", return_value="Pitch rose noticeably."))
        self.ctx.agent_engine._llm = NS(
            client=NS(base_url=gv.XAI_API + "/", api_key="fixture"), base_url=gv.XAI_API,
            grok_voice=True, model="grok-4.7", local_model=False,
        )
        self.ctx.asr_engine.async_transcribe_np.return_value = "今天心前不措"
        return use(patch.object(gv, "_transcribe", AsyncMock(return_value="今天心情不错")))

    async def test_grok_owner_refines_once_before_chat_and_history_without_wav(self):
        decode = self.enable_grok_voice()
        self.ctx.history_uid = "fixture"
        await self.turn(self.samples)
        decode.assert_awaited_once()
        self.assertEqual(decode.await_args.args[-1], "今天心前不措")
        self.assertEqual(self.chats[-1].texts[0].content, "今天心情不错")
        self.assertEqual(self.store.call_args_list[0].kwargs["content"], "今天心情不错")
        self.assertEqual(self.chats[-1].metadata["_voice_cue"], "Pitch rose noticeably.")
        self.assertNotIn("_voice_route", self.chats[-1].metadata)
        self.assertNotIn("user_audio_b64", self.chats[-1].metadata)
        self.assertEqual([e["status"] for e in self.events if e["type"] == "grok-voice-status"], ["ok"])
        await self.turn("改用键盘来聊聊")
        self.assertNotIn("_voice_cue", self.chats[-1].metadata)
        decode.assert_awaited_once()
        self.backfill.assert_not_called()

    async def test_grok_gated_turn_does_not_transcribe_twice_or_cross_roles(self):
        decode = self.enable_grok_voice()
        tasks = {}
        await handler._gate_watching_mic_input(
            self.samples, None, UID, self.ctx, NS(send_text=self.send), tasks, watching_screen=True)
        await tasks[UID]
        decode.assert_awaited_once()
        self.assertEqual(self.chats[-1].texts[0].content, "今天心情不错")
        self.assertNotIn("user_audio_b64", self.chats[-1].metadata)
        self.assertNotIn("_voice_route", self.chats[-1].metadata)
        self.assertEqual(self.chats[-1].metadata["_voice_cue"], "Pitch rose noticeably.")
        with patch.object(gv.backend_api, "active_role_id", return_value="other-role"):
            await self.turn(self.samples)
        self.assertEqual(len(self.chats), 1)
        decode.assert_awaited_once()
        self.backfill.assert_not_called()

    async def test_grok_filters_echo_strangers_music_and_non_speech_before_upload(self):
        decode = self.enable_grok_voice()
        for speaker in ("self", "stranger", "unverified", "playback", "enrolling"):
            self.classify.return_value = voice(speaker)
            await self.turn(self.samples, [image()])
        self.classify.return_value = voice("owner")
        tasks = {}
        await handler._gate_watching_mic_input(
            self.samples, None, UID, self.ctx, NS(send_text=self.send), tasks,
            watching_screen=False, music_playing=True)
        await tasks[UID]
        self.ctx.asr_engine.async_transcribe_np.return_value = "[noise]"
        await self.turn(self.samples)
        self.assertEqual([batch.texts[0].content for batch in self.chats], ["今天心前不措"])
        decode.assert_not_awaited()
        self.backfill.assert_not_called()

    async def test_plain_clock_question_uses_the_local_bilingual_path_during_playback(self):
        with patch("jikimao_server.time_answer.clock_reply", return_value=("夜の十一時だよ。", "晚上十一点了。")):
            await self.turn("现在几点了？", images=[image()])
        self.assertEqual(self.chats, [])
        self.ctx.agent_engine.remember_local_reply.assert_called_once()
        self.assertEqual(self.ctx.agent_engine.remember_local_reply.call_args.args[1:],
                         ("夜の十一時だよ。", "晚上十一点了。"))
        self.desktop.assert_not_awaited()
        self.open.assert_not_called()

    def unconfigured_desktop(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch.object(backend_api, "_configured", backend_api._Configured()))
        stack.enter_context(patch.object(backend_api, "effective_env", return_value={"JIKIMAO_PORTABLE": "1"}))
        backend_api.configure_backend(GEMINI_API, "", GEMINI_FLASH, role_id=UID)
        self.ctx.history_uid = "first-run"
        self.ctx.agent_engine._llm = NS(
            client=NS(base_url=GEMINI_API + "/", api_key=""), base_url=GEMINI_API,
            model=GEMINI_FLASH, connection_blocked="", local_model=False,
        )
        return stack.enter_context(patch.object(languages, "read_language", return_value=NS(language="zh")))

    async def test_first_run_examples_and_guidance_are_ephemeral_captions(self):
        language = self.unconfigured_desktop()
        self.ctx.translate_engine = Mock()
        for code, greeting, phrase, cheer in (
                ("zh", "你好！", "给我打打气", "加油"),
                ("ja", "こんにちは！", "応援して", "応援してるよ"),
                ("en", "Hello!", "Cheer me on!", "cheering you on"),
                ("ko", "안녕!", "응원해 줘", "응원할게요")):
            language.return_value = NS(language=code)
            with self.subTest(code=code):
                self.assertIn(phrase.rstrip("!"), await self.turn(greeting))
                self.assertIn(cheer, await self.turn(phrase))
                hint = await self.turn("How do I grow tomatoes?")
                self.assertIn("API", hint)
                caption = [event for event in self.events if event["type"] == "audio"][-1]
                self.assertEqual(caption["display_text"]["text"], hint)
                self.assertIsNone(caption["audio"])
        self.ctx.asr_engine.async_transcribe_np.return_value = "Hello!"
        language.return_value = NS(language="en-ko")
        state = {}
        answer = await self.turn(self.samples, _turn_state=state)
        self.assertIn("Hi!", answer.splitlines()[0])
        self.assertIn("안녕하세요", answer.splitlines()[1])
        self.assertTrue(state["has_spoken"])
        self.assertNotIn("message_ref", state)
        self.ctx.agent_engine.remember_local_reply.assert_not_called()
        self.ctx.translate_engine.translate.assert_not_called()
        self.ctx.tts_engine.async_generate_audio.assert_not_awaited()
        self.store.assert_not_called()
        self.backfill.assert_not_called()
        watch.note_dialogue.assert_not_called()
        jikimao_memory.start_daily_summary.assert_not_called()
        self.desktop.assert_not_awaited()
        self.assertFalse(self.chats)

    async def test_first_run_uses_only_the_matching_bundled_caption_without_history(self):
        language = self.unconfigured_desktop()
        self.ctx.translate_engine = Mock()
        engine = self.ctx.tts_engine
        with TemporaryDirectory() as tmp:
            wav = Path(tmp) / "preview.wav"
            with wave.open(str(wav), "wb") as out:
                out.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
                out.writeframes(b"\x80\x00\x80\xff" * 1600)
            engine.async_generate_audio.return_value = str(wav)
            for code, spoken, example, row in (
                    ("default", "ja", "你好！", 0), ("default", "ja", "Hello!", 0),
                    ("default", "ja", "안녕", 0), ("ja-en", "ja", "Hello!", 0),
                    ("en-zh", "en", "Hello!", 0), ("en", "en", "你好！", 0),
                    ("en-zh", "zh", "给我打打气", 1), ("zh-ja", "ja", "再见", 1)):
                with self.subTest(code=code, spoken=spoken):
                    language.return_value = NS(language=code)
                    self.ctx.tts_engine = PreviewRouter(engine, spoken)
                    engine.async_generate_audio.reset_mock()
                    tasks = {}
                    await handler.handle_conversation_trigger(
                        "text-input", {"text": example}, UID, self.ctx, NS(send_text=self.send), {}, {},
                        NS(get_client_group=lambda uid: None), {}, tasks, AsyncMock())
                    answer = await asyncio.wait_for(tasks[UID], 2)
                    self.assertEqual(self.ctx.tts_engine.snapshots, 1)
                    engine.async_generate_audio.assert_awaited_once()
                    self.assertEqual(engine.async_generate_audio.await_args.kwargs["text"], answer.splitlines()[row])
                    event = [e for e in self.events if e["type"] == "audio"][-1]
                    self.assertTrue(base64.b64decode(event["audio"]).startswith(b"RIFF"))
                    self.assertNotIn("message_ref", handler._active_turn_states[UID])
        self.ctx.agent_engine.remember_local_reply.assert_not_called()
        self.ctx.translate_engine.translate.assert_not_called()
        self.store.assert_not_called()
        self.backfill.assert_not_called()
        watch.note_dialogue.assert_not_called()
        jikimao_memory.start_daily_summary.assert_not_called()
        self.assertFalse(self.chats)

    async def test_first_run_settings_mic_and_unmatched_languages_are_silent(self):
        language = self.unconfigured_desktop()
        language.return_value = NS(language="default")
        engine = self.ctx.tts_engine
        self.ctx.tts_engine = PreviewRouter(engine)
        for text in ("你会什么", "你好，今天怎么样？"):
            self.assertTrue(await self.turn(text))
        # An explicit English or Korean reply has no line for this Japanese voice.
        for code, text in (("en", "hello"), ("ko", "안녕")):
            language.return_value = NS(language=code)
            self.assertTrue(await self.turn(text))
        language.return_value = NS(language="default")
        await self.turn("你好", [image("camera")])
        self.ctx.asr_engine.async_transcribe_np.return_value = "你好"
        await self.turn(self.samples)
        await self.turn("你好", _voice_route=None)
        await self.turn("你好", _turn_state={"audio_buf": None, "input_text": "你好"})
        await self.turn("你好", _turn_state={"automatic": True})
        engine.async_generate_audio.assert_not_awaited()
        self.assertTrue(all(not e["audio"] for e in self.events if e["type"] == "audio"))
        self.store.assert_not_called()
        self.assertFalse(self.chats)

    async def test_first_run_never_resnapshots_an_online_voice_after_switching_to_bundled(self):
        self.unconfigured_desktop()
        engine = self.ctx.tts_engine
        router = self.ctx.tts_engine = PreviewRouter(engine, "zh", "edge")
        bundled = PreviewRouter(engine, "zh").active

        async def switch_voice(raw):
            router.active = bundled
            await self.send(raw)

        self.assertIn("你好", await single.process_single_conversation(self.ctx, switch_voice, UID, "你好"))
        self.assertEqual(router.snapshots, 1)
        engine.async_generate_audio.assert_not_awaited()
        self.store.assert_not_called()
        self.assertFalse(self.chats)

    async def test_first_run_preserves_clock_and_direct_media_controls(self):
        self.unconfigured_desktop()
        for question in ("现在几点了？", "今天几号？"):
            answer = await self.turn(question)
            self.assertRegex(answer, r"\d")
            self.assertNotIn("API", answer)
        answer = await self.turn("暂停一下")
        self.assertIn("播放器", answer)
        self.assertEqual(self.actions(), [("pause", "auto")])
        self.assertEqual(self.store.call_count, 6)
        self.assertEqual(self.ctx.agent_engine.remember_local_reply.call_count, 3)
        self.assertEqual(self.ctx.agent_engine.remember_local_reply.call_args.kwargs["ref"], (UID, "first-run", 101))
        self.assertEqual(self.store.call_args.kwargs["content"], answer)
        self.assertFalse(self.chats)

    async def test_first_run_does_not_intercept_restricted_turns_or_a_live_connection(self):
        self.unconfigured_desktop()
        for meta in ({"speaker": "stranger"}, {"proactive_speak": True}, {"skip_memory": True},
                     {"skip_history": True}, {"idle_peek": True}, {"watch_hook": "test"}):
            await self.turn("你好", **meta)
        self.assertEqual(len(self.chats), 6)
        self.assertIn("API", await self.turn("你好", [image("camera")]))
        self.ctx.agent_engine._llm.client.api_key = "fixture"
        backend_api.configure_backend(GEMINI_API, "fixture", GEMINI_FLASH, role_id=UID)
        await self.turn("你好")
        self.assertEqual(len(self.chats), 7)
        self.assertEqual(self.chats[-1].texts[0].content, "你好")

    async def test_shared_screen_pause_resume_and_caption_audio_history(self):
        # Package a synthetic WAV through the real TTS queue, without any playback.
        self.ctx.history_uid = "test-history"
        with TemporaryDirectory() as tmp:
            wav = Path(tmp) / "speech.wav"
            with wave.open(str(wav), "wb") as out:
                out.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
                out.writeframes(b"\x80\x00\x80\xff" * 1600)
            self.ctx.tts_engine.async_generate_audio.return_value = str(wav)
            for line, language in (("暂停一下", "ja"), ("继续", "zh"), ("快进十秒", "both")):
                self.ctx.tts_engine.language = language
                reply = await self.turn(line, [image()])
                ja, zh = reply.split("\n")
                self.assertRegex(ja, "[ぁ-ん]")
                self.assertIn("播放器", zh)
                expected = {"ja": ja, "zh": zh, "both": reply}[language]
                self.assertEqual(self.ctx.tts_engine.async_generate_audio.await_args.kwargs["text"], expected)
                event = [e for e in self.events if e["type"] == "audio"][-1]
                self.assertEqual(event["display_text"]["text"], f"{zh}\n{ja}")
                self.assertEqual(event["display_text"]["name"], "猫")
                self.assertTrue(base64.b64decode(event["audio"]).startswith(b"RIFF"))
                self.ctx.agent_engine.remember_local_reply.assert_called_with(
                    line, ja, zh, ref=("test-controls", "test-history", 101))
                self.assertEqual(self.store.call_args.kwargs["content"], reply)
        self.assertEqual(self.store.call_count, 6)
        self.assertEqual(self.actions(), [("pause", "auto"), ("play", "auto"), ("seek_forward", "auto")])
        self.assertEqual(self.desktop.await_args.args[1]["seconds"], 10)
        self.watch.assert_not_awaited()
        self.assertFalse(self.chats)

    async def test_resume_is_scoped_to_sharing_or_the_last_successful_pause(self):
        await self.turn("继续")
        self.desktop.assert_not_awaited()
        self.shared.return_value = True  # No frame attached yet.
        await self.turn("继续")
        self.shared.return_value = False
        await self.turn("暂停 PotPlayer")
        await self.turn("继续")
        await self.turn("继续")
        self.assertEqual(self.actions(), [("play", "auto"), ("pause", "potplayer"), ("play", "potplayer")])
        self.desktop.return_value = ActionFailure("有多个播放器，请指定目标。")
        reply = await self.turn("先暂停一下")
        self.assertIn("どのプレーヤー", reply)
        self.assertIn("多个播放器", reply)
        await self.turn("继续")
        self.assertEqual(self.desktop.await_count, 4)
        self.assertEqual(len(self.chats), 3)

    async def test_media_and_screen_controls_do_not_compete(self):
        self.watching.return_value = True
        await self.turn("把 PotPlayer 播放的视频暂停")
        await self.turn("浏览器向后跳转十五秒")
        await self.turn("一時停止して")
        await self.turn("暂停看屏幕")
        self.assertEqual(self.actions(), [("pause", "potplayer"), ("seek_backward", "browser"), ("pause", "auto")])
        self.watch.assert_awaited_once()
        self.assertEqual(self.watch.await_args.args[0], "stop_watching_screen")
        self.assertFalse(self.chats)

    async def test_attached_screen_flows_owner_open_to_llm_while_stranger_and_proactive_stay_blocked(self):
        self.shared.return_value = True
        self.perms.return_value = policy.Permissions(windows=True)
        await self.turn("帮我打开我电脑上的 QQ", [image()])
        self.assertEqual(len(self.chats), 1)
        self.assertIn("open_app", self.offers[-1])
        self.assertIn("close_app", self.offers[-1])
        for meta, pictures in (({}, [image(), image("upload")]), ({"speaker": "stranger"}, [image()]),
                               ({"proactive_speak": True}, [image()])):
            for line in ("打开 QQ", "关闭 QQ"):
                await self.turn(line, pictures, **meta)
                if meta:
                    self.assertFalse(self.offers[-1] & (tools.OPEN | policy.DESKTOP))
        self.launch.assert_not_called()
        self.desktop.assert_not_awaited()

    async def test_mic_audio_passes_directly_to_chat_llm_with_open_tools_offered(self):
        line = "帮我打开史迪木。"
        self.ctx.asr_engine.async_transcribe_np.return_value = line
        await self.turn(self.samples, [image()])
        self.assertEqual(len(self.chats), 1)
        self.assertIn("open_app", self.offers[-1])
        self.assertIn("open_local_path", self.offers[-1])
        self.assertIn("open_url", self.offers[-1])

    async def test_stop_and_named_player_close_report_both_results(self):
        phrase = "はいおしまい ポット プレイヤー を 閉め て、そして 画面 を 見 ないでくれ。"
        self.shared.return_value = True
        reply = await self.turn(phrase, [image()])
        self.assertIn("屏幕共享", reply)
        self.assertIn("未开启", reply)
        self.desktop.assert_not_awaited()
        self.perms.return_value = policy.Permissions(windows=True)
        self.desktop.return_value = "已请求关闭该窗口，请留意保存提示。"
        self.ctx.asr_engine.async_transcribe_np.return_value = phrase
        reply = await self.turn(self.samples, [image()])
        self.assertIn("屏幕共享", reply)
        self.assertIn("已请求关闭", reply)
        self.desktop.assert_awaited_once()
        self.assertEqual(self.desktop.await_args.args, ("close_app", {"name": "PotPlayer", "force": False, "index": 0, "scope": ""}))
        self.assertFalse(self.desktop.await_args.kwargs["allow_force"])
        self.assertEqual(self.watch.await_count, 2)
        await self.turn("停止一起看", [image()], _watch_companion_action="关闭PotPlayer")
        self.desktop.assert_awaited_once()
        self.assertFalse(self.chats)

    async def test_explicit_attachments_keep_image_requests_and_do_not_bypass_to_local_actions(self):
        self.shared.return_value = True
        for source in ("camera", "clipboard", "upload"):
            for line in ("暂停一下", "继续", "把我的番剧屋打开", "按空格", "输入测试"):
                await self.turn(line, [image(), image(source)])
        self.assertEqual(len(self.chats), 15)
        self.desktop.assert_not_awaited()
        self.open.assert_not_called()
        self.focus.assert_not_called()
        await self.turn("帮我画一只猫", [image("upload")])
        self.assertIn("generate_image", self.offers[-1])
        await self.turn("给我看看上一张图", [image("camera")])
        self.assertIn("show_last_image", self.offers[-1])
        self.watch.assert_not_awaited()

    async def test_proactive_or_stranger_turns_cannot_execute_or_delegate(self):
        for meta in ({"speaker": "stranger"}, {"skip_memory": True}, {"skip_history": True},
                     {"proactive_speak": True}, {"idle_peek": True}, {"watch_hook": "test"}):
            for line in ("暂停一下", "按空格", "打开E盘的番剧屋"):
                await self.turn(line, [image()], **meta)
                self.assertFalse(self.offers[-1] & (tools.OPEN | policy.DESKTOP | {"open_local_path"}))
        for choice in ("self", "stranger", "playback", "unverified", "enrolling"):
            self.classify.return_value = voice(choice)
            await self.turn(self.samples, [image()])
        self.classify.return_value = voice("stranger")
        await self.turn(self.samples)
        self.assertEqual(len(self.chats), 19)
        self.desktop.assert_not_awaited()
        self.open.assert_not_called()
        self.watch.assert_not_awaited()
        self.ctx.agent_engine.remember_local_reply.assert_not_called()

    async def test_keyboard_and_media_tools_follow_settings_permissions(self):
        self.perms.return_value = policy.Permissions(media=False, keyboard=False)
        for line in ("按空格", "输入测试", "暂停一下"):
            await self.turn(line)
            self.assertNotIn("type_text", self.offers[-1])
            self.assertNotIn("press_hotkey", self.offers[-1])
            self.assertNotIn("media_control", self.offers[-1])
        self.desktop.assert_not_awaited()
        self.perms.return_value = policy.Permissions(keyboard=True, media=True)
        await self.turn("请按右箭头键")
        self.assertIn("press_hotkey", self.offers[-1])
        self.assertIn("type_text", self.offers[-1])

    async def test_spoken_media_shortcuts_still_handle_asr_homophones(self):
        for line in ("赞 停 一 下", "Port Player 快近十五秒", "快 近 10 秒"):
            self.ctx.asr_engine.async_transcribe_np.return_value = line
            await self.turn(self.samples)
        self.assertEqual(self.actions(), [("pause", "auto"), ("seek_forward", "potplayer"), ("seek_forward", "auto")])
        self.assertFalse(self.chats)
        self.backfill.assert_not_called()
        await self.turn("赞停一下")
        self.assertEqual(len(self.chats), 1)
        self.assertEqual(self.desktop.await_count, 3)

    async def test_watch_gate_keeps_commands_separate_even_during_an_interruption(self):
        turns = {}

        async def gate():
            await handler._gate_watching_mic_input(
                self.samples, [image()], UID, self.ctx, NS(send_text=self.send), turns,
            )

        for choice in ("self", "stranger", "playback", "unverified", "enrolling"):
            self.classify.return_value = voice(choice)
            await gate()
        self.ctx.asr_engine.async_transcribe_np.assert_not_awaited()
        self.assertFalse(turns)
        self.classify.return_value = voice("owner")
        with patch.object(handler.jikimao_audio_input, "concat_audio_clips") as merge:
            for current, old_text in (("赞停一下", "前面还没说完的问题"), ("继续", "之前的普通话题"),
                                      ("另一个问题", "暂停一下")):
                self.ctx.asr_engine.async_transcribe_np.return_value = current
                handler._active_turn_states[UID] = {
                    "started_at": time.time(), "input_text": old_text, "audio_buf": self.samples,
                }
                previous = turns[UID] = asyncio.create_task(asyncio.sleep(60))
                try:
                    await gate()
                    self.assertTrue(previous.cancelled())
                    await asyncio.wait_for(turns[UID], 2)
                finally:
                    previous.cancel()
                state = handler._active_turn_states[UID]
                self.assertEqual(state["input_text"], current)
                self.assertEqual(state["merge_count"], 0)
                self.assertNotIn(UID, handler._recent_unspoken_turns)
            merge.assert_not_called()
        self.assertEqual(self.actions(), [("pause", "auto"), ("play", "auto")])
        self.assertEqual(len(self.chats), 1)
        self.backfill.assert_not_called()

    async def test_interrupted_regular_mic_still_checks_speaker_once(self):
        self.ctx.asr_engine.async_transcribe_np.return_value = "停一下视频"
        with patch.object(handler.jikimao_audio_input, "concat_audio_clips") as merge:
            for choice in ("unverified", "owner"):
                self.classify.return_value = voice(choice)
                handler._recent_unspoken_turns[UID] = {"ts": time.time(), "audio_buf": self.samples.copy()}
                tasks = {}
                await handler.handle_conversation_trigger(
                    "mic-audio-end", {}, UID, self.ctx, NS(send_text=self.send), {}, {},
                    NS(get_client_group=lambda uid: None), {UID: self.samples.copy()}, tasks, AsyncMock())
                await asyncio.wait_for(tasks[UID], 2)
                self.assertEqual(self.desktop.await_count, int(choice == "owner"))
            merge.assert_not_called()
        self.assertEqual(self.classify.await_count, 2)
        self.assertEqual(self.ctx.asr_engine.async_transcribe_np.await_count, 2)
        self.backfill.assert_not_called()
