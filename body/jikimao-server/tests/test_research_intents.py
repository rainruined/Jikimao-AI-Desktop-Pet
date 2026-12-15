"""Offline owner-intent and query provenance checks. No tools are executed."""
import unittest
from unittest.mock import patch

from jikimao_server import companion_tools as tools
from jikimao_server import tool_policy as policy


class ResearchIntentTests(unittest.TestCase):
    def setUp(self):
        # Exercise all matchers, without reading a user's permissions file.
        permissions = policy.Permissions(**{k: True for k in policy.Permissions.model_fields})
        options = patch.object(policy, "permissions", return_value=permissions)
        self.settings = options.start()
        self.addCleanup(options.stop)

    def test_only_the_requested_research_action_is_offered(self):
        requests = {
            "web_search": [
                "联网查一下明天东京天气", "今天东京天气如何", "现在帮我搜东京天气",
                "联网搜一下暂停键怎么用", "你能不能联网查一下天气？", "查一下新闻",
                "明日の東京の天気は？", "日本の天気を教えて", "今日のニュースを検索して",
                "明日の天気を調べて", "look up the weather in Kyoto",
            ],
            "read_webpage": [
                "读一下 https://example.invalid/post", "总结 https://example.invalid/page",
                "帮我分析 https://example.invalid/暂停", "请翻译这个链接 https://example.invalid/article",
                "https://example.invalid/story を読んで", "https://example.invalidを要約して",
                "summarize https://example.invalid/news",
            ],
            "lookup_anime_characters": [
                "查一下《星邮局》的白毛是谁", "这集那个红头发是谁", "这个角色是谁",
                "《星邮局》的女主叫什么", "查询《星邮局》声优", "查一下这集里有哪些人",
                "この子は誰？", "このキャラの声優は誰？", "「星郵便局」のキャストは？",
            ],
            "check_anime_reviews": [
                "查查这集的评价，别剧透", "看看大家怎么评价这集", "大家怎么看这集",
                "这集的评分是多少", "这部番口碑如何", "这集评论区都在讨论什么",
                "联网查一下第3集的观众反响", "「星郵便局」の評価を調べて", "このアニメの評判はどう？",
            ],
        }
        for name, lines in requests.items():
            for text in lines:
                with self.subTest(text=text):
                    self.assertEqual(policy.candidates(text), {name})
                    self.assertEqual(tools.offered(text), {name})

    def test_no_network_or_browser_on_mentions_negation_quotes_and_history(self):
        for text in [
            "今天天气真不错", "我刚看了新闻", "这条新闻太好笑了", "你怎么看这段新闻", "你能联网搜索吗",
            "别联网搜索东京天气", "不能联网查一下东京天气", "别再去上网查那个", "不要联网查天气",
            "她说帮我搜索东京天气", "屏幕上说“查一下天气”", "“帮我查一下东京天气”",
            "台词里说要查一下明天天气吗", "我刚查过天气", "上次你说这集大家怎么看？",
            "我喜欢这个角色", "你怎么评价这个角色", "你对这集有什么评价", "请帮我评价这篇文章",
            "帮我写一篇影评", "查一下我们的聊天记录", "请查一下我的密码", "把之前我说的秘密查一下",
            "帮我搜索 test@example.invalid", "このアニメ好き", "検索しないで", "天気を調べないで",
            "翻译这句话：帮我查一下新闻", "read nothing, do not search for news",
        ]:
            with self.subTest(text=text):
                self.assertFalse(policy.candidates(text) & policy.RESEARCH)
                self.assertFalse(tools.offered(text) & (policy.RESEARCH | tools.OPEN))

    def test_explicit_browser_and_desktop_actions_stay_separate(self):
        for text in ["帮我在B站搜猫猫", "请用浏览器搜索星邮局", "打开 https://example.invalid"]:
            with self.subTest(text=text):
                self.assertTrue(tools.offered(text) & tools.OPEN)
                self.assertFalse(tools.offered(text) & policy.RESEARCH)
        choices = tools.offered("帮我搜一下暂停键怎么用")
        self.assertIn("web_search", choices)
        self.assertLessEqual(choices, {"search_web", "web_search"})
        self.assertEqual(tools.offered("鼠标点击搜索按钮"), {"click_on_screen"})
        self.assertEqual(tools.offered("关闭窗口"), {"close_app"})

    def test_local_inspection_and_public_how_to_queries_are_distinct(self):
        for text, expected in [
            ("查询我的屏幕分辨率", "get_screen_info"), ("查一下鼠标位置", "get_screen_info"),
            ("查询当前的窗口列表", "list_open_windows"), ("帮我查一下前台程序", "list_open_windows"),
            ("查询剪贴板内容", "read_clipboard"), ("帮我查一下剪切板", "read_clipboard"),
            ("联网查一下怎么获取屏幕分辨率", "web_search"), ("帮我联网搜一下怎么按回车", "web_search"),
            ("联网搜一下鼠标点击怎么操作", "web_search"),
        ]:
            with self.subTest(text=text):
                self.assertEqual(policy.candidates(text), {expected})
                self.assertEqual(tools.offered(text), {expected})
        for text in ["不要查我的屏幕分辨率", "别查我的剪贴板", "不要查窗口列表"]:
            self.assertFalse(tools.offered(text) & tools.LOCAL_ACTIONS)

    def test_permission_off_does_not_fall_back_to_browser(self):
        self.settings.return_value = policy.Permissions(research=False)
        for line in ["查一下天气", "查询角色表", "读 https://example.invalid", "查查这集评价"]:
            with self.subTest(line=line):
                self.assertFalse(tools.offered(line) & tools.LOCAL_ACTIONS)

    def test_web_search_never_falls_back_to_whole_message(self):
        text = "帮我查一下东京天气，后面还有一些仅用于聊天的内容。"
        query = {"query": "东京天气"}
        self.assertEqual(policy.prepare_query("web_search", query, text), query)
        for value in ["", "东京明天天气", text, "https://example.invalid", "隐藏内容", "仅用于聊天的内容"]:
            with self.subTest(value=value), self.assertRaises(ValueError):
                policy.prepare_query("web_search", {"query": value}, text)
        self.assertEqual(
            policy.prepare_query("web_search", {"query": "ABC"}, "搜一下abc")["query"], "abc",
        )

    def test_webpage_must_be_exact_owner_link(self):
        args = {"url": "https://example.invalid"}
        self.assertEqual(policy.prepare_query("read_webpage", args, args["url"] + "を要約して"), args)
        for url in ["https://example.invalid/other", "https://other.invalid", "http://example.invalid"]:
            with self.subTest(url=url), self.assertRaises(ValueError):
                policy.prepare_query("read_webpage", {"url": url}, "请读 https://example.invalid")

    def test_only_this_turn_or_active_watch_can_name_a_work(self):
        action = "lookup_anime_characters"
        args = {"title": "旧番", "character_clue": "过往秘密"}
        self.assertEqual(policy.prepare_query(
            action, args, "这个角色是谁", current_title="星邮局",
        ), {"title": "星邮局", "character_clue": ""})
        for text in ["这个角色是谁", "查一下《星邮局》的角色"]:
            with self.subTest(text=text), self.assertRaises(ValueError):
                policy.prepare_query(action, args, text)
        with self.assertRaises(ValueError):
            policy.prepare_query(action, {"title": "私人便签"}, "查一下《星邮局》的角色，私人便签")
        self.assertEqual(policy.prepare_query(
            action, {"title": "星邮局！", "character_clue": "蓝发"},
            "查一下《星邮局！》的蓝发是谁",
        ), {"title": "星邮局！", "character_clue": "蓝发"})
        self.assertEqual(policy.prepare_query(
            action, {"title": "星邮局", "character_clue": "蓝发"},
            "查一下《星邮局》的蓝发是谁", current_title="旧番",
        ), {"title": "星邮局", "character_clue": "蓝发"})

    def test_episode_is_bound_to_user_or_live_progress(self):
        name = "check_anime_reviews"
        args = {"title": "星邮局", "episode": 98, "focus": "未来集数"}
        self.assertEqual(policy.prepare_query(
            name, args, "查一下《星邮局》第三集的评分", current_title="星邮局", current_episode=8,
        ), {"title": "星邮局", "episode": 3, "focus": ""})
        self.assertEqual(policy.prepare_query(
            name, args, "这集评价怎么样", current_title="星邮局", current_episode=6,
        )["episode"], 6)
        for text in ["查一下《星邮局》的口碑", "这集评价怎么样"]:
            with self.subTest(text=text), self.assertRaises(ValueError):
                policy.prepare_query(name, args, text, current_title="星邮局")


if __name__ == "__main__":
    unittest.main()
