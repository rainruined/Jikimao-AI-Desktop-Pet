"""Synthetic ASR and model replies only. Never query installed apps or open a window."""
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
import unittest
from unittest.mock import AsyncMock, Mock, patch

from jikimao_server import companion_open, companion_tools, tool_policy
from jikimao_server.desktop_controls import commands, gemini_launch, launch_intent, open_request
from jikimao_server.model_policy import GEMINI_API


class SpokenDesktopOpen(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        root = Path(self.stack.enter_context(TemporaryDirectory()))
        for mod, attr in ((commands, "_ALIAS_FILE"), (launch_intent, "_VOICE_FILE"),
                          (tool_policy, "_FILE"), (companion_open, "_LOCAL_CONFIG")):
            self.stack.enter_context(patch.object(mod, attr, root / "absent.json"))
        self.stack.enter_context(patch.object(companion_open, "memory_dir", return_value=root))
        self.stack.enter_context(patch.object(companion_open, "_launch", side_effect=AssertionError))

    def local(self, text):
        line = open_request.localized(commands.voice_command_text(text))
        self.assertIsNone(launch_intent.requested_site(line))
        return commands.local_command(line), commands.website_command(line)

    def test_single_app_after_pauses_and_split_asr_tokens(self):
        for text, name in (
            ("じゃあ 、 その ブラウザ を 開け て 。", "ブラウザ"),
            ("ブラウザー、を、開い て くれ 。", "ブラウザ"),
            ("メモ帳 を 開い て くれ 。", "メモ帳"),
            ("メモ帳、を、開いてくれますか？", "メモ帳"),
            ("エッジ ブラウザ を 開 いて 。", "Edge"),
            ("グーグル クローム の ブラウザー を 開いて", "Chrome"),
            ("打开 Edge 浏览器", "Edge"),
            ("请帮我打开，哦，那个，Edge 浏览器。", "Edge"),
            ("帮我 打 开，那个，微软 E d g e 浏览器", "Edge"),
            ("请 打开，Chrome 浏览器。", "Chrome"),
            ("打开 Google Chrome 浏览器", "Chrome"),
            ("打开 记 事 本 ， 谢谢。", "记事本"),
            ("请打开，呃，计算器，谢谢。", "计算器"),
            ("打开 聊天 GPT 客 户 端", "ChatGPT"),
            ("チャットジーピーティーのアプリを開いて", "ChatGPT"),
        ):
            with self.subTest(text=text):
                app, page = self.local(text)
                self.assertIsNone(page)
                self.assertIsNotNone(app)
                self.assertEqual((app.name, app.args), ("open_app", {"name": name}))
                self.assertTrue(open_request.voice_candidate(text, has_audio=True))

    def test_known_site_does_not_become_an_app_or_a_search(self):
        for text in (
            "ジーピーティー の ウェブサイト を 開い て",
            "ブラウザ で ジー ピー ティー の ウェブ サイト を、開 いて",
            "帮我打开，那个，聊天 GPT 网站。",
            "打开 聊天 G P T", "在浏览器里打开，Chat GPT", "用浏览器打开 GPT",
        ):
            with self.subTest(text=text):
                app, page = self.local(text)
                self.assertIsNone(app)
                self.assertIsNotNone(page)
                self.assertEqual((page.name, page.args), ("open_url", {"url": "https://chatgpt.com/"}))
                self.assertTrue(open_request.voice_candidate(text, has_audio=True))

    def test_no_embedded_or_ambiguous_open(self):
        for text in (
            "请不要 打开 Edge 浏览器", "打开 Edge 浏览器了吗？", "打开浏览器的方法",
            "你能打开浏览器吗", "打开浏览器设置", "打开，Chrome 然后关闭记事本",
            "打开 Edge，打开记事本", "请翻译「打开 Chrome 浏览器」", "打开聊天GPT后发消息",
            "打开 Chrome 浏览器的设置", "打开 的 是 浏览器", "メモ帳は開けた？", "ブラウザを開けてないよ",
            "メモ帳 と ブラウザ を 開いて", "ブラウザを開いて、メモ帳も開いて",
            "ブラウザ を 開け ないで", "メモ帳 を 開い て って 言った",
            "ブラウザの設定を開いて", "ジーピーティーを開かないで",
        ):
            with self.subTest(text=text):
                self.assertEqual(self.local(text), (None, None))
                self.assertFalse(open_request.voice_candidate(text, has_audio=True))

    def test_only_whole_known_browser_names_are_folded(self):
        for label in ("Edge Beta", "Edge Studio", "Chrome Canary", "Chrome 浏览器 2", "Demo Browser"):
            self.assertEqual(launch_intent.app_label(label), label)
        self.assertEqual(launch_intent.homepage_for_name("GPT-tools"), "")
        self.assertIsNone(commands.app_command("ブラウザ で メモ帳 を 開いて"))
        self.assertIsNone(commands.app_command("用浏览器打开QQ软件"))

    def test_model_names_use_same_products_and_respect_requested_kind(self):
        for request, kind, label, expected in (
            ("打开 Edge 浏览器", "app", "Edge 浏览器", {"name": "Edge"}),
            ("クロームを開いて", "app", "Google Chrome Browser", {"name": "Chrome"}),
            ("打开 聊天 GPT", "app", "聊天 GPT", {"url": "https://chatgpt.com/"}),
            ("ジーピーティーのウェブサイトを開いて", "site", "ジーピーティー の ウェブサイト",
             {"url": "https://chatgpt.com/"}),
            ("打开 GPT 客 户 端", "app", "ChatGPT", {"name": "ChatGPT"}),
            ("ジーピーティーのクライアントを開いて", "app", "チャットジーピーティー", {"name": "ChatGPT"}),
        ):
            with self.subTest(request=request):
                result = gemini_launch._action({"kind": kind, "name": label}, NS(text=request, spoken=True))
                self.assertEqual(result.args, expected)
        for text, kind, name in (("打开 Chrome 浏览器", "app", "Edge 浏览器"),
                                 ("打开 GPT 客 户 端", "site", "ChatGPT"),
                                 ("GPT の サ イ ト を 開いて", "app", "ChatGPT")):
            with self.subTest(text=text), self.assertRaises(ValueError):
                gemini_launch._action({"kind": kind, "name": name}, NS(text=text, spoken=True))

    async def test_audio_first_with_offline_fallback_only_on_failure(self):
        plan = AsyncMock(return_value="{}")
        bot = NS(client=NS(base_url=GEMINI_API, api_key=""), launch_completion=plan)
        ctx = NS(mcp_client=NS(), agent_engine=NS(_llm=bot))
        calls = self.stack.enter_context(patch.object(companion_tools, "_execute_open",
                                                       new=AsyncMock(return_value=("已请求启动应用。", None))))
        site = self.stack.enter_context(patch.object(companion_open.DesktopActions, "open_url", new=Mock()))
        with companion_tools.owner_turn(ctx, "打开 Edge 浏览器", True, audio=True, wav="fixture"):
            self.assertIsNone(await companion_tools.direct_local_action(ctx.mcp_client))
        self.assertEqual(plan.await_args.args[0][0]["content"][0]["input_audio"]["data"], "fixture")
        calls.assert_not_awaited()
        plan.side_effect = TimeoutError()
        with companion_tools.owner_turn(ctx, "打开 Edge 浏览器", True, audio=True, wav="fixture"):
            await companion_tools.direct_local_action(ctx.mcp_client)
        calls.assert_awaited_once()
        self.assertEqual(calls.await_args.args[2].args, {"name": "Edge"})
        with companion_tools.owner_turn(ctx, "打开 Edge 浏览器", True, audio=True, wav="fixture", attached=True):
            self.assertFalse(companion_tools._current.get().model_launch)
            self.assertNotIn("open_app", companion_tools._current.get().names)
        self.assertEqual(plan.await_count, 2)
        site.assert_not_called()
