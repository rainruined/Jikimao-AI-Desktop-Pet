"""Offline registration tests. No input device, real embedding model or user files."""
import asyncio
from contextlib import ExitStack
import json
import os
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from fastapi import FastAPI
import httpx
import numpy as np

from jikimao_server import jikimao_voiceprint as voice, voice_enrollment as module
from jikimao_server.conversations.conversation_handler import handle_conversation_trigger
from jikimao_server.websocket_handler import WebSocketHandler


class RegistrationTests(IsolatedAsyncioTestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.model = self.root / "demo.onnx"
        self.model.touch()
        stack.enter_context(patch.multiple(
            voice, DIR=self.root, MODEL=self.model, PRINT=self.root / "demo.npy",
            META=self.root / "demo.json", FLAG=self.root / "flag",
            _print_cache={"mtime": None, "meta_mtime": None, "vec": None, "threshold": .45}))
        self.enroll = module.Enrollment()
        stack.enter_context(patch.object(module, "enrollment", self.enroll))
        self.embed = stack.enter_context(patch.object(voice, "embed", return_value=np.array([0., 1.])))
        self.sample = np.sin(np.arange(32000, dtype="float32")) * .15
        app = FastAPI()
        app.include_router(module.enrollment_routes())
        self.http = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test/voice/enrollment/")
        self.addAsyncCleanup(self.http.aclose)

    def existing(self):
        np.save(voice.PRINT, np.array([1., 0.], dtype="float32"))
        voice.META.write_text('{"threshold":0.44}', encoding="utf-8")
        return self.contents()

    def contents(self):
        return {p.name: p.read_bytes() for p in self.root.iterdir() if p.is_file()}

    async def start(self, replace=False):
        result = await self.http.post("start", json={"confirmed": True, "replace": replace})
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.headers["cache-control"], "no-store")
        return result.json()["token"]

    async def send(self, token, audio=None, uid="first"):
        buffers = {uid: self.sample if audio is None else audio}
        # No ASR, chat, watch, or group manager is supplied. Marked samples must be consumed first.
        await handle_conversation_trigger(
            "mic-audio-end", {"voiceEnrollment": token}, uid, None, None, {}, {}, None, buffers, {}, None)
        self.assertEqual(len(buffers[uid]), 0)

    async def ready(self, replace=True):
        token = await self.start(replace)
        for _ in range(voice.ENROLL_N):
            await self.send(token)
        self.assertEqual(self.enroll.current.phase, "ready")
        return token

    async def test_no_recording_without_exact_confirmation_and_model(self):
        for body, status in [({}, 422), ({"confirmed": False, "replace": False}, 400),
                             ({"confirmed": 1, "replace": False}, 422),
                             ({"confirmed": True, "replace": True}, 409)]:
            self.assertEqual((await self.http.post("start", json=body)).status_code, status)
        voice.FLAG.touch()
        self.assertEqual(voice.verify(self.sample).decision, "off")
        self.embed.assert_not_called()
        self.model.unlink()
        self.assertEqual((await self.http.post("start", json={"confirmed": True, "replace": False})).status_code, 503)
        self.assertIsNone(self.enroll.current)

    async def test_window_and_cancel_boundaries_never_store_unconfirmed_data(self):
        original = self.existing()
        token = await self.start(True)
        self.assertEqual((await self.http.post("start", json={"confirmed": True, "replace": True})).status_code, 409)
        await self.send(None)
        await self.send("wrong")
        await self.send(token, self.sample[:8000])
        await self.send(token, np.zeros_like(self.sample))
        await self.send(token, uid="second")
        self.embed.assert_not_called()
        await self.send(token)
        status = (await self.http.post("progress", json={"token": token})).json()
        self.assertEqual(status, {"phase": "recording", "count": 1, "hint": ""})
        self.assertEqual((await self.http.post("commit", json={"token": token, "confirmed": True})).status_code, 409)
        self.assertEqual((await self.http.post("cancel", json={"token": token})).status_code, 200)
        await self.send(token)
        self.assertIsNone(self.enroll.current)
        self.assertEqual(self.contents(), original)
        self.assertEqual(self.embed.call_count, 1)

    async def test_registration_only_replaces_at_confirmed_commit_and_cache_refreshes(self):
        original = self.existing()
        self.assertEqual(voice.verify(self.sample).decision, "stranger")
        token = await self.ready()
        self.assertEqual(self.contents(), original)
        self.assertEqual((await self.http.post("commit", json={"token": token, "confirmed": False})).status_code, 400)
        self.assertEqual(self.contents(), original)
        result = await self.http.post("commit", json={"token": token, "confirmed": True})
        self.assertEqual(result.json(), {"registered": True})
        self.assertEqual(voice.verify(self.sample).decision, "owner")
        self.assertFalse(list(self.root.glob("*.wav")))
        self.assertEqual(json.loads(voice.META.read_text())["samples_used"], 6)
        status = (await self.http.get("http://test/voice/enrollment")).json()
        self.assertEqual(set(status), {"registered", "available", "required", "minimum_seconds", "expires_seconds"})
        self.assertNotIn(str(self.root), str(status))
        self.assertEqual((await self.http.post("progress", json={"token": token})).status_code, 409)

    async def test_rollback_leaves_both_previous_files_exactly_intact(self):
        original = self.existing()
        token = await self.ready()
        real_replace = os.replace
        def fail_vector(source, target):
            if target == voice.PRINT:
                raise PermissionError("simulated failure")
            real_replace(source, target)
        with patch.object(module.os, "replace", side_effect=fail_vector):
            result = await self.http.post("commit", json={"token": token, "confirmed": True})
        self.assertEqual(result.status_code, 503)
        self.assertEqual(self.contents(), original)
        self.assertFalse(list(self.root.glob(".enroll-*")))

    async def test_first_registration_detects_concurrent_change(self):
        token = await self.ready(False)
        changed = self.existing()
        response = await self.http.post("commit", json={"token": token, "confirmed": True})
        self.assertEqual(response.status_code, 503)
        self.assertEqual(self.contents(), changed)

    async def test_cancel_during_embedding_cannot_revive_cancelled_samples(self):
        entered, release = threading.Event(), threading.Event()
        def hold(_):
            entered.set()
            release.wait(2)
            return np.ones(2)
        self.embed.side_effect = hold
        token = await self.start()
        pending = asyncio.create_task(self.send(token))
        self.assertTrue(await asyncio.to_thread(entered.wait, 1))
        await self.http.post("cancel", json={"token": token})
        new = await self.start()
        release.set()
        await pending
        self.assertNotEqual(new, token)
        self.assertEqual(self.enroll.current.progress()["count"], 0)
        self.enroll.clear(self.enroll.current)
        self.assertEqual(self.contents(), {"demo.onnx": b""})

    async def test_socket_closure_releases_only_bound_recording_and_late_samples_stay_private(self):
        handler = WebSocketHandler(None)
        ws = SimpleNamespace(send_text=AsyncMock())
        context = SimpleNamespace(asr_engine=SimpleNamespace(async_transcribe_np=AsyncMock()),
                                  character_config=SimpleNamespace(conf_uid="synthetic"), close=AsyncMock())
        packet = {"type": "mic-audio-data", "audio": self.sample.tolist()}

        async def record(uid, key):
            handler.client_contexts[uid] = context
            handler.received_data_buffers[uid] = np.array([], dtype=np.float32)
            await handler._route_message(ws, uid, packet)
            await handler._route_message(ws, uid, {"type": "mic-audio-end", "voiceEnrollment": key})
            self.assertEqual(len(handler.received_data_buffers[uid]), 0)

        token = await self.start()
        session = self.enroll.current
        await handler.handle_disconnect("unrelated")
        self.assertIs(self.enroll.current, session)  # Still unbound.
        await record("first", token)
        await record("other", token)
        await handler.handle_disconnect("other")
        self.assertEqual(session.client, "first")
        self.assertEqual(len(session.samples), 1)
        await handler._route_message(ws, "first", packet)  # Socket lost before the end marker.
        await handler.handle_disconnect("first")
        self.assertNotIn("first", handler.received_data_buffers)
        self.assertIsNone(self.enroll.current)
        self.assertTrue(session.expiry.cancelled())
        self.assertFalse(session.samples)

        new_token = await self.start()
        await record("reconnected", token)
        self.assertFalse(self.enroll.current.client)
        await record("reconnected", new_token)
        await handler.handle_disconnect("first")  # Delayed duplicate disconnect.
        self.assertEqual(self.enroll.current.client, "reconnected")
        self.assertEqual(self.embed.call_count, 2)
        self.assertFalse(handler.current_conversation_tasks)
        context.asr_engine.async_transcribe_np.assert_not_awaited()
        ws.send_text.assert_not_awaited()
        await handler.handle_disconnect("reconnected")
        self.assertEqual(self.contents(), {"demo.onnx": b""})

    async def test_disconnect_discards_ready_or_failed_candidate_without_touching_saved_print(self):
        original = self.existing()
        handler = WebSocketHandler(None)
        token = await self.ready()
        session = self.enroll.current
        await handler.handle_disconnect("first")
        self.assertFalse(session.samples)
        self.assertIsNone(session.candidate)
        stale = await self.http.post("commit", json={"token": token, "confirmed": True})
        self.assertEqual(stale.status_code, 409)
        self.embed.side_effect = list(np.eye(voice.ENROLL_N))
        token = await self.start(True)
        for _ in range(voice.ENROLL_N):
            await self.send(token)
        self.assertEqual(self.enroll.current.phase, "failed")
        await handler._cleanup_failed_connection("first")
        self.assertIsNone(self.enroll.current)
        self.assertEqual(self.contents(), original)

    async def test_disconnect_during_embedding_cannot_attach_to_reconnected_window(self):
        entered, release = threading.Event(), threading.Event()

        def hold(_):
            entered.set()
            release.wait(3)
            return np.ones(2)

        self.embed.side_effect = hold
        token = await self.start()
        pending = asyncio.create_task(self.send(token))
        try:
            self.assertTrue(await asyncio.to_thread(entered.wait, 2))
            await WebSocketHandler(None).handle_disconnect("first")
            new_token = await self.start()
        finally:
            release.set()
            await pending
        self.assertEqual(self.enroll.require(new_token).progress()["count"], 0)
        self.assertFalse(self.enroll.current.client)
        self.assertEqual(self.contents(), {"demo.onnx": b""})
        await self.http.post("cancel", json={"token": new_token})

    async def test_confirmed_write_outlives_socket_and_http_cancellation(self):
        token = await self.ready(False)
        entered, release = threading.Event(), threading.Event()
        publish = module._publish

        def hold(*args):
            entered.set()
            release.wait(5)
            publish(*args)

        body = {"token": token, "confirmed": True}
        with patch.object(module, "_publish", side_effect=hold) as write:
            request = asyncio.create_task(self.http.post("commit", json=body))
            try:
                self.assertTrue(await asyncio.to_thread(entered.wait, 2))
                await WebSocketHandler(None).handle_disconnect("first")
                session = self.enroll.require(token)
                self.assertEqual(session.phase, "saving")
                self.assertEqual((await self.http.post("cancel", json={"token": token})).status_code, 409)
                self.assertEqual((await self.http.post("commit", json=body)).status_code, 409)
                request.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await request
                retry = await self.http.post("start", json={"confirmed": True, "replace": False})
                self.assertEqual(retry.status_code, 409)
                self.assertIs(self.enroll.current, session)
                writer = session.writer
            finally:
                release.set()
            self.assertTrue(await asyncio.wait_for(writer, 2))
            write.assert_called_once()
        self.assertIsNone(self.enroll.current)
        self.assertFalse(session.samples)
        self.assertIsNone(session.candidate)
        self.assertEqual(set(self.contents()), {"demo.onnx", "demo.json", "demo.npy"})

    async def test_inconsistent_samples_and_expiry_leave_old_voice_untouched(self):
        original = self.existing()
        self.embed.side_effect = list(np.eye(6))
        token = await self.start(True)
        for _ in range(6):
            await self.send(token)
        self.assertEqual(self.enroll.current.phase, "failed")
        self.enroll.clear(self.enroll.current)
        with patch.object(module, "LIFETIME", .01):
            token = await self.start(True)
            await asyncio.sleep(.04)
        await self.send(token)
        self.assertIsNone(self.enroll.current)
        self.assertEqual(self.contents(), original)

    async def test_threshold_changed_during_rerecord_cannot_be_overwritten(self):
        self.existing()
        token = await self.ready()
        voice.META.write_text('{"threshold": 0.550}', encoding="utf-8")
        current = self.contents()
        response = await self.http.post("commit", json={"token": token, "confirmed": True})
        self.assertEqual(response.status_code, 503)
        self.assertEqual(self.contents(), current)

    async def test_first_enrollment_saves_only_metadata_and_vector(self):
        token = await self.ready(False)
        self.assertEqual(self.contents(), {"demo.onnx": b""})
        result = await self.http.post("commit", json={"token": token, "confirmed": True})
        self.assertEqual(result.status_code, 200)
        self.assertEqual(set(self.contents()), {"demo.onnx", "demo.json", "demo.npy"})
        self.assertEqual(voice.verify(self.sample, strict=True).decision, "owner")

    def test_no_consensus_between_two_distinct_voices_is_rejected(self):
        with self.assertRaises(ValueError):
            module._candidate([np.array([0., 1.]), np.array([1., 0.])] * 3)
        _, threshold, kept = module._candidate([np.array([0., 1.])] * 5 + [np.array([1., 0.])])
        self.assertEqual(kept, 5)
        self.assertTrue(voice.THRESHOLD_RANGE[0] <= threshold <= voice.THRESHOLD_RANGE[1])
