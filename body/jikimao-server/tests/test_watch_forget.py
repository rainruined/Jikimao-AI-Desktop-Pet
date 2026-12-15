"""A spoken opt-out also applies to prior co-watching evidence. Synthetic data only."""
from contextlib import ExitStack
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from jikimao_server import jikimao_anime_memory as anime
from jikimao_server import jikimao_memory as facts, watch_archive as archive
from jikimao_server.memory_scope import bind_role, memory_dir


class WatchForgetTests(unittest.TestCase):
    def setUp(self):
        scope = ExitStack()
        self.addCleanup(scope.close)
        root = scope.enter_context(tempfile.TemporaryDirectory())
        scope.enter_context(patch.dict(os.environ, {
            "JIKIMAO_MEMORY_DIR": root, "JIKIMAO_MEMORY_FILE": "", "JIKIMAO_ANIME_MEMORY_FILE": "",
            "JIKIMAO_HISTORY_DIR": str(Path(root) / "history"),
        }))
        scope.enter_context(bind_role("paper-cat"))
        scope.enter_context(patch.object(anime.httpx, "AsyncClient", side_effect=AssertionError("offline")))
        self.title = "星邮局"

    def record(self, ep, notes, dialogue=(), *, bets=(), portraits=None, settled=()):
        ids = list(range(1, len(dialogue) + 1))
        data = archive.excerpts({"scenes": [1, 2], "user": ids, "assistant": ids, "bets": list(bets)},
                                notes, dialogue)
        if portraits is not None:
            data["portraits"] = portraits
        if settled:
            pending = archive.pending_bets(self.title, ep, ep * 100)
            links = [{"prior": i, "user": j} for i, j in settled]
            archive.link_settlements(data, links, pending, archive.settlement_candidates(enumerate(dialogue, 1)))
            self.assertEqual(len(data["settlements"]), len(links))
        archive.record(self.title, ep, data, notes, started=ep * 100)

    def test_matching_scene_and_dialogue_ids_do_not_hide_unrelated_evidence(self):
        self.record(1, ["红色风铃掉进河里", "果果撑起了蓝伞"], [
            ("user", "看见了北极星"), ("assistant", "今天星星好亮"),
            ("user", "那边有红色风铃"), ("assistant", "会发出叮咚声"),
        ], bets=(3, 4))
        original = (memory_dir() / "watch.sqlite3").read_bytes()
        self.assertIn("叮咚", anime.anime_memory_block("《星邮局》"))
        facts.run_memory_tool("forget_memory", {"keyword": "红色风铃"})
        for data in (archive.history("《星邮局》"), anime.anime_memory_block(title=self.title, before_episode=2)):
            for denied in ("风铃", "叮咚"):
                self.assertNotIn(denied, str(data))
            for kept in ("北极星", "好亮", "蓝伞"):
                self.assertIn(kept, str(data))
        self.assertFalse(archive.history("《星邮局》的红色风铃名场面"))
        self.assertFalse(archive.history("《星邮局》的赌约"))
        self.assertFalse(archive.pending_bets(self.title, 2, None))
        self.assertEqual((memory_dir() / "watch.sqlite3").read_bytes(), original)

    def test_forgotten_bet_cannot_return_as_a_later_result_or_its_reply(self):
        self.record(1, ["山里起雾"], [("user", "我赌寄信人是青禾"), ("assistant", "我猜是妹妹"),
                                 ("user", "我押火车准点")], bets=(1, 2, 3))
        self.record(2, ["桥边下雨"], [("user", "我猜对了，奖品是小金鱼"), ("assistant", "记得给鱼喂食"),
                                  ("user", "我赌赢了，刚好八点")], settled=((1, 1), (3, 3)))
        self.assertIn("小金鱼", anime.anime_memory_block("《星邮局》的赌约"))
        facts.archive_matching("寄信人")
        for data in (archive.history("《星邮局》"), archive.history("《星邮局》第2集"),
                     anime.anime_memory_block(title=self.title, before_episode=3)):
            for denied in ("青禾", "妹妹", "小金鱼", "喂食"):
                self.assertNotIn(denied, str(data))
            self.assertIn("八点", str(data))
        self.assertNotIn("小金鱼", anime.anime_memory_block("《星邮局》第2集我说了什么"))
        self.assertIn("火车", anime.anime_memory_block("《星邮局》的赌约"))
        self.assertFalse(archive.pending_bets(self.title, 3, None))
        self.assertEqual([b["id"] for b in archive.pending_bets(self.title, 2, None)], [3])

    def test_a_reply_bet_cannot_bring_back_a_hidden_result_one_episode_later(self):
        self.record(1, ["晚风吹过"], [("user", "我赌寄信人是姐姐")], bets=(1,))
        self.record(2, ["街灯亮起"], [("user", "我赢了，今天去看海"), ("assistant", "那我押下次去山顶")],
                    bets=(2,), settled=((1, 1),))
        self.record(3, ["冰川融化"], [("user", "你猜对了，带好登山杖"), ("assistant", "请穿防滑鞋")],
                    settled=((1, 1),))
        self.assertIn("登山杖", anime.anime_memory_block("《星邮局》"))
        facts.archive_matching("寄信人")
        stored = str(archive.history("《星邮局》第3集"))
        self.assertIn("冰川", stored)
        for hidden in ("登山杖", "防滑鞋"):
            self.assertNotIn(hidden, stored)

    def test_progress_only_ignores_title_words(self):
        self.assertFalse(archive.progress_only("《不要剧透》有什么名场面？"))
        self.assertTrue(archive.progress_only("《星邮局》看到哪了？"))
        self.assertTrue(archive.progress_only("『星郵便局』ネタバレなしでお願い"))

    def test_hidden_result_cannot_resurface_through_a_bet_or_reopen_it(self):
        self.record(1, ["门开了"], [("user", "我押小船会来"), ("user", "我押冬天会下雪")], bets=(1, 2))
        self.record(2, ["湖面结冰"], [("user", "我赢了，给我一杯蜂蜜茶")], settled=((1, 1),))
        facts.archive_matching("蜂蜜茶")
        self.assertNotIn("蜂蜜茶", str(archive.history("《星邮局》")))
        self.assertNotIn("蜂蜜茶", anime.anime_memory_block("《星邮局》的赌约"))
        self.assertEqual([b["id"] for b in archive.pending_bets(self.title, 3, None)], [2])

    def test_nickname_and_portrait_use_independent_source_ids(self):
        notes = ["千岁默默递给朋友一杯水", "桐生推了推眼镜"]
        portraits = [
            dict(id=1, name="千岁", evidence=notes[0], cues=["默默递给"], nickname="水杯侠", user_id=3),
            dict(id=2, name="桐生", evidence=notes[1], cues=["推了推眼镜"], nickname="侦探君", user_id=1),
        ]
        self.record(1, notes, [("user", "桐生就是侦探君"), ("assistant", "确实像个侦探"),
                               ("user", "这个旧称是水杯侠"), ("assistant", "再取个名字吧")], portraits=portraits)
        facts.archive_matching("这个旧称")
        details = archive.history("《星邮局》")[0][-1]
        self.assertNotIn("水杯侠", str(details))
        self.assertNotIn("取个名字", str(details))
        self.assertNotIn("user_id", details["portraits"][0])
        self.assertIn("千岁", str(details))
        self.assertIn("侦探君", str(details))
        facts.archive_matching("眼镜")
        details = archive.history("《星邮局》")[0][-1]
        self.assertEqual([p["name"] for p in details["portraits"]], ["千岁"])
        self.assertNotIn("侦探", str(details))
        self.assertIn("一杯水", str(details))
        self.assertNotIn("portraits", archive.visible_excerpts({"scenes": []}, facts.exclusion_filter()))

    def test_unverified_embedded_result_and_orphan_nickname_stay_out(self):
        details = {
            "bets": [{"id": 1, "speaker": "user", "text": "我猜是队长",
                      "result": {"id": 1, "episode": 9, "text": "早前导出的结果"}}],
            "portraits": [{"id": 1, "name": "桐生", "cues": ["推眼镜"], "evidence": "桐生推眼镜",
                           "nickname": "侦探君", "user_id": 7}],
        }
        archive.record(self.title, 1, details, ["桐生推眼镜"])
        facts.archive_matching("早前导出")
        data = str(archive.history(title=self.title, before_episode=2))
        self.assertNotIn("导出的结果", data)
        self.assertNotIn("侦探君", data)
        self.assertIn("队长", data)
        self.assertIn("推眼镜", data)

    def test_forgetting_title_is_private_to_this_role_even_for_progress(self):
        self.record(1, ["漫天飞雪"], [("user", "我猜春天会来")], bets=(1,))
        facts.archive_matching(self.title)
        self.assertFalse(archive.history())
        self.assertFalse(archive.history("《星邮局》看到哪一集"))
        self.assertFalse(archive.pending_bets(self.title, 2, None))
        with bind_role("another-cat"):
            self.record(1, ["漫天飞雪"])
            self.assertIn("漫天飞雪", str(archive.history("《星邮局》")))

    def test_hidden_rows_do_not_crowd_out_older_visible_evidence(self):
        self.record(1, ["木屋点灯"])
        for ep in range(2, 17):
            self.record(ep, ["陌生来客"])
        facts.archive_matching("陌生来客")
        self.assertIn("木屋点灯", anime.anime_memory_block("《星邮局》的名场面"))
        self.assertIn("木屋点灯", anime.anime_memory_block(title=self.title, before_episode=17))

    def test_exclusion_read_failure_does_not_return_unfiltered_rows(self):
        self.record(1, ["私人片段"], [("user", "这次堵车")], bets=(1,))
        with patch.object(facts, "exclusion_filter", side_effect=PermissionError()):
            self.assertFalse(archive.history("《星邮局》"))
            self.assertFalse(archive.pending_bets(self.title, 2, None))
