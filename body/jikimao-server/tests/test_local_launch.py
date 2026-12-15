"""Offline launch and close tests. No actual registry, process, desktop or web access."""
import asyncio
from contextlib import ExitStack, nullcontext
from dataclasses import replace
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

from jikimao_server import companion_desktop as desktop, companion_open as apps
from jikimao_server import companion_tools as tools, tool_policy as policy
from jikimao_server.desktop_controls import commands, launch_intent
from jikimao_server.desktop_controls.policy import Window


class Isolation:
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.root = Path(self.stack.enter_context(TemporaryDirectory()))
        self.stack.enter_context(patch.dict(os.environ, {
            "JIKIMAO_MEMORY_DIR": str(self.root), "JIKIMAO_TOOLS_CONFIG": str(self.root / "base.json"),
        }))
        self.swap(commands, "_ALIAS_FILE", self.root / "folders.local.json")
        self.swap(launch_intent, "_VOICE_FILE", self.root / "spoken.local.json")
        self.swap(policy, "_FILE", self.root / "permission.local.json")
        self.swap(apps, "_LOCAL_CONFIG", self.root / "apps.local.json")
        self.run = self.swap(apps, "_launch", Mock(return_value="已请求启动应用。"))

    def swap(self, module, name, value):
        return self.stack.enter_context(patch.object(module, name, value))


