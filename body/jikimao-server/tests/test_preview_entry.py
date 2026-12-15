"""Offline contracts for explicit opt-in to a local, official Google configuration."""
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

_PATH = Path(__file__).resolve().parents[3] / "tools/preview_server.py"
_SPEC = importlib.util.spec_from_file_location("preview_under_test", _PATH)
entry = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(entry)


class LocalPreview(unittest.TestCase):
    def setUp(self):
        space = tempfile.TemporaryDirectory()
        self.addCleanup(space.cleanup)
        root = Path(space.name)
        self.conf = root / "body/jikimao-server/conf.yaml"
        self.source = root / "brain/config.official.yaml"
        self.source.parent.mkdir()
        self.fake = "AIza" + "X" * 32
        self.group = {"keys": [{"api-key": self.fake}],
                      "base-url": "https://generativelanguage.googleapis.com/v1beta"}
        self.opts = {"JIKIMAO_PROVIDER": "gemini", "JIKIMAO_DEV_PREVIEW": "1",
                     "JIKIMAO_USE_INSTALLED_GEMINI": "1", "GEMINI_API_KEY": "ignored-environment-value"}

    def save(self, *groups):
        data = json.dumps({"api-keys": {"gemini": list(groups)}})
        self.source.write_text(data, encoding="utf-8-sig")
        return self.source.read_bytes()

    def test_local_opt_in_reads_one_enabled_key_without_modifying_file_or_environment(self):
        raw = self.save({**self.group, "disabled": True}, {**self.group, "keys": [
            "invalid", {"api-key": "AQ." + "y" * 40, "disabled": True}, {"api-key": "short"},
            {"api-key": self.fake}]})
        with patch.dict(os.environ, self.opts, clear=True):
            self.assertEqual(entry.direct_key(self.conf), self.fake)
            self.assertEqual(os.environ["GEMINI_API_KEY"], self.opts["GEMINI_API_KEY"])
        self.assertEqual(raw, self.source.read_bytes())
        self.assertFalse(self.conf.exists())

    def test_normal_preview_and_proxy_never_open_the_installed_key_file(self):
        for override in [{"JIKIMAO_PROVIDER": "original"}, {"JIKIMAO_DEV_PREVIEW": "0"},
                         {"JIKIMAO_USE_INSTALLED_GEMINI": ""}, {"JIKIMAO_PROXY": "http://127.0.0.1:8317"}]:
            with self.subTest(override=override), patch.dict(os.environ, self.opts | override, clear=True), \
                    patch.object(entry, "installed_gemini_key", side_effect=AssertionError()):
                self.assertEqual(entry.direct_key(self.conf), self.opts["GEMINI_API_KEY"])

    def test_disabled_and_non_google_endpoints_do_not_supply_a_key(self):
        bad_origins = ("https://generativelanguage.googleapis.com.invalid/",
                       "https://generativelanguage.googleapis.com@invalid.example/",
                       "https://example.org/", "http://generativelanguage.googleapis.com/",
                       "https://generativelanguage.googleapis.com/?service=other", "https://[invalid", None)
        self.save({**self.group, "disabled": True}, *({**self.group, "base-url": url} for url in bad_origins))
        with patch.dict(os.environ, self.opts, clear=True):
            self.assertEqual(entry.direct_key(self.conf), "")

    def test_missing_and_invalid_files_do_not_fall_through_to_other_credentials(self):
        with patch.dict(os.environ, self.opts, clear=True):
            self.assertEqual(entry.direct_key(self.conf), "")
            for sample in (b"{bad yaml", b"\x80\x80\x80", b"[]", b"api-keys: {}"):
                self.source.write_bytes(sample)
                self.assertEqual(entry.direct_key(self.conf), "")
