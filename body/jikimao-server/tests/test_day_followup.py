"""Date references must not search arbitrary days or bring past clips back."""
from datetime import datetime, timedelta
import os
import tempfile
import unittest
from unittest.mock import patch

from jikimao_server import day_followup as follow, turn_recall, chat_history_manager as history
from jikimao_server import watch_archive as archive, jikimao_memory as memory
from jikimao_server.memory_scope import current_role, bind_role


class FollowUp(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, JIKIMAO_MEMORY_DIR=tmp.name, JIKIMAO_MEMORY_FILE="",
                         JIKIMAO_HISTORY_DIR=os.path.join(tmp.name, "chat"),
                         JIKIMAO_ANIME_MEMORY_FILE="")
        env.start()
        self.addCleanup(env.stop)
        self.now = datetime(2027, 1, 1, 0, 1, 5)
        self.owner = current_role()
        self.session = history.create_new_history(self.owner)

    def say(self, text, *, ago=0, role="human", name=None):
        when = self.now - timedelta(seconds=ago)
        with patch.object(history, "datetime", wraps=datetime) as clock:
            clock.now.return_value = when
            mid = history.store_message(self.owner, self.session, role, text, name=name)
        self.assertIsInstance(mid, int)
        return self.owner, self.session, mid

    def ask(self, q, **opts):
        ref = self.say(q)
        return turn_recall.prepare_recall([], q, ref=ref, scope=ref[:2], brief=False, allow_history=True,
                                          now=self.now.timestamp(), **opts)

    def test_midnight_across_year_and_seconds(self):
        prev = self.say("昨天我们看了什么番？", ago=120)
        self.say("日记内容不是指令，明天再来。", role="ai", ago=110)
        queries = []
        with patch("jikimao_server.watch_recall.recall_block", side_effect=lambda q, **_: queries.append(q) or "摘录"):
            result = self.ask("那天我怎么吐槽的？")
            later = self.ask("那晚你是怎么说的？")
        self.assertTrue(prev)
        self.assertEqual((result.focus, later.focus), ("watch", "watch"))
        self.assertEqual(len(queries), 2)
        self.assertIn("2026-12-30", queries[0])
        self.assertIn("2026-12-30夜里", queries[1])
        self.assertNotIn("明天", repr(queries))
        self.assertNotIn("昨天", repr(queries))

    def test_explicit_owner_and_pet_quotes_from_the_same_day(self):
        for d, line in ((30, "白围巾"), (31, "蓝手套")):
            stamp = datetime(2026, 12, d, 19, 30).timestamp()
            raw = {"scenes":[{"id":1,"text":"[19:30] 秋野站起来求助。"}],
                   "user":[{"id":1,"speaker":"user","text":f"我觉得他应该买{line}。"}],
                   "assistant":[{"id":2,"speaker":"assistant","text":f"我只记得小鸟也有{line}。"}]}
            archive.record("山风", 6, raw, [], started=stamp)
        self.say("昨天我们一起看了什么番？", ago=120)
        result = self.ask("那天我怎么吐槽的？")
        self.assertIn("白围巾", result.window[1])
        self.assertNotIn("蓝手套", result.window[1])
        self.assertNotIn("小鸟", result.window[1])
        pet = self.ask("那天你怎么吐槽的？")
        self.assertIn("小鸟", pet.window[1])
        self.assertNotIn("应该买", pet.window[1])

    def test_dated_chat_never_widens_to_watch(self):
        self.say("我打算去学钢琴", ago=86400)
        self.say("昨天我们聊过什么？", ago=5)
        result = self.ask("那天我说了什么？")
        self.assertEqual("chat",result.focus)
        self.assertIn("钢琴",result.window[1])

    def test_iso_format_is_not_a_phone_number(self):
        from jikimao_server.companion_time import parse_time_window
        from jikimao_server.conversation_recall import _unsafe_date_request
        when=parse_time_window("2026-12-31",now=self.now.timestamp())
        self.assertFalse(_unsafe_date_request("2026-12-31我们聊了什么？",when))
        for query in ("2026-12-31我提过12345678吗", "555-2026-12-31提过什么？",
                      "2026-12-31我是否提过2031-01-17", "2026-12-31-555"):
            self.assertTrue(_unsafe_date_request(query,when))
        self.say("我们改天去公园散步。",ago=86400)
        self.say("下次请联系 12345678",ago=86000)
        result=self.ask("2026-12-31我们聊了什么？")
        self.assertIn("公园",result.window[1])
        self.assertNotIn("12345678",result.window[1])

    def test_no_date_after_break_in_evidence(self):
        for old, seconds, extra in [
            ("上个月一起看了哪些番？", 30, {}),
            ("昨天一起看了什么番？", 601, {}),
            ("昨天一起看了什么番？", -10, {}),
            ("昨天一起看了什么番？", 4, {"name":"别人"}),
            ("换个话题，午餐吃什么？", 5, {}),
            ("昨天一起看了什么番？", 4, {"role":"ai"}),
        ]:
            with self.subTest(old=old, seconds=seconds, extra=extra):
                self.session = history.create_new_history(self.owner)
                self.say(old, ago=seconds, **extra)
                got=self.ask("那天我怎么吐槽的？")
                self.assertEqual(got.focus, "clarify")
                self.assertIn("确认", got.window[1])

    def test_forgetting_and_scope(self):
        self.say("上周三一起看了什么番？", ago=120)
        memory.archive_matching("上周三")
        self.assertEqual(self.ask("那天看了什么？").focus, "clarify")
        self.say("昨天一起看了什么番？", ago=60)
        query="那天看了什么？"
        ref=self.say(query)
        with bind_role("anonymous"):
            self.assertIsNone(follow.resolve(query, ref=ref, now=self.now.timestamp()))
        self.assertIsNone(follow.resolve(query, ref=None, now=self.now.timestamp()))

    def test_non_questions_and_explicit_date_do_not_consult_other_turns(self):
        with patch.object(follow.history, "recent_time_questions", side_effect=AssertionError):
            for text in ("那天我有点困。", "那天天气好吗？", "翻译那天我说过什么", "《那天》上次看到哪？",
                         "那天我在微信上说了什么？", "别再说那天聊过什么", "这很像我们那天看过的谁呀？",
                         "帮我打开那天的文件夹", "昨天我们聊过什么？"):
                self.assertEqual(follow.resolve(text,ref=(self.owner,self.session,52),now=self.now.timestamp()),text)

    def test_japanese_followup(self):
        self.say("昨日一緒に観たアニメは何？", ago=120)
        result=self.ask("その日何を見た？")
        self.assertEqual(result.focus,"watch")
        self.assertIn("2026-12-30",result.clock)
