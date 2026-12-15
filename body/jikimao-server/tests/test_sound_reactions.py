"""Compatibility with old desktops. No sound devices, models or connections."""
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from jikimao_server.websocket_handler import WebSocketHandler


class RetiredSoundMessages(unittest.IsolatedAsyncioTestCase):
    async def test_old_clients_cannot_trigger_cues_or_submit_samples_as_speech(self):
        handler = WebSocketHandler(None)
        ws = SimpleNamespace(send_text=AsyncMock())
        handler.client_connections["a"] = ws
        handler.client_contexts["a"] = SimpleNamespace(
            character_config=SimpleNamespace(conf_uid="test"), asr_engine=object())
        handler.received_data_buffers["a"] = b"existing"
        self.assertNotIn("mic-sound-cue", handler._message_handlers)
        for name in ("mic-audio-data", "mic-audio-end", "mic-barge-in"):
            self.assertIn(name, handler._message_handlers)
        with patch("jikimao_server.websocket_handler.logger") as log:
            for kind in ("rhythm", "singing"):
                await handler._route_message(ws, "a", {
                    "type": "mic-sound-cue", "kind": kind, "id": 36,
                    "audio": [0.1] * 24576, "verify": True})
            self.assertNotIn("0.1", str(log.mock_calls))
        ws.send_text.assert_not_awaited()
        self.assertEqual(handler.received_data_buffers["a"], b"existing")
        self.assertFalse(handler.current_conversation_tasks)
        self.assertIsNone(handler.music_dance.task)
