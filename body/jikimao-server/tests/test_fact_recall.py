"""Retrieval regressions against real, synthetic per-role Markdown files. No API calls."""
import os
import random
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from jikimao_server import jikimao_memory as facts
from jikimao_server.memory_scope import bind_role, facts_path


class FactRecallTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, {
            "JIKIMAO_MEMORY_DIR": str(Path(tmp.name) / "memory"),
            "JIKIMAO_MEMORY_FILE": "",
            "JIKIMAO_HISTORY_DIR": str(Path(tmp.name) / "history"),
        })
        env.start()
        self.addCleanup(env.stop)
        for name, size in (("MAX_PROFILE_CHARS", 2000), ("MAX_RECENT_CHARS", 1000)):
            limit = patch.object(facts, name, size)
            limit.start()
            self.addCleanup(limit.stop)

    def bury(self, *records, tier="profile"):
        """Write facts normally, then age them out with 420 unrelated entries."""
        for day, text in enumerate(records, 1):
            self.assertTrue(facts.add_fact(text, tier, tag=f"2025-01-{day:02}")[0])
        data = facts.load_sections()
        data[tier].extend(("2026-02-01", f"整理第{i}号纸箱里的回形针") for i in range(420))
        facts.save_sections(data)
        baseline = facts.memory_block()
        for text in records:
            self.assertNotIn(text, baseline)

    def test_01_older_profile(self):
        self.bury("星砂唱片在储物柜的下层")
        self.assertIn("储物柜的下层", facts.memory_block("那张星砂唱片在哪？"))

    def test_02_older_recent(self):
        self.bury("仓鼠的跑轮要换成软木的", tier="recent")
        self.assertIn("软木", facts.memory_block("仓鼠跑轮怎么办"))

    def test_03_core_stays_visible_without_query(self):
        facts.add_fact("请别叫我队长", "core")
        self.bury("平时散步")
        self.assertIn("请别叫我队长", facts.memory_block())

    def test_04_same_name_different_people(self):
        self.bury("小夏是乐队的鼓手", "小夏是隔壁店老板", "小夏是朋友养的猫", "小夏在美术社负责水彩")
        block = facts.memory_block("美术社的小夏擅长什么？")
        self.assertIn("水彩", block)
        for wrong in ("鼓手", "店老板", "养的猫"):
            self.assertNotIn(wrong, block)

    def test_05_compound_noun(self):
        self.bury("青柠茶只加糖", "青柠糖是礼物", "青柠蛋糕放在冰箱", "青柠汽水买了两箱")
        block = facts.memory_block("青柠汽水")
        self.assertIn("两箱", block)
        self.assertNotIn("只加糖", block)

    def test_06_explicit_current_value_after_many_changes(self):
        self.bury(*(f"门铃音效改成了{x}" for x in ["铜锣", "海浪", "飞鸟", "春雨", "八音盒"]))
        block = facts.memory_block("门铃音效现在用什么")
        self.assertIn("八音盒", block)
        self.assertNotIn("铜锣", block)
        self.assertIn("铜锣", facts_path().read_text("utf-8"))  # retrieval must not delete history

    def test_07_first_value_is_still_recallable(self):
        self.bury(*(f"门铃音效改成了{x}" for x in ["铜锣", "海浪", "飞鸟", "春雨", "八音盒"]))
        self.assertIn("铜锣", facts.memory_block("最早的门铃音效是哪一版"))

    def test_08_current_negation(self):
        self.bury("主人喜欢杏仁奶", "主人已经不喜欢杏仁奶了")
        block = facts.memory_block("我现在喜欢杏仁奶吗？")
        self.assertIn("不喜欢杏仁奶", block)
        self.assertNotIn("主人喜欢杏仁奶", block)

    def test_09_visible_correction_beats_stale_match(self):
        self.bury("主人喜欢辣汤")
        facts.add_fact("主人不再喜欢辣汤", "recent", tag="2026-03-05")
        block = facts.memory_block("最近还喜欢辣汤吗")
        self.assertIn("不再喜欢辣汤", block)
        self.assertNotIn("主人喜欢辣汤", block)

    def test_10_preserve_entire_negated_fact(self):
        self.bury("主人不讨厌紫苏，只是不吃紫苏味的糖")
        self.assertIn("不讨厌紫苏，只是不吃紫苏味的糖", facts.memory_block("紫苏"))

    def test_11_chinese_japanese_english(self):
        self.bury("主人在京都的喫茶店捡到 Orbit 玩偶")
        self.assertIn("玩偶", facts.memory_block("还记得京都の喫茶店とORBIT吗？"))

    def test_12_fullwidth_latin(self):
        self.bury("买过一台 ＫＥＹＣＨＲＯＮ 键盘")
        self.assertIn("键盘", facts.memory_block("Keychron"))

    def test_13_halfwidth_katakana(self):
        self.bury("蓝盒子装的是ｶﾞﾗｽの花")
        self.assertIn("蓝盒子", facts.memory_block("ガラス"))

    def test_14_languages_with_symbols(self):
        self.bury("主人用 C++ 做渲染器", "主人用 C# 写记账本")
        block = facts.memory_block("C#")
        self.assertIn("记账本", block)
        self.assertNotIn("渲染器", block)

    def test_15_distinguish_codes(self):
        self.bury("RX-71 是台灯", "RX-72 是鼠标", "RX-73 是耳机", "RX-74 是电源")
        block = facts.memory_block("RX-74")
        self.assertIn("电源", block)
        self.assertNotIn("鼠标", block)

    def test_16_no_incidental_english_match(self):
        self.bury("The coffee jar is blue", "The book is green")
        block = facts.memory_block("Do you remember the skylight?")
        self.assertNotIn("coffee", block)
        self.assertNotIn("book", block)

    def test_17_no_incidental_question_match(self):
        self.bury("上次去过海洋馆", "上次去过水族店")
        self.assertNotIn("海洋馆", facts.memory_block("你还记得上次说过什么吗？"))

    def test_18_archive_after_warming_cache(self):
        self.bury("石榴盒底有纸条")
        self.assertIn("有纸条", facts.memory_block("石榴盒"))
        self.assertEqual(facts.archive_matching("石榴盒"), ["石榴盒底有纸条"])
        self.assertNotIn("有纸条", facts.memory_block("石榴盒"))
        self.assertTrue(facts.load_sections()["archive"])

    def test_19_same_query_private_to_each_role(self):
        self.bury("荧光瓶里面是红豆")
        self.assertIn("红豆", facts.memory_block("荧光瓶"))
        with bind_role("fish"):
            self.assertEqual(facts.memory_block("荧光瓶"), "")
            self.bury("荧光瓶里面是萤火虫")
            block = facts.memory_block("荧光瓶")
            self.assertIn("萤火虫", block)
            self.assertNotIn("红豆", block)
        self.assertNotIn("萤火虫", facts.memory_block("荧光瓶"))

    def test_20_oversized_recent_does_not_bypass_prompt_budget(self):
        facts.add_fact("普通近况", "recent")
        facts.add_fact("手改的超长段落" + "茶" * 12000, "recent")
        block = facts.memory_block("超长段落")
        self.assertLess(len(block), 1500)
        self.assertIn("普通近况", block)

    def test_21_do_not_duplicate_visible_fact(self):
        facts.add_fact("柚子皮用于做果酱")
        self.assertEqual(facts.memory_block("柚子皮").count("柚子皮用于做果酱"), 1)

    def test_22_recall_has_a_hard_cap(self):
        self.bury(*(f"琉璃杯编号{i}" for i in range(14)))
        count = facts.memory_block("琉璃杯").count("琉璃杯编号")
        self.assertGreater(count, 0)
        self.assertLessEqual(count, 3)

    def test_23_explicit_latest_across_tiers_uses_date(self):
        self.bury("电台代号为北星", tier="recent")
        self.bury("代号更新记录")
        data = facts.load_sections()
        data["profile"].insert(0, ("2025-12-02 17:00", "电台代号为南风"))
        facts.save_sections(data)
        block = facts.memory_block("最新电台代号")
        self.assertIn("南风", block)
        self.assertNotIn("北星", block)

    def test_24_one_hundred_collisions_in_one_thousand_facts(self):
        rng = random.Random(2506)
        subjects = "摄影 漫画 音乐 美术 历史 天文 篮球 插花 合唱 数学".split()
        names = "小夏 阿喵 茶茶 珊瑚 七七 小满 风铃 小猫 露露 秋秋".split()
        snacks = "咖啡 乌龙茶 豆浆 奶茶 气泡水 雪糕 冰沙 蓝莓酱 拿铁 红茶".split()
        targets = [(f"{club}社的{name}", f"卡片编号{100 + i * 10 + j}")
                   for i, club in enumerate(subjects) for j, name in enumerate(names)]
        records = [("2025-06-01", f"{name}的{code}") for name, code in targets]
        rng.shuffle(records)
        for i in range(900):
            token, snack = rng.choice(names + subjects), rng.choice(snacks)
            event = rng.choice([f"{token}路过，带来{snack}", f"今天整理了{token}的{snack}",
                                f"{token}提醒要去拿{snack}", f"忘了给{token}买{snack}"])
            records.append(("2025-07-02", f"{event}，标签{i:04}"))
        data = facts.load_sections()
        data["profile"] = records
        facts.save_sections(data)
        self.assertNotIn("卡片编号", facts.memory_block())
        for name, code in targets:
            block = facts.memory_block(f"你还记得{name}的卡片编号吗？")
            self.assertIn(code, block)
            self.assertEqual(block.count("卡片编号"), 1, name)

    def test_25_date_label_must_not_displace_a_complete_fact(self):
        complete = "薄荷清单" + "茶" * 350 + "不加糖"
        self.bury(complete)
        self.assertIn(complete, facts.memory_block("薄荷清单"))

    def test_26_two_independent_topics_can_both_be_recalled(self):
        self.bury("美术社小夏的储物柜是灰色", "小夏的外号是彩虹", "七七用的水杯是黄色")
        block = facts.memory_block("美术社小夏和七七的水杯")
        self.assertIn("灰色", block)
        self.assertIn("黄色", block)
        self.assertNotIn("彩虹", block)
