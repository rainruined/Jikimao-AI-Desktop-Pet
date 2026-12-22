"""Opt-in Google latency experiments with fictional lines, a test frame, and a dummy tool.

Only the Google API is contacted. Neither the pet configuration nor local history
is loaded. The benchmark never opens an app, browser or file on a tool request.
"""
import argparse
import asyncio
import base64
import getpass
import json
import os
from pathlib import Path
import random
import re
import statistics
import struct
import sys
import time
import zlib

import httpx

ROOT = Path(__file__).resolve().parents[1]
FLASH = "gemini-3.8-flash"
LITE = "gemini-3.5-flash-lite"
HELIUM = "gemini-helium"
HYDROGEN = "gemini-4-hydrogen"
CLIENTS = {
    "flash": (FLASH, "low", False),
    "flash-medium": (FLASH, "medium", False),
    "lite": (LITE, "minimal", False),
    "lite-low": (LITE, "low", False),
    "lite-medium": (LITE, "medium", False),
    "helium": (HELIUM, "minimal", False),
    "helium-low": (HELIUM, "low", False),
    "helium-medium": (HELIUM, "medium", False),
    "helium-high": (HELIUM, "high", False),
    "hydrogen": (HYDROGEN, "low", False),
    "hydrogen-medium": (HYDROGEN, "medium", False),
    "flash36": ("gemini-3.6-flash", "minimal", False),
    "native-flash": (FLASH, "low", True),
    "native-helium": (HELIUM, "minimal", True),
    "native-lite": (LITE, "minimal", True),
}
ROOT_URL = "https://generativelanguage.googleapis.com/v1beta/"
TOOL = {
    "name": "lookup_title",
    "description": "查找虚构番剧的剧集记录，只返回工具调用，不要猜答案。",
    "parameters": {"type": "object", "properties": {
        "title": {"type": "string"}, "episode": {"type": "integer"}}, "required": ["title", "episode"]},
}
SYSTEM = (
    "你是陪我看番的桌宠，语气自然。回复严格两行，第一行用【日】开头说一句简短日语，"
    "第二行用【中】开头给同一句的中文。每行最多30字。"
)
CASES = {
    "chat": (SYSTEM, "我回来啦，今天有点累，想听你说句话。"),
    "watch": ("你是追番助手，只根据给定测试帧判断。仅输出JSON，格式为"
              '{"left":"左半边的颜色","right":"右半边的颜色"}。颜色写中文。',
              "从左到右是什么颜色？"),
    "tool": ("调用 lookup_title 查询，不要编造结果。", "请帮我查《星灯》这部番的第七集。"),
    "summary": ("整理事件，严格输出JSON，格式为"
                '{"agreed":"最终约定的星期几","who":"带伞的人名","old":"被取消的星期几"}。',
                "小雪说周三去看电影。小遥答应了。后来小雪说改到周日，雨伞由小遥负责。小遥也同意了。"),
}


def frame():
    """A deterministic two-colour signal. Never capture a real screen."""
    def chunk(name, data):
        return (struct.pack(">I", len(data)) + name + data
                + struct.pack(">I", zlib.crc32(name + data)))
    width, height = 256, 128
    row = b"\x00" + b"\xff\x00\x00" * (width // 2) + b"\x00\x00\xff" * (width // 2)
    data = (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(row * height)) + chunk(b"IEND", b""))
    return base64.b64encode(data).decode("ascii")


def request(config, case):
    model, effort, native = CLIENTS[config]
    system, text = CASES[case]
    if native:
        parts = [{"text": text}]
        payload = {"systemInstruction": {"parts": [{"text": system}]},
                   "contents": [{"role": "user", "parts": parts}],
                   "generationConfig": {"maxOutputTokens": 1024,
                                        "thinkingConfig": {"thinkingLevel": effort}}}
        if case == "tool":
            payload["tools"] = [{"functionDeclarations": [TOOL]}]
        if case == "watch":
            parts.append({"inlineData": {"mimeType": "image/png", "data": frame()}})
        return f"models/{model}:streamGenerateContent?alt=sse", payload
    if case == "watch":
        text = [{"type": "text", "text": text}, {"type": "image_url", "image_url": {
                "url": "data:image/png;base64," + frame(), "detail": "low"}}]
    payload = {"model": model, "stream": True, "max_tokens": 1024, "reasoning_effort": effort,
               "messages": [{"role": "system", "content": system}, {"role": "user", "content": text}]}
    if case == "tool":
        payload["tools"] = [{"type": "function", "function": TOOL}]
    return "openai/chat/completions", payload


