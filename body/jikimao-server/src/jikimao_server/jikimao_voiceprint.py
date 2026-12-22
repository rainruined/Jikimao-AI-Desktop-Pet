"""极其猫：声纹——认出主人与别人的声音。

每次说完一句话，后端在做语音识别的同时（并行，不增加等待）用说话人模型把这段声音变成一个
「声纹向量」，和录好的主人声纹比相似度：
  - 够像（owner）→ 是主人，照常亲昵聊天、可调工具、可写长期记忆
  - 是她自己的回声（self）→ 扬声器漏回麦克风的桌宠语音，直接忽略，防自言自语
  - 不像主人（stranger）→
      * 平时：听懂内容，但告诉大脑「这不是主人而是别人的声音」，进入认生/护主模式，且禁用工具与主人记忆写入
      * 一起看屏幕期间：多半是番剧/视频外放串进麦克风，直接忽略不插嘴
  - 未录声纹时保留普通语音输入。已登记但模型缺失或提取失败时，忽略本次输入。

在设置中的「本人声纹」明确确认后，登记窗口才会将本次麦克风片段标为样本。
登记由 voice_enrollment 管理。普通对话只读已完成的声纹，不自动采集录音。
"""

import asyncio
import io
import json
import os
import re
import threading
import time
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import numpy as np
import soundfile as sf
from loguru import logger

_HERE = Path(__file__).resolve()
BACKEND_ROOT = _HERE.parents[2]  # ...\body\jikimao-server
JIKIMAO_ROOT = _HERE.parents[4]  # ...\jikimao

MODEL = Path(os.environ.get(
    "JIKIMAO_SPEAKER_MODEL",
    str(BACKEND_ROOT / "models" / "speaker" / "3dspeaker_speech_campplus_sv_zh_en_16k-common_advanced.onnx"),
))
DIR = Path(os.environ.get("JIKIMAO_VOICEPRINT_DIR", str(JIKIMAO_ROOT / "记忆" / "声纹")))
FLAG = DIR / "录制中.flag"  # 兼容旧代码的路径常量。旧标记不再开启录音。
PRINT = DIR / "声纹.npy"
META = DIR / "声纹.json"

SR = 16000
ENROLL_N = 6  # 录几句
ENROLL_MIN_SEC = 1.5  # 太短的句子不拿来当样本
SHORT_SEC = 1.0  # 短于这个的句子声纹不太准，阈值放宽一点
SHORT_FACTOR = 0.8
DEFAULT_THRESHOLD = 0.45
THRESHOLD_RANGE = (0.30, 0.55)


@dataclass
class VoiceCheck:
    decision: str  # owner, stranger, self, playback, unverified, off or enrolling
    score: Optional[float] = None
    threshold: Optional[float] = None
    pet_score: Optional[float] = None


_lock = threading.Lock()
_extractor = None
_print_lock = threading.RLock()
_print_cache = {"mtime": None, "vec": None, "meta_mtime": None, "threshold": DEFAULT_THRESHOLD}

# 极其猫自身播音跟踪（防音箱外放漏回麦克风变成「陌生人说话」自激循环）
PET_TAIL_SEC = 2.0
PET_ECHO_SIM_IN_WINDOW = 0.35
PET_ECHO_SIM_STRICT = 0.70
PET_RECENT_WINDOW_SEC = 25.0
_SPEECH_CHARS = re.compile(r"[^0-9a-zA-Z\u3040-\u30ff\u3131-\u318e\u4e00-\u9fff\uac00-\ud7a3]+")
_pet_lock = threading.Lock()
_pet_state = {
    "vec": None,
    "count": 0,
    "play_until": 0.0,
    "last_time": 0.0,
    "texts": deque(maxlen=8),
}


def _native_model_path(model: Path) -> str:
    """Keep the install directory out of sherpa's narrow Windows filename API.

    The launcher sets the backend as the working directory before importing
    this module. Do not change cwd, copy the model or rebase external paths.
    """
    if model.is_absolute() and not str(model).isascii():
        try:
            return str(model.relative_to(Path.cwd()))
        except (OSError, ValueError):
            pass
    return str(model)


