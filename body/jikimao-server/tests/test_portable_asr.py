"""Portable ASR smoke tests with fabricated files, import errors and in-memory messages."""
import builtins
from contextlib import contextmanager
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace as Obj
import unittest
from unittest.mock import AsyncMock, Mock, patch

from jikimao_server import routes, websocket_handler as ws
from jikimao_server.asr import utils
from jikimao_server.asr.availability import UnavailableASR
from jikimao_server.config_manager import ASRConfig
from jikimao_server.service_context import ASRFactory, ServiceContext


@contextmanager
def sherpa_module(*, failure=None):
    """Exercise the actual factory/import path without loading the native extension."""
    real_import = builtins.__import__
    sherpa = Mock()

    def mock_import(name, *args, **kwargs):
        if name == "sherpa_onnx":
            if failure:
                raise failure
            return sherpa
        return real_import(name, *args, **kwargs)

    with patch.dict(sys.modules), patch.object(builtins, "__import__", mock_import):
        sys.modules.pop("jikimao_server.asr.sherpa_onnx_asr", None)
        yield sherpa.OfflineRecognizer.from_sense_voice


def config(model="model.onnx", tokens="tokens.txt"):
    return ASRConfig.model_validate({
        "asr_model": "sherpa_onnx_asr",
        "sherpa_onnx_asr": {"model_type": "sense_voice", "sense_voice": model, "tokens": tokens},
    })


def context():
    ctx = ServiceContext()
    ctx.character_config = Obj(conf_uid="sample", conf_name="demo", asr_config=None)
    ctx.system_config = Obj(config_alts_dir="fake")
    ctx.live2d_model = Obj(model_info={"name": "fixture"})
    ctx.history_uid = "fake"
    return ctx


class PortableSpeakerPath(unittest.TestCase):
    def test_unicode_install_uses_relative_model_only_at_native_boundary(self):
        from jikimao_server import jikimao_voiceprint as voice
        base = Path.cwd() / "極其猫 安装 ねこ" / "body" / "jikimao-server"
        rel = Path("models") / "speaker" / "demo.onnx"
        fake = Mock()
        with (patch.object(Path, "cwd", return_value=base),
              patch.object(voice, "MODEL", base / rel),
              patch.object(voice, "_extractor", None),
              patch.dict(sys.modules, sherpa_onnx=fake)):
            voice._get_extractor()
            self.assertEqual(fake.SpeakerEmbeddingExtractorConfig.call_args.kwargs["model"], str(rel))
            self.assertEqual(voice.MODEL, base / rel)

    def test_outside_or_relative_speaker_paths_keep_their_meaning(self):
        from jikimao_server import jikimao_voiceprint as voice
        base = Path.cwd() / "极其猫"
        paths = [base.parent / "外部" / "speaker.onnx", Path("models") / "speaker.onnx"]
        with patch.object(Path, "cwd", return_value=base):
            for model in paths:
                self.assertEqual(voice._native_model_path(model), str(model))


