"""Regression tests use only per-test, fabricated histories and roles."""
import asyncio
from contextlib import ExitStack
from datetime import date, timedelta
import inspect
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace as Obj
import unittest
from unittest.mock import Mock, patch

from jikimao_server import chat_history_manager as db, jikimao_memory as facts
from jikimao_server import companion_tools, conversation_recall, jikimao_audio_input as voice
from jikimao_server.agent.agents.basic_memory_agent import BasicMemoryAgent
from jikimao_server.agent.input_types import BatchInput, TextData, TextSource
from jikimao_server.conversations.conversation_handler import _rollback_unspoken_turn
from jikimao_server.mcpp.mcp_client import MCPClient
from jikimao_server.memory_scope import bind_role, current_role, facts_path


class ConversationContinuity(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        stack.enter_context(patch.dict(os.environ, {
            "JIKIMAO_MEMORY_DIR": str(root / "memory"), "JIKIMAO_HISTORY_DIR": str(root / "history"),
            "JIKIMAO_MEMORY_FILE": "", "JIKIMAO_ANIME_MEMORY_FILE": "",
        }))
        self.role = current_role()
        self.uid = db.create_new_history(self.role)
        self.transmissions = []

        async def send(messages, system):
            self.transmissions.append((messages, system))
            yield "received"

        self.agent = BasicMemoryAgent(llm=Obj(chat_completion=send), system="persona", live2d_model=Mock())
        self.raw = inspect.unwrap(self.agent.chat)

    def insert(self, text, who="human", **attrs):
        return db.store_message(self.role, self.uid, who, text, **attrs)

    def frame(self, text, **meta):
        ref = (self.role, self.uid, self.insert(text))
        return BatchInput([TextData(TextSource.INPUT, text)], metadata={"_message_ref": ref, **meta})

    def ask(self, text):
        return conversation_recall.prompt_window([], text, scope=(self.role, self.uid))[1]

    async def test_new_message_in_another_window_is_visible_but_future_messages_are_not(self):
        self.agent.set_memory_from_history(self.role, self.uid)
        self.insert("我从另一个窗口说清晨看海")
        batch = self.frame("清晨去哪？")
        self.insert("这是下一轮不能提前看到")
        self.assertEqual([x async for x in self.raw(batch)], ["received"])
        sent = json.dumps(self.transmissions, ensure_ascii=False)
        self.assertIn("看海", sent)
        self.assertEqual(sent.count("清晨去哪"), 1)
        for private in ("下一轮", "_mid", "_ref", self.uid):
            self.assertNotIn(private, sent)

    def test_prompt_assembly_never_appends_the_new_input_to_the_recall_window(self):
        self.insert("之前聊过的一本绘本")
        frame = self.frame("今天想看新的绘本")
        window = conversation_recall.prompt_window([], "今天想看新的绘本", ref=frame.metadata["_message_ref"])
        before = json.dumps(window, ensure_ascii=False)
        for _ in range(2):
            messages = self.agent._to_messages(frame, window=window)
            self.assertEqual(str(messages).count("今天想看新的绘本"), 1)
            self.assertEqual(json.dumps(window, ensure_ascii=False), before)

    async def test_recall_in_real_turn_keeps_old_quotes_separate(self):
        self.insert("星辰盒的钥匙放在书架顶。")
        self.insert("我猜星辰盒的钥匙放在地毯下", "ai")
        self.insert("星辰盒的钥匙是假的", name="别人")
        for n in range(30):
            self.insert(f"第{n}次换花盆")
        batch = self.frame("还记得星辰盒的钥匙在哪里吗？")
        self.insert("下一轮说星辰盒钥匙弄丢了")
        _ = [x async for x in self.raw(batch)]
        messages, _ = self.transmissions[0]
        self.assertLessEqual(len(messages), 9)
        self.assertIn("书架顶", str(messages))
        for invalid in ("地毯下", "是假的", "弄丢了"):
            self.assertNotIn(invalid, str(messages))
        self.assertNotIn("书架顶", str(self.agent._memory))
        self.assertNotIn("引文结束", str(db.get_history(self.role, self.uid)))

    async def test_ordinary_and_skip_turns_do_not_search(self):
        with patch.object(db, "get_matching_history", side_effect=AssertionError()) as search:
            for q, meta in [("你好", {}), ("回想一下实验箱", {"proactive_speak": True}),
                            ("记得实验箱吗", {"skip_memory": True}), ("记得实验箱吗", {"speaker": "stranger"})]:
                _ = [x async for x in self.raw(self.frame(q, **meta))]
            search.assert_not_called()
        self.assertEqual(self.transmissions[-1][1], self.agent._base_system)
        self.assertEqual(len(self.transmissions[-1][0]), 1)

    def test_recent_bounded_without_splitting_and_mismatched_scope_hidden(self):
        previous = [{"role": "user", "content": str(k)} for k in range(70)]
        window = conversation_recall.prompt_window
        self.assertEqual(len(window(previous, "")[0]), 24)
        self.assertEqual(len(window(previous, "", brief=True)[0]), 8)
        previous[-2]["content"] = "别" + "动" * 20000
        self.assertEqual(window(previous, "")[0], previous[-1:])
        with bind_role("fish"):
            self.assertEqual(window(previous, "我说过什么", scope=(self.role, self.uid)), ([], ""))
            self.assertEqual(window(previous, "我说过什么", ref=(self.role, self.uid, 1)), ([], ""))

    async def test_immediate_exchange_has_transient_speaker_labels_only(self):
        facts.add_fact("新人奖杯放在月光架上")
        self.insert("我说先吃豆腐")
        for j in range(6):
            self.insert(f"今天去了第{j}间咖啡馆")
        self.insert("早饭我吃了锅贴")
        self.insert("我还想来一杯牛奶", "ai")
        with patch.object(db, "get_matching_history", side_effect=AssertionError()) as search:
            _ = [x async for x in self.raw(self.frame("还记得我们刚才说的早饭吗？"))]
            search.assert_not_called()
        prompt = str(self.transmissions[-1])
        self.assertIn("【主人上一条发言】早饭我吃了锅贴", prompt)
        self.assertIn("【桌宠上一条回复】我还想来一杯牛奶", prompt)
        for noise in ("月光架", "豆腐", "第0间", "第1间"):
            self.assertNotIn(noise, prompt)
        for saved in (self.agent._memory, db.get_history(self.role, self.uid)):
            self.assertNotIn("上一条", str(saved))

    async def test_hidden_last_exchange_does_not_promote_older_turns(self):
        self.insert("早餐吃了煎饼")
        self.insert("我也喜欢煎饼", "ai")
        self.insert("早餐后来换成了玉米粥")
        self.insert("那这次是热的呢", "ai")
        facts.archive_matching("玉米粥")
        _ = [x async for x in self.raw(self.frame("我上一句说早餐吃了什么？"))]
        messages, _ = self.transmissions[-1]
        for text in ("玉米粥", "热的", "煎饼", "上一条发言", "上一条回复"):
            self.assertNotIn(text, str(messages))

    def test_bounded_window_does_not_expose_an_unpaired_private_reply(self):
        for count, question in [(24, "聊聊"), (6, "你刚才说什么了？")]:
            rows = [{"role": "ai", "content": "窗外的人让我保守秘密"}]
            rows.extend({"role": "human", "content": f"散步{i}"} for i in range(count - 1))
            recent, _ = conversation_recall.prompt_window(rows, question)
            self.assertNotIn("秘密", str(recent))
            self.assertIn(f"散步{count - 2}", str(recent))

    def test_oldest_can_be_before_eighty_changes_and_ignores_assistant(self):
        for n in range(90):
            self.insert(f"铁路模型编号改为 R-{n:03}")
        self.insert("铁路模型编号为 R-990", "ai")
        first = self.ask("最早的铁路模型编号是什么")
        self.assertIn("R-000", first)
        self.assertNotIn("R-089", first)
        recent = self.ask("还记得最新铁路模型编号吗")
        self.assertIn("R-089", recent)
        self.assertNotIn("R-990", recent)

    def test_do_not_retrieve_a_different_object_belonging_to_same_person(self):
        self.insert("柚子的书包挂在窗台")
        self.insert("柚子的发夹在抽屉里")
        self.assertIn("抽屉", self.ask("还记得柚子的发夹吗"))
        self.assertFalse(self.ask("还记得柚子的天蓝色钢笔收在哪吗"))
        self.assertFalse(self.ask("我上次说过什么来着？"))

    def test_manual_forget_filters_raw_history_and_future_daily_summaries(self):
        for text in ("长绳冠军奖杯藏在木箱", "小雨伞用了浅紫色"):
            self.insert(text)
            self.insert("记好了喵！", "ai")
        self.insert("我还想学游泳。")
        facts.add_fact("长绳冠军奖杯藏在木箱中。")
        facts.archive_matching("冠军奖杯")
        facts.run_memory_tool("forget_memory", {"keyword": "小雨伞"})
        self.assertFalse(self.ask("长绳冠军奖杯藏在哪，还记得吗？"))
        self.assertFalse(self.ask("你记得小雨伞吗"))
        frame = self.frame("你好")
        recent, _ = conversation_recall.prompt_window([], "", ref=frame.metadata["_message_ref"])
        tomorrow = date.today() + timedelta(days=1)
        transcript = facts._collect_transcript(date.today(), tomorrow)
        for taboo in ("木箱", "浅紫色", "记好了"):
            self.assertNotIn(taboo, str(recent))
            self.assertNotIn(taboo, transcript)
        self.assertIn("游泳", transcript)
        self.assertIn("浅紫色", db.export_history_json(self.role, self.uid))
        facts._commit_summary(tomorrow, {"add_profile": ["我把小雨伞涂成浅紫色", "我爱游泳"]})
        self.assertEqual(facts.load_facts(), ["我爱游泳"])

    def test_daily_summary_isolates_forgotten_and_guest_replies_per_chat(self):
        since, until = date(2026, 5, 6), date(2026, 5, 7)

        def message(second, role, text, **extra):
            return dict(timestamp=f"2026-05-06T10:00:{second:02}", role=role, content=text, **extra)

        chats = {
            "tea": [message(0, "human", "云朵奶茶只加蜂蜜"), message(2, "ai", "一勺蜂蜜就够了"),
                    message(4, "human", "我想去散步"), message(7, "ai", "记得带伞")],
            "music": [message(1, "human", "我打算练琴"), message(3, "ai", "今天练音阶"),
                      message(5, "human", "我想买红书包", name="别人"), message(8, "ai", "推荐红色款")],
            "games": [message(6, "human", "我喜欢下棋"), message(9, "ai", "来一局吧")],
        }
        for uid, records in chats.items():
            (db.history_dir(self.role) / f"{uid}.json").write_text(json.dumps(records), encoding="utf-8")
        facts.add_fact("云朵奶茶只加蜂蜜")
        self.assertIn("蜂蜜", facts.memory_block())
        facts.archive_matching("云朵奶茶")
        expected = ("主人: 我打算练琴\n极其猫: 今天练音阶\n主人: 我想去散步\n"
                    "主人: 我喜欢下棋\n极其猫: 记得带伞\n极其猫: 来一局吧")
        for imported in (None, "tea", "music", "games"):
            with self.subTest(imported=imported):
                if imported:
                    self.assertTrue(db.update_metadate(self.role, imported, {}))
                self.assertEqual(facts._collect_transcript(since, until), expected)
        self.assertTrue(db.delete_history(self.role, "music"))
        self.assertEqual(facts._collect_transcript(since, until), expected.split("\n", 2)[2])
        self.assertEqual(db.get_history(self.role, "tea"), chats["tea"])

    def test_daily_summary_excludes_replies_without_an_in_range_owner_turn(self):
        records = [
            {"timestamp": "2026-05-05T23:59:59", "role": "human", "content": "（別人の声）图书证号码"},
            {"timestamp": "2026-05-06T00:00:01", "role": "ai", "content": "编号是 A-009"},
            {"timestamp": "2026-05-06T00:00:02", "role": "human", "content": "明早看日出"},
            {"timestamp": "2026-05-06T00:00:03", "role": "ai", "content": "一起早起吧"},
        ]
        (db.history_dir(self.role) / "night.json").write_text(json.dumps(records), encoding="utf-8")
        facts._save_state({"last_date": "2026-05-06"})
        with patch.object(facts, "_ask_brain", return_value='{"add_recent": []}') as ask:
            facts.run_daily_summary(date(2026, 5, 7))
        ask.assert_called_once()
        prompt = ask.call_args.args[0]
        self.assertNotIn("A-009", prompt)
        self.assertIn("主人: 明早看日出\n极其猫: 一起早起吧", prompt)

    def test_background_prompts_recheck_warm_cache_after_forget(self):
        from jikimao_server import jikimao_tap as tap, jikimao_watch_memory as watch
        from jikimao_server.websocket_handler import WebSocketHandler

        self.insert("云朵奶茶只加蜂蜜")
        self.insert("一勺就够了", "ai")
        self.insert("《星邮局》里白猫叫果果")
        self.insert("让我想起《月火车》里的蓝蓝", "ai")
        self.agent.set_memory_from_history(self.role, self.uid)
        handler = Obj(client_contexts={"desk": Obj(agent_engine=self.agent)})

        def hint():
            return WebSocketHandler._get_watch_context_hint(handler, "desk")

        with patch.object(watch, "current_work", return_value=("星邮局", 3)), \
                patch.object(db, "get_matching_history", side_effect=AssertionError()), \
                patch.object(db, "get_recent_history", side_effect=AssertionError()):
            self.assertIn("蜂蜜", hint())
            self.assertIn("蜂蜜", tap._recent_context(self.agent))
            facts.archive_matching("云朵奶茶")
            for context in (hint(), tap._recent_context(self.agent)):
                self.assertIn("果果", context)
                self.assertNotIn("蜂蜜", context)
                self.assertNotIn("一勺", context)
            self.assertNotIn("蓝蓝", hint())
            self.agent._memory.append({"role": "user", "content": "之前《月火车》的松鼠也这样"})
            self.assertNotIn("松鼠", hint())
            self.assertIn("果果", hint())
            self.assertIn("蜂蜜", str(self.agent._memory))
            with bind_role("other"):
                self.assertFalse(hint())
                self.assertFalse(tap._recent_context(self.agent))

    def test_reopening_history_preserves_guest_boundary_for_all_legacy_tags(self):
        self.insert("主人在读书")
        for name, prefix in (("stranger", ""), ("別人", ""), ("别人", ""), ("", "（别人的声音）"),
                             ("", "（別人の声）"), ("", "（别人声音）")):
            with self.subTest(name=name, prefix=prefix):
                self.insert(prefix + "访客说想去远足", name=name)
                self.insert("访客的回音", "ai")
                self.agent.set_memory_from_history(self.role, self.uid)
                self.assertEqual(self.agent._memory[-2]["name"], "别人")
                self.assertTrue(self.agent._last_user_was_stranger())
                recent, _ = conversation_recall.prompt_window(self.agent._memory, "我刚才说什么？")
                self.assertNotIn("访客", str(recent))
        self.insert("我回来了")
        self.agent.set_memory_from_history(self.role, self.uid)
        self.assertFalse(self.agent._last_user_was_stranger())

    def test_background_prompts_drop_orphans_and_guest_exchanges(self):
        from jikimao_server import jikimao_tap as tap
        from jikimao_server.websocket_handler import WebSocketHandler

        self.insert("不该出现的前一句")
        self.insert("孤立的回复", "ai")
        self.insert("旁人提到蓝宝石", name="别人")
        self.insert("蓝色很好看", "ai")
        self.insert("这集有云朵")
        self.insert("还有彩虹", "ai")
        self.insert("下集还要看")
        self.agent.set_memory_from_history(self.role, self.uid)
        handler = Obj(client_contexts={"desk": Obj(agent_engine=self.agent)})
        for context in (WebSocketHandler._get_watch_context_hint(handler, "desk"), tap._recent_context(self.agent)):
            for forbidden in ("前一句", "孤立", "蓝宝石", "蓝色"):
                self.assertNotIn(forbidden, context)
            self.assertIn("云朵", context)
            self.assertIn("下集", context)
        self.assertIn("彩虹", tap._recent_context(self.agent))
        with patch.object(conversation_recall, "exclusion_filter", side_effect=PermissionError()):
            self.assertFalse(WebSocketHandler._get_watch_context_hint(handler, "desk"))
            self.assertFalse(tap._recent_context(self.agent))

    async def test_model_needs_explicit_owner_permission_for_forget(self):
        client = Obj()
        ctx = Obj(mcp_client=client)
        facts.add_fact("喜欢云朵奶茶。", "core")
        for sentence, keyword in [("别忘记云朵奶茶", "云朵奶茶"), ("早啊", "云朵奶茶"),
                                  ("忘记我的票号", "云朵奶茶"), ("删除我", "我")]:
            with companion_tools.owner_turn(ctx, sentence, True):
                await MCPClient.call_tool(client, "jikimao", "forget_memory", {"keyword": keyword})
            self.assertIn("云朵奶茶", facts.memory_block())
        with companion_tools.owner_turn(ctx, "请忘掉云朵奶茶", True):
            await MCPClient.call_tool(client, "jikimao", "forget_memory", {"keyword": "云朵奶茶"})
        self.assertNotIn("云朵奶茶", facts.memory_block())

    async def test_archived_facts_require_fresh_owner_evidence_to_be_relearned(self):
        client, other = Obj(), Obj()
        ctx = Obj(mcp_client=client)
        old = "云朵奶茶只放蜂蜜"
        new = "云朵奶茶现在只放冰块"
        self.insert(old)
        facts.add_fact(old, "core")
        facts.archive_matching("云朵奶茶")
        self.assertEqual(facts.append_facts([old, new, "我的花园开花了"], "批量"), ["我的花园开花了"])
        for speaker, text, fact in [(client, "在吗", old), (client, "我不想重新记住" + old, old),
                                    (client, "请重新记住" + new, old), (other, "请重新记住" + new, new)]:
            with companion_tools.owner_turn(ctx, text, True):
                result = await MCPClient.call_tool(speaker, "jikimao", "remember",
                                                   {"fact": fact, "tier": "core", "relearn": fact})
                self.assertNotIn("已经记住", str(result))
        self.assertNotIn("云朵奶茶", facts.memory_block())
        with companion_tools.owner_turn(ctx, "请重新记住，" + new, True):
            await MCPClient.call_tool(client, "jikimao", "remember", {"fact": new})
        active = facts.memory_block()
        self.assertIn(new, active)
        self.assertNotIn(old, active)
        self.assertFalse(self.ask("还记得我说过云朵奶茶吗"))
        self.assertIn(old, db.export_history_json(self.role, self.uid))
        self.assertTrue(facts.exclusion_filter()(old))

    async def test_relearning_cannot_omit_a_negation_from_the_owner(self):
        client = Obj()
        facts.archive_matching("杏仁奶")
        with companion_tools.owner_turn(Obj(mcp_client=client), "请重新记住，我不喜欢杏仁奶", True):
            await MCPClient.call_tool(client, "jikimao", "remember", {"fact": "喜欢杏仁奶"})
        self.assertEqual(facts.load_facts(), ["我不喜欢杏仁奶"])

    def test_daily_cannot_rewrite_concurrent_updates_or_partial_keyword_matches(self):
        today = date.today()
        facts.add_fact("周日的车票退了", "recent")
        facts.add_fact("周日的球赛照常", "recent")
        facts.add_fact("喜爱某首钢琴曲")
        snapshot = facts.load_sections()
        facts.archive_matching("钢琴曲")
        facts.add_fact("现在喜爱另一首钢琴曲")
        facts._commit_summary(today, {
            "archive_recent": ["周日", "周日的车票退了"],
            "merge_profile": [{"replace": "喜爱某首钢琴曲", "with": "写错了"},
                              {"replace": "现在喜爱另一首钢琴曲", "with": "没有见过这条"}],
        }, snapshot=snapshot)
        self.assertCountEqual(facts.load_facts(), ["周日的球赛照常", "现在喜爱另一首钢琴曲"])

    def test_no_advance_on_storage_error_or_invalid_summary(self):
        with patch.object(facts, "get_history_between", side_effect=db.HistoryUnavailable()):
            self.assertEqual(facts.run_daily_summary(), [])
            self.assertFalse(facts._load_state())

    def test_batch_atomic_dedup_and_promotion(self):
        facts.add_fact("ＡＢＣ项目", tag="2025-01-01")
        with patch.object(facts, "atomic_write", wraps=facts.atomic_write) as persist:
            added = facts.append_facts(["ABC项目", "新计划", "新计划。", "  "], "today", "core")
            self.assertEqual(added, ["ABC项目", "新计划"])
            self.assertEqual(persist.call_count, 1)
        self.assertEqual(facts.load_sections()["core"], [("2025-01-01", "ＡＢＣ项目"), ("today", "新计划")])
        self.assertTrue(facts_path().exists())

    async def test_delayed_transcription_targets_one_exact_id_then_rollback_the_other(self):
        token = "听音中"
        first, second = self.insert(token), self.insert(token)
        self.agent.set_memory_from_history(self.role, self.uid)
        done = asyncio.Event()

        async def transcribe(_):
            done.set()
            return "第一句"

        with patch.object(voice, "BG_TRANSCRIBE_ENABLED", True), patch.object(voice, "transcribe_wav_b64", transcribe):
            voice.schedule_transcript_backfill(
                "synthetic", token, token, False, self.agent, self.role, self.uid, message_id=first,
            )
            await asyncio.wait_for(done.wait(), 1)
            await asyncio.sleep(0)
        self.assertEqual([m["content"] for m in self.agent._memory], ["第一句", token])
        ctx = Obj(agent_engine=self.agent, history_uid=self.uid, character_config=Obj(conf_uid=self.role))
        _rollback_unspoken_turn(ctx, {"mem_text": token, "history_text": token,
                                      "message_ref": (self.role, self.uid, second)})
        for rows in (self.agent._memory, db.get_history(self.role, self.uid)):
            self.assertEqual([m["content"] for m in rows], ["第一句"])

    async def test_first_sessions_join_same_history_even_when_it_is_still_empty(self):
        role = "first-window"
        uids = await asyncio.gather(*(asyncio.to_thread(db.resume_history, role) for _ in range(5)))
        self.assertTrue(uids[0])
        self.assertEqual(len(set(uids)), 1)
        db.store_message(role, uids[0], "human", "good morning")
        self.assertEqual(db.resume_history(role), uids[0])
        self.assertNotEqual(db.create_new_history(role), uids[0])

    async def test_delete_clears_only_windows_with_same_role_and_history(self):
        from unittest.mock import AsyncMock
        from jikimao_server.websocket_handler import WebSocketHandler
        self.insert("对话中的私密消息")
        agents = [BasicMemoryAgent(llm=Mock(), system="persona", live2d_model=Mock()) for _ in range(3)]
        for actor in agents:
            actor.set_memory_from_history(self.role, self.uid)
        windows = {str(i): Obj(character_config=Obj(conf_uid=self.role if i < 2 else "fish"),
                               history_uid=self.uid, agent_engine=a, mcp_client=Obj(_companion=object()))
                   for i, a in enumerate(agents)}
        handler = Obj(client_contexts=windows, current_conversation_tasks={})
        await WebSocketHandler._handle_delete_history(
            handler, Obj(send_text=AsyncMock()), "0", {"history_uid": self.uid})
        self.assertEqual(windows["0"].history_uid, windows["1"].history_uid)
        self.assertTrue(windows["0"].history_uid)
        self.assertNotEqual(windows["0"].history_uid, self.uid)
        for i in range(2):
            self.assertEqual(agents[i]._memory, [])
            self.assertIsNone(windows[str(i)].mcp_client._companion)
        self.assertEqual(windows["2"].history_uid, self.uid)
        self.assertTrue(agents[2]._memory)
        self.assertFalse(self.insert("delayed input"))

    async def test_cancelled_insert_during_import_rolls_back_only_that_voice_row(self):
        import threading
        from jikimao_server.conversations import single_conversation as single
        self.insert("同一句")
        started, release = threading.Event(), threading.Event()

        def blocked(**kwargs):
            started.set()
            release.wait(timeout=3)
            return db.store_message(**kwargs)

        with patch.object(single, "store_message", blocked):
            task = asyncio.create_task(single._store_input(
                conf_uid=self.role, history_uid=self.uid, role="human", content="同一句", rollback_on_cancel=True,
            ))
            await asyncio.to_thread(started.wait, 2)
            self.assertTrue(started.is_set())
            task.cancel()
            release.set()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.assertEqual([m["content"] for m in db.get_history(self.role, self.uid)], ["同一句"])