class LaunchGrammar(Isolation, unittest.TestCase):
    def test_owner_requests_are_complete_and_distinct(self):
        for phrase, expected in (
            ("请帮我打开计算器", "计算器"), ("你能不能帮我把 QQ 给我开起来？", "QQ"),
            ("把我的微信打开", "微信"), ("帮我开个记事本", "记事本"),
            ("拜托你打开微信", "微信"), ("帮我打开我电脑上的 QQ 客户端", "QQ"),
            ("麻烦你把桌面上的 Steam 打开吧", "Steam"), ("打开我电脑里安装的 Demo Studio 3", "Demo Studio 3"),
            ("早上好，打开网易云音乐", "网易云音乐"), ("打开「B站」客户端", "B站"),
            ("打开我电脑上的『番剧屋』软件", "番剧屋"), ("启动 Notepad++", "Notepad++"),
            ("Could you launch Steam for me?", "Steam"), ("Open the Calculator app on my PC.", "Calculator"),
            ("please start Visual Studio Code", "Visual Studio Code"), ("开一下Pot Player", "Pot Player"),
            ("私 の パソコン の Q Q を 開け て 。", "QQ"), ("ポット プレイヤー を 起動 して", "ポットプレイヤー"),
            ("メモ帳を開いてください", "メモ帳"), ("ちょっと僕のキューキューをあけて", "キューキュー"),
        ):
            with self.subTest(phrase=phrase):
                cmd = commands.local_command(phrase)
                self.assertIsNotNone(cmd)
                self.assertEqual((cmd.name, cmd.args), ("open_app", {"name": expected}))
                self.assertEqual(tools.offered(phrase), {"open_app"})
                self.assertTrue(commands.independent_voice_command(phrase, watching=True))

    def test_no_apps_from_discussion_web_search_medicine_or_multiple_actions(self):
        for line in (
            "不要打开微信", "我说打开微信", "我刚刚让你打开QQ了吗", "如果打开QQ", "帮我翻译打开QQ",
            "打开 QQ 然后发消息", "明天帮我打开 QQ", "打开QQ和微信", "开个玩笑", "开心吗",
            "我不想打开计算器", "你能打开软件吗", "我刚刚说的是什么", "打开网页", "打开 GitHub",
            "打开 https://example.invalid/a", r"打开 E:\Demo.exe", "打开桌面上的QQ.lnk", "打开 QQ --help",
            "打开屏幕", "打开看屏幕", "打开摄像头", "给我打开哔哩哔哩网站", "在B站搜番剧",
            "打开E盘的番剧屋文件夹", "请把这个软件打开", "打开我上次说的应用", "翻译：QQを開けて",
            "救急", "救急車を呼んで", "救急箱を開けて", "救急を開けて", "ちょっと僕の救急あけで",
            "QQを開けないで", "QQを開いてって言った", "open Steam and then Chrome",
            "do not open Firefox", "open https://example.com", "open it", "open the website",
        ):
            with self.subTest(line=line):
                self.assertIsNone(commands.app_command(line))

    def test_unresolved_launch_does_not_turn_into_a_web_search(self):
        for text in ("救急箱を開けて", "QQを開けないで", "明天打开QQ", "打开QQ然后发消息", "打开QQ和微信",
                     "我说打开QQ", "开个玩笑", "打开手机上的QQ", "打开我的电脑", "你能打开软件吗",
                     "open Steam and then Chrome", "打开上次说的那个软件"):
            with self.subTest(text=text):
                self.assertFalse(tools.offered(text) & tools.OPEN)
        for text in ("打开网页", "打开 GitHub", "open the website", "打开 https://example.invalid", "打开 B站搜猫"):
            with self.subTest(text=text), tools.owner_turn(NS(mcp_client=NS()), text, True):
                names = tools._current.get().names
                self.assertIn("search_web", names)
                self.assertNotIn("open_app", names)
        self.assertIn("show_last_image", tools.offered("打开你刚才画的那张图"))

    def test_file_or_folder_prefix_before_a_full_path(self):
        for raw, path, directory in (
            (r'帮我打开这个文件 “D:\视频\第 1 集.mkv”', r"D:\视频\第 1 集.mkv", False),
            (r'打开文件夹：E:\番剧屋', r"E:\番剧屋", True),
            (r'open the file "F:\demo 2.pdf"', r"F:\demo 2.pdf", False),
            (r'请打开目录 F 盘的番剧屋', r"F:\番剧屋", True),
        ):
            command = commands.local_command(raw)
            self.assertEqual((command.name, command.location, command.folder), ("open_local_path", path, directory))

    def test_home_pages_are_local_only_for_explicit_open_requests(self):
        for phrase in ("じゃ、GPTのウェブサイトを開いて。", "打开 ChatGPT 官网", "open the ChatGPT website"):
            self.assertIsNone(commands.app_command(phrase))
            with tools.owner_turn(NS(mcp_client=(client := NS())), phrase, True):
                answer = asyncio.run(tools.direct_local_action(client))
                self.assertTrue(answer)
                self.assertIsNone(asyncio.run(tools.direct_local_action(client)))
            self.run.assert_called_once_with(True, "https://chatgpt.com/", "网站 chatgpt.com")
            self.run.reset_mock()
        for phrase in ("别打开GPT", "打开GPT客户端", "如何打开GPT", "打开 GPT 并发消息",
                       "GPTのウェブサイトを開いてって言った", "open chatgpt.com.evil"):
            self.assertIsNone(commands.website_command(phrase))

    def test_drive_reading_and_speech_repairs_are_not_general_action_verbs(self):
        commands._ALIAS_FILE.write_text('{"folders":{"番剧屋":["番劇屋"],"番剧屋bt":[]}}', encoding="utf8")
        launch_intent._VOICE_FILE.write_text('{"drive_folders":{"別画面":"番剧屋"}}', encoding="utf8")
        for raw, path, folder in (
            ("私 の あの イードライブ の 別 画面 を 上げ て", r"E:\番剧屋", True),
            ("いや、いい トライブ の 別 画面 を開け て くれよ。", r"E:\番剧屋", True),
            ("えっと、ディードライブの番劇屋を開けてください", r"D:\番剧屋", True),
            ("イードライブの番剧屋btを開けて", r"E:\番剧屋bt", True),
            ("Ｆドライブの「字幕.txt」を開いて", r"F:\字幕.txt", False),
        ):
            self.assertTrue(commands.independent_voice_command(raw))
            cmd = commands.local_command(commands.voice_command_text(raw))
            self.assertEqual((cmd.name, cmd.location, cmd.folder), ("open_local_path", path, folder))
        for raw in ("イードライブの音量を上げて", "別画面を上げて", "別画面の音を上げて",
                    "イードライブの別画面を上げてって言った", "イードライブの別画面を開けないで"):
            self.assertEqual(commands.voice_command_text(raw), raw)
            self.assertIsNone(commands.location_command(raw))
        self.assertIsNone(commands.local_command("イードライブの別画面を上げて"))

    def test_spoken_names_are_exact_scoped_and_do_not_override_an_explicit_drive(self):
        commands._ALIAS_FILE.write_text('{"folders":{"番剧屋":[],"番剧屋bt":[]}}', encoding="utf8")
        launch_intent._VOICE_FILE.write_text(json.dumps({
            "computer_folders":{"仮三面":"番剧屋"}, "drive_folders":{"別画面":"番剧屋"},
            "app_request_sha256":{sha256("ちょっと僕の救急あけで".encode("utf-8")).hexdigest():"QQ"},
        }), encoding="utf8")
        for raw, wanted in (
            ("私 の パソコン の 仮 三 面 を 開け て 。", "番剧屋"),
            ("ちがいます。その私のFドライブのあの別画面を打つだよ。", "F:\\番剧屋"),
            ("E ドライブ の 番劇 フォルダー を 開いて", "E:\\番劇"),
            ("番剧屋btを開けて", "番剧屋bt"),
        ):
            command = commands.local_command(commands.voice_command_text(raw))
            self.assertEqual((command.name, command.location, command.folder), ("open_local_path", wanted, True))
        for line in ("別画面を開けて", "私のパソコンの別画面を開けて", "仮三面を開けて", "救急",
                     "僕の救急あけで", "ちょっと僕の救急箱あけで", "ちょっと僕の救急あけでって",
                     "開けないで", "Fドライブの別画面を打つだよ"):
            self.assertEqual(commands.voice_command_text(line), line)
        line = "ちょっと 僕 の 救急 あけ で 。"
        self.assertIsNone(commands.local_command(line))
        self.assertEqual(commands.local_command(commands.voice_command_text(line)).args, {"name":"QQ"})

    def test_registered_names_and_aliases_come_from_one_approved_source(self):
        installed = self.swap(apps, "_installed", Mock(return_value=r"D:\Dummy\App.exe"))
        self.swap(apps, "_executable", Mock(side_effect=lambda path: path))
        for name in ("Calculator", "電卓", "メモ帳", "Snipping Tool", "ペイント"):
            self.assertTrue(apps._resolve_app(apps._key(name), apps._APPS))
        installed.assert_not_called()
        for name, alias in (("ポットプレイヤー", "potplayer"), ("キューキュー", "qq"), ("スチーム", "steam")):
            self.assertTrue(apps._resolve_app(apps._key(name), apps._APPS))
            self.assertIn(alias, installed.call_args.args[0])
        self.run.assert_not_called()

    def test_japanese_iteration_and_a_clipped_vowel_need_a_unique_enrolled_drive_folder(self):
        commands._ALIAS_FILE.write_text('{"folders":{"星花美美馆":[],"星花美美馆bt":[]}}', encoding="utf8")
        for label in ("兴ァ美々", "兴花美名"):
            line = "いいドライブの" + label + "を開けて。"
            spoken = commands.voice_command_text(line)
            self.assertEqual(commands.location_command(spoken).location, r"E:\星花美美馆")
            self.assertIsNone(commands.local_command(line))
        for line in ("いいドライブの兴ァ美々btを開けて", "いいドライブの兴ァ美々を開けないで",
                     "いいドライブの兴ァ春々を開けて", "兴ァ美々を開けて"):
            self.assertEqual(commands.voice_command_text(line), line)
        commands._ALIAS_FILE.write_text('{"folders":{"星花美美馆":[],"星花美美屋":[]}}', encoding="utf8")
        line = "いいドライブの兴ァ美々を開けて。"
        self.assertEqual(commands.voice_command_text(line), line)

    def test_registry_uses_both_views_without_running_uninstallers_or_helper_icons(self):
        def subkey(hive, key, reserved, access):
            if hive in ("CU", "LM"):
                return nullcontext(("root", access))
            return nullcontext(("item", hive[1]))

        reg = NS(HKEY_CURRENT_USER="CU", HKEY_LOCAL_MACHINE="LM", KEY_READ=4, KEY_WOW64_64KEY=1,
                 KEY_WOW64_32KEY=2, REG_SZ=1, REG_EXPAND_SZ=2, OpenKey=subkey, QueryInfoKey=lambda k:(1,),
                 EnumKey=lambda root, i:"Demo.exe" if root[1]==6 else "Ignored.exe")

        def value(key, field):
            self.assertIn(field, (None, "DisplayIcon", "DisplayName"))
            if field=="DisplayName":
                return "Demo", 1
            if field=="DisplayIcon":
                return (r'"D:\Dummy\helper.exe",0' if key[1]==5 else r'"D:\Dummy\Demo.exe",-2'), 1
            return r'"D:\Dummy\Demo.exe" ', 1

        reg.QueryValueEx = value
        with patch.dict(sys.modules, winreg=reg), patch.object(apps, "_executable", side_effect=lambda x:x):
            for icons in (False, True):
                paths = list(apps._registry_apps({"demo"}, icons=icons))
                self.assertEqual(paths, [r"D:\Dummy\Demo.exe"] * 2)
                self.assertEqual(apps._unique(paths), paths[0])
        self.run.assert_not_called()

    def test_desktop_shortcuts_are_nonrecursive_and_cannot_masquerade_as_another_app(self):
        folders = ["do-not-visit"]
        root = self.root / "Desktop"
        fake = [(str(root), folders, ["QQ.lnk", "QQ.exe", "QQ.bat", "other.lnk"])]
        with patch.object(apps, "_launcher_roots", return_value=[(root, False)]), \
             patch.object(apps.os, "walk", return_value=fake), \
             patch.object(apps.Path, "lstat", return_value=NS(st_file_attributes=0)), \
             patch.object(apps, "_executable", return_value=r"D:\Fake\Other.exe") as resolve:
            self.assertEqual(list(apps._link_apps({"qq"})), [])
            self.assertEqual(folders, [])
            resolve.assert_called_once_with(str(root / "QQ.lnk"))
            resolve.return_value = r"D:\Fake\QQ.exe"
            self.assertEqual(list(apps._link_apps({"qq"})), [resolve.return_value])
        self.run.assert_not_called()

    def test_different_verified_targets_do_not_race_to_launch(self):
        with self.assertRaises(apps._AmbiguousApp):
            apps._unique([r"D:\One\Demo.exe", r"D:\Two\Demo.exe"])
        with patch.object(apps, "_resolve_app", side_effect=apps._AmbiguousApp):
            self.assertIn("多个应用", apps.DesktopActions().open_app("Demo", turn=1))
        self.run.assert_not_called()


