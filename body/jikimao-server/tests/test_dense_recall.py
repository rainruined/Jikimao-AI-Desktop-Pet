"""Real JSON / indexed SQLite / scan parity for topic collisions. No model calls."""
import json
import os
from contextlib import ExitStack
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from jikimao_server import chat_history_manager as chat, conversation_recall as recall, history_search
from jikimao_server.memory_scope import bind_role, history_dir
from jikimao_server import jikimao_memory as facts


class NoisyConversation(unittest.TestCase):
    role = "synthetic"
    uid = "samples"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch.dict(os.environ, {"JIKIMAO_HISTORY_DIR": str(root / "chats"),
                                                   "JIKIMAO_MEMORY_DIR": str(root / "facts")}))
        stack.enter_context(bind_role(self.role))
        history_dir().mkdir(parents=True)

    def fill(self, lines):
        rows = [{"role": "metadata", "timestamp": "2026-02-01T03:00:00"}]
        rows.extend({"role": "human", "timestamp": "2026-02-01T03:03:03", "content": line}
                    if isinstance(line, str) else line for line in lines)
        path = history_dir() / (self.uid + ".json")
        path.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
        return rows[1:]

    def put(self, text, who="human", **extra):
        return chat.store_message(self.role, self.uid, who, text, **extra)

    def test_journal_with_3500_partial_hits_keeps_only_the_right_item_and_speaker(self):
        originals = ["千夏的贝壳项链放在海蓝色匣子里", "水彩班的阿雾的房间号是709",
                     "枫树列车订的是环湖站台", "花灯比赛结果是冠军", "枫树列车订的是琉璃站台"]
        noise = ["千夏刚才去过咖啡店", "水彩班的安娜的房间号是302", "合唱班的阿雾的房间号是903",
                 "枫树小路上有一座新咖啡馆", "长河列车订的是风雪站台", "我今天参加了花灯展", "猜谜比赛结果是第三"]
        rows = self.fill(originals + [noise[i % len(noise)] + str(i) for i in range(3500)])
        cases = [
            ("你还记得千夏的贝壳项链放在哪儿吗", "海蓝色", ("千夏刚才",)),
            ("还记得水彩班的阿雾的房间号吗", "709", ("安娜", "合唱班")),
            ("枫树列车最后订的是哪个站台还记得吗", "琉璃站台", ("环湖站台", "长河列车", "枫树小路")),
            ("我上次说过花灯比赛结果是什么", "冠军", ("猜谜比赛", "花灯展")),
        ]
        ref = None
        for source in ("legacy", "sqlite", "scan"):
            if source == "sqlite":
                ref = (self.role, self.uid, self.put("晚安"))
                self.put("水彩班的阿雾的房间号在下一轮改成987")
            with patch.object(history_search, "AVAILABLE", source != "scan" and history_search.AVAILABLE):
                for question, answer, unrelated in cases:
                    with self.subTest(source=source, question=question):
                        recent, quotes = recall.prompt_window(rows[-24:], question, ref=ref,
                                                             scope=(self.role, self.uid))
                        self.assertIn(answer, quotes)
                        for other in (*unrelated, "下一轮"):
                            self.assertNotIn(other, quotes + str(recent))

    def test_all_eight_keys_with_partial_target_and_unrelated_future(self):
        self.fill(["AA BB CC DD target", "AA BB CC DD EE better"] + ["AA BB CC"] * 95)
        cutoff = self.put("check")
        self.put("AA BB CC DD EE FF GG HH future")
        for backend in (True, False):
            with patch.object(history_search, "AVAILABLE", backend and history_search.AVAILABLE):
                found = chat.get_matching_history(
                    self.role, self.uid, "AA BB CC DD EE FF GG HH".split(), limit=8,
                    before_recent=0, before_id=cutoff, owner_quotes=True,
                )
                self.assertEqual(len(found), 8)
                self.assertEqual([row["content"] for row in found[:2]], ["AA BB CC DD EE better", "AA BB CC DD target"])
                self.assertNotIn("future", str(found))

    def test_repeated_strangers_and_oversized_pastes_never_fill_the_owner_budget(self):
        original = "装订机存放在山茶柜"
        rows = [original]
        for i in range(90):
            rows.extend([{"role": "human", "content": "装订机存放在窗台", "name": "别人"},
                         "（別人の声）装订机存放在阳台", "装订机存放在 " + "花" * 380])
        self.fill(rows)
        for source in ("legacy", "sqlite"):
            if source == "sqlite":
                self.put("今天好")
            matches = chat.get_matching_history(self.role, self.uid, ["装订机"], owner_quotes=True, before_recent=0)
            self.assertEqual([row["content"] for row in matches], [original])

    def test_visible_versions_do_not_duplicate_or_revive_the_wrong_one(self):
        self.put("兰花箱的门牌换成青鸟")
        self.put("兰花箱的门牌换成白鹭")
        self.put("还记得兰花箱的门牌换成哪种了吗？")
        for question, expected, wrong in [("现在的兰花箱门牌还记得吗", "白鹭", "青鸟"),
                                           ("最早的兰花箱门牌呢", "青鸟", "白鹭")]:
            ref = (self.role, self.uid, self.put(question))
            recent, quotes = recall.prompt_window([], question, ref=ref)
            self.assertEqual((quotes + str(recent)).count(expected), 1)
            self.assertNotIn(wrong, quotes + str(recent))
            self.assertNotIn("哪种", quotes)

    def test_follow_up_correction_without_a_repeated_subject_is_preserved(self):
        self.put("木雕社的聚会订在周五")
        self.put("我猜订在周六吧", "ai")
        self.put("刚才说错了，改成周日")
        ref = (self.role, self.uid, self.put("你还记得木雕社的聚会吗"))
        recent, quotes = recall.prompt_window([], "你还记得木雕社的聚会吗", ref=ref)
        self.assertIn("周五", quotes)
        self.assertIn("改成周日", str(recent))
        self.assertNotIn("周六", str(recent))

    def test_fragments_are_not_joined_to_invent_a_persons_room(self):
        records = ["水彩班的安娜的房间号是302", "合唱班的阿雾的房间号是903"]
        question = "还记得水彩班的阿雾的房间号吗？"
        for record in records:
            self.put(record)
        facts.append_facts(records, "2026-01-01")
        before = self.put(question)
        recent, block = recall.prompt_window([], question, ref=(self.role, self.uid, before))
        self.assertIn("请勿拼接", block)
        initial = facts.memory_block(question) + str(recent) + block
        for code in ("302", "903"):
            self.assertNotIn(code, initial)
        correct = "水彩班的阿雾的房间号是709"
        facts.add_fact(correct, "recent")
        self.put(correct)
        before = self.put(question)
        recent, block = recall.prompt_window([], question, ref=(self.role, self.uid, before))
        for source in (facts.memory_block(question), str(recent) + block):
            self.assertIn("709", source)
            self.assertNotIn("302", source)
            self.assertNotIn("903", source)

    def test_fresh_profile_and_buried_cards_are_ranked_together(self):
        records = ["摄影社的小夏的唱片是绿色的", "陶艺社的阿黎的水杯是红色的"]
        question = "摄影社的小夏的唱片和陶艺社的阿黎的水杯分别是什么颜色？"
        facts.append_facts(records, "2025-01-01")
        for count in (0, 420):
            facts.append_facts([f"昨天整理第{i}个抽屉" for i in range(count)], "2025-02-01")
            facts.add_fact("枫树班的小夏不喜欢鱼", "recent")
            block = facts.memory_block(question)
            self.assertIn("绿色", block)
            self.assertIn("红色", block)
            self.assertNotIn("枫树班", block)

    def test_person_only_is_not_an_answer_to_a_specific_item_question(self):
        facts.append_facts(["阿雾的铜钱放在梳妆台", "阿雾的贝壳项链挂在衣架左边"], "2025-02-01")
        self.assertNotIn("阿雾", facts.memory_block("你还记得阿雾的蓝宝石手镯在哪吗？"))
        actual = facts.memory_block("你还记得阿雾的贝壳项链在哪吗？")
        self.assertIn("左边", actual)
        self.assertNotIn("梳妆台", actual)

    def test_weak_recent_match_and_assistant_guess_are_not_owner_evidence(self):
        self.put("阿雾的铜钱放在梳妆台")
        self.put("我猜阿雾的蓝宝石手镯装在红盒里", "ai")
        question = "我说过阿雾的蓝宝石手镯收在哪儿吗？"
        ref = (self.role, self.uid, self.put(question))
        recent, quotes = recall.prompt_window([], question, ref=ref)
        self.assertFalse(quotes)
        self.assertNotIn("梳妆台", str(recent))
        self.assertNotIn("红盒", str(recent))

    def test_an_unrecorded_specific_past_event_does_not_require_the_entire_profile(self):
        facts.add_fact("我叫小树", "core")
        facts.append_facts(["记下第" + str(i) + "次散步的天气" for i in range(210)], "模拟")
        q = "早安，我昨天买了什么牌子的吉他？"
        block = facts.memory_block(q)
        self.assertIn("小树", block)
        self.assertNotIn("散步", block)
        self.assertIn("散步", facts.memory_block("周末想做点什么"))
