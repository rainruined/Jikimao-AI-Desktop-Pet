"""Offline pair framing from chat output to speech selection and short-term memory."""
from contextlib import ExitStack
from itertools import permutations
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

from jikimao_server import conversation_language as settings
from jikimao_server.agent import bilingual
from jikimao_server.agent.agents.basic_memory_agent import BasicMemoryAgent, _format_tool_receipt
from jikimao_server.agent.input_types import BatchInput, TextData, TextSource


LINES = {"en": "I saved you a seat.", "zh": "给你留了个位子。", "ko": "네 자리를 맡아 뒀어.", "ja": "席を取っておいたよ。"}
MORE = {"en": "Don't make it weird.", "zh": "别想太多。", "ko": "이상하게 생각하지 마.", "ja": "勘違いしないでよ。"}
SYSTEM = "Stay in character. 逐句按【日】自然简短的日语。【中】对应的简体中文翻译。的格式交替输出。"


def caption(languages, table=LINES, marked=False):
    return "\n".join((settings.LANG_TAGS[key] if marked else "") + table[key] for key in languages)


class PairRendering(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        base = Path(stack.enter_context(TemporaryDirectory()))
        stack.enter_context(patch.dict(os.environ, {
            "JIKIMAO_MEMORY_DIR": str(base / "memory"), "JIKIMAO_HISTORY_DIR": str(base / "chat"),
            "JIKIMAO_MEMORY_FILE": "", "JIKIMAO_ANIME_MEMORY_FILE": "", "JIKIMAO_PORTABLE": "1",
        }))
        self.calls = []
        self.prefetch = []
        self.translation = ""
        self.cursor = 0
        stack.enter_context(patch.object(bilingual.speech, "start",
            side_effect=lambda text, expression: self.prefetch.append((text, expression, self.cursor))))

        async def send(messages, system):
            self.calls.append((messages, system))
            if system.startswith("只翻译"):
                yield self.translation
                return
            for self.cursor, item in enumerate(self.chunks):
                yield item
            self.cursor += 1

        self.agent = BasicMemoryAgent(llm=NS(chat_completion=send),
                                      live2d_model=NS(extract_emotion=lambda tag: [tag]), system=SYSTEM)

    async def ask(self, chunks, mode="en-zh", *, question="你还在吗？", **meta):
        settings.save_language(settings.ConversationLanguage(language=mode))
        self.chunks = chunks
        frame = BatchInput([TextData(TextSource.INPUT, question)], metadata=meta)
        with settings.language_turn():
            return [(event.display_text.text, event.tts_text, event.actions.expressions, self.cursor)
                    async for event in self.agent.chat(frame)]

    async def test_all_orders_streaming_and_mixed_marker_order(self):
        for languages in permutations(LINES, 2):
            with self.subTest(languages=languages):
                mode = "-".join(languages)
                tagged = caption(languages, marked=True)
                answer = "[joy]" + tagged + "\n[shy]" + caption(languages[::-1], MORE, marked=True)
                self.prefetch.clear()
                out = await self.ask(list(answer), mode)
                self.assertEqual([row[:3] for row in out], [
                    (caption(languages), LINES[languages[0]], ["[joy]"]),
                    (caption(languages, MORE), MORE[languages[0]], ["[shy]"]),
                ])
                self.assertEqual(self.prefetch[0][:2], (LINES[languages[0]], "[joy]"))
                self.assertLess(self.prefetch[0][2], out[0][3])
                self.assertLess(out[0][3], len(answer) - 1)
                self.assertEqual(self.agent._memory[-1]["content"],
                                 tagged + "\n" + caption(languages, MORE, marked=True))
                self.assertIn(settings.LANG_TAGS[languages[0]], self.calls[-1][1])
                self.assertNotIn("逐句按", self.calls[-1][1])
        self.assertEqual(len(self.calls), 12)

    async def test_unmarked_and_partly_marked_answers(self):
        for languages in permutations(LINES, 2):
            first, second = languages
            for line in (caption(languages), caption(languages[::-1]), settings.LANG_TAGS[first] + caption(languages),
                         LINES[first] + "\n" + settings.LANG_TAGS[second] + LINES[second]):
                with self.subTest(line=line):
                    pairs, orphan = bilingual._read_selected(line, languages)
                    self.assertIsNone(orphan)
                    self.assertEqual([p.rows for p in pairs], [(LINES[first], LINES[second])])
        out = await self.ask(["[EN]Hello,\n", "my friend.\n", "中文：你好啊，朋友。"])
        self.assertEqual(out[0][:2], ("Hello, my friend.\n你好啊，朋友。", "Hello, my friend."))
        self.assertEqual(len(self.calls), 1)

    async def test_protected_channels_and_actions_do_not_leak(self):
        answer = ("<think>【英】Don't reveal this.【中】秘密。</think>"
                  "<|channel|>analysis<|message|>【英】Hidden.【中】秘密。<|end|>"
                  "~~~\n【英】Internal plan.【中】秘密。\n~~~\n"
                  "【英】I should respond in English.\n【中】给用户回复英语。\n"
                  "[joy]【英】Back already?【中】这就回来了？")
        out = await self.ask(list(answer))
        self.assertEqual([row[:3] for row in out], [("Back already?\n这就回来了？", "Back already?", ["[joy]"])])
        self.assertEqual([row[0] for row in self.prefetch], ["Back already?"])
        self.assertEqual(self.agent._memory[-1]["content"], "【英】Back already?\n【中】这就回来了？")
        self.assertEqual(len(self.calls), 1)

    async def test_only_a_visible_orphan_is_sent_for_one_bounded_repair(self):
        self.translation = "나 왔어!"
        out = await self.ask(["<reasoning>私密内容</reasoning>【英】I'm back!"], "en-ko")
        self.assertEqual(out[0][:2], ("I'm back!\n나 왔어!", "I'm back!"))
        self.assertEqual(self.calls[1][0], [{"role": "user", "content": "I'm back!"}])
        self.assertEqual(len(self.calls), 2)
        self.translation = "<think>secret</think>"
        first, = await self.ask(["【英】You win!"])
        second, = await self.ask(["【中】你赢了！"])
        self.assertEqual(first[:2], ("You win!\n", "You win!"))
        self.assertEqual(second[:2], ("\n你赢了！", ""))
        self.assertEqual(len(self.calls), 6)
        self.assertNotIn("secret", str(self.agent._memory))

    async def test_empty_marker_or_duplicate_wrong_script_keeps_original(self):
        for raw in ("【英】Wait!【中】", "【英】Wait!【中】Wait!", "English: Wait!\nChinese:"):
            with self.subTest(raw=raw):
                line, = await self.ask(list(raw))
                self.assertEqual(line[:2], ("Wait!\n", "Wait!"))
        self.assertEqual(len(self.calls), 6)

    async def test_silence_visitor_and_watch_do_not_trigger_second_requests(self):
        prompt = "発言する時は【日】に続けて一言、改行して【中】に同じ意味の自然な簡体字訳を必ず一つ。"
        text = caption(("en", "ko"), marked=True)
        options = dict(proactive_speak=True, watching_screen=True, skip_memory=True, question=prompt)
        self.assertEqual(await self.ask(list(text + "\n[silent]"), "en-ko", **options), [])
        self.assertNotIn("【中】", str(self.calls[-1][0]))
        self.assertIn("【韩】", str(self.calls[-1][0]))
        out = await self.ask([text + "\n" + text], "en-ko", **options)
        self.assertEqual(len(out), 1)
        self.assertEqual(self.prefetch, [])
        self.assertEqual(await self.ask(["【英】Wait!"], "en-ko", **options), [])
        guest = await self.ask(["【英】Hi!"], speaker="stranger")
        self.assertEqual(guest[0][0], "Hi!\n")
        self.assertFalse(self.agent._memory)
        self.assertEqual(len(self.calls), 4)

    async def test_service_errors_and_tool_receipts_remain_local(self):
        out = await self.ask(["模型请求已限流，请稍后再试。"], "ko-en")
        self.assertIn("모델", out[0][0])
        self.assertIn("model", out[0][0])
        self.assertEqual(len(self.calls), 1)
        done = dict(type="tool_call_status", status="completed", tool_name="open_url", content="raw-private-id")

        async def source():
            yield done

        with settings.language_turn():
            fallback = _format_tool_receipt(done)
            items = [q async for q in bilingual.render(source(), self.agent, {}, self.agent._llm,
                                                        languages=("ko", "en"))]
        self.assertEqual(items[0], done)
        self.assertEqual(items[1][1].text, fallback.replace("【韩】", "").replace("【英】", ""))
        self.assertNotIn("raw-private-id", fallback)
        self.assertEqual(len(self.calls), 1)

    async def test_timeout_and_empty_reply_keep_meaning_without_translation_or_replay(self):
        out = await self.ask(["模型响应超时，请稍后再试。"])
        self.assertIn("timed out", out[0][0])
        self.assertIn("超时", out[0][0])
        out = await self.ask(["这次没有收到有效回复，请稍后再试。"], "ja-ko")
        self.assertIn("返答", out[0][0])
        self.assertIn("답변", out[0][0])
        out = await self.ask(["模型响应超时，请稍后再试。"], "en")
        self.assertIn("timed out", out[0][0])
        self.assertEqual(len(self.calls), 3)
        self.assertFalse(self.prefetch)
        original = [{"role": "assistant", "content": caption(("en", "zh"), bilingual._SINGLE_FAILURE, True)},
                    {"role": "assistant", "content": bilingual._SERVICE_ERROR["en"]},
                    {"role": "user", "content": bilingual._SERVICE_ERROR["en"]}]
        self.assertEqual(bilingual.filtered_history(original, "en-zh"), original[-1:])
        self.assertFalse(any("timed out" in row["content"] for row in self.calls[-1][0]))

    async def test_non_japanese_role_does_not_relearn_old_address_or_confirmation_script(self):
        from jikimao_server.memory_scope import bind_role
        from jikimao_server.owner_identity import OwnerIdentity, save_identity
        original = [
            {"role": "user", "content": "ご主人様"},
            {"role": "assistant", "content": "【日】ただいま。"},
            {"role": "assistant", "content": "Open site.test? Reply “yes” or “cancel” within 45 seconds."},
            {"role": "assistant", "content": "【中】ご主人様，等等我！\n【英】Wait up, ご主人様!"},
        ]
        with bind_role("grokchan"):
            settings.save_language(settings.ConversationLanguage(language="zh-en"))
            with settings.language_turn():
                history = bilingual.filtered_history(original, "zh-en")
                self.assertEqual(history, [original[0], {"role": "assistant",
                    "content": "【中】Master，等等我！\n【英】Wait up, Master!"}])
                pairs, _ = bilingual._read_selected(original[-1]["content"], ("zh", "en"))
                self.assertEqual(pairs[0].tagged, history[-1]["content"])
                self.assertIn("ご主人様", original[-1]["content"])
                self.assertEqual(bilingual._role_address("“ご主人様”"), "“ご主人様”")
                save_identity(OwnerIdentity(address_as="Captain"))
                self.assertEqual(bilingual._role_address("Hey, ご主人様!"), "Hey, Captain!")

    async def test_read_only_history_and_local_continuation_use_requested_order(self):
        source = [{"role": "user", "content": "Hello?"},
                  {"role": "assistant", "content": caption(("en", "zh"), marked=True)},
                  {"role": "assistant", "content": caption(("en", "zh"), MORE)}]
        for mode in ("zh", "en", "en-ja", "ko-zh", "zh-en", "default"):
            result = bilingual.filtered_history(source, mode)
            self.assertEqual(result[0], source[0])
            self.assertEqual(len(result), 3)
            chosen = "zh" if mode in ("zh", "ko-zh", "default") else "en"
            for item, table in zip(result[1:], [LINES, MORE]):
                expected = caption(("zh", "en"), table, True) if mode == "zh-en" else table[chosen]
                self.assertEqual(item["content"], expected)
        self.assertTrue(source[1]["content"].startswith("【英】"))
        settings.save_language(settings.ConversationLanguage(language="ko-zh"))
        with settings.language_turn():
            self.agent.remember_local_reply("打开", "열었어요.", "打开了。", continuation=["잘 자.\n晚安。"])
            self.assertEqual(self.agent._memory[-1]["content"], "【韩】열었어요.\n【中】打开了。\n【韩】잘 자.\n【中】晚安。")
