"""Offline checks. No real windows, audio, model, tools, or user files."""
import asyncio
from contextlib import closing, ExitStack
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import time
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from jikimao_server import jikimao_anime_memory as anime
from jikimao_server import jikimao_watch_memory as watch
from jikimao_server import watch_archive as archive
from jikimao_server.memory_scope import bind_role, memory_dir


class WatchTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        root = stack.enter_context(tempfile.TemporaryDirectory())
        stack.enter_context(patch.dict(os.environ, {
            "JIKIMAO_BUDGET_DB": str(Path(root) / "count.sqlite3"),
            "JIKIMAO_MEMORY_DIR": root, "JIKIMAO_ANIME_MEMORY_FILE": "",
            "JIKIMAO_ANIME_REVIEWS_FILE": "", "JIKIMAO_ANIME_CAST_FILE": "",
        }))
        stack.enter_context(patch.object(watch, "ENABLED", True))
        stack.enter_context(patch.object(watch, "AUTO_CAST", False))
        stack.enter_context(patch.object(watch, "_sessions", {}))
        stack.enter_context(patch.object(watch, "jikimao_desktop_audio")).peek_clip.return_value = None
        self.window = stack.enter_context(patch.object(
            watch, "_get_foreground_window_title", return_value="星邮局 第2集 - PotPlayer"))
        self.http = stack.enter_context(patch.object(anime.httpx, "AsyncClient"))
        self.post = self.http.return_value.__aenter__.return_value.post
        self.assertEqual(memory_dir(), Path(root))

    def answer(self, **data):
        response = MagicMock()
        response.json.return_value = {"choices": [{"message": {
            "content": json.dumps(data, ensure_ascii=False)}}]}
        self.post.return_value = response

    def test_same_day_repeat_and_role(self):
        for n in (1, 2, 2):
            anime.append_entry("星邮局", f"第{n}集在桥上", "2025-03-01")
        for i in range(15):
            anime.append_entry("月光塔", f"第{i + 1}集另一部")
        lines = anime.anime_memory_block("星邮局 上次看到哪了")
        self.assertEqual(lines.count("星邮局"), 3)
        self.assertNotIn("月光塔", lines)
        self.assertNotIn("第2集", anime.anime_memory_block(title="星邮局", before_episode=2))
        self.assertNotIn("第1集", anime.anime_memory_block("星邮局第2集"))
        self.assertNotIn("在桥上", anime.anime_memory_block(title="星邮局"))
        self.assertFalse(anime.anime_memory_block("无关问题"))
        with bind_role("role_b"):
            self.assertEqual(anime.anime_memory_block("星邮局"), "")
            anime.append_entry("星邮局", "第5集在海上")
        self.assertNotIn("在海上", anime.anime_memory_block("星邮局"))

    def test_legacy_is_read_only_and_reviews_separate(self):
        path = memory_dir() / "一起看过的番.md"
        path.write_text("# 旧日记\n- [昨天] 《星邮局》第1集初遇\n手写注释\n", encoding="utf8")
        before = path.read_bytes()
        anime.append_entry("星邮局", "第2集重逢")
        anime.save_review_entry("星邮局", "网友剧透", episode=3)
        self.assertIn("初遇", anime.anime_memory_block("星邮局"))
        self.assertNotIn("网友", anime.anime_memory_block("星邮局"))
        self.assertEqual(before, path.read_bytes())
        with bind_role("role_b"):
            self.assertEqual(anime.load_reviews(), [])
            self.assertEqual(anime.load_entries(), [])

    async def test_evidence_and_full_archive(self):
        self.answer(worth_recording=True, title="幻觉", episode=9, entry="编造内容",
                    scenes=[1, 77, -2, 150, True], user=[2, 1], assistant=[1, 2], bets=[1])
        lines = [f"观察{i}" for i in range(1, 151)]
        ok = await anime.summarize_and_record(lines, dialogue=(
            ("user", "我赌他能到"), ("assistant", "我更喜欢妹妹")),
            title="星邮局", episode=2)
        self.assertTrue(ok)
        self.assertEqual(self.post.await_count, 1)
        self.assertIn("观察1", self.post.call_args.kwargs["json"]["messages"][-1]["content"])
        with closing(sqlite3.connect(memory_dir() / "watch.sqlite3")) as db:
            raw, details = db.execute("SELECT notes, excerpts FROM sessions").fetchone()
        self.assertEqual(lines, json.loads(raw))
        saved = json.loads(details)
        self.assertEqual([d["id"] for d in saved["user"]], [1])
        self.assertEqual([d["id"] for d in saved["assistant"]], [2])
        block = anime.anime_memory_block("星邮局")
        for word in ("第2集", "我赌他能到", "我更喜欢妹妹", "赌约", "观察150"):
            self.assertIn(word, block)
        self.assertNotIn("编造", block)
        self.assertNotIn("第9集", block)

    async def test_reject_non_media(self):
        self.answer(worth_recording=False, title="星邮局", scenes=[1])
        self.assertFalse(await anime.summarize_and_record(["软件操作"] * 5))
        self.assertFalse((memory_dir() / "watch.sqlite3").exists())

    async def test_stale_finishes_once_and_next_session_is_empty(self):
        sess = watch._get_session("local")
        sess.watching = True
        sess.started_at = time.time() - watch.STALE_WATCH_SEC - 1
        sess.full_notes.extend(["某个画面"] * 5)
        sess.notes.append((time.time(), "11:00", "上一场"))
        with patch.object(anime, "schedule_record_session") as put, \
                patch.object(watch.asyncio, "sleep", new=AsyncMock()):
            await watch._observer_loop("local")
            watch.stop_watching("local")
            self.assertEqual(put.call_count, 1)
            self.assertEqual(len(put.call_args.args[0]), 5)
        self.assertIn("上一场", watch.timeline_block("local"))
        watch.start_watching("local")
        self.assertEqual(watch.timeline_block("local"), "")
        watch.cleanup_client("local")

    async def test_switch_episode_and_dialogue(self):
        with patch.object(anime, "schedule_record_session") as put, \
                patch.object(watch, "_call_observer_llm", return_value=("观察", 4, "", "新角色")):
            for _ in range(26):
                watch.push_frame("local", "data:image/fixture")
                await watch._run_observe_tick(watch._session("local"))
            self.assertEqual(len(watch._session("local").notes), watch.MAX_NOTES)
            watch.note_dialogue("local", "user", "喜欢下雨")
            watch.note_dialogue("local", "assistant", "我猜会下雨")
            watch.note_dialogue("local", "assistant", "网友剧透")
            with bind_role("other"):
                self.assertFalse(watch.is_watching("local"))
                watch.note_dialogue("local", "user", "别的角色")
            self.window.return_value = "星邮局 第3集 - PotPlayer"
            watch.push_frame("local", "data:image/fixture")
            self.assertEqual(put.call_count, 1)
            self.assertEqual(len(put.call_args.args[0]), 26)
            self.assertEqual(put.call_args.kwargs["episode"], 2)
            self.assertEqual(put.call_args.kwargs["dialogue"],
                             (("user", "喜欢下雨"), ("assistant", "我猜会下雨")))
            self.assertEqual(watch._session("local").episode, 3)
            self.assertNotIn("观察", watch.timeline_block("local"))
            watch.cleanup_client("local")
            self.http.assert_not_called()

    async def test_background_task_inherits_role(self):
        self.answer(worth_recording=True, scenes=[1])
        with bind_role("second"):
            anime.schedule_record_session(["过桥"] * 4, title="星邮局")
        await asyncio.gather(*anime._record_tasks)
        self.assertFalse(anime.anime_memory_block("星邮局"))
        with bind_role("second"):
            self.assertIn("过桥", anime.anime_memory_block("星邮局"))

    def test_unknown_title_and_season_do_not_leak(self):
        title = anime.extract_title_from_window_title("星邮局 S02E03.mkv - PotPlayer")
        self.assertEqual(title, "星邮局 S02")
        self.assertEqual(archive.episode_number("星邮局 S02E03.mkv - PotPlayer"), 3)
        anime.append_entry("星邮局 S01", "第2集前一季")
        anime.append_entry(title, "第2集本季")
        anime.append_entry(title, "第3集后续")
        self.assertFalse(anime.anime_memory_block("上次看《月光塔》"))
        watch.push_frame("local", "data:image/fixture")
        self.window.return_value = "星邮局 S02E03.mkv - PotPlayer"
        watch.push_frame("local", "data:image/fixture")
        block = watch.timeline_block("local")
        self.assertIn("本季", block)
        self.assertNotIn("前一季", block)
        self.assertNotIn("后续", block)
        watch.cleanup_client("local")

    async def test_bets_surface_even_if_recent_episodes_have_none(self):
        self.answer(worth_recording=True, bets=[1])
        await anime.summarize_and_record(["寄信"] * 4, title="星邮局",
                                         dialogue=[("user", "我赌是红色的")])
        for n in range(15):
            anime.append_entry("星邮局", f"第{n + 2}集别的事情")
        self.assertIn("我赌是红色的", anime.anime_memory_block("星邮局的赌约"))

    async def test_switch_role_finishes_previous_role_only(self):
        self.answer(worth_recording=True, scenes=[1])
        watch.push_frame("local", "data:image/fixture")
        watch._session("local").full_notes.extend(["旧角色画面"] * 4)
        with bind_role("next"):
            watch.push_frame("local", "data:image/fixture")
            self.assertFalse(watch._session("local").full_notes)
            await asyncio.gather(*anime._record_tasks)
            self.assertFalse(anime.anime_memory_block("星邮局"))
        self.assertFalse(watch.is_watching("local"))
        self.assertIn("旧角色画面", anime.anime_memory_block("星邮局"))
        watch.cleanup_client("local")

    async def test_bad_metadata_is_not_guessed(self):
        self.assertEqual(watch._parse_observer_json("broken json")[0], "")
        self.answer(worth_recording=True, episode=10, title="虚构作品", scenes=[True])
        await anime.summarize_and_record(["寄信"] * 4)
        _, title, ep, _ = archive.history()[0]
        self.assertFalse(title)
        self.assertIsNone(ep)
