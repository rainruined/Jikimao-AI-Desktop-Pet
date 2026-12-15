"""Real turn dispatch with a fake desktop, no network, profile writes or media devices."""
import asyncio
import json
import time

import numpy as np
from contextlib import ExitStack
from types import SimpleNamespace as NS
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from jikimao_server import companion_tools, jikimao_watch_memory as watch
from jikimao_server.conversations import conversation_handler as conversation, single_conversation as single
from jikimao_server.conversations.watch_command import apply_watch_command, clear_watch_context, watch_context
from jikimao_server.watch_intent import semantic_watch_option, watch_companion_action, watch_request
from jikimao_server.conversations import watch_command as commands
from jikimao_server.message_handler import message_handler
from jikimao_server.websocket_handler import WebSocketHandler

FRAME = "data:image/jpeg;base64,ZmFrZQ=="
UID = "screen-chat-test"


class WatchCommand(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.stack = stack
        stack.enter_context(patch.object(conversation, "_recent_unspoken_turns", {}))
        stack.enter_context(patch.object(conversation, "_active_turn_states", {}))
        stack.enter_context(patch.object(conversation, "_manual_watch_order", {}))
        stack.enter_context(patch.object(conversation, "_client_task_locks", {}))
        stack.enter_context(patch.object(watch, "_sessions", {}))
        stack.enter_context(patch.object(watch, "ENABLED", True))
        self.audio = stack.enter_context(patch.object(watch, "jikimao_desktop_audio"))
        stack.enter_context(patch.object(watch, "_get_foreground_window_title", return_value=""))
        stack.enter_context(patch.object(watch.jikimao_anime_memory, "schedule_record_session"))
        stack.enter_context(patch.object(single.jikimao_reminders, "bump_owner_turn"))
        stack.enter_context(patch.object(single, "finalize_conversation_turn", AsyncMock()))
        self.handler = WebSocketHandler(None)
        self.events, self.batches = [], []

        # Stopping is acknowledged locally. Observe the real turn input
        # before routing, and replace only the final audio/output transport.
        build = single.create_batch_input
        self.model_calls, self.replies = [], []

        def capture(**kwargs):
            batch = build(**kwargs)
            self.batches.append(batch)
            return batch

        async def output(*, output, **kwargs):
            self.replies.append(output.display_text.text)
            return output.display_text.text

        stack.enter_context(patch.object(single, "create_batch_input", capture))
        stack.enter_context(patch.object(single, "process_agent_output", output))

        async def no_tools(batch):
            self.model_calls.append(batch)
            if False:
                yield

        self.ctx = NS(
            agent_engine=NS(chat=no_tools), mcp_client=None, asr_engine=None,
            tts_engine=None, translate_engine=None, live2d_model=None, history_uid="",
            character_config=NS(conf_uid="jikimao_001", human_name="me", character_name="test", avatar=""),
        )

    async def asyncTearDown(self):
        conversation.clear_input_state(UID)
        clear_watch_context(UID)
        watch.cleanup_client(UID)
        message_handler.cleanup_client(UID)

    async def send(self, payload):
        event = json.loads(payload)
        if event["type"] != "jikimao-screen":
            return
        self.events.append(event["on"])
        if not event["on"]:
            message_handler.handle_message(UID, {**event, "type":"jikimao-watch-state"})
        await self.handler._handle_jikimao_watch_state(None, UID, event)
        if event["on"]:
            data = {"type": "jikimao-watch-frame", "request_id": event["request_id"], "image": FRAME}
            message_handler.handle_message(UID, data)
            await self.handler._handle_jikimao_watch_frame(None, UID, data)

    async def test_direct_start_then_stop_without_model_tool_or_mcp(self):
        await single.process_single_conversation(self.ctx, self.send, UID, "看一下屏幕，我在干嘛")
        self.assertEqual(self.events, [True])
        self.assertTrue(watch.is_shared(UID))
        self.assertEqual(self.batches[0].metadata["watch_command"], "visible")
        self.assertEqual(self.batches[0].images[0].data, FRAME)
        screenshot = [{"source": "screen", "data": FRAME, "mime_type": "image/jpeg"}]
        await single.process_single_conversation(self.ctx, self.send, UID, "看屏幕", images=screenshot)
        self.assertEqual(self.events, [True])
        await single.process_single_conversation(self.ctx, self.send, UID, "停止看屏幕", images=screenshot)
        self.assertEqual(self.events, [True, False])
        self.assertIsNone(self.batches[-1].images)
        self.assertEqual(self.batches[-1].metadata["watch_command"], "stopped")
        self.assertFalse(watch.is_shared(UID))
        self.assertEqual(len(self.model_calls), 2)
        self.assertIn("屏幕共享关好了", self.replies[-1])

    async def test_unrelated_or_stale_frames_do_not_satisfy_a_new_turn(self):
        async def wrong_socket(payload):
            request = json.loads(payload)
            data = {"type": "jikimao-watch-frame", "request_id": request["request_id"], "image": FRAME}
            message_handler.handle_message("other", data)
            message_handler.handle_message(UID, {**data, "request_id": "previous"})

        status, images = await apply_watch_command("start_watching_screen", UID, wrong_socket, [], timeout=.02)
        self.assertEqual((status, images), ("waiting", []))
        self.assertFalse(watch.is_shared(UID))
        self.audio.touch.assert_not_called()

    async def test_no_capture_for_automatic_or_other_speakers(self):
        for meta in ({"speaker": "stranger"}, {"proactive_speak": True}, {"skip_history": True},
                     {"skip_memory": True}):
            await single.process_single_conversation(self.ctx, self.send, UID, "看屏幕", metadata=meta)
        self.assertEqual(self.events, [])
        self.audio.touch.assert_not_called()

    async def test_missing_desktop_source_reports_failure(self):
        async def failed(payload):
            request = json.loads(payload)
            if request["type"] != "jikimao-screen":
                return
            message_handler.handle_message(UID, {"type": "jikimao-watch-frame",
                                                 "request_id": request["request_id"], "failed": True})
        await single.process_single_conversation(self.ctx, failed, UID, "看看我的屏幕")
        self.assertEqual(self.batches[0].metadata["watch_command"], "failed")
        self.assertIsNone(self.batches[0].images)
        self.assertFalse(watch.is_shared(UID))

    def test_direct_phrasing_and_local_speech_recognition(self):
        for phrase in ("打开屏幕", "开启屏幕", "把屏幕打开", "能把看屏幕打开一下吗", "开一下屏幕",
                       "打开屏幕，看看我在看什么", "请你看我的屏幕，告诉我，你看见了什么。", "你能看到我的屏幕吗？",
                       "你能不能看一下我现在的屏幕", "你能帮我打开屏幕看一下吗", "吉其猫看看屏幕。", "你能看一下我的屏幕吗？", "看 一 下 屏 幕", "Gemini 娘，看看屏幕",
                       "看看屏幕，然后告诉我你看到了什么", "你看看我的电脑屏幕", "开启看屏幕", "打开一起看",
                       "你看看屏幕上我正在做什么", "帮我看看屏幕上是什么", "你现在看一眼屏幕，然后告诉我我在干什么。"):
            self.assertEqual(companion_tools.watch_request(phrase), "start_watching_screen", phrase)
        for phrase in ("关闭屏幕", "关闭看屏幕", "关一下看屏幕", "把看屏幕关了吧", "关掉看屏幕功能",
                       "好了，别看了", "关闭你的屏幕共享", "你把屏幕共享关掉", "不用看我的屏幕了", "关闭看屏幕模式", "停止看屏幕", "别看屏幕了"):
            self.assertEqual(companion_tools.watch_request(phrase), "stop_watching_screen", phrase)
        for phrase in ("不要打开屏幕", "别关闭看屏幕", "屏幕关了吗", "打开屏幕保护程序", "打开屏幕录制",
                       "怎么打开屏幕", "她说打开屏幕", "打开屏幕的意思是什么", "我们上次一起看的番是什么？", "她说，你看一下屏幕", "你为什么不看屏幕", "看屏幕功能怎么开",
                       "看屏幕依然不正常", "我让她看屏幕她不会自动开", "看屏幕，别打开", "等会再看屏幕",
                       "截图里写着‘你看屏幕’", "上次看屏幕的时候", "如果需要就看屏幕", "我说的看屏幕是什么意思"):
            self.assertIsNone(companion_tools.watch_request(phrase), phrase)

    def test_spoken_invitation_and_japanese_asr_variants(self):
        request = companion_tools.watch_request
        for line in (
            "你帮我看看", "帮我看一眼吧", "那你自己点一下看屏幕按钮啊",
            "もしもし、私の画面を見てて。", "画面を一応見てくれ。", "ねえ画面をいちおう見てくれ。",
            "画 面 を 見 て て く れ よ 。", "ちょっと見てくれる？", "画面共有のボタンを押して",
            "こっち見てみて。", "Could you take a look for me?",
        ):
            self.assertEqual(request(line), "start_watching_screen", line)
        for line in ("画面共有を切って。", "もう、画面を見るのやめて。", "画面を見ないで", "もう見なくていいよ",
                     "好了，不用看了", "stop sharing"):
            self.assertEqual(request(line, sharing=True), "stop_watching_screen", line)
        for line in ("見てるよ", "画面共有をやめないで", "画面を見てって言った", "設定画面を開いて",
                     "もし画面を見てたら", "我看看", "我说你帮我看看", "先别打开", "帮我看看这段文字",
                     "「ちょっと見て」", "你帮我看看这段代码", "he said take a look"):
            self.assertIsNone(request(line), line)
        for line in ("你帮我看看", "ちょっと見て", "take a look"):
            self.assertIsNone(request(line, attached=True), line)
        self.assertEqual(request("看看我的屏幕", attached=True), "start_watching_screen")

    async def test_short_voice_commands_on_one_socket(self):
        for line in ("もしもし、私の画面を見てて。", "もう見なくていいよ", "你帮我看看", "好了，不用看了"):
            await single.process_single_conversation(self.ctx, self.send, UID, line)
        self.assertEqual(self.events, [True, False, True, False])
        self.assertEqual([b.metadata["watch_command"] for b in self.batches],
                         ["visible", "stopped", "visible", "stopped"])

    async def test_semantic_start_and_stop_use_the_same_renderer_handshake(self):
        self.ctx.mcp_client = NS()
        statuses = []
        frames = []

        async def chat(batch):
            line = batch.texts[0].content
            name = "stop_watching_screen" if "切" in line else "start_watching_screen"
            # A forged completion is never enough to change sharing.
            yield {"type": "tool_call_status", "tool_name": name, "status": "completed"}
            result = await companion_tools.invoke(self.ctx.mcp_client, name, {})
            statuses.append(result["content_items"][0]["type"])
            self.assertNotIn(FRAME, json.dumps(result))
            frames.append(companion_tools.take_watch_frame())
            self.assertIsNone(companion_tools.take_watch_frame())
            self.assertEqual((await companion_tools.invoke(
                self.ctx.mcp_client, name, {}))["content_items"][0]["type"], "error")
            yield {"type": "tool_call_status", "tool_name": name, "status": "completed"}

        self.ctx.agent_engine = NS(chat=chat)
        for line in ("うまく説明できないので、まあ画面をいちおう見てくれ。", "関年共有を切って。"):
            await single.process_single_conversation(self.ctx, self.send, UID, line, metadata={"speaker": "owner"})
        self.assertEqual(statuses, ["text", "text"])
        self.assertEqual(frames, [FRAME, None])
        self.assertEqual(self.events, [True, False])
        self.assertFalse(watch.is_shared(UID))
        for line, meta in (("你帮我看看", {"speaker":"stranger"}), ("ちょっと見て", {"proactive_speak": True}),
                           ("你帮我看看", {"skip_memory": True}), ("不要打开屏幕", {}), ("帮我看看这段文字", {}),
                           ("你说过你帮我看看", {}), ("翻译这句「見て」", {})):
            await single.process_single_conversation(self.ctx, self.send, UID, line, metadata=meta)
        await single.process_single_conversation(self.ctx, self.send, UID, "你帮我看看",
                                                 images=[{"source":"camera","data":FRAME,"mime_type":"image/jpeg"}])
        self.assertEqual(self.events, [True, False])
        self.assertTrue(all(value == "error" for value in statuses[2:]))

    async def test_voice_commands_during_thought_are_not_merged_with_previous_words(self):
        # Simulate a verified microphone input and an answer still in progress.
        voice = NS(decision="owner", score=.9, threshold=.4)
        self.stack.enter_context(patch.object(conversation.mic_filter, "classify", AsyncMock(return_value=voice)))
        self.stack.enter_context(patch.object(conversation.mic_filter, "report", AsyncMock()))
        self.stack.enter_context(patch.object(conversation, "jikimao_desktop_audio"))
        self.stack.enter_context(patch.object(conversation, "jikimao_voiceprint"))
        self.ctx.agent_engine.handle_interrupt = lambda text: None
        self.ctx.asr_engine = NS(async_transcribe_np=AsyncMock(side_effect=["打开屏幕。", "关闭看屏幕。"]))
        samples = np.ones(16000, dtype=np.float32) * .05
        turns = {}
        for index, expected in enumerate(["visible", "stopped"]):
            conversation._active_turn_states[UID] = {
                "started_at": time.time(), "input_text": "之前的普通问题", "audio_buf": samples,
            }
            old = turns[UID] = asyncio.create_task(asyncio.sleep(60))
            await conversation._gate_watching_mic_input(
                audio_buf=samples, images=[{"source":"screen","data":FRAME}] if index else [],
                client_uid=UID, context=self.ctx, websocket=NS(send_text=self.send),
                current_conversation_tasks=turns, watching_screen=bool(index),
            )
            self.assertTrue(old.cancelled())
            await asyncio.wait_for(turns[UID], 2)
            self.assertEqual(self.batches[-1].metadata["watch_command"], expected)
            self.assertEqual(conversation._active_turn_states[UID]["merge_count"], 0)
            self.assertNotIn(UID, conversation._recent_unspoken_turns)
        self.assertEqual(self.events, [True, False])
        self.assertEqual(self.batches[0].images[0].data, FRAME)
        self.assertIsNone(self.batches[-1].images)
        self.assertFalse(watch.is_shared(UID))

    async def test_stale_stop_ack_cannot_claim_capture_closed(self):
        async def wrong_ack(payload):
            message_handler.handle_message(UID, {"type":"jikimao-watch-state","on":False,"request_id":"old"})
        status, images = await apply_watch_command(
            "stop_watching_screen", UID, wrong_ack, [{"source":"screen","data":FRAME}], timeout=.01)
        self.assertEqual((status, images), ("stopping", []))

    async def test_new_command_after_an_interrupted_question_still_checks_the_speaker(self):
        samples = np.ones(20000, dtype=np.float32) * .04
        self.ctx.asr_engine = NS(async_transcribe_np=AsyncMock(return_value="打开屏幕。"))
        classify = self.stack.enter_context(patch.object(conversation.mic_filter, "classify", AsyncMock()))
        self.stack.enter_context(patch.object(conversation.mic_filter, "report", AsyncMock()))
        for decision in ("unverified", "owner"):
            classify.return_value = NS(decision=decision, score=.9, threshold=.4)
            conversation._recent_unspoken_turns[UID] = {"ts": time.time(), "audio_buf": samples.copy()}
            tasks = {}
            await conversation.handle_conversation_trigger(
                "mic-audio-end", {}, UID, self.ctx, NS(send_text=self.send), {}, {},
                self.handler.chat_group_manager, {UID:samples.copy()}, tasks, AsyncMock())
            await asyncio.wait_for(tasks[UID], 2)
            self.assertEqual(len(classify.await_args.args[0]), len(samples))
            self.assertEqual(self.events, [True] if decision == "owner" else [])
        self.assertEqual(self.ctx.asr_engine.async_transcribe_np.await_count, 2)
        self.assertEqual(self.batches[-1].metadata["watch_command"], "visible")

    def test_invitations_and_signoffs_are_resolved_against_current_sharing(self):
        request = companion_tools.watch_request
        for phrase in (
            "一起来看视频吧", "开启视频陪看", "一緒に動画を見よう", "let's watch a video together",
            "一起来看番吧！", "咱们一起来看一集动画吧", "吉琪猫，跟我一起看一集动画好不好？",
            "我们一起看翻吧。", "一起看各番吧", "来，一起来看个新番吧", "看番吧", "我们一起看一会儿吧",
            "<|zh|><|NEUTRAL|><|Speech|><|withitn|>一 起 来 看 番 吧。",
            "はいはい。じゃあ、一緒 に アニメ を 見よう。", "一緒に アニメ 見よ っか。",
            "じゃ、アニメを一緒に観ようよ", "いっしょに映画をみましょうか", "画面を見てくれたら助かる",
        ):
            self.assertEqual(request(phrase), "start_watching_screen", phrase)
        for phrase in ("停止一起看视频", "结束视频陪看", "关闭视频陪看"):
            self.assertEqual(request(phrase, sharing=True), "stop_watching_screen", phrase)
        for phrase in ("帮我暂停视频", "暂停视频", "昨天一起看了什么视频", "别开启视频陪看", "视频陪看用量"):
            self.assertIsNone(request(phrase, sharing=True), phrase)
        for phrase in (
            "好的今天就到这里", "好了。咱们今天就先看到这儿吧！", "好啦，今天就到这，我去睡觉了。晚安！",
            "那我们先不看了，明天接着看吧", "今天就看到这里吧。明天再看。", "先到这里，拜拜",
            "はいはい。じゃあ、今日はここまでにしよう。", "じゃ、今日はこれで終わり。",
            "そうだね。はい、おしまい。 今日は ここ までね。 もう寝よう。", "じゃあ今日はここまで。おやすみ。",
            "は い、今日はここ まで で い いよ。", "今日は ここ まで ね。 僕は寝ます。",
            "じゃ今日はこの辺にしよう。", "はいはい今日はこれでおしまいです。",
        ):
            self.assertIsNone(request(phrase), phrase)
            self.assertIsNone(semantic_watch_option(phrase, sharing=False), phrase)
            self.assertEqual(request(phrase, sharing=True), "stop_watching_screen", phrase)

    def test_no_transition_for_reported_deferred_or_unrelated_speech(self):
        for phrase in (
            "她说一起来看番吧", "你早上说要一起看电影", "我之前说过今天就到这里", "那句台词是今天就到这里",
            "你昨天一起看番吗", "明天一起看番吧", "你不是说今天就到这里吗？", "今天就到这里？", "今天就到这里的意思是什么",
            "你是不是已经打开屏幕了", "屏幕打开了", "我不想让你关闭屏幕", "先别关看屏", "翻译一下帮我看看",
            "别看屏幕了吗", "已经关闭屏幕了吧", "今天就到这里？我们继续看", "暂停播放", "先暂停一下", "把视频暂停",
            "画面共有をやめないで", "画面共有を切らないで", "今日はここまで？", "今日はここまでって言ってたよ",
            "『一緒にアニメを見よう』", "明日、一緒に見ようよ", "昨日一緒に見たよね", "一時停止して", "再生を止めて",
            "let's watch anime tomorrow", "stop playing", "don't stop watching",
        ):
            for sharing in (False, True):
                self.assertIsNone(companion_tools.watch_request(phrase, sharing=sharing), phrase)
                self.assertIsNone(semantic_watch_option(phrase, sharing=sharing), phrase)
        for phrase in ("晚安", "先去睡了", "おやすみなさい", "もう寝ます", "作业今天就到这里",
                       "この映画はここまででいい", "这集结束了", "刚刚说到这里"):
            self.assertIsNone(companion_tools.watch_request(phrase, sharing=True), phrase)

    async def test_signoff_cancels_pending_start_even_after_answer_interruption(self):
        requested = asyncio.Event()
        starts = []

        async def delayed(payload):
            event = json.loads(payload)
            if event["type"] == "jikimao-screen" and event["on"]:
                starts.append(event)
                requested.set()
            else:
                await self.send(payload)

        first = asyncio.create_task(single.process_single_conversation(self.ctx, delayed, UID, "一起来看番吧"))
        await asyncio.wait_for(requested.wait(), 1)
        self.assertFalse(watch.is_shared(UID))
        self.assertTrue(watch_context(UID))
        first.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await first
        await single.process_single_conversation(self.ctx, delayed, UID, "好的，今天就到这里。")
        self.assertEqual(self.events, [False])
        self.assertEqual(self.batches[-1].metadata.get("watch_command"), "stopped")
        await self.handler._handle_jikimao_watch_state(None, UID, starts[0])
        self.assertFalse(watch_context(UID))
        self.audio.touch.assert_not_called()

    async def test_failed_stop_receipt_is_never_a_success_or_permission_to_resume(self):
        for state in (dict(on=False, failed=True), dict(on=True), dict(on=None)):
            await single.process_single_conversation(self.ctx, self.send, UID, "帮我看看")
            self.assertTrue(watch.is_shared(UID))

            async def not_ended(payload):
                event = json.loads(payload)
                if event["type"] != "jikimao-screen":
                    return
                self.assertFalse(watch.is_shared(UID))
                data = {**event, **state, "type": "jikimao-watch-state"}
                message_handler.handle_message(UID, data)
                await self.handler._handle_jikimao_watch_state(None, UID, data)

            images = [{"source": "screen", "data": FRAME, "mime_type": "image/jpeg"}]
            await single.process_single_conversation(self.ctx, not_ended, UID, "じゃあ、今日はここまでね。", images)
            self.assertEqual(self.batches[-1].metadata.get("watch_command"), "stopping")
            self.assertIn("还没确认", self.replies[-1])
            self.assertNotIn("关好了", self.replies[-1])
            self.assertFalse(watch_context(UID))
            self.assertIsNone(self.batches[-1].images)

    async def test_signoff_uses_renderer_state_even_when_watch_memory_is_off(self):
        with patch.object(watch, "ENABLED", False):
            await single.process_single_conversation(self.ctx, self.send, UID, "一起来看番吧")
            self.assertFalse(watch.is_shared(UID))
            self.assertTrue(watch_context(UID))
            await single.process_single_conversation(self.ctx, self.send, UID, "今夜はここまで")
            self.assertEqual(self.events, [True, False])
            self.assertEqual([b.metadata["watch_command"] for b in self.batches], ["visible", "stopped"])
            self.audio.touch.assert_not_called()

    async def test_only_verified_current_owner_turn_can_interrupt_to_end_a_session(self):
        await single.process_single_conversation(self.ctx, self.send, UID, "一起来看番吧")
        voice = NS(decision="owner", score=.9, threshold=.4, pet_score=0)
        self.ctx.asr_engine = NS(async_transcribe_np=AsyncMock(return_value="はいはい。じゃあ今日はここまで。"))
        self.stack.enter_context(patch.object(conversation.mic_filter, "classify", AsyncMock(return_value=voice)))
        self.stack.enter_context(patch.object(conversation.mic_filter, "report", AsyncMock()))
        samples = np.ones(16000, dtype=np.float32) * .05
        tasks = {}
        for decision in ("stranger", "self", "unverified", "playback", "enrolling", "owner"):
            voice.decision = decision
            await conversation._gate_watching_mic_input(samples, [], UID, self.ctx, NS(send_text=self.send), tasks)
            if decision != "owner":
                self.assertFalse(tasks)
                self.ctx.asr_engine.async_transcribe_np.assert_not_awaited()
                self.assertTrue(watch.is_shared(UID))
        await asyncio.wait_for(tasks[UID], 2)
        self.assertEqual(self.events, [True, False])

    def test_combined_stop_requires_two_independent_imperatives(self):
        for line in (
            "じゃ、今日はここまで。ポット プレイヤー を 閉め て、そして私の画面を見ないでくれよ。",
            "はい。おしまい ポットプレーヤー を 閉じて それから 画 面 を 見 ないで。",
            "もう画面共有を切って。そして PotPlayer を閉じて。",
            "好了，今天就到这，把 PotPlayer 关掉，然后停止共享屏幕。",
            "别再看我的屏幕了，顺便关闭 PotPlayer",
            "好的，今天就到这里。然后关掉PotPlayer",
            "もう見なくていいよ、そしてポットプレイヤーを閉じて",
        ):
            self.assertEqual(watch_request(line, sharing=True), "stop_watching_screen", line)
            self.assertTrue(watch_companion_action(line), line)
            self.assertIsNone(semantic_watch_option(line, sharing=True), line)
        for line in ("关掉播放器，然后停止看屏幕", "画面共有を切って、そしてブラウザを閉めて",
                     "おしまい。画面をもう見ないでほしい", "画面の共有を閉めて"):
            self.assertEqual(watch_request(line, sharing=True), "stop_watching_screen", line)
            self.assertIsNone(watch_companion_action(line))
        for line in (
            "你还在看屏幕吗", "画面をまだ見ている？", "お前、見てるんじゃないですか",
            "設定画面を閉じて", "画面共有を切らないで、そしてポットプレイヤーを閉めて",
            "告诉我这句什么意思，关闭PotPlayer，然后停止看屏", "翻訳して「画面を見ないで」",
            "もし画面を見てたらポットプレイヤーを閉じて", "画面共有を切ってって言ってたよ",
            "关闭 PotPlayer 然后请别关共享屏幕", "暂停播放", "今天就到这里？继续看吧",
            "我让你关掉播放器，然后关闭屏幕共享了吗", "画面を見ないで、そしてポットプレイヤーを閉じないで",
        ):
            self.assertIsNone(watch_request(line, sharing=True), line)
            self.assertIsNone(watch_companion_action(line), line)
        self.assertIsNone(semantic_watch_option("じゃ、そろそろ閉めてよ。", sharing=False))

    def test_correction_only_revokes_an_existing_share(self):
        for line in (
            "ちょっと、君まだ見っ てる んじゃ ない ですか。そしてサンプルもまだ閉じてない。",
            "いや、お前 見っ てる んじゃ ない で すか。",
            "まだ 画面 を 見ているんじゃないですか？", "画面をまだ見てるじゃん",
            "都让你别看屏幕了，你怎么还在看？",
        ):
            self.assertEqual(watch_request(line, sharing=True), "stop_watching_screen", line)
            self.assertIsNone(watch_companion_action(line))
            self.assertIsNone(watch_request(line, sharing=False), line)
            self.assertIsNone(semantic_watch_option(line, sharing=False), line)

    async def test_ws_stop_is_already_sent_if_next_input_cancels_reply(self):
        await single.process_single_conversation(self.ctx, self.send, UID, "打开看屏幕")
        stops, turns = [], {}

        async def deferred(payload):
            event = json.loads(payload)
            if event["type"] == "jikimao-screen":
                stops.append(event)

        # The receive loop must return to read the receipt. Cancel before
        # process_single_conversation has had a chance to start.
        await asyncio.wait_for(conversation.handle_conversation_trigger(
            "text-input", {"text": "好的，今天就到这里"}, UID, self.ctx,
            NS(send_text=deferred), {}, {}, self.handler.chat_group_manager, {}, turns, AsyncMock()), .5)
        self.assertEqual([event["on"] for event in stops], [False])
        self.assertFalse(watch_context(UID))
        turns[UID].cancel()
        await asyncio.gather(turns[UID], return_exceptions=True)
        waiting = list(commands._stops[UID])
        self.assertFalse(waiting[0].cancelled())
        message_handler.handle_message(UID, {**stops[0], "type": "jikimao-watch-state"})
        self.assertEqual(await asyncio.gather(*waiting), [("stopped", [])])
        self.assertNotIn(UID, commands._stops)
        self.assertEqual(len(stops), 1)

    async def test_slow_stop_survives_a_newer_chat_but_not_a_newer_share_request(self):
        voice = NS(decision="owner", score=.91, threshold=.4)
        self.stack.enter_context(patch.object(conversation.mic_filter, "classify", AsyncMock(return_value=voice)))
        self.stack.enter_context(patch.object(conversation.mic_filter, "report", AsyncMock()))
        for newer, expected in (("现在是几点", [True, False]), ("再看看屏幕", [True, True])):
            self.events.clear()
            await single.process_single_conversation(self.ctx, self.send, UID, "打开屏幕")
            ready, finish, turns = asyncio.Event(), asyncio.Event(), {}

            async def delayed(_):
                ready.set()
                await finish.wait()
                return "今日はここまでにしよう"

            self.ctx.asr_engine = NS(async_transcribe_np=delayed)
            gate = asyncio.create_task(conversation._gate_watching_mic_input(
                np.ones(16000, dtype=np.float32) * .05, [], UID, self.ctx, NS(send_text=self.send), turns))
            await asyncio.wait_for(ready.wait(), 1)
            await conversation.handle_conversation_trigger(
                "text-input", {"text": newer}, UID, self.ctx, NS(send_text=self.send), {}, {},
                self.handler.chat_group_manager, {}, turns, AsyncMock())
            newer_turn = turns[UID]
            await asyncio.wait_for(newer_turn, 1)
            finish.set()
            await asyncio.wait_for(gate, 1)
            self.assertEqual(self.events, expected)
            self.assertIs(turns[UID], newer_turn)
            self.assertEqual(watch_context(UID), expected[-1])

    async def test_late_start_is_cancelled_by_id_and_cleanup_failure_cannot_block_revocation(self):
        old = {"on": True, "request_id": "old-opening"}
        sock = NS(send_text=AsyncMock())
        await self.handler._handle_jikimao_watch_state(sock, UID, old)
        cancel = json.loads(sock.send_text.await_args.args[0])
        self.assertEqual(cancel, {"type": "jikimao-screen", "on": False, "cancel_request_id": "old-opening"})
        self.assertFalse(watch_context(UID))
        with patch.object(watch, "stop_watching", side_effect=RuntimeError("archive unavailable")):
            status, images = await apply_watch_command("stop_watching_screen", UID, self.send, [])
        self.assertEqual((status, images), ("stopped", []))
        self.assertEqual(self.events, [False])

    async def test_failed_transmission_never_grants_an_additional_action(self):
        async def disconnected(payload):
            if json.loads(payload)["type"] == "jikimao-screen":
                raise ConnectionError("synthetic")

        await single.process_single_conversation(
            self.ctx, disconnected, UID, "停止看屏，然后关闭 PotPlayer",
            metadata={"_watch_companion_action": "关闭 PotPlayer"})
        self.assertEqual(self.batches[-1].metadata["watch_command"], "stop_failed")
        self.assertNotIn("_watch_companion_action", self.batches[-1].metadata)
        self.assertIn("没能发出去", self.replies[-1])
        self.assertFalse(self.model_calls)

    async def test_correction_retries_unconfirmed_close_only_and_legacy_dual_receipt(self):
        async def failed(payload):
            event = json.loads(payload)
            if event["type"] == "jikimao-screen":
                message_handler.handle_message(UID, {**event, "type": "jikimao-watch-state", "failed": True})

        await single.process_single_conversation(self.ctx, self.send, UID, "打开共享屏幕")
        await single.process_single_conversation(self.ctx, failed, UID, "停止共享屏幕")
        self.assertTrue(commands.retry_watch_stop(UID))
        self.assertFalse(watch_context(UID))
        self.assertFalse(watch.is_shared(UID))

        async def legacy(payload):
            if json.loads(payload)["type"] == "jikimao-screen":
                await self.handler._handle_jikimao_watch_state(None, UID, {"on": False})
            await self.send(payload)

        await single.process_single_conversation(self.ctx, legacy, UID, "まだ画面を見てるじゃん")
        self.assertEqual(self.batches[-1].metadata["watch_command"], "stopped")
        self.assertFalse(commands.retry_watch_stop(UID))
        self.assertEqual(self.events, [True, False])
        self.assertEqual(len(self.model_calls), 1)

    async def test_reopening_while_waiting_does_not_claim_success_or_close_player(self):
        await single.process_single_conversation(self.ctx, self.send, UID, "打开看屏幕")
        stops, turns = [], {}

        async def delayed(payload):
            event = json.loads(payload)
            if event["type"] == "jikimao-screen":
                stops.append(event)

        with patch.object(companion_tools, "direct_local_action", AsyncMock()) as action:
            await conversation.handle_conversation_trigger(
                "text-input", {"text": "关闭共享屏幕，然后关闭 PotPlayer"}, UID, self.ctx,
                NS(send_text=delayed), {}, {}, self.handler.chat_group_manager, {}, turns, AsyncMock())
            await asyncio.sleep(0)
            await self.handler._handle_jikimao_watch_state(None, UID, {"on": True})
            message_handler.handle_message(UID, {**stops[0], "type": "jikimao-watch-state"})
            await asyncio.wait_for(turns[UID], 1)
            action.assert_not_awaited()
        self.assertTrue(watch_context(UID))
        self.assertEqual(self.replies, [])

    async def test_hung_send_has_a_deadline_and_cannot_authorize_software(self):
        async def blocked(payload):
            await asyncio.sleep(60)

        result = await asyncio.wait_for(apply_watch_command(
            "stop_watching_screen", UID, blocked, [], timeout=.02), 1)
        self.assertEqual(result, ("stop_failed", []))
        self.assertFalse(message_handler._response_events.get(UID))

    async def test_reusing_socket_for_new_role_stops_old_renderer_track(self):
        from jikimao_server import jikimao_memory, websocket_handler as ws

        async def switch(sock, name):
            self.ctx.character_config.conf_uid = "fixture-next"

        self.ctx.handle_config_switch = switch
        self.ctx.agent_engine.set_memory_from_history = lambda *args: None
        self.handler.client_contexts[UID] = self.ctx
        self.stack.enter_context(patch.object(self.handler, "_is_client_busy", return_value=False))
        self.stack.enter_context(patch.object(self.handler, "_start_role_timers"))
        self.stack.enter_context(patch.object(ws, "resume_history", return_value="synthetic"))
        self.stack.enter_context(patch.object(ws.jikimao_tap, "schedule_warm_up"))
        self.stack.enter_context(patch.object(ws.jikimao_reminders, "cleanup_client"))
        self.stack.enter_context(patch.object(ws.jikimao_idle_peek, "cleanup_client"))
        self.stack.enter_context(patch.object(jikimao_memory, "start_daily_summary"))
        sock = NS(send_text=AsyncMock())
        await self.handler._handle_jikimao_watch_state(None, UID, {"on": True})
        await self.handler._handle_config_switch(sock, UID, {"file": "fixture-next"})
        events = [json.loads(call.args[0]) for call in sock.send_text.await_args_list]
        self.assertEqual([m for m in events if m["type"] == "jikimao-screen"],
                         [{"type": "jikimao-screen", "on": False}])
        self.assertFalse(watch_context(UID))

    async def test_slow_transcription_cannot_reopen_after_a_newer_text_stop(self):
        ready, finish = asyncio.Event(), asyncio.Event()

        async def delayed(_):
            ready.set()
            await finish.wait()
            return "一起来看番吧"

        voice = NS(decision="owner", score=.9, threshold=.4)
        self.ctx.asr_engine = NS(async_transcribe_np=delayed)
        self.stack.enter_context(patch.object(conversation.mic_filter, "classify", AsyncMock(return_value=voice)))
        self.stack.enter_context(patch.object(conversation.mic_filter, "report", AsyncMock()))
        samples = np.ones(16000, dtype=np.float32) * .05
        tasks = {}
        mic = asyncio.create_task(conversation._gate_watching_mic_input(
            samples, [], UID, self.ctx, NS(send_text=self.send), tasks, watching_screen=False))
        await asyncio.wait_for(ready.wait(), 1)
        await conversation.handle_conversation_trigger(
            "text-input", {"text":"关闭看屏"}, UID, self.ctx, NS(send_text=self.send), {}, {},
            self.handler.chat_group_manager, {}, tasks, AsyncMock())
        await asyncio.wait_for(tasks[UID], 1)
        finish.set()
        await asyncio.wait_for(mic, 1)
        await asyncio.wait_for(tasks[UID], 1)
        self.assertEqual(self.events, [False])
