"""Offline desktop language tests. The HTTP app, settings and replies are all fixtures."""
import asyncio
from contextlib import ExitStack
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import AsyncMock, Mock, patch

from fastapi import FastAPI
import httpx

from jikimao_server import conversation_language as language, jikimao_tap as tap, owner_identity as identity
from jikimao_server.agent import bilingual
from jikimao_server.agent.agents.basic_memory_agent import BasicMemoryAgent
from jikimao_server.agent.input_types import BatchInput, TextData, TextSource
from jikimao_server.conversations import conversation_utils, single_conversation as single
from jikimao_server.jikimao_api import init_jikimao_api_routes
from jikimao_server.memory_scope import bind_role


SYSTEM = ("Keep this character and always respect privacy."
          "逐句按【日】自然简短的日语。【中】对应的简体中文翻译。的格式交替输出。")
SAMPLES = {"ja": "おかえりなさい！", "zh": "欢迎回来！", "ko": "어서 와요!", "en": "Welcome back!"}


class LanguageTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        stack.enter_context(patch.dict(os.environ, {
            "JIKIMAO_PORTABLE": "1", "JIKIMAO_DEV_PREVIEW": "0",
            "JIKIMAO_MEMORY_DIR": str(self.root / "memory"),
            "JIKIMAO_HISTORY_DIR": str(self.root / "history"),
            "JIKIMAO_MEMORY_FILE": "", "JIKIMAO_ANIME_MEMORY_FILE": "",
        }))
        stack.enter_context(patch.object(identity, "_role_addresses", {}))
        self.calls = []
        self.chunks = []

        async def send(messages, system):
            self.calls.append((messages, system))
            for chunk in self.chunks:
                yield chunk

        self.agent = BasicMemoryAgent(
            llm=NS(chat_completion=send), live2d_model=NS(extract_emotion=lambda tag: [tag]),
            system=SYSTEM)

    def choose(self, value):
        language.save_language(language.ConversationLanguage(language=value))

    async def ask(self, text, **meta):
        frame = BatchInput([TextData(TextSource.INPUT, text)], metadata=meta)
        with language.language_turn():
            return [event async for event in self.agent.chat(frame)]

    async def test_rest_is_strict_atomic_local_and_independent_of_identity_and_voice(self):
        app = FastAPI()
        app.include_router(init_jikimao_api_routes(NS()))
        url = "/api/jkm/conversation-language"
        self.assertFalse(language._path().exists())
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://fixture") as api:
            self.assertEqual((await api.get(url)).json(), {"language": "default"})
            self.assertFalse(language._path().exists())
            for code in ("ja", "zh", "ko", "default", "en"):
                body = {"language": code}
                self.assertEqual((await api.post(url, json=body)).json(), body)
                self.assertEqual((await api.get(url)).json(), body)
                self.assertEqual(json.loads(language._path().read_text("utf-8")), body)
            for bad in ({}, {"language": True}, {"language": "fr"}, {"language": "ja", "voice": "ja"}):
                self.assertEqual((await api.post(url, json=bad)).status_code, 422)
            self.assertEqual(language.current_language(), "en")
            self.assertFalse(identity._path().exists())
            language._path().write_text("broken", encoding="utf-8")
            self.assertEqual((await api.get(url)).json(), {"language": "default"})

    async def test_only_unspecified_forms_of_address_follow_the_language(self):
        for code, name in (("default", "ご主人様"), ("zh", "ご主人様"), ("ja", "ご主人様"),
                           ("en", "Master"), ("ko", "주인님")):
            self.choose(code)
            self.assertEqual(identity.owner_address().identity.address_as, name)
            self.assertIn(name, identity.identity_block())
        self.assertFalse(identity._path().exists())
        identity.save_identity(identity.OwnerIdentity(address_as="Sora"))
        identity.publish_role_addresses({"other": "Captain"})
        for code in ("en", "ko", "zh", "default"):
            self.choose(code)
            self.assertEqual(identity.owner_address().identity.address_as, "Sora")
            with bind_role("other"):
                self.assertEqual(identity.owner_address().identity.address_as, "Captain")

    async def test_single_language_keeps_one_caption_and_history_without_translation(self):
        for code, expected in SAMPLES.items():
            self.choose(code)
            self.chunks = list("<think>private analysis</think>[smile]" + expected)
            event, = await self.ask("我回来了")
            self.assertEqual(event.display_text.text, expected)
            self.assertEqual(event.tts_text, expected)
            self.assertEqual(event.actions.expressions, ["[smile]"])
            self.assertEqual(self.agent._memory[-1], {"role": "assistant", "content": expected})
            system = self.calls[-1][1]
            self.assertIn(language._REPLY[code], system)
            self.assertIn("respect privacy", system)
            self.assertNotIn("逐句按", system)
        self.assertEqual(len(self.calls), len(SAMPLES))
        self.assertNotIn("private analysis", str(self.agent._memory))
        self.choose("default")
        self.chunks = ["【日】ただいま！\n【中】我回来了！"]
        event, = await self.ask("继续聊吧")
        self.assertEqual(event.display_text.text, "ただいま！\n我回来了！")
        self.assertIn("逐句按", self.calls[-1][1])
        self.assertNotIn("【本轮对话语言】", self.calls[-1][1])
        self.assertIn("Welcome back!", str(self.calls[-1][0]))
        self.assertIn("おかえりなさい！", str(bilingual.filtered_history(self.agent._memory)))

    async def test_old_multilingual_output_and_hidden_channels_cannot_leak_other_lines(self):
        for code, expected in SAMPLES.items():
            self.choose(code)
            self.chunks = ["<think>内部指示", "</think>【日】おかえりなさい！\n【中】欢迎回来！\n",
                           "【英】Welcome back!\n【韩】어서 와요!"]
            event, = await self.ask("hello")
            self.assertEqual(event.display_text.text, expected)
        self.assertEqual(len(self.calls), 4)
        self.choose("zh")
        self.chunks = ["ご主人様，晚安。"]
        event, = await self.ask("晚安")
        self.assertEqual(event.display_text.text, self.chunks[0])

    async def test_sentences_keep_their_spacing_and_exclude_response_drafts(self):
        for code, first, second, space in (
                ("en", "I need a hug.", "I will miss you!", " "),
                ("ko", "잘 자요.", "내일 봐요!", " "),
                ("zh", "晚安。", "明天见！", ""),
                ("ja", "おやすみ。", "また明日！", "")):
            self.choose(code)
            self.chunks = ["I should respond in English.\n", first, "\n", second]
            events = await self.ask("Goodnight.")
            self.assertEqual([e.display_text.text for e in events], [first, second])
            expected = first + space + second
            self.assertEqual(self.agent._memory[-1]["content"], expected)
            self.assertEqual(bilingual.filtered_history(self.agent._memory)[-1]["content"], expected)

    async def test_watch_silence_and_guest_boundaries_survive_language_selection(self):
        self.choose("ko")
        self.chunks = ["어서 와요!\n[silent]"]
        prompt = "発言する時は【日】に続けて一言、改行して【中】に同じ意味の自然な簡体字訳を必ず一つ。"
        self.assertEqual(await self.ask(prompt, proactive_speak=True, watching_screen=True, skip_memory=True), [])
        self.assertNotIn("【日】", str(self.calls[-1][0]))
        self.chunks = ["신기하네요!\n다음 장면도 궁금해요."]
        event, = await self.ask(prompt, proactive_speak=True, watching_screen=True, skip_memory=True)
        self.assertEqual(event.display_text.text, "신기하네요!")
        self.chunks = ["안녕하세요."]
        await self.ask("hello", speaker="stranger")
        self.assertFalse(self.agent._memory)
        self.assertNotIn("주인님", self.calls[-1][1])

    async def test_tool_status_passes_once_without_exposing_hidden_text(self):
        self.choose("en")
        status = {"type": "tool_call_status", "status": "running", "tool_name": "example"}

        async def source():
            for piece in ("<think>never", status, " show this</think>", "[wink_l]Ready!"):
                yield piece

        with language.language_turn():
            result = [item async for item in bilingual.render_single(source(), self.agent, {}, "en")]
        self.assertEqual(result[0], status)
        self.assertEqual(result[1][1].text, "Ready!")
        self.assertEqual(self.agent._memory, [{"role": "assistant", "content": "Ready!"}])
        self.assertFalse(self.calls)

    async def test_running_turn_pins_language_and_future_turn_reads_the_new_choice(self):
        self.choose("en")
        with language.language_turn():
            self.choose("ko")
            self.assertEqual(language.current_language(), "en")
            self.assertEqual(await asyncio.to_thread(language.current_language), "en")
            self.assertIn("Master", identity.identity_block())
            with language.language_turn():
                self.assertEqual(language.current_language(), "ko")
            self.assertEqual(language.current_language(), "en")
        self.assertEqual(language.current_language(), "ko")

    async def test_single_turn_does_not_translate_again_or_repeat_the_local_action(self):
        ctx = NS(character_config=NS(conf_uid="demo", human_name="ご主人様", character_name="demo", avatar=""),
                 mcp_client=NS(), agent_engine=self.agent, history_uid="", asr_engine=None,
                 tts_engine=NS(language="zh", async_generate_audio=AsyncMock(return_value=None), remove_file=Mock()),
                 translate_engine=Mock(), live2d_model=self.agent._live2d_model)
        send = AsyncMock()
        with (patch.object(single.companion_tools, "direct_local_action",
                           AsyncMock(return_value=("フォルダー、開いたよ。", "文件夹打开啦。"))) as action,
              patch.object(single.companion_tools, "local_choice_labels", return_value=""),
              patch.object(single.jikimao_reminders, "bump_owner_turn"),
              patch.object(single.jikimao_idle_peek, "note_activity"),
              patch.object(conversation_utils.message_handler, "wait_for_response", AsyncMock(return_value=True)),
              patch.object(conversation_utils.jikimao_voiceprint, "note_pet_playback_done")):
            for index, (code, expected) in enumerate((
                    ("zh", "文件夹打开啦。"), ("ja", "フォルダー、開いたよ。"),
                    ("en", "The folder is open."), ("ko", "폴더가 열렸어요.")), 1):
                self.choose(code)
                result = await single.process_single_conversation(ctx, send, "test", "打开示例")
                self.assertEqual(result, expected)
                self.assertEqual(self.agent._memory[-1]["content"], result)
                self.assertEqual(action.await_count, index)
        ctx.translate_engine.translate.assert_not_called()
        self.assertFalse(self.calls)

    async def test_tap_uses_matching_caption_and_never_plays_a_cached_foreign_voice(self):
        self.choose("ko")
        ctx = NS(character_config=NS(conf_uid="demo", character_name="demo", avatar=""),
                 agent_engine=NS(_memory=[]), tts_engine=NS(language="ja"))
        send = AsyncMock()
        with (patch.object(tap, "_memo", {}), patch.object(tap, "pop_queued") as queued,
              patch.object(tap, "_schedule") as schedule, patch.object(tap, "audio_for") as render):
            await tap.react(ctx, send, "head", 1)
        line = json.loads(send.await_args_list[1].args[0])["display_text"]["text"]
        self.assertIn(line, tap._TAP_LINES["ko"]["head1"])
        self.assertEqual(ctx.agent_engine._memory[-1]["content"], line)
        queued.assert_not_called()
        schedule.assert_not_called()
        render.assert_not_awaited()
