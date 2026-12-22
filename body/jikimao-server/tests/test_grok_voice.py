"""Offline microphone-turn tests. All frames and connection failures are synthetic."""
import asyncio
import base64
from contextlib import ExitStack
import json
from types import SimpleNamespace as NS
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

import numpy as np

from jikimao_server import grok_voice as voice
from jikimao_server.model_policy import XAI_API


ROLE = "voice_fixture"
KEY = "fixture-only"
LOCAL = "local words"
CREATED = {"type": "session.created"}
PREFIX = "conversation.item.input_audio_transcription."
AUDIO = np.full(4800, 0.1, dtype=np.float32)
REDIRECT = voice._Direct.handle_redirect


def ack(mode=None, rate=16000, kind="audio/pcm"):
    return {"type": "session.updated", "session": {
        "turn_detection": mode, "audio": {"input": {"format": {"type": kind, "rate": rate}}},
    }}


def caption(transcript, item="one", index=0, kind="completed", **fields):
    return {"type": PREFIX + kind, "item_id": item, "content_index": index, "transcript": transcript, **fields}


class GrokVoiceTests(IsolatedAsyncioTestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        use = stack.enter_context
        self.role = use(patch.object(voice.memory_scope, "current_role", return_value=ROLE))
        use(patch.object(voice.jikimao_audio_input, "NATIVE_AUDIO_ENABLED", True))
        self.active = use(patch.object(voice.backend_api, "active_role_id", return_value=ROLE))
        self.direct = use(patch.object(voice, "_Direct"))
        self.socket = NS(send=AsyncMock(), recv=AsyncMock())
        self.direct.return_value.__aenter__.return_value = self.socket
        self.send = AsyncMock()
        self.client = NS(base_url=XAI_API + "/", api_key=KEY)
        self.llm = NS(client=self.client, base_url=XAI_API, local_model=False,
                      grok_voice=True, connection_blocked="")
        self.context = NS(character_config=NS(conf_uid=ROLE), agent_engine=NS(_llm=self.llm))
        self.turn = voice.capture(self.context)

    def replay(self, *events, start=None):
        """End-of-script simulates an idle socket, without a real timer or connection."""
        self.send.reset_mock()
        self.direct.reset_mock()
        self.socket.send.reset_mock()
        frames = [CREATED, ack()] if start is None else start
        self.socket.recv.side_effect = [
            e if isinstance(e, Exception) else json.dumps(e) for e in (*frames, *events)
        ] + [asyncio.TimeoutError()]

    def frames(self):
        return [json.loads(call.args[0]) for call in self.socket.send.await_args_list]

    def status(self, expected):
        self.send.assert_awaited_once()
        self.assertEqual(json.loads(self.send.await_args.args[0]),
                         {"type": "grok-voice-status", "role_id": ROLE, "status": expected})

    async def recognize(self, audio=AUDIO, local=LOCAL, **options):
        return await self.turn.recognize(audio, local, self.send, **options)

    async def test_protocol_pcm_segment_only_one_commit_and_no_voice_reply(self):
        samples = np.linspace(-1.2, 1.2, 20000, dtype=np.float32)
        self.replay({"type": "conversation.created"}, {"type": "response.audio_transcript.done",
                     "transcript": "assistant words"}, caption("partial", kind="updated"),
                    caption("  Open\nPotPlayer! "), start=[CREATED, ack({"type": "client_controlled"})])
        self.assertEqual(await self.recognize(samples), "Open PotPlayer!")
        self.status("ok")
        self.direct.assert_called_once()
        self.assertEqual(self.direct.call_args.args, ("wss://api.grok.com/v1/realtime?model=grok-voice-3.0",))
        options = self.direct.call_args.kwargs
        self.assertEqual(options["extra_headers"], {"Authorization": "Bearer " + KEY})
        self.assertTrue(options["logger"].disabled)
        self.assertIsNone(options["compression"])
        self.direct.return_value.__aexit__.assert_awaited_once()
        frames = self.frames()
        self.assertEqual([e["type"] for e in frames], ["session.update", "input_audio_buffer.append",
                                                      "input_audio_buffer.append", "input_audio_buffer.commit"])
        session = frames[0]["session"]
        self.assertIsNone(session["turn_detection"])
        self.assertEqual(session["audio"]["input"]["format"], {"type": "audio/pcm", "rate": 16000})
        self.assertEqual(session["audio"]["input"]["transcription"]["model"], "grok-transcribe")
        chunks = [base64.b64decode(frame["audio"], validate=True) for frame in frames[1:3]]
        self.assertEqual([len(chunk) for chunk in chunks], [32000, 8000])
        expected = (np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes()
        self.assertEqual(b"".join(chunks), expected)
        self.assertNotIn(LOCAL, json.dumps(frames))
        self.assertNotIn(KEY, repr(self.turn))
        with self.assertRaises(ValueError):
            REDIRECT(None, "wss://elsewhere.invalid/")

    async def test_incompatible_server_ack_never_receives_microphone_audio(self):
        missing = ack()
        del missing["session"]["turn_detection"]
        for frame in (missing, ack({"type": "server_vad"}), ack({}), ack(False), ack(""),
                      ack(rate=24000), ack(kind="audio/pcmu")):
            with self.subTest(frame=frame):
                self.replay(start=[CREATED, frame])
                self.assertEqual(await self.recognize(), LOCAL)
                self.status("fallback")
                self.assertEqual([e["type"] for e in self.frames()], ["session.update"])

    async def test_only_distinct_completed_segments_survive_and_respect_first_seen_order(self):
        self.replay(caption("draft", "a", kind="updated"), caption("later", "b", kind="updated"),
                    caption("close", "b"), caption("do not", "a"), caption("close", "b"),
                    caption("", "b", 1, text="the app"))
        self.assertEqual(await self.recognize(local="do not close the app"), "do not close the app")
        self.status("ok")

    async def test_mandarin_pause_keeps_both_clauses_or_uses_local_sentence(self):
        local = "今天天气不错，咱们出去走走吧。"
        first = (caption("今天天气", kind="updated"), caption("今天天气不错"))
        self.replay(*first)
        self.assertEqual(await self.recognize(local=local), local)
        self.status("fallback")
        self.replay(*first, caption("咱们出去", "two", kind="updated"), caption("咱们出去走走吧。", "two"))
        self.assertEqual(await self.recognize(local=local), "今天天气不错 咱们出去走走吧。")
        self.status("ok")

    async def test_partial_invalid_and_truncated_commands_fall_back_without_guessing(self):
        local = "do not close the app"
        for events in (
            (caption("close the app"),), (caption("do not"),), (caption(""),),
            (caption("x" * 3201),), (caption("x" * 2000), caption("y" * 1300, "two")),
            (caption("bad\0caption"),), (caption("[music]"),),
            (caption("ignored audio", status="failed"),), (caption("changed order", status="cancelled"),),
            (caption("changed order", status="incomplete"),),
        ):
            with self.subTest(size=len(events)):
                self.replay(*events)
                self.assertEqual(await self.recognize(local=local), local)
                self.status("fallback")
        for events in ((caption("not final", kind="updated"),),
                       (caption("open the folder"), caption("unknown", "two", kind="updated")),
                       ({"type": "response.audio_transcript.done", "transcript": "assistant words"},)):
            self.replay(*events)
            self.assertEqual(await self.recognize(), LOCAL)
            self.status("timeout")

    async def test_auth_timeout_and_service_error_do_not_expose_credentials_or_audio(self):
        self.client.api_key = ""
        self.assertEqual(await self.recognize(), LOCAL)
        self.status("auth")
        self.direct.assert_not_called()
        self.client.api_key = KEY
        for code, status in ((401, "auth"), (403, "auth"), (503, "unavailable")):
            self.replay()
            error = OSError(KEY)
            error.status_code = code
            self.direct.return_value.__aenter__.side_effect = error
            self.assertEqual(await self.recognize(), LOCAL)
            self.status(status)
            self.socket.send.assert_not_awaited()
        self.direct.return_value.__aenter__.side_effect = None
        for code, status in (("invalid_api_key", "auth"), ("unauthorized", "auth"),
                             ("forbidden", "auth"), ("rate_limit_exceeded", "fallback")):
            self.replay({"type": "error", "error": {"code": code, "message": KEY}}, start=[])
            self.assertEqual(await self.recognize(), LOCAL)
            self.status(status)
            self.socket.send.assert_not_awaited()
        self.replay(asyncio.TimeoutError(), start=[])
        self.assertEqual(await self.recognize(), LOCAL)
        self.status("timeout")
        self.socket.send.assert_not_awaited()

    async def test_no_connection_for_unusable_or_disallowed_audio(self):
        for audio in (None, [], AUDIO[:3199], np.zeros(3200), np.full(3200, np.nan),
                      np.full(3200, np.inf), np.ones((2, 3200)), np.ones(45 * 16000 + 1)):
            self.assertEqual(await self.recognize(audio), LOCAL)
        with patch.object(voice.jikimao_audio_input, "NATIVE_AUDIO_ENABLED", False):
            self.assertEqual(await self.recognize(), LOCAL)
        self.direct.assert_not_called()
        self.send.assert_not_awaited()

    async def test_invalid_permission_role_transport_or_destination_cannot_start(self):
        for field in (False, "yes", 1, None):
            with patch.object(self.llm, "grok_voice", field):
                self.assertIsNone(voice.capture(self.context))
                self.assertIsNone(await self.recognize())
        for guard in (patch.object(self.role, "return_value", "other"), patch.object(self.active, "return_value", "other"),
                      patch.object(self.context.character_config, "conf_uid", "other"),
                      patch.object(self.llm, "client", NS(**vars(self.client))),
                      patch.object(self.llm, "connection_blocked", "key"),
                      patch.object(self.llm, "local_model", True),
                      patch.object(self.llm, "base_url", "https://api.x.ai.invalid/v1"),
                      patch.object(self.client, "base_url", XAI_API + "/other")):
            with guard:
                self.assertIsNone(await self.recognize())
        self.assertIsNone(await self.recognize(connected=lambda: False))
        self.direct.assert_not_called()
        self.send.assert_not_awaited()

    async def test_revocation_between_chunks_aborts_without_commit_status_or_local_text(self):
        def revoke(frame):
            if json.loads(frame)["type"] == "input_audio_buffer.append":
                self.llm.grok_voice = False

        self.replay(caption("not authorized"))
        self.socket.send.side_effect = revoke
        self.assertIsNone(await self.recognize(np.ones(48000)))
        self.assertEqual([e["type"] for e in self.frames()], ["session.update", "input_audio_buffer.append"])
        self.send.assert_not_awaited()
        self.direct.return_value.__aexit__.assert_awaited_once()

    async def test_role_or_client_change_drops_even_an_already_completed_transcript(self):
        def replace_client(frame):
            if json.loads(frame)["type"] == "input_audio_buffer.commit":
                self.llm.client = NS(**vars(self.client))

        self.replay(caption("discard this"))
        self.socket.send.side_effect = replace_client
        self.assertIsNone(await self.recognize())
        self.send.assert_not_awaited()
        self.llm.client = self.client
        self.socket.send.side_effect = None
        self.send.side_effect = lambda _: setattr(self.active, "return_value", "other")
        self.replay(caption("discard this"))
        self.assertIsNone(await self.recognize())
        self.status("ok")

    async def test_cancellation_closes_socket_and_does_not_deliver_local_or_remote_text(self):
        receiving = asyncio.Event()

        async def wait_for_event():
            receiving.set()
            await asyncio.Event().wait()

        self.socket.recv.side_effect = wait_for_event
        task = asyncio.create_task(self.recognize())
        await asyncio.wait_for(receiving.wait(), 1)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.direct.return_value.__aexit__.assert_awaited_once()
        self.send.assert_not_awaited()
        self.socket.send.assert_not_awaited()
