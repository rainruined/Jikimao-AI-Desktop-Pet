"""A/B playback benchmark. Uses synthetic prompts, no desktop playback. Run in a fresh process."""
import argparse
import asyncio
from contextlib import ExitStack
import getpass
from importlib import import_module, util
import json
import os
from pathlib import Path
import re
from statistics import median
import sys
import tempfile
import time
from types import SimpleNamespace as NS
from unittest.mock import patch

import httpx
from loguru import logger
from openai import AsyncOpenAI

ROOT = Path(__file__).resolve().parents[1]
SERVER = Path('body/jikimao-server')
URL = 'https://generativelanguage.googleapis.com/v1beta/openai'
MODEL = 'gemini-3.8-flash'
ROLE = 'jikimao_001'
PERSONA = ("你是陪伴用户的小猫，以下均是虚构的测试对话。请用自然简洁的一句话回应。"
           "第一行【日】开头，一句短日语，第二行【中】开头，同一句的中文翻译，每行最多25字。")
GREETINGS = ['我回来啦！', '早上好', '晚安', '我到家了', '午安', '谢谢你']
NORMAL = ['我有点累了，陪我说句话吧。', '今天练琴终于弹对了那段！', '明天要演讲，有点紧张。']
ROUTES = ('installed', 'same', 'auto')


def load_stack(source, port, legacy):
    name = 'installed_pet' if legacy else 'jikimao_server'
    init = source / SERVER / 'src/jikimao_server/__init__.py'
    if legacy:
        spec = util.spec_from_file_location(name, init, submodule_search_locations=[str(init.parent)])
        module = util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    else:
        sys.path[:0] = [str(source / SERVER), str(source / SERVER / 'src')]
    def local(part):
        mod = import_module(name + '.' + part)
        if not Path(mod.__file__).resolve().is_relative_to(init.parent):
            raise RuntimeError('Mixed source roots')
        return mod
    agent = local('agent.agents.basic_memory_agent').BasicMemoryAgent
    llm = local('agent.stateless_llm.openai_compatible_llm').AsyncLLM
    engine = local('tts.voicevox_tts').TTSEngine(
        base_url='http://127.0.0.1:' + str(port), speaker=58, timeout=20,
        **({} if legacy else {"warmup": False}))
    prefetch = local('jikimao_tts_prefetch')
    if legacy:
        prefetch.set_engine(engine)
    return NS(old=legacy, agent=agent, inp=local('agent.input_types'), db=local('chat_history_manager'),
              scope=None if legacy else local('companion_tools').owner_turn,
              speaker=local('conversations.tts_manager').TTSTaskManager, engine=engine,
              brain=llm(MODEL + '(low)' if legacy else MODEL, URL, llm_api_key='synthetic-only'))


class Playback:
    async def __aiter__(self):
        for text, reason in [('【日】おかえりなさい！\n', None), ('【中】欢迎回来！', 'stop')]:
            await asyncio.sleep(.02)
            yield NS(choices=[NS(delta=NS(content=text, tool_calls=None), finish_reason=reason)])

    async def close(self):
        pass


def seed(stack, uid, size):
    records = [{"role": "metadata", "timestamp": "2026-01-01T12:00:00"}]
    for i in range(size):
        records.append({"role": "human" if i % 2 == 0 else "ai",
                        "content": f"这是第{i}条温室测试消息。小苗长出三片新叶，白色标尺放在木桌上。",
                        "timestamp": "2026-01-01T12:00:00"})
    folder = (Path("chat_history") if stack.old else Path(os.environ["JIKIMAO_HISTORY_DIR"])) / ROLE
    folder.mkdir(parents=True, exist_ok=True)
    (folder / (uid + ".json")).write_text(json.dumps(records, ensure_ascii=False, indent=2), "utf-8")
    if not stack.old:
        with stack.db._database(ROLE, write=True) as (cx, where):
            stack.db._session_for_update(cx, where, uid)


