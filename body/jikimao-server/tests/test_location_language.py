"""Parse synthetic partial names only. Never call Windows or inspect user files."""
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from jikimao_server import companion_tools
from jikimao_server.desktop_controls import commands, launch_intent


class LocationLanguage(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        empty = Path(stack.enter_context(TemporaryDirectory())) / "missing.json"
        stack.enter_context(patch.object(commands, "_ALIAS_FILE", empty))
        stack.enter_context(patch.object(launch_intent, "_VOICE_FILE", empty))

    def expect(self, text, path, *, folder=False, file_only=False):
        for line in (text, commands.voice_command_text(text)):
            with self.subTest(text=line):
                command = commands.local_command(line)
                self.assertIsNotNone(command)
                self.assertEqual(command.name, "open_local_path")
                self.assertEqual(command.location, path)
                self.assertEqual((command.folder, command.file_only), (folder, file_only))
                self.assertTrue(command.fuzzy)
                self.assertFalse(command.spoken)
                self.assertFalse(command.args)
                self.assertEqual(companion_tools.offered(line), {"open_local_path"})
                self.assertTrue(commands.independent_voice_command(line, watching=True))

    def test_drive_or_parent_fragments(self):
        self.expect("打开F盘里名字里带海湾的那个文件夹", r"F:\海湾", folder=True)
        self.expect("帮我找一下项目里的旅行照片文件夹并打开", r"项目\旅行照片", folder=True)
        self.expect("帮我找找D盘的电影然后打开", r"D:\电影")
        self.expect("在D盘找一次海滩之旅.txt并打开", r"D:\一次海滩之旅.txt", file_only=True)
        self.expect("你能帮我打开D盘的资料吗？", r"D:\资料")
        self.expect("打开E盘电影里的配乐文件", r"E:\电影\配乐", file_only=True)
        self.expect("把E盘里面的那个旅行文件夹给我打开", r"E:\旅行", folder=True)
        self.expect("找到D盘的旅行照片文件夹然后帮我打开", r"D:\旅行照片", folder=True)
        self.expect("我想打开D盘旅行照片", r"D:\旅行照片")
        self.expect("帮我找一找D盘的电影然后打开它", r"D:\电影")
        self.expect("帮我找一下旅途然后打开", "旅途")
        self.expect("打开带露营的那个", "露营")
        self.expect("打开桌面上的旅途文件", r"桌面\旅途", file_only=True)
        self.expect("打开下载目录的旅途.pdf", r"下载\旅途.pdf", file_only=True)
        self.expect("打开D盘和风壁纸", r"D:\和风壁纸")

    def test_short_names_and_possessives_do_not_drop_meaningful_parts(self):
        self.expect("打开我F盘里名字带露营的文件夹", r"F:\露营", folder=True)
        self.expect("打开我电脑里那个海岛文件夹", "海岛", folder=True)
        self.expect("打开电脑上我的旅行照文件夹", "旅行照", folder=True)
        self.expect("打开电脑上的下载里面的合影", r"下载\合影")
        self.expect("打开D盘喵喵", r"D:\喵喵")
        for line, expected in (("打开电脑上我的羽毛笔", "羽毛笔"), ("打开喵喵", "喵喵"),
                               ("打开下载助手", "下载助手"), ("打开QQ喵", "QQ")):
            with self.subTest(line=line):
                self.assertEqual(commands.app_command(line).args, {"name": expected})

    def test_name_or_only_filename(self):
        self.expect("帮我打开电脑上那个名字好像叫海边的文件夹", "海边", folder=True)
        self.expect("打开叫“海岸”的文件", "海岸", file_only=True)
        self.expect("打开旅行笔记.pdf", "旅行笔记.pdf", file_only=True)
        self.expect("打开有声书文件夹", "有声书", folder=True)
        self.expect(r'打开这个文件 “D:\海岛 A\出行 01.mkv”', r"D:\海岛 A\出行 01.mkv", file_only=True)

    def test_japanese_polite_drive_forms_and_spoken_spacing(self):
        self.expect("今 は f ドライブ の 旅 メモ を 開け ます か ?", r"F:\旅メモ")
        self.expect("アニメのフォルダを開けますか", "アニメ", folder=True)
        self.expect("エフドライブの写真という名前のフォルダーを開けませんか？", r"F:\写真", folder=True)
        self.expect("Dドライブの本の中の海というファイルを探して開いてください", r"D:\本\海", file_only=True)
        self.expect("旅行記.txtを開いてください", "旅行記.txt", file_only=True)

    def test_english_location_forms(self):
        self.expect("open the folder called trip", "trip", folder=True)
        self.expect("find and open the file named road trip.txt on drive F.", r"F:\road trip.txt", file_only=True)
        self.expect("Could you open the photos folder in the D drive?", r"D:\photos", folder=True)
        self.expect("open my file called winter notes", "winter notes", file_only=True)

    def test_no_launch_from_mention_discussion_negation_or_multiple_requests(self):
        for text in (
            "你打开D盘的海岸了吗", "打开了D盘的文件夹吗", "打开过旅行文件夹吗", "打开QQ了吗",
            "打开文件夹后再运行脚本", "我想知道D盘目录可以打开吗", "你知道这个海的文件夹可以打开吗",
            "我不需要你把D盘文件夹打开", "先别把旅行照片文件夹打开", "不要打开旅行笔记.pdf",
            "找一下旅行照片文件夹", "把D盘的照片和视频打开", "帮我打开海岸文件再删除",
            "文件夹怎么打开", "这个文件夹你可以打开吗", "打开我的文件夹", "打开文件夹",
            "打开刚才的文件", "翻译打开D盘的音乐", "如果我说打开D盘资料", "上次打开的那个文件夹",
            "「Dドライブの資料を開いて」と言ったんだよ", "Eドライブの資料を開けないで",
            "なんでEドライブの資料を開けてくれないの", "もしFドライブの資料を開けますか",
            "Eドライブの資料を開けます", "Eドライブの資料を削除して写真のフォルダを開いて",
            "open the site https://example.invalid/clip.mp4", "Open the folder and run another app",
            "Do not open the folder called Travel", "open the file on my computer", "Open it",
            "打开 file:///D:/media/a.txt", "打开 //server/旅行.pdf", r"打开 \\server\folder\trip.pdf",
        ):
            with self.subTest(text=text):
                self.assertIsNone(commands.location_command(text))
                self.assertIsNone(commands.app_command(text))
                self.assertNotIn("open_local_path", companion_tools.offered(text))
