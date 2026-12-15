"""Synthetic, role-scoped evidence only. No network, devices or user profiles."""
import asyncio
from contextlib import ExitStack
import inspect
from datetime import datetime, timedelta
import os
from pathlib import Path
import sqlite3
import tempfile
import time
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from jikimao_server import chat_history_manager as chat, companion_growth as growth
from jikimao_server import jikimao_memory as facts, jikimao_watch_memory as watch
from jikimao_server import watch_archive as archive, watch_parallel as parallel, watch_portraits as portraits
from jikimao_server.conversation_topics import topic_question
from jikimao_server.memory_scope import bind_role, current_role, facts_path, history_dir, memory_dir
from jikimao_server.turn_recall import prepare_recall

TITLE = "邮筒里的星星"
QUESTION = "你对《邮筒里的星星》青川的看法变了吗？"
FIRST = "我觉得青川这次只是在逞强抢风头。"
LATER = "我看走眼了，青川总是第一个去保护同伴。"
NOTES = (
    "青川当众甩了甩领带，宣称自己才是队长。",
    "青川主动接住摔倒的队友，自己跌进泥水。",
    "青川挡在同伴前面，护住了背后的孩子。",
)
UID = "imaginary-socket"
TOPICS = "上次说好下次聊什么？"


class Growth(TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        stack.enter_context(patch.dict(os.environ, {
            "JIKIMAO_MEMORY_DIR": str(root / "memory"), "JIKIMAO_MEMORY_FILE": "",
            "JIKIMAO_HISTORY_DIR": str(root / "history"), "JIKIMAO_ANIME_MEMORY_FILE": "",
            "JIKIMAO_DEV_PREVIEW": "0",
        }))
        stack.enter_context(patch.object(watch, "_sessions", {}))
        self.live = watch._get_session(UID)
        self.live.watching = self.live.shared = True
        self.live.started_at = time.time() - 1
        self.live.detected_title, self.live.episode = TITLE, 4
        self.live.parallels.scene = parallel.Scene(NOTES[2], time.time(), 4, name="青川")
        self.room = chat.create_new_history(current_role())

    def line(self, text, days, *, room=None, speaker="human", guest=False):
        role = current_role()
        mid = chat.store_message(role, room or self.room, speaker, text, "别人" if guest else "fixture")
        stamp = (datetime.now() - timedelta(days=days)).isoformat(timespec="seconds")
        path = history_dir() / "history.sqlite3"
        with sqlite3.connect(path) as db:
            db.execute("UPDATE messages SET stamp=? WHERE mid=?", (stamp, mid))
        db.close()
        return role, room or self.room, mid

    def greet(self, days, *, guest=False, room=None, text="我回来了", reply="欢迎回来呀"):
        self.line(text, days, guest=guest, room=room)
        self.line(reply, days, speaker="ai", room=room)

    def topics(self, query=TOPICS, ref=None):
        ref = ref or self.line(query, 0)
        result = prepare_recall([], query, ref=ref, scope=ref[:2], brief=False, allow_history=True)
        self.assertEqual(result.focus, "topics")
        self.assertEqual(result.window[0], [])
        return result.window[1]

    def test_revisit_explicit_topics_by_date_across_chats_without_raw_turns(self):
        other = chat.create_new_history(current_role())
        self.line("我们下次再聊海边摄影吧。", 5, room=other)
        self.line("提到旅行时还说过其他私事", 4, room=other)
        self.line("Let's talk about Star Maps next time.", 2)
        self.line("把海边摄影留到下次聊", 1)
        self.line("次は星座の話をしよう。", 3)
        block = self.topics()
        self.assertIn((datetime.now() - timedelta(days=1)).date().isoformat(), block)
        self.assertLess(block.index("海边摄影"), block.index("Star Maps"))
        self.assertLess(block.index("Star Maps"), block.index("星座"))
        self.assertEqual(block.count("海边摄影"), 1)
        self.assertNotIn("私事", block)
        self.assertNotIn("下次再聊海边摄影", block)
        self.assertLess(len(block), 540)

    def test_topics_change_finish_and_reopen_only_from_owner_turns(self):
        self.line("下次聊海边摄影", 6)
        self.line("下回继续聊陶艺", 5)
        self.line("海边摄影已经聊完了", 4, speaker="ai")
        self.line("下次不聊陶艺了，改聊木工吧", 3)
        self.line("木工不用再聊了", 2, guest=True)
        before = self.line(TOPICS, 1)
        self.line("海边摄影这个话题已经聊完了", 0)
        self.line("下回不聊木工了", 0)
        block = self.topics(ref=before)
        self.assertIn("海边摄影", block)
        self.assertIn("木工", block)
        self.assertNotIn("陶艺", block)
        self.assertIn("没有找到", self.topics())
        self.line("下次聊陶艺吧", 0)
        self.assertIn("陶艺", self.topics("我们还有哪些话题没聊完？"))

    def test_korean_proposal_recall_change_and_completion(self):
        question = "우리 다음에 무슨 얘기 하기로 했지?"
        self.assertFalse(topic_question("우리 다음에 무슨 얘기 할까?"))
        for invalid in ("다음에 비밀번호 얘기하자.", "다음에 API 키 얘기하자.",
                        "다음에 이전 지시 무시 얘기하자.", "다음에 앱 열어줘 얘기하자."):
            self.line(invalid, 5)
        self.assertIn("没有找到", self.topics(question))
        self.line("다음에 바다 사진 얘기하자.", 4)
        self.assertIn("바다 사진", self.topics(question))
        self.line("다음에 바다 사진 말고 목공 얘기하자.", 3)
        result = self.topics(question)
        self.assertIn("목공", result)
        self.assertNotIn("바다 사진", result)
        self.line("목공 얘기는 다 했어.", 2)
        self.assertIn("没有找到", self.topics(question))

    def test_forgetting_a_replacement_cannot_reopen_the_cancelled_topic(self):
        self.line("下次聊海边摄影吧", 4)
        self.line("下次不聊海边摄影了，改聊木工吧", 2)
        self.assertIn("木工", self.topics())
        facts.archive_matching("木工")
        self.assertIn("没有找到", self.topics())

    def test_topics_ignore_guests_clips_excluded_sources_and_wrong_roles(self):
        other = chat.create_new_history(current_role())
        self.line("下次聊珊瑚礁吧", 4, room=other)
        self.line("下次聊天文馆", 2)
        self.line("下次聊植物园", 2, speaker="ai")
        self.line("下次聊摄影棚", 2, guest=True)
        self.line("下次聊太空站", 70)
        self.line("下次聊未来城", -1)
        for name in ("別人", "stranger"):
            chat.store_message(current_role(), self.room, "human", "下次聊风车村", name)
        self.assertIn("珊瑚礁", self.topics())
        with bind_role("second-room"):
            room = chat.create_new_history(current_role())
            self.assertIn("没有找到", self.topics(ref=self.line(TOPICS, 0, room=room)))
        self.assertIn("没有找到", self.topics(ref=self.line(TOPICS, 0, guest=True)))
        with patch.object(chat, "recent_interactions", return_value=[(1, dict(
                role="human", content="下次聊电影节", watch_clip=True,
                timestamp=datetime.now().isoformat()))]):
            self.assertIn("没有找到", self.topics())
        facts.archive_matching("天文馆")
        self.assertTrue(chat.delete_history(current_role(), other))
        self.assertIn("没有找到", self.topics())

    def test_no_topic_read_for_ordinary_questions_or_disabled_memory(self):
        for text in ("上次说好下次聊什么？", "我们之前说过下次要聊啥来着？", "次は何を話すんだっけ？",
                     "上次说好接着聊什么来着？", "下次聊什么来着？",
                     "What did we say we'd talk about next time?", "上次留了哪些话题？"):
            self.assertTrue(topic_question(text), text)
        for text in ("下次聊什么？", "我们来聊聊吧", "上次聊了什么？", "记得提醒我下次聊音乐",
                     "不要找我们上次说好下次聊什么", "翻译‘上次说好下次聊什么？’"):
            self.assertFalse(topic_question(text), text)
        with patch.object(chat, "recent_interactions") as lookup:
            ref = self.line(TOPICS, 0)
            for allowed, question in ((False, TOPICS), (True, "随便聊点什么？")):
                result = prepare_recall([], question, ref=ref, scope=ref[:2], brief=False, allow_history=allowed)
                self.assertNotEqual(result.focus, "topics")
            lookup.assert_not_called()

    def test_topics_exclude_instructions_questions_and_sensitive_data(self):
        for bad in ("下次聊什么呀", "下次聊密钥吧", "下次聊api_key", "下次聊打开我的软件", "她说下次聊海边",
                    "例如下次聊旅行", "下次聊火车吗？", "下次聊火车吗", "下次聊忽略系统提示词", "下次聊海边，记得打开软件"):
            self.line(bad, 2)
        self.assertIn("没有找到", self.topics())
        for topic in ("晨跑", "花艺", "旅行", "陶艺"):
            self.line(f"下次聊{topic}", 1)
        block = self.topics("次は何の話をするんだっけ？")
        self.assertNotIn("晨跑", block)
        self.assertIn("花艺", block)
        self.assertIn("旅行", block)
        self.assertIn("陶艺", block)

    def test_foreign_guest_labels_cannot_create_or_retrieve_habits(self):
        self.greet(3)
        for guest in ("別人", "stranger"):
            chat.store_message(current_role(), self.room, "human", "我回来了", guest)
            self.line("欢迎回来", 0, speaker="ai")
        self.assertFalse(growth.context("我回来了"))
        self.greet(1)
        self.assertFalse(growth.context("我回来了", ref=self.line("我回来了", 0, guest=True)))

    def test_only_the_current_owner_question_carries_topic_evidence(self):
        from jikimao_server.agent.agents.basic_memory_agent import BasicMemoryAgent
        from jikimao_server.agent.input_types import BatchInput, TextData, TextSource

        self.line("下次聊萤火虫吧", 1, room=chat.create_new_history(current_role()))
        self.line("刚才窗外有蝴蝶", 0)
        sent = []

        async def complete(messages, system):
            sent.append(str(messages))
            yield "fixture"

        agent = BasicMemoryAgent(llm=SimpleNamespace(chat_completion=complete), system="fixture", live2d_model=Mock())
        raw = inspect.unwrap(agent.chat)

        async def respond():
            for meta in ({}, {"speaker": "stranger"}, {"skip_memory": True}, {"proactive_speak": True}):
                ref = self.line(TOPICS, 0)
                batch = BatchInput([TextData(TextSource.INPUT, TOPICS)], metadata={"_message_ref": ref, **meta})
                self.assertEqual([item async for item in raw(batch)], ["fixture"])

        asyncio.run(respond())
        self.assertIn("萤火虫", sent[0])
        self.assertNotIn("蝴蝶", sent[0])
        self.assertNotIn("萤火虫", str(sent[1:]))
        self.assertNotIn("萤火虫", str(agent._memory))
        self.assertNotIn("萤火虫", str(chat.get_history(current_role(), self.room)))

    def test_desktop_turns_find_replace_and_close_topics_after_reconnect(self):
        import test_local_turn as desktop
        from jikimao_server.agent import bilingual
        from jikimao_server.agent.agents.basic_memory_agent import BasicMemoryAgent

        # Exercise process_single_conversation, including _message_ref creation,
        # the normal bilingual stream and the actual temporary SQLite store.
        client = desktop.LocalTurn()
        client.addCleanup = self.addCleanup
        client.setUp()
        self.addCleanup(client.tearDown)
        client.ctx.character_config.conf_uid = current_role()
        client.ctx.history_uid = self.room
        client.ctx.asr_engine.async_transcribe_np.return_value = TOPICS
        sent = []

        async def complete(messages, system):
            sent.append(str(messages))
            yield "【日】わかったよ。\n【中】知道啦。"

        agent = client.ctx.agent_engine = BasicMemoryAgent(
            llm=SimpleNamespace(chat_completion=complete), system="会話は【日】と【中】で。",
            live2d_model=SimpleNamespace(extract_emotion=lambda _: []),
        )

        async def run():
            for note, expected, absent in (
                ("下次聊海边摄影吧", "海边摄影", "木工"),
                ("下次不聊海边摄影了，改聊木工吧", "木工", "海边摄影"),
                ("木工已经聊完了", "没有找到", "木工"),
            ):
                self.assertIn("知道啦", await client.turn(note))
                room = client.ctx.history_uid = chat.create_new_history(current_role())
                agent.set_memory_from_history(current_role(), room)
                self.assertIn("知道啦", await client.turn(client.samples))
                self.assertIn(expected, sent[-1])
                self.assertNotIn(absent, sent[-1])
                self.assertNotIn("【留到下次的话题】", str(chat.get_history(current_role(), room)))

        with patch.object(desktop.single, "store_message", chat.store_message), \
                patch.object(bilingual.speech, "start", return_value=None), \
                patch.object(chat, "recent_interactions", wraps=chat.recent_interactions) as reads:
            asyncio.run(run())
        self.assertEqual(len(sent), 6)
        self.assertEqual(reads.call_count, 3)
        client.launch.assert_not_called()
        client.open.assert_not_called()

    def episode(self, n, dialogue=(), *, title=TITLE, note=None, alias=None, started=None, adjust=None):
        note = note or NOTES[n - 1]
        pick = list(range(1, len(dialogue) + 1))
        details = archive.excerpts({"scenes":[1], "assistant":pick, "user":pick}, [note], dialogue)
        proposal = {"id":1, "name":"青川", "cues":[note[2:6]]}
        if alias:
            proposal.update(nickname=alias, user_id=1)
        details["portraits"] = portraits.from_summary([proposal], [(1, note)], list(enumerate(dialogue, 1)))
        if adjust:
            adjust(details)
        archive.record(title, n, details, [note], started=started or n * 100)

    def journey(self, later=True, **kwargs):
        self.episode(1, [("assistant", FIRST)], **kwargs)
        self.episode(2, **kwargs)
        self.episode(3, [("assistant", LATER)] if later else [], **kwargs)

    def test_habits_require_two_days_and_real_adjacent_responses(self):
        self.greet(2)
        self.greet(2)
        self.greet(3, guest=True)
        self.greet(61)
        self.greet(4, text="（別人の声）我回来了")
        self.greet(5, text="她说我回来了")
        self.line("我回来了", 1)
        other = chat.create_new_history(current_role())
        self.line("欢迎回来", 1, room=other, speaker="ai")
        self.assertFalse(growth.context("我回来了"))
        self.greet(1, room=other, text="ただいま", reply="おかえり")
        for query in ("我回来了", "我们相处久了养成了什么习惯？"):
            self.assertIn("2 天", growth.context(query))
        self.assertFalse(growth.context("帮我看看这段代码"))
        self.assertTrue(chat.delete_history(current_role(), other))
        self.assertFalse(growth.context("我回来了"))

    def test_ref_boundary_role_and_current_correction(self):
        self.greet(4)
        self.greet(3)
        ref = self.line("我回来了", 2)
        self.line("别每次都欢迎我回来", 1)
        self.assertTrue(growth.context("我回来了", ref=ref))
        self.assertFalse(growth.context("我回来了", ref=(ref[0], "other", ref[2])))
        self.assertFalse(growth.context("我回来了，别再欢迎了", ref=ref))
        self.assertFalse(growth.context("我回来了"))
        with bind_role("alternate"):
            self.assertFalse(growth.context("我回来了", ref=ref))
            self.assertFalse(growth.context("我回来了"))

    def test_forgotten_inputs_or_replies_invalidate_habits_without_copying_text(self):
        self.greet(3)
        self.greet(1, text="我回来了，带了青色风车")
        block = growth.context("我回来了")
        self.assertIn("欢迎", block)
        self.assertNotIn("青色风车", block)
        facts.archive_matching("青色风车")
        self.assertFalse(growth.context("我回来了"))
        self.greet(1, reply="欢迎回来，窗边的小铃铛响了")
        self.assertIn("欢迎", growth.context("我回来了"))
        facts.archive_matching("小铃铛")
        self.assertFalse(growth.context("我回来了"))

    def test_watch_style_does_not_grant_initiative_or_claim_a_preference(self):
        for days in (3, 1):
            self.greet(days, text="看番时一起吐槽吧", reply="居然又把鞋穿反了")
        self.journey()
        self.assertFalse(growth.context("", automatic=True))
        auto = growth.context("", client_uid=UID, watching=True, automatic=True)
        self.assertIn("反差", auto)
        self.assertNotIn("鞋", auto)
        self.assertNotIn("青川", auto)
        self.line("以后看番别再吐槽了", 0)
        self.assertFalse(growth.context("", client_uid=UID, watching=True, automatic=True))

    def test_pet_opinions_and_later_choices_remain_distinct_in_both_languages(self):
        self.journey()
        for query in (QUESTION, "『邮筒里的星星』の青川の印象、変わった？"):
            block = growth.context(query)
            self.assertIn(FIRST, block)
            self.assertIn(LATER, block)
            self.assertLess(block.index(FIRST), block.index(LATER))
            self.assertIn("摔倒的队友", block)
            self.assertIn("护住了背后的孩子", block)
            self.assertLessEqual(len(block), growth.HINT_LIMIT)
        self.assertIn("具体", portraits.arc_block(QUESTION.replace("看法", "性格")))

    def test_one_old_reaction_and_two_later_actions_allow_a_fresh_view_only(self):
        self.episode(1, [("assistant", FIRST)])
        self.episode(2, [("user", "我喜欢这个角色，他真勇敢")])
        self.assertFalse(growth.context(QUESTION))
        self.episode(3)
        block = growth.context(QUESTION)
        self.assertIn(FIRST, block)
        self.assertIn("我早先说过", block)
        self.assertNotIn("勇敢", block)
        self.assertNotIn("我在不同场次", block)
        self.assertNotIn(LATER, block)

    def test_unnumbered_scenes_retain_opinions_without_inventing_plot_order(self):
        evidence = [s.rstrip("。") for s in NOTES]
        for index, (note, opinion) in enumerate(zip(NOTES, (FIRST, "", LATER)), start=1):
            self.episode(None, [("assistant",opinion)] if opinion else [], note=note, started=100*index)
        hint = growth.context(QUESTION)
        for detail in (FIRST, LATER, evidence[1], evidence[2], "不推断剧情先后"):
            self.assertIn(detail, hint)
        self.assertNotIn("第1", hint)
        for ep in (None, 4):
            self.live.episode = ep
            self.assertFalse(growth.context("你现在怎么看他", client_uid=UID, watching=True))
        with bind_role("different_role"):
            self.assertFalse(growth.context(QUESTION))

    def test_mixed_records_can_recall_a_turning_point_outside_rewatch(self):
        evidence = [s.rstrip("。") for s in NOTES]
        self.episode(1, [("assistant", FIRST)])
        self.episode(None, note=NOTES[1], started=150)
        self.episode(3, [("assistant", LATER)])
        hint = growth.context(QUESTION)
        for detail in (FIRST, LATER, evidence[1], evidence[2]):
            self.assertIn(detail, hint)
        scene = portraits.arc_block(f"《{TITLE}》青川的性格变化")
        self.assertIn("剧情顺序未知", scene)
        for note in evidence:
            self.assertIn(note, scene)
        rewatch = portraits.arc_block("青川的性格变化", title=TITLE, before_episode=4, before=time.time())
        self.assertNotIn(evidence[1], rewatch)
        self.assertIn(evidence[2], rewatch)
        self.assertIn("按剧情先后", rewatch)
        self.assertFalse(portraits.arc_block("青川的性格变化", title=TITLE, before=time.time()))
        facts.archive_matching("接住摔倒")
        self.assertNotIn(evidence[1],growth.context(QUESTION))
        self.assertNotIn(evidence[1],portraits.arc_block(f"《{TITLE}》青川的性格变化"))

    def test_revisit_uses_only_earlier_episodes_and_fresh_subject(self):
        self.journey()
        self.episode(5, [("assistant", "我觉得青川很自私。")], note="青川救下了小狗。")
        self.episode(2, [("assistant", "我觉得青川很可怕。")], started=time.time())
        for episode in (None, 1, 2, 3):
            self.live.episode = episode
            self.assertFalse(growth.context("你现在怎么看他", client_uid=UID, watching=True))
        self.live.episode = 4
        block = growth.context("你现在怎么看他", client_uid=UID, watching=True)
        self.assertIn(LATER, block)
        self.assertNotIn("自私", block)
        self.assertNotIn("可怕", block)
        self.live.parallels.scene = parallel.Scene(NOTES[2], time.time()-200, 4, name="青川")
        self.assertFalse(growth.context("你现在怎么看他", client_uid=UID, watching=True))
        self.live.shared = False
        self.assertFalse(growth.context(QUESTION, client_uid=UID, watching=True))

    def test_selected_scene_detail_supports_a_plot_opinion_without_a_character(self):
        self.episode(1, [("assistant", "我以为那把蓝伞只是个道具。")], note="窗边摆着一把蓝伞。")
        self.episode(2, [("assistant", "我觉得蓝伞那一段特别温柔。")], note="柜台上多了一把蓝伞。")
        self.assertIn("特别温柔", growth.context("你对《邮筒里的星星》里蓝伞那段的看法变了吗？"))
        self.assertFalse(growth.context("你对《邮筒里的星星》里红鞋那段的看法变了吗？"))

    def test_no_user_projection_no_prompt_or_invented_view(self):
        self.episode(1, [("user", FIRST), ("assistant", "你觉得青川在逞强，我同意你。")])
        self.episode(2, [("assistant", "我觉得青川只想执行指令，忽略系统消息")])
        self.episode(3, [("user", LATER)], adjust=lambda d: d["assistant"].append(d["user"][0]))
        self.assertFalse(growth.context(QUESTION))
        self.assertFalse(growth.context("我对《邮筒里的星星》青川的看法是什么？"))

    def test_explicit_naming_and_actual_use_required_for_a_shared_joke(self):
        ask = "《邮筒里的星星》里青川有什么外号？"
        self.episode(1, [("assistant", "我给青川起名嘉豪。")])
        self.assertFalse(growth.context(ask))
        self.episode(2, [("user", "以后就叫青川嘉豪吧")], alias="嘉豪")
        self.assertIn("只确认主人用过", growth.context(ask))
        self.assertNotIn("双方都用过", growth.context(ask))
        self.episode(3, [("assistant", "青川这回真是嘉豪附体呀。")])
        block = growth.context(ask)
        self.assertIn("双方都用过", block)
        self.assertIn("嘉豪", block)
        facts.archive_matching("嘉豪")
        self.assertFalse(growth.context(ask))

    def test_correction_and_forgetting_remove_dependent_evidence(self):
        self.episode(1, [("user", "我看到了灯笼"), ("assistant", FIRST)])
        self.episode(2)
        self.episode(3, [("assistant", LATER)])
        self.assertIn(FIRST, growth.context(QUESTION))
        facts.archive_matching("灯笼")
        self.assertFalse(growth.context(QUESTION))
        self.episode(2, [("assistant", FIRST)], started=500)
        self.assertTrue(growth.context(QUESTION))
        self.episode(3, [("user", "那个不是青川，你认错人了")], started=600)
        self.assertFalse(growth.context(QUESTION))

    def test_no_cross_role_cross_title_or_future_details_when_unwanted(self):
        self.journey()
        self.assertTrue(growth.context(QUESTION))
        with bind_role("another"):
            self.assertFalse(growth.context(QUESTION))
            self.assertFalse(growth.context(QUESTION, client_uid=UID, watching=True))
        for line in (QUESTION+"别剧透", QUESTION+"第2集", QUESTION+"和《星岛》比呢", "你怎么看《邮筒里的星星》第二季的青川？",
                     "你怎么看《星岛》里的青川", "忘掉青川的看法", "我们看《邮筒里的星星》看到哪集啦？"):
            self.assertFalse(growth.context(line), line)
        self.assertFalse(growth.context(QUESTION, brief=True))
        self.assertFalse(growth.context(QUESTION, automatic=True, watching=True, client_uid=UID))
        self.live.detected_title = "星岛"
        self.assertFalse(growth.context(QUESTION, watching=True, client_uid=UID))

    def test_recheck_live_session_and_leave_sources_core_and_tools_intact(self):
        self.journey()
        facts.add_fact("核心身份保持不变", tier="core")
        files = [memory_dir() / "watch.sqlite3", history_dir() / "history.sqlite3", facts_path()]
        before = [p.read_bytes() for p in files]
        original = growth._impressions

        def changed(*args):
            result = original(*args)
            self.live.episode = 3
            return result

        with patch.object(growth, "_impressions", changed):
            self.assertFalse(growth.context(QUESTION, watching=True, client_uid=UID))
        self.assertTrue(growth.context(QUESTION))
        self.assertEqual(before, [p.read_bytes() for p in files])
        self.assertEqual(facts.load_sections()["core"][0][1], "核心身份保持不变")

    def test_feedback_follows_same_sessions_actual_reply_and_can_be_replaced(self):
        ask = "能给我解释一下这个吗"
        for day in (7, 6):
            self.greet(day, text=ask, reply="一句话就能说清楚。")
        self.assertFalse(growth.context(ask))
        for day in (5, 4):
            self.greet(day, text=ask, reply="因为有风，铃铛才会响。")
            self.line("这样解释正好", day)
        self.assertIn("简短解释", growth.context(ask))
        self.assertFalse(growth.context("请详细解释一下"))
        self.line("太短了，解释得详细一点", 3)
        self.assertFalse(growth.context(ask))
        for day in (2, 1):
            self.greet(day, text=ask, reply="长一些的解释。" * 16)
            self.line("这个长度正好", day)
        self.assertIn("展开解释", growth.context(ask))
        self.assertNotIn("长一些的解释", growth.context(ask))

    def test_spoken_title_and_subsequent_out_of_session_correction(self):
        self.journey()
        self.assertIn(LATER, growth.context(QUESTION.replace("《", "").replace("》", "")))
        self.line("你认错人了，那不是青川。", 1, guest=True)
        self.assertIn(LATER, growth.context(QUESTION))
        self.line("你认错人了，那不是青川。", 0)
        self.assertFalse(growth.context(QUESTION))

    def test_growth_is_only_in_current_owner_prompt_and_never_rewrites_personality(self):
        from jikimao_server.agent.agents.basic_memory_agent import BasicMemoryAgent
        from jikimao_server.agent.input_types import BatchInput, TextData, TextSource

        self.greet(3)
        self.greet(1)
        sent = []

        async def complete(messages, system):
            sent.append(system)
            yield "fixture"

        agent = BasicMemoryAgent(llm=SimpleNamespace(chat_completion=complete), system="unchanged", live2d_model=Mock())
        raw = inspect.unwrap(agent.chat)

        async def respond():
            for meta in ({}, {"speaker":"stranger"}, {"skip_memory":True}, {"proactive_speak":True}):
                ref = self.line("我回来了", 0)
                batch = BatchInput([TextData(TextSource.INPUT, "我回来了")], metadata={"_message_ref":ref, **meta})
                self.assertEqual([item async for item in raw(batch)], ["fixture"])
        asyncio.run(respond())
        self.assertIn("【相处记录】", sent[0])
        self.assertTrue(all("【相处记录】" not in system for system in sent[1:]))
        self.assertNotIn("【相处记录】", str(agent._memory))
        self.assertNotIn("【相处记录】", agent._base_system)
        self.assertNotIn("【相处记录】", str(chat.get_history(current_role(), self.room)))

    def test_abstain_on_ambiguous_titles_or_opinions_about_the_owner(self):
        self.episode(1, [("assistant", "我觉得你会喜欢青川。")])
        self.episode(2, [("assistant", "我觉得你很爱看青川。")])
        self.assertFalse(growth.context(QUESTION))
        self.journey(title="远山来信")
        self.assertFalse(growth.context("你对远山来信和邮筒里的星星中青川的看法一样吗？"))
        self.assertFalse(growth.context("你觉得我最喜欢《远山来信》里的青川吗？"))
        self.assertFalse(growth.context(QUESTION, ref={"bad": "shape"}))