async def one(stack, direct, route, line, serial, size):
    os.environ['JIKIMAO_QUICK_REPLY'] = "1" if route == 'auto' else "0"
    uid = 'synthetic-' + str(serial)
    seed(stack, uid, size)
    filters = NS(remove_special_char=True, ignore_brackets=True, ignore_parentheses=True,
                 ignore_asterisks=True, ignore_angle_brackets=True, translator_config=NS(translate_audio=False))
    actor = stack.agent(stack.brain, PERSONA, NS(extract_emotion=lambda text: []), use_mcpp=False,
                        tts_preprocessor_config=filters)
    actor.set_memory_from_history(ROLE, uid)
    tool_context = NS(agent_engine=actor, mcp_client=NS())
    speech = stack.speaker()
    marks = {}
    def mark(which):
        marks.setdefault(which, round((time.perf_counter() - start) * 1000))
    original_speak = stack.engine.async_generate_audio
    async def synthesize(*args, **kw):
        mark("synth")
        return await original_speak(*args, **kw)
    async def capture(body):
        if json.loads(body).get("audio"):
            mark("audio")
    async def send(**payload):
        if "model" in marks:
            raise RuntimeError("No retries in the benchmark")
        if stack.old:
            if payload["model"] != MODEL + "(low)":
                raise RuntimeError("Unexpected installed route")
            payload.update(model=MODEL, reasoning_effort="low", stream_options={"include_usage": True})
        model = payload['model']
        if model not in (MODEL, 'gemini-3.5-flash-lite'):
            raise RuntimeError("Unexpected candidate")
        # Allow only synthetic input. Both versions use the very same HTTP client.
        msgs = payload['messages']
        if (not msgs[0]['content'].startswith(PERSONA) or len(msgs[0]["content"]) > len(PERSONA) + 150
                or not all("温室测试消息。" in m["content"] for m in msgs[1:-1])
                or msgs[-1]['content'] != [{"type": "text", "text": line}]):
            raise RuntimeError("Unexpected prompt content")
        marks.update(model=model, effort=payload.get("reasoning_effort"), rows=len(msgs)-2)
        mark("request")
        if direct is None:
            return Playback()
        return await direct.chat.completions.create(**payload)
    captions = []
    start = time.perf_counter()
    dbrow = await asyncio.to_thread(stack.db.store_message, ROLE, uid, 'human', line)
    mark("stored")
    meta = {'speaker': 'owner'}
    if not stack.old:
        assert dbrow is not None
        meta['_message_ref'] = (ROLE, uid, dbrow)
    batch = stack.inp.BatchInput([stack.inp.TextData(stack.inp.TextSource.INPUT, line)], metadata=meta)
    with ExitStack() as contexts:
        contexts.enter_context(patch.object(stack.engine, "async_generate_audio", synthesize))
        contexts.enter_context(patch.object(stack.brain.client.chat.completions, 'create', send))
        if not stack.old:
            contexts.enter_context(stack.scope(tool_context, line, True))
            contexts.enter_context(speech.turn(stack.engine))
        try:
            async for output in actor.chat(batch):
                if isinstance(output, dict):
                    continue
                mark("pair")
                captions.append((output.tts_text, output.display_text.text))
                await speech.speak(output.tts_text, output.display_text, output.actions, None, stack.engine, capture)
            if stack.old:
                await asyncio.gather(*speech.task_list)
                await asyncio.wait_for(speech._payload_queue.join(), 10)
            else:
                await speech.drain()
        finally:
            if stack.old:
                speech.clear()
    mark("finish")
    valid = "audio" in marks and any(re.search(r'[ぁ-んァ-ヶ]', j) and re.search(r'[\u3400-\u9fff]', c)
                                     for j, c in captions)
    result = dict(round=serial, route=route, kind="greeting" if line in GREETINGS else "normal", ok=bool(valid), **marks)
    print(json.dumps(result), flush=True)
    if not valid:
        raise RuntimeError("Missing bilingual output or audio")
    return result


