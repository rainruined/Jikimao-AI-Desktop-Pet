"""Only a new Chinese self-introduction by the stock cat uses her Chinese name."""
from contextlib import ExitStack
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

from jikimao_server import conversation_language as language
from jikimao_server.agent import bilingual
from jikimao_server.agent.agents.basic_memory_agent import BasicMemoryAgent
from jikimao_server.agent.input_types import BatchInput, TextData, TextSource
from jikimao_server.memory_scope import DEFAULT_ROLE, bind_role
from jikimao_server.role_studio import PUBLIC_PERSONA
from jikimao_server.service_context import ServiceContext


class CatName(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        root = Path(stack.enter_context(TemporaryDirectory()))
        stack.enter_context(patch.dict(os.environ, {
            "JIKIMAO_PORTABLE": "1", "JIKIMAO_MEMORY_DIR": str(root / "memory"),
            "JIKIMAO_HISTORY_DIR": str(root / "history"),
            "JIKIMAO_MEMORY_FILE": "", "JIKIMAO_ANIME_MEMORY_FILE": "",
        }))
        self.prefetch = stack.enter_context(patch.object(bilingual.speech, "start"))

    async def ask(self, reply, mode="zh", *, role=DEFAULT_ROLE, persona=PUBLIC_PERSONA, translation="", old=None):
        self.prefetch.reset_mock()
        self.calls = []

        async def respond(messages, system):
            self.calls.append(messages)
            if system.startswith("只翻译"):
                yield translation
            else:
                for character in reply:
                    yield character

        with bind_role(role):
            language.save_language(language.ConversationLanguage(language=mode))
            with language.language_turn():
                context = NS(system_config=NS(tool_prompts={}), live2d_model=None)
                prompt = await ServiceContext.construct_system_prompt(
                    context, persona + "\n\n" + language.DEFAULT_REPLY_RULE)
                self.agent = BasicMemoryAgent(
                    llm=NS(chat_completion=respond), system=prompt,
                    live2d_model=NS(extract_emotion=lambda tag: [tag]))
                if old:
                    self.agent._memory.append(old)
                question = BatchInput([TextData(TextSource.INPUT, "介绍一下你自己")], metadata={})
                return [(out.display_text.text, out.tts_text, out.actions.expressions)
                        async for out in self.agent.chat(question)]

    async def test_stock_chinese_greeting_and_new_memory_match_without_rewriting_history(self):
        old = {"role": "assistant", "content": "我是 jikimao。"}
        original = old.copy()
        line, = await self.ask("[smile]我是 jikimao，很高兴认识你！", old=old)
        self.assertEqual(line, ("我是极其猫，很高兴认识你！", "我是极其猫，很高兴认识你！", ["[smile]"]))
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(old, original)
        self.assertEqual(self.agent._memory[0], original)
        self.assertEqual(self.agent._memory[-1]["content"], line[0])
        history = "【日】私はjikimaoだよ。\n【中】我是 jikimao。"
        self.assertEqual(bilingual.history(history), history)

    async def test_default_and_explicit_pairs_localize_only_the_chinese_row(self):
        for mode, label, spoken in (
                ("default", "日", "私はjikimaoだよ。"), ("ja-zh", "日", "私はjikimaoだよ。"),
                ("en-zh", "英", "I'm jikimao."), ("ko-zh", "韩", "나는 jikimao야.")):
            with self.subTest(mode=mode):
                line, = await self.ask(f"【{label}】{spoken}\n【中】我叫 Jikimao！", mode)
                self.assertEqual(line[:2], (spoken + "\n我叫极其猫！", spoken))
                self.assertEqual(self.agent._memory[-1]["content"], f"【{label}】{spoken}\n【中】我叫极其猫！")
                self.assertEqual(len(self.calls), 1)

    async def test_chinese_first_prefetch_and_streaming_emit_each_pair_once(self):
        out = await self.ask("[joy]【中】你好，我是 jikimao。\n【英】Hi, I'm jikimao.\n"
                             "【中】今天见到你真好！\n【英】So good to see you!", "zh-en")
        self.assertEqual([line[1] for line in out], ["你好，我是极其猫。", "今天见到你真好！"])
        self.assertEqual(out[0][0], "你好，我是极其猫。\nHi, I'm jikimao.")
        self.assertEqual(self.prefetch.call_args_list[0].args, ("你好，我是极其猫。", "[joy]"))
        self.assertNotIn("我是 jikimao", self.agent._memory[-1]["content"])

    async def test_repaired_subtitle_and_repaired_source_are_corrected(self):
        for mode, source, translation, caption, spoken in (
                ("default", "【日】私はjikimaoだよ。", "我是 jikimao。",
                 "私はjikimaoだよ。\n我是极其猫。", "私はjikimaoだよ。"),
                ("en-zh", "【英】I'm jikimao.", "我是 jikimao。", "I'm jikimao.\n我是极其猫。", "I'm jikimao."),
                ("zh-en", "【中】我叫 jikimao！", "I'm jikimao.", "我叫极其猫！\nI'm jikimao.", "我叫极其猫！")):
            with self.subTest(mode=mode):
                line, = await self.ask(source, mode, translation=translation)
                self.assertEqual(line[:2], (caption, spoken))
                self.assertEqual(len(self.calls), 2)
                self.assertIn("极其猫", self.agent._memory[-1]["content"])

    async def test_shared_appearance_custom_name_and_edited_personas_keep_their_own_words(self):
        for role, persona in (
                ("grokchan", PUBLIC_PERSONA), ("another", PUBLIC_PERSONA),
                (DEFAULT_ROLE, "【角色核心】\nYour name is 小雪.\n" + PUBLIC_PERSONA),
                (DEFAULT_ROLE, PUBLIC_PERSONA + "\n我的自称是 jikimao。"),
                (DEFAULT_ROLE, PUBLIC_PERSONA.splitlines()[0] + "\n我的自称是 jikimao。")):
            with self.subTest(role=role, persona=persona[:12]):
                line, = await self.ask("我叫 jikimao。", role=role, persona=persona)
                self.assertEqual(line[:2], ("我叫 jikimao。", "我叫 jikimao。"))
                self.assertEqual(self.agent._memory[-1]["content"], "我叫 jikimao。")
        for mode, text in (("en", "I'm jikimao."), ("ja", "私はjikimaoだよ。"), ("ko", "나는 jikimao야.")):
            with self.subTest(mode=mode):
                line, = await self.ask(text, mode)
                self.assertEqual(line[:2], (text, text))

    async def test_quoted_examples_code_urls_and_identifiers_stay_literal(self):
        for text in ("「我是 jikimao。」", "她说：“我是 jikimao。”", "我是 jikimao_001。",
                     "我是 jikimao 的作者。", "我是 jikimao.example。", "我是 jikimao/README.md。",
                     "我是 \x60jikimao\x60。", "项目网址是 https://example.org/jikimao。"):
            with self.subTest(text=text):
                line, = await self.ask(text)
                self.assertEqual(line[0], text)
        line, = await self.ask("\x60我是 jikimao。\x60")
        self.assertIn("我是 jikimao。", line[0])
        for mode, source in (("default", "【日】私はjikimaoだよ。"), ("en-zh", "【英】I'm jikimao.")):
            line, = await self.ask(source, mode, translation="\x60我是 jikimao。\x60")
            self.assertTrue(line[0].endswith("\n我是 jikimao。"))
        line, = await self.ask("我是 jikimao，链接是 https://example.org/jikimao。")
        self.assertEqual(line[0], "我是极其猫，链接是 https://example.org/jikimao。")
        line, = await self.ask("我叫jikimao喵！")
        self.assertEqual(line[0], "我叫极其猫喵！")