def _get_extractor():
    global _extractor
    if _extractor is None:
        import sherpa_onnx

        cfg = sherpa_onnx.SpeakerEmbeddingExtractorConfig(model=_native_model_path(MODEL), num_threads=2, debug=False, provider="cpu")
        if not cfg.validate():
            raise RuntimeError(f"说话人模型配置无效: {MODEL}")
        _extractor = sherpa_onnx.SpeakerEmbeddingExtractor(cfg)
        logger.info(f"声纹模型已载入（{MODEL.name}，{_extractor.dim} 维）")
    return _extractor


def embed(audio: np.ndarray, sample_rate: int = SR) -> Optional[np.ndarray]:
    """一段 float32 声音 → 单位长度的声纹向量；太短算不出来时返回 None。"""
    audio = np.asarray(audio, dtype=np.float32)
    if audio.ndim > 1:
        audio = audio[:, 0]
    audio = audio.reshape(-1)
    if sample_rate != SR and len(audio) > 1:
        new_len = int(round(len(audio) * SR / sample_rate))
        if new_len <= 1:
            return None
        audio = np.interp(
            np.linspace(0, len(audio) - 1, new_len),
            np.arange(len(audio)),
            audio,
        ).astype(np.float32)
    with _lock:
        ex = _get_extractor()
        stream = ex.create_stream()
        stream.accept_waveform(sample_rate=SR, waveform=audio)
        stream.input_finished()
        if not ex.is_ready(stream):
            return None
        vec = np.asarray(ex.compute(stream), dtype=np.float32)
    n = float(np.linalg.norm(vec))
    return vec / n if n > 0 else None


def _clean_chars(text: str) -> str:
    return _SPEECH_CHARS.sub("", text or "").lower()


def _learn_pet_vec(wav_bytes: bytes) -> None:
    try:
        if not MODEL.exists():
            return
        audio, sr = sf.read(io.BytesIO(wav_bytes), dtype="float32")
        v = embed(audio, sample_rate=sr)
        if v is None:
            return
        with _pet_lock:
            old = _pet_state["vec"]
            merged = v if old is None else (0.75 * old + 0.25 * v)
            norm = float(np.linalg.norm(merged))
            if norm > 0:
                _pet_state["vec"] = (merged / norm).astype(np.float32)
                _pet_state["count"] += 1
    except Exception as e:  # noqa: BLE001
        logger.debug(f"提取桌宠自身声纹跳过: {e}")


def note_pet_speech(wav_bytes: Optional[bytes], duration_sec: float, text: str = "") -> None:
    """桌宠即将播放一段语音：记录播音时间窗、台词文本与自身声纹，防止外放回声自激。"""
    if not duration_sec or duration_sec <= 0:
        return
    now = time.time()
    spoken = text.splitlines()[0].strip() if text else ""
    cleaned = _clean_chars(spoken)
    should_learn = False
    with _pet_lock:
        start = max(now, _pet_state["play_until"] - PET_TAIL_SEC)
        _pet_state["play_until"] = start + duration_sec + PET_TAIL_SEC
        _pet_state["last_time"] = now
        if len(cleaned) >= 2:
            _pet_state["texts"].append(cleaned)
        count = _pet_state["count"]
        if wav_bytes and duration_sec >= 0.8 and (count < 6 or count % 10 == 0):
            should_learn = True
    if should_learn:
        threading.Thread(target=_learn_pet_vec, args=(wav_bytes,), daemon=True).start()


def note_pet_playback_done() -> None:
    """前端通知本轮语音已播完：收紧回声时间窗（仅保留尾音余量）。"""
    with _pet_lock:
        _pet_state["play_until"] = min(_pet_state["play_until"], time.time() + 1.6)


