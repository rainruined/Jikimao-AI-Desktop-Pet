"""Offline ASR regressions for browser closes and follow-ups."""
import unittest

from jikimao_server.desktop_controls.browser_intent import (
    browser_command, browser_intent, needs_browser_clarification, needs_browser_target,
)
from jikimao_server.desktop_controls.commands import close_app_command


class SpokenBrowserCloseTests(unittest.TestCase):
    def assert_request(self, text, **expected):
        command = browser_command(text)
        self.assertIsNotNone(command)
        self.assertEqual(command.name, "browser_control")
        self.assertEqual(command.args, expected)
        self.assertTrue(browser_intent(text))
        self.assertFalse(needs_browser_target(text))
        self.assertFalse(needs_browser_clarification(text))
        self.assertIsNone(close_app_command(text))

    def test_named_page_can_follow_the_japanese_verb_or_precede_it(self):
        for text in (
            "じゃあ 、 閉め て その GBT の ブラウザ 。",
            "そのＧＰＴのブラウザーを閉じてください", "じゃあ、閉じて。そのG B Tのブラウザ。",
            "じゃ、閉じて、そのGPTのサイト", "閉めて、その、GPT の、ブラウザー",
            "そのチャットジーピーティーのサイトを閉じて", "ジーピーティーのウェブページを閉めて",
            "閉じて ジー ピー ティー のページ", "じゃあ、閉じてくれ、そのChat GPTのタブを。",
            "ブラウザで開いたGPTのサイトを閉じて", "その、ChatGPTの、サイトを、閉じて",
            "关闭gpt的网页", "关闭那个GBT的网站", "把 g b t 的网站给我关了吧", "关闭浏览器中GPT所在的页面",
        ):
            with self.subTest(text=text):
                self.assert_request(text, action="close_tab", title="ChatGPT")
        self.assert_request("帮我把Edge里的GPT网页关掉", action="close_tab", title="ChatGPT", browser="edge")
        self.assert_request("关闭Chrome第二个窗口里的GBT标签页", action="close_tab", title="ChatGPT",
                            browser="chrome", window_index=2)
        self.assert_request("閉じて、そのChromeのGPTのタブ", action="close_tab", title="ChatGPT", browser="chrome")
        self.assert_request("閉じて、そのYouTubeのブラウザ", action="close_tab", title="YouTube")
        self.assert_request("そのGitHubのサイトを閉じて", action="close_tab", title="GitHub")
        self.assert_request("关闭那个B站的页面", action="close_tab", title="B站")
        self.assert_request("关闭谷歌浏览器", action="close_window", browser="chrome")

    def test_incomplete_or_conflicting_site_targets_ask_instead_of_closing_a_window(self):
        for text in (
            "閉じて、そのウェブサイト",
            "閉めて、そのQiitaのページ", "閉めてそのGPT", "閉めて、そのGPTのやつ",
            "閉めて、ブラウザーのなんとかのサイト", "閉じてそのブラウザの2番目のタブ",
            "そのGPTのウィンドウを閉めて", "閉めて、そのGPTのアプリ", "閉めて、そのGPTのブラウザを全部",
            "关闭GPT的应用", "关闭Edge中的GPT窗口", "关闭所有GPT网页", "关闭GPT的谷歌浏览器",
            "そのGPTのブラウザウィンドウを閉めて", "关闭GPT浏览器窗口",
            "じゃあ、閉めて そのジのブラウザ。", "チャットのサイトを閉じて。",
            "じゃあ、閉めて、そのジティのブラウザ。", "チャットジのサイトを閉じて。",
            "そのジのブラウザを閉めて", "チャットのタブを閉めて", "チャットジーピーのサイトを閉じて",
        ):
            with self.subTest(text=text):
                self.assertTrue(browser_intent(text))
                self.assertTrue(needs_browser_clarification(text))
                self.assertIsNone(browser_command(text))
                self.assertIsNone(close_app_command(text))

    def test_named_page_grammar_cannot_turn_a_quote_or_extra_action_into_a_close(self):
        for text in (
            "いや 、 締め で ない よ 。", "チャット し てっ て 。", "いや、閉めてないよ。",
            "閉めてないよそのGPTのブラウザ", "そのGPTのサイトを閉じないで", "そのGPTのブラウザを閉めていいの？",
            "「じゃあ、閉めて、そのGBTのブラウザ」", "閉めて、そのGPTのサイトって言っただけ",
            "閉じて、そのGPTのサイトとYouTube", "閉めて、そのGPTのブラウザ、そしてメールを開いて",
            "閉めてそのGPTのブラウザ以外", "GPTのページを開いて", "关闭GPT的网页然后打开QQ",
            "不要关闭GPT网页", "刚才我说的是关闭GPT的网页", "关闭GPT的网页吗", "打开gpt的网页",
        ):
            with self.subTest(text=text):
                self.assertIsNone(browser_command(text))
                self.assertFalse(needs_browser_clarification(text))
                self.assertIsNone(close_app_command(text))

    def test_all_browsers_with_explicit_object(self):
        for text in (
            "ブラウザー 全部 閉め て くれ 。", "ブラウザを全部閉じて", "すべてのブラウザーを閉めてください",
            "じゃあ、ブラウザのウインドウを全て閉じて", "ブラウザ ー を ぜんぶ しめ て くれ",
            "ブラウザの全ウィンドウを閉じる", "ブラウザーを全部閉める",
            "全部のブラウザを閉めて",
            "開いているブラウザーをすべて閉じてほしい", "把所有已打开的浏览器全部关掉",
            "关闭所有浏览器", "那就关闭所有浏览器", "帮我关闭全部浏览器窗口", "把所有的浏览器都关了吧", "浏览器全部关掉",
            "Close all browsers", "Please close all open browser windows.", "Close every browser window",
            "모든 브라우저 창을 닫아 줘", "브라우저를 전부 닫아 주세요", "브라우저 창을 모두 닫아줘",
        ):
            with self.subTest(text=text):
                self.assert_request(text, action="close_all_windows")

    def test_all_windows_of_only_the_named_browser(self):
        for text, browser in (
            ("Edgeを全部閉めて", "edge"), ("エッジ の ウィンドー を 全部 閉じ て くれ", "edge"),
            ("Chrome のすべてのウィンドウを閉めて", "chrome"), ("クロームをぜんぶ閉じて", "chrome"),
            ("把所有 Edge 窗口关掉", "edge"), ("关闭 Edge 的全部窗口", "edge"),
            ("把谷歌浏览器的所有窗口都关掉", "chrome"), ("关闭所有火狐浏览器窗口", "firefox"),
            ("Close all Chrome windows", "chrome"), ("Close all the Microsoft Edge windows.", "edge"),
            ("Close all windows in Firefox", "firefox"), ("Close every Vivaldi window", "vivaldi"),
            ("모든 Edge 창을 닫아 줘", "edge"), ("엣지의 모든 창을 닫아 주세요", "edge"),
            ("크롬 창을 전부 닫아줘", "chrome"), ("Brave 창을 다 닫아 주세요", "brave"),
        ):
            with self.subTest(text=text):
                self.assert_request(text, action="close_all_windows", browser=browser)

    def test_follow_up_never_implies_a_whole_window_or_named_application(self):
        for text in (
            "閉めて。", "閉じて", "閉め て くれ 。", "关掉", "关了吧",
            "じゃあ閉めて。", "じゃあ 閉じ て くれ 。", "じゃあさっきの閉じて", "じゃあ、さっきのを閉じてください",
            "じゃー それを 閉めて", "さっき開いたタブを閉じて", "それは閉じて", "じゃあさっき開いたのを閉じて",
            "那关掉吧", "那就关掉吧", "把它关了", "关掉刚才那个", "那就把刚才打开的那个关掉吧",
            "那就关掉", "那帮我把它关了", "Close that tab", "Close the tab I just opened",
            "じゃあ、さっきのタブだけ閉めてくれ",
            "Close it", "Then close that one", "그럼 닫아 줘", "아까 그거 닫아 줘",
        ):
            with self.subTest(text=text):
                self.assert_request(text, action="close_tab", recent=True)

    def test_unqualified_close_does_not_expand_to_multiple_windows(self):
        for text in ("ブラウザーを閉めて", "ブラウザ閉じて", "ブラウザーを閉める", "ブラウザー 閉め て くれ 。",
                     "じゃあ 、 閉め て その ブラウザ 。", "そのブラウザを閉めて", "閉めて、そのブラウザ",
                     "じゃあ、ブラウザを閉じてくれ", "关闭浏览器", "Close the browser", "브라우저를 닫아 주세요"):
            with self.subTest(text=text):
                self.assert_request(text, action="close_window")
        self.assert_request("Edge のタブを閉めてくれ", action="close_tab", browser="edge")
        self.assertEqual(close_app_command("じゃあメモ帳を閉じて").args, {"name": "メモ帳", "force": False})
        self.assertEqual(close_app_command("把微信关掉吧").args, {"name": "微信", "force": False})

    def test_known_browser_brands_and_spelled_initials(self):
        for text, browser in (
            ("エッジ閉じて", "edge"), ("じゃあ、閉じて、そのエッジを", "edge"),
            ("关闭，那个，E d g e", "edge"), ("把 Chrome 浏览器，关掉", "chrome"),
            ("Fire Fox を閉じて", "firefox"), ("Close the Brave window", "brave"),
            ("关闭 Opera 浏览器", "opera"), ("关闭 Vivaldi 浏览器", "vivaldi"),
        ):
            with self.subTest(text=text):
                self.assert_request(text, action="close_window", browser=browser)
        self.assert_request("关闭 E d g e 的第二个标签页", action="close_tab", browser="edge", index=2)
        self.assert_request("Close all Brave windows", action="close_all_windows", browser="brave")

    def test_an_unknown_browser_never_becomes_a_chat_client(self):
        for text in ("关闭QQ浏览器", "关闭腾讯 QQ 浏览器", "关掉 Q Q 浏览器", "关闭所有 QQ 浏览器",
                     "Close QQ Browser", "Close QQBrowser", "閉めて、そのQ Qのブラウザ"):
            with self.subTest(text=text):
                self.assertTrue(browser_intent(text))
                self.assertIsNone(browser_command(text))
                self.assertIsNone(close_app_command(text))

    def test_no_partial_browser_names_or_additional_actions(self):
        for text in (
            "閉めて、そのブラウザとメモ帳", "そのブラウザを閉じてと言った", "ブラウザ閉じていいの？",
            "不要关闭QQ浏览器", "同时关掉Edge和Chrome", "关掉Q浏览器", "关闭浏览器和微信",
            "关闭，QQ浏览器，然后打开记事本", "关闭QQ浏览器吗", "如果我说关闭QQ浏览器",
            "Close Brave and Notepad", "Do not close QQ Browser", "Close Chrome and open Edge",
        ):
            with self.subTest(text=text):
                self.assertIsNone(browser_command(text))
                self.assertIsNone(close_app_command(text))

    def test_missing_object_is_a_clarification_only(self):
        for text in ("全部关掉", "关闭所有窗口", "じゃあ、全部閉じて", "すべて閉めてくれ",
                     "Close all windows", "Close everything", "전부 닫아 줘"):
            with self.subTest(text=text):
                self.assertTrue(needs_browser_target(text))
                self.assertTrue(needs_browser_clarification(text))
                self.assertTrue(browser_intent(text))
                self.assertIsNone(browser_command(text))
                self.assertIsNone(close_app_command(text))

    def test_explicit_bulk_tab_closes_can_only_ask_for_clarification(self):
        for text in ("关闭所有浏览器标签页", "ブラウザーのタブを全部閉じて", "关闭所有B站的网页",
                     "把 Edge 的所有标签页关掉", "Close all Chrome tabs", "Close all YouTube tabs in Edge",
                     "すべてのブラウザタブを閉めて", "브라우저 탭을 모두 닫아 줘", "엣지의 모든 탭을 닫아 줘"):
            with self.subTest(text=text):
                self.assertIsNone(browser_command(text))
                self.assertTrue(needs_browser_clarification(text))
                self.assertTrue(browser_intent(text))
                self.assertIsNone(close_app_command(text))

    def test_no_scope_widening_for_tabs_sites_filters_or_multiple_targets(self):
        for text in (
            "关闭所有标签页", "把 Edge 的所有标签页关掉", "关闭所有B站的网页", "关掉所有标题为文档的浏览器窗口",
            "关闭所有后台的浏览器", "关闭所有最小化的浏览器", "关闭所有Chrome和Edge窗口", "除了浏览器全都关掉",
            "ブラウザーのタブを全部閉じて", "YouTubeのタブを全部閉じて", "ChromeとEdgeを全部閉めて",
            "すべてのブラウザタブを閉めて", "Close all browser tabs", "Close all Chrome tabs",
            "Close all windows except Edge", "Close all YouTube tabs in Edge", "Close all minimized browser windows",
            "브라우저 탭을 모두 닫아 줘", "엣지의 모든 탭을 닫아 줘",
        ):
            with self.subTest(text=text):
                self.assertIsNone(browser_command(text))
                self.assertTrue(browser_intent(text))
                self.assertFalse(needs_browser_target(text))
                self.assertIsNone(close_app_command(text))

    def test_no_implied_request_from_negation_quotes_questions_or_explanations(self):
        for text in (
            "ブラウザーを全部閉めないで", "「ブラウザー 全部 閉め て くれ 。」", "ブラウザを全部閉じていいの？",
            "ブラウザーを全部閉めるとはどういう意味", "ブラウザーを全部閉めてと言っただけ",
            "ブラウザーを閉めたらどうなる", "ブラウザー全部閉めて、それからメールを開いて",
            "不要关闭全部浏览器", "怎么关闭所有浏览器", "我刚才说的是“关闭所有浏览器”", "关闭所有浏览器？",
            "Do not close all browser windows", "What if I close all browsers?", "모든 브라우저 창을 닫지 마",
        ):
            with self.subTest(text=text):
                self.assertIsNone(browser_command(text))
                self.assertTrue(browser_intent(text))
                self.assertFalse(needs_browser_target(text))
                self.assertIsNone(close_app_command(text))
        for text in ("じゃあ閉めないで", "「じゃあ閉めて」って言った", "『じゃあ閉めて』って言った",
                     "那不要关掉", "那关掉吧？", "Don’t close it", "所有浏览器标签页怎么关闭",
                     "不要关闭所有浏览器标签页", "『ブラウザーのタブを全部閉じて』って言ってたね",
                     "全部关掉吗", "不要全部关掉", "全部閉じないで", "さっきの閉じてってどういう意味"):
            with self.subTest(text=text):
                self.assertIsNone(browser_command(text))
                self.assertFalse(needs_browser_target(text))
                self.assertTrue(browser_intent(text))
                self.assertFalse(needs_browser_clarification(text))
                self.assertIsNone(close_app_command(text))