def valid(case, text, function, args):
    if case == "chat":
        return bool(re.search(r"【日】[^\n]{1,55}\s*【中】[^\n]{1,55}", text))
    if case == "tool":
        data = json.loads(args)
        return function == "lookup_title" and data["episode"] == 7 and "星灯" in data["title"]
    data = json.loads(text[text.index("{"):text.rindex("}") + 1])
    if case == "watch":
        return "红" in data["left"] and "蓝" in data["right"]
    return ("日" in data["agreed"] or "天" in data["agreed"]) and "遥" in data["who"] and "三" in data["old"]


async def measure(client, key, config, case):
    path, payload = request(config, case)
    native = CLIENTS[config][2]
    headers = {"x-goog-api-key": key} if native else {"Authorization": "Bearer " + key}
    result = dict(case=case, config=config, ok=False, first=None, ready=None, total=None, status=0)
    stamp = time.monotonic()
    text = function = args = ""
    try:
        async with client.stream("POST", path, json=payload, headers=headers) as response:
            result["status"] = response.status_code
            if not response.is_success:
                return result
            async for line in response.aiter_lines():
                if not line.startswith("data:"):
                    continue
                raw = line[5:].strip()
                if raw == "[DONE]":
                    break
                if not raw:
                    continue
                data = json.loads(raw)
                if native:
                    for choice in data.get("candidates", []):
                        for part in choice.get("content", {}).get("parts", []):
                            if not part.get("thought"):
                                text += part.get("text", "")
                            fn = part.get("functionCall") or {}
                            if fn:
                                function = fn.get("name")
                                args = json.dumps(fn.get("args") or {})
                else:
                    for choice in data.get("choices") or []:
                        delta = choice.get("delta") or {}
                        text += delta.get("content") or ""
                        for call in delta.get("tool_calls") or []:
                            fn = call.get("function") or {}
                            function = fn.get("name") or function
                            args += fn.get("arguments") or ""
                now = round((time.monotonic() - stamp) * 1000)
                if (text.strip() or function) and result["first"] is None:
                    result["first"] = now
                if result["ready"] is None and case == "chat" and re.search(r"【日】.+?[。！!?？\n]", text):
                    result["ready"] = now
        result["total"] = round((time.monotonic() - stamp) * 1000)
        result["ok"] = valid(case, text, function, args)
    except Exception as exc:
        result["error"] = type(exc).__name__
    return result


def report(rows):
    def median(values, key):
        times = [v[key] for v in values if v["ok"] and v[key] is not None]
        return round(statistics.median(times)) if times else "-"
    print("\ncase config pass first_ms first_ja_ms total_ms")
    for case, config in sorted({(r["case"], r["config"]) for r in rows}):
        group = [v for v in rows if v["case"] == case and v["config"] == config]
        print(case, config, f"{sum(r['ok'] for r in group)}/{len(group)}",
              *(median(group, key) for key in ("first", "ready", "total")))


async def main(args):
    key = os.getenv("GEMINI_API_KEY", "").strip()
    if not key and sys.stdin.isatty():
        key = getpass.getpass("Gemini API key (hidden): ").strip()
    if not key:
        raise SystemExit("No Google API key configured.")
    rows = []
    rng = random.Random(7341)
    async with httpx.AsyncClient(base_url=ROOT_URL, timeout=25, follow_redirects=False, trust_env=False) as client:
        for n in range(args.rounds):
            jobs = [(k, c) for k in args.configs for c in args.cases]
            rng.shuffle(jobs)
            for cfg, case in jobs:
                row = await measure(client, key, cfg, case)
                print(n + 1, row, flush=True)
                rows.append(row)
                if row["status"] in {401, 403, 429}:
                    print("Permission or rate limit, stopping sweep.")
                    report(rows)
                    return 2
    report(rows)
    if args.save:
        output = ROOT / ".runtime" / "bench"
        output.mkdir(exist_ok=True, parents=True)
        path = output / ("gemini-" + time.strftime("%Y%m%d-%H%M%S") + ".json")
        path.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
        print("Report", path.name)
    return int(not all(r["ok"] for r in rows))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--configs", nargs="+", choices=CLIENTS, default=["flash", "lite"])
    parser.add_argument("--cases", nargs="+", choices=CASES, default=["chat"])
    parser.add_argument("--rounds", type=int, choices=range(1, 6), default=1)
    parser.add_argument("--save", action="store_true", help="Save metadata only to .runtime/bench")
    raise SystemExit(asyncio.run(main(parser.parse_args())))
