"""Crash/timeout-safe provisional viewing fragments with mocked observations only."""
import asyncio
from contextlib import ExitStack, closing
from datetime import datetime
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import AsyncMock, patch

from jikimao_server import jikimao_anime_memory as anime, jikimao_memory as facts
from jikimao_server import jikimao_watch_memory as watch
from jikimao_server import watch_archive as archive, watch_calendar, watch_recall
from jikimao_server.memory_scope import bind_role, memory_dir


class WatchFragmentTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        use = stack.enter_context
        base = use(tempfile.TemporaryDirectory())
        use(patch.dict(os.environ, {
            "JIKIMAO_MEMORY_DIR": base, "JIKIMAO_MEMORY_FILE": "", "JIKIMAO_ANIME_MEMORY_FILE": "",
            "JIKIMAO_HISTORY_DIR": str(Path(base) / "history"),
        }))
        use(patch.object(watch, "ENABLED", True))
        use(patch.object(watch, "_sessions", {}))
        use(patch.object(watch, "AUTO_CAST", False))
        use(patch.object(watch, "topic", return_value=False))
        use(patch.object(watch.initiative, "watch_parallels", return_value="off"))
        use(patch.object(watch, "jikimao_desktop_audio")).peek_clip.return_value = None
        self.window = use(patch.object(watch, "_get_foreground_window_title",
                                       return_value="夏天 第2集 - PotPlayer"))
        self.observe = use(patch.object(watch, "_call_observer_llm", new_callable=AsyncMock))
        use(patch.object(anime, "backend_api"))
        use(patch.object(anime, "background_client", side_effect=AssertionError("offline")))
        self.model = use(patch.object(anime.task_budget, "with_fallback", new_callable=AsyncMock))
        self.start = datetime(2026, 12, 12, 23, 59, 20).timestamp()
        self.now = self.start + 1200
        self.keys = dict(started=self.start, watch_id="b"*32, segment_id="f"*32, title="夏天", episode=2)
        self.scene = "秋野替同伴挡住了掉下来的道具"
        self.cfg = dict(notes=[self.scene, "朋友站起来", "台下响起欢呼", "大家互相道谢"],
                        note_times=[self.start+i*20 for i in range(1, 5)], ended=self.start+90,
                        dialogue=[("user", "我先前误会秋野了"), ("assistant", "我也看错秋野了")],
                        dialogue_times=[self.start+22, self.start+65], **self.keys)
        self.db = memory_dir() / "watch.sqlite3"
        self.sess = watch._get_session("mock")
        self.sess.watching = self.sess.shared = True
        self.sess.started_at = self.sess.last_frame_at = self.start
        self.sess.segment_id = self.keys["segment_id"]
        self.sess.watch_id = self.keys["watch_id"]

    def rows(self):
        with closing(sqlite3.connect(self.db.as_uri()+"?mode=ro", uri=True)) as db:
            return [(title, ep, json.loads(raw), json.loads(notes)) for title, ep, raw, notes in
                    db.execute("SELECT title,episode,excerpts,notes FROM sessions ORDER BY started")]

    def capture(self, offset):
        with patch.object(watch.time, "time", return_value=self.start+offset):
            watch.push_frame("mock", "data:image/fixture")

    async def observe_once(self, summary, *, kind="story", at=45):
        raw = json.dumps({"summary": summary, "screen_kind": kind, "interesting": 3})
        self.observe.return_value = watch._parse_observer_json(raw, include_focus=True)
        with patch.object(watch.time, "time", return_value=self.start+at):
            await watch._run_observe_tick(self.sess)

    async def test_single_shot_before_midnight_survives_without_running_a_summary(self):
        self.capture(10)
        self.sess.dialogue.append(("user", "临时对话不应进入片段"))
        await self.observe_once(self.scene, at=50)
        watch._finish_segment(self.sess)
        title, episode, data, notes = self.rows()[0]
        self.assertEqual((title, episode), ("夏天", 2))
        self.assertEqual(data["_viewing"]["end"], self.start+10)
        self.assertTrue(data["_viewing"]["short"])
        self.assertEqual(notes, [])
        self.assertEqual(data["scenes"][0]["text"], self.scene)
        self.assertEqual(data["user"], [])
        self.assertNotIn("data:image", str(data))
        self.assertNotIn("临时对话", str(data))
        self.assertNotIn("PotPlayer", str(data))
        days = watch_calendar.browse_watch_days("2026-12-12", "2026-12-13", now=self.now)
        self.assertEqual([d["day"] for d in days["days"]], ["2026-12-12"])
        self.assertEqual(days["days"][0]["items"][0]["source"], "short")
        self.model.assert_not_awaited()

    async def test_confirmed_player_story_and_privacy_are_all_required(self):
        self.capture(2)
        await self.observe_once(self.scene, kind=None)
        self.capture(4)
        await self.observe_once("程序切回桌面，任务栏显示工作文档")
        self.capture(5)
        await self.observe_once("秋野可能会推回落下来的道具")
        self.capture(6)
        self.window.return_value = "普通窗口"
        self.capture(8)
        await self.observe_once(self.scene)
        self.window.return_value = "夏天 第2集 - PotPlayer"
        self.sess.shared = False
        self.capture(9)
        await self.observe_once(self.scene)
        self.assertFalse(self.db.exists())
        self.assertNotIn("工作文档", str(self.sess.full_notes))
        self.model.assert_not_awaited()
        self.sess.shared = True
        self.capture(10)
        await self.observe_once(self.scene)
        self.assertEqual(len(self.rows()), 1)

    async def test_multiple_observations_replace_one_row_and_do_not_rewind_it(self):
        for n in range(5):
            self.capture(n*6+1)
            await self.observe_once(self.scene + str(n), at=n*6+4)
        self.assertEqual(len(self.rows()), 1)
        data = self.rows()[0][2]
        self.assertEqual([s["text"][-1] for s in data["scenes"]], ["2", "3", "4"])
        anime.record_fragment([(self.start+15, self.scene+"1")], **self.keys)
        self.assertEqual(self.rows()[0][2], data)
        self.model.assert_not_awaited()
        with patch.object(anime, "schedule_record_session") as schedule:
            self.window.return_value = "夏天 第3集 - PotPlayer"
            self.capture(35)
        old = schedule.call_args.kwargs
        self.assertEqual(old["segment_id"], self.keys["segment_id"])
        self.assertEqual(old["started"], self.start+1)
        self.assertEqual(old["note_times"], [self.start+6*n+1 for n in range(5)])
        self.assertNotEqual(self.sess.segment_id, old["segment_id"])
        self.assertEqual(self.sess.watch_id, old["watch_id"])
        await self.observe_once("小林接过同伴递来的新道具后离开", at=39)
        self.assertEqual([ep for _, ep, _, _ in self.rows()], [2, 3])
        block = watch_recall.recall_block("这阵子看了几次", now=self.now)
        self.assertIn("共1次", block)

    async def test_cancelled_observer_keeps_the_original_role_and_does_not_block_stop(self):
        entered, release = threading.Event(), threading.Event()
        save = anime.record_fragment

        def delayed(*args, **kwargs):
            entered.set()
            if release.wait(4):
                save(*args, **kwargs)

        self.capture(10)
        with patch.object(anime, "record_fragment", side_effect=delayed):
            observer = asyncio.create_task(self.observe_once(self.scene))
            try:
                self.assertTrue(await asyncio.to_thread(entered.wait, 2))
                observer.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await observer
                dispatched = self.sess.fragment_task
                watch._finish_segment(self.sess)
                with bind_role("another-role"):
                    release.set()
                    await dispatched
                    self.assertFalse((memory_dir() / "watch.sqlite3").exists())
            finally:
                release.set()
        self.assertEqual(len(self.rows()), 1)
        self.model.assert_not_awaited()

    async def test_summary_timeout_bad_response_and_non_media_verdict(self):
        anime.record_fragment([(self.start+5, self.scene)], **self.keys)
        self.model.side_effect = [TimeoutError("offline"), "invalid", '{"worth_recording":false}']
        initial = self.db.read_bytes()
        for _ in range(2):
            self.assertFalse(await anime.summarize_and_record(**self.cfg))
            self.assertEqual(initial, self.db.read_bytes())
        self.assertFalse(await anime.summarize_and_record(**self.cfg))
        self.assertFalse(self.rows())

    async def test_successful_summary_upgrades_once_preserving_source_times_after_filtering(self):
        anime.record_fragment([(self.start+5, self.scene)], **self.keys)
        self.model.return_value = json.dumps({"worth_recording": True, "scenes": [1, 4],
                                               "user": [1], "assistant": [2]})
        cfg = dict(self.cfg)
        cfg["notes"] = ["任务栏显示浏览器页面", *cfg["notes"]]
        cfg["note_times"] = [self.start+1, *cfg["note_times"]]
        cfg["dialogue"] = [("user", "临时口令不保留"), ("assistant", "相关回答"), *cfg["dialogue"]]
        cfg["dialogue_times"] = [self.start+2, self.start+4, *cfg["dialogue_times"]]
        facts.run_memory_tool("forget_memory", {"keyword": "临时口令"})
        self.assertTrue(await anime.summarize_and_record(**cfg))
        self.assertEqual(len(self.rows()), 1)
        _, _, result, notes = self.rows()[0]
        self.assertNotIn("short", result["_viewing"])
        self.assertEqual(len(notes), 4)
        self.assertNotIn("任务栏", str(notes))
        self.assertEqual(result["scenes"][0]["at"], self.start+20)
        self.assertEqual(result["scenes"][1]["at"], self.start+80)
        self.assertEqual(result["user"][0]["at"], self.start+22)
        self.assertEqual(result["assistant"][0]["at"], self.start+65)
        self.assertNotIn("相关回答", str(result))
        anime.record_fragment([(self.start+99, self.scene)], **self.keys)
        archive.discard_fragment(self.keys["segment_id"])
        self.assertEqual(self.rows()[0][2], result)
        first = watch_calendar.browse_watch_days("2026-12-12", "2026-12-12", now=self.now)
        self.assertIn("先前误会", str(first))
        self.assertNotIn("大家互相道谢", str(first))
        self.assertNotIn("我也看错", str(first))
        self.assertNotIn("short", str(first))

    async def test_legacy_without_screen_kind_or_supported_title_still_uses_full_summary(self):
        self.model.return_value = json.dumps({"worth_recording": True, "title": "灯塔", "scenes": [1]})
        self.assertTrue(await anime.summarize_and_record(["《灯塔》秋野跑向舞台"] * 4, started=self.start))
        self.assertEqual(self.rows()[0][0], "灯塔")
        self.model.assert_awaited_once()

    async def test_forgotten_and_non_story_fragments_never_create_a_database(self):
        for bad in ("桌面正在显示程序菜单和通知栏", "这段是播放界面的片尾字幕滚动", "秋野可能抢走了同伴的道具",
                    "下一集是小林站在舞台中央", "屏幕上显示工作文档和私人资料"):
            anime.record_fragment([(self.start+5, bad)], **self.keys)
        anime.record_fragment([(self.start+5, self.scene)], **{**self.keys, "title": ""})
        facts.run_memory_tool("forget_memory", {"keyword": "秋野"})
        anime.record_fragment([(self.start+5, self.scene)], **self.keys)
        self.assertFalse(self.db.exists())


if __name__ == "__main__":
    unittest.main()
