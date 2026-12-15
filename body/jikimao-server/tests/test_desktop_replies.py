"""End-to-end desktop response framing, with no audio, network or user data."""
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
import os
import tempfile
import unittest
from unittest.mock import patch

from jikimao_server.agent import bilingual
from jikimao_server.agent.agents.basic_memory_agent import BasicMemoryAgent
from jikimao_server.agent.input_types import BatchInput, TextData, TextSource


class DesktopReplies(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        base = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        stack.enter_context(patch.dict(os.environ, {
            "JIKIMAO_MEMORY_DIR":str(base / "mem"), "JIKIMAO_HISTORY_DIR":str(base / "chat"),
            "JIKIMAO_MEMORY_FILE":"", "JIKIMAO_ANIME_MEMORY_FILE":"",
        }))
        self.prefetched = []
        self.calls = []
        self.chunks = []
        self.translation = ""
        self.position = 0
        stack.enter_context(patch.object(bilingual.speech, "start",
            side_effect=lambda text, expression: self.prefetched.append((text,expression,self.position))))

        async def send(messages, system):
            self.calls.append((messages, system))
            if system.startswith("只翻译"):
                yield self.translation
                return
            for self.position, chunk in enumerate(self.chunks):
                yield chunk

        self.model = SimpleNamespace(extract_emotion=lambda e:[e[1:-1]])
        self.agent = BasicMemoryAgent(llm=SimpleNamespace(chat_completion=send), live2d_model=self.model,
                                      system="会話は【日】と【中】で。")

    async def run_reply(self, chunks, **meta):
        self.chunks = chunks
        frame = BatchInput([TextData(TextSource.INPUT, "今の見た？")], metadata=meta)
        return [(event.display_text.text, event.tts_text, event.actions.expressions, self.position)
                async for event in self.agent.chat(frame)]

    async def test_prose_analysis_cannot_displace_later_subtitles_or_prefetch(self):
        line = ("ユーザーは笑いながらさっきの場面について言っている。"
                "画面には二人が映っている。直前に転んでいた流れ。\n"
                "<analysis><think>【日】秘密だよ。\n【中】秘密。</think>次は短く</analysis>"
                "[smile]【日】あれ？ 自分から助けたよ！\n【中】咦？ 他居然主动去帮忙了！\n"
                "[wink_l]【日】変わったね。\n【中】他变了呢。")
        out = await self.run_reply(list(line))
        self.assertEqual([r[:3] for r in out], [
            ("あれ？ 自分から助けたよ！\n咦？ 他居然主动去帮忙了！", "あれ？ 自分から助けたよ！", ["smile"]),
            ("変わったね。\n他变了呢。", "変わったね。", ["wink_l"]),
        ])
        self.assertLess(out[0][-1], len(line)-10)
        self.assertEqual([e[:2] for e in self.prefetched], [
            ("あれ？ 自分から助けたよ！","smile"),("変わったね。","wink_l")])
        self.assertLess(self.prefetched[0][-1], out[0][-1])
        self.assertEqual(len(self.calls),1)
        self.assertNotIn("秘密",str(self.agent._memory))
        self.assertNotIn("ユーザー",str(self.agent._memory))
        self.assertIn("【中】他变了呢。",str(self.agent._memory))
        self.assertEqual([x[:3] for x in out],[x[:3] for x in await self.run_reply([line])])

    async def test_marked_metadata_silence_and_trailing_japanese(self):
        out = await self.run_reply([
            "【日】ユーザーは『帰ろう』と言っている。\n【中】用户想回去。\n",
            "【日】画面に猫がいるよ。\n【中】屏幕上有只猫呢。\n",
            "【日】ここでとても長く…。<analysis>聞かせない。"
        ])
        self.assertEqual(len(out),1)
        self.assertEqual(out[0][0],"画面に猫がいるよ。\n屏幕上有只猫呢。")
        self.assertFalse(any("ユーザー" in e[0] for e in self.prefetched))
        self.assertNotIn("ユーザー",str(self.agent._memory))

    async def test_unpaired_repair_uses_only_the_visible_sentence_on_same_client(self):
        self.translation = "这次轮到我啦。"
        out = await self.run_reply(["<reasoning>内部备忘</reasoning>【日】今度は私の番だよ。"])
        self.assertEqual(len(self.calls),2)
        self.assertEqual(self.calls[-1][0],[{"role":"user","content":"今度は私の番だよ。"}])
        self.assertEqual(out[0][:2],("今度は私の番だよ。\n这次轮到我啦。","今度は私の番だよ。"))
        self.assertEqual(self.agent._memory[-1]["content"],"【日】今度は私の番だよ。\n【中】这次轮到我啦。")
        self.assertEqual(len(self.agent._memory),2)

    async def test_do_not_narrate_a_failed_proactive_or_issue_a_second_request(self):
        for text in ("[silent]", "<analysis>【日】内緒\n【中】秘密", "今日はここまでね。"):
            self.assertEqual(await self.run_reply([text],proactive_speak=True,skip_memory=True),[])
        self.assertEqual(len(self.calls),3)
        self.assertEqual(self.agent._memory,[])

    async def test_unmarked_pair_partial_label_chinese_first_and_tool_order(self):
        for s in ("そうだね。\n是呀。", "日本語：そうだね。\n中文：是呀。", "【日】そうだね。\n是呀。",
                  "[ ZH ]是呀。[ja]そうだね。"):
            self.assertEqual((await self.run_reply(list(s)))[0][:2], ("そうだね。\n是呀。","そうだね。"))
        self.assertEqual(len(self.calls),4)
        status = {"type":"tool_call_status","status":"running"}
        async def emit():
            for chunk in ("準備中です。", status, "【日】開いたよ。\n【中】打开啦。"):
                yield chunk
        items = [q async for q in bilingual.render(emit(), self.agent, {}, self.agent._llm)]
        self.assertEqual(items[0],status)
        self.assertEqual(items[-1][1].text,"開いたよ。\n打开啦。")

    async def test_legacy_window_cleanup_is_read_only_and_preserves_real_questions(self):
        rows = [
            {"role":"user","content":"『分析』这个词怎么说？"},
            {"role":"assistant","content":"ユーザーは笑っている。\nずっと考えている。\nユーザーは話している。"},
            {"role":"assistant","content":"行くよ。\n走吧。待って。\n等等。"},
        ]
        data=bilingual.filtered_history(rows)
        self.assertEqual(len(data),2)
        self.assertEqual(data[0],rows[0])
        self.assertEqual(data[1]["content"],"【日】行くよ。\n【中】走吧。\n【日】待って。\n【中】等等。")
        self.assertEqual(rows[-1]["content"],"行くよ。\n走吧。待って。\n等等。")

    async def test_error_explanation_and_invalid_repair_still_bilingual(self):
        output = await self.run_reply(["模型请求已限流，请稍后再试。"])
        self.assertIn("\n模型请求已限流", output[0][0])
        self.assertEqual(len(self.calls),1)
        self.translation = "<analysis>内部备忘"
        output = await self.run_reply(["【日】うん。"])
        self.assertIn("\n",output[0][0])
        self.assertNotIn("内部备忘",output[0][0])

    async def test_channels_fences_drafts_and_unmatched_close_do_not_escape(self):
        for prefix in (
            "<|channel|>analysis<|message|>【日】内緒だよ。\n【中】秘密。<|end|><|start|>assistant<|channel|>final<|message|>",
            "分析如下：\n" + "\x60"*3 + "text\n【日】内緒だよ。\n【中】秘密。\n" + "\x60"*3 + "\n",
            "【日】まず返事を短くする。\n【中】先把回复写短。\n</think>\n",
            "【日】ユーザーが次も見たいと言ったので、短く応じよう。\n【中】用户想再看一集，我需要表示开心。\n",
            "【日】我需要先判断用户有没有提出要求，然后生成一段简短的日语回复。\n【中】不能说出来。\n",
        ):
            with self.subTest(prefix=prefix[:18]):
                self.prefetched.clear()
                good = "【日】ただいま。\n【中】我回来啦。"
                items = await self.run_reply(list(prefix + good))
                self.assertEqual([i[0] for i in items], ["ただいま。\n我回来啦。"])
                self.assertEqual([i[0] for i in self.prefetched], ["ただいま。"])
                self.assertEqual(self.agent._memory[-1]["content"], good)
        self.assertEqual(len(self.calls), 5)

    async def test_empty_row_resets_pair_and_wrapped_line_joins(self):
        self.assertEqual(bilingual.read("【日】おかえり。\n【日】\n【中】明天再说。"), ([],None))
        line = "【日】もう一話だけ、\n一緒に見ない？\n【中】再一起看一集？"
        items = await self.run_reply(list(line))
        self.assertEqual([i[0] for i in items], ["もう一話だけ、一緒に見ない？\n再一起看一集？"])
        self.assertEqual([i[0] for i in self.prefetched], ["もう一話だけ、一緒に見ない？"])
        self.assertEqual(len(self.calls), 1)

    async def test_only_last_orphan_repaired_and_memory_follows_exact_caption_order(self):
        self.translation = "还有一集呢。"
        line = ("【日】うん。\n【中】嗯。\n【日】分かった。\n【中】明白啦。\n"
                "【日】うん。\n【中】嗯！\n【日】もう一話だよ。")
        items = await self.run_reply(list(line))
        self.assertEqual([i[0] for i in items], ["うん。\n嗯。","分かった。\n明白啦。","うん。\n嗯！","もう一話だよ。\n还有一集呢。"])
        self.assertEqual(self.agent._memory[-1]["content"], line+"\n【中】还有一集呢。")
        self.assertEqual(len(self.agent._memory),2)
        self.assertEqual(self.calls[-1][0],[{"role":"user","content":"もう一話だよ。"}])
        self.translation = ""
        items = await self.run_reply(["【日】ただいま。\n【中】我回来啦。\n【日】黙っておこう。"])
        self.assertEqual([i[0] for i in items], ["ただいま。\n我回来啦。"])
        self.assertNotIn("黙って",str(self.agent._memory))
        self.assertEqual(len(self.calls),4)

    async def test_silent_and_non_dialogue_markers_never_interrupt_or_persist(self):
        pair = "【日】本当に？\n【中】真的吗？\n"
        for line in ("[silent]"+pair, pair+"[silent]", "【日】これは内緒。\n【中】今日は我慢しよう。"):
            self.assertEqual(await self.run_reply(list(line),proactive_speak=True,skip_memory=True), [])
        items = await self.run_reply(list(pair*2),proactive_speak=True,skip_memory=True)
        self.assertEqual([i[0] for i in items], ["本当に？\n真的吗？"])
        self.assertEqual(len(self.calls),4)
        self.assertFalse(self.agent._memory)

    async def test_hidden_block_across_tool_status_preserves_legitimate_address(self):
        status = {"type":"tool_call_status","status":"running"}
        answer = "【日】主人は昨日そう言っていたよ。\n【中】主人昨天就是这么说的。"
        async def emit():
            for chunk in ("<think>【日】内緒。", status, "【中】秘密。", "</think>"+answer):
                yield chunk
        items = [q async for q in bilingual.render(emit(), self.agent, {}, self.agent._llm)]
        self.assertEqual(items[0],status)
        self.assertEqual(len(items),3)
        self.assertEqual(items[1]["type"],bilingual.speech.JKM_PREFETCH)
        self.assertEqual(items[1]["text"],"主人は昨日そう言っていたよ。")
        self.assertEqual(items[-1][1].text,"主人は昨日そう言っていたよ。\n主人昨天就是这么说的。")
        self.assertEqual(self.agent._memory[-1]["content"], answer)
        original={"role":"user","content":[{"type":"text","text":"用户的提问"}]}
        self.assertEqual(bilingual.filtered_history([None, original, {"role":"assistant","content": []}, {"role":"assistant"}]), [original])