def sample_window(exe="QQ", kind="QQWindow", title="测试"):
    return Window(99, 51, "one", "D:\\Fake\\" + exe + ".exe", title, kind, 7, "Frame",
                  (0, 0, 90, 80), (120, 100), protected=False)


class ExplicitActions(Isolation, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        super().setUp()
        self.client = NS()
        self.ctx = NS(mcp_client=self.client)
        self.device = Mock()
        self.device.current.return_value = sample_window()
        self.swap(desktop, "_device", Mock(return_value=nullcontext(self.device)))
        self.resolve = self.swap(apps, "_resolve_app", Mock(return_value=r"D:\Fake\Demo.exe"))

    def turn(self, text, enabled=True, **kwargs):
        return tools.owner_turn(self.ctx, text, enabled, **kwargs)

    async def direct(self, text, **kwargs):
        with self.turn(text, **kwargs):
            return await tools.direct_local_action(self.client)

    async def test_enabled_window_control_uses_real_device_boundary_and_only_normal_close(self):
        self.assertIn("未开启", (await self.direct("关掉 QQ"))[1])
        self.device.close.assert_not_called()
        policy._FILE.write_text('{"windows":true}', encoding="utf8")
        for phrase, exe, kind in (("关掉 QQ", "QQ", "QQWindow"), ("把微信关掉", "Weixin", "WeChatMainWnd"),
                                  ("close Notepad", "notepad", "Notepad"),
                                  ("ポット プレイヤー を 閉め て 。", "PotPlayerMini64", "PotPlayer64")):
            with self.subTest(phrase=phrase):
                self.device.current.return_value = sample_window(exe, kind)
                reply = await self.direct(phrase)
                self.assertIn("已请求关闭", reply[1])
                self.device.close.assert_called_once()
                self.assertFalse(self.device.close.call_args.kwargs["force"])
                self.device.close.reset_mock()
        self.device.combo.assert_not_called()
        self.run.assert_not_called()

    async def test_wrong_executable_wrong_class_title_spoof_or_lost_focus_cannot_close(self):
        policy._FILE.write_text('{"windows":true}', encoding="utf8")
        for candidate in (sample_window("QQ", title="PotPlayer"),
                          sample_window("PotPlayerMini64", kind="NotPotPlayer"), sample_window("notepad")):
            self.device.current.return_value = candidate
            self.assertNotIn("已请求关闭", (await self.direct("关闭PotPlayer"))[1])
        before = sample_window()
        self.device.current.side_effect = [before, replace(before, hwnd=9)]
        self.assertIn("前台", (await self.direct("关闭 QQ"))[1])
        self.device.close.assert_not_called()
        self.run.assert_not_called()

    async def test_model_cannot_replace_the_requested_app_or_force_close(self):
        policy._FILE.write_text('{"windows":true}', encoding="utf8")
        for text, name, args in (
            ("打开 QQ", "open_app", {"name":"微信"}), ("请打开网页", "open_app", {"name":"QQ"}),
            ("打开微信", "open_url", {"url":"https://example.invalid"}),
            ("打开 QQ", "search_web", {"query":"QQ"}),
            ("关掉 QQ", "close_app", {"name":"微信"}), ("关闭PotPlayer", "close_app", {"name":"QQ"}),
            ("关闭PotPlayer", "close_app", {"name":"PotPlayer", "force":True}),
        ):
            with self.turn(text):
                result = await tools.invoke(self.client, name, args)
                self.assertEqual(result["content_items"][0]["type"], "error")
        self.device.close.assert_not_called()
        self.resolve.assert_not_called()
        self.run.assert_not_called()

    async def test_cancelling_or_superseding_discovery_never_opens_the_late_result(self):
        for cancel in (False, True):
            started, go, finished = Event(), Event(), Event()

            def wait_for_lookup(key, configured):
                started.set()
                go.wait(3)
                finished.set()
                return r"D:\Fake\QQ.exe"

            self.resolve.side_effect = wait_for_lookup
            with self.turn("请打开 QQ"):
                task = asyncio.create_task(tools.direct_local_action(self.client))
                self.assertTrue(await asyncio.to_thread(started.wait, 2))
                if cancel:
                    task.cancel()
                    with self.assertRaises(asyncio.CancelledError):
                        await task
                else:
                    with self.turn("新的请求"):
                        go.set()
                        self.assertIn("已变化", (await task)[1])
                go.set()
                self.assertTrue(await asyncio.to_thread(finished.wait, 2))
        self.run.assert_not_called()

    async def test_generic_launcher_remains_current_owner_only_and_does_not_need_window_control(self):
        self.assertFalse(policy.permissions().windows)
        for options in ({"enabled":False}, {"attached":True}):
            self.assertIsNone(await self.direct("打开 QQ", **options))
        self.run.assert_not_called()
        with self.turn("帮我打开桌面上的 Demo", watching=True):
            self.assertIsNone(await tools.direct_local_action(NS()))
            reply = await tools.direct_local_action(self.client)
            self.assertIn("起動", reply[0])
            self.assertIn("启动", reply[1])
            self.assertIsNone(await tools.direct_local_action(self.client))
        self.run.assert_called_once_with(False, r"D:\Fake\Demo.exe", "应用「Demo」")
        self.device.current.assert_not_called()
