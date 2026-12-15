"""Opt-in smoke test for a synthetic desktop conversation. Never reads user data."""
import argparse
import asyncio
import getpass
import json
import os
from pathlib import Path
import sys
import time

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "body/jikimao-server/src"))
from jikimao_server.model_policy import (DEFAULT_PROXY, GEMINI_API, GEMINI_FLASH, GEMINI_LITE,  # noqa: E402
                                          foreground_models, gemini_options, normalize_endpoint)

PROMPT = [
    {"role": "user", "content": "我们一起看虚构的《星灯》第三集。我猜守门人会回来。"},
    {"role": "assistant", "content": "那我猜他会留在月球。"},
    {"role": "user", "content": "我当时猜了什么？只用一句中文回答，保留守门人三个字。"},
]


async def probe(args):
    if args.gemini:
        base = GEMINI_API
        key = os.environ.get("GEMINI_API_KEY", "").strip()
        if not key and sys.stdin.isatty():
            key = getpass.getpass("Gemini API key (hidden): ").strip()
        if not key:
            raise SystemExit("No Gemini credential supplied.")
    elif args.grok:
        base = "https://api.x.ai/v1"
        if not sys.stdin.isatty():
            raise SystemExit("Use an interactive terminal for the hidden credential prompt.")
        key = getpass.getpass("xAI API key (hidden): ").strip()
        if not key:
            raise SystemExit("No credential supplied.")
    else:
        import yaml
        cfg = yaml.safe_load(args.local_config.read_text("utf-8-sig"))
        cfg = cfg["character_config"]["agent_config"]["llm_configs"]["openai_compatible_llm"]
        base = normalize_endpoint(cfg["base_url"])
        if base != DEFAULT_PROXY:
            raise SystemExit("Expected the original loopback endpoint.")
        key = cfg["llm_api_key"]
    headers = {"Authorization": "Bearer " + key}
    async with httpx.AsyncClient(headers=headers, trust_env=False, timeout=25, follow_redirects=False) as client:
        if args.grok:
            catalog = await client.get(base + "/models")
            catalog.raise_for_status()
            available = {m["id"] for m in catalog.json()["data"]}
            options = ("grok-4.6", "grok-4.7")
            model = next((m for m in options if m in available), None)
            if not model:
                print("No matching chat model. Available Grok models:",
                      sorted(m for m in available if m.startswith("grok-"))[:30])
                return 2
            models = [model]
        elif args.gemini:
            models = [GEMINI_FLASH, GEMINI_LITE]
        else:
            models = list(dict.fromkeys(
                foreground_models(cfg["model"], base, has_image=False,
                                  environ={"JIKIMAO_MODEL_PROFILE": profile})[0]
                for profile in ("low", "quality")
            ))
        success = 0
        for model in models:
            payload = {"model": model, "messages": PROMPT, "max_tokens": 1024 if args.gemini else 192, "stream": True}
            payload.update(gemini_options(base, model))
            start = time.monotonic()
            first = None
            answer = ""
            async with client.stream("POST", base + "/chat/completions", json=payload) as resp:
                if resp.status_code != 200:
                    print(model, "HTTP", resp.status_code)
                    continue
                async for line in resp.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    record = line[5:].strip()
                    if record == "[DONE]":
                        break
                    for choice in json.loads(record).get("choices", []):
                        part = (choice.get("delta") or {}).get("content")
                        if part:
                            first = first or time.monotonic()
                            answer += part
            ok = "守门人" in answer and "回来" in answer
            print(model, "first_text_ms", round((first-start)*1000) if first else None,
                  "total_ms", round((time.monotonic()-start)*1000), "recall", ok)
            success += int(ok)
        return 0 if success == len(models) else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--gemini", action="store_true")
    target.add_argument("--grok", action="store_true")
    target.add_argument("--local-config", type=Path)
    try:
        raise SystemExit(asyncio.run(probe(parser.parse_args())))
    except httpx.HTTPStatusError as exc:
        raise SystemExit(f"API returned HTTP {exc.response.status_code}") from None
    except Exception as exc:
        raise SystemExit(f"API test failed ({type(exc).__name__})") from None
