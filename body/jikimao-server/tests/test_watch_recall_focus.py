"""Offline evidence for watch queries. Every title, line and scene below is synthetic."""
from contextlib import ExitStack
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from jikimao_server import jikimao_anime_memory as anime
from jikimao_server import watch_archive as archive


class WatchRecallFocusTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        stack.enter_context(patch.dict(os.environ, {
            "JIKIMAO_MEMORY_DIR": str(self.root), "JIKIMAO_ANIME_MEMORY_FILE": "",
            "JIKIMAO_ANIME_REVIEWS_FILE": "", "JIKIMAO_ANIME_CAST_FILE": "",
        }))
        stack.enter_context(patch.object(anime.httpx, "AsyncClient", side_effect=AssertionError("offline")))
        self.clock = 1738000000
        self.put("星便り", 1, "纸船启航", bets=True)
        self.put("星便り", 10, "纸船终点")
        self.put("星便り S02", 1, "火车启航")
        self.put("星便り S02", 10, "火车终点")

    def put(self, title, episode, scene, bets=False):
        self.clock += 100
        dialogue = [("user", "我选白兔"), ("assistant", "我选黑猫")] if bets else []
        selection = {"scenes": [1], "bets": [1, 2], "user": [1], "assistant": [2]}
        detail = archive.excerpts(selection, [scene], dialogue)
        archive.record(title, episode, detail, [scene], started=self.clock)

    def test_episode_and_season_are_exact(self):
        for query, scene in (
            ("《星便り》第1集", "纸船启航"), ("《星便り》第十集", "纸船终点"),
            ("星便り2期1話", "火车启航"), ("『星便り』1話", "纸船启航"), ("《星便り》1集", "纸船启航"),
            ("《星便り》的第二季第一集名场面", "火车启航"), ("『星便り』の第2期第1話の名シーン", "火车启航"),
            ("《星便り》S02E01的名场面", "火车启航"), ("星便りS2E10那一幕", "火车终点"),
            ("星便りＥＰ０１的名场面", "纸船启航"), ("《星便り》第 2 季 第 1 话", "火车启航"),
            ("『星便り』第2期第1話", "火车启航"), ("「星便り」シーズン2第10話", "火车终点"),
            ("『星便り』S02E01の名シーン", "火车启航"),
            ("『星便り』第十話の名シーンを覚えてる？", "纸船终点"),
        ):
            with self.subTest(query=query):
                got = anime.anime_memory_block(query)
                self.assertIn(scene, got)
                for other in ("纸船启航", "纸船终点", "火车启航", "火车终点"):
                    if other != scene:
                        self.assertNotIn(other, got)

    def test_unknown_names_never_borrow_the_base_or_global_progress(self):
        for query in (
            "星便り2第1集", "星便り外传第1集", "《星便り》外传第1集", "劇場版『星便り』第1話", "星便り番外篇第一集",
            "『星便り外伝』第1話", "『星便り』第3期第1話", "《星便り》第0集",
            "上次看火星信使第一集", "火星信使看到哪一集了", "我们一起看过火星信使吗",
            "前回見た『火星信使』は何話？", "上次看《火星信使》看到哪了",
        ):
            with self.subTest(query=query):
                self.assertEqual(anime.anime_memory_block(query), "")

    def test_known_side_story_and_season_are_not_discarded(self):
        self.put("星便り外传", 1, "平行校舍")
        self.put("浮雲 第2期", 1, "斜坡电车")
        for query, scene in (
            ("星便り外传第一集", "平行校舍"), ("《星便り》外传第一集", "平行校舍"),
            ("《浮雲》第二季第一集", "斜坡电车"),
        ):
            with self.subTest(query=query):
                got = anime.anime_memory_block(query)
                self.assertIn(scene, got)
                self.assertNotIn("纸船", got)

    def test_bet_speaker_is_the_subject_not_the_last_pronoun(self):
        for query, owner, pet in (
            ("《星便り》我上次预测了什么", True, False),
            ("《星便り》你那天猜的是谁", False, True),
            ("《星便り》你当时是怎么猜的", False, True),
            ("《星便り》你和我当时猜谁", True, True),
            ("『星便り』私の予想は？", True, False),
            ("『星便り』君はどう予想した？", False, True),
            ("『星便り』私と君の予想は？", True, True),
        ):
            with self.subTest(query=query):
                got = anime.anime_memory_block(query)
                self.assertEqual("主人#1「我选白兔」" in got, owner)
                self.assertEqual("我#2「我选黑猫」" in got, pet)
                self.assertNotIn("纸船", got)

    def test_progress_questions_exclude_quotes_scenes_and_legacy_spoilers(self):
        (self.root / "一起看过的番.md").write_text("- [旧] 《星便り》第10集旧结局\n", encoding="utf8")
        for query in (
            "《星便り》看到哪一集了", "《星便り》别剧透", "『星便り』何話まで見た？", "星便り ネタバレなしで",
            "上次看到哪了", "我们上次一起看的番叫什么名字", "上次一起看了什么番", "《星便り》别给我剧透",
            "『星便り』ネタバレはなし",
        ):
            with self.subTest(query=query):
                got = anime.anime_memory_block(query)
                self.assertIn("第10集", got)
                for spoiler in ("纸船", "火车", "我选", "旧结局", "尚无确认"):
                    self.assertNotIn(spoiler, got)

    def test_untitled_diary_requires_explicit_request_and_stays_in_role(self):
        from jikimao_server.memory_scope import bind_role
        path = self.root / "一起看过的番.md"
        path.write_text("- [2026-02-03] 没有标题的山间铃声。\n- [2026-02-04] 蓝色灯塔。\n", "utf8")
        question = "翻翻我们的追番日记"
        all_notes = anime.anime_memory_block(question)
        self.assertIn("山间铃声", all_notes)
        self.assertIn("蓝色灯塔", all_notes)
        day = anime.anime_memory_block("看看我们2026年2月4日的追番日记")
        self.assertIn("蓝色灯塔", day)
        self.assertNotIn("山间铃声", day)
        with bind_role("other"):
            self.assertEqual(anime.anime_memory_block(question), "")
        for q in ("", "还记得没标题的番吗？", "追番日记《山中》第三集", "追番日记不要剧透",
                  "我们上次看了什么番", "第3集的观影日记", "你猜过什么？", "不要翻翻我们的追番日记"):
            self.assertNotIn("山间铃声", anime.anime_memory_block(q))
        self.assertNotIn("蓝色灯塔", anime.anime_memory_block(question, title="山中", before_episode=3))

    def test_old_diary_respects_adjacent_season_and_episode(self):
        (self.root / "一起看过的番.md").write_text("- [旧] 《夜树》第二季第10集旧铃铛\n", encoding="utf8")
        self.assertNotIn("旧铃铛", anime.anime_memory_block("《夜树》第十集"))
        self.assertNotIn("旧铃铛", anime.anime_memory_block("《夜树》S2E01结局"))
        self.assertIn("旧铃铛", anime.anime_memory_block("《夜树》S02E10"))

    def test_japanese_reactions_keep_the_speaker(self):
        for query, required, excluded in (
            ("『星便り』私の感想", "我选白兔", "我选黑猫"),
            ("『星便り』君は何て言った", "我选黑猫", "我选白兔"),
        ):
            with self.subTest(query=query):
                got = anime.anime_memory_block(query)
                self.assertIn(required, got)
                self.assertNotIn(excluded, got)

    def test_conflicting_titles_are_not_merged(self):
        self.assertEqual(archive.history("《月祭》第1集", title="星便り", before_episode=2), [])
        self.assertFalse(archive.matches_legacy("旧", "《星便り》第1集看完后打算看《月祭》", "《星便り》第1集"))

    def test_ambiguous_japanese_comparison_cannot_apply_the_second_episode_to_the_first_work(self):
        for query in ("『星便り』第1話と『月祭』第10話", "「星便り」第1話と「月祭」第10話"):
            self.assertEqual(anime.anime_memory_block(query), "")

    def test_rewatch_and_no_spoilers_also_filter_raw_retrieval(self):
        self.assertEqual(archive.history("『星便り』第2期第10話", before_episode=2), [])
        first = archive.history("『星便り』第2期第1話", before_episode=2)
        self.assertEqual([(row[1], row[2]) for row in first], [("星便り S02", 1)])
        scoped = archive.history("『星便り』ネタバレなし", before_episode=2)
        self.assertEqual([(row[1], row[2], row[3]) for row in scoped], [("星便り", 1, {})])

    def test_season_episode_cross_product(self):
        # 3 片名 × 10 季别或衍生版本 × 3 种引号 × 5 种集数，共 450 个查询。
        for title in ("蓝星", "夜空へ", "Blue Sky"):
            for season in ("", " S01", " S02", " S10", "外传"):
                for ep in (1, 10):
                    self.put(title + season, ep, f"{season} {ep}")
            for suffix, expected in (
                ("", ""), ("S01", " S01"), ("第一季", " S01"), ("第2期", " S02"), ("第二季", " S02"),
                ("S02", " S02"), ("第十季", " S10"), ("外传", "外传"), ("S03", None), ("外伝", None),
            ):
                for name in (title, f"《{title}》", f"『{title}』"):
                    for label, n in (("第1集", 1), ("第十话", 10), (" EP01", 1), (" 第10話", 10), (" 第3集", 3)):
                        query = name + suffix + label
                        rows = archive.history(query)
                        target = [] if expected is None or n == 3 else [(title + expected, n)]
                        self.assertEqual([(r[1], r[2]) for r in rows], target, query)
