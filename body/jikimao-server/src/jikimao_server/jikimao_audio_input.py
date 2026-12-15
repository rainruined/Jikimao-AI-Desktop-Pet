# -*- coding: utf-8 -*-
"""极其猫：Gemini 原生听主人原声 + 后台静默精准转写回填记忆。

工作方式：
1. 麦克风录到的 16kHz float32 语音直接压成内存 wav base64，连同参考文本一起发给 Gemini 原生听：
   - 0 额外本地显存占用
   - 中/日/英混说与动漫专有名词准度大幅提升
   - 直接听得出主人的语气、情绪、停顿和笑声
2. 同时后台异步用便宜的 gemini-3.8-flash 对这段原声做一次忠实转写（约 0.4 分人民币/次，零延迟增加），
   转写完成后自动把内存 _memory 和 chat_history 里的 SenseVoice 错词替换成准确原文，
   确保几轮之后回忆和每日长期记忆整理都准确无误。

关掉原生原声：环境变量 JIKIMAO_NATIVE_AUDIO=0。
关掉后台精准转写：环境变量 JIKIMAO_BG_TRANSCRIBE=0。
"""

import asyncio
import base64
import io
import os
import re
import wave
from typing import Optional, Tuple

import numpy as np
from loguru import logger

from .backend_api import backend_api
from .background_transport import background_client
from . import task_budget

from .chat_history_manager import replace_recent_message

NATIVE_AUDIO_ENABLED = os.environ.get("JIKIMAO_NATIVE_AUDIO", "1") != "0"
BG_TRANSCRIBE_ENABLED = os.environ.get("JIKIMAO_BG_TRANSCRIBE", "1") != "0"


SR = 16000
MIN_AUDIO_SEC = 0.2
MAX_AUDIO_SEC = 45.0
MIN_RMS = 0.0008

OWNER_VOICE_NOTE = (
    "（添付の音声は、{owner}がいま直接話しかけた肉声です。"
    "言葉だけでなく声のトーンや感情も正確に聞き取って返事してください。"
    "下の文字起こしはローカル自動認識の参考なので、誤字・誤変換があれば必ず肉声のほうを最優先してください）"
)
STRANGER_VOICE_NOTE = (
    "（添付の音声は、飼い主ではない別の人の肉声です。内容を聞き取ったうえで人見知り・警戒モードで対応してください）"
)

_TRANSCRIBE_PROMPT = (
    "请忠实转写附件音频里说话人的原话。保持说话人原本使用的语言（日语、中文、英文或混杂），"
    "不要翻译，不要加任何解释、括号说明或引号，只输出纯文本转写结果。"
    "如果音频只有环境噪音、没有有效人声，只输出空字符串。"
)


def audio_np_to_wav_b64(
    audio: np.ndarray, sample_rate: int = SR
) -> Optional[Tuple[str, float]]:
    """将 16kHz float32 语音转为内存 WAV base64。返回 (b64, secs) 或 None。"""
    if not NATIVE_AUDIO_ENABLED or audio is None:
        return None
    arr = np.asarray(audio, dtype=np.float32).reshape(-1)
    if len(arr) == 0:
        return None
    secs = len(arr) / float(sample_rate)
    if secs < MIN_AUDIO_SEC:
        return None
    if secs > MAX_AUDIO_SEC:
        arr = arr[-int(MAX_AUDIO_SEC * sample_rate) :]
        secs = len(arr) / float(sample_rate)
    rms = float(np.sqrt(np.mean(arr ** 2)))
    if rms < MIN_RMS:
        return None
    peak = float(np.max(np.abs(arr)))
    if 0 < peak < 0.4:
        arr = arr * (0.85 / peak)
    pcm = (np.clip(arr, -1.0, 1.0) * 32767).astype(np.int16)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sample_rate)
        w.writeframes(pcm.tobytes())
    return base64.b64encode(buf.getvalue()).decode("ascii"), secs


def concat_audio_clips(a: np.ndarray, b: np.ndarray, gap_sec: float = 0.25) -> np.ndarray:
    """将思考期补说的两段语音拼成一段连续语音（中间插 0.25s 静音间隔）。"""
    a1 = np.asarray(a, dtype=np.float32).reshape(-1)
    b1 = np.asarray(b, dtype=np.float32).reshape(-1)
    gap = np.zeros(int(SR * gap_sec), dtype=np.float32)
    merged = np.concatenate([a1, gap, b1])
    max_samples = int(MAX_AUDIO_SEC * SR)
    if len(merged) > max_samples:
        merged = merged[-max_samples:]
    return merged


async def transcribe_wav_b64(wav_b64: str) -> Optional[str]:
    """用 gemini-3.8-flash 忠实转写原声。失败返回 None。"""
    if not BG_TRANSCRIBE_ENABLED or not wav_b64:
        return None
    try:
        route = backend_api("transcribe")
    except ValueError:
        return None
    payload = {
        "model": route.model,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": _TRANSCRIBE_PROMPT},
                    {"type": "input_audio", "input_audio": {"data": wav_b64, "format": "wav"}},
                ],
            }
        ],
        "temperature": 0.0,
        "max_tokens": 512,
    }
    headers = route.headers
    try:
        async with background_client(route.url, timeout=25.0) as client:
            resp = await task_budget.post(client, "transcribe", route.url, route=route, json=payload, headers=headers)
            resp.raise_for_status()
            data = resp.json()
        choices = data.get("choices") or []
        if not choices:
            return None
        text = ((choices[0].get("message") or {}).get("content") or "").strip()
        text = re.sub(r"^[\"'「『]+|[\"'」』]+$", "", text).strip()
        return text or None
    except Exception as e:  # noqa: BLE001
        logger.debug(f"后台精准转写失败（忽略，沿用本地识别）: {e}")
        return None


def schedule_transcript_backfill(
    wav_b64: str,
    old_mem_text: str,
    old_history_text: str,
    is_stranger: bool,
    agent_engine,
    conf_uid: Optional[str],
    history_uid: Optional[str],
    message_id: Optional[int] = None,
) -> None:
    """后台静默转写并回填到 agent._memory 与 chat_history，不阻塞主回复。"""
    if not BG_TRANSCRIBE_ENABLED or not wav_b64 or is_stranger:
        return

    async def _worker():
        clean = await transcribe_wav_b64(wav_b64)
        if not clean:
            return
        new_hist = f"（別人の声）{clean}" if is_stranger else clean
        if old_mem_text and "[User has also provided images]" in old_mem_text:
            new_mem = f"{new_hist}\n\n[User has also provided images]"
        else:
            new_mem = new_hist

        updated_mem = False
        if hasattr(agent_engine, "update_recent_user_message"):
            ref = (conf_uid, history_uid, message_id) if message_id is not None else None
            updated_mem = agent_engine.update_recent_user_message(
                old_mem_text, new_mem, **({"ref": ref} if ref else {})
            )
        updated_hist = False
        if conf_uid and history_uid and old_history_text:
            updated_hist = replace_recent_message(
                conf_uid=conf_uid,
                history_uid=history_uid,
                role="human",
                old_content=old_history_text,
                new_content=new_hist,
                message_id=message_id,
            )
        if updated_mem or updated_hist:
            logger.debug("后台精准转写已回填")

    try:
        asyncio.create_task(_worker())
    except RuntimeError:
        pass
