"""Pure browser grammar tests. No desktop, network or active tab access."""
import unittest

from jikimao_server.desktop_controls.browser_intent import browser_command, browser_intent


class BrowserIntentTests(unittest.TestCase):
    def assert_commands(self, cases):
        for text, expected in cases:
            with self.subTest(text=text):
                command = browser_command(text)
                self.assertIsNotNone(command)
                self.assertEqual(command.name, "browser_control")
                self.assertEqual(command.args, expected)
                self.assertTrue(browser_intent(text))

    def test_browser_window_does_not_depend_on_foreground_app(self):
        self.assert_commands([
            ("关闭browser", {"action": "close_window"}),
            ("关闭浏览器", {"action": "close_window"}),
            ("帮我关闭谷歌浏览器", {"action": "close_window", "browser": "chrome"}),
            ("把火狐浏览器给我关掉吧", {"action": "close_window", "browser": "firefox"}),
            ("关掉刚才打开的浏览器", {"action": "close_window", "recent": True}),
            ("关掉刚才打开的那个浏览器", {"action": "close_window", "recent": True}),
            ("关掉标题里有 GitHub 的 Chrome 窗口", {"action": "close_window", "browser": "chrome", "title": "GitHub"}),
            ("切到标题为 B站 的浏览器", {"action": "switch_window", "title": "B站"}),
            ("帮我关掉我刚刚打开的 Edge", {"action": "close_window", "browser": "edge", "recent": True}),
            ("关闭 Chrome 的第二个窗口", {"action": "close_window", "browser": "chrome", "index": 2}),
            ("关闭第二个浏览器窗口", {"action": "close_window", "index": 2}),
            ("切换到第十二个 Brave 窗口", {"action": "switch_window", "browser": "brave", "index": 12}),
            ("切到 Vivaldi", {"action": "switch_window", "browser": "vivaldi"}),
            ("切换到 Opera 标题为「设计文档」的窗口", {
                "action": "switch_window", "browser": "opera", "title": "设计文档"}),
            ("请关闭 Microsoft Edge 浏览器", {"action": "close_window", "browser": "edge"}),
        ])

    def test_tab_and_its_parent_are_independent(self):
        self.assert_commands([
            ("关掉当前标签页", {"action": "close_tab"}),
            ("关闭 B 站标签页", {"action": "close_tab", "title": "B站"}),
            ("关闭那个B站的页面", {"action": "close_tab", "title": "B站"}),
            ("关闭B站网页", {"action": "close_tab", "title": "B站"}),
            ("关闭百度的页面", {"action": "close_tab", "title": "百度"}),
            ("关闭刚才打开的网页", {"action": "close_tab", "recent": True}),
            ("把 Chrome 里叫 GitHub 的那个标签页关掉", {
                "action": "close_tab", "browser": "chrome", "title": "GitHub"}),
            ("关闭浏览器的当前网页", {"action": "close_tab"}),
            ("切到 Edge 的第二个标签页", {"action": "switch_tab", "browser": "edge", "index": 2}),
            ("切到标题为「项目文档」的标签页", {"action": "switch_tab", "title": "项目文档"}),
            ("切到 Firefox 的“GitHub Issues”标签页", {
                "action": "switch_tab", "browser": "firefox", "title": "GitHub Issues"}),
            ("关闭 Edge 第二个窗口的第一个标签页", {
                "action": "close_tab", "browser": "edge", "window_index": 2, "index": 1}),
            ("切换到第一个浏览器的第二个标签页", {"action": "switch_tab", "window_index": 1, "index": 2}),
            ("关掉那个名字叫 GitHub 的标签页", {"action": "close_tab", "title": "GitHub"}),
            ("切换到 Chrome 标题包含「资料」的窗口里的 B站 标签页", {
                "action": "switch_tab", "browser": "chrome", "window_title": "资料", "title": "B站"}),
            ("切换到浏览器第九十九个选项卡", {"action": "switch_tab", "index": 99}),
            ("切到浏览器第一百个标签页", {"action": "switch_tab", "index": 100}),
        ])

    def test_open_numbered_video(self):
        self.assert_commands([
            ("打开 B 站上第三个视频", {"action": "open_video", "site": "bilibili", "number": 3}),
            ("点开网页里的第 2 个视频", {"action": "open_video", "number": 2}),
            ("在已打开的 B站 页面上打开第十一个视频", {
                "action": "open_video", "site": "bilibili", "number": 11}),
            ("帮我点开当前网页上的第二条视频", {"action": "open_video", "number": 2}),
            ("播放第三个视频", {"action": "open_video", "number": 3}),
            ("打开第二个浏览器上第三个视频", {"action": "open_video", "window_index": 2, "number": 3}),
            ("把油管上第５０个视频打开吧", {"action": "open_video", "site": "youtube", "number": 50}),
            ("打开Chrome第二个窗口中YouTube上的第一个视频", {
                "action": "open_video", "site": "youtube", "number": 1, "browser": "chrome", "window_index": 2}),
            ("点开Edge标题为「动画」的窗口里NicoNico的第5个视频", {
                "action": "open_video", "site": "niconico", "number": 5, "browser": "edge", "window_title": "动画"}),
        ])

    def test_english_japanese_korean(self):
        for text in ("Switch to the second tab in Edge", "Edge の 2 番目のタブに切り替えて", "Edge 두 번째 탭으로 전환해 줘"):
            self.assert_commands([(text, {"action": "switch_tab", "browser": "edge", "index": 2})])
        for text in ("Close the Chrome window titled GitHub", "GitHub と書かれた Chrome のウィンドウを閉じて",
                     "제목에 GitHub가 있는 Chrome 창을 닫아 줘"):
            self.assert_commands([(text, {"action": "close_window", "browser": "chrome", "title": "GitHub"})])
        for text in ("Open the third video on YouTube", "YouTube の 3 番目の動画を開いて",
                     "유튜브에서 세 번째 동영상을 열어 줘"):
            self.assert_commands([(text, {"action": "open_video", "site": "youtube", "number": 3})])
        self.assert_commands([
            ("Please close the current browser.", {"action": "close_window"}),
            ("Close tab 3 in Chrome", {"action": "close_tab", "index": 3, "browser": "chrome"}),
            ("Close the tab titled GitHub in Chrome", {"action": "close_tab", "title": "GitHub", "browser": "chrome"}),
            ("現在のタブを閉じて", {"action": "close_tab"}),
            ("현재 브라우저를 닫아 줘", {"action": "close_window"}),
            ("ブラウザを閉じてください", {"action": "close_window"}),
            ("크롬 탭을 닫아 주세요", {"action": "close_tab", "browser": "chrome"}),
        ])

    def test_invalid_browser_requests_do_not_fall_back_to_app_close(self):
        for text in ("关闭所有浏览器标签页", "关闭Chrome和Edge", "不要关闭谷歌浏览器", "关闭浏览器？", "浏览器怎么关闭",
                     "我说的是“关闭浏览器”", "关掉浏览器后会怎样", "「关闭浏览器」", "如果我说关闭浏览器",
                     "关闭浏览器的", "关闭浏览器当前", "关闭Chrome第一个", "打开B站上三个视频",
                     "把关闭浏览器设为快捷键", "关闭浏览器设置", "关闭浏览器然后打开B站", "关闭一个浏览器",
                     "关闭浏览器第0个窗口", "关闭浏览器第101个标签页", "关掉Edge第二个窗口的第0个标签页",
                     "关闭Chrome第一个和第二个窗口", "关闭浏览器第一个的第二个标签页", "关闭其他标签页",
                     "切换到标题为「" + "字" * 121 + "」的标签页", "关闭 Chrome\n窗口", "关闭\u200b浏览器",
                     "打开网站上第几个视频", "打开 B站 第0个视频", "点开第51个视频", "打开B站第三个视频然后关闭浏览器",
                     "Close all Chrome tabs", "Do not close Chrome", "What happens if I close the browser?",
                     "ブラウザを閉じてください？", "크롬 창을 닫아 줘?"):
            with self.subTest(text=text):
                self.assertIsNone(browser_command(text))
                self.assertTrue(browser_intent(text))

    def test_unrelated_commands_remain_available(self):
        for text in ("打开B站", "打开浏览器", "打开 Chrome", "用浏览器打开B站官网", "帮我打开微信",
                     "在浏览器里搜索猫", "搜索关于 Edge 的新闻", "暂停浏览器视频", "关闭微信", "关闭当前窗口", "关闭第二个窗口",
                     "打开文件夹里的第三个视频", "打开D盘视频目录的第2个视频", r"打开D:\视频\第3集.mp4",
                     "打开 YouTube", "Open the browser", "Open YouTube", "Play video", "打开视频文件夹", "", None, 42):
            with self.subTest(text=text):
                self.assertIsNone(browser_command(text))
                self.assertFalse(browser_intent(text))
