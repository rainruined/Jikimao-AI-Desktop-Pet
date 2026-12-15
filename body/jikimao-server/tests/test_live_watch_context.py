"""Capture the actual multimodal turns without any live screens, audio or API."""
import time
import unittest
from contextlib import ExitStack
from types import SimpleNamespace as NS
from unittest.mock import Mock, AsyncMock, patch

from jikimao_server import jikimao_watch_memory as watch, watch_continuity as flow
from jikimao_server.agent.agents.basic_memory_agent import BasicMemoryAgent
from jikimao_server.agent.input_types import BatchInput, TextData, TextSource, ImageSource, ImageData
from jikimao_server.memory_scope import bind_role


class ContinuityTests(unittest.IsolatedAsyncioTestCase):
    uid = "local-player"

    def setUp(self):
        self.clock = 12000.
        stack = ExitStack()
        self.addCleanup(stack.close)
        use = stack.enter_context
        use(patch.object(watch, "_sessions", {}))
        use(patch.object(watch, "time", NS(time=lambda: self.clock, strftime=time.strftime,
                                          localtime=time.localtime, monotonic=time.monotonic)))
        use(patch.object(watch, "ENABLED", True))
        use(patch.object(watch, "_observer_loop", AsyncMock()))
        use(patch.object(watch, "_cast_allowed", return_value=False))
        use(patch.object(watch, "_check_playback", AsyncMock()))
        self.window = use(patch.object(watch, "_get_foreground_window_title",
                                       return_value="春之约 第4集 - PotPlayer"))
        use(patch.object(watch.jikimao_desktop_audio, "touch"))
        use(patch.object(watch.jikimao_desktop_audio, "stop"))
        use(patch.object(watch.jikimao_desktop_audio, "peek_clip", return_value=None))
        use(patch.object(watch.jikimao_anime_memory, "anime_memory_block", return_value=""))
        self.archive = use(patch.object(watch.jikimao_anime_memory, "schedule_record_session"))
        use(patch("jikimao_server.watch_portraits.arc_block", return_value=""))
        use(patch.object(watch.initiative, "watch_parallels", return_value="off"))
        use(patch.object(watch.initiative, "delivered"))
        self.block = use(patch.object(watch.watch_parallel, "exclusion_filter", return_value=lambda x: False))
        self.agent = BasicMemoryAgent(llm=NS(chat_completion=Mock()), system="test", live2d_model=Mock())

    async def asyncSetUp(self):
        watch.start_watching(self.uid, shared=True)
        self.s = watch._session(self.uid)
        self.image("first")
        self.clock += 6

    async def asyncTearDown(self):
        watch.cleanup_client(self.uid)

    def image(self, tag):
        watch.push_frame(self.uid, "data:image/jpeg;base64," + tag)

    def turn(self, text, source=ImageSource.SCREEN, **meta):
        batch = BatchInput([TextData(TextSource.INPUT, text)],
            images=[ImageData(source, "data:image/jpeg;base64,current", "image/jpeg")],
            metadata={"client_uid": self.uid, **meta})
        content = self.agent._to_messages(batch, window=([], ""))[-1]["content"]
        return ("\n".join(v["text"] for v in content if v["type"] == "text"),
                [v["image_url"]["url"].split(",")[-1] for v in content if v["type"] == "image_url"])

    def add(self, line):
        self.s.notes.append((self.clock, "12:34", line))
        self.s.full_notes.append("[12:34] " + line)
        self.clock += 25
        self.s.last_frame_at = self.clock

    async def test_speaker_rebuttal_recovers_antecedent_and_previous_shot(self):
        self.add("队长曾答应在决赛前归队")
        self.image("promise")
        active = watch.Turn("k", 1, 2, "比赛", self.s.notes[-1][0])
        self.s.cadence.active = active
        watch.finish_comment(self.uid, active, "队长是不是又想逃走？")
        self.clock += 6
        watch.note_dialogue(self.uid, "user", "違い ます よ、さっきの 約束")
        self.image("next")
        text, frames = self.turn("違い ます よ、さっきの 約束")
        self.assertIn("队长是不是又想逃走", text)
        self.assertIn("答应在决赛前归队", text)
        self.assertIn("春之约", text)
        self.assertEqual(frames, ["promise", "current"])
        self.assertEqual(text.count("違い ます よ、さっきの 約束"), 1)
        self.assertNotIn("队长是不是又想逃走", str(self.agent._memory))
        watch.finish_comment(self.uid, active, "过期回复")
        self.assertNotIn("过期回复", self.turn("什么")[0])

    async def test_spaced_followups_and_explicit_spoiler_request(self):
        watch.note_dialogue(self.uid, "user", "I think he promised to return")
        text, frames = self.turn("What did she just say?")
        self.assertIn("promised to return", text)
        self.assertEqual(frames, ["first", "current"])
        self.assertEqual(self.turn("What did she just say? No spoilers")[1], ["current"])
        self.assertEqual(self.turn("さっき の 台詞")[1], ["first", "current"])
        self.assertEqual(self.turn("刚 才 他 说 了 什 么")[1], ["first", "current"])

    async def test_premise_survives_rolling_window_and_noisy_camera_notes(self):
        self.add("小遥害怕失败，拒绝再上场")
        for n in range(38):
            self.add(f"镜头切到第{n}位球员的背影特写")
        self.add("右下角出现蓝发猫耳虚拟主播")
        self.add("教练对小遥说你比任何人都真诚")
        text = watch.timeline_block(self.uid, query="他之前为什么不上场")
        self.assertIn("害怕失败", text)
        self.assertLess(text.index("拒绝"), text.index("教练"))
        self.assertNotIn("虚拟主播", text)
        self.block.return_value = lambda x: "失败" in x
        self.assertNotIn("拒绝", watch.timeline_block(self.uid, query="害怕失败"))

    async def test_privacy_progress_role_switch_and_pause(self):
        self.s.continuity.response = (self.clock, "不应出现的前情", "上句吐槽")
        for q in ("第几集", "刚才看到哪了", "さっき、ネタバレ なし", "no spoilers"):
            text,frames = self.turn(q)
            self.assertNotIn("上句吐槽", text)
            self.assertEqual(frames, ["current"])
        for meta in ({"speaker":"stranger"},{"idle_peek":True}):
            text, frames = self.turn("刚才呢", **meta)
            self.assertNotIn("上句吐槽", text)
            self.assertEqual(frames, ["current"])
        self.assertEqual(self.turn("刚才呢", source=ImageSource.UPLOAD)[1], ["current"])
        self.assertEqual(self.turn("普通问候")[1], ["current"])
        with bind_role("other"):
            self.assertFalse(watch.timeline_block(self.uid))
            self.assertEqual(self.turn("刚才呢")[1], ["current"])
        self.window.return_value = "Document - Editor"
        self.assertEqual(self.turn("刚才呢")[1], ["current"])
        self.window.return_value = "春之约 第4集 - PotPlayer"
        watch._set_paused(self.s, True, self.clock)
        self.assertFalse(self.s.continuity.frames)
        self.assertEqual(self.turn("刚才呢")[1], ["current"])

    async def test_episode_boundary_and_cleanup_even_on_archive_failure(self):
        self.archive.side_effect = OSError()
        for n in range(7):
            self.add(f"之前的决定{n}")
        watch.note_dialogue(self.uid, "user", "我猜队长还会回来")
        self.assertIn("我猜队长", watch.timeline_block(self.uid))
        self.window.return_value = "春之约 第5集 - PotPlayer"
        self.image("different")
        self.assertNotIn("之前的决定", watch.timeline_block(self.uid))
        self.assertNotIn("我猜队长", watch.timeline_block(self.uid))
        self.assertEqual(self.turn("さっき")[1], ["current"])
        self.s.full_notes.extend(["记录"] * 10)
        watch.stop_watching(self.uid)
        self.assertFalse(self.s.pending_frames or self.s.continuity.frames)
        self.assertIsNone(self.s.last_frame_data)
        self.assertFalse(watch.is_shared(self.uid))
        self.assertIsNone(self.s.chat_audio)

    async def test_observer_chronology_and_focus(self):
        for n in range(4):
            self.image(str(n))
            self.clock += 6
        with patch.object(watch, "_call_observer_llm", AsyncMock(return_value=(
                "队长拒绝上场", 2, "", ""))) as observe:
            await watch._run_observe_tick(self.s)
        args = observe.await_args.kwargs
        self.assertEqual([x.split(",")[-1] for x in args["frames"]], ["first", "1", "3"])
        self.assertIn("春之约", args["context_hint"])
        self.assertIn("队长拒绝上场", watch.timeline_block(self.uid))
        self.assertEqual(flow.sample_frames([(1,"a",True),(2,"b",False),(55,"c",True)],55),["c"])
