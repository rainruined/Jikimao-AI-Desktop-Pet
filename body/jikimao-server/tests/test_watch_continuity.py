"""Cross-episode recall with synthetic evidence only."""
from contextlib import ExitStack
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from jikimao_server import jikimao_anime_memory as anime, watch_archive as archive
from jikimao_server.memory_scope import bind_role


class WatchContinuityTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        root = stack.enter_context(tempfile.TemporaryDirectory())
        stack.enter_context(patch.dict(os.environ, {
            "JIKIMAO_MEMORY_DIR": root,
            "JIKIMAO_ANIME_MEMORY_FILE": "",
            "JIKIMAO_BUDGET_DB": str(Path(root) / "test.sqlite3"),
        }))
        http = stack.enter_context(patch.object(anime.httpx, "AsyncClient"))
        self.post = http.return_value.__aenter__.return_value.post

    async def session(self, ep, dialogue, *, title="星邮局", **response):
        self.post.return_value = MagicMock()
        self.post.return_value.json.return_value = {"choices": [{"message": {
            "content": json.dumps({"worth_recording": True, **response}),
        }}]}
        self.assertTrue(await anime.summarize_and_record(
            ["夜幕", "起风", "看信", "落幕"], dialogue=dialogue,
            title=title, episode=ep, started=ep * 86400,
        ))
        return json.loads(self.post.call_args.kwargs["json"]["messages"][1]["content"])

    async def test_old_prediction_is_recovered_and_confirmation_follows_episode_boundary(self):
        await self.session(3, [("user", "我猜寄信人是姐姐"), ("assistant", "我猜是妹妹")],
                           bets=[1, 2], user=[1], assistant=[2])
        for ep in range(4, 20):
            archive.record("星邮局", ep, {"scenes": [{"id": 1, "text": "日常"}]}, ["日常"],
                           started=ep * 86400)
        prior = anime.anime_memory_block(title="星邮局", before_episode=20)
        self.assertIn("第19集", prior)
        self.assertIn("主人#1「我猜寄信人是姐姐」", prior)
        self.assertIn("我#2「我猜是妹妹」", prior)
        self.assertIn("尚无确认", prior)
        payload = await self.session(20, [("user", "我猜对了，姐姐是寄信人！")], bets=[1],
                                     settlements=[{"prior": 1, "user": 1, "text": "假结果"}])
        self.assertEqual(payload["前情"], [
            [1, 3, "user", "我猜寄信人是姐姐"], [2, 3, "assistant", "我猜是妹妹"],
        ])
        self.assertEqual(self.post.await_count, 2)
        self.assertEqual(prior, anime.anime_memory_block(title="星邮局", before_episode=20))
        next_episode = anime.anime_memory_block(title="星邮局", before_episode=21)
        self.assertIn("我猜寄信人是姐姐", next_episode)
        self.assertIn("第20集主人#1「我猜对了，姐姐是寄信人！」", next_episode)
        visible = anime.anime_memory_block("《星邮局》的赌约")
        self.assertIn("第20集主人#1「我猜对了，姐姐是寄信人！」", visible)
        self.assertNotIn("假结果", visible)
        self.assertNotIn("猜对了", anime.anime_memory_block("星邮局第三集的赌约"))
        self.assertEqual([x["id"] for x in archive.pending_bets("星邮局", 21, None)], [2])

    async def test_only_selected_actual_owner_evidence_can_link_one_prediction(self):
        await self.session(1, [("assistant", "我赌是姐姐"), ("user", "我赌是妹妹")], bets=[1, 2])
        payload = await self.session(2, [
            ("assistant", "你猜对了"), ("user", "如果我赢了怎么办？"),
            ("user", "不是我猜对了，是另外一件事"), ("user", "我猜错了，姐姐才对"),
        ], settlements=[{"prior": 1, "user": 1}, {"prior": True, "user": 4},
                        {"prior": 2, "user": 4}, {"prior": 1, "user": 4}])
        self.assertEqual(payload["可核对的主人发言"], [4])
        bets = archive.history("星邮局的约定")[0][-1]["bets"]
        self.assertNotIn("result", bets[0])
        self.assertEqual(bets[1]["result"]["id"], 4)

    async def test_no_extra_context_without_evidence_or_for_other_role_or_title(self):
        await self.session(1, [("user", "我赌小熊会飞")], bets=[1])
        for text, title, role in [
            ("我猜对了吗？", "星邮局", "jikimao_001"),
            ("我猜对了", "星邮局 S02", "jikimao_001"),
            ("我猜对了", "星邮局", "other"),
        ]:
            with bind_role(role):
                payload = await self.session(2, [("user", text)], title=title,
                                             settlements=[{"prior": 1, "user": 1}])
                self.assertNotIn("前情", payload)
        self.assertNotIn("猜对了", anime.anime_memory_block("星邮局赌约"))
        self.assertFalse(archive.pending_bets("", 2, None))
        self.assertFalse(archive.pending_bets("星邮局", None, None))
        self.assertFalse(archive.pending_bets("星邮局", 2, 3600))

    async def test_paid_promise_stays_unsettled_when_rewatching(self):
        await self.session(1, [("user", "说好大结局请你喝奶茶")], bets=[1])
        await self.session(2, [("user", "奶茶约定我已经兑现了")],
                           settlements=[{"prior": 1, "user": 1}])
        self.assertFalse(archive.pending_bets("星邮局", 3, None))
        self.assertTrue(archive.pending_bets("星邮局", 2, None))
        self.assertIn("奶茶约定我已经兑现了", anime.anime_memory_block(title="星邮局", before_episode=3))
        self.assertNotIn("兑现了", anime.anime_memory_block(title="星邮局", before_episode=2))
        self.assertNotIn("奶茶", anime.anime_memory_block(title="星邮局"))
        self.assertFalse(anime.anime_memory_block(title="星邮局", before_episode=1))

    def test_scene_and_speaker_queries_rank_older_matching_evidence(self):
        notes = ["红伞落入河中", "没有入选的观察"]
        details = archive.excerpts({"scenes": [1], "user": [1], "assistant": [2]}, notes,
                                   [("user", "红伞真好看"), ("assistant", "红伞好可惜")])
        archive.record("星邮局", 2, details, notes)
        for ep in range(3, 30):
            other = archive.excerpts({"scenes": [1], "user": [1], "assistant": [2]}, ["下雨了"],
                                     [("user", "有点冷"), ("assistant", "没带伞")])
            archive.record("星邮局", ep, other, ["下雨了"])
        scene = anime.anime_memory_block("星邮局红伞的名场面")
        self.assertIn("画面#1「红伞落入河中」", scene)
        self.assertNotIn("没有入选的观察", scene)
        self.assertNotIn("真好看", scene)
        self.assertLessEqual(len(scene), anime.MAX_ANIME_CHARS)
        self.assertIn("我#2「红伞好可惜」", anime.anime_memory_block("星邮局红伞你当时说了什么"))
        self.assertIn("主人#1「红伞真好看」", anime.anime_memory_block("星邮局红伞我当时说了什么"))
        self.assertFalse(anime.anime_memory_block("《星邮局 S02》的红伞名场面"))
        self.post.assert_not_called()

    def test_prediction_question_needs_a_watch_cue(self):
        archive.record("星邮局", 1, {"bets": [{"id": 1, "speaker": "user", "text": "猜是蓝色"}]}, [])
        self.assertFalse(anime.anime_memory_block("怎么用模型预测气温"))
        self.assertIn("猜是蓝色", anime.anime_memory_block("上次打的赌"))
        self.assertIn("猜是蓝色", anime.anime_memory_block("星邮局我说过什么"))

    def test_chinese_episode_titles_and_legacy_season(self):
        self.assertEqual(archive.episode_number("第十二話"), 12)
        self.assertEqual(archive.episode_number("第二十一集"), 21)
        self.assertEqual(anime.extract_title_from_window_title("星邮局第三集 - PotPlayer"), "星邮局")
        legacy = Path(os.environ["JIKIMAO_MEMORY_DIR"]) / "一起看过的番.md"
        legacy.write_text("- [旧] 《星邮局》 第3集前季剧情\n", "utf8")
        self.assertFalse(anime.anime_memory_block("《星邮局 S02》的名场面"))
        self.assertIn("前季剧情", anime.anime_memory_block("《星邮局》第三集"))
