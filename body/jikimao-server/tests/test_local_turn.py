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
from jikimao_server import companion_open as applications, jikimao_memory, jikimao_watch_memory as watch
from jikimao_server.companion_open import ActionFailure
from jikimao_server.conversations import conversation_handler as handler, conversation_utils as utils
from jikimao_server.conversations import single_conversation as single, watch_command
from jikimao_server.desktop_controls import commands, launch_intent, locations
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
            # Simulate a model that tries the action even if its tool was filtered out.
            self.chats.append(batch)
            visible = tools.for_turn([{"name": t.name} for t in tools.catalog()])
            self.offers.append({item["name"] for item in visible})
            for name, args in LOCAL.items():
                result = await tools.invoke(self.ctx.mcp_client, name, args)
                self.rejected.append(result["content_items"][0]["type"])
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
        self.assertEqual(self.rejected, ["error"] * (len(LOCAL) * len(self.chats)))
        self.assertFalse(any(names & LOCAL.keys() for names in self.offers))

    def actions(self):
        return [(c.args[1]["action"], c.args[1]["target"]) for c in self.desktop.await_args_list]

    async def test_plain_clock_question_uses_the_local_bilingual_path_during_playback(self):
        with patch("jikimao_server.time_answer.clock_reply", return_value=("夜の十一時だよ。", "晚上十一点了。")):
            await self.turn("现在几点了？", images=[image()])
        self.assertEqual(self.chats, [])
        self.ctx.agent_engine.remember_local_reply.assert_called_once()
        self.assertEqual(self.ctx.agent_engine.remember_local_reply.call_args.args[1:],
                         ("夜の十一時だよ。", "晚上十一点了。"))
        self.desktop.assert_not_awaited()
        self.open.assert_not_called()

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

    async def test_attached_screen_does_not_hide_local_launch_and_private_asr_corrections(self):
        self.shared.return_value = True
        for phrase, expected in (("私 の パソコン の 仮 三 面 を 開け て 。", "番剧屋"),
                                 ("私 の あの イードライブ の 別 画面 を 上げ て", r"E:\番剧屋"),
                                 ("ちがい ます 。 その 私 の E ドライブ の あの 別 画面 を 打つ だ よ 。",
                                  r"E:\番剧屋")):
            self.ctx.asr_engine.async_transcribe_np.return_value = phrase
            reply = await self.turn(self.samples, [image()])
            self.assertIn("文件夹", reply)
            self.assertEqual(self.open.call_args.args[0].location, expected)
            self.assertEqual(self.ctx.agent_engine.remember_local_reply.call_args.args[0], phrase)
        self.ctx.asr_engine.async_transcribe_np.return_value = "ちょっと 僕 の 救急 あけ で 。"
        await self.turn(self.samples, [image()])
        self.launch.assert_called_once_with(False, "fake.exe", "应用「QQ」")
        await self.turn("帮我打开我电脑上的 QQ", [image()])
        self.assertEqual(self.launch.call_count, 2)
        self.watch.assert_not_awaited()
        self.backfill.assert_not_called()
        self.assertFalse(self.chats)
        self.perms.return_value = policy.Permissions(windows=True)
        for meta, pictures in (({}, [image(), image("upload")]), ({"speaker": "stranger"}, [image()]),
                               ({"proactive_speak": True}, [image()])):
            for line in ("打开 QQ", "关闭 QQ"):
                await self.turn(line, pictures, **meta)
        self.assertEqual(self.launch.call_count, 2)
        self.desktop.assert_not_awaited()

    async def test_mic_misheard_brand_uses_only_this_wav_and_preserves_the_caption(self):
        from jikimao_server import app_catalog
        from jikimao_server.model_policy import GEMINI_API
        heard = []

        async def listen(messages, instruction):
            data = messages[0]["content"][0]["input_audio"]["data"]
            heard.append(base64.b64decode(data)[:4])
            yield '{"kind":"app","name":"Steam"}'

        self.ctx.agent_engine._llm = NS(client=NS(base_url=GEMINI_API, api_key=""), chat_completion=listen)
        line = "帮我打开史迪木。"
        self.ctx.asr_engine.async_transcribe_np.return_value = line
        applications._resolve_app.side_effect = lambda k, config: "fake.exe" if k == "steam" else None
        with patch.object(app_catalog, "game_launch", return_value=None), \
                patch.object(app_catalog, "resolve_spoken_app", return_value=None):
            reply = await self.turn(self.samples, [image()])
        self.assertEqual(heard, [b"RIFF"])
        self.assertIn("启动", reply)
        self.assertEqual(self.ctx.agent_engine.remember_local_reply.call_args.args[0], line)
        self.assertEqual(self.ctx.tts_engine.async_generate_audio.await_args.kwargs["text"], reply.splitlines()[0])
        self.launch.assert_called_once_with(False, "fake.exe", "应用「Steam」")
        self.assertFalse(self.chats)
        self.backfill.assert_not_called()
        self.open.assert_not_called()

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
        self.assertEqual(self.desktop.await_args.args, ("close_app", {"name": "PotPlayer", "force": False}))
        self.assertFalse(self.desktop.await_args.kwargs["allow_force"])
        self.assertEqual(self.watch.await_count, 2)
        await self.turn("停止一起看", [image()], _watch_companion_action="关闭PotPlayer")
        self.desktop.assert_awaited_once()
        self.assertFalse(self.chats)

    async def test_explicit_attachments_cannot_reenable_local_tools_but_keep_image_requests(self):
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

    async def test_explicit_keys_honor_disabled_setting_and_current_focus(self):
        self.perms.return_value = policy.Permissions(media=False)
        for line in ("按空格", "输入测试", "暂停一下"):
            self.assertIn("设置中关闭", await self.turn(line))
        self.desktop.assert_not_awaited()
        self.focus.assert_not_called()
        self.perms.return_value = policy.Permissions(keyboard=True)
        await self.turn("请按右箭头键")
        self.desktop.assert_awaited_once()
        self.assertEqual(self.desktop.await_args.args[1]["keys"], "right")
        self.assertEqual(self.desktop.await_args.kwargs["expected_token"], "x" * 64)
        self.focus.side_effect = ["x" * 64, "y" * 64]
        self.assertIn("前台", await self.turn("按回车"))
        self.desktop.assert_awaited_once()
        self.assertFalse(self.chats)

    async def test_spoken_aliases_preserve_transcript_and_exact_bt_suffix(self):
        for line, expected in (("帮 我 打 开 一 盘 的 番 句 屋", r"E:\番剧屋"),
                               ("打开伊盘的番剧乌 b t", r"E:\番剧屋bt")):
            self.ctx.asr_engine.async_transcribe_np.return_value = line
            await self.turn(self.samples, [image()])
            self.assertEqual(self.open.call_args.args[0].location, expected)
            self.assertEqual(self.ctx.agent_engine.remember_local_reply.call_args.args[0], line)
        for line in ("赞 停 一 下", "Port Player 快近十五秒", "快 近 10 秒"):
            self.ctx.asr_engine.async_transcribe_np.return_value = line
            await self.turn(self.samples)
        self.assertEqual(self.actions(), [("pause", "auto"), ("seek_forward", "potplayer"), ("seek_forward", "auto")])
        self.assertFalse(self.chats)
        self.backfill.assert_not_called()
        await self.turn("赞停一下")
        await self.turn("打开一盘的番句屋")
        self.assertEqual(len(self.chats), 2)
        self.assertEqual(self.open.call_count, 2)
        self.assertEqual(self.desktop.await_count, 3)

    async def test_polite_spoken_drive_request_and_follow_up_use_local_receipt(self):
        self.shared.return_value = True
        with patch.object(utils.jikimao_audio_input, "audio_np_to_wav_b64", return_value=None):
            for line in ("今 は e ドライブ の 架空 画面 を 開け て くれ ます か ?",
                         "じゃあ、Eドライブのアニメのフォルダを開いてもらってもいいですか"):
                self.ctx.asr_engine.async_transcribe_np.return_value = line
                reply = await self.turn(self.samples, [image()])
                self.assertIn("找到了，我来打开这个文件夹。", reply)
                self.assertNotIn("已请求打开文件夹", reply)
                self.assertEqual(self.open.call_args.args[0].location, r"E:\番剧屋")
                self.assertEqual(self.ctx.agent_engine.remember_local_reply.call_args.args[0], line)
                self.ctx.asr_engine.async_transcribe_np.return_value = "なんで 開け て くれ ない の ?"
                self.assertIn("窗口有没有弹出来我还看不到", await self.turn(self.samples, [image()]))
        self.assertEqual(self.open.call_count, 2)
        self.launch.assert_not_called()
        self.watch.assert_not_awaited()
        self.assertFalse(self.chats)

    async def test_drive_aliases_do_not_rewrite_typed_input_or_other_drives(self):
        phrase = "Eドライブの架空画面を開けてくれますか"
        self.assertIn("还没执行", await self.turn(phrase))
        self.assertIn("还没执行", await self.turn("为什么没打开"))
        self.ctx.asr_engine.async_transcribe_np.return_value = phrase.replace("E", "D")
        self.assertIn("还没执行", await self.turn(self.samples))
        self.assertIn("本机文件夹", await self.turn("你能打开文件夹吗"))
        self.open.assert_not_called()
        self.launch.assert_not_called()
        self.assertFalse(self.chats)
        self.ctx.asr_engine.async_transcribe_np.return_value = phrase
        await self.turn(self.samples, _turn_state={"audio_buf": self.samples})
        self.assertEqual(self.open.call_args.args[0].location, r"E:\番剧屋")
        await self.turn("Eドライブの番剧屋btを開けてくださいませんか")
        self.assertEqual(self.open.call_args.args[0].location, r"E:\番剧屋bt")
        self.assertEqual(self.open.call_count, 2)

    async def test_failed_request_reports_the_error_without_replaying_or_crossing_turns(self):
        self.open.return_value = ActionFailure("没有找到这个本地目标，请核对盘符和完整名称。")
        self.assertIn("没有找到", await self.turn("打开E盘的番剧屋"))
        self.assertIn("没有找到", await self.turn("怎么还没打开"))
        self.assertFalse(self.chats)
        await self.turn("上次我们一起看了什么")
        await self.turn("怎么还没打开")
        self.assertEqual(len(self.chats), 2)
        self.open.assert_called_once()
        self.launch.assert_not_called()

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
