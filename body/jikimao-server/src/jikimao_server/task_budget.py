"""本机后台请求次数上限。计数单位是一次请求尝试，不代表 token 或费用。

在每次后台请求（含重试、切换模型）发出前调用 reserve(task)，返回 False 就跳过。
成功预留后即计数，请求失败也不退回。异步路径可用 await asyncio.to_thread(reserve, task)。
每个角色按本地自然日计数，各进程共用其数据库。表内只存日期、任务名和次数。

JIKIMAO_BG_DAILY_LIMIT 控制每日总量，JIKIMAO_<TASK>_DAILY_LIMIT 控制分项，
例如 JIKIMAO_WATCH_DAILY_LIMIT。未设置或空字符串使用默认值，0 禁用，
显式无效值也按 0 处理。JIKIMAO_BUDGET_DB 默认服务目录下的 .runtime/task_budget.sqlite3。
旧路径保留给默认角色，其他角色在同目录的 roles/<角色 ID>/ 下各用一份同名文件。
"""

import asyncio
import logging
import os
import sqlite3
from contextlib import closing, contextmanager
from contextvars import ContextVar
from datetime import date
from pathlib import Path

from .background_settings import effective_env, role_mismatch
from .memory_scope import DEFAULT_ROLE, _role_folder, bind_role, validate_role
from .performance import Measurement, measurement_role

_LOG = logging.getLogger(__name__)
_TOTAL = 600
_TASKS = {
    "watch": 480,  # 观察、自动吐槽和重试共享，每次向模型发起请求前计一次
    "summary": 24,
    "anime_summary": 12,
    "review_search": 8,
    "peek": 24,
    "transcribe": 60,
    "tap": 24,
}
_CREATE = """
    CREATE TABLE IF NOT EXISTS jikimao_daily_calls (
        day TEXT NOT NULL,
        task TEXT NOT NULL,
        used INTEGER NOT NULL CHECK (used >= 0),
        PRIMARY KEY (day, task)
    ) WITHOUT ROWID
"""


def _base() -> Path:
    override = os.environ.get("JIKIMAO_BUDGET_DB", "").strip()
    return (Path(override).expanduser().absolute() if override else
            Path(__file__).resolve().parents[2] / ".runtime" / "task_budget.sqlite3")


def usage_folder(role: str) -> Path:
    return _role_folder(_base().parent, validate_role(role), child="roles")


def _path() -> Path:
    path = _base()
    role = validate_role(measurement_role())
    if role == DEFAULT_ROLE:
        return path
    scoped = _role_folder(path.parent, role, child="roles") / path.name
    if scoped.is_symlink():
        raise PermissionError("Role budget cannot use a linked database")
    return scoped


def _today() -> str:
    return date.today().isoformat()


def _limit(name: str, default: int, env) -> int:
    value = env.get(f"JIKIMAO_{name.upper()}_DAILY_LIMIT", "").strip()
    if not value:
        return default
    if not value.isascii() or not value.isdecimal() or len(value) > 18:
        return 0
    return int(value)


def _counts(db: sqlite3.Connection, day: str) -> dict[str, int]:
    rows = db.execute(
        "SELECT task, used FROM jikimao_daily_calls WHERE day = ?", (day,)
    )
    counts = dict(rows)
    if any(type(n) is not int or n < 0 for n in counts.values()):
        raise ValueError("Invalid counters")
    return counts


def reserve(task: str) -> bool:
    """原子预留一次尝试。数据库异常时暂停后台请求，前台始终免计。"""
    if task in ("chat", "vision"):
        return True
    if not isinstance(task, str) or task not in _TASKS:
        return False
    try:
        # Freeze the same identity for both settings and storage. The live
        # desktop role can change while this worker is waiting on SQLite.
        with bind_role(measurement_role()):
            env = effective_env()
            total = _limit("bg", _TOTAL, env)
            limit = _limit(task, _TASKS[task], env)
            if not total or not limit:
                return False
            path = _path()
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(path, timeout=0.35)) as db:
            # 先拿到跨进程写锁再读取日期和用量，检查及更新同属一笔事务。
            db.execute("BEGIN IMMEDIATE")
            db.execute(_CREATE)
            day = _today()
            counts = _counts(db, day)
            if sum(counts.values()) >= total or counts.get(task, 0) >= limit:
                return False  # 关闭连接自动回滚
            db.execute(
                """INSERT INTO jikimao_daily_calls(day, task, used) VALUES (?, ?, 1)
                   ON CONFLICT(day, task) DO UPDATE SET used = used + 1""",
                (day, task),
            )
            db.commit()
            return True
    except (OSError, sqlite3.Error, RuntimeError, ValueError) as exc:
        _LOG.warning("后台次数配额暂不可用，已跳过此次请求 (%s)", type(exc).__name__)
        return False


