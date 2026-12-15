"""Read-only synthetic episode, temporal and speaker evidence regression."""
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from jikimao_server import jikimao_anime_memory as anime, jikimao_memory as facts
from jikimao_server import jikimao_watch_memory as watch, watch_archive as archive
from jikimao_server import watch_recall as recall
from jikimao_server.memory_scope import bind_role, memory_dir


class WatchRecallTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        base = stack.enter_context(tempfile.TemporaryDirectory())
        stack.enter_context(patch.dict(os.environ, {
            "JIKIMAO_MEMORY_DIR": base, "JIKIMAO_MEMORY_FILE": "", "JIKIMAO_ANIME_MEMORY_FILE": "",
            "JIKIMAO_HISTORY_DIR": str(Path(base) / "history"),
        }))
        stack.enter_context(bind_role("reader"))
        stack.enter_context(patch.object(watch, "_sessions", {}))
        stack.enter_context(patch.object(watch, "AUTO_CAST", False))
        stack.enter_context(patch.object(anime, "backend_api", side_effect=AssertionError("offline")))
        stack.enter_context(patch.object(watch, "_get_foreground_window_title", side_effect=AssertionError("offline")))
        self.now = datetime(2026, 12, 14, 14, tzinfo=timezone(timedelta(hours=9)))
        self.start = self.now.replace(day=12, hour=22).timestamp()

    def put(self, episode=1, scene="秋野登上舞台，从队友手里抢过话筒", *,
            lines=(("user", "秋野在抢风头吧"), ("assistant", "我觉得秋野是在逞强")),
            title="灯塔", stamp=None, run="", bets=(), fragment=False):
        stamp = self.start if stamp is None else stamp
        notes = [scene]
        idx = list(range(1, 1+len(lines)))
        chosen = archive.excerpts({"scenes": [1], "user": idx, "assistant": idx, "bets": list(bets)}, notes, lines)
        archive.record(title, episode, chosen, ["不要加载的完整笔记"], watch_id=run, started=stamp,
                       ended=stamp+600, note_times=[stamp+15], dialogue_times=[stamp+30*n for n in idx],
                       short=fragment)

    def ask(self, query, client_uid=""):
        return recall.recall_block(query, client_uid, now=self.now)

    def route(self, query):
        return recall.is_watch_recall(query, now=self.now)

    def test_chinese_and_japanese_natural_progress_queries_are_plot_free(self):
        self.put()
        queries = (
            "上星期一起看了什么来着？", "前天晚上咱俩看的是哪部番？",
            "上次咱们看了什么", "上次看的是什么电影", "上一次我们看了个啥片？", "上次看的番叫什么名字",
            "上周还看过哪些番", "上次看到第几集了？", "《灯塔》上次看到了哪一集", "我们以前一起看过灯塔吗",
            "先週って何のアニメ観たっけ？", "一昨日の夜は何を一緒に観てた？", "前回観たアニメの名前は？",
            "前 回、何 を 見 た っ け？", "この前見たアニメは何だったっけ", "前回何話まで見た？",
            "前回のアニメ、ネタバレなしでどこまで見てたっけ", "上次的剧情，别剧透，只说片名",
        )
        for query in queries:
            with self.subTest(query=query):
                self.assertTrue(self.route(query))
                block = self.ask(query)
                self.assertIn("《灯塔》第1集", block)
                for private in ("抢过话筒", "抢风头", "逞强", "完整笔记", "观看共"):
                    self.assertNotIn(private, block)

    def test_videos_are_not_treated_as_a_title_or_required_keyword(self):
        self.put(title="远行", scene="列车沿着海岸进入隧道",
                 lines=(("user", "想去这里坐一回"), ("assistant", "窗外有海鸥")))
        for q in ("最近一个月我们一起看过哪些视频？", "上周我们看过哪些视频？", "先週一緒に見た動画の名前は？"):
            with self.subTest(q=q):
                self.assertIn("《远行》", self.ask(q))
                self.assertNotIn("隧道", self.ask(q))
        for q in ("上周看视频时我说了什么？", "上次一起看视频时我说了什么？", "前天看视频时我提过什么"):
            with self.subTest(q=q):
                self.assertTrue(self.route(q))
                self.assertIn("想去这里坐一回", self.ask(q))
                self.assertNotIn("窗外有海鸥", self.ask(q))
        self.assertIn("列车沿着海岸", self.ask("前天看的视频里哪一幕最精彩？"))
        for q in ("上周的视频会议我说了什么", "昨天视频通话时我说了什么", "上周剪视频时我说了什么"):
            self.assertFalse(self.route(q))

    def test_not_every_time_phrase_or_conversation_is_a_watch_question(self):
        self.put()
        for query in (
            "上周咱们聊了什么", "上次聊过我的同事什么", "翻聊天记录找一下上次看番时说过什么",
            "上次看番时你说的原话", "复述上次一起看番时我的话", "我上周看了哪些照片",
            "下周一起看什么番好", "推荐上次看的动画的续作", "上周看了什么天气预报",
            "昨天翻译一下‘上次看过什么番’", "帮我看看屏幕", "打开共享一起看番", "别再回忆上次看的番",
            "上次看过那篇文章吗", "上次没有看见什么", "最近天气变化如何", "昨天发生了什么",
            "前回のチャット履歴で秋野について何を話した", "来週何の映画観たい？", "今天就看到这里",
        ):
            with self.subTest(query=query):
                self.assertFalse(self.route(query))
        self.assertFalse(self.route(""))
        self.assertFalse(self.route("上次看了什么"*100))

    def test_live_comparisons_never_steal_the_current_viewing_thread(self):
        self.put(title="秋野同學的夏天")
        for query in ("有没有点像我们看过的秋野同学？", "这位像不像上次看的《秋野同学》里的主角？",
                      "有点像我们上次一起看的那部番", "跟上周看的秋野同学一模一样啊",
                      "刚才这段和我们上次一起看过的秋野同学有什么不同？",
                      "现在这段是不是在玩上次看番的梗？", "你是不是又在玩梗，我们上次看过的秋野同学？",
                      "前に一緒に見たアニメの秋野に似てない？", "さっきの子、前に観た映画の主人公みたい"):
            with self.subTest(query=query):
                self.assertFalse(self.route(query))
                self.assertEqual(self.ask(query), "")
        self.assertIn("抢过话筒", self.ask("一起看过的秋野同学有什么性格变化"))
        self.assertIn("秋野同學的夏天", self.ask("上次一起看过的秋野同学进度到哪了"))

    def test_ambiguous_names_must_be_grounded_then_obey_exact_speaker(self):
        self.assertFalse(self.route("上次聊过秋野什么"))
        self.put()
        for query in ("上次聊过秋野什么？", "上次咱俩聊到秋野都聊了些什么",
                      "前回秋野について何を話したっけ？", "前回、秋野についてどんな話をした？"):
            with self.subTest(query=query):
                self.assertTrue(self.route(query))
                got = self.ask(query)
                self.assertIn("主人#1", got)
                self.assertIn("抢风头", got)
                self.assertIn("你当时#2", got)
                self.assertIn("逞强", got)
                self.assertNotIn("话筒", got)
        for query in ("你上次是怎么评价秋野的", "上次你对秋野的看法是什么", "前回君は秋野についてどう思ってた？"):
            with self.subTest(query=query):
                self.assertTrue(self.route(query))
                self.assertIn("逞强", self.ask(query))
                self.assertNotIn("抢风头", self.ask(query))
        for query in ("我上次是怎么看秋野的", "前天晚上我对秋野的看法是什么", "前回僕は秋野について何を言ってた？"):
            with self.subTest(query=query):
                self.assertTrue(self.route(query))
                self.assertIn("抢风头", self.ask(query))
                self.assertNotIn("逞强", self.ask(query))
        self.put(2, "大海退潮后人们捡起贝壳", lines=(("user", "秋野昨天不在这里"),), stamp=self.start+1800)
        self.assertNotIn("不在这里", self.ask("上次聊过秋野什么"))

    def test_calendar_windows_and_unknown_titles_do_not_fall_back_to_something_else(self):
        self.put(title="旧城", stamp=self.start-14*86400)
        self.put(title="晨雾", stamp=self.start-11*3600)
        self.put(title="晚风", fragment=True)
        self.put(title="翌日", stamp=self.start+4*3600)
        self.put(title="未来", stamp=self.now.timestamp()+500)
        block = self.ask("前天晚上咱们看了什么？")
        self.assertIn("2026-12-12 18:00", block)
        self.assertIn("晚风", block)
        self.assertIn("本地片段", block)
        for hidden in ("晨雾", "翌日", "旧城", "未来"):
            self.assertNotIn(hidden, block)
        week = self.ask("上周看了哪些番")
        for seen in ("晨雾", "晚风", "翌日"):
            self.assertIn(seen, week)
        for hidden in ("旧城", "未来"):
            self.assertNotIn(hidden, week)
        self.assertIn("翌日", self.ask("一昨日の夜に何を見たっけ"))
        for q in ("前天上午我们看了《晚风》吗", "上次看《不存在的作品》看到哪了", "2026年2月30号看了什么",
                  "上周和前天分别看了什么", "上周看《晨雾》和《晚风》聊了什么", "上周看《晚风》第0集的剧情"):
            with self.subTest(q=q):
                result = self.ask(q)
                self.assertTrue(result)
                self.assertTrue("没有可核对" in result or "澄清" in result)
                self.assertNotIn("话筒", result)

    def test_same_run_continues_across_episodes_and_midnight_rewatch_counts_again(self):
        self.put(1, stamp=self.start-3600, run="a"*32)
        self.put(1, stamp=self.start, run="b"*32)
        self.put(2, stamp=self.start+7100, run="b"*32)
        last = self.ask("上次我们看了什么")
        self.assertIn("第2集", last)
        self.assertIn("第1集", last)
        self.assertNotIn("21:00", last)
        for query in ("我们这阵子看了几次？", "最近几天一共看了多少集", "最近一緒に何回アニメを見たか覚えてる？",
                      "最近、何回一緒にアニメを観た？"):
            with self.subTest(query=query):
                self.assertTrue(self.route(query))
                got = self.ask(query)
                self.assertIn("共2次", got)
                self.assertIn("涉及2天", got)
                self.assertIn("2个不同集号", got)
                self.assertNotIn("话筒", got)

    def test_character_change_and_my_earlier_view_are_different_evidence(self):
        self.put()
        self.put(2, "秋野跳上台前拦住冲向同伴的人",
                 lines=(("user", "秋野是为了挡住人群"), ("assistant", "我误会秋野了")),
                 stamp=self.start+2000)
        self.put(3, "秋野再次挡在同伴面前替他接下道具",
                 lines=(("assistant", "秋野一直在保护同伴"),), stamp=self.start+4000)
        for query in ("这阵子人物有哪些变化", "我们这阵子看了几次、人物有哪些变化", "秋野从最开始到现在有哪些变化",
                      "《灯塔》里的人物都有哪些变化", "《灯塔》の主人公はどう変わった？"):
            with self.subTest(query=query):
                self.assertTrue(self.route(query))
                block = self.ask(query)
                self.assertLess(block.index("抢过话筒"), block.index("接下道具"))
                self.assertNotIn("误会秋野", block)
        block = self.ask("你对秋野的看法变了吗")
        self.assertLess(block.index("逞强"), block.index("误会"))
        self.assertLess(block.index("误会"), block.index("保护同伴"))
        self.assertNotIn("为了挡住人群", block)
        self.put(1, "秋野在家做饭", title="食堂", stamp=self.start+6500)
        self.assertIn("同名", self.ask("上次聊过秋野什么"))
        self.assertNotIn("做饭", self.ask("《灯塔》里秋野有哪些变化"))

    def test_same_season_active_rewatch_and_several_days_later_resume(self):
        old = self.start-4*86400
        self.put(1, "一场新雪", title="灯塔 S02", stamp=old)
        self.put(2, "这一集的转折", title="灯塔 S02", stamp=old+900)
        self.put(3, "下一章的秘密", title="灯塔 S02", stamp=old+1600)
        self.put(1, "另一季", title="灯塔 S01", stamp=old+2400)
        self.put(1, "外传剧情", title="灯塔 外传", stamp=old+3300)
        self.put(None, "未知的集数", title="灯塔 S02", stamp=old+4600)
        got = recall.resume_block("灯塔第二季", 2, now=self.now)
        self.assertIn("6天前", got)
        self.assertIn("一场新雪", got)
        self.assertIn("你当时#2", got)
        self.assertNotIn("抢风头", got)
        self.assertEqual(recall.resume_block("灯塔第二季", 1, now=self.now), "")
        sess = watch._get_session("screen")
        sess.watching, sess.detected_title, sess.episode = True, "灯塔 S02", 2
        sess.started_at = self.now.timestamp()-20
        with patch.object(watch, "is_watching", return_value=True):
            block = self.ask("上次看《灯塔》第二季的剧情是什么", "screen")
        self.assertIn("一场新雪", block)
        for hidden in ("转折", "秘密", "另一季", "外传剧情", "未知的集数"):
            self.assertNotIn(hidden, block+got)

    def test_legacy_day_has_no_time_or_count_and_no_cross_role_or_forgotten_sources(self):
        memory_dir().mkdir(parents=True, exist_ok=True)
        (memory_dir() / "一起看过的番.md").write_text("- [2026-12-12] 《孤岛》第2集白鸟飞走了\n", encoding="utf-8")
        self.assertIn("白鸟", self.ask("前天《孤岛》的剧情是什么"))
        self.assertNotIn("白鸟", self.ask("前天晚上《孤岛》的剧情是什么"))
        self.assertIn("无法据此", self.ask("前天看了几次番"))
        self.put()
        with bind_role("stranger"):
            self.assertFalse(self.route("上次聊过秋野什么"))
            self.assertIn("没有可核对", self.ask("上次看了什么"))
            self.assertEqual(recall.resume_block("灯塔", 2, now=self.now), "")
        facts.run_memory_tool("forget_memory", {"keyword": "抢风头"})
        self.assertFalse(self.route("上次聊过秋野什么"))
        self.assertNotIn("逞强", self.ask("上次看《灯塔》你说了什么"))
        self.assertNotIn("逞强", recall.resume_block("灯塔", 2, now=self.now))
        facts.run_memory_tool("forget_memory", {"keyword": "灯塔"})
        self.assertNotIn("灯塔", self.ask("上次看了什么"))

    def test_time_phrases_fillers_highlights_and_conversation_are_kept_separate(self):
        self.put(episode=7, scene="秋野在海风里捡起白色风筝", title="纸灯城",
                 stamp=self.now.timestamp()-3600,
                 lines=(("user", "我以前也打过棒球"), ("assistant", "我很喜欢这阵风")))
        self.put(episode=4, scene="街角出现雪人", title="凌晨", stamp=self.start-24*86400)
        for query in ("最近一个月我们看过哪些番？", "我们上次一块看的那个番进展到哪里了？",
                      "最近几天看了什么？", "上次一起看的动画进度到哪儿了？"):
            with self.subTest(query=query):
                self.assertTrue(self.route(query))
                block = self.ask(query)
                self.assertIn("《纸灯城》第7集", block)
                self.assertNotIn("风筝", block)
                self.assertNotIn("观看共", block)
        self.assertIn("《凌晨》", self.ask("最近一个月我们看过哪些番？"))
        for query in ("上次看番的时候，我说了些什么？", "今天看番时我提过棒球吗？", "今天看番时我提起过棒球吗？"):
            with self.subTest(query=query):
                self.assertTrue(self.route(query))
                self.assertIn("打过棒球", self.ask(query))
                self.assertNotIn("这阵风", self.ask(query))
        for query in ("上次看《纸灯城》的时候我们都说了什么呀？", "前回のアニメでどんなことを話してたっけ？"):
            self.assertIn("打过棒球", self.ask(query))
            self.assertIn("这阵风", self.ask(query))
        for query in ("上次看《纸灯城》有哪些印象深刻的片段？", "最近几周有哪些印象深刻的情节？",
                      "前回観たアニメで印象に残ったシーンは？", "上次看番的时候，有你印象特别深的几个镜头吗"):
            with self.subTest(query=query):
                self.assertTrue(self.route(query))
                block = self.ask(query)
                self.assertIn("风筝", block)
                self.assertNotIn("这阵风", block)
                self.assertNotIn("棒球", block)
                self.assertNotIn("雪人", block)
        self.assertNotIn("棒球", self.ask("今天看番时我提过网球吗？"))

    def test_exact_script_equivalence_explicit_unique_short_title_and_actor_honorific(self):
        self.put(episode=1, title="燈塔學院的秋天", scene="秋野搀扶队友走下台阶",
                 lines=(("user", "秋野为了同伴留下来"), ("assistant", "秋野很温柔")))
        self.put(episode=2, title="燈塔學院的秋天", stamp=self.start+900, scene="花梨在台上向众人致谢",
                 lines=(("user", "花梨进步真大"),))
        for q in ("上次看《灯塔学院》进展到哪了", "上次我们一起看的灯塔学院看到第几集",
                  "上次看《灯塔学院的秋天》到哪里了"):
            with self.subTest(q=q):
                self.assertTrue(self.route(q))
                self.assertIn("《燈塔學院的秋天》第2集", self.ask(q))
        line = self.ask("上次看《灯塔学院》时我们聊过秋野同学什么")
        self.assertIn("很温柔", line)
        self.assertNotIn("花梨", line)
        self.assertIn("很温柔", self.ask("上次聊过秋野同学什么"))
        self.assertIn("搀扶", self.ask("《灯塔学院》里的秋野同学有哪些变化"))
        self.assertIn("搀扶", recall.resume_block("灯塔学院的秋天", 2, now=self.now))
        self.assertEqual(recall.resume_block("灯塔学院", 2, now=self.now), "")
        self.assertNotIn("花梨", self.ask("上次看《灯塔学院》第二季的剧情是什么"))
        self.put(episode=3, title="灯塔学院的冬天", stamp=self.start+1800)
        self.assertIn("完整片名", self.ask("上次看《灯塔学院》到哪了"))

    def test_arc_orders_by_episode_avoids_bystanders_and_keeps_personal_views_chronological(self):
        self.put(3, "秋野护住身边的队友", lines=())
        self.put(2, "秋野站到队友身前接住道具", stamp=self.start+600, lines=())
        self.put(1, "秋野贴着墙边慢慢后退", stamp=self.start+1200, lines=())
        self.put(4, "秋野看到青禾拦下了车", stamp=self.start+2000, lines=())
        self.put(1, "青禾向秋野扔了个球", stamp=self.start+3000, lines=())
        change = self.ask("《灯塔》里秋野有哪些变化")
        self.assertLess(change.index("后退"), change.index("接住道具"))
        self.assertLess(change.index("接住道具"), change.index("护住"))
        self.assertNotIn("青禾", change)

    def test_prediction_resolution_only_after_its_episode_and_only_while_visible(self):
        first = archive.excerpts({"bets": [1]}, ["秋野在车站候车"], [("user", "我赌列车会晚点")])
        archive.record("候车室", 1, first, [], started=self.start, segment_id="c"*32)
        note = "主人确认的内容"
        next_scene = archive.excerpts({}, ["列车驶离站台"], [])
        next_scene["settlements"] = [{"session": "c"*32, "bet": 1, "id": 1, "speaker": "user",
                                       "text": "我猜对了，已经晚了十分钟"}]
        archive.record("候车室", 2, next_scene, [note], started=self.start+1000, segment_id="d"*32)
        early = recall.resume_block("候车室", 2, now=self.now)
        self.assertIn("列车会晚点", early)
        self.assertNotIn("十分钟", early)
        later = recall.resume_block("候车室", 3, now=self.now)
        self.assertIn("列车会晚点", later)
        self.assertIn("十分钟", later)
        self.assertNotIn(note, later)
        facts.run_memory_tool("forget_memory", {"keyword": "列车会晚点"})
        self.assertNotIn("十分钟", recall.resume_block("候车室", 3, now=self.now))
        self.assertNotIn("十分钟", self.ask("上次看《候车室》时我说了什么"))

    def test_large_context_is_bounded_and_not_falsely_exact(self):
        for n in range(12):
            self.put(n+1, "一段很长的剧情" * 45, stamp=self.start+10*n,
                     lines=(("assistant", "初次看到星光" * 35),))
        with patch.object(recall, "read_page", return_value=recall.read_page(
                self.start-2000, self.now.timestamp(), now=self.now.timestamp(), limit=5)):
            self.assertIn("至少有5次", self.ask("上周看了几次"))
            self.assertLessEqual(len(self.ask("上周剧情是什么")), recall.MAX_CONTEXT)
        self.assertLessEqual(len(recall.resume_block("灯塔", 14, now=self.now)), 662)


if __name__ == "__main__":
    unittest.main()
