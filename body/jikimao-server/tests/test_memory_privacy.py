"""Synthetic local store and a captured summary request. No provider or user data."""
from contextlib import ExitStack
from datetime import date, timedelta
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from jikimao_server import chat_history_manager as history, jikimao_memory as memory
from jikimao_server.memory_scope import bind_role, current_role, facts_path


class MemoryPrivacy(TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        root = Path(stack.enter_context(TemporaryDirectory()))
        stack.enter_context(patch.dict(os.environ, {
            "JIKIMAO_MEMORY_DIR": str(root / "memory"), "JIKIMAO_MEMORY_FILE": "",
            "JIKIMAO_HISTORY_DIR": str(root / "history"), "JIKIMAO_DEV_PREVIEW": "0",
        }))
        self.today = date.today()
        self.tomorrow = self.today + timedelta(days=1)
        self.room = history.create_new_history(current_role())

    def say(self, line, role="human", speaker="fixture", room=None):
        history.store_message(current_role(), room or self.room, role, line, speaker)

    def test_guest_or_credential_suppresses_following_replies_in_that_session(self):
        other = history.create_new_history(current_role())
        self.say("我喜欢晴天", room=other)
        self.say("一起看云")
        for speaker, line in (("stranger", "访客一"), ("別人", "访客二"), ("别人", "访客三"),
                              ("fixture", "（别人的声音）访客四"), ("fixture", "（別人の声）访客五"),
                              ("fixture", "我的验证码是 000000"), ("fixture", "私钥是演示用的假值")):
            self.say(line, speaker=speaker)
            self.say("转述私下的事", "ai")
            self.say("又接了一句", "ai")
        self.say("继续聊天", "ai", room=other)
        self.say("我喜欢蓝色")
        self.say("密码是虚构占位", "ai")
        self.say("跟着复述", "ai")
        self.say("我明天要去图书馆")
        self.say("记得带卡", "ai")
        block = memory._collect_transcript(self.today, self.tomorrow)
        self.assertCountEqual(block.splitlines(), [
            "主人: 一起看云", "主人: 我喜欢晴天", "极其猫: 继续聊天", "主人: 我喜欢蓝色",
            "主人: 我明天要去图书馆", "极其猫: 记得带卡",
        ])

    def test_legacy_cards_filtered_from_summary_and_all_fact_windows_without_deletion(self):
        cards = memory.load_sections()
        cards["core"] = [("2026", "登录密码是虚构样本"), ("2026", "喜欢山间散步")]
        cards["profile"] = [("2026", "纸飞机的私钥是演示样本"), ("验证码 000000", "另一个标记")]
        cards["recent"] = [("2026", "纸飞机的 API key 是虚构内容")]
        memory.save_sections(cards)
        before = facts_path().read_bytes()
        for mode in ({}, {"brief": True}, {"immediate": True}, {"focused": True}):
            block = memory.memory_block("还记得纸飞机吗", **mode)
            self.assertIn("山间散步", block)
            for hidden in ("样本", "另一个标记", "纸飞机", "000000"):
                self.assertNotIn(hidden, block)
        with bind_role("other"):
            self.assertFalse(memory.load_facts())
        self.assertEqual(memory.load_facts(), ["喜欢山间散步"])
        self.say("普通的一天")
        self.say("验证码是 000000")
        self.say("一段敏感回复", "ai")
        with patch.object(memory, "_ask_brain", return_value=json.dumps({"add_profile": []})) as ask:
            memory.run_daily_summary(self.tomorrow)
        ask.assert_called_once()
        prompt = ask.call_args.args[0]
        self.assertIn("普通的一天", prompt)
        self.assertIn("山间散步", prompt)
        for hidden in ("样本", "另一个标记", "纸飞机", "000000", "一段敏感回复"):
            self.assertNotIn(hidden, prompt)
        self.assertEqual(facts_path().read_bytes(), before)

    def test_summary_cannot_merge_or_add_secrets(self):
        memory.add_fact("喜欢猫")
        added = memory._commit_summary(self.today, {
            "merge_profile": [{"replace": "喜欢猫", "with": "密码是演示值"}],
            "add_core": ["API key 是演示值"], "add_profile": ["一次性验证码 000000"],
            "add_recent": ["私钥是演示值", "今天练了小提琴"],
        })
        self.assertEqual(added, ["[recent] 今天练了小提琴"])
        self.assertEqual(memory.load_facts(), ["喜欢猫", "今天练了小提琴"])
        self.assertFalse(memory.load_sections()["archive"])
        self.assertNotIn("演示值", facts_path().read_text("utf-8"))

    def test_tool_batch_and_relearn_reject_secrets_without_storing_extra_copies(self):
        for value in ("密码是演示值", "我的私钥是演示值", "验证码 000000", "ＡＰＩ　ｋｅｙ 是演示值",
                      "API\nkey 是演示值", "-----BEGIN " + "PRIVATE KEY-----", "sk-" + "X" * 24):
            with self.subTest(kind=value[:3]):
                self.assertFalse(memory.add_fact(value)[0])
                reply = memory.run_memory_tool("remember", {"tier": "core", "fact": value})
                self.assertIn("跳过", reply)
                self.assertNotIn(value, reply)
                memory.run_memory_tool("forget_memory", {"keyword": value})
        self.assertFalse(facts_path().exists())
        reply = memory.run_memory_tool("remember", {"fact": "演示值"}, relearn="我的密码是演示值")
        self.assertIn("跳过", reply)
        self.assertEqual(memory.append_facts(["喜欢木工", "验证码 000000"], "测试"), ["喜欢木工"])
        self.assertEqual(memory.append_facts(["另一个标记"], "验证码 000000"), [])
        self.assertEqual(memory.load_facts(), ["喜欢木工"])

    def test_abandoned_or_merged_private_rows_remain_untouched_by_summary(self):
        cards = memory.load_sections()
        cards["profile"] = [("密码是演示值", "标签含有私密信息")]
        cards["recent"] = [("2026", "验证码 000000")]
        memory.save_sections(cards)
        with patch.object(memory, "_save_state"):
            memory._commit_summary(self.today, {
                "merge_profile": [{"replace": "标签含有私密信息", "with": "不该进入记忆的替换"}],
                "archive_recent": ["验证码 000000"],
                "add_profile": ["最近在学习 API 设计"],
            })
        self.assertEqual(memory.load_facts(), ["最近在学习 API 设计"])
        self.assertEqual(memory.load_sections()["recent"], cards["recent"])
        self.assertFalse(memory.load_sections()["archive"])

    def test_topic_recall_uses_the_same_secret_filter(self):
        from jikimao_server.turn_recall import prepare_recall

        self.say("下次聊 OTP 000000 吧")
        self.say("下次聊木工吧")
        query = "上次说好下次聊什么？"
        ref = (current_role(), self.room, history.store_message(current_role(), self.room, "human", query))
        recall = prepare_recall([], query, ref=ref, scope=ref[:2], brief=False, allow_history=True)
        self.assertIn("木工", recall.window[1])
        self.assertNotIn("000000", recall.window[1])