def snapshot() -> dict:
    """只读快照。分项 remaining 取分项与总量剩余值的较小者。"""
    day = _today()
    counts = {}
    ok = True
    env = {}
    try:
        with bind_role(measurement_role()):
            env = effective_env()
            path = _path()
        if path.exists():
            with closing(
                sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=0.35)
            ) as db:
                counts = _counts(db, day)
    except (OSError, sqlite3.Error, RuntimeError, ValueError):
        ok = False

    def usage(name, default, used):
        limit = _limit(name, default, env)
        return {
            "limit": limit,
            "used": used if ok else None,
            "remaining": max(0, limit - used) if ok else 0,
        }

    total = usage("bg", _TOTAL, sum(counts.values()))
    tasks = {}
    for key, default in _TASKS.items():
        item = usage(key, default, counts.get(key, 0))
        item["remaining"] = min(total["remaining"], item["remaining"])
        tasks[key] = item
    return {"ok": ok, "day": day, "total": total, "tasks": tasks}


class BudgetExhausted(RuntimeError):
    """No request was made."""


async def _admit(task):
    # The desktop may switch roles while the worker waits for SQLite.
    # Preserve the old reservation, but don't start a now-stale request.
    role = measurement_role()
    return await asyncio.to_thread(reserve, task) and not role_mismatch(role)


async def post(client, task: str, url: str, *, route=None, measured=None, **kwargs):
    """Apply the frozen route to this attempt. Never mutate a retry's payload."""
    import httpx
    from .model_policy import effort_for
    body = kwargs.get("json") or {}
    model = body.get("model") or getattr(route, "model", "")
    effort = (route.reasoning(model) if route else
              effort_for(task, url.removesuffix("/chat/completions"), model))
    if effort and url.endswith("/chat/completions"):
        payload = {**body, "reasoning_effort": effort}
        # Thinking and visible output share the response cap. Keep the fast
        # minimal path unchanged and leave custom providers' payloads alone.
        floor = {"low": 1024, "medium": 2048, "high": 4096}.get(effort, 0)
        if floor and isinstance(payload.get("max_tokens"), int):
            payload["max_tokens"] = max(floor, payload["max_tokens"])
        kwargs["json"] = payload
    with bind_role(measurement_role()):
        if not await _admit(task):
            raise BudgetExhausted(task)
        meter = measured or Measurement(task)
    meter.attempt(model, effort)
    ok = False
    try:
        response = await client.post(url, **kwargs)
        ok = bool(response.is_success)
        if ok and isinstance(response, httpx.Response):
            try:
                result = response.json()
                if isinstance(result, dict):
                    meter.usage(result.get("usage") or result.get("usageMetadata"))
            except (ValueError, httpx.ResponseNotRead):
                pass
        return response
    finally:
        if measured is None:
            meter.finish(ok)


async def with_fallback(task, route, send):
    """At most one configured same-endpoint retry, before any useful output."""
    import httpx
    with bind_role(measurement_role()):
        meter = Measurement(task)
        try:
            try:
                answer = await send(route.model, meter)
            except (httpx.HTTPStatusError, httpx.TransportError, TimeoutError) as exc:
                if (not route.fallback or route.fallback == route.model
                        or (isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code < 500)):
                    raise
                answer = await send(route.fallback, meter)
            meter.finish(bool(answer))
            return answer
        finally:
            meter.finish(False)


def post_sync(task, route, body, timeout):
    """Background worker threads use the same budget and performance reporting."""
    import json
    from urllib.request import urlopen
    with bind_role(measurement_role()):
        req = route.request(body)
        if not reserve(task) or role_mismatch(measurement_role()):
            return ""
        measure = Measurement(task)
    measure.attempt(route.model, route.effort)
    try:
        if getattr(route, "local_model", False):
            import httpx
            with httpx.Client(trust_env=False, follow_redirects=False, timeout=timeout) as client:
                response = client.post(route.url, headers=route.headers, content=req.data)
                response.raise_for_status()
                result = response.json()
        else:
            with urlopen(req, timeout=timeout) as response:
                result = json.loads(response.read())
        measure.usage(result.get("usage"))
        text = result["choices"][0]["message"].get("content") or ""
        measure.finish(bool(text))
        return text
    finally:
        measure.finish(False)


_automatic = ContextVar("automatic_task", default=None)


@contextmanager
def automatic_turn(task):
    with bind_role(measurement_role()):
        token = _automatic.set(task)
        try:
            yield
        finally:
            _automatic.reset(token)


def automatic_task() -> str | None:
    return _automatic.get()


async def allow_stream() -> bool:
    task = _automatic.get()
    return not task or await _admit(task)
