"""End-to-end owner dispatch with OS and model boundaries intercepted."""
import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, Mock, patch

from jikimao_server import app_catalog, companion_open as apps, companion_tools as tools
from jikimao_server.desktop_controls import commands, homepages, locations, open_request
from jikimao_server.desktop_controls.name_match import Query
from jikimao_server.model_policy import GEMINI_API


class Listener:
    client = NS(base_url=GEMINI_API, api_key="")

    def __init__(self, response):
        self.response = response
        self.calls = []

    async def chat_completion(self, messages, instruction):
        self.calls.append(messages)
        if isinstance(self.response, Exception):
            raise self.response
        yield self.response


class OpenWorkflow(IsolatedAsyncioTestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.ctx = NS(mcp_client=NS(), agent_engine=NS(_llm=None))
        self.client = self.ctx.mcp_client
        for mod, attr, value in (
            (apps, "memory_dir", lambda: Path(temp.name)),
            (apps, "_config", lambda: {"apps": {}, "trusted_domains": ["chatgpt.com", "bilibili.com"],
                                       "search_sites": apps._SITES, "search_aliases": {}}),
            (apps, "_resolve_app", Mock(return_value="fixture.exe")),
            (apps, "_launch", Mock(return_value="已请求启动应用。")),
            (homepages, "discover", AsyncMock(return_value="https://vendor.example.org/")),
            (tools.policy, "permissions", Mock(return_value=tools.policy.Permissions())),
        ):
            replacement = patch.object(mod, attr, value)
            replacement.start()
            self.addCleanup(replacement.stop)

    async def call(self, text, **options):
        with tools.owner_turn(self.ctx, text, True, **options):
            return await tools.direct_local_action(self.client)

    async def test_websites_bypass_model_and_open_once(self):
        for text, expected in (
            ("GPTを開いて", "https://chatgpt.com/"),
            ("打开 gpt", "https://chatgpt.com/"),
            ("ビリビリは開けますか？開けてくれますか？", "https://www.bilibili.com/"),
            ("open Bilibili", "https://www.bilibili.com/"),
        ):
            with self.subTest(text=text):
                apps._launch.reset_mock()
                with tools.owner_turn(self.ctx, text, True, audio=True):
                    await tools.direct_local_action(self.client)
                    self.assertIsNone(await tools.direct_local_action(self.client))
                self.assertEqual(apps._launch.call_count, 1)
                self.assertEqual(apps._launch.call_args.args[:2], (True, expected))
        homepages.discover.assert_not_awaited()

    async def test_spoken_application_must_reach_the_launcher(self):
        for line, label in (("キキュとか開けてくれますか？", "QQ"),
                            ("救急 を 开け て くれ、お願い。", "QQ"),
                            ("グロくボットをあげてくれますか？", "Grok Bot")):
            with self.subTest(line=line):
                apps._launch.reset_mock()
                await self.call(line, audio=True)
                apps._launch.assert_called_once_with(False, "fixture.exe", f"应用「{label}」")

    async def test_audio_can_recover_a_brand_missing_from_the_transcript_before_disk_search(self):
        listener = self.ctx.agent_engine._llm = Listener('{"kind":"app","name":"Grok Bot","drive":""}')
        apps._resolve_app.side_effect = lambda k, config: "fixture.exe" if k == "grokbot" else None
        with patch.object(locations, "open_location") as disk, \
                patch.object(app_catalog, "game_launch", return_value=None), \
                patch.object(app_catalog, "resolve_spoken_app", return_value=None):
            for text in ("打开rolockbot。", "启动罗乐波特。", "ロックボトをつけて。"):
                with self.subTest(text=text), tools.owner_turn(self.ctx, text, True, audio=True, wav="fixture"):
                    apps._launch.reset_mock()
                    listener.calls.clear()
                    reply = await tools.direct_local_action(self.client)
                    self.assertIsNone(await tools.direct_local_action(self.client))
                    self.assertIn("启动", reply[1])
                    self.assertNotIn("kind", str(reply))
                    audio = {"type": "input_audio", "input_audio": {"data": "fixture", "format": "wav"}}
                    self.assertEqual(listener.calls, [[{"role": "user", "content": [audio]}]])
                    apps._launch.assert_called_once_with(False, "fixture.exe", "应用「Grok Bot」")
            disk.assert_not_called()

    async def test_audio_has_no_authority_to_launch_from_a_report_attachment_or_other_action(self):
        listener = self.ctx.agent_engine._llm = Listener('{"kind":"app","name":"Steam"}')
        for text in ("不要打开Steam", "别帮我启动Steam", "打开Steam了吗", "打开Steam和QQ", "打开Steam再打开QQ",
                     "我刚才说打开Steam", "帮我翻译打开Steam", "昨天打开Steam", "你能打开软件吗",
                     "打开那个软件", "你知道怎么打开Steam吗", "どうして開いてくれないの",
                     "Steamを開けないで", "Steamを開いてって言った", "don't open Steam"):
            with self.subTest(text=text):
                await self.call(text, audio=True, wav="fixture")
        await self.call("スチムをつけて", audio=True, wav="fixture", attached=True)
        with tools.owner_turn(self.ctx, "打开Steam", False, audio=True, wav="fixture"):
            self.assertIsNone(await tools.direct_local_action(self.client))
        self.assertEqual(listener.calls, [])
        apps._launch.assert_not_called()

    async def test_malformed_or_cross_kind_audio_cannot_launch(self):
        listener = self.ctx.agent_engine._llm = Listener("")
        for data in ('{}', '{"kind":"app","name":"Steam","args":"--help"}',
                     '{"kind":"app","name":"QQ --arg"}', '{"kind":"app","name":"PowerShell"}',
                     '{"kind":"app","name":"Steam.exe"}', '{"kind":"app","name":"D:/Demo.exe"}',
                     '{"kind":"app","name":"Steam","drive":"E"}', '{"kind":"site","name":"Steam"}',
                     'bad json', 'x'*260, asyncio.TimeoutError(), RuntimeError("private")):
            listener.response = data
            listener.calls.clear()
            reply = await self.call("ロックボトをつけて。", audio=True, wav="fixture")
            self.assertEqual(len(listener.calls), 1)
            self.assertNotIn("private", str(reply))
        listener.response = '{"kind":"app","name":"Steam"}'
        with patch.object(locations, "open_location", return_value=locations.SearchIncomplete("还没搜完")):
            await self.call("打开旅行计划文件夹", audio=True, wav="fixture")
        apps._launch.assert_not_called()

    async def test_known_app_miss_or_failed_dispatch_never_substitutes_another_app(self):
        listener = self.ctx.agent_engine._llm = Listener('{"kind":"app","name":"QQ音乐"}')
        with patch.object(locations, "open_location") as disk, patch.object(app_catalog, "game_launch", return_value=None):
            apps._resolve_app.return_value = None
            self.assertIn("没有找到", (await self.call("打开QQ音乐", audio=True, wav="fixture"))[1])
            apps._launch.assert_not_called()
            apps._resolve_app.return_value = "fixture.exe"
            listener.response = '{"kind":"app","name":"QQ"}'
            await self.call("打开QQ音乐", audio=True, wav="fixture")
            apps._launch.assert_not_called()
            listener.response = '{"kind":"app","name":"Grok Bot"}'
            apps._launch.return_value = apps.ActionFailure("无法打开")
            await self.call("打开罗乐波特", audio=True, wav="fixture")
            apps._launch.assert_called_once()
            self.assertEqual(len(listener.calls), 3)
            disk.assert_not_called()

    async def test_superseded_audio_lookup_cannot_dispatch(self):
        ready, finish = asyncio.Event(), asyncio.Event()

        async def listen(*args):
            ready.set()
            await finish.wait()
            yield '{"kind":"app","name":"Steam"}'

        self.ctx.agent_engine._llm = NS(client=Listener.client, chat_completion=listen)
        apps._resolve_app.side_effect = lambda k, config: "fixture.exe" if k == "steam" else None
        with patch.object(app_catalog, "game_launch", return_value=None), \
                patch.object(app_catalog, "resolve_spoken_app", return_value=None):
            task = asyncio.create_task(self.call("启动卡卡卡", audio=True, wav="fixture"))
            await asyncio.wait_for(ready.wait(), timeout=2)
            await self.call("取消")
            finish.set()
            await task
        apps._launch.assert_not_called()

    async def test_languages_direct(self):
        for text in ("Ouvre QQ", "Öffne QQ", "Открой QQ", "QQ를 열어줘", "Por favor, abre QQ",
                     "Apri QQ", "افتح QQ", "QQ खोलो", "Abra QQ", "Buka QQ", "Otwórz QQ"):
            with self.subTest(text=text):
                apps._launch.reset_mock()
                self.assertTrue(commands.independent_voice_command(text))
                await self.call(text)
                apps._launch.assert_called_once_with(False, "fixture.exe", "应用「QQ」")

    async def test_website_lookup_confirmation_and_receipt(self):
        reply = await self.call("打开云朵科技的官网")
        self.assertIn("vendor.example.org", reply[1])
        self.assertIn("确认", reply[1])
        apps._launch.assert_not_called()
        await self.call("好 的")
        self.assertEqual(apps._launch.call_count, 1)
        await self.call("云朵科技の公式サイトを開いて")
        self.assertEqual(apps._launch.call_count, 2)
        homepages.discover.assert_awaited_once()
        self.assertEqual(homepages.discover.await_args.args[0], "云朵科技")

    async def test_no_source_opens_only_a_search(self):
        homepages.discover.return_value = ""
        reply = await self.call("打开云朵科技的官网")
        self.assertIn("搜索结果", reply[1])
        self.assertEqual(apps._launch.call_count, 1)
        self.assertTrue(apps._launch.call_args.args[1].startswith("https://www.google.com/search?"))

    async def test_disabled_research_and_attachments(self):
        tools.policy.permissions.return_value = tools.policy.Permissions(research=False)
        self.assertIn("已关闭", (await self.call("打开云朵科技的官网"))[1])
        await self.call("打开QQ", attached=True)
        await self.call("打开云朵科技的官网", attached=True)
        apps._launch.assert_not_called()
        homepages.discover.assert_not_awaited()

    async def test_no_late_launch_after_another_turn(self):
        ready, finish = asyncio.Event(), asyncio.Event()

        async def discover(*args):
            ready.set()
            await finish.wait()
            return "https://chatgpt.com/"

        homepages.discover.side_effect = discover
        pending = asyncio.create_task(self.call("打开云朵科技官网"))
        await asyncio.wait_for(ready.wait(), timeout=2)
        await self.call("算了")
        finish.set()
        self.assertIn("取消", (await pending)[1])
        apps._launch.assert_not_called()

    async def test_semantic_bridge_accepts_only_bounded_owner_targets(self):
        class Assistant:
            response = '{"kind":"app","name":"QQ"}'
            async def chat_completion(self, messages, system):
                yield self.response

        self.ctx.agent_engine._llm = helper = Assistant()
        await self.call("Could we pull up QQ for a minute?")
        apps._launch.assert_called_once_with(False, "fixture.exe", "应用「QQ」")
        apps._launch.reset_mock()
        for response in ('{"kind":"app","name":"Steam"}', '{"kind":"site","name":"unrelated"}',
                         '{"kind":"open","name":"QQ","args":"extra"}', '{"kind":"app","name":"QQ.exe"}'):
            helper.response = response
            self.assertIsNone(await self.call("Could we pull up QQ for a minute?"))
        helper.response = '{"kind":"app","name":"QQ"}'
        for text in ("don't open QQ", "Ne lance pas QQ", "翻译打开QQ", "昨天为什么打不开QQ",
                     "QQを開けないで", "QQ 열지 마", "If you open QQ", "不要打开QQ", "打开QQ然后删除文件"):
            await self.call(text)
        apps._launch.assert_not_called()

    async def test_resume_matches_next_turn_only(self):
        with patch.object(locations, "open_location", side_effect=[
                locations.SearchIncomplete("还没搜完"), "已请求打开文件夹。"]) as open_file:
            await self.call("打开旅行计划文件夹")
            await self.call("继续找")
            self.assertEqual(open_file.call_count, 2)
            self.assertEqual(open_file.call_args_list[0].args[0], open_file.call_args_list[1].args[0])
            await self.call("继续找")
            self.assertEqual(open_file.call_count, 2)

    def test_spoken_repetition_needs_matching_onsets_and_a_drive(self):
        self.assertEqual(Query("心配未未踊る").score("新番美美馆"), 0)
        query = Query("心配未未踊る", spoken_drive=True)
        self.assertGreater(query.score("新番美美馆"), 0)
        self.assertEqual(query.score("新番亮亮馆"), 0)
        self.assertEqual(query.score("新番美丽馆"), 0)

    def test_source_corroboration(self):
        item = {"content": {"parts": [{"text": "vendor.org"}]},
                "groundingMetadata": {"groundingChunks": [
                    {"web": {"uri": "https://wrong.org/path", "title":"vendor.org"}}]}}
        self.assertFalse(homepages.verified_home(item))
        item["groundingMetadata"]["groundingChunks"][0]["web"]["uri"] = "https://www.vendor.org/info"
        self.assertEqual(homepages.verified_home(item), "https://vendor.org/")
        for value in ("https://vendor.org/get.exe", "http://insecure.org", "https://abc:123@fake.org",
                      "https://127.0.0.1", "https://x.local", "https://local.lan", "https://foo.org:88"):
            self.assertFalse(homepages.domain(value))

    async def test_spoken_drive_after_retry_preamble(self):
        from jikimao_server.desktop_controls.name_match import Query
        text = "ねね、もう一度試してみます エフドライブの海ファミミを大開けで。"
        corrected = commands.voice_command_text(text)
        self.assertEqual(commands.location_command(corrected).location, r"F:\海ファミミ")
        self.assertGreater(Query("海ファミミ", spoken_drive=True).score("海风美美馆"), 0)
        self.assertEqual(Query("海ファミミ", spoken_drive=True).score("山风美美馆"), 0)
        for line in ("昨日エフドライブの海ファミミを大開けで", "翻訳して、エフドライブの海ファミミを大開けで",
                     "エフドライブの海ファミミを開けないで"):
            self.assertEqual(commands.voice_command_text(line), line)

    async def test_diagnostics_do_not_become_dialogue_or_permission_claims(self):
        message = "还没搜完。说「继续找」就能接着搜，也可以换个关键词。"
        with patch.object(locations, "open_location", return_value=locations.SearchIncomplete(message)) as run:
            ja, zh = await self.call("打开海风照片文件夹")
            self.assertNotIn("继续找", zh)
            self.assertIn("再找", zh)
            self.assertIn("探そう", ja)
            pair = await self.call("何 で いる の ? 何 で でき ない の ? いやあ")
            self.assertIn("名字", pair[1])
            self.assertNotIn("权限", pair[1])
            run.assert_called_once()

    async def test_voice_plan_uses_the_original_drive_without_speaking_json(self):
        class Assistant:
            client = NS(base_url=GEMINI_API,api_key="")
            async def chat_completion(self, messages, instruction):
                assert messages[0]["content"][0]["type"] == "input_audio"
                yield '{"kind":"folder","name":"旅行照片","drive":"D"}'

        self.ctx.agent_engine._llm = Assistant()
        with patch.object(locations, "open_location", return_value="已请求打开文件夹。") as run:
            reply = await self.call("イードライブの海ファミミを大開けで", audio=True, wav="fixture")
            run.assert_called_once()
            self.assertEqual(run.call_args.args[0].location, r"E:\旅行照片")
            self.assertNotIn("drive", str(reply))
            self.assertNotIn("已请求", str(reply))
