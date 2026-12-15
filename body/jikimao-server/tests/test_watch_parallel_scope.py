"""Synthetic viewing records for explicit cross-series comparison requests."""
from contextlib import ExitStack
import os
import tempfile
import time
import unittest
from unittest.mock import patch

from jikimao_server import watch_archive as archive, watch_parallel as parallel, watch_portraits
from jikimao_server.memory_scope import bind_role


FIRST = "风灯捎来的海盐"
OTHER = "冰沙镇的纸海螺"
CURRENT = "河心独木钟"
RAIN = "嘴上嫌麻烦，却把雨伞递给同伴，自己淋成落汤鸡。"
POSE = "当众甩了甩披风，自称全校第一，结果脚下一滑摔倒了。"


class ComparisonScope(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        root = stack.enter_context(tempfile.TemporaryDirectory())
        stack.enter_context(patch.dict(os.environ, {
            "JIKIMAO_MEMORY_DIR": root, "JIKIMAO_MEMORY_FILE": "", "JIKIMAO_ANIME_MEMORY_FILE": "",
        }))
        stack.enter_context(bind_role("scope_fixture"))
        self.now = time.time()
        self.add(FIRST, "霖鹤", RAIN, "露水邮差")
        self.add(OTHER, "冬枝", POSE, "卷毛彗星")

    def add(self, title, name, action, nickname):
        note = name + action
        owner = f"以后我们就叫{name}{nickname}！"
        cues = ["嘴上嫌麻烦", "把雨伞递给同伴"] if action == RAIN else ["当众甩了甩披风"]
        rows = watch_portraits.from_summary(
            [{"id": 1, "name": name, "cues": cues, "nickname": nickname, "user_id": 1}],
            [(1, note)], [(1, ("user", owner))],
        )
        self.assertEqual(rows[0].get("nickname"), nickname)
        details = {"portraits": rows, "user": [{"id": 1, "text": owner, "speaker": "user"}]}
        archive.record(title, 2, details, [note], started=self.now - 86400)

    def lookup(self, text, current="湛梨", *, focus=True):
        note = current + "嘴上嫌弃麻烦，却把花伞递给朋友，自己淋成落汤鸡。"
        actor = {"name": current, "cues": ["嘴上嫌弃麻烦", "把花伞递给朋友"]} if focus else None
        scene = parallel.scene(note, self.now, 4, actor)
        self.assertIsNotNone(scene)
        q = parallel.plain(text)
        intent = parallel.State(scene=scene).intent(q, mode="natural", automatic=False, now=self.now)
        self.assertTrue(intent, text)
        return parallel.lookup(CURRENT, self.now - 30, scene, q, intent, None)

    def test_generic_wording_does_not_override_a_name_or_alias(self):
        for text in ("她像冬枝吗？", "她像以前的冬枝吗？", "她像不像以前那个冬枝？",
                     "她和之前的冬枝是不是很像？", "跟《冰沙镇的纸海螺》里的冬枝像不像？",
                     "这是不是跟我们以前一起看过的卷毛彗星一样？", "她像那位卷毛彗星吗？"):
            with self.subTest(text=text):
                self.assertIsNone(self.lookup(text))
        for text in ("她像以前的霖鹤吗？", "她和之前的露水邮差是不是很像？", "这人像霖鹤同学吗？"):
            self.assertEqual(self.lookup(text)["name"], "霖鹤")

    def test_bracketed_work_restricts_even_a_question_about_who(self):
        for text in ("她像《冰沙镇的纸海螺》里的谁？", "她像『消失的线轴』里的谁？",
                     "她让你想到「没有人的画廊」里的谁？", "她像冰沙镇的纸海螺里的谁？",
                     "她像《风灯捎来的海盐》第二季里的谁？", "她像《河心独木钟》里的谁？",
                     "《冰沙镇的纸海螺》里的霖鹤和她像不像？"):
            with self.subTest(text=text):
                self.assertIsNone(self.lookup(text))
        self.assertEqual(self.lookup("她像《风灯捎来的海盐》里的谁？")["title"], FIRST)
        self.assertEqual(self.lookup("她像『风灯捎来的海盐』里的霖鹤吗？")["title"], FIRST)

    def test_plain_title_or_season_outside_brackets(self):
        self.assertIsNone(self.lookup("她像消失的线轴里的谁？"))
        self.assertIsNone(self.lookup("她像河心独木钟里的谁？"))
        self.assertEqual(self.lookup("她像风灯捎来的海盐里的霖鹤吗？")["title"], FIRST)
        self.assertEqual(self.lookup("她像之前那部番里的谁？")["title"], FIRST)
        self.add("孤岛杂志 S02", "井鹭", RAIN, "合唱指挥")
        for who in ("谁", "井鹭", "合唱指挥"):
            with self.subTest(who=who):
                text = f"她像《孤岛杂志》第二季里的{who}吗？"
                self.assertEqual(self.lookup(text)["name"], "井鹭")
        self.assertIsNone(self.lookup("她像《孤岛杂志》第一季里的谁？"))

    def test_open_questions_keep_the_active_person_as_subject(self):
        for text in ("她像之前那谁？", "她像之前那个人吗？", "湛梨像以前的谁？", "湛梨让你想起之前哪位？",
                     "《河心独木钟》里的湛梨像以前的谁？", "谁让你想到以前一起看过的人？"):
            with self.subTest(text=text):
                self.assertEqual(self.lookup(text)["name"], "霖鹤")
        self.assertEqual(self.lookup("冬枝像以前的谁？", current="冬枝")["name"], "霖鹤")

    def test_subject_can_be_named_even_without_observer_focus(self):
        self.assertEqual(self.lookup("冬枝像以前的谁？", current="冬枝", focus=False)["name"], "霖鹤")
        self.assertIsNone(self.lookup("她像以前的冬枝吗？", focus=False))

    def test_multiple_names_or_works_abstain(self):
        for text in ("冬枝和霖鹤谁更像她？", "她像以前的霖鹤还是冬枝？",
                     "她像以前的露水邮差还是卷毛彗星？", "她像《冰沙镇的纸海螺》还是《风灯捎来的海盐》里的谁？"):
            with self.subTest(text=text):
                self.assertIsNone(self.lookup(text))

    def test_shared_name_or_nickname_needs_a_work_even_when_scores_differ(self):
        self.add("巨鲸邮局", "霖鹤", POSE, "露水邮差")
        self.assertIsNone(self.lookup("她像以前的霖鹤吗？"))
        self.assertIsNone(self.lookup("她像以前的露水邮差吗？"))
        self.assertEqual(self.lookup("她像《风灯捎来的海盐》里的露水邮差吗？")["title"], FIRST)

    def test_excluded_or_unknown_target_cannot_enable_an_unrelated_result(self):
        with patch.object(parallel, "exclusion_filter", return_value=lambda msg: OTHER in msg):
            for text in ("她像以前的冬枝吗？", "她和之前的冬枝是不是很像？",
                         "她像以前的飞霜吗？", "她像以前那个飞霜吗？", "她像那位飞霜吗？",
                         "她像我们之前一起看过的飞霜吗？", "她跟以前那个飞霜像不像？",
                         "她像以前的霖鹤子吗？", "她像以前的霖鹤还是飞霜？",
                         "她像《冰沙镇的纸海螺》里的谁？"):
                with self.subTest(text=text):
                    self.assertIsNone(self.lookup(text))
        with bind_role("scope_other_role"):
            self.assertIsNone(self.lookup("她像以前的霖鹤吗？"))

    def test_lookup_stays_within_one_bounded_read(self):
        with patch.object(watch_portraits, "load_candidates", wraps=watch_portraits.load_candidates) as load:
            self.assertEqual(self.lookup("她像以前的谁？")["title"], FIRST)
        load.assert_called_once_with(current_title=CURRENT, before=self.now - 30, limit=64)
