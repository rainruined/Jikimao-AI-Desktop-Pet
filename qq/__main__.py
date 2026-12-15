"""Run a single opt-in OneBot client. Processing and WebSocket reads never block one another."""
import asyncio
import inspect
import json
import uuid

from filelock import FileLock, Timeout
import websockets

from .settings import ROOT, configure, settings

STOP = ROOT / ".runtime/qq.stop"
LOCK = ROOT / ".runtime/qq.lock"


async def identity(ws, cfg):
    echo = uuid.uuid4().hex
    await ws.send(json.dumps({"action": "get_login_info", "params": {}, "echo": echo}))
    while True:
        msg = json.loads(await ws.recv())
        if msg.get("echo") == echo:
            bot_id = int((msg.get("data") or {}).get("user_id") or 0)
            if (not bot_id or bot_id == cfg.owner_qq or
                    (cfg.bot_qq and bot_id != cfg.bot_qq) or msg.get("retcode") != 0):
                raise PermissionError("QQ 小号校验失败，已停止。")
            return bot_id


async def connection(ws, bot, cfg):
    bot.self_id = await asyncio.wait_for(identity(ws, cfg), 10)
    print("已连上本机 OneBot，已核对登录账号。", flush=True)
    tasks = set()
    try:
        async for raw in ws:
            event = json.loads(raw)
            if not isinstance(event, dict):
                continue
            if "echo" in event:
                await bot.dispatch_event(ws, event)
            elif (len(tasks) < 16 and event.get("self_id") == bot.self_id
                  and event.get("user_id") != bot.self_id):
                task = asyncio.create_task(bot.dispatch_event(ws, event))
                tasks.add(task)
                task.add_done_callback(tasks.discard)
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


async def run(cfg, key):
    from .bridge import JikimaoQQBot
    from .brain import Brain
    from jikimao_server.memory_scope import bind_role, DEFAULT_ROLE

    opts = {"open_timeout": 6, "close_timeout": 2, "max_size": 4 * 1024 * 1024}
    sig = inspect.signature(websockets.connect).parameters
    if "proxy" in sig:
        opts["proxy"] = None
    if cfg.onebot_token:
        name = "additional_headers" if "additional_headers" in sig else "extra_headers"
        opts[name] = {"Authorization": "Bearer " + cfg.onebot_token}

    async def listen():
        with bind_role(DEFAULT_ROLE):
            brain = Brain(key)
            try:
                while True:
                    try:
                        async with websockets.connect(cfg.onebot_ws_url, **opts) as ws:
                            await connection(ws, JikimaoQQBot(brain, cfg.model_dump()), cfg)
                    except PermissionError:
                        raise
                    except (ValueError, OSError, websockets.WebSocketException, asyncio.TimeoutError):
                        print("本机 OneBot 未连接，5 秒后重试。", flush=True)
                    await asyncio.sleep(5)
            finally:
                await brain.client.close()

    task = asyncio.create_task(listen())
    try:
        while not STOP.exists() and not task.done():
            await asyncio.sleep(.5)
        if task.done():
            await task
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


def main(action):
    if action == "setup":
        return configure()
    if action == "stop":
        STOP.touch()
        print("已请求当前开发版 QQ 分身退出。")
        return
    if action not in {"start", "check"}:
        raise ValueError("未知操作。")
    from .brain import credentials
    from .bridge import JikimaoQQBot  # noqa: F401
    cfg, key = settings(), credentials()
    if not cfg.owner_qq or cfg.owner_qq == cfg.bot_qq or not key:
        raise ValueError("请先检查本机账号和官方 API 配置。")
    if action == "check":
        print("QQ 模块、账号与接口配置通过离线检查。没有登录或发送消息。")
        return
    with FileLock(str(LOCK), timeout=0):
        STOP.unlink(missing_ok=True)
        asyncio.run(run(cfg, key))


if __name__ == "__main__":
    import sys
    try:
        main(sys.argv[1] if len(sys.argv) > 1 else "check")
    except KeyboardInterrupt:
        pass
    except Timeout:
        sys.exit("开发版 QQ 分身已在运行。")
    except PermissionError:
        sys.exit("小号身份或本机权限校验失败，已停止。")
    except (OSError, ValueError, KeyError, TypeError):
        sys.exit("请用 qq-pet.cmd setup 检查主人、小号、群白名单、OneBot 和 Gemini 配置。")
