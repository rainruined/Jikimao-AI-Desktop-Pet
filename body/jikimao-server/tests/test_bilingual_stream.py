"""Observe boundaries by chunk index, independent of model, hardware or wall time."""
import asyncio
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

from jikimao_server import jikimao_tts_prefetch as speech
from jikimao_server.agent.transformers import (
    actions_extractor, display_processor, sentence_divider, tts_filter,
)
from jikimao_server.utils import sentence_divider as divider


def pipeline(source, *, method="regex", fast=True):
    actor = SimpleNamespace(extract_emotion=lambda text: [2] if "[joy]" in text else [])
    rows = sentence_divider(segment_method=method, faster_first_response=fast)(source)
    return tts_filter()(display_processor()(actions_extractor(actor)(rows)))


class BilingualStreamTests(unittest.IsolatedAsyncioTestCase):
    async def trace(self, *chunks, **kwargs):
        ready, started, other = [], [], []
        pos = 0

        async def source():
            nonlocal pos
            for pos, chunk in enumerate(chunks, start=1):
                yield chunk
            pos += 1  # Distinct EOF marker. It could arrive seconds later.

        with patch.object(speech, "start", side_effect=lambda text, expression=None: started.append((pos, text))):
            async for event in pipeline(source, **kwargs)():
                if isinstance(event, dict):
                    other.append((pos, event))
                else:
                    ready.append((pos, event.display_text.text, event.tts_text, event.actions.expressions))
        return started, ready, other

    async def test_unpunctuated_rows_start_at_newline_and_finish_before_eof(self):
        lines = ("【日】おかえり\n", "【中】欢迎回来\n", "【日】ただいま\r", "\n【中】我回来啦\r\n")
        for fast in (True, False):
            with patch.object(divider, "detect_language", side_effect=AssertionError) as detect:
                started, ready, other = await self.trace(*lines, method="pysbd", fast=fast)
                detect.assert_not_called()
            self.assertEqual(started, [(1, "おかえり"), (3, "ただいま")])
            self.assertEqual(ready, [(2, "おかえり\n欢迎回来", "おかえり", None),
                                     (4, "ただいま\n我回来啦", "ただいま", None)])
            self.assertEqual(other, [])

    async def test_prefetch_matches_the_expression_sent_with_the_caption(self):
        async def source():
            for piece in ("[jo", "y]【日】うん！", "【中】嗯！", "【日】うん！", "【中】嗯！"):
                yield piece
        with patch.object(speech, "start") as start:
            outputs = [e async for e in pipeline(source)() if not isinstance(e, dict)]
        expected = [(e.tts_text, speech.first_expression(e.actions)) for e in outputs]
        self.assertEqual(expected, [("うん！", 2), ("うん！", None)])
        self.assertEqual([call.args for call in start.call_args_list], expected)

    async def test_switch_markers_are_boundaries_even_when_fragmented(self):
        start, ready, _ = await self.trace("[jo", "y]【", "日】やあ、", "また会えたね",
                                           "[ Z", "H ]", "你好，又见面了", "[JA", "]", "うん！", "【中】好！")
        self.assertEqual(start, [(6, "やあ、また会えたね"), (10, "うん！")])
        self.assertEqual(ready, [(9, "やあ、また会えたね\n你好，又见面了", "やあ、また会えたね", [2]),
                                 (11, "うん！\n好！", "うん！", None)])

    async def test_single_character_stream_matches_one_large_chunk(self):
        reply = "[joy]【日】ねえ、見て\n【中】喂，快看\n[ja]試合終了！[zh]这是カナ啊！"
        one = await self.trace(reply)
        for chunks in (list(reply), *( [reply[:i], reply[i:]] for i in range(1, len(reply)) )):
            split = await self.trace(*chunks)
            self.assertEqual([s for _, s in split[0]], ["ねえ、見て", "試合終了！"])
            self.assertEqual([r[1:] for r in split[1]], [r[1:] for r in one[1]])
        self.assertEqual(one[1][-1][1], "試合終了！\n这是カナ啊！")

    async def test_multiple_sentences_and_dangling_punctuation_do_not_shift_pairs(self):
        started, ready, _ = await self.trace("【日】うん。そうだよ。", "【中】对。就是这样。",
                                              "【日】はっ！", "？", "【中】诶！？")
        self.assertEqual([v for _, v in started], [r[2] for r in ready])
        self.assertEqual([r[1] for r in ready], ["うん。\n对。", "そうだよ。\n就是这样。", "はっ！\n诶！？"])

    async def test_hidden_text_never_reaches_actions_subtitles_or_speech(self):
        reply = ("<think>【日】隠して！[joy]<think>【中】内部</think></think>"
                 "【日】本<THINK>【日】秘密</THINK>当？"
                 "<think>【中】假字幕</think>【中】真的？<think>未结束")
        started, ready, other = await self.trace(*reply)
        self.assertEqual([s for _, s in started], ["本当？"])
        self.assertEqual([r[1:] for r in ready], [("本当？\n真的？", "本当？", None)])
        self.assertFalse(other)

    async def test_tool_flush_is_ordered_and_resets_language_state(self):
        tool = {"type": "tool_call_status", "status": "running"}
        started, ready, other = await self.trace("【日】任せて", tool, "【中】新的话题。", tool)
        self.assertEqual(started, [(2, "任せて")])
        self.assertEqual(ready, [(2, "任せて", "任せて", None), (4, "\n新的话题。", "", None)])
        self.assertEqual(other, [(2, tool), (4, tool)])
        status = {"type": "progress"}
        _, ready, other = await self.trace("【日】やった！", status, "【中】太好了！")
        self.assertEqual(ready, [(3, "やった！\n太好了！", "やった！", None)])
        self.assertEqual(other, [(2, status)])

    async def test_plain_text_retains_first_comma_and_eof_fallback(self):
        started, ready, _ = await self.trace("Hello,", " my friend.", " Test")
        self.assertEqual(started, [(1, "Hello"), (2, "my friend."), (4, "Test")])
        self.assertEqual([r[2] for r in ready], ["Hello", "my friend.", "Test"])
        started, ready, _ = await self.trace("一段普通中文。")
        self.assertFalse(started)
        self.assertEqual(ready[0][2], "")

    async def test_chinese_voice_selects_translation_without_japanese_audio_job(self):
        engine = SimpleNamespace(language="zh", async_generate_audio=AsyncMock(), remove_file=Mock())
        async def source():
            yield "【日】おはよう\n"
            yield "【中】早上好\n"
        with speech.SpeechTurn(engine).bind() as turn:
            result = [v async for v in pipeline(source)()]
            self.assertEqual(result[0].tts_text, "早上好")
            self.assertFalse(turn.pending)
            engine.async_generate_audio.assert_not_awaited()

    async def test_synthesis_is_running_before_caption_and_claimed_only_once(self):
        running = asyncio.Event()
        async def generate(*, text, file_name_no_ext):
            running.set()
            return "simulated.wav"
        engine = SimpleNamespace(language="ja", async_generate_audio=AsyncMock(side_effect=generate),
                                 remove_file=Mock())
        async def source():
            yield "【日】おはよう(whisper)ね\n"
            await asyncio.wait_for(running.wait(), timeout=1)
            yield "【中】早上好\n"
        with speech.SpeechTurn(engine).bind() as turn:
            result = [v async for v in pipeline(source)()]
            self.assertEqual(result[0].tts_text, "おはようね")
            self.assertEqual(await turn.synthesize(result[0].tts_text), "simulated.wav")
            engine.async_generate_audio.assert_awaited_once()
            self.assertFalse(turn.pending)
