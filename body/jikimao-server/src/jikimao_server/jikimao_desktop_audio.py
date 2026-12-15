"""极其猫：一起看番时让她「听见」桌面的声音（台词、声音、BGM），这样能聊剧情、角色、声优。

不是用麦克风听（麦克风那边有声纹过滤，只认主人），而是直接从系统录「扬声器正在放的声音」（WASAPI 回环）：
  - 共享开始时才录，120 秒没有续帧会停。单条带图消息不能重启采集。
  - 只存在内存里（最近 65 秒的环形缓冲），不写硬盘
  - 每次带屏幕截图的发言（主人说话、或她每 20~30 秒的看番点评），把「上次发言之后到现在」
    最多 30 秒的声音作为音频附件一起发给模型
  - 她自己的声音也会从扬声器放出来，这些时段会被剪掉（按发给客户端的每段语音时长推算播放时间），
    免得她把自己的话当成番里的台词
  - 几乎没声音（视频暂停）就不附
关掉：环境变量 JIKIMAO_DESKTOP_AUDIO=0。
"""

import base64
import io
import os
import threading
import time
import warnings
import wave
from collections import deque

import numpy as np
from loguru import logger

SR = 16000
BLOCK_SEC = 0.5
KEEP_SEC = 65.0
MAX_CLIP_SEC = 30.0
MIN_CLIP_SEC = 1.5
IDLE_STOP_SEC = 120.0
SILENCE_RMS = 0.003
PET_MARGIN_SEC = 0.4
DEVICE_CHECK_SEC = 30.0

NOTE = (
    "（添付の音声は、いっしょに見ている動画のさっきまでの音。セリフ・声・BGM を聞いて話題にしていい。"
    "{owner}の声でも、あなた自身の声でもない。"
    "声優の名前は、作品とキャラクターが分かっていて確信があるときだけ言う。声だけで断定しない）"
)

ENABLED = os.environ.get("JIKIMAO_DESKTOP_AUDIO", "1") != "0"

_lock = threading.Lock()
_blocks = deque()  # (结束时刻, float32 数组)
_pet = deque()  # 她自己说话的时段 (开始, 结束)
_state = {
    "thread": None,
    "last_touch": 0.0,
    "cursors": {},  # Legacy take_clip() callers only. Live sessions own their cursors.
    "generation": 0,
    "play_end": 0.0,
}


class ClipCursor:
    """A single consumer in one viewing segment. A late result cannot reopen it."""

    def __init__(self, since: float):
        self.end: float | None = since

    def close(self):
        with _lock:
            self.end = None


def _start_recorder_locked():
    thread = threading.Thread(target=_run, name="jkm-desktop-audio", daemon=True)
    _state["thread"] = thread
    thread.start()


def touch():
    """Renew capture for an unpaused, confirmed share."""
    if not ENABLED:
        return
    with _lock:
        _state["last_touch"] = time.time()
        thread = _state["thread"]
        if thread is None or not thread.is_alive():
            _start_recorder_locked()


def stop():
    """Discard buffered samples now, including a read still in flight at stop."""
    with _lock:
        _state["last_touch"] = 0.0
        _state["generation"] += 1
        _blocks.clear()
        _state["cursors"].clear()


def is_recording():
    th = _state["thread"]
    return th is not None and th.is_alive()


def _open_loopback(sc):
    speaker = sc.default_speaker()
    return speaker.name, sc.get_microphone(id=str(speaker.name), include_loopback=True)


def _run():
    try:
        import soundcard as sc
    except Exception as e:  # noqa: BLE001
        logger.warning(f"桌面声音：soundcard 不可用，这次不听桌面声音（{e}）")
        return
    warnings.filterwarnings("ignore", module="soundcard")  # 没声音时的 data discontinuity 警告
    retired = False
    try:
        while time.time() - _state["last_touch"] < IDLE_STOP_SEC:
            name, mic = _open_loopback(sc)
            logger.info(f"🎧 开始听桌面声音（{name}）")
            opened = time.time()
            with mic.recorder(samplerate=SR, channels=1) as rec:
                while time.time() - _state["last_touch"] < IDLE_STOP_SEC:
                    generation = _state["generation"]
                    data = rec.record(numframes=int(SR * BLOCK_SEC))
                    now = time.time()
                    with _lock:
                        if generation != _state["generation"] or not _state["last_touch"]:
                            continue
                        _blocks.append((now, np.asarray(data[:, 0], dtype=np.float32).copy()))
                        while _blocks and now - _blocks[0][0] > KEEP_SEC:
                            _blocks.popleft()
                    if now - opened > DEVICE_CHECK_SEC:  # 换了默认输出设备（插耳机）就重新接
                        opened = now
                        if sc.default_speaker().name != name:
                            break
        retired = True
    except Exception as e:  # noqa: BLE001
        logger.warning(f"桌面声音录制出错，停止: {e}")
    finally:
        with _lock:
            _blocks.clear()
            _pet.clear()
            _state["cursors"].clear()
            if _state["thread"] is threading.current_thread():
                _state["thread"] = None
                # Resume can race the previous device's context manager closing.
                # Restart only on a clean exit, never spin on driver failures.
                if (retired and _state["last_touch"]
                        and time.time() - _state["last_touch"] < IDLE_STOP_SEC):
                    _start_recorder_locked()
        logger.info("🎧 不听桌面声音了（缓存已清空）")


