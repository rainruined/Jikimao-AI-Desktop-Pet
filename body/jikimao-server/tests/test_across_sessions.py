"""Past-chat retrieval must remain an explicit, same-character owner action."""
from contextlib import ExitStack
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from jikimao_server import chat_history_manager as db, history_search
from jikimao_server import conversation_recall as recall, jikimao_memory as facts
from jikimao_server.memory_scope import bind_role, history_dir


class AcrossSessions(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        folder = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        stack.enter_context(patch.dict(os.environ, {
            "JIKIMAO_MEMORY_DIR": str(folder / "memory"), "JIKIMAO_HISTORY_DIR": str(folder / "chats")}))
        self.role = "gem"
        stack.enter_context(bind_role(self.role))
        self.other = db.create_new_history(self.role)
        self.uid = db.create_new_history(self.role)
        self.question = "翻翻以前的聊天，我上次说过千夏的贝壳项链放在哪儿吗？"
        self.answer = "千夏的贝壳项链放在海蓝色匣子里"

    def ask(self, query=None, **options):
        question = query or self.question
        mid = db.store_message(self.role, self.uid, "human", question)
        return recall.prompt_window([], question, ref=(self.role, self.uid, mid), **options)

    def test_past_owner_quotes_only_not_a_general_history_search(self):
        db.store_message(self.role, self.other, "human", self.answer)
        for text, who, args in [("访客甲", "human", {"name": "别人"}), ("助理", "ai", {}),
                                ("（別人の声）", "human", {}), ("系统", "system", {})]:
            db.store_message(self.role, self.other, who, text + self.answer, **args)
        db.store_message("fish", self.other, "human", "另一角色" + self.answer)
        self.assertEqual(db.get_matching_history(self.role, self.uid, ["项链"], before_recent=0), [])
        self.assertEqual(db.get_matching_history(self.role, self.uid, ["项链"], across_sessions=True), [])
        recent, block = self.ask()
        self.assertEqual(recent, [])
        self.assertIn(self.answer, block)
        for token in ("访客甲", "助理", "（別人の声）", "系统", "另一角色", self.other):
            self.assertNotIn(token, block)
        for options in ({"brief": True}, {"allow_recall": False}):
            self.assertNotIn("海蓝色", str(self.ask(**options)))
        for question in ("你记得我之前说过的千夏的贝壳项链放在哪吗？", "千夏的贝壳项链很漂亮", "我刚才说千夏的贝壳项链放在哪儿？",
                         "在这次聊天里我说过千夏的贝壳项链吗？", "记得提醒我去取千夏的贝壳项链",
                         "我说过千夏的贝壳项链很漂亮。", "别翻聊天记录找千夏的贝壳项链"):
            self.assertNotIn("海蓝色", str(self.ask(question)), question)

    def test_short_topic_and_negative_requests(self):
        db.store_message(self.role, self.other, "human", "风铃在神社门口")
        self.assertIn("神社门口", self.ask("翻翻以前的聊天，风铃在哪儿？")[1])
        for query in ("我上次说过风铃在哪儿吗？", "别去翻以前的聊天，风铃在哪儿？",
                      "只看当前会话，不要翻聊天记录，风铃在哪儿？", "翻翻以前的聊天"):
            self.assertNotIn("神社门口", str(self.ask(query)), query)

    def test_archiving_or_deleting_a_chat_takes_effect_at_once(self):
        db.store_message(self.role, self.other, "human", self.answer)
        self.assertIn("海蓝色", self.ask()[1])
        facts.archive_matching("贝壳项链")
        self.assertNotIn("海蓝色", str(self.ask()))
        self.assertIn(self.answer, db.export_history_json(self.role, self.other))
        db.store_message(self.role, self.other, "human", "紫苏灯笼挂在小阁楼")
        query = "翻翻聊天记录，我以前提过紫苏灯笼在哪吗？"
        self.assertIn("小阁楼", self.ask(query)[1])
        self.assertTrue(db.delete_history(self.role, self.other))
        self.assertNotIn("小阁楼", str(self.ask(query)))

    def test_local_history_is_not_an_action_or_search_engine_request(self):
        from jikimao_server.companion_tools import offered
        for query in ("查一下聊天记录，我说过打开哪个网站？", "搜索之前的聊天，提醒我的时间呢？",
                      "帮我搜一下聊天记录里我提过什么", "查一下我们的追番日记", "打开追番日记",
                      "Search my previous chats for the red umbrella.",
                      "翻翻聊天记录，我提过要给谁画张画？"):
            self.assertFalse(offered(query), query)
        self.assertIn("search_web", offered("帮我搜索一下宇宙中的行星"))
        self.assertIn("open_app", offered("帮我打开记事本"))

    def test_row_boundary_also_applies_to_other_windows(self):
        db.store_message(self.role, self.other, "human", self.answer)
        mid = db.store_message(self.role, self.uid, "human", self.question)
        future = db.store_message(self.role, self.other, "human", "千夏的贝壳项链放在明天寄出的包裹里")
        ref = (self.role, self.uid, mid)
        block = recall.prompt_window([], self.question, ref=ref)[1]
        self.assertIn(self.answer, block)
        self.assertNotIn("包裹", block)
        self.assertNotIn(self.answer, str(recall.prompt_window([], self.question, ref=(self.role, self.uid, future))))
        with bind_role("fish"):
            self.assertEqual(recall.prompt_window([], self.question, ref=ref), ([], ""))

    def test_chronology_instead_of_import_order_with_and_without_index(self):
        for uid, date, code in [("mar", "03", "C-035"), ("jan", "01", "A-079"), ("feb", "02", "B-067")]:
            data = [{"role": "metadata"}, {"role": "human", "content": "铁路模型编号为 " + code,
                                           "timestamp": f"2026-{date}-01T02:00:00"}]
            (history_dir() / (uid + ".json")).write_text(json.dumps(data), "utf-8")
            with db._database(self.role, write=True) as (cx, folder):
                db._session_for_update(cx, folder, uid)
        for index in (history_search.AVAILABLE, False):
            with patch.object(history_search, "AVAILABLE", index):
                initial = self.ask("查一下聊天记录，我最早说过的铁路模型编号是什么？")[1]
                latest = self.ask("翻翻以前的聊天，我提过的最新铁路模型编号是什么？")[1]
                self.assertIn("A-079", initial)
                self.assertNotIn("C-035", initial)
                self.assertIn("C-035", latest)
                self.assertNotIn("A-079", latest)
                self.assertNotIn("B-067", latest)