def note_pet_interrupted() -> None:
    """对话被打断：收紧播音时间窗，但保留短暂余量以防正是她自己的外放触发了打断。"""
    with _pet_lock:
        _pet_state["play_until"] = min(_pet_state["play_until"], time.time() + 2.2)


def is_text_echo(text: str, pet_score: Optional[float] = None) -> bool:
    """辅助判断识别出的文字是不是她刚念过的台词漏回麦克风。"""
    c = _clean_chars(text)
    if len(c) < 2:
        return False
    now = time.time()
    with _pet_lock:
        if now - _pet_state["last_time"] > PET_RECENT_WINDOW_SEC:
            return False
        in_window = now <= _pet_state["play_until"]
        recent = list(_pet_state["texts"])
    if not in_window and pet_score is not None and pet_score < 0.25:
        return False
    for prev in recent:
        if min(len(c), len(prev)) >= 3 and (c in prev or prev in c):
            return True
        if len(c) >= 4 and len(prev) >= 4:
            overlap = sum(1 for ch in set(c) if ch in prev) / max(len(set(c)), 1)
            if overlap >= 0.7:
                return True
    return False


def _load_print():
    with _print_lock:
        return _read_print()


def _read_print():
    """读主人声纹 + 阈值（文件改了自动重读，录完/改阈值不用重启）。"""
    try:
        m = PRINT.stat().st_mtime
    except FileNotFoundError:
        _print_cache.update(mtime=None, vec=None)
        return None, None
    if _print_cache["mtime"] != m:
        _print_cache.update(mtime=m, vec=np.load(PRINT, allow_pickle=False).astype(np.float32))
    try:
        mm = META.stat().st_mtime
        if _print_cache["meta_mtime"] != mm:
            meta = json.loads(META.read_text(encoding="utf-8"))
            _print_cache.update(meta_mtime=mm, threshold=float(meta.get("threshold", DEFAULT_THRESHOLD)))
    except (OSError, ValueError):
        pass
    return _print_cache["vec"], _print_cache["threshold"]


def verify(audio: np.ndarray, *, strict: bool = False) -> VoiceCheck:
    """已登记时，无法核验与未启用声纹必须区分。严格模式下短音也使用登记阈值。"""
    try:
        vec, thr = _load_print()
        if vec is None:
            return VoiceCheck("off")
        if not MODEL.is_file() or not np.isfinite(thr) or not 0 < thr <= 1:
            return VoiceCheck("unverified")
        if len(audio) < int(SR * 0.15) or not np.isfinite(audio).all():
            return VoiceCheck("unverified", threshold=thr)
        v = embed(audio)
        if v is None:
            return VoiceCheck("unverified", threshold=thr)
        score = float(v @ vec)
        if not np.isfinite(score):
            return VoiceCheck("unverified", threshold=thr)
        if not strict and len(audio) / SR < SHORT_SEC:
            thr = thr * SHORT_FACTOR
        if score >= thr:
            return VoiceCheck("owner", score, thr)

        now = time.time()
        with _pet_lock:
            pet_vec = _pet_state["vec"]
            in_window = now <= _pet_state["play_until"]
            recent_pet = (now - _pet_state["last_time"]) <= PET_RECENT_WINDOW_SEC
        pet_score = float(v @ pet_vec) if pet_vec is not None else None
        if (in_window and (pet_vec is None or pet_score >= PET_ECHO_SIM_IN_WINDOW)) or (
            recent_pet and pet_score is not None and pet_score >= PET_ECHO_SIM_STRICT
        ):
            return VoiceCheck("self", score, thr, pet_score)
        return VoiceCheck("stranger", score, thr, pet_score)
    except Exception as e:  # noqa: BLE001
        logger.warning("声纹核验失败，本句忽略 ({})", type(e).__name__)
        return VoiceCheck("unverified")


async def check(audio: np.ndarray, *, strict: bool = False) -> VoiceCheck:
    return await asyncio.to_thread(verify, audio, strict=strict)
