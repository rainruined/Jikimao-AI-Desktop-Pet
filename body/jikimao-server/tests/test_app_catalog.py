"""Local mock launch tests. None of the fixtures execute software or shortcuts."""
from pathlib import Path
import os
import tempfile
import unittest
from unittest.mock import patch

from jikimao_server import app_catalog as catalog, companion_open as apps


class AppNames(unittest.TestCase):
    def test_spoken_aliases_are_whole_names_in_multiple_scripts(self):
        for wanted, variants in (
            ("qq", ("救急", "キキュ", "きゅうきゅう", "큐큐", "Ｑ Ｑ", "腾讯QQ")),
            ("grokbot", ("グロく ボット", "グロックボート", "GROK-Bot", "Grok・ボット")),
            ("chrome", ("グーグルクローム", "크롬", "谷歌瀏覽器")),
            ("calc", ("계산기", "calculatrice", "калькулятор")),
        ):
            for name in variants:
                with self.subTest(name=name):
                    self.assertTrue(catalog.known_name(name))
                    self.assertEqual(catalog.canonical_name(name), wanted)
        for name in ("救急車", "キキュって", "QQを", "Grok Bot.zip", "QQ--launch", "cmd.exe"):
            self.assertFalse(catalog.known_name(name))
            self.assertEqual(catalog.canonical_name(name), name)

    def test_original_names_still_win_over_voice_aliases(self):
        with patch.object(apps, "_executable", side_effect=lambda raw:raw):
            path = r"D:\MyApp\other.exe"
            self.assertEqual(apps._resolve_app("キキュ", {"キキュ": path, "qq": "QQ.exe"}), path)

    def test_quoted_keyword_never_expands_to_commands(self):
        for query in ("", "q", "ps", "qq"):
            self.assertFalse(catalog._rank("QQ Professional Tools", {query}))


