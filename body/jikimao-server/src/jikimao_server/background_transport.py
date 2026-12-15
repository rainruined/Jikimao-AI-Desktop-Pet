"""Per-loop HTTPX leases for background model requests.

Only completed requests can return a client to the idle cache. Each request
owns its lease exclusively, including its timeout and pre-send privacy hook.
Credentials are supplied on the request, never in client defaults.
"""

import asyncio
from contextlib import AsyncExitStack, asynccontextmanager
from weakref import WeakKeyDictionary

import httpx

from .local_endpoint import is_loopback

_MAX_IDLE = 4
# The watch interval is normally about 25 seconds. HTTPX's default expires
# before the next frame. A remote peer may still close the socket earlier.
_LIMITS = httpx.Limits(max_keepalive_connections=1, keepalive_expiry=75)


class _Pool:
    def __init__(self):
        self.idle = {}
        self.live = set()
        self.closed = False


_pools = WeakKeyDictionary()


@asynccontextmanager
async def background_client(url: str, *, timeout: float, event_hooks=None):
    endpoint = httpx.URL(url)
    origin = (endpoint.scheme, endpoint.host, endpoint.port)
    pool = _pools.setdefault(asyncio.get_running_loop(), _Pool())
    entry = pool.idle.pop(origin, None)
    if entry is None:
        # Constructing TLS contexts can block the foreground chat event loop.
        # Never let an environment proxy observe local requests or credentials.
        manager = await asyncio.to_thread(
            httpx.AsyncClient, timeout=timeout, limits=_LIMITS, follow_redirects=False,
            trust_env=not is_loopback(url),
        )
        stack = AsyncExitStack()
        client = await stack.enter_async_context(manager)
        if pool.closed:
            await stack.aclose()
            raise RuntimeError("Background model transport closed")
        pool.live.add(stack)
    else:
        client, stack = entry

    reusable = False
    try:
        client.timeout = timeout
        client.event_hooks = event_hooks or {}
        yield client
        reusable = True
    finally:
        # Also break references to a cancelled window's pre-send hook.
        client.event_hooks = {}
        client.cookies = {}
        client.headers = {}
        client.auth = None
        if not pool.closed:
            if reusable and origin not in pool.idle:
                pool.idle[origin] = (client, stack)
                if len(pool.idle) > _MAX_IDLE:
                    _, oldest = pool.idle.pop(next(iter(pool.idle)))
                    pool.live.remove(oldest)
                    await oldest.aclose()
            else:
                # Timeout, cancellation, failed hook or a simultaneous lease.
                pool.live.remove(stack)
                await stack.aclose()


async def close_background_clients():
    """Release this event loop's idle and in-flight clients at server shutdown."""
    pool = _pools.pop(asyncio.get_running_loop(), None)
    if pool:
        pool.closed = True
        pool.idle.clear()
        await asyncio.gather(*(stack.aclose() for stack in pool.live), return_exceptions=True)
        pool.live.clear()
