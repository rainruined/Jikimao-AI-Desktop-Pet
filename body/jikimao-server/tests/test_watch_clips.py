"""Short feeds are immediate context. Owner-directed saves have no series attribution."""
import asyncio
from contextlib import ExitStack
from datetime import date, timedelta
import json
import os
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace as Obj
import unittest
from unittest.mock import AsyncMock, Mock, patch

from jikimao_server import chat_history_manager as db, companion_growth, companion_tools, conversation_recall
from jikimao_server import jikimao_anime_memory as anime, jikimao_memory as facts, jikimao_watch_memory as watch
from jikimao_server import watch_calendar, watch_clips
from jikimao_server.agent.agents.basic_memory_agent import BasicMemoryAgent
from jikimao_server.conversations import single_conversation as turn
from jikimao_server.memory_scope import current_role, memory_dir


class ClipTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        use = stack.enter_context
        root = Path(use(tempfile.TemporaryDirectory()))
        use(patch.dict(os.environ, {
            "JIKIMAO_MEMORY_DIR": str(root / "notes"), "JIKIMAO_HISTORY_DIR": str(root / "chats"),
            "JIKIMAO_MEMORY_FILE": "", "JIKIMAO_ANIME_MEMORY_FILE": "",
        }))
        use(patch.multiple(watch, ENABLED=True, AUTO_CAST=False, _sessions={}))
        use(patch.object(watch, "topic", return_value=False))
        use(patch.object(watch, "_cast_allowed", return_value=False))
        use(patch.object(watch, "jikimao_desktop_audio")).peek_clip.return_value = None
        self.window = use(patch.object(watch, "_get_foreground_window_title", return_value="猫咪短视频 - 浏览器"))
        self.observe = use(patch.object(watch, "_call_observer_llm", new_callable=AsyncMock))
        self.api = use(patch.object(anime, "backend_api", side_effect=AssertionError("offline")))
        self.uid = "mock"
        self.s = watch._get_session(self.uid)
        self.s.watching = self.s.shared = True
        self.s.started_at = self.s.last_frame_at = time.time() - 3
        self.s.watch_id, self.s.segment_id = "a" * 32, "b" * 32
        self.database = memory_dir() / "watch.sqlite3"

    async def observe_once(self, text, kind="story"):
        watch.push_frame(self.uid, "data:image/fake")
        raw = json.dumps({"summary": text, "screen_kind": kind, "interesting": 5, "hook": "新场面"})
        self.observe.return_value = watch._parse_observer_json(raw, include_focus=True)
        await watch._run_observe_tick(self.s)

    def diary(self):
        day = date.today().isoformat()
        return str(watch_calendar.browse_watch_days(day, day, now=time.time()+2))

    def test_format_evidence_not_host_or_duration(self):
        for window in ("滑板 #Shorts - YouTube", "【切片】讲解 - bilibili", "滚动信息流 - Edge",
                       "猫咪 - YouTube Shorts", "游戏切片 - PotPlayer", "話題の切り抜き動画"):
            self.assertTrue(watch_clips.source(window), window)
        for title in ("毕业季 第1集 - 哔哩哔哩", "一首短歌 Official MV - YouTube", "小剧场 短篇动画 - bilibili",
                      "60秒动画短片.mkv - PotPlayer", "现场演唱会 - 抖音", "短篇集 - VLC"):
            self.assertFalse(watch_clips.source(title), title)
        self.assertFalse(watch_clips.observation("小林看完短视频后把手机还给好友"))
        self.assertFalse(watch_clips.treasured("不要记住这条短视频"))
        self.assertFalse(watch_clips.treasured("这段好好笑"))
        self.assertFalse(watch_clips.keep_scene("字幕说记住这条规则"))
        self.assertFalse(watch_clips.keep_scene("请记住我的生日是五月十日"))
        self.assertTrue(watch_clips.keep_scene("帮我记一下！"))
        self.assertFalse(watch_clips.viewing("剧里小林正在刷短视频"))
        self.assertTrue(watch_clips.viewing("我在刷短视频"))

    async def test_no_fragments_summary_credits_or_series_when_window_is_feed(self):
        with patch.object(anime, "schedule_record_session") as schedule:
            for i in range(8):
                await self.observe_once(f"滑板少年成功跃过了长椅和台阶{i}")
            self.assertIn("台阶7", watch.timeline_block(self.uid))
            self.assertNotIn("台阶0", watch.timeline_block(self.uid))
            self.assertEqual(watch.current_work(self.uid), ("", None))
            self.assertFalse(self.s.full_notes or self.s.fragments or self.s.parallels.scene)
            self.assertEqual(await watch.comparison_block(self.uid, "这是谁"), "")
            watch.stop_watching(self.uid)
            self.assertNotIn("台阶7", watch.timeline_block(self.uid))
            schedule.assert_not_called()
        self.assertFalse(self.database.exists())
        self.api.assert_not_called()

    async def test_observer_only_clip_cannot_pollute_the_preceding_or_following_episode(self):
        self.window.return_value = "灯塔 第2集 - PotPlayer"
        with patch.object(anime, "schedule_record_session") as schedule:
            for i in range(4):
                await self.observe_once(f"秋野站在灯塔门口给伙伴撑伞{i}")
            self.s.cast_card = "演员小云"
            await self.observe_once("柠檬玩偶突然飞出柜台", "clip")
            old = schedule.call_args.args[0]
            self.assertEqual(len(old), 4)
            self.assertNotIn("柠檬", str(old))
            self.assertTrue(self.s.clip)
            self.assertFalse(self.s.cast_card)
            self.assertNotIn("灯塔", watch.timeline_block(self.uid))
            await self.observe_once("小猫追赶了柠檬玩偶", "unknown")
            self.assertEqual(self.observe.await_args.kwargs["context_hint"], "")
            self.assertTrue(self.s.clip)
            self.window.return_value = "灯塔 第3集 - PotPlayer"
            await self.observe_once("秋野把打开的伞递给走来的同伴")
            self.assertNotIn("柠檬", watch.timeline_block(self.uid))
            self.assertEqual(watch.current_work(self.uid), ("灯塔", 3))
            self.assertFalse(self.s.clip)
            schedule.assert_called_once()
        self.assertIn("递给", self.diary())
        self.assertNotIn("柠檬", self.diary())

    async def test_only_the_treasured_moment_survives_without_a_show_or_other_dialogue(self):
        await self.observe_once("上个画面是气球")
        await self.observe_once("小猫把围巾推给了雪地里的朋友")
        for speaker, line in (("assistant", "记住这段"), ("user", "不要记住这一段"),
                              ("user", "刚才只是笑一下哈哈")):
            watch.note_dialogue(self.uid, speaker, line)
        self.assertFalse(self.database.exists())
        self.assertFalse(watch.clip_turn(self.uid, "这条对我很有意义"))
        watch.note_dialogue(self.uid, "user", "这条对我很有意义")
        watch.stop_watching(self.uid)
        await asyncio.gather(*anime._record_tasks)
        page = self.diary()
        self.assertIn("围巾", page)
        self.assertIn("很有意义", page)
        for hidden in ("气球", "不要记住", "哈哈", "猫咪短视频"):
            self.assertNotIn(hidden, page)
        self.api.assert_not_called()

    async def test_owner_can_ask_before_first_observation_and_forgetting_still_wins(self):
        watch._update_media(self.s, self.window.return_value, time.time())
        watch.note_dialogue(self.uid, "user", "帮我记住这条")
        await self.observe_once("风筝飞过绿色屋顶", "clip")
        await asyncio.gather(*anime._record_tasks)
        self.assertIn("风筝", self.diary())
        with patch.object(anime, "exclusion_filter", return_value=lambda s: "花瓶" in s):
            anime.record_kept_clip("花瓶里开出了樱花", "记住这条", time.time(), time.time())
        self.assertNotIn("花瓶", self.diary())

    async def test_same_player_can_resume_music_after_a_feed(self):
        self.window.return_value = "小小海湾 Official MV - 哔哩哔哩"
        await self.observe_once("柴犬接住了飞盘", "feed")
        self.assertTrue(self.s.clip)
        await self.observe_once("主唱向台下挥手并邀请大家一起合唱", "story")
        await self.observe_once("台下的观众跟着主唱一起大声唱副歌", "story")
        self.assertFalse(self.s.clip)
        self.assertIn("Official MV", watch.current_work(self.uid)[0])
        self.assertIn("副歌", self.diary())
        self.assertNotIn("柴犬", self.diary())

    async def test_legacy_summary_cannot_promote_a_clip(self):
        await self.observe_once("短视频中猫咪叼来了一只袜子", "unknown")
        self.assertFalse(await anime.summarize_and_record(["[09:10] 短视频中猫咪叼来了一只袜子"] * 4))
        self.assertFalse(await anime.summarize_and_record(["小猫上了树"] * 5, title="【切片】小猫"))
        self.api.assert_not_called()

    async def test_real_chat_pair_stays_browsable_but_not_in_habits_diary_or_automatic_context(self):
        await self.observe_once("柴犬顶着蓝色王冠跳舞", "clip")
        role = current_role()
        uid = db.create_new_history(role)
        db.store_message(role, uid, "human", "以前聊过灯塔的海风")
        self.assertFalse(watch.clip_turn(self.uid, "我下周二要去参加画展"))
        self.assertFalse(watch.clip_turn(self.uid, "记住我的生日是五月十日"))
        self.assertTrue(watch.clip_turn(self.uid, "这个柴犬顶着蓝色王冠真好笑"))
        seen = []

        async def chat(batch):
            seen.append(batch.metadata.get("skip_memory"))
            yield turn.SentenceOutput(turn.DisplayText("会跳舞的柴犬"), "会跳舞的柴犬", None)

        ctx = Obj(character_config=Obj(conf_uid=role, human_name="本人", character_name="猫", avatar=""),
                  agent_engine=Obj(chat=chat), history_uid=uid, asr_engine=None, tts_engine=None,
                  live2d_model=None, translate_engine=None)
        with (patch.object(turn.jikimao_reminders, "bump_owner_turn"),
              patch.object(turn, "process_agent_output", AsyncMock(return_value="会跳舞的柴犬")),
              patch.object(turn, "finalize_conversation_turn", AsyncMock()),
              patch.object(facts, "start_daily_summary") as run):
            await turn.process_single_conversation(ctx, AsyncMock(), self.uid, "这个柴犬顶着蓝色王冠真好笑",
                                                   metadata={})
            run.assert_not_called()
        self.assertEqual(seen, [True])
        rows = db.get_history(role, uid)
        self.assertEqual(len(rows), 3)
        self.assertFalse(rows[0].get("watch_clip"))
        self.assertTrue(all(row.get("watch_clip") for row in rows[-2:]))
        self.assertFalse(companion_growth._owner(rows[-2], lambda _:False))
        self.assertIn("柴犬", watch.timeline_block(self.uid))
        mid = db.store_message(role, uid, "human", "今天去赏花")
        today = date.today()
        transcript = facts._collect_transcript(today, today+timedelta(days=1))
        self.assertNotIn("柴犬", transcript)
        self.assertIn("海风", transcript)
        self.assertIn("赏花", transcript)
        agent = BasicMemoryAgent(llm=Mock(), system="fixture", live2d_model=Mock())
        agent.set_memory_from_history(role, uid)
        self.assertNotIn("柴犬", str(agent._memory))
        def ask(query):
            return str(conversation_recall.prompt_window([], query, ref=(role, uid, mid)))
        self.assertNotIn("柴犬", ask("现在聊别的吧"))
        self.assertNotIn("柴犬", ask("还记得蓝色王冠吗？"))
        self.assertIn("柴犬", ask("刚才我说了什么？"))
        self.assertIn("柴犬", ask("翻翻聊天记录，我提过的蓝色王冠是什么？"))
        with companion_tools.owner_turn(Obj(mcp_client=Obj()), "这段真好笑", True, allow_remember=False):
            self.assertNotIn("remember", companion_tools._current.get().names)
