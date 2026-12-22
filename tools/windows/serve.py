"""Self-contained desktop entry. Only the launcher supplies a new session and port."""
import argparse
import asyncio
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))


def prepare(check):
    port = int(os.environ.get("JIKIMAO_DESKTOP_PORT", "12593"))
    secret = os.environ.get("JIKIMAO_DESKTOP_SESSION", "")
    install_language = os.environ.get("JIKIMAO_INSTALL_LANGUAGE")
    if port < 1024 or port > 65535 or (not check and len(secret) != 64):
        raise RuntimeError("Start the application from the desktop launcher.")
    for key in list(os.environ):
        if key.upper().startswith(("JIKIMAO_", "OPENAI_")) or key in {"GEMINI_API_KEY", "XAI_API_KEY"}:
            os.environ.pop(key, None)
    os.environ.update(JIKIMAO_PROVIDER="gemini", JIKIMAO_DEV_PREVIEW="1", JIKIMAO_PORTABLE="1", JIKIMAO_DESKTOP_SESSION=secret)
    if install_language in ("zh", "en", "ja", "ko"):
        os.environ["JIKIMAO_INSTALL_LANGUAGE"] = install_language
    import preview_server
    preview_server.PORT = port
    preview_server.prepare()
    preview_server.logger.remove()
    base = preview_server.SERVER
    for directory in ("avatars", "characters", "backgrounds", "generated-images", "live2d-models",
                      "cache", "frontend", "web_tool", "chat_history", "tap_voice_cache"):
        (base / directory).mkdir(exist_ok=True)
    from src.jikimao_server.memory_scope import atomic_write
    # Keep the local tool catalog valid if the whole folder moves.
    catalog = {"mcp_servers": {"jikimao": {"command": sys.executable, "cwd": str(base),
                 "args": ["-B", str(ROOT / "tools/preview_tools.py")]}}}
    atomic_write(base / "mcp_servers.json", json.dumps(catalog, ensure_ascii=False))
    return preview_server


def check_audio():
    """Exercise the optional resampler and native speaker model without a microphone or TTS server."""
    from io import BytesIO
    import numpy as np
    import soundfile as sf
    from src.jikimao_server import jikimao_voiceprint
    from src.jikimao_server.tts.aivis_runtime import _adjust_playback_rate

    hz = 16000
    signal = np.sin(np.arange(hz) * (2 * np.pi * 440 / hz)).astype(np.float32) * .5
    # Use synthetic PCM in memory only. No samples or embeddings are stored.
    vector = jikimao_voiceprint.embed(signal)
    if vector is None or not np.isfinite(vector).all() or not np.isclose(np.linalg.norm(vector), 1):
        raise RuntimeError("Speaker model failed its synthetic input check")
    source = BytesIO()
    sf.write(source, np.column_stack((signal, np.zeros_like(signal))), hz, format="WAV", subtype="PCM_16")
    for rate in (950, 1023):
        result = _adjust_playback_rate(source.getvalue(), rate)
        pcm, actual_hz = sf.read(BytesIO(result), always_2d=True)
        peak = np.argmax(np.abs(np.fft.rfft(pcm[:, 0]))) * actual_hz / len(pcm)
        if (actual_hz != hz or pcm.shape[1] != 2 or np.any(pcm[:, 1])
                or abs(len(pcm) - hz * 1000 / rate) > 1 or abs(peak - 440 * rate / 1000) > 1
                or not .48 < np.max(np.abs(pcm[:, 0])) < .501):
            raise RuntimeError("Aivis PCM conversion failed")
    print("Synthetic speaker and pitch checks passed", flush=True)


async def start(check):
    entry = prepare(check)
    server = entry.create_server(entry.SERVER / "conf.yaml")
    if not check:
        await entry.serve(server)
        return
    # Validate the actual backend, including local ASR, without opening a network port.
    await server.initialize()
    ctx = server.default_context_cache
    if not (ctx.asr_engine and ctx.agent_engine and ctx.tool_manager and ctx.tts_engine):
        raise RuntimeError("Missing service")
    check_audio()
    print("Local services ready", type(ctx.asr_engine).__name__, type(ctx.agent_engine).__name__,
          type(ctx.tts_engine).__name__, type(ctx.tool_manager).__name__, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    debug = parser.parse_args().check
    try:
        asyncio.run(start(debug))
    except Exception as exc:
        if debug:
            raise
        # Never log conversation content, keys, configuration, paths or device metadata.
        (ROOT / ".runtime").mkdir(exist_ok=True)
        (ROOT / ".runtime" / "startup-error.txt").write_text(type(exc).__name__, encoding="utf-8")
        raise SystemExit(1) from None