class PortableASR(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        mode = patch.dict(os.environ, JIKIMAO_PORTABLE="1")
        mode.start()
        self.addCleanup(mode.stop)

    def test_real_native_import_errors_disable_only_the_portable_recognizer(self):
        for error in (ImportError("DLL load failed"), OSError("MSVCP140.dll"), ImportError("missing symbol")):
            with self.subTest(exc=type(error)), sherpa_module(failure=error):
                ctx = context()
                ctx.init_asr(config())
                self.assertIsInstance(ctx.asr_engine, UnavailableASR)
                self.assertEqual(ctx.asr_engine.reason, "runtime")
                with self.assertRaises(RuntimeError):
                    ctx.asr_engine.transcribe_np(None)
                with patch.object(ASRFactory, "get_asr_system") as other:
                    ctx.init_asr(Obj(asr_model="azure_asr"))
                    other.assert_not_called()
                with patch.dict(os.environ, JIKIMAO_PORTABLE="0"), self.assertRaises(type(error)):
                    context().init_asr(config())

    def test_normal_loader_and_unrelated_failures_are_unchanged(self):
        with tempfile.TemporaryDirectory() as temp:
            valid = [Path(temp) / name for name in ("model.onnx", "tokens.txt")]
            for path in valid:
                path.write_bytes(b"mock")
            cfg = config(*(str(path) for path in valid))
            for mode in ("0", "1"):
                with patch.dict(os.environ, JIKIMAO_PORTABLE=mode), sherpa_module() as create:
                    ctx = context()
                    ctx.init_asr(cfg)
                    ctx.init_asr(cfg)
                    create.assert_called_once()
                    self.assertIs(ctx.asr_engine.recognizer, create.return_value)
                    self.assertEqual(create.call_args.kwargs["tokens"], str(valid[1]))
            with patch.object(ASRFactory, "get_asr_system", side_effect=ValueError), self.assertRaises(ValueError):
                context().init_asr(cfg)
            with patch.object(ASRFactory, "get_asr_system", side_effect=ImportError), self.assertRaises(ImportError):
                context().init_asr(Obj(asr_model="other", other=Obj(model_dump=lambda: {})))

    def test_missing_model_or_tokens_never_download_or_enter_native_code(self):
        legacy = "./models/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17/missing.onnx"
        with (tempfile.TemporaryDirectory() as tmp, sherpa_module() as create,
              patch.object(utils, "download_and_extract") as download,
              patch.object(utils, "check_and_extract_local_file") as extract):
            valid = Path(tmp) / "mock"
            valid.write_bytes(b"fixture")
            empty = Path(tmp) / "empty"
            empty.touch()
            for model, tokens in ((legacy, str(valid)), (str(valid), str(empty)),
                                  (str(valid), str(valid.parent / "missing")), (str(empty), str(valid))):
                ctx = context()
                ctx.init_asr(config(model, tokens))
                self.assertEqual(ctx.asr_engine.reason, "models")
            create.assert_not_called()
            extract.assert_not_called()
            download.assert_not_called()

    async def test_disabled_socket_stays_connected_and_accepts_only_text_input(self):
        ctx = context()
        with sherpa_module(failure=ImportError("fixture-private-path/MSVCP140.dll")):
            ctx.init_asr(config())
        handler = ws.WebSocketHandler(ctx)
        conn = Obj(send_text=AsyncMock())
        with (patch.object(handler, "_init_service_context", new=AsyncMock(return_value=ctx)),
              patch.object(handler, "send_group_update", new=AsyncMock()),
              patch.object(handler, "_start_role_timers"),
              patch.object(ws.jikimao_tap, "schedule_warm_up"),
              patch.object(ws, "scan_config_alts_directory", return_value=[])):
            await handler.handle_new_connection(conn, "fixture")
            await handler._route_message(conn, "fixture", {"type": "fetch-configs"})
            await handler._route_message(conn, "fixture", {"type": "request-init-config"})
        events = [json.loads(call.args[0]) for call in conn.send_text.await_args_list]
        self.assertTrue(any(row["type"] == "set-model-and-conf" for row in events))
        self.assertNotIn("fixture-private-path", str(events))
        self.assertNotIn("start-mic", str(events))
        self.assertEqual([row for row in events if row["type"] == "jikimao-mic-status"], [
            {"type": "jikimao-mic-status", "decision": "unavailable", "reason": "runtime"},
        ])
        self.assertEqual([row.get("asr_unavailable") for row in events
                          if row["type"] in ("set-model-and-conf", "config-files")], ["runtime"] * 3)
        with (patch.object(ws, "handle_conversation_trigger", new=AsyncMock()) as dispatch,
              patch.object(ws.jikimao_watch_memory, "note_conversation_activity"),
              patch.object(ws.jikimao_idle_peek, "note_activity")):
            before = len(conn.send_text.await_args_list)
            for kind in ("mic-audio-data", "raw-audio-data", "mic-audio-end", "mic-barge-in"):
                await handler._route_message(conn, "fixture", {"type": kind, "audio": [0.5], "voiceEnrollment": "test"})
            self.assertEqual(len(handler.received_data_buffers["fixture"]), 0)
            self.assertEqual(len(conn.send_text.await_args_list), before)
            dispatch.assert_not_awaited()
            await handler._route_message(conn, "fixture", {"type": "text-input", "text": "几点了"})
            dispatch.assert_awaited_once()
            self.assertEqual(dispatch.await_args.kwargs["data"]["text"], "几点了")
        api = routes.init_webtool_routes(ctx)
        endpoint = next(r.endpoint for r in api.routes if r.path == "/asr")
        file = Obj(read=AsyncMock())
        self.assertEqual((await endpoint(file)).status_code, 503)
        file.read.assert_not_awaited()

    async def test_healthy_start_command_unchanged(self):
        ctx = context()
        ctx.asr_engine = Mock()
        handler = ws.WebSocketHandler(ctx)
        conn = Obj(send_text=AsyncMock())
        with patch.object(handler, "send_group_update", new=AsyncMock()):
            await handler._send_initial_messages(conn, "sample", ctx)
        messages = [json.loads(call.args[0]) for call in conn.send_text.await_args_list]
        self.assertEqual(messages[-1], {"type": "control", "text": "start-mic"})
        self.assertNotIn("asr_unavailable", str(messages))
