"""Offline shortcuts and Windows transport tests. Never manipulate a real application."""
import asyncio
from contextlib import ExitStack, nullcontext
import ctypes as c
from pathlib import Path, PureWindowsPath
import os
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace as NS
import unittest
from unittest.mock import AsyncMock, Mock, patch

from jikimao_server import companion_desktop as desktop, companion_tools as tools, tool_policy as policy
from jikimao_server.companion_open import ActionFailure
from jikimao_server.desktop_controls import commands, locations, smtc, transport
from jikimao_server.desktop_controls.policy import Refused, validate
from jikimao_server.memory_scope import bind_role


class FolderFixture(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        local = Path(stack.enter_context(TemporaryDirectory())) / "aliases.local.json"
        local.write_text('{"folders":{"番剧屋":["番句屋"],"番剧屋bt":["番句屋bt"]}}', encoding="utf-8")
        stack.enter_context(patch.object(commands, "_ALIAS_FILE", local))


class Recognize(FolderFixture):
    def test_exact_location_spelling_and_no_model_args(self):
        expected = r"E:\番剧屋"
        for text in (
            "打开E盘的番剧屋", "猫猫，帮我打开 E 盘那个番剧屋！",
            "打开 E 盘的「番剧屋」文件夹", "请把E盘里的番剧屋打开",
            "帮 我 打 开 E 盘 的 番 剧 屋", "帮我开一下 E 盘下的“番剧屋”",
            r'打开 "E:\番剧屋"', "打开 e:/番剧屋",
        ):
            with self.subTest(text=text):
                command = commands.location_command(text)
                self.assertEqual(command.args, {})
                self.assertEqual(PureWindowsPath(command.location), PureWindowsPath(expected))
                self.assertEqual(tools.offered(text), {"open_local_path"})
        for text in ("打开番剧屋", "把我的番剧屋打开"):
            command = commands.location_command(text)
            self.assertEqual(command.location, "番剧屋")
            self.assertTrue(command.folder)
        self.assertEqual(commands.location_command("打开 E 盘的番剧屋 b t").location, expected + "bt")
        self.assertEqual(commands.location_command("打开E盘的番剧屋里的第1集.mkv").location,
                         expected + "\\第1集.mkv")
        self.assertEqual(commands.location_command(r"打开 D:\My Shows\A B 01.mp4").location,
                         r"D:\My Shows\A B 01.mp4")
        schema = next(tool.inputSchema for tool in tools.catalog() if tool.name == "open_local_path")
        self.assertEqual(schema["properties"], {})
        self.assertFalse(schema["additionalProperties"])

    def test_aliases_are_local_exact_and_only_correct_speech(self):
        for phrase in ("帮我打开 E 盘那个番剧屋", "把我的番剧屋打开", "打　开　番　剧　屋"):
            self.assertEqual(tools.offered(phrase), {"open_local_path"})
        for phrase, expected in (("打开番句屋", "番剧屋"), ("把我的番句屋打开", "番剧屋"),
                                 ("打开一盘那个番句屋 b t", r"E:\番剧屋bt"),
                                 ("打开 D 盘的「番句屋」文件夹", r"D:\番剧屋")):
            fixed = commands.voice_command_text(phrase)
            self.assertEqual(commands.location_command(fixed).location, expected)
        typed = commands.location_command("打开番句屋")
        self.assertEqual(typed.location, "番句屋")
        self.assertTrue(typed.fuzzy)
        self.assertFalse(typed.spoken)
        self.assertEqual(commands.location_command("打开E盘的番句屋").location, r"E:\番句屋")
        for phrase in ("打开番句屋软件", "打开番句屋b", "打开一盘的番句屋里的片头.mp4",
                       r"打开 E:\番句屋", "别打开番句屋", "打开 https://example.invalid/番句屋"):
            self.assertEqual(commands.voice_command_text(phrase), phrase)
        for phrase in ("打开浏览器", "打开 PotPlayer", "打开 https://example.invalid/番剧屋"):
            self.assertIsNone(commands.location_command(phrase))
            self.assertIn("open_app", tools.offered(phrase))
        commands._ALIAS_FILE.unlink()
        self.assertIsNone(commands.location_command("打开番剧屋"))
        self.assertEqual(commands.location_command("打开我的临时目录文件夹").location, "临时目录")
        self.assertEqual(commands.location_command("打开 F 盘里的普通目录名").location, r"F:\普通目录名")

    def test_bad_alias_files_cannot_inject_paths_or_choose_a_collision(self):
        for content in ("{", "[]", '{"folders":[]}', '{"folders":{"番剧屋":"other"}}',
                        '{"folders":{"../other":["番剧屋"]}}', '{"folders":{"D:/dir":["番剧屋"]}}',
                        '{"folders":{"电影":["番剧屋"], "音乐":["番剧屋"]}}'):
            commands._ALIAS_FILE.write_text(content, encoding="utf-8")
            self.assertEqual(commands._folder_aliases(spoken=True), {})
            self.assertIsNone(commands.location_command("打开番剧屋"))
            self.assertEqual(commands.voice_command_text("打开一盘番剧屋"), "打开一盘番剧屋")

    def test_no_open_in_quoted_future_negative_or_history_requests(self):
        for line in (
            "别打开E盘的番剧屋", "不要把我的番剧屋文件夹打开", "等会再打开E盘的番剧屋",
            "她说打开E盘的番剧屋", "把我的番剧屋打开了吗", "“打开E盘的番剧屋”",
            "翻译：打开E盘的番剧屋", "打开E盘的番剧屋，然后删除", "打开E盘的番剧屋或者B站",
            "屏幕上说打开E盘的番剧屋", "如何打开E盘的番剧屋", "上次我叫你打开E盘的番剧屋吗？",
            "打开E盘的", "原文是“打开番剧屋”", "如果我说打开D盘的照片呢", "打开 D盘\n再打开其他文件",
            "打开 " + r"\\server\folder", "打开 file:///D:/file.mp4", "打开 //host/path",
        ):
            with self.subTest(line=line):
                self.assertIsNone(commands.location_command(line))
                self.assertFalse(tools.offered(line) & (tools.OPEN | {"open_local_path"}))
        for line in ("打开 https://example.invalid", "打开记事本", "打开浏览器", "open http://example.org/path"):
            self.assertIn("open_app", tools.offered(line), line)

    def test_precise_media_targets_directions_and_units(self):
        for line, action, seconds, app in (
            ("暂 停 一 下", "pause", 0, ""), ("小猫，先暂停一下视频", "pause", 0, ""),
            ("暂停 PotPlayer", "pause", 0, "potplayer"), ("暂停一下浏览器里的视频", "pause", 0, "browser"),
            ("继续播放", "play", 0, ""), ("接着放", "play", 0, ""),
            ("PotPlayer继续", "play", 0, "potplayer"), ("让浏览器继续播放", "play", 0, "browser"),
            ("快进", "seek_forward", 5, ""), ("快退一下", "seek_backward", 5, ""),
            ("快进15秒", "seek_forward", 15, ""), ("把视频往前跳十秒", "seek_forward", 10, ""),
            ("向后跳15秒", "seek_backward", 15, ""), ("往回跳两分钟", "seek_backward", 120, ""),
            ("把 PotPlayer 的视频快进一分三十秒", "seek_forward", 90, "potplayer"),
            ("请你把 Edge 浏览器里的视频快退 20 秒", "seek_backward", 20, "edge"),
            ("Chrome 视频往回退 10 秒", "seek_backward", 10, "chrome"),
            ("跳到2分03秒", "seek_to", 123, ""), ("跳转到零秒", "seek_to", 0, ""),
            ("浏览器快进十秒", "seek_forward", 10, "browser"), ("下一集", "next", 0, ""),
            ("播放上一集", "prev", 0, ""), ("下一首", "next", 0, ""),
            ("帮我把声音调大", "volume_up", 0, ""), ("降低音量", "volume_down", 0, ""),
            ("please pause the video", "pause", 0, ""), ("rewind 30 seconds", "seek_backward", 30, ""),
            ("動画を一時停止して", "pause", 0, ""), ("再生して", "play", 0, ""),
            ("10秒進めて", "seek_forward", 10, ""), ("10秒戻して", "seek_backward", 10, ""),
        ):
            with self.subTest(line=line):
                command = commands.media_command(line)
                self.assertIsNotNone(command)
                args = command.args
                self.assertEqual((args["action"], args.get("seconds", 0), args.get("target", "")),
                                 (action, seconds, app))
                self.assertEqual(policy.media_targets(line), {action})
        self.assertEqual(commands.media_command("音量调低两格").args, {"action": "volume_down", "steps": 2})

    def test_no_side_effect_on_incomplete_discussion_or_compound_turns(self):
        for line in (
            "继续", "继续讲", "暂停了", "不准播放", "暂停了吗", "为什么要快进", "他说暂停一下", "我刚才暂停了动画",
            "暂停一起看", "暂停看屏", "看屏幕", "我想看下一集的评价", "暂停后继续播放", "前进", "按一下",
            "快进1小时", "快退-5秒", "快进1.5秒", "快退零秒", "快进9999秒", "快进十十秒",
            "把浏览器和PotPlayer都暂停", "暂停或者快进十秒", "翻译“暂停”", "她说一時停止して", "press Alt+F4",
            "按下", "按Win+R", "不要按下回车", "按回车然后输入确认", "聊一聊 Ctrl+C 快捷键",
            "假如我让你按空格", "他叫我按Ctrl+C", "按下键盘的删除键", "按一下 Ctrl+S 再按回车", "按鼠标左键",
        ):
            with self.subTest(line=line):
                self.assertIsNone(commands.local_command(line))
                self.assertFalse(policy.candidates(line) & {"press_hotkey", "media_control"})
        self.assertEqual(commands.media_command("继续", resume=True).args, {"action": "play"})

    def test_single_allowed_keyboard_shortcuts_only(self):
        for phrase, name in (
            ("按一下空格键", "space"), ("帮我按下右方向键", "right"), ("按向左", "left"),
            ("按一下 Tab", "tab"), ("请按回车", "enter"), ("按一下 CTRL + C", "ctrl+c"),
            ("按ctrl加v", "ctrl+v"), ("按 Ctrl 回车", "ctrl+enter"), ("按一下ESC", "esc"),
            ("スペースキーを押して", "space"), ("press ctrl+f", "ctrl+f"),
        ):
            with self.subTest(phrase=phrase):
                self.assertEqual(commands.keyboard_command(phrase).args, {"keys": name})
        for phrase, value in (("输入“今天 有空吗？”", "今天 有空吗？"), ("输入今天真好！", "今天真好！")):
            self.assertEqual(commands.keyboard_command(phrase).args, {"text": value})


class SafeLocations(FolderFixture):
    def test_invalid_targets_never_reach_a_drive_or_shell(self):
        for raw in (
            r"\\server\share", r"\\?\C:\folder", "file:///C:/abc", "C:relative", r"D:\x\..\y",
            r"E:\.\z", r"E:\.git\config", r"E:\CON.txt", r"E:\COM1", r"E:\a.mp4:cmd", r"E:\a" + "\u202e" + "txt",
            r"D:\test. \clip.mp4", r"C:\Windows", r"D:\Sandbox\fixture\.ssh", r"E:\clip.lnk", r"E:\show.url",
            r"D:\PowerShell.exe", r"D:\payload.cmd", r"D:\x\evil.vbs", r"D:\*.mp4", r"E:\name~1",
            r"E:\folder\\movie.mkv", r"D:\appdata\notes.txt", r"E:\password.txt", r"D:\credentials",
        ):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                locations._parts(commands.LocalCommand("open_local_path", location=raw))

    @unittest.skipUnless(os.name == "nt", "Windows path metadata")
    def test_allow_only_exact_existing_folder_or_data_file_in_synthetic_directory(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "番剧屋").mkdir()
            (root / "番剧屋bt").mkdir()
            with patch.object(locations.os, "startfile") as launch, patch.object(locations, "_roots", return_value=[root.anchor]):
                def run(path, active=lambda: True):
                    return locations.open_location(commands.LocalCommand("open_local_path", location=str(path)), active)

                self.assertNotIsInstance(run(root / "番剧屋"), ActionFailure)
                launch.assert_called_once_with(str(root / "番剧屋"), "open")
                launch.reset_mock()
                for filename in ("sample 01.mkv", "text note.txt", "movie.mp4", "audio.flac", "image.png", "paper.pdf"):
                    destination = root / filename
                    destination.touch()
                    self.assertNotIsInstance(run(destination), ActionFailure)
                    launch.assert_called_once_with(str(destination), "open")
                    launch.reset_mock()
                for filename in ("unknown", "page.html", "file.dll", "script.py", "track.m3u", "sheet.xlsm", "run.ps1"):
                    destination = root / filename
                    destination.touch()
                    self.assertIsInstance(run(destination), ActionFailure)
                self.assertIsInstance(run(root / "番剧"), ActionFailure)
                self.assertIsInstance(run(root / "番剧屋", Mock(side_effect=[True, True, False])), ActionFailure)
                launch.assert_not_called()

    def test_ambiguity_replacement_or_junction_cancels(self):
        label = commands.location_command("打开番剧屋")
        first = (PureWindowsPath(r"E:\番剧屋"), True, 3, 991)
        second = (*first[:3], 992)
        with patch.object(locations, "os", NS(name="nt", startfile=Mock())) as system, \
             patch.object(locations, "_roots", return_value=["D:\\", "E:\\"]) as roots, \
             patch.object(locations, "_candidate", side_effect=[first, second]) as resolve:
            self.assertIn("多个盘", locations.open_location(label, lambda: True))
            roots.return_value = ["E:\\"]
            resolve.side_effect = [first, second]
            self.assertIn("已变化", locations.open_location(label, lambda: True))
            system.startfile.assert_not_called()
            resolve.side_effect = [first, first]
            self.assertNotIsInstance(locations.open_location(label, lambda: True), ActionFailure)
            system.startfile.assert_called_once_with(str(first[0]), "open")
        with patch.object(locations, "Path") as paths:
            paths.return_value.lstat.return_value = NS(st_mode=0o040700, st_file_attributes=0x400)
            with self.assertRaises(ValueError):
                locations._candidate("E:\\", ["linked", "clip.mp4"], False)
            paths.return_value.__truediv__.assert_not_called()


class LocalTurns(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.device = stack.enter_context(patch.object(desktop, "invoke", AsyncMock(return_value="已请求暂停。")))
        self.open = stack.enter_context(patch.object(locations, "open_location", return_value="已请求打开文件夹。"))
        self.token = stack.enter_context(patch.object(desktop, "target_token", return_value="a" * 64))
        self.options = policy.Permissions()
        stack.enter_context(patch.object(policy, "permissions", return_value=self.options))
        self.client = NS()
        self.ctx = NS(mcp_client=self.client)

    def turn(self, text, enabled=True, **options):
        return tools.owner_turn(self.ctx, text, enabled, **options)

    async def test_location_no_client_injection_single_use_and_current_owner_only(self):
        for enabled in (False, True):
            with self.turn("请帮我打开E盘的番剧屋", enabled):
                self.assertIsNone(await tools.direct_local_action(NS()))
                with bind_role("other"):
                    self.assertIsNone(await tools.direct_local_action(self.client))
                result = await tools.invoke(self.client, "open_local_path", {"path": r"E:\new"})
                self.assertEqual(result["content_items"][0]["type"], "error")
                pair = await tools.direct_local_action(self.client)
                if not enabled:
                    self.assertIsNone(pair)
                    continue
                self.assertIn("フォルダー", pair[0])
                self.assertIn("文件夹", pair[1])
                self.assertNotIn("番剧", "".join(pair))
                self.assertIsNone(await tools.direct_local_action(self.client))
                self.assertEqual((await tools.invoke(self.client, "open_app", {"name": "计算器"}))["content_items"][0]["type"], "error")
                self.assertEqual(self.open.call_args.args[0].location, r"E:\番剧屋")
                self.assertTrue(self.open.call_args.args[1]() is False)  # Worker has finished.
        self.open.assert_called_once()
        self.assertIsNone(await tools.direct_local_action(self.client))
        self.device.assert_not_awaited()

    async def test_cancel_stops_pending_local_open_even_before_exit_from_turn(self):
        pending, proceed, ended = Event(), Event(), Event()
        checks = []

        def hold(command, allowed):
            checks.append(allowed())
            pending.set()
            proceed.wait(3)
            checks.append(allowed())
            ended.set()
            return ActionFailure("已停止。")

        self.open.side_effect = hold
        with self.turn("打开E盘的番剧屋"):
            task = asyncio.create_task(tools.direct_local_action(self.client))
            self.assertTrue(await asyncio.to_thread(pending.wait, 2))
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
            proceed.set()
            self.assertTrue(await asyncio.to_thread(ended.wait, 2))
        self.assertEqual(checks, [True, False])

    async def test_no_media_switch_toggle_inversion_target_or_seek_override(self):
        for line, forged in (
            ("暂停", {"action": "play"}), ("帮我暂停视频", {"action": "play_pause"}),
            ("继续播放", {"action": "pause"}), ("暂停 PotPlayer", {"action": "pause", "target": "chrome"}),
            ("快进10秒", {"action": "seek_forward", "seconds": 20}),
            ("快退10秒", {"action": "seek_forward", "seconds": 10}),
            ("把声音调大", {"action": "volume_up", "steps": 10}),
        ):
            with self.subTest(line=line), self.turn(line):
                out = await tools.invoke(self.client, "media_control", forged)
                self.assertEqual(out["content_items"][0]["type"], "error")
        self.device.assert_not_awaited()
        with self.turn("暂停PotPlayer"):
            await tools.invoke(self.client, "media_control", {"action": "pause"})
        self.assertEqual(self.device.await_args.args[1]["target"], "potplayer")
        self.assertEqual(self.device.await_args.kwargs["api_key"], "")

    async def test_pause_resume_owner_audio_and_watch_context(self):
        with self.turn("继续"):
            self.assertIsNone(await tools.direct_local_action(self.client))
        with self.turn("暂停一下", audio=True, watching=True):
            ja, zh = await tools.direct_local_action(self.client)
            self.assertIn("一時停止", ja)
            self.assertIn("暂停", zh)
            self.assertIsNone(await tools.direct_local_action(self.client))
            self.assertTrue(self.device.await_args.kwargs["still_allowed"]())
        self.assertFalse(self.device.await_args.kwargs["still_allowed"]())
        with self.turn("继续"):
            self.assertIsNotNone(await tools.direct_local_action(self.client))
            self.assertEqual(self.device.await_args.args[1]["action"], "play")
        with self.turn("继续"):
            self.assertIsNone(await tools.direct_local_action(self.client))
        with self.turn("继续", watching=True):
            self.assertIsNotNone(await tools.direct_local_action(self.client))
        with self.turn("暂停一起看", watching=True):
            self.assertIsNone(await tools.direct_local_action(self.client))
        with self.turn("暂停", enabled=False):
            self.assertIsNone(await tools.direct_local_action(self.client))
        self.assertEqual(self.device.await_count, 3)

    async def test_disabled_changed_or_stale_requests_never_dispatch(self):
        for line in ("按一下回车", "输入今天真好"):
            with self.turn(line):
                ja, zh = await tools.direct_local_action(self.client)
                self.assertIn("キーボード", ja)
                self.assertIn("键盘", zh)
        self.token.assert_not_called()
        with self.turn("暂停"):
            self.options.media = False
            self.assertIn("关闭", (await tools.direct_local_action(self.client))[1])
        with self.turn("暂停"):
            self.assertIn("关闭", (await tools.direct_local_action(self.client))[1])
        self.options.keyboard = True
        with self.turn("按一下Ctrl+C"):
            self.token.return_value = "b" * 64
            self.assertIn("前台", (await tools.direct_local_action(self.client))[1])
        with self.turn("按一下空格"):
            with self.turn("另一轮"):
                pass
            self.assertIsNone(await tools.direct_local_action(self.client))
        with self.turn("输入“早上好”"):
            result = await tools.invoke(self.client, "type_text", {"text": "早上"})
            self.assertEqual(result["content_items"][0]["type"], "error")
        self.device.assert_not_awaited()

    async def test_keyboard_permission_enabled_and_honest_failure(self):
        self.options.keyboard = True
        self.device.return_value = "已按下指定快捷键。"
        with self.turn("按一下 Ctrl+C"):
            self.assertIn("キー", (await tools.direct_local_action(self.client))[0])
        self.assertEqual(self.device.await_args.args[1]["keys"], "ctrl+c")
        self.assertEqual(self.device.await_args.kwargs["expected_token"], "a" * 64)
        self.device.return_value = ActionFailure("有多个播放会话，请指定播放器。")
        with self.turn("暂停一下"):
            ja, zh = await tools.direct_local_action(self.client)
            self.assertIn("どの", ja)
            self.assertIn("指定", zh)
        with self.turn("继续"):
            self.assertIsNone(await tools.direct_local_action(self.client))


class TargetedTransport(unittest.TestCase):
    def player(self, source="Chrome", state="playing"):
        return NS(source=source, state=Mock(return_value=state), send=Mock())

    def test_ambiguous_targets_are_not_silently_rerouted(self):
        pot = self.player("PotPlayerMini64.exe")
        edge = self.player("MSEdge.Profile.2")
        chrome = self.player("Chrome.Profile.1")
        app = self.player("other.chrome")
        guard = Mock()
        for sessions, target in (([pot, edge], "auto"), ([chrome, edge], "browser"), ([edge], "potplayer"),
                                 ([app], "browser"), ([], "chrome")):
            with self.subTest(target=target), self.assertRaises(Refused):
                transport._apply(sessions, {"action": "pause", "target": target}, guard)
        for p in (pot, chrome, edge, app):
            p.send.assert_not_called()
        transport._apply([pot, chrome], {"action": "pause", "target": "browser"}, guard)
        chrome.send.assert_called_once()
        pot.send.assert_not_called()
        transport._apply([edge, chrome], {"action": "pause", "target": "edge"}, guard)
        edge.send.assert_called_once()

    def test_repeat_pause_or_play_does_not_toggle_or_resume_other_sessions(self):
        first, second = self.player(state="paused"), self.player("MSEdge")
        for action, player in (("pause", first), ("play", second)):
            outcome = transport._apply([player], {"action": action, "target": "auto"}, Mock())
            self.assertIn("已经", outcome)
        with self.assertRaises(Refused):
            transport._apply([first, second], {"action": "play", "target": "auto"}, Mock())
        transport._apply([first, second], {"action": "pause", "target": "auto"}, Mock())
        second.send.assert_called_once()
        first.send.assert_not_called()

    def test_potplayer_status_seek_messages_and_last_moment_revocation(self):
        win = NS(token="stamped", hwnd=999, app="potplayermini64", kind="PotPlayer64")
        device = NS(_window=Mock(return_value=win), user=Mock())
        sent = []

        def message(hwnd, msg, code, val, flags, timeout, result):
            self.assertEqual((hwnd.value, msg.value), (999, 0x400))
            sent.append((code.value, val.value))
            result._obj.value = {0x5006: 2, 0x5002: 60000, 0x5004: 20000}.get(code.value, 0)
            return True

        device.user.SendMessageTimeoutW.side_effect = message
        guard = Mock()
        p = transport._PotPlayer(device, win, guard)
        self.assertEqual(p.state(), "playing")
        for action, secs, command in (
            ("pause", 0, (0x5007, 1)), ("play", 0, (0x5007, 2)),
            ("next", 0, (0x5008, 1)), ("prev", 0, (0x5008, 0)),
            ("seek_forward", 12, (0x5005, 32000)), ("seek_backward", 12, (0x5005, 8000)),
            ("seek_backward", 30, (0x5005, 0)), ("seek_to", 45, (0x5005, 45000)),
            ("seek_forward", 45, (0x5005, 60000)),
        ):
            p.send({"action": action, "seconds": secs}, guard)
            self.assertEqual(sent[-1], command)
        sent.clear()
        guard.side_effect = [None, Refused("revoked")]
        with self.assertRaises(Refused):
            p.send({"action": "pause"}, guard)
        guard.side_effect = None
        device._window.return_value = NS(**(vars(win) | dict(token="changed")))
        with self.assertRaises(Refused):
            p.send({"action": "pause"}, guard)
        self.assertEqual(sent, [])

    def test_smtc_ticks_account_for_elapsed_time_rate_and_bounds(self):
        t = smtc._TICKS
        timeline = (0, 80*t, 0, 72*t, 40*t, 1000*t)
        now = 1004*t
        for action, secs, rate, expected in (
            ("seek_forward", 5, 1.5, 51), ("seek_backward", 20, 0, 20),
            ("seek_backward", 20, 1.5, 26), ("seek_to", 10, 1, 10),
            ("seek_forward", 99, 1, 72), ("seek_backward", 99, 1, 0),
        ):
            value = smtc._destination({"action": action, "seconds": secs}, timeline, rate, now)
            self.assertEqual(value, expected*t)
        with self.assertRaises(Refused):
            smtc._destination({"action": "seek_to", "seconds": 5}, (0,)*6, 1, now)

    def test_smtc_only_supported_commands_no_global_key_fallback(self):
        rt = Mock()
        session = smtc.Session(rt, 100)
        for action, slot, capability in (("play", 10, 6), ("pause", 11, 7), ("prev", 17, 13), ("next", 16, 12)):
            rt.reset_mock()
            with patch.object(smtc, "_get", side_effect=[4, True]) as get:
                session.send({"action": action}, Mock())
            self.assertEqual(rt.obj.call_args.args, (100, slot))
            self.assertEqual(get.call_args.args[1:], (capability, c.c_bool))
            rt.wait.assert_called_once_with(rt.obj.return_value, boolean=True)
        with patch.object(smtc, "_get", side_effect=[5, False]), self.assertRaises(Refused):
            session.send({"action": "seek_forward", "seconds": 10}, Mock())
        rt.reset_mock()
        with patch.object(smtc, "_get", side_effect=[5, True, 0, 100*smtc._TICKS, 0, 0, 30*smtc._TICKS, 0]):
            session.send({"action": "seek_backward", "seconds": 10}, Mock())
        self.assertEqual(rt.obj.call_args.args[:2], (100, 24))
        self.assertEqual(rt.obj.call_args.args[2].value, 20*smtc._TICKS)
        rt.wait.return_value = False
        with patch.object(smtc, "_get", side_effect=[5, True]), self.assertRaises(Refused):
            session.send({"action": "play"}, Mock())

    def test_media_parameters_independently_checked_at_device_boundary(self):
        for args in ({"action": "seek_forward"}, {"action": "seek_backward", "seconds": 3601},
                     {"action": "seek_to", "seconds": True}, {"action": "seek_to", "seconds": 86401},
                     {"action": "play", "seconds": 10}, {"action": "pause", "target": "notepad"},
                     {"action": "volume_down", "target": "browser"}, {"action": "mute", "key": 13}):
            with self.subTest(args=args), self.assertRaises(Refused):
                validate("media_control", args)


class DesktopMediaIntegration(unittest.IsolatedAsyncioTestCase):
    async def test_targeted_device_path_with_only_fake_devices_and_sessions(self):
        device = Mock()
        chrome = NS(source="Chrome", state=Mock(return_value="playing"), send=Mock())
        with patch.object(desktop, "_device", return_value=nullcontext(device)), \
             patch.object(smtc, "sessions", return_value=nullcontext([chrome])), \
             patch.object(transport, "_pot_players", return_value=[]):
            async def run(**args):
                return await desktop.invoke("media_control", args, base_url="", api_key="", model="")

            self.assertIsInstance(await run(action="pause", target="potplayer"), ActionFailure)
            self.assertIsInstance(await run(action="pause", target="edge"), ActionFailure)
            self.assertNotIsInstance(await run(action="pause", target="browser"), ActionFailure)
            self.assertNotIsInstance(await run(action="seek_backward", seconds=10), ActionFailure)
            self.assertEqual(chrome.send.call_count, 2)
            device.combo.assert_not_called()
            device.current.assert_not_called()
