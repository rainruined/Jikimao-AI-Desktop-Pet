"""Gemini-first opening requests. No live provider, real speech or Windows actions."""
import asyncio
from contextlib import ExitStack
import json
from pathlib import Path, PureWindowsPath
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import AsyncMock, Mock, patch

from jikimao_server import app_catalog, companion_open as apps, companion_tools as tools
from jikimao_server import model_policy as routing
from jikimao_server.agent.stateless_llm import openai_compatible_llm as sdk
from jikimao_server.desktop_controls import commands, explorer, gemini_launch, launch_intent, locations, open_request
from jikimao_server.desktop_controls.name_match import enrolled_folder


class ModelRoute(IsolatedAsyncioTestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.create = AsyncMock()
        self.client = NS(base_url=routing.GEMINI_API + "/", api_key="fixture",
                         chat=NS(completions=NS(create=self.create)), close=AsyncMock())
        stack.enter_context(patch.object(routing, "effective_env", return_value={}))
        stack.enter_context(patch.object(sdk, "new_client", return_value=self.client))
        self.bot = sdk.AsyncLLM(routing.GEMINI_FLASH, routing.GEMINI_API, "fixture")
        self.addAsyncCleanup(self.bot.close)

    def test_preserve_custom_single_and_other_services(self):
        self.assertEqual(routing.launch_models(routing.GEMINI_FLASH, "https://example.org/v1"), ())
        self.assertEqual(routing.launch_models("custom", routing.GEMINI_API), ("custom",))
        self.assertEqual(routing.launch_models(routing.GEMINI_FLASH, routing.GEMINI_API,
                         environ={"JIKIMAO_SINGLE_MODEL": "pinned"}), ("pinned",))
        self.assertEqual(routing.effort_for("launch", routing.GEMINI_API, routing.GEMINI_DEEP,
                         environ={"JIKIMAO_LAUNCH_EFFORT": "high"}), "high")

    async def test_upgrade_before_any_lookup_and_retry_only_transport_failure(self):
        choice = NS(finish_reason="stop", message=NS(content="{}"))
        self.create.side_effect = [asyncio.TimeoutError(), NS(choices=[choice])]
        messages = [{"role": "user", "content": "開けて"}]
        self.assertEqual(await self.bot.launch_completion(messages, "classify"), "{}")
        requests = [call.kwargs for call in self.create.await_args_list]
        self.assertEqual([r["model"] for r in requests], [routing.GEMINI_DEEP, routing.GEMINI_FLASH])
        for request in requests:
            self.assertEqual(request["reasoning_effort"], "medium")
            self.assertEqual(request["messages"], [{"role": "system", "content": "classify"}, *messages])
            self.assertEqual(request["response_format"], {"type": "json_object"})
            self.assertNotIn("tools", request)
        self.assertEqual(self.bot.model, routing.GEMINI_FLASH)

    async def test_no_retry_after_stop_refusal_or_truncation(self):
        for finish in ("stop", "content_filter", "length"):
            self.create.reset_mock()
            self.create.return_value = NS(choices=[NS(finish_reason=finish, message=NS(content="{}"))])
            if finish == "stop":
                self.assertEqual(await self.bot.launch_completion([], "test"), "{}")
            else:
                with self.assertRaises(ValueError):
                    await self.bot.launch_completion([], "test")
            self.create.assert_awaited_once()

    async def test_endpoint_change_blocks_submission(self):
        self.client.base_url = "https://example.org/v1"
        with self.assertRaises(RuntimeError):
            await self.bot.launch_completion([], "test")
        self.create.assert_not_awaited()


class LaunchTurn(IsolatedAsyncioTestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        root = Path(stack.enter_context(TemporaryDirectory()))
        self.plan = AsyncMock(return_value='{"kind":"app","name":"QQ"}')
        self.bot = NS(client=NS(base_url=routing.GEMINI_API, api_key=""), launch_completion=self.plan)
        self.ctx = NS(mcp_client=NS(), agent_engine=NS(_llm=self.bot))
        self.client = self.ctx.mcp_client
        self.apps = stack.enter_context(patch.object(apps, "_launch", return_value="已请求启动应用。"))
        self.open = stack.enter_context(patch.object(locations, "open_location"))
        self.observe = stack.enter_context(patch.object(explorer, "visible", return_value=True))
        self.resolve = stack.enter_context(patch.object(apps, "_resolve_app", return_value="fixture.exe"))
        stack.enter_context(patch.object(apps, "memory_dir", return_value=root))
        stack.enter_context(patch.object(apps, "_config", return_value={"apps": {}, "trusted_domains": ["chatgpt.com"]}))
        stack.enter_context(patch.object(commands, "_ALIAS_FILE", root / "folders.json"))
        stack.enter_context(patch.object(launch_intent, "_VOICE_FILE", root / "voice.json"))

    async def call(self, text, **kwargs):
        with tools.owner_turn(self.ctx, text, True, **kwargs):
            return await tools.direct_local_action(self.client)

    async def test_original_audio_goes_first_no_name_or_grammar_required(self):
        for text in ("救急 を 開けて くれ ま すか？", "帮我把那个企鹅聊天软件叫出来", "启动QQ"):
            with self.subTest(text=text), tools.owner_turn(self.ctx, text, True, audio=True, wav="audio"):
                self.assertFalse(tools._current.get().names)
                self.assertTrue(tools._current.get().model_launch)
                with patch.object(tools, "local_command", side_effect=AssertionError("classic parser")):
                    self.assertIn("启动", (await tools.direct_local_action(self.client))[1])
                    self.assertIsNone(await tools.direct_local_action(self.client))
                self.assertEqual(self.plan.await_args.args[0], [{"role": "user", "content": [
                    {"type": "input_audio", "input_audio": {"data": "audio", "format": "wav"}}]}])
                self.apps.assert_called_once_with(False, "fixture.exe", "应用「QQ」")
                self.apps.reset_mock()
        self.assertEqual(self.plan.await_count, 3)
        self.open.assert_not_called()

    async def test_typed_free_form_request_and_unavailable_service(self):
        text = "能帮我把那个企鹅聊天软件调出来吗？"
        await self.call(text)
        self.assertEqual(self.plan.await_args.args[0], [{"role": "user", "content": text}])
        self.plan.side_effect = asyncio.TimeoutError()
        await self.call("打开Steam")
        self.assertEqual(self.apps.call_count, 2)
        self.assertEqual(self.resolve.call_args.args[0], "steam")

    async def test_no_local_retry_after_rejection_or_invalid_plan(self):
        for raw in ("{}", "not json", '{"kind":"clarify"}', '{"kind":"app","name":"Steam"}',
                    '{"kind":"site","name":"GPT"}', '{"kind":"app","name":"QQ","path":"test"}'):
            self.plan.return_value = raw
            await self.call("open QQ", audio=True, wav="fixture")
        self.assertEqual(self.plan.await_count, 6)
        self.resolve.assert_not_called()
        self.open.assert_not_called()
        self.apps.assert_not_called()

    async def test_unavailable_service_does_not_turn_an_app_miss_into_a_disk_walk(self):
        self.plan.side_effect = asyncio.TimeoutError()
        self.resolve.return_value = None
        with patch.object(app_catalog, "game_launch", return_value=None):
            reply = await self.call("打开示例程序甲")
        self.assertIn("没有找到", reply[1])
        self.open.assert_not_called()
        self.apps.assert_not_called()

    async def test_no_action_for_status_history_or_attachment(self):
        await self.call("还是没打开呀。")
        await self.call("帮我打开聊天记录")
        await self.call("打开QQ", attached=True)
        self.plan.assert_not_awaited()
        self.apps.assert_not_called()
        self.open.assert_not_called()

    async def test_only_the_owner_can_resume_the_same_validated_target(self):
        self.plan.return_value = '{"kind":"folder","name":"海风美美馆","drive":"F"}'
        target = Path(r"F:\海风美美馆")
        self.open.side_effect = [locations.SearchIncomplete("还没搜完"), locations.FolderRequest(target)]
        await self.call("你打开F盘的海风美美馆有这么难吗？", audio=True, wav="fixture")
        self.assertEqual(self.open.call_args.args[0].location, str(PureWindowsPath(target)))
        self.assertIn("打开啦", (await self.call("继续找"))[1])
        self.assertEqual(self.open.call_args_list[0].args[0], self.open.call_args_list[1].args[0])
        self.assertIn("核对到", (await self.call("还是没打开呀。"))[1])
        self.assertEqual(self.open.call_count, 2)
        self.observe.assert_called_once()
        self.assertEqual(self.observe.call_args.args[0], target)
        self.plan.assert_awaited_once()

    async def test_explorer_error_or_no_visible_window_never_reopens(self):
        self.plan.return_value = '{"kind":"folder","name":"春游图册"}'
        self.open.return_value = locations.FolderRequest(Path(r"F:\春游图册"))
        self.observe.side_effect = [False, OSError()]
        for _ in range(2):
            reply = await self.call("打开春游图册文件夹")
            self.assertIn("还没看到", reply[1])
            self.assertNotIn("春游图册", str(reply))
            await self.call("为什么还没打开呢？")
        self.assertEqual(self.open.call_count, 2)
        self.assertEqual(self.plan.await_count, 2)

    async def test_homepage_and_client_stay_separate(self):
        self.plan.return_value = '{"kind":"site","name":"ChatGPT"}'
        await self.call("GPTを開いて")
        self.apps.assert_called_once()
        self.assertEqual(self.apps.call_args.args[0:2], (True, "https://chatgpt.com/"))
        await self.call("启动GPT客户端")
        self.apps.assert_called_once()
        self.plan.return_value = '{"kind":"app","name":"ChatGPT"}'
        await self.call("启动GPT客户端")
        self.assertEqual(self.apps.call_count, 2)
        self.assertFalse(self.apps.call_args.args[0])

    def test_private_aliases_recover_sound_and_variant_only_when_unambiguous(self):
        folders = {"folders": {"海风美美馆": ["海丰美美馆"], "海风美美馆bt": []}}
        commands._ALIAS_FILE.write_text(json.dumps(folders), encoding="utf-8")
        launch_intent._VOICE_FILE.write_text(json.dumps({"drive_F": {"仮画面": "海风美美馆"}}), encoding="utf-8")
        self.assertEqual(enrolled_folder("仮画面", "", "", "F", spoken=True), "海风美美馆")
        self.assertEqual(enrolled_folder("仮画面", "", "", "G", spoken=True), "仮画面")
        self.assertEqual(enrolled_folder("外语错词", "hai feng mei mei", "", "F", spoken=True), "海风美美馆")
        self.assertEqual(enrolled_folder("海风美美馆", "", "海风美美馆 BT", "F", spoken=True), "海风美美馆bt")
        self.assertEqual(enrolled_folder("海风美美馆2", "hai feng mei mei guan", "", "F", spoken=True), "海风美美馆2")
        folders["folders"]["海风美美馆藏"] = []
        commands._ALIAS_FILE.write_text(json.dumps(folders), encoding="utf-8")
        self.assertEqual(enrolled_folder("外语错词", "hai feng mei mei", "", "F", spoken=True), "外语错词")


class Validation(TestCase):
    def test_a_pause_or_a_conjunction_inside_a_title_does_not_require_another_grammar(self):
        for line in ("打开和平精英", "测试一下。开一下steam", "ちょっとテストします。エフドライブの旅行写真を開けて",
                     "グロくボットをあげてくれますか？", "帮我把「QQ音乐」打开"):
            self.assertTrue(open_request.voice_candidate(line, has_audio=True), line)
        for line in ("打开Steam。启动QQ", "打开Steam和QQ", "打开微信和QQ", "请翻译「打开QQ」", "音量を上げて"):
            self.assertFalse(open_request.voice_candidate(line, has_audio=True), line)

    def test_user_constraints_override_or_reject_a_conflicting_plan(self):
        def action(text, **data):
            return gemini_launch._action(data, NS(text=text, spoken=True))

        command = action("open trip.pdf on F drive", kind="file", name="trip.pdf", drive="D", parents=["2026"])
        self.assertTrue(command.file_only)
        self.assertEqual(command.location, r"F:\2026\trip.pdf")
        self.assertEqual(action("打开F盘", kind="drive", drive="F").location, "F:\\")
        for line, data in [
            ("打开F盘的相册", dict(kind="drive", drive="F")),
            ("打开相册", dict(kind="drive", drive="F")),
            ("打开F盘的相册", dict(kind="app", name="QQ")),
            ("打开一个文件", dict(kind="file", name="example.cmd")),
            ("打开一个目录", dict(kind="folder", name="example", parents=[".."])),
            ("打开某官网", dict(kind="site", name="https://example.org/")),
            ("打开QQ客户端", dict(kind="site", name="ChatGPT")),
        ]:
            with self.subTest(line=line), self.assertRaises(ValueError):
                action(line, **data)

    def test_product_names_and_browser_descriptions(self):
        for text, suggested in (("open Q Q Music", "QQ"), ("启动 QQ 音乐", "QQ"), ("open QQ", "Steam")):
            self.assertTrue(app_catalog.contradicts_product(text, suggested))
        for text, suggested in (("用浏览器打开 B 站", "bilibili"), ("open Q Q Music", "QQ音乐"),
                                ("打开Chrome浏览器", "Google Chrome"), ("VS Codeを開いて", "Visual Studio Code")):
            self.assertFalse(app_catalog.contradicts_product(text, suggested))

    def test_window_matches_only_visible_explorer_at_requested_path(self):
        path = PureWindowsPath(r"F:\Album")
        window = NS(HWND=11, Document=NS(Folder=NS(Self=NS(Path=str(path)))))
        gui = NS(GetClassName=Mock(return_value="CabinetWClass"), IsWindowVisible=Mock(return_value=True),
                 IsIconic=Mock(return_value=False))
        shell = NS(Windows=lambda: [NS(), window])
        self.assertTrue(explorer._matching_window(shell, gui, path))
        self.assertFalse(explorer._matching_window(shell, gui, PureWindowsPath(r"F:\AlbumBT")))
        for check, value in ((gui.IsIconic, True), (gui.IsWindowVisible, False), (gui.GetClassName, "Other")):
            with patch.object(check, "return_value", value):
                self.assertFalse(explorer._matching_window(shell, gui, path))
