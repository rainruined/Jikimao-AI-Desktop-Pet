"""Whole-turn launcher grammar. Use synthetic names and no Windows actions."""

from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from jikimao_server.desktop_controls import commands, launch_intent


class SpokenOpen(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        path = Path(stack.enter_context(TemporaryDirectory())) / "absent.json"
        stack.enter_context(patch.object(commands, "_ALIAS_FILE", path))
        stack.enter_context(patch.object(launch_intent, "_VOICE_FILE", path))

    def expect(self, request, action, value, *, voice=False):
        text = commands.voice_command_text(request) if voice else request
        cmd = commands.website_command(text) or commands.local_command(text)
        self.assertIsNotNone(cmd, request)
        self.assertEqual((cmd.name, cmd.location or cmd.args), (action, value), request)
        self.assertTrue(commands.independent_voice_command(request, watching=True), request)
        self.assertIsNone(launch_intent.requested_site(text), request)
        if action == "open_url":
            self.assertIsNone(commands.local_command(text), request)

    def test_object_markers_polite_requests_and_spoken_only_repairs(self):
        for line, label in (
            ("じゃあキキュとか開けてくれる？", "キキュ"),
            ("キューキュー は 開け ます か", "キューキュー"),
            ("メモ帳を、ちょっと、開いていただけますか？", "メモ帳"),
            ("救急 を 开け て くれ、お願い。", "qq"),
            ("どうしてあげてくれないの？ああ。あのグロく ボット を あげてくれますか", "grokbot"),
        ):
            self.expect(line, "open_app", {"name": label}, voice=True)
        for line in ("救急を開けて", "グロックボットを上げて"):
            self.assertIsNone(commands.app_command(line))

    def test_named_desktop_shortcuts_keep_the_app_route(self):
        for line in (
            "帮我把桌面上那个叫 QQ 的快捷方式打开", "打开桌面上面的QQ快捷方式",
            "デスクトップにあるQQのショートカットを開けますか",
            "open the QQ shortcut on my desktop", "open my desktop shortcut named QQ",
        ):
            self.expect(line, "open_app", {"name": "QQ"})

    def test_pauses_and_description_around_spoken_software_names(self):
        for line in ("帮我打开，那个，Steam，好吗？", "启动那个软件，Steam。",
                     "打开Steam这个游戏", "帮我打开电脑上叫做Steam的那个软件",
                     "Steamっていうソフトを開いて", "Steamってアプリを開いてくれる？"):
            self.expect(line, "open_app", {"name": "Steam"}, voice=True)
        for line in ("不要打开，那个，Steam", "翻译打开，Steam", "打开，Steam，然后打开QQ"):
            self.assertIsNone(commands.local_command(commands.voice_command_text(line)))

    def test_drive_root_and_inverted_request(self):
        for line in ("打开F盘", "请打开 F:", "open drive F", "Open the F drive for me.",
                     "私のPCのエフドライブを開けて", "Fドライブは開けますか"):
            self.expect(line, "open_local_path", "F:\\")
        for line in ("今 開け て くれ ます か ? その F ドライブ の 旅行 日記 。",
                     "開けますか？エフドライブの旅行日記を。", "open F drive 旅行日記"):
            self.expect(line, "open_local_path", r"F:\旅行日記")

    def test_desktop_root_and_files_keep_scope(self):
        for line in ("请打开桌面", "デスクトップを開いてください", "Open my desktop for me"):
            self.expect(line, "open_local_path", "桌面")
        for line in ("打开我桌面上那个叫旅行的文件夹", "デスクトップの旅行フォルダを開いて",
                     "open the 旅行 folder on my desktop"):
            self.expect(line, "open_local_path", r"桌面\旅行")
        self.expect("open my file called trip.pdf on the desktop", "open_local_path", r"桌面\trip.pdf")

    def test_shell_names_and_traditional_launch_tokens(self):
        for name in ("音乐", "文档", "视频", "下载", "照片"):
            self.expect("打开我的" + name, "open_local_path", name)
        self.expect("打开桌面上的音乐", "open_local_path", r"桌面\音乐")
        self.expect("打开桌面上的文件夹视频", "open_local_path", r"桌面\视频")
        self.expect("ダウンロードを開いて", "open_local_path", "ダウンロード")
        self.expect("Open Downloads", "open_local_path", "Downloads")
        self.expect("請幫我打開 F 槽的音樂資料夾", "open_local_path", r"F:\音樂")
        self.expect("請把我桌面上的QQ捷徑打開", "open_app", {"name": "QQ"})
        self.expect("打开我电脑桌面上的应用QQ", "open_app", {"name": "QQ"})
        self.expect("請開啟GPT官網", "open_url", {"url": "https://chatgpt.com/"})
        self.expect(r'請打開檔案 "F:\資料夾\旅遊.png"', "open_local_path", r"F:\資料夾\旅遊.png")

    def test_known_home_directly_and_client_explicitly(self):
        for url, examples in (
            ("https://www.bilibili.com/", (
                "打开b站", "帮我打开B站看看", "打开哔哩哔哩", "open bilibili",
                "ビリビリを開いて", "ビリビリのサイトを開けてくれる？",
                "ビリビリ は 開け ます か ? 開け て もらえます か ? 今 は できますか ?",
            )),
            ("https://chatgpt.com/", (
                "打开GPT", "打开 Chat GPT 官网", "open G P T", "please open ChatGPT",
                "あの、ChatGPTのウェブサイトをなんかい、開けてくれ。",
                "ジーピーティーを開けて", "チャットジーピーティーを開いて",
            )),
        ):
            for line in examples:
                self.expect(line, "open_url", {"url": url})
        for line, name in (("打开B站客户端", "B站"), ("ビリビリのアプリを開けて", "ビリビリ"),
                           ("open the GPT desktop app", "GPT")):
            self.expect(line, "open_app", {"name": name})

    def test_unknown_website_requires_an_explicit_website_marker(self):
        for request, name in (
            ("猫猫，帮我打开任天堂的官网", "任天堂"),
            ("打开网站：云朵", "云朵"),
            ("Open the official website for Blue Sky.", "Blue Sky"),
            ("Please open Blue Sky’s official website.", "Blue Sky"),
            ("任天堂の公式サイトを開いてください", "任天堂"),
        ):
            self.assertEqual(launch_intent.requested_site(request), name)
            self.assertTrue(commands.independent_voice_command(request))
            self.assertIsNone(commands.website_command(request))
            self.assertIsNone(commands.local_command(request))
        for line in ("打开蓝天", "open the official website", "打开一个网站", "open the site",
                     "打开刚才的官网", "open my site", "任天堂のサイトを開かないで",
                     "open https://example.org", "打开网站 https://example.org", "访问 D盘的官网"):
            self.assertIsNone(launch_intent.requested_site(line), line)

    def test_no_extraction_from_reports_negatives_or_multiple_targets(self):
        for line in (
            "救急箱を開けて", "救急車を呼んで", "音量をあげてくれますか", "手を上げて",
            "キキュを開けないで", "QQとSteamを開けて", "QQとかSteamを開けて", "ビリビリは開けますか？やめて。",
            "どちらを開けますか？そのFドライブの旅行", "今開けて？そのファイルを削除して",
            "Fドライブのを開けて", "今日は忙しい。QQを開けて", "ビリビリを開いてって言った",
            "請不要打開GPT", "请打开我的桌面共享", "打开E盘和F盘", "不要打开B站", "打开GPT再打开B站", "帮我翻译打开GPT",
            "don't open the desktop", "open the file on drive E on my desktop",
        ):
            spoken = commands.voice_command_text(line)
            self.assertIsNone(commands.website_command(spoken), line)
            self.assertIsNone(launch_intent.requested_site(spoken), line)
            self.assertIsNone(commands.local_command(spoken), line)
