"""Noisy watch recall. Each case uses its own synthetic archive, clock and player session."""
from contextlib import ExitStack
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from jikimao_server import jikimao_anime_memory as anime
from jikimao_server import jikimao_watch_memory as watch
from jikimao_server import watch_archive as archive
from jikimao_server.memory_scope import bind_role


class WatchNoiseTests(unittest.TestCase):
    def setUp(self):
        fixtures = ExitStack()
        self.addCleanup(fixtures.close)
        self.root = Path(fixtures.enter_context(tempfile.TemporaryDirectory()))
        fixtures.enter_context(patch.dict(os.environ, {
            "JIKIMAO_MEMORY_DIR": str(self.root), "JIKIMAO_ANIME_MEMORY_FILE": "",
            "JIKIMAO_ANIME_REVIEWS_FILE": "", "JIKIMAO_ANIME_CAST_FILE": "",
        }))
        fixtures.enter_context(patch.object(watch, "ENABLED", True))
        fixtures.enter_context(patch.object(watch, "AUTO_CAST", False))
        fixtures.enter_context(patch.object(watch, "_sessions", {}))
        fixtures.enter_context(patch.object(anime.httpx, "AsyncClient", side_effect=AssertionError("offline")))
        self.clock = 1740000000

    def put(self, title, episode, scene, *, owner="", pet="", bets=False, day="2025-02-19"):
        dialogue = [("user", owner), ("assistant", pet)]
        selection = {"scenes": [1], "user": [1] if owner else [], "assistant": [2] if pet else []}
        if bets:
            selection["bets"] = selection["user"] + selection["assistant"]
        notes = [scene, "未入选观察"]
        self.clock += 1200
        archive.record(title, episode, archive.excerpts(selection, notes, dialogue), notes,
                       started=self.clock, date=day)

    def playing(self, title, episode):
        sess = watch._get_session("fixture")
        sess.watching = True
        sess.started_at = time.time()
        sess.detected_title = title
        sess.episode = episode
        return watch.timeline_block("fixture")

    def test_same_character_two_titles(self):
        self.put("山海线", 1, "小满站在站台")
        self.put("山海线外传", 1, "小满在别的世界开船")
        got = anime.anime_memory_block("《山海线》小满的名场面")
        self.assertIn("站台", got)
        self.assertNotIn("开船", got)

    def test_longest_unquoted_title(self):
        self.put("一日", 4, "早起")
        self.put("一日三餐", 4, "开饭")
        got = anime.anime_memory_block("一日三餐第4集")
        self.assertIn("开饭", got)
        self.assertNotIn("早起", got)

    def test_short_title_inside_ordinary_word(self):
        self.put("AI", 1, "庭院在下雪")
        self.assertIn("下雪", anime.anime_memory_block("《ＡＩ》"))
        self.assertFalse(anime.anime_memory_block("帮我看看 OpenAI 的文档"))

    def test_single_character_title_is_not_a_free_text_trigger(self):
        self.put("猫", 3, "城主去世")
        self.assertIn("去世", anime.anime_memory_block("《猫》第三集"))
        self.assertFalse(anime.anime_memory_block("今天给猫准备点什么晚饭"))

    def test_same_name_unseen_season_does_not_match_base_title(self):
        self.put("夜船", 2, "白发女孩先下船")
        self.assertFalse(anime.anime_memory_block("夜船 S03E02 的名场面"))

    def test_explicit_season_outside_book_marks(self):
        self.put("夜船", 2, "前作码头")
        self.put("夜船 S02", 2, "新作海沟")
        got = anime.anime_memory_block("《夜船》第二季第2集")
        self.assertIn("海沟", got)
        self.assertNotIn("码头", got)

    def test_season_alias_across_window_title_and_query(self):
        self.put("夜船 S02", 1, "山顶遇见小青")
        self.put("夜船 S01", 1, "滩头遇见小青")
        self.assertIn("山顶", anime.anime_memory_block("《夜船 第二季》第一集"))
        got = self.playing("夜船 S2", 2)
        self.assertIn("山顶", got)
        self.assertNotIn("滩头", got)

    def test_unknown_fan_nickname_does_not_guess_title(self):
        self.put("蓝星与月球", 1, "小满抱住月亮")
        self.assertFalse(anime.anime_memory_block("《星月组》小满的名场面"))

    def test_owner_prediction_does_not_return_pet_prediction(self):
        self.put("竹林", 5, "黑灯", owner="我押哥哥", pet="我押妹妹", bets=True)
        got = anime.anime_memory_block("《竹林》我当时预测谁会赢")
        self.assertIn("主人#1「我押哥哥」", got)
        self.assertNotIn("我押妹妹", got)

    def test_pet_prediction_does_not_return_owner_prediction(self):
        self.put("竹林", 5, "黑灯", owner="我押妹妹", pet="我押哥哥", bets=True)
        got = anime.anime_memory_block("《竹林》你当时押谁")
        self.assertIn("我#2「我押哥哥」", got)
        self.assertNotIn("我押妹妹", got)

    def test_asked_for_scene_seen_in_another_episode_only(self):
        self.put("雪人", 2, "木屋点灯")
        self.put("雪人", 4, "鲸鱼过桥")
        self.assertFalse(anime.anime_memory_block("《雪人》第2集鲸鱼过桥的名场面"))

    def test_unknown_scene_in_named_work(self):
        self.put("雪人", 2, "木屋点灯")
        self.assertFalse(anime.anime_memory_block("《雪人》黑龙爆炸的名场面"))

    def test_only_matching_scene_among_many(self):
        self.put("雪人", 1, "鲸鱼过桥")
        self.put("雪人", 2, "舞台熄灯")
        self.put("海风", 3, "另一头鲸鱼喷水")
        got = anime.anime_memory_block("《雪人》鲸鱼的名场面")
        self.assertIn("鲸鱼过桥", got)
        self.assertNotIn("喷水", got)
        self.assertNotIn("熄灯", got)

    def test_prediction_is_not_a_scene(self):
        self.put("十四行", 5, "灯光亮起", owner="我赌白龙登场", bets=True)
        self.assertFalse(anime.anime_memory_block("《十四行》白龙登场那一幕"))

    def test_unknown_unquoted_show_does_not_fall_back_to_everything(self):
        self.put("夏天", 1, "海滩")
        self.put("秋天", 2, "露营")
        self.assertFalse(anime.anime_memory_block("还记得火星邮差的名场面吗"))

    def test_markdown_does_not_bypass_scene_filter(self):
        old = self.root / "一起看过的番.md"
        old.write_text("- [旧] 《七月》第1集蝉鸣\n", "utf8")
        self.assertFalse(anime.anime_memory_block("《七月》北极光的名场面"))

    def test_no_punctuation_only_leak_from_legacy(self):
        old = self.root / "一起看过的番.md"
        old.write_text("- [旧] 《旧时光》第4集隐藏台词\n", "utf8")
        self.assertFalse(anime.anime_memory_block("..."))

    def test_two_explicit_episodes_with_a_gap(self):
        self.put("四季", 2, "寒露")
        self.put("四季", 3, "大暑")
        self.put("四季", 4, "立秋")
        got = anime.anime_memory_block("《四季》第2集和第4集")
        self.assertIn("寒露", got)
        self.assertIn("立秋", got)
        self.assertNotIn("大暑", got)

    def test_exact_dates_scope_rewatch_and_legacy(self):
        self.put("波纹", 2, "第一次潮汐", day="2025-02-01")
        self.put("波纹", 2, "重看时发现戒指", day="2025-02-02")
        (self.root / "一起看过的番.md").write_text("- [2025-02-03] 《波纹》旧笔记\n", "utf8")
        for date in ("2025-02-01", "2025年2月1日"):
            got = anime.anime_memory_block(date + "看的《波纹》")
            self.assertIn("第一次潮汐", got)
            self.assertNotIn("戒指", got)
            self.assertNotIn("旧笔记", got)

    def test_last_rewatch_first_across_same_day(self):
        self.put("钟楼", 9, "只听到两下")
        self.put("钟楼", 9, "发现第三声")
        got = anime.anime_memory_block("《钟楼》第9集")
        self.assertLess(got.index("第三声"), got.index("两下"))

    def test_rewatch_hides_current_later_and_unknown_episodes(self):
        for episode, scene in [(1, "开门"), (2, "秘密"), (3, "结局"), (None, "番外")]:
            self.put("旅馆", episode, scene)
        got = self.playing("旅馆", 2)
        self.assertIn("开门", got)
        for hidden in ("秘密", "结局", "番外"):
            self.assertNotIn(hidden, got)

    def test_unknown_episode_shows_progress_only(self):
        self.put("旅馆", 7, "老船长归来", owner="我押红色", bets=True)
        got = self.playing("旅馆", None)
        self.assertIn("第7集", got)
        self.assertNotIn("老船长归来", got)
        self.assertNotIn("押红色", got)

    def test_same_client_switch_role(self):
        self.put("紫阳花", 4, "私人经历")
        self.assertIn("私人经历", self.playing("紫阳花", 5))
        with bind_role("puffer"):
            self.assertFalse(watch.timeline_block("fixture"))
            self.put("紫阳花", 4, "新角色回忆")
            self.assertNotIn("私人经历", self.playing("紫阳花", 5))
        self.assertNotIn("新角色回忆", watch.timeline_block("fixture"))

    def test_external_sources_and_unsampled_notes_stay_out(self):
        self.put("云端", 2, "云层散开")
        anime.save_review_entry("云端", "论坛短评", episode=2)
        anime._save_cast_cache({"云端": {"title": "云端", "card": "角色卡剧透"}})
        for got in (anime.anime_memory_block("《云端》"), self.playing("云端", 3)):
            self.assertIn("云层散开", got)
            for hidden in ("论坛短评", "角色卡剧透", "未入选观察"):
                self.assertNotIn(hidden, got)

    def test_expired_timeline_does_not_recall_recent_notes(self):
        self.put("旧梦", 1, "梦境散去")
        self.playing("旧梦", 2)
        sess = watch._get_session("fixture")
        sess.watching = False
        sess.stopped_at = time.time() - watch.STOP_GRACE_MIN * 60 - 1
        self.assertFalse(watch.timeline_block("fixture"))

    def test_word_inside_title_is_not_an_intent(self):
        self.put("星之约定", 1, "森林里的许愿池")
        self.assertIn("许愿池", anime.anime_memory_block("《星之约定》第1集"))

    def test_character_mention_alone_cannot_prove_an_event(self):
        self.put("夏日", 3, "小满在帽子里找硬币")
        self.assertFalse(anime.anime_memory_block("《夏日》小满驾驶飞船的名场面"))

    def test_general_request_still_surfaces_scenes(self):
        self.put("夏日", 3, "小满在帽子里找硬币")
        self.assertIn("找硬币", anime.anime_memory_block("能不能给我讲讲《夏日》有哪些名场面"))

    def test_question_about_guess_without_explicit_bet(self):
        self.put("晚春", 8, "告别", owner="我猜北方", pet="我猜南方", bets=True)
        got = anime.anime_memory_block("《晚春》你当时猜谁")
        self.assertIn("猜南方", got)
        self.assertNotIn("猜北方", got)

    def test_english_title_with_spaces(self):
        self.put("Blue Sky", 2, "彩虹出现")
        self.assertIn("彩虹", anime.anime_memory_block("Blue Sky 第2集"))

    def test_unseen_unquoted_progress_query(self):
        self.put("夏雨", 2, "台风")
        self.put("邂逅", 3, "合唱")
        self.assertFalse(anime.anime_memory_block("上次看银河车站看到哪一集了"))
        self.assertIn("邂逅", anime.anime_memory_block("上次一起看了什么番"))

    def test_compare_two_titles_does_not_apply_other_episode_to_first_title(self):
        self.put("朝雾", 1, "清晨钟声")
        self.put("朝雾", 5, "露出真容")
        self.put("晚霞", 5, "天边红云")
        got = anime.anime_memory_block("《朝雾》第1集和《晚霞》第5集")
        self.assertIn("清晨钟声", got)
        self.assertIn("天边红云", got)
        self.assertNotIn("露出真容", got)

    def test_episode_annotation_in_title_is_not_a_target(self):
        self.put("第3集以后", 8, "八号房间")
        self.assertIn("八号房间", anime.anime_memory_block("《第3集以后》"))
