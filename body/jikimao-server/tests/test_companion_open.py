"""No actual program, URL or browser is launched by these tests."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from jikimao_server import companion_open as tools


class DesktopActionsTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        stack.enter_context(patch.dict(os.environ, {"JIKIMAO_MEMORY_DIR": str(root / "memory")}))
        self.config = root / "installed.json"
        self.local = root / "tools_config.local.json"
        stack.enter_context(patch.object(tools, "_LOCAL_CONFIG", self.local))
        stack.enter_context(patch.dict(os.environ, {"JIKIMAO_TOOLS_CONFIG": str(self.config),
                                                    "SystemRoot": r"D:\OS", "GEMINI_API_KEY": "synthetic"}))
        self.web = stack.enter_context(patch.object(tools.os, "startfile", create=True))
        self.app = stack.enter_context(patch.object(tools.subprocess, "Popen"))
        self.installed = stack.enter_context(patch.object(tools, "_installed", return_value=None))
        self.owner = tools.DesktopActions()

    def test_url_checks_and_redaction(self):
        r = self.owner.open_url("https://WWW.GITHUB.com:443/test?access=secret", turn=1)
        self.assertIs(type(r), str)
        self.assertNotIn("secret", r)
        self.web.assert_called_once_with("https://www.github.com:443/test?access=secret")
        for url in ("https://github.com.example.org", "https://notgithub.com", "http://github.com:9001"):
            with self.subTest(url=url):
                r = tools.DesktopActions().open_url(url, turn=1)
                self.assertIsInstance(r, tools.ActionPending)
        self.assertEqual(self.web.call_count, 1)

    def test_reject_ambiguous_or_special_urls(self):
        for url in ("javascript:alert(1)", "file:///D:/file", "ms-settings:", r"\\server\file",
                    "http://github.com@bad.example/", "https://bad.example\\@github.com", "https://",
                    "https://github.com:99999", "https://bad%2egithub.com", "https://.github.com",
                    "https://github.com:0", "https://github.com/a b", "https://github.com/\x00x",
                    "https://github.com/\n", None, "https://github.com/" + "a"*2000):
            with self.subTest(url=url):
                self.assertIsInstance(self.owner.open_url(url, turn=1), tools.ActionFailure)
        self.web.assert_not_called()

    def test_confirmation_is_per_owner_and_only_next_turn(self):
        url = "https://unknown.example/page?user=private"
        self.assertNotIn("private", self.owner.open_url(url, turn=1))
        confirm = self.owner.confirm_pending_action
        other = tools.DesktopActions().confirm_pending_action
        self.assertIsInstance(other(turn=2, user_text="好"), tools.ActionFailure)
        self.assertIsInstance(confirm(turn=1, user_text="好"), tools.ActionPending)
        self.owner.open_url("https://second.example", turn=1)
        self.web.assert_not_called()
        self.assertIs(type(confirm(turn=2, user_text="打开吧！")), str)
        self.assertIsInstance(confirm(turn=2, user_text="好"), tools.ActionFailure)
        self.web.assert_called_once_with(url)

    def test_confirmation_is_consumed_once(self):
        self.owner.open_url("https://unknown.example/", turn=1)
        with ThreadPoolExecutor(4) as pool:
            calls = [pool.submit(self.owner.confirm_pending_action, turn=2, user_text="确认") for _ in range(4)]
            self.assertEqual(sum(type(c.result()) is str for c in calls), 1)
        self.web.assert_called_once()

    def test_natural_next_reply_after_speech_delay(self):
        with patch.object(tools.time, "monotonic", return_value=10):
            question = self.owner.open_url("https://unfamiliar.example/hidden?q=private", turn=2)
        self.assertEqual(question, "要打开 unfamiliar.example 吗？")
        with patch.object(tools.time, "monotonic", return_value=135):
            result = self.owner.confirm_pending_action(turn=3, user_text="嗯，行啊，打开吧！")
        self.assertIs(type(result), str)
        self.web.assert_called_once_with("https://unfamiliar.example/hidden?q=private")

    def test_direct_public_request_only_for_exact_requested_address(self):
        for address, text in (
            ("news.example.org", "打开 news.example.org"),
            ("https://news.example.org/", "帮我打开https://NEWS.example.org"),
            ("https://news.example.org/Article?a=5#top", "Please open news.example.org/Article?a=5#top"),
            ("https://news.example.org", "news.example.orgを開いてください"),
            ("https://news.example.org", "news.example.org 열어 줘"),
        ):
            with self.subTest(text=text):
                result = self.owner.open_url(address, user_text=text, turn=1)
                self.assertIs(type(result), str)
                self.assertNotIn("Article", result)
        self.assertEqual(self.web.call_count, 5)
        self.assertFalse(self.owner._sites.exists())
        self.assertIsInstance(self.owner.open_url("https://news.example.org", turn=2), tools.ActionPending)

    def test_generated_or_ambiguous_destinations_do_not_use_explicit_address_shortcut(self):
        for address, text in (
            ("https://news.example.org", "不要打开 news.example.org"),
            ("https://news.example.org", "他说「打开 news.example.org」"),
            ("https://news.example.org", "能打开 news.example.org？"),
            ("https://news.example.org", "上次打开的 news.example.org"),
            ("https://news.example.org", "打开 news.example.org 和其他的"),
            ("https://news.example.org", "打开 news.example.org?"),
            ("https://news.example.org/Article", "open news.example.org/article"),
            ("https://news.example.org/?redirect=foreign", "open news.example.org"),
            ("https://news.example.org/hidden", "打开 news.example.org"),
            ("https://news.example.org", "open https://news.example.org.evil.com"),
            ("https://news.example.org", "open https://news.example.org@other.org"),
            ("https://other.org", "open https://news.example.org@other.org"),
            ("https://127.0.0.1", "open 127.0.0.1"),
            ("https://router.lan", "open router.lan"),
            ("https://localhost", "open localhost"),
            ("https://news.example.org:8443", "open news.example.org:8443"),
            ("http://news.example.org", "open http://news.example.org"),
        ):
            with self.subTest(text=text):
                result = tools.DesktopActions().open_url(address, turn=1, user_text=text)
                self.assertIsInstance(result, tools.ActionPending)
        self.web.assert_not_called()

    def test_deny_timeout_cancel_other_reply(self):
        for answer in ("算了", "好像是", "对方说「确认」", "", "不要打开", "好，但是不行", "OK; no", None):
            self.owner.open_url("https://unknown.example", turn=10)
            self.assertIsInstance(self.owner.confirm_pending_action(turn=11, user_text=answer), tools.ActionFailure)
            self.assertIsInstance(self.owner.confirm_pending_action(turn=11, user_text="好"), tools.ActionFailure)
        with patch.object(tools.time, "monotonic", side_effect=[10, 3610]):
            self.owner.open_url("https://unknown.example", turn=10)
            self.assertIsInstance(self.owner.confirm_pending_action(turn=11, user_text="好"), tools.ActionFailure)
        self.owner.open_url("https://unknown.example", turn=10)
        self.assertIsInstance(self.owner.confirm_pending_action(turn=12, user_text="好"), tools.ActionFailure)
        self.owner.open_url("https://unknown.example", turn=10)
        self.assertIs(type(self.owner.cancel_pending_action()), str)
        self.assertIsInstance(self.owner.confirm_pending_action(turn=11, user_text="好"), tools.ActionFailure)
        self.web.assert_not_called()

    def test_read_only_config_and_private_override(self):
        self.config.write_text('{"trusted_domains": ["old.example"]}', encoding="utf-8-sig")
        original = self.config.read_bytes()
        self.local.write_text('{"trusted_domains": ["current.example"]}', encoding="utf-8")
        self.assertIsInstance(self.owner.open_url("https://old.example", turn=4), tools.ActionPending)
        self.owner.open_url("https://current.example", turn=5)
        self.web.assert_called_once_with("https://current.example")
        self.assertEqual(self.config.read_bytes(), original)
        self.local.write_text("{malformed", encoding="utf-8")
        self.assertIs(type(self.owner.open_url("https://old.example", turn=5)), str)

    def test_search_is_site_specific_and_quoted(self):
        response = self.owner.search_web("猫 &/#?!", "B站", turn=1)
        self.assertIs(type(response), str)
        self.web.assert_called_once_with("https://search.bilibili.com/all?keyword=%E7%8C%AB%20%26%2F%23%3F%21")
        self.local.write_text('{"search_sites":{"p":"file:///tmp/{q}", "q":"https://{q}.example/"}}')
        for site in ("missing", "p", "q"):
            self.assertIsInstance(self.owner.search_web("x", site, turn=2), tools.ActionFailure)
        self.assertEqual(self.web.call_count, 1)

    def test_pinned_app_and_system_app(self):
        pinned = r"D:\private\X\player.exe"
        self.local.write_text(json.dumps({"apps": {"播放器": pinned}}), encoding="utf-8")
        with patch.object(tools, "_executable", side_effect=lambda p: p):
            answer = self.owner.open_app("播放器", turn=1)
            self.assertIs(type(answer), str)
            self.assertNotIn("private", answer)
            self.assertEqual(self.app.call_args.args, ([pinned],))
            self.assertNotIn("GEMINI_API_KEY", self.app.call_args.kwargs["env"])
            self.assertNotIn("JIKIMAO_TOOLS_CONFIG", self.app.call_args.kwargs["env"])
            self.assertFalse(self.app.call_args.kwargs["shell"])
            self.owner.open_app("计算器", turn=2)
            self.assertEqual(self.app.call_args.args, ([r"D:\OS\System32\calc.exe"],))
        self.installed.assert_not_called()

    def test_discovered_app_launches_directly_after_validation(self):
        self.installed.return_value = r"D:\private\Program Files\cloudmusic.exe"
        answer = self.owner.open_app("网易云", turn=2)
        self.assertIs(type(answer), str)
        self.assertIn("cloudmusic", self.installed.call_args.args[0])
        self.assertNotIn("private", answer)
        self.app.assert_called_once()
        self.assertIsInstance(self.owner.confirm_pending_action(turn=3, user_text="可以。"), tools.ActionFailure)
        self.assertEqual(self.app.call_args.args, ([self.installed.return_value],))
        self.assertFalse(self.local.exists())

    def test_block_command_names_paths_and_arguments(self):
        for name in ("cmd", "CMD.EXE", "PowerShell", "wt", "窗口;执行", "a && b",
                     "cscript", r"D:\apps\exe.exe", "../game", "记事本.exe notes.txt", "calc -k",
                     "chrome --new-window", "卸载", "a\nb", "rundll32", "regedit", "python", "test.bat", "test.ps1", "test.lnk", None):
            with self.subTest(name=name):
                self.assertIsInstance(self.owner.open_app(name, turn=1), tools.ActionFailure)
        self.installed.assert_not_called()
        self.app.assert_not_called()

    def test_validate_executable_and_unwrap_shortcuts(self):
        with patch.object(tools.Path, "resolve", autospec=True, side_effect=lambda p, **kw: p), \
             patch.object(tools.Path, "is_file", return_value=True), \
             patch.object(tools, "_shortcut", return_value=r"D:\Tools\cmd.exe") as shortcut:
            for path in (r"\\server\test.exe", r"D:\Tools\script.bat", r"D:\Tools\file.exe:foo.exe",
                         r"D:\Tools\pwsh.exe", r"D:\Tools\win.lnk", 'calc.exe', 'shell:AppsFolder'):
                self.assertIsNone(tools._executable(path))
            shortcut.return_value = r"D:\Tools\player.exe"
            self.assertEqual(tools._executable(r"D:\Tools\Music.lnk"), shortcut.return_value)
            shortcut.return_value = None
            self.assertIsNone(tools._executable(r"D:\Tools\Music.lnk"))

    def test_failures_do_not_report_sensitive_paths(self):
        self.web.side_effect = OSError("secret_path")
        self.app.side_effect = OSError("secret_path")
        self.installed.return_value = r"D:\secret_path\Player.exe"
        for result in (self.owner.open_app("Player", turn=1),
                       self.owner.open_url("https://github.com", turn=3)):
            self.assertIsInstance(result, tools.ActionFailure)
            self.assertNotIn("secret_path", result)

    def test_successful_approval_persists_per_origin_and_role_without_query_strings(self):
        from jikimao_server.memory_scope import bind_role
        url = "https://First.example:443/a?token=private"
        self.assertIsInstance(self.owner.open_url(url, turn=1), tools.ActionPending)
        self.assertIs(type(self.owner.confirm_pending_action(turn=2, user_text="好")), str)
        self.assertEqual(json.loads(self.owner._sites.read_text("utf8")), ["https://first.example"])
        again = tools.DesktopActions()
        self.assertIs(type(again.open_url("https://first.example/new", turn=1)), str)
        for different in ("https://sub.first.example", "https://first.example:8443", "http://first.example"):
            self.assertIsInstance(tools.DesktopActions().open_url(different, turn=1), tools.ActionPending)
        with bind_role("fish"):
            self.assertIsInstance(tools.DesktopActions().open_url(url, turn=1), tools.ActionPending)
        self.assertEqual(self.web.call_count, 2)

    def test_cancellation_and_failed_browser_launch_never_record_approval(self):
        url = "https://first.example/start"
        self.owner.open_url(url, turn=1)
        self.owner.cancel_pending_action()
        self.assertIsInstance(self.owner.open_url(url, turn=2), tools.ActionPending)
        self.web.side_effect = OSError()
        self.assertIsInstance(self.owner.confirm_pending_action(turn=3, user_text="好"), tools.ActionFailure)
        self.assertFalse(self.owner._sites.exists())
        self.assertIsInstance(tools.DesktopActions().open_url(url, turn=1), tools.ActionPending)