async def run(args, token):
    direct = None
    if token:
        direct = AsyncOpenAI(api_key=token, base_url=URL, max_retries=0, timeout=25,
                             http_client=httpx.AsyncClient(trust_env=False, follow_redirects=False, timeout=25))
    new = load_stack(ROOT, args.port, False)
    old = load_stack(args.source, args.port, True)
    rows = []
    try:
        for impl in (old, new):
            file = await impl.engine.async_generate_audio("おはよう。")
            if not file:
                raise RuntimeError("Voicevox is not ready")
            impl.engine.remove_file(file)
        # Warm one identical simulated turn per code path before timing the network.
        for i, route in enumerate(ROUTES, 1):
            await one(old if route == 'installed' else new, None, route, GREETINGS[0], -i, args.history)
        order = [(0,1,2), (1,2,0), (2,0,1), (2,1,0), (1,0,2), (0,2,1)]
        for index, line in enumerate(GREETINGS[:args.greetings] + NORMAL[:args.normal]):
            routes = [ROUTES[i] for i in order[index % 6]] if line in GREETINGS else (
                ['installed','auto'] if index % 2 == 0 else ['auto','installed'])
            for route in routes:
                stack = old if route == 'installed' else new
                rows.append(await one(stack, direct, route, line, len(rows), args.history))
    finally:
        if direct:
            await direct.close()
        await old.brain.client.close()
        await new.brain.close()
        new.engine.close()
    for kind in ('greeting', 'normal'):
        for route in ROUTES:
            group = [row for row in rows if (row['kind'], row['route']) == (kind, route)]
            if group:
                print(kind, route, len(group), {k: median(item[k] for item in group)
                                                for k in ('stored', 'request', 'synth', 'audio')})
    if args.save:
        target = ROOT / ".runtime/bench"
        target.mkdir(exist_ok=True, parents=True)
        file = target / time.strftime(("online" if token else "replay") + "-ab-%Y%m%d-%H%M%S.json")
        file.write_text(json.dumps(rows, indent=2), "utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="Trusted original installation")
    parser.add_argument("--gemini", action="store_true", help="Use Google direct instead of local simulated chunks")
    parser.add_argument("--greetings", type=int, choices=range(1,7), default=3)
    parser.add_argument("--normal", type=int, choices=range(4), default=2)
    parser.add_argument("--history", type=int, choices=(0,24,429), default=24)
    parser.add_argument("--port", type=int, default=50021)
    parser.add_argument("--save", action="store_true")
    args = parser.parse_args()
    args.source = args.source.resolve(strict=True)
    if args.source == ROOT:
        parser.error("Provide a separate installed copy")
    logger.remove()
    base = ROOT / ".runtime/temp"
    base.mkdir(exist_ok=True, parents=True)
    secret = None
    if args.gemini:
        secret = os.getenv("GEMINI_API_KEY", "")
        if not secret and sys.stdin.isatty():
            secret = getpass.getpass("Gemini credential (hidden): ").strip()
        if not secret:
            raise SystemExit("No Gemini credential")
    old_cwd = Path.cwd()
    with tempfile.TemporaryDirectory(dir=base) as td, patch.dict(os.environ):
        from compare_installed import configure
        temp = Path(td)
        configure(temp, "installed")
        os.environ.update(JIKIMAO_HISTORY_DIR=str(temp / "dev_chat"), JIKIMAO_PROVIDER="gemini",
                          JIKIMAO_MODEL_PROFILE="low", JIKIMAO_SETTINGS_FILE=str(temp / "settings.json"),
                          JIKIMAO_VOICEPRINT_DIR=str(temp / "voiceprint"), NO_PROXY='127.0.0.1,localhost')
        try:
            asyncio.run(run(args, secret))
        finally:
            os.chdir(old_cwd)


if __name__ == "__main__":
    main()
