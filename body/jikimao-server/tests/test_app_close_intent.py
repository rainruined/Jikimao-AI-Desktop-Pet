"""Application close grammar tests with no access to real windows."""
import unittest

from jikimao_server.desktop_controls.browser_intent import browser_command, browser_intent
from jikimao_server.desktop_controls.commands import close_app_command


class AppCloseIntentTests(unittest.TestCase):
    def assert_close(self, text, name, index=None):
        command = close_app_command(text)
        self.assertIsNotNone(command)
        self.assertEqual(command.name, "close_app")
        expected = {"name": name, "force": False}
        if any(marker in text for marker in ("后台", "background", "バックグラウンド", "백그라운드")):
            expected["scope"] = "background"
        if index is not None:
            expected["index"] = index
        self.assertEqual(command.args, expected)

    def test_normal_or_background_never_requests_force_or_an_implicit_index(self):
        for text, name in (
            ("关闭后台的记事本", "记事本"), ("把后台的网易云音乐关掉", "网易云音乐"),
            ("关闭正在后台运行着的记事本", "记事本"), ("把后台里的网易云音乐关一下", "网易云音乐"),
            ("关闭和平精英", "和平精英"), ("ちょっとメモ帳を閉じて", "メモ帳"),
            ("请帮我关闭在后台运行的微信窗口", "微信"), ("关掉后台 QQ", "QQ"),
            ("把微信关掉", "微信"), ("帮我关闭记事本", "记事本"), ("关闭 QQ 音乐", "QQ 音乐"),
            ("关闭 PotPlayer", "PotPlayer"), ("退出后台的 PotPlayerMini64", "PotPlayer"),
            ("ポット プレイヤー を 閉め て 。", "PotPlayer"), ("退出记事本的窗口", "记事本"),
            ("Close Notepad", "Notepad"), ("Please close Notepad in the background.", "Notepad"),
            ("Close the background Visual Studio Code window", "Visual Studio Code"),
            ("バックグラウンドのメモ帳を閉じて", "メモ帳"), ("メモ帳を閉じてください", "メモ帳"),
            ("백그라운드에서 실행 중인 메모장을 닫아 줘", "메모장"), ("메모장을 닫아 주세요", "메모장"),
        ):
            with self.subTest(text=text):
                self.assert_close(text, name)

    def test_numbered_windows(self):
        for text, name, index in (
            ("关闭记事本的第二个窗口", "记事本", 2),
            ("关掉第二个记事本窗口", "记事本", 2),
            ("把后台的网易云音乐第一个窗口关掉吧", "网易云音乐", 1),
            ("关闭后台的第十二个记事本窗口", "记事本", 12),
            ("关闭记事本的2号窗口", "记事本", 2),
            ("关闭记事本的第 ３ 个窗口。", "记事本", 3),
            ("关掉第九十九个 Notepad++ 窗口", "Notepad++", 99),
            ("关闭记事本第一百个窗口", "记事本", 100),
            ("关掉后台的 PotPlayer 第二个窗口", "PotPlayer", 2),
            ("Close the second Notepad window", "Notepad", 2),
            ("Close the third window of Notepad", "Notepad", 3),
            ("Close the 10th Visual Studio Code window.", "Visual Studio Code", 10),
            ("Close the Notepad window number 2", "Notepad", 2),
            ("メモ帳の 2 番目のウィンドウを閉じて", "メモ帳", 2),
            ("二つ目のメモ帳のウィンドウを閉じてください", "メモ帳", 2),
            ("메모장 두 번째 창을 닫아 줘", "메모장", 2),
            ("두 번째 메모장 창을 닫아 주세요", "메모장", 2),
        ):
            with self.subTest(text=text):
                self.assert_close(text, name, index)

    def test_spoken_named_apps_take_priority_over_substrings_and_pronouns(self):
        for text, name in (
            ("じゃあ 、 閉め て その メモ帳 。", "メモ帳"), ("そのメモ帳を閉じて", "メモ帳"),
            ("そのメモ帳アプリを閉じて", "メモ帳"), ("じゃあ、閉じて、その電卓を", "電卓"),
            ("閉じて、その Visual Studio Code を", "Visual Studio Code"), ("その Slack を 閉じて", "Slack"),
            ("じゃあ、閉じてそのQ Q", "QQ"), ("把 飞 书 关 掉", "飞书"),
            ("关闭，那个，微信", "微信"), ("把记事本，关掉吧", "记事本"),
            ("关闭 Q Q 客户端", "QQ"), ("关闭 QQ 音乐", "QQ 音乐"), ("关掉，网易云音乐", "网易云音乐"),
            ("Close TablePlus", "TablePlus"), ("Close Archive", "Archive"),
        ):
            with self.subTest(text=text):
                self.assertIsNone(browser_command(text))
                self.assertFalse(browser_intent(text))
                self.assert_close(text, name)

    def test_partial_initials_reports_and_compound_japanese_closes_are_not_targets(self):
        for text in (
            "关闭Q", "关闭 Q 客户端", "閉じてそのQ", "そのジティを閉じて", "閉めて、そのキュー",
            "そのメモ帳を閉じてって", "そのメモ帳を閉じてと言っただけ", "もしそのメモ帳を閉じて",
            "そのメモ帳を閉じていいですか", "閉じていいですかそのメモ帳", "そのメモ帳は閉めないで",
            "じゃあ、閉めてないよそのメモ帳", "じゃあ、閉めてそのメモ帳と電卓", "メモ帳を開いてから閉じて",
            "閉めてそのアプリを送信", "閉じて、そのメモ帳を開いて", "关闭微信再开QQ",
        ):
            with self.subTest(text=text):
                self.assertIsNone(browser_command(text))
                self.assertIsNone(close_app_command(text))

    def test_browser_requests_and_ambiguous_targets_never_become_app_closes(self):
        for text in (
            "关闭浏览器", "关闭后台的 Chrome", "关掉 Firefox 的第 2 个窗口",
            "Exit Chrome", "Exit the background Brave window", "크롬 종료해 줘",
            "关闭 B站的页面", "关闭网页", "把第二个标签页关掉", "Close the second Edge window",
            "ブラウザを閉じて", "크롬 창을 닫아 줘", "关闭后台", "关闭后台应用", "关闭它", "关闭窗口",
            "关闭第二个窗口", "关掉当前窗口", "关闭记事本第二个", "关闭记事本的第零个窗口",
            "关闭后台记事本第101个窗口", "关闭第0个记事本窗口", "关闭记事本第几个窗口",
            "关闭记事本的第二和第三个窗口", "关闭第二个记事本的第一个窗口", "Close the 101st Notepad window",
            "Close the second window", "メモ帳の0番目のウィンドウを閉じて", "메모장 0번째 창을 닫아 줘",
            "关闭屏幕共享", "关闭网站", "关闭文件夹", r"关闭 D:\Example.exe", None, 10, "",
        ):
            with self.subTest(text=text):
                self.assertIsNone(close_app_command(text))

    def test_no_inferred_permissions_from_quotes_questions_force_or_multiple_requests(self):
        for text in (
            "不要关闭后台的记事本", "别把后台的网易云音乐关掉", "不关闭记事本", "关闭后台的记事本？",
            "记事本不关掉", "不需要把记事本关掉", "请勿把记事本关掉", "关闭后台记事本吗", "关闭记事本会发生什么",
            "如何关闭记事本的第二个窗口", "我说的是「关闭后台的记事本」", "“关闭记事本”", "关闭了记事本吗",
            "关闭所有记事本窗口", "把两个记事本窗口关掉", "强制关闭记事本", "关闭后台的 QQ 进程",
            "把后台的网易云和微信关掉", "关闭记事本与画图", "关闭记事本然后打开QQ", "关闭记事本\n退出 QQ",
            "关闭后台的QQ或微信", "关闭QQ跟微信", "关闭记事本之类的",
            "Do not close the second Notepad window", "Close all Notepad windows", "Force quit Notepad",
            "Close Notepad and Calculator", "Close Notepad forcibly", "Close Notepad, then quit QQ",
            "メモ帳と電卓を閉じて", "メモ帳を強制終了して", "메모장과 계산기를 닫아 줘", "메모장을 강제 종료해 줘",
        ):
            with self.subTest(text=text):
                self.assertIsNone(close_app_command(text))
