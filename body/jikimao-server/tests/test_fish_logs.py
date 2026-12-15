"""The optional legacy Fish client must never log keys or request data."""
import importlib.util
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from jikimao_server.tts import tts_interface


class FishLogsTest(unittest.TestCase):
    def test_sensitive_client_details_and_failures_are_not_logged(self):
        path = Path(tts_interface.__file__).with_name("fish_api_tts.py")
        spec = importlib.util.spec_from_file_location("jikimao_server.tts._test_fish", path)
        client = importlib.util.module_from_spec(spec)
        session = Mock()
        sdk = SimpleNamespace(Session=Mock(return_value=session), TTSRequest=Mock())
        logger = Mock()
        with patch.dict(sys.modules, {"fish_audio_sdk": sdk}):
            spec.loader.exec_module(client)
        key = "private-test-credential"
        text = "sensitive-test-dialogue"
        session.tts.side_effect = RuntimeError(f"{key} {text}")
        with tempfile.TemporaryDirectory() as work, patch.object(client, "logger", logger):
            engine = client.TTSEngine(key)
            with patch.object(engine, "generate_cache_file_name", return_value=str(Path(work) / "sample.wav")):
                self.assertIsNone(engine.generate_audio(text))
        self.assertIn("RuntimeError", str(logger.mock_calls))
        self.assertNotIn(key, str(logger.mock_calls))
        self.assertNotIn(text, str(logger.mock_calls))