def note_pet_audio(seconds):
    """她的一段语音要播了（发给客户端）。按顺序排在上一段后面，推算这段在扬声器里播放的时段。"""
    if not is_recording() or not seconds:
        return
    now = time.time()
    start = max(now, _state["play_end"])
    _state["play_end"] = start + seconds
    with _lock:
        _pet.append((start - PET_MARGIN_SEC, start + seconds + PET_MARGIN_SEC))
        while _pet and now - _pet[0][1] > KEEP_SEC:
            _pet.popleft()


def note_pet_interrupted():
    """她的语音被主人打断：收紧未播完的时段，免得把接下来几秒的番剧声音误剪掉。"""
    now = time.time()
    _state["play_end"] = min(_state["play_end"], now + 0.3)
    with _lock:
        updated = deque()
        for a, b in _pet:
            if a <= now + 0.3:
                updated.append((a, min(b, now + 0.4)))
        _pet.clear()
        _pet.extend(updated)


def commit_clip(consumer: str | ClipCursor = "chat", end_ts: float | None = None):
    """确认某个消费者已成功消费到 end_ts 时刻的桌面声音。"""
    ts = time.time() if end_ts is None else float(end_ts)
    with _lock:
        if isinstance(consumer, ClipCursor):
            if consumer.end is not None:
                consumer.end = max(consumer.end, ts)
            return
        prev = _state["cursors"].get(consumer, 0.0)
        if ts > prev:
            _state["cursors"][consumer] = ts


def peek_clip(consumer: str | ClipCursor = "chat", max_sec: float = MAX_CLIP_SEC):
    """读取该消费者「上次确认之后」到现在、最多 max_sec 秒的桌面声音（不推进游标）。
    返回 (wav 的 base64, 秒数, end_ts)；没在录、太短或几乎无声时返回 None。"""
    if not is_recording():
        return None
    now = time.time()
    with _lock:
        last_end = consumer.end if isinstance(consumer, ClipCursor) else _state["cursors"].get(consumer, 0.0)
        if last_end is None or not _state["last_touch"]:
            return None
        blocks = list(_blocks)
        pet = list(_pet)
    start = max(last_end, now - max_sec)
    pieces = []
    for t_end, data in blocks:
        t = t_end - (np.arange(len(data), 0, -1) / SR)  # 每个采样点的时刻
        keep = t >= start
        for a, b in pet:
            keep &= ~((t >= a) & (t <= b))
        if keep.any():
            pieces.append(data[keep])
    if not pieces:
        return None
    clip = np.concatenate(pieces)
    secs = len(clip) / SR
    if secs < MIN_CLIP_SEC or float(np.sqrt(np.mean(clip ** 2))) < SILENCE_RMS:
        return None
    peak = float(np.max(np.abs(clip)))
    if 0 < peak < 0.5:  # 声音太小就放大一点，方便模型听清
        clip = clip * (0.9 / peak)
    pcm = (np.clip(clip, -1, 1) * 32767).astype(np.int16)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(pcm.tobytes())
    return base64.b64encode(buf.getvalue()).decode("ascii"), secs, now


def take_clip(consumer: str = "chat", max_sec: float = MAX_CLIP_SEC):
    """兼容旧接口：取出并立刻推进游标，返回 (wav 的 base64, 秒数) 或 None。"""
    res = peek_clip(consumer=consumer, max_sec=max_sec)
    if not res:
        return None
    b64, secs, end_ts = res
    commit_clip(consumer=consumer, end_ts=end_ts)
    return b64, secs


def recent_playback(seconds: float) -> np.ndarray | None:
    """Borrow existing watch audio for local echo detection only. Never start capture or move a cursor."""
    if not ENABLED or not is_recording():
        return None
    now = time.time()
    with _lock:
        if (not _state["last_touch"] or now - _state["last_touch"] >= IDLE_STOP_SEC
                or not _blocks or now - _blocks[-1][0] > 1.25):
            return None
        cutoff = now - min(12.0, seconds)
        chunks = []
        end = _blocks[-1][0]
        for stamp, data in reversed(_blocks):
            if stamp < cutoff or end - stamp > 1.25:
                break
            chunks.append(data)
            end = stamp
    return np.concatenate(chunks[::-1]) if chunks else None
