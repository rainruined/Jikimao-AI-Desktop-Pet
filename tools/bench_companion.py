"""Time the real agent, bilingual splitter and VOICEVOX payload on fictional inputs.

Only enabled explicitly. No user's persona, chats or tools are loaded. A simulated
tool result allows the model to complete the tool turn without any desktop action.
"""
import argparse
import asyncio
from contextlib import contextmanager
import getpass
import json
import os
from pathlib import Path
import re
from statistics import median
import sys
import tempfile
import time
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SERVER = ROOT / "body/jikimao-server"
sys.path[:0] = [str(SERVER), str(SERVER / "src")]

PROMPT = (
    "你是陪伴用户的小猫，用自然简洁的话回应。第一行【日】开头，一句短日语，"
    "第二行【中】开头，同一句的中文翻译，每行最多25字。收到问候就打招呼。"
    "需要打开应用时，只调用一次 open_app，收到执行结果再说话。"
)
GREETINGS = ["我回来啦！", "早上好", "晚安"]
ACTION = "请帮我打开计算器"


@contextmanager
def isolated():
    base = ROOT / ".runtime/temp"
    base.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=base) as path, patch.dict(os.environ):
        for k in list(os.environ):
            if k.startswith("JIKIMAO_"):
                del os.environ[k]
        for key, name in {"MEMORY_DIR": "mem", "HISTORY_DIR": "history", "SETTINGS_FILE": "panel.json",
                         "TAP_CACHE": "tap", "BUDGET_DB": "counts.db"}.items():
            os.environ["JIKIMAO_" + key] = str(Path(path) / name)
        os.environ.update(JIKIMAO_PROVIDER="gemini", JIKIMAO_MODEL_PROFILE="low", JIKIMAO_DAILY_SUMMARY="0",
                          JIKIMAO_TAP_WARMUP="0", HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")
        old = Path.cwd()
        try:
            os.chdir(path)
            yield
        finally:
            os.chdir(old)


async def sample(brain, engine, line, quick, history_size=0):
    from jikimao_server import companion_tools, chat_history_manager as chat, performance
    from jikimao_server.agent.agents.basic_memory_agent import BasicMemoryAgent
    from jikimao_server.agent.input_types import BatchInput, TextData, TextSource
    from jikimao_server.conversations.tts_manager import TTSTaskManager
    from jikimao_server.memory_scope import current_role

    os.environ["JIKIMAO_QUICK_REPLY"] = str(int(quick))
    uid = chat.create_new_history(current_role())
    # Optional deterministic distraction load. It contains no personal history.
    for n in range(history_size):
        who = "human" if n % 2 == 0 else "ai"
        detail = (f"测试日历第{n + 1}行。今天给温室里的植物换了标签，观察到三片新叶。"
                  "白色标尺放在木桌上，窗外是模拟的夏天。")
        chat.store_message(current_role(), uid, who, detail)
    marks = {}
    asked = []

    def mark(which):
        marks.setdefault(which, round(1000 * (time.perf_counter() - start)))

    async def execute_tools(tool_calls, caller_mode):
        mark("tool")
        observations = []
        for tc in tool_calls:
            data = json.loads(tc.function.arguments)
            asked.append(tc.function.name == "open_app" and str(data.get("name", "")).casefold() in
                         ("计算器", "calculator", "calc", "calc.exe", "電卓"))
            observations.append({"role": "tool", "tool_call_id": tc.id, "content": "模拟成功，已打开计算器。"})
        yield {"type": "final_tool_results", "results": observations}

    def schemas(kind):
        return [{"type": "function", "function": {"name": s.name, "description": s.description,
                 "parameters": s.inputSchema}} for s in companion_tools.catalog()] if kind == "OpenAI" else []

    actor = BasicMemoryAgent(
        brain, PROMPT, SimpleNamespace(extract_emotion=lambda text: []), use_mcpp=True,
        tool_manager=SimpleNamespace(get_formatted_tools=schemas),
        tool_executor=SimpleNamespace(execute_tools=execute_tools),
    )
    context = SimpleNamespace(agent_engine=actor, mcp_client=SimpleNamespace())
    speech = TTSTaskManager()
    speak = engine.async_generate_audio

    async def synthesize(*args, **kwargs):
        mark("synth")
        return await speak(*args, **kwargs)

    async def capture(raw):
        body = json.loads(raw)
        if body.get("audio"):
            mark("audio")

    captions = []
    start = time.perf_counter()
    mid = await asyncio.to_thread(chat.store_message, current_role(), uid, "human", line)
    batch = BatchInput([TextData(TextSource.INPUT, line)],
                       metadata={"_message_ref": (current_role(), uid, mid), "speaker": "owner"})
    with companion_tools.owner_turn(context, line, True), patch.object(engine, "async_generate_audio", synthesize):
        with speech.turn(engine):
            async for out in actor.chat(batch):
                if isinstance(out, dict):
                    continue
                mark("pair")
                captions.append((out.tts_text, out.display_text.text))
                await speech.speak(out.tts_text, out.display_text, out.actions, None, engine, capture)
            mark("eof")
            await speech.drain()
    mark("total")
    tag = "quick" if quick else "chat"
    stats = next((x for x in performance.snapshot()["rows"] if x["task"] == tag), {})
    valid = (asked == ([True] if line == ACTION else [])
             and any(re.search(r"[ぁ-んァ-ヶ]", jp) and re.search(r"[\u3400-\u9fff]", cn)
                     for jp, cn in captions) and "audio" in marks)
    result = dict(case="tool" if line == ACTION else "greeting", route=tag, ok=valid,
                  model=stats.get("model"), effort=stats.get("effort"), history=history_size,
                  median_input_tokens=stats.get("prompt_tokens"), median_total_tokens=stats.get("total_tokens"),
                  **marks)
    print(result, flush=True)
    if not valid:
        print("Check synthetic output", len(asked), str(captions)[:100], flush=True)
    return result


async def run(args, key):
    from loguru import logger
    logger.remove()
    from jikimao_server.agent.stateless_llm.openai_compatible_llm import AsyncLLM
    from jikimao_server.model_policy import GEMINI_FLASH, GEMINI_API
    from jikimao_server.tts.voicevox_tts import TTSEngine
    engine = TTSEngine(base_url=f"http://127.0.0.1:{args.port}", speaker=args.speaker, warmup=False, timeout=20)
    brain = AsyncLLM(GEMINI_FLASH, GEMINI_API, llm_api_key=key)
    if args.history:
        from jikimao_server import jikimao_memory as facts
        for tier in ("profile", "recent"):
            facts.append_facts([f"为温室的第{n}株植物配了{tier}标签，准备换一次土。" for n in range(120)], "2026-01-01", tier)
    rows = []
    try:
        file = await engine.async_generate_audio("おはよう。")
        if not file:
            raise SystemExit("Local VOICEVOX was unavailable. No Gemini calls made.")
        engine.remove_file(file)
        for i in range(args.rounds):
            for quick in ([False, True] if i % 2 == 0 else [True, False]):
                rows.append(await sample(brain, engine, GREETINGS[i % len(GREETINGS)], quick, args.history))
        if args.tool:
            for quick in [True, False]:
                rows.append(await sample(brain, engine, ACTION, quick))
    finally:
        await brain.client.close()
        engine.close()
    for route in ("quick", "chat"):
        group = [x for x in rows if x["route"] == route and x["case"] == "greeting" and x["ok"]]
        if group:
            print(route, len(group), "successes, median ms",
                  {k: median(r[k] for r in group) for k in ("synth", "pair", "audio", "total")})
    if args.save:
        path = ROOT / ".runtime/bench" / time.strftime("companion-%Y%m%d-%H%M%S.json")
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_text(json.dumps(rows, indent=2), encoding="utf-8")
    return int(not all(r["ok"] for r in rows))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gemini", action="store_true", required=True)
    parser.add_argument("--rounds", type=int, choices=range(1, 7), default=3)
    parser.add_argument("--tool", action="store_true")
    parser.add_argument("--history", type=int, choices=range(25), default=0)
    parser.add_argument("--port", type=int, default=50021)
    parser.add_argument("--speaker", type=int, default=58)
    parser.add_argument("--save", action="store_true")
    args = parser.parse_args()
    key = os.getenv("GEMINI_API_KEY", "")
    if not key and sys.stdin.isatty():
        key = getpass.getpass("Gemini API key (hidden): ").strip()
    if not key:
        raise SystemExit("Gemini API credential required")
    with isolated():
        return asyncio.run(run(args, key))


if __name__ == "__main__":
    raise SystemExit(main())
