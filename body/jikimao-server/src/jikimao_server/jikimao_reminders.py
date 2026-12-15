# -*- coding: utf-8 -*-
"""极其猫：主人轮次计数（供语音二步确认防注入）+ 定时提醒后台触发器。"""

import asyncio
import json
import math
import time
from typing import Awaitable, Callable, Dict

from loguru import logger

from .memory_scope import memory_dir, atomic_write, write_lock
from .owner_identity import owner_address

_tasks: Dict[str, asyncio.Task] = {}


def bump_owner_turn() -> int:
    """每当主人发出一条真实新消息时递增轮次号，供 MCP 的语音二步确认核验，彻底防单轮 prompt injection。"""
    path = memory_dir() / ".turn_state.json"
    try:
        with write_lock(path):
            counter = 0
            if path.exists():
                counter = int(json.loads(path.read_text(encoding="utf-8")).get("turn_id", 0))
            counter += 1
            atomic_write(path, json.dumps({"turn_id": counter, "ts": time.time()}))
            return counter
    except (OSError, ValueError, AttributeError, TypeError):
        return 0


def _read_items(path):
    if not path.exists():
        return []
    items = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(items, list) or any(
        not isinstance(item, dict) or not isinstance(item.get("message"), str)
        or not isinstance(item.get("fire_at"), (float, int)) or not math.isfinite(item["fire_at"])
        for item in items
    ):
        raise ValueError("Invalid reminder file")
    return items


def _save_items(path, items):
    atomic_write(path, json.dumps(items, ensure_ascii=False, indent=2))


def manage_reminders(name: str, *, minutes=0, message="", keyword="") -> str:
    path = memory_dir() / ".reminders.json"
    with write_lock(path):
        items = _read_items(path)
        now = time.time()
        if name == "set_reminder":
            if not 0 < minutes <= 1440 or not 1 <= len(message.strip()) <= 300:
                raise ValueError("Invalid reminder")
            deadline = now + minutes * 60
            items.append({"fire_at": deadline, "message": message.strip()})
            _save_items(path, items)
            return f"已设好提醒，将在 {time.strftime('%H:%M:%S', time.localtime(deadline))} 提醒你。"
        if name == "list_reminders":
            ordered = sorted(items, key=lambda item: item["fire_at"])
            return "\n".join(
                f"{time.strftime('%H:%M:%S', time.localtime(item['fire_at']))} {item['message']}"
                for item in ordered[:20]
            ) or "当前没有提醒。"
        if name != "cancel_reminder":
            raise ValueError("Unknown reminder action")
        key = keyword.strip().casefold()
        remaining = ([item for item in items if key not in item["message"].casefold()]
                     if key else items[:-1])
        if len(remaining) == len(items):
            return "没有对应的提醒。"
        _save_items(path, remaining)
        return f"已取消 {len(items) - len(remaining)} 条提醒。"


def _pop_due_reminders() -> list:
    path = memory_dir() / ".reminders.json"
    if not path.exists():
        return []
    try:
        with write_lock(path):
            items = _read_items(path)
            now = time.time()
            due = [item for item in items if item["fire_at"] <= now]
            if due:
                _save_items(path, [item for item in items if item["fire_at"] > now])
            return due
    except (ValueError, OSError, TimeoutError):
        logger.warning("无法读取或保存提醒，保留原始文件。")
        return []


def start_client(
    client_uid: str,
    speak_reminder_cb: Callable[[str, str], Awaitable[None]],
    is_busy_cb: Callable[[str], bool],
) -> None:
    prev = _tasks.get(client_uid)
    if prev and not prev.done():
        return

    async def _loop():
        try:
            while True:
                await asyncio.sleep(5.0)
                if is_busy_cb(client_uid):
                    continue
                due = await asyncio.to_thread(_pop_due_reminders)
                if not due:
                    continue
                msgs = [str(d.get("message") or "时间到啦") for d in due]
                combined = "；".join(msgs)
                logger.info("已触发定时提醒")
                prompt = (
                    f"（さっき{owner_address().actor}に頼まれていたタイマー・リマインダーの時間になりました。"
                    f"リマインド内容：「{combined}」。"
                    "可愛く親しみやすく1〜2文で「時間だよ」と声をかけて教えてあげて。この括弧書きには触れないこと）"
                )
                try:
                    await speak_reminder_cb(client_uid, prompt)
                except Exception as e:  # noqa: BLE001
                    logger.warning(f"⏰ 发送定时提醒失败: {e}")
        except asyncio.CancelledError:
            pass

    try:
        _tasks[client_uid] = asyncio.get_running_loop().create_task(_loop())
    except RuntimeError:
        pass


def cleanup_client(client_uid: str) -> None:
    t = _tasks.pop(client_uid, None)
    if t and not t.done():
        t.cancel()