@unittest.skipUnless(os.name == "nt", "Windows launcher filesystem")
class WindowsCatalog(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        self.desktop, self.public, self.menu = (base/"desk", base/"common", base/"programs")
        for folder in (self.desktop, self.public, self.menu):
            folder.mkdir()
        self.targets = {}
        self.roots = [(self.desktop, False), (self.public, False)]
        self.patch(catalog, "_roots", side_effect=lambda only:self.roots + ([] if only else [(self.menu, True)]))
        self.patch(apps, "_registry_apps", return_value=[])
        self.patch(apps, "_installed", return_value=None)
        self.patch(apps, "_config", return_value={"apps": {}})
        self.links = self.patch(apps, "_shortcut", side_effect=self.read_target)
        self.launch = self.patch(apps.subprocess, "Popen")
        self.shell = self.patch(os, "startfile")
        self.apps = apps.DesktopActions()

    def tearDown(self):
        self.shell.assert_not_called()

    def patch(self, module, name, **kw):
        mock = patch.object(module, name, **kw)
        item = mock.start()
        self.addCleanup(mock.stop)
        return item

    def read_target(self, link, *, exe_only=False, required_args=""):
        raw, arguments = self.targets[Path(link)]
        return raw if exe_only or (arguments or "") == required_args else None

    def link(self, folder, name, target, *, args=False):
        folder.mkdir(parents=True, exist_ok=True)
        path = folder/(name+".lnk")
        path.touch()
        if isinstance(target, Path):
            target.parent.mkdir(parents=True, exist_ok=True)
            target.touch(exist_ok=True)
        self.targets[path] = (str(target), args)

    def expect(self, name, expected):
        self.launch.reset_mock()
        result = self.apps.open_app(name, turn=1)
        self.assertIs(type(result), str, result)
        self.launch.assert_called_once()
        self.assertEqual(self.launch.call_args.args, ([str(expected)],))
        self.assertFalse(self.launch.call_args.kwargs["shell"])

    def test_desktop_public_and_menu_shortcuts_with_localized_names(self):
        bot = self.desktop.parent/"software"/"Grok Bot.exe"
        qq = self.public.parent/"software"/"QQScLauncher.exe"
        player = self.menu.parent/"software"/"Spring Player.exe"
        self.link(self.desktop, "Grok Bot - 快捷方式", bot)
        self.link(self.public, "腾讯QQ", qq, args=True)
        self.link(self.menu/"Media", "Spring Player", player)
        for name, path in (("グロく ボット", bot), ("GROK", bot), ("キキュ", qq),
                           ("救急", qq), ("QQ", qq), ("Spring", player)):
            with self.subTest(name=name):
                self.expect(name, path)

    def test_augmented_registry_aliases_and_partial_results_are_validated(self):
        calls = []

        def registry(keys):
            calls.append(keys)
            for exe in ("QQScLauncher.exe", "SilverPaint.exe"):
                if apps._key(exe) in keys:
                    yield "D:\\Tools\\" + exe
            # Registry stem unrelated to the supplied executable.
            yield r"D:\Tools\other.exe"

        with patch.object(apps, "_registry_apps", side_effect=registry):
            self.expect("Silver", r"D:\Tools\SilverPaint.exe")
            self.expect("救急", r"D:\Tools\QQScLauncher.exe")
        self.assertTrue(calls)

    def test_ambiguity_and_duplicate_links(self):
        base = self.desktop.parent
        first = base/"A"/"Album Editor.exe"
        second = base/"B"/"Album Viewer.exe"
        self.link(self.desktop, "Album Editor", first)
        self.link(self.public, "Album Editor", first)
        self.expect("Album", first)
        self.launch.reset_mock()
        self.link(self.menu, "Album Viewer", second)
        self.assertIn("多个应用", self.apps.open_app("Album", turn=2))
        self.launch.assert_not_called()

    def test_spoken_names_resolve_to_verified_installed_titles_only(self):
        software = self.desktop.parent/"software"
        for name in ("Steam", "SilverPaint", "微信", "琥珀笔记", "腾讯QQ音乐"):
            self.link(self.menu, name, software/(name+".exe"))
        self.link(self.desktop, "Steam", software/"Steam.exe")
        self.link(self.public, "Other Player", software/"Unrelated.exe")
        for name, expected in (
            ("stam", "Steam"), ("Steem", "Steam"), ("スティム", "Steam"),
            ("斯提姆", "Steam"), ("思蒂姆", "Steam"), ("薇信", "微信"),
            ("琥珀笔计", "琥珀笔记"), ("SliverPaint", "SilverPaint"),
        ):
            with self.subTest(name=name):
                self.launch.reset_mock()
                self.assertIsInstance(self.apps.open_app(name, turn=1), apps.AppNotFound)
                self.assertIs(type(self.apps.open_app(name, turn=2, spoken=True)), str)
                self.launch.assert_called_once()
                self.assertEqual(self.launch.call_args.args[0], [str(software/(expected+".exe"))])
                self.assertFalse(self.launch.call_args.kwargs["shell"])
        self.launch.reset_mock()
        for name in ("qq", "qqq", "q", "QQNT", "Steam2", "SteamVR", "Steam --extra",
                     "Other Playr", "PowerShell", "Steam.lnk", "SilverPaint.bat"):
            self.assertIsInstance(self.apps.open_app(name, turn=3, spoken=True), apps.ActionFailure, name)
        self.launch.assert_not_called()

    def test_voice_does_not_choose_between_near_ties_or_override_exact_names(self):
        for label in ("StarPaint", "StarPoint"):
            self.link(self.menu, label, self.menu/(label+".exe"))
        result = self.apps.open_app("StarPint", turn=1, spoken=True)
        self.assertIn("多个应用", result)
        self.launch.assert_not_called()
        self.link(self.desktop, "StarPint", self.desktop/"StarPint.exe")
        self.apps.open_app("StarPint", turn=2, spoken=True)
        self.assertEqual(self.launch.call_args.args[0], [str(self.desktop/"StarPint.exe")])

    def test_voice_checks_config_and_registry_and_rejects_substituted_executables(self):
        pinned = self.desktop.parent/"SkyEditor.exe"
        pinned.touch()
        apps._config.return_value = {"apps": {"Sky Editor": str(pinned)}}
        self.apps.open_app("Sky Editr", turn=1, spoken=True)
        self.assertEqual(self.launch.call_args.args[0], [str(pinned)])
        self.launch.reset_mock()

        def registry(keys):
            if "cloudpilot" in keys:
                yield r"D:\Apps\Unrelated.exe"
            if "magentastudio" in keys:
                yield r"D:\Apps\MagentaStudio.exe"

        apps._registry_apps.side_effect = registry
        self.assertIsInstance(self.apps.open_app("CloudPilut", turn=1, spoken=True), apps.AppNotFound)
        self.apps.open_app("MagentaStudo", turn=2, spoken=True)
        self.launch.assert_called_once()
        self.assertEqual(self.launch.call_args.args[0], [r"D:\Apps\MagentaStudio.exe"])

    def test_never_substitute_music_autorun_or_masquerading_names(self):
        base = self.desktop.parent
        self.link(self.public, "QQ", base/"Other.exe")
        self.link(self.public, "腾讯QQ音乐", base/"QQMusic.exe")
        self.link(self.desktop, "QQ - Shortcut", base/"QQ.cmd")
        self.link(self.desktop, "Grok Bot", r"\\remote\Shared\Grok Bot.exe")
        self.link(self.desktop/"nested", "QQ", base/"QQ.exe")
        self.link(self.menu, "Silver Setup", base/"Silver Setup.exe")
        self.link(self.desktop, "Earth", base/"cmd.exe")
        (self.desktop/"Earth.exe").touch()
        for name in ("キキュ", "QQ", "Grok Bot", "Silver", "Earth"):
            self.assertIsInstance(self.apps.open_app(name, turn=1), apps.ActionFailure)
        self.launch.assert_not_called()

    def test_document_links_require_verified_target_no_arguments_and_unique_label(self):
        base = self.desktop.parent/"books"
        doc = base/"旅行笔记.pdf"
        folder = base/"夏天"
        folder.mkdir(parents=True)
        self.link(self.public, "旅行笔记 - 快捷方式", doc)
        self.link(self.desktop, "夏天", str(folder))
        self.link(self.desktop, "一月笔记", doc, args=True)
        self.link(self.desktop, "云端笔记", r"\\remote\Shared\notes.txt")
        self.link(self.public, "任务笔记", base/"active.cmd")
        self.link(self.menu, "冬日笔记", doc)
        self.link(self.public, "私人笔记", base/"password.txt")
        self.assertEqual(catalog.desktop_document("旅行"), str(doc))
        self.assertEqual(catalog.desktop_document("旅行笔记.PDF"), str(doc))
        self.assertIsNone(catalog.desktop_document("旅行笔记.txt"))
        self.assertEqual(catalog.desktop_document("夏天"), str(folder))
        for title in ("一月", "云端", "任务", "冬日", "私人", "../旅行笔记", "旅行笔记.lnk"):
            self.assertIsNone(catalog.desktop_document(title))
        self.link(self.desktop, "旅行笔记", base/"另一份.pdf")
        self.assertIsNone(catalog.desktop_document("旅行笔记"))
        self.launch.assert_not_called()

    def test_game_id_requires_one_canonical_steam_url_and_installed_client(self):
        url = self.desktop / "Summer Cats.url"
        body = "[InternetShortcut]\nURL=steam://rungameid/1234\n"
        with patch.object(catalog, "_steam_client", return_value=None) as client:
            url.write_text(body, encoding="utf-8")
            self.assertIsNone(catalog.game_launch("Summer Cats"))
            client.return_value = r"D:\Games\steam.exe"
            url.write_text(body, encoding="utf-16")
            command = catalog.game_launch("Summer")
            self.assertEqual(command, (client.return_value, "-applaunch", "1234"))
            self.assertTrue(catalog.is_game_command(command))
            self.assertFalse(catalog.is_game_command(tuple(command)))
            self.assertIsInstance(apps._launch(False, tuple(command), "test"), apps.ActionFailure)
            self.launch.assert_not_called()
            self.assertIs(type(self.apps.open_app("Summer Cats", turn=1)), str)
            self.launch.assert_called_once()
            self.assertEqual(self.launch.call_args.args, (list(command),))
            self.assertFalse(self.launch.call_args.kwargs["shell"])
            self.launch.reset_mock()
            # Changing the desktop shortcut invalidates the command before dispatch.
            url.write_text(body.replace("1234", "1235"), encoding="utf-8")
            self.assertFalse(catalog.is_game_command(command))
            for invalid in ("0", "012", "4294967296", "12?cmd=foo", "23/console",
                            "１２３４", "1234 -extra", "1\nURL=steam://rungameid/23"):
                with self.subTest(invalid=invalid):
                    url.write_text(body.replace("1234", invalid), encoding="utf-8")
                    self.assertIsNone(catalog.game_launch("Summer Cats"))
            url.write_text("[InternetShortcut]\nURL=https://example.org", encoding="utf-8")
            self.assertIsNone(catalog.game_launch("Summer Cats"))
        self.launch.assert_not_called()

    def test_game_shortcuts_never_scan_outside_the_two_desktops_or_choose_between_ids(self):
        body = "[InternetShortcut]\nURL=steam://rungameid/1234\n"
        with patch.object(catalog, "_steam_client", return_value=r"D:\Games\steam.exe"):
            (self.menu/"Spring 1.url").write_text(body, encoding="utf-8")
            self.assertIsNone(catalog.game_launch("Spring"))
            (self.public/"Spring 2.url").write_text(body, encoding="utf-8")
            (self.desktop/"Spring 3.url").write_text(body.replace("1234", "1235"), encoding="utf-8")
            with self.assertRaises(apps._AmbiguousApp):
                catalog.game_launch("Spring")
            self.assertEqual(catalog.game_launch("Spring 2")[-1], "1234")
        self.launch.assert_not_called()

    def test_riot_client_and_shortcut_must_agree_on_the_only_supported_arguments(self):
        approved = self.desktop.parent / "Riot Client" / "RiotClientServices.exe"
        args = "--launch-product=valorant --launch-patchline=live"
        with patch.object(catalog, "_riot_client", return_value=str(approved)) as client:
            self.link(self.public, "VALORANT", approved, args=args)
            command = catalog.game_launch("ヴァロラント")
            self.assertEqual(command, (str(approved), "--launch-product=valorant", "--launch-patchline=live"))
            self.assertTrue(catalog.is_game_command(command))
            self.assertIs(type(self.apps.open_app("VALORANT", turn=1)), str)
            self.launch.assert_called_once()
            self.assertEqual(self.launch.call_args.args, (list(command),))
            self.assertFalse(self.launch.call_args.kwargs["shell"])
            self.launch.reset_mock()
            client.return_value = None
            self.assertFalse(catalog.is_game_command(command))
            client.return_value = str(approved)
            self.link(self.public, "VALORANT", self.desktop/"RiotClientServices.exe", args=args)
            self.assertIsNone(catalog.game_launch("VALORANT"))
            for arguments in ("", args+" --other", args.replace("live", "test")):
                self.link(self.public, "VALORANT", approved, args=arguments)
                self.assertIsNone(catalog.game_launch("VALORANT"))
        self.launch.assert_not_called()

    def test_game_client_requires_local_launcher_filename_and_version_metadata(self):
        import win32api
        exe = self.desktop.parent / "steam.exe"
        exe.touch()

        def version(path, field):
            if field.endswith("Translation"):
                return [(1033, 1200)]
            return "steam.exe" if field.endswith("OriginalFilename") else "Valve Corporation"

        with patch.object(win32api, "GetFileVersionInfo", side_effect=version):
            self.assertEqual(catalog._client(str(exe), "steam.exe", "Valve Corporation"), str(exe))
            self.assertIsNone(catalog._client(str(exe), "RiotClientServices.exe", "Valve Corporation"))
            self.assertIsNone(catalog._client(str(exe), "steam.exe", "Unrelated publisher"))
            self.assertIsNone(catalog._client(r"\\server\steam.exe", "steam.exe", "Valve Corporation"))
        self.launch.assert_not_called()
