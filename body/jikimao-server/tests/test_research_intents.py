"""Offline permission-driven research tool offering and query safety checks."""
import unittest
from unittest.mock import patch

from jikimao_server import companion_tools as tools
from jikimao_server import tool_policy as policy


class ResearchIntentTests(unittest.TestCase):
    def setUp(self):
        permissions = policy.Permissions(**{k: True for k in policy.Permissions.model_fields})
        options = patch.object(policy, "permissions", return_value=permissions)
        self.settings = options.start()
        self.addCleanup(options.stop)

    def test_research_tools_follow_permission_switch(self):
        for text in (
            "联网查一下明天东京天气", "读一下 https://example.invalid/post",
            "查一下《星邮局》的白毛是谁", "这集评论区都在讨论什么",
            "明日の東京の天気は？", "look up the weather in Kyoto",
        ):
            with self.subTest(text=text):
                self.assertTrue(policy.RESEARCH <= tools.offered(text))
        self.settings.return_value = policy.Permissions(research=False)
        for line in ("查一下天气", "查询角色表", "读 https://example.invalid", "查查这集评价"):
            with self.subTest(line=line):
                self.assertFalse(tools.offered(line) & policy.RESEARCH)

    def test_greetings_and_local_history_omit_research_tools(self):
        for text in ("早上好", "ただいま", "翻翻昨天的聊天记录"):
            with self.subTest(text=text):
                self.assertEqual(tools.offered(text), set())

    def test_web_search_allows_synthesized_queries_and_rejects_secrets(self):
        out = policy.prepare_query("web_search", {"query": "东京天气"}, "明天去东京穿什么")
        self.assertEqual(out["query"], "东京天气")
        for bad in ("", "AIza" + "SyA" + "12345678901234567890", "sk-" + "1234567890123456789012345",
                    "Bearer" + " secret-token-value-1234567890", "x" * 310):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                policy.prepare_query("web_search", {"query": bad}, "查一下")

    def test_webpage_url_requires_http_or_https(self):
        args = {"url": "https://example.invalid/article"}
        self.assertEqual(policy.prepare_query("read_webpage", args, "总结这个链接"), args)
        for bad in ("", "file:///C:/secret.txt", "javascript:alert(1)", "ftp://example.invalid/a"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                policy.prepare_query("read_webpage", {"url": bad}, "读一下")

    def test_anime_character_lookup_uses_title_or_active_watch(self):
        action = "lookup_anime_characters"
        self.assertEqual(policy.prepare_query(
            action, {"title": "这部番", "character_clue": "蓝发"}, "这个蓝发是谁", current_title="星邮局",
        ), {"title": "星邮局", "character_clue": "蓝发"})
        self.assertEqual(policy.prepare_query(
            action, {"title": "星邮局！", "character_clue": "蓝发"}, "查一下《星邮局！》的蓝发是谁",
        ), {"title": "星邮局！", "character_clue": "蓝发"})
        with self.assertRaises(ValueError):
            policy.prepare_query(action, {"title": "这部番"}, "这个角色是谁")

    def test_anime_reviews_uses_explicit_episode_or_live_progress(self):
        name = "check_anime_reviews"
        self.assertEqual(policy.prepare_query(
            name, {"title": "星邮局", "episode": 3, "focus": ""}, "查一下《星邮局》第三集的评分",
            current_title="星邮局", current_episode=8,
        ), {"title": "星邮局", "episode": 3, "focus": ""})
        self.assertEqual(policy.prepare_query(
            name, {"title": "这部番", "episode": 0, "focus": ""}, "这集评价怎么样",
            current_title="星邮局", current_episode=6,
        ), {"title": "星邮局", "episode": 6, "focus": ""})
        with self.assertRaises(ValueError):
            policy.prepare_query(name, {"title": "这部番", "episode": 0}, "这集评价怎么样")


if __name__ == "__main__":
    unittest.main()
