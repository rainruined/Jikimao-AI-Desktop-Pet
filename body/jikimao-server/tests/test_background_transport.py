"""Offline isolation tests. Run this file with --bench for a local HTTP/1.1 replay."""
import asyncio
import os
import statistics
import sys
import time
import unittest
from unittest.mock import AsyncMock, patch

import httpx

from jikimao_server import background_transport as pool


_URL = "https://model.invalid/chat/completions"


class BackgroundTransportTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        original = httpx.AsyncClient
        self.seen = []

        async def reply(request):
            self.seen.append(request)
            return httpx.Response(200, headers={"set-cookie": "id=private; Path=/"}, json={})

        def build(**kwargs):
            return original(transport=httpx.MockTransport(reply), **kwargs)

        replacement = patch.object(httpx, "AsyncClient", side_effect=build)
        replacement.start()
        self.addCleanup(replacement.stop)
        self.addAsyncCleanup(pool.close_background_clients)

    async def test_reuse_keeps_only_connections(self):
        guard = AsyncMock()
        async with pool.background_client(_URL, timeout=25, event_hooks={"request": [guard]}) as first:
            self.assertTrue(first.trust_env)
            self.assertFalse(first.follow_redirects)
            first.headers["x-goog-api-key"] = "dummy"
            await first.post(_URL, headers={"Authorization": "Bearer dummy"})
            self.assertIn("id", first.cookies)
        async with pool.background_client(_URL, timeout=18) as second:
            self.assertIs(first, second)
            await second.post(_URL)
        guard.assert_awaited_once()
        self.assertEqual([r.extensions["timeout"]["read"] for r in self.seen], [25, 18])
        for field in ("authorization", "cookie", "x-goog-api-key"):
            self.assertNotIn(field, self.seen[1].headers)

    async def test_overlapping_requests_do_not_replace_window_guard(self):
        guard = AsyncMock()
        async with pool.background_client(_URL, timeout=25, event_hooks={"request": [guard]}) as first:
            async with pool.background_client(_URL, timeout=22) as second:
                self.assertIsNot(first, second)
                await second.post(_URL)
                guard.assert_not_awaited()
            await first.post(_URL)
            guard.assert_awaited_once()
        self.assertEqual(sum(c.is_closed for c in (first, second)), 1)

    async def test_revoked_peek_does_not_send_or_poison_next_request(self):
        reject = AsyncMock(side_effect=RuntimeError("revoked"))
        with self.assertRaisesRegex(RuntimeError, "revoked"):
            async with pool.background_client(_URL, timeout=25, event_hooks={"request": [reject]}) as client:
                await client.post(_URL)
        self.assertTrue(client.is_closed)
        self.assertEqual(self.seen, [])
        async with pool.background_client(_URL, timeout=22) as fresh:
            await fresh.post(_URL)
        self.assertEqual(len(self.seen), 1)

    async def test_cancellation_and_timeout_discard_failed_leases(self):
        started = asyncio.Event()
        pending = []

        async def suspend():
            async with pool.background_client(_URL, timeout=22) as client:
                pending.append(client)
                started.set()
                await asyncio.Future()

        task = asyncio.create_task(suspend())
        await started.wait()
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertTrue(pending.pop().is_closed)
        with self.assertRaises(httpx.ReadTimeout):
            async with pool.background_client(_URL, timeout=22) as client:
                raise httpx.ReadTimeout("fixture")
        self.assertTrue(client.is_closed)

    async def test_distinct_origins_bounded_and_shutdown_idempotent(self):
        clients = []
        for port in range(8000, 8000 + pool._MAX_IDLE + 2):
            async with pool.background_client(f"http://127.0.0.1:{port}/v1", timeout=25) as client:
                clients.append(client)
        self.assertEqual(len(set(clients)), len(clients))
        self.assertEqual(sum(not c.is_closed for c in clients), pool._MAX_IDLE)
        async with pool.background_client(_URL, timeout=22) as active:
            await pool.close_background_clients()
            self.assertTrue(active.is_closed)
        self.assertTrue(all(c.is_closed for c in clients))
        await pool.close_background_clients()

    async def test_event_loops_on_separate_threads_do_not_share_connections(self):
        async def isolated():
            try:
                async with pool.background_client(_URL, timeout=25) as other:
                    return other
            finally:
                await pool.close_background_clients()

        async with pool.background_client(_URL, timeout=25) as first:
            pass
        other = await asyncio.to_thread(asyncio.run, isolated())
        self.assertIsNot(first, other)
        self.assertFalse(first.is_closed)
        self.assertTrue(other.is_closed)


async def benchmark(count=12):
    """No API, TLS or inference. Count accepts and measure sequential POST times."""
    accepts = 0
    received = 0
    pending = set()

    async def echo(reader, writer):
        nonlocal accepts, received
        pending.add(asyncio.current_task())
        accepts += 1
        try:
            while True:
                head = await reader.readuntil(b"\r\n\r\n")
                size = int(head.lower().split(b"content-length: ")[1].split(b"\r\n")[0])
                await reader.readexactly(size)
                received += 1
                writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\n{}")
                await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            writer.close()
            pending.discard(asyncio.current_task())

    async with await asyncio.start_server(echo, "127.0.0.1", 0) as listener:
        url = "http://127.0.0.1:%d/v1/chat/completions" % listener.sockets[0].getsockname()[1]
        for reuse in (False, True):
            times = []
            accepts = received = 0
            for _ in range(count):
                start = time.perf_counter()
                lease = pool.background_client(url, timeout=22) if reuse else httpx.AsyncClient(timeout=22)
                async with lease as client:
                    response = await client.post(url, json={"synthetic": True})
                    response.raise_for_status()
                times.append(1000 * (time.perf_counter() - start))
            await pool.close_background_clients()
            if pending:
                await asyncio.wait_for(asyncio.gather(*pending), timeout=3)
            print("pooled" if reuse else "fresh", "requests", received, "connections", accepts,
                  "first_ms", round(times[0], 2), "warm_median_ms", round(statistics.median(times[1:]), 2),
                  "total_ms", round(sum(times), 2))
            assert received == count and accepts == (1 if reuse else count)


if __name__ == "__main__":
    if sys.argv[1:] == ["--bench"]:
        with patch.dict(os.environ, {"NO_PROXY": "*"}):
            asyncio.run(benchmark())
    else:
        unittest.main()
