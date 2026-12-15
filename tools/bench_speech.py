"""Replay fixed bilingual chunks, with constant simulated synthesis time and no devices."""
import asyncio
from contextlib import nullcontext
import json
from pathlib import Path
import statistics
import sys
from time import perf_counter
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SERVER = ROOT / "body/jikimao-server"
sys.path[:0] = [str(SERVER), str(SERVER / "src")]
from loguru import logger
logger.remove()
from jikimao_server.agent.transformers import tts_filter, display_processor, actions_extractor, sentence_divider
from jikimao_server import jikimao_tts_prefetch as prefetch
from jikimao_server.conversations import tts_manager


async def replay():
    timings = {}
    manager = tts_manager.TTSTaskManager()
    def mark(key):
        timings.setdefault(key, round(1000 * (perf_counter() - start), 2))
    class Voice:
        async def async_generate_audio(self, text, file_name_no_ext):
            mark("synth")
            await asyncio.sleep(0.120)
            return "sample.wav"
        def remove_file(self, path):
            pass
    engine = Voice()
    if hasattr(prefetch, "set_engine"):
        prefetch.set_engine(engine)

    @tts_filter(SimpleNamespace(remove_special_char=False, ignore_brackets=True,
                                ignore_parentheses=True, ignore_asterisks=True, ignore_angle_brackets=True))
    @display_processor()
    @actions_extractor(SimpleNamespace(extract_emotion=lambda text: []))
    @sentence_divider()
    async def model():
        for part in ("【日】おかえり\n", "【中】欢迎回来\n", "【日】今日はどうだった\n", "【中】今天过得怎样\n"):
            await asyncio.sleep(0.080)
            yield part
        await asyncio.sleep(0.080)
        mark("eof")

    def payload(**kwargs):
        return {"type":"audio", "audio": "simulated", "text":kwargs["display_text"].text}
    async def send(raw):
        if json.loads(raw).get("audio"):
            mark("first_send")
            sent.set()

    sent = asyncio.Event()
    start = perf_counter()
    with patch.object(tts_manager, "prepare_audio_payload", side_effect=payload):
        with manager.turn(engine) if hasattr(manager, "turn") else nullcontext():
            async for out in model():
                mark("pair")
                await manager.speak(out.tts_text, out.display_text, out.actions, None, engine, send)
            if hasattr(manager, "drain"):
                await manager.drain()
            else:
                await asyncio.gather(*manager.task_list)
            await asyncio.wait_for(sent.wait(), 2)
            manager.clear()
    return timings


async def main():
    runs = [await replay() for _ in range(5)]
    print("5 replay runs, median ms", {k: statistics.median(r[k] for r in runs) for k in runs[0]})


if __name__ == "__main__":
    asyncio.run(main())
