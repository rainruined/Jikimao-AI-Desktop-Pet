"""Offline tests. All queues, audio and fallback lines live in a temporary directory."""

import asyncio
import json
import os
import tempfile
import unittest
import wave
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from legacy_identity_fixture import LEGACY_ADDRESS, LEGACY_TRANSLATION, use_preview_address
from jikimao_server import jikimao_tap as tap
from jikimao_server.memory_scope import bind_role
from jikimao_server.owner_identity import OwnerIdentity, save_identity


def replies(*lines):
    return json.dumps([{"ja": s, "zh": "喵", "expr": 4} for s in lines])


class FakeTTS:
    def __init__(self, folder, speaker=1):
        self.folder, self.speaker = folder, speaker
        self.calls = []
        self.offline = False

    async def async_generate_audio(self, text, file_name_no_ext):
        self.calls.append(text)
        await asyncio.sleep(0)
        if self.offline:
            return None
        out = self.folder / f"{file_name_no_ext}.wav"
        with wave.open(str(out), "wb") as audio:
            audio.setparams((1, 2, 16000, 0, "NONE", ""))
            audio.writeframes(b"\x00\x04\x00\xfc" * 800)
        return str(out)


class TapTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        use_preview_address(self)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        environment = patch.dict(os.environ, {
            "JIKIMAO_MEMORY_DIR": str(self.root / "memory"), "JIKIMAO_PORTABLE": "0",
        })
        environment.start()
        self.addCleanup(environment.stop)
        self.cache = self.root / "tap"
        self.cache.mkdir()
        self.brain = Mock(return_value=replies("あにゃ", "いにゃ", "うにゃ", "えにゃ"))
        settings = patch.multiple(
            tap,
            LEGACY_TRANSLATION=LEGACY_TRANSLATION,
            ACTION_PREFIXES=(f"（{LEGACY_ADDRESS}が", "（飼い主があなたの"),
            CACHE_DIR=self.cache,
            QUEUE_FILE=self.cache / "queue.json",
            LINES_FILE=self.root / "lines.txt",
            PRESET="economy",
            _ask_brain=self.brain,
            _state=None,
            _failures={},
            _last_pick={},
            _memo={},
            _background=set(),
            _lines_cache={"mtime": None, "lines": tap.DEFAULT_LINES},
        )
        settings.start()
        self.addCleanup(settings.stop)
        self.engine = FakeTTS(self.root)
        self.cc = SimpleNamespace(
            conf_uid="jikimao_001",
            character_name="cat",
            persona_prompt="test",
            avatar="",
        )
        self.ctx = SimpleNamespace(
            tts_engine=self.engine,
            character_config=self.cc,
            agent_engine=SimpleNamespace(_memory=[]),
        )

    def pop(self, cat="head1"):
        return tap.pop_queued(cat, self.engine, self.cc)

    async def fill(self, cat="head1"):
        await tap.refill(self.ctx, cat)

    async def test_mandarin_queue_checks_and_releases_the_spoken_line(self):
        self.engine.language = "zh"
        self.brain.return_value = json.dumps([{"ja":"にゃにゃ", "zh":"好耶", "expr":4}])
        await tap.refill(self.ctx, "head1")
        item = tap.pop_queued("head1", self.engine, self.cc)
        self.assertIsNotNone(item)
        self.assertEqual(item["wav"], tap._cache_path(self.engine,"好耶","gen-").name)
        tap._store().release(item)
        self.assertFalse((self.cache / item["wav"]).exists())

    async def test_economy_warmup_and_local_preset(self):
        tap.LINES_FILE.write_text(
            "[摸头]\nふにゃ|喵|4\nにゃにゃ|喵喵|3", encoding="utf-8"
        )
        await asyncio.gather(tap.warm_up(self.ctx, 0), tap.warm_up(self.ctx, 0))
        self.assertEqual(len(self.engine.calls), 4)
        self.assertNotIn("にゃにゃ", self.engine.calls)
        self.assertEqual(tap.pick_fallback("head1", "one", self.engine)[0], "ふにゃ")
        self.assertEqual(tap.pick_fallback("head1", "one", self.engine)[0], "にゃにゃ")
        self.brain.assert_not_called()
        tap.PRESET = "local"
        await self.fill()
        self.brain.assert_not_called()

    async def test_full_preset(self):
        tap.PRESET = "full"
        await tap.warm_up(self.ctx, 0)
        self.assertEqual(self.brain.call_count, 4)
        self.assertTrue(all(self.pop(cat) for cat in tap.CATS))

    async def test_batch_coalescing_low_water_and_restart(self):
        await asyncio.gather(*(self.fill() for _ in range(20)))
        self.brain.assert_called_once()
        self.assertEqual(len(self.engine.calls), 4)
        self.assertEqual(self.pop()["ja"], "あにゃ")
        tap._state = None
        self.assertEqual(self.pop()["ja"], "いにゃ")
        await self.fill()
        self.brain.assert_called_once()
        self.assertEqual(self.pop()["ja"], "うにゃ")
        self.brain.return_value = replies(
            "えにゃ！", "いにゃ…", "おにゃ", "おにゃ？", "かにゃ", "きにゃ"
        )
        await self.fill()
        self.assertEqual(self.brain.call_count, 2)
        self.assertEqual(
            [self.pop()["ja"] for _ in range(4)],
            ["えにゃ", "おにゃ", "かにゃ", "きにゃ"],
        )
        self.assertIsNone(self.pop())

    async def test_model_backoff_then_recovery(self):
        self.brain.side_effect = [TimeoutError(), "[]", replies("わにゃ")]
        with patch.object(tap, "time") as clock:
            for now, calls in [(0, 1), (29, 1), (30, 2), (89, 2), (90, 3)]:
                clock.monotonic.return_value = now
                await self.fill()
                self.assertEqual(self.brain.call_count, calls)
        self.assertEqual(self.pop()["ja"], "わにゃ")
        self.assertFalse(tap._failures)

    async def test_unreadable_queue_is_preserved(self):
        tap.QUEUE_FILE.write_bytes(b"broken")
        await self.fill()
        self.assertEqual(self.pop()["ja"], "あにゃ")
        self.assertEqual(tap.QUEUE_FILE.read_bytes(), b"broken")

    async def test_cached_wav_and_bilingual_display(self):
        await self.fill()
        send = AsyncMock()
        with (
            patch(
                "jikimao_server.utils.stream_audio.jikimao_desktop_audio.note_pet_audio"
            ),
            patch(
                "jikimao_server.utils.stream_audio.jikimao_voiceprint.note_pet_speech"
            ),
        ):
            await tap.react(self.ctx, send, "head", 1)
        await asyncio.gather(*tap._background)
        payload = json.loads(send.await_args_list[1].args[0])
        self.assertTrue(payload["audio"])
        self.assertEqual(payload["display_text"]["text"], "喵\nあにゃ")
        self.assertEqual(payload["actions"]["expressions"], [4])
        self.assertFalse(tap._cache_path(self.engine, "あにゃ", "gen-").exists())
        self.brain.assert_called_once()

    async def test_offline_text_and_message_sequence(self):
        self.engine.offline = True
        send = AsyncMock()
        await tap.react(self.ctx, send, "body", 3)
        await asyncio.gather(*tap._background)
        messages = [json.loads(call.args[0]) for call in send.await_args_list]
        self.assertEqual(
            [m["type"] for m in messages],
            [
                "control",
                "audio",
                "backend-synth-complete",
                "force-new-message",
                "control",
            ],
        )
        self.assertEqual(messages[0]["source"], "tap")
        self.assertIsNone(messages[1]["audio"])
        self.assertIn(
            tap.DEFAULT_LINES["bodyN"][0][0], messages[1]["display_text"]["text"]
        )
        self.assertEqual(len(self.ctx.agent_engine._memory), 2)
        self.brain.assert_not_called()
        self.assertIsNone(await tap.audio_for(self.engine, "ほかのせりふ"))
        self.assertEqual(len(self.engine.calls), 1)

    async def test_tts_cache_coalescing(self):
        paths = await asyncio.gather(
            *(tap.audio_for(self.engine, "にゃ") for _ in range(6))
        )
        self.assertEqual(len(set(paths)), 1)
        self.assertEqual(self.engine.calls, ["にゃ"])
        self.assertTrue(Path(paths[0]).is_file())

    async def test_voice_and_character_switch(self):
        await self.fill()
        self.engine.speaker = 2
        self.assertIsNone(self.pop())
        self.engine.speaker = 1
        self.cc.conf_uid = "second"
        self.assertIsNone(self.pop())
        self.cc.conf_uid = "jikimao_001"
        self.cc.persona_prompt = "changed"
        self.assertIsNone(self.pop())
        self.cc.persona_prompt = "test"
        self.assertEqual(self.pop()["ja"], "あにゃ")

    async def test_switch_while_model_is_running(self):
        def switch(prompt):
            self.cc.conf_uid = "other"
            return replies("おにゃ")

        self.brain.side_effect = switch
        await self.fill()
        self.assertIsNone(self.pop())
        self.assertFalse(self.engine.calls)

    async def test_portable_after_import_and_custom_role_do_not_reuse_original_queue(self):
        self.brain.return_value = replies(f"{LEGACY_ADDRESS}、すきにゃ")
        await self.fill()
        self.assertIn(LEGACY_ADDRESS, self.brain.call_args.args[0])
        self.assertIn(LEGACY_TRANSLATION, self.brain.call_args.args[0])
        self.brain.return_value = json.dumps([
            {"ja": LEGACY_ADDRESS + "にゃ"},
            {"ja": "だいすき", "zh": LEGACY_TRANSLATION},
            {"ja": "ほわほわ", "zh": "好暖和"},
        ])
        for mode, role in (("1", "jikimao_001"), ("0", "other")):
            with self.subTest(mode=mode, role=role), patch.dict(os.environ, JIKIMAO_PORTABLE=mode):
                self.cc.conf_uid = role
                self.assertIsNone(self.pop())
                await self.fill()
                prompt = self.brain.call_args.args[0]
                self.assertNotIn(LEGACY_ADDRESS, prompt)
                self.assertNotIn(LEGACY_TRANSLATION, prompt)
                self.assertIn("飼い主", prompt)
                self.assertEqual(self.pop()["ja"], "ほわほわ")
                self.assertIsNone(self.pop())
        self.cc.conf_uid = "jikimao_001"
        self.assertIn(LEGACY_ADDRESS, self.pop()["ja"])

    async def test_owner_edit_isolates_audio_and_never_interpolates_names_into_event_notes(self):
        await self.fill()
        save_identity(OwnerIdentity(address_as='花"{铃}'))
        self.assertIsNone(self.pop())
        self.brain.return_value = replies("だいすきにゃ")
        await self.fill()
        prompt = self.brain.call_args.args[0]
        self.assertNotIn(LEGACY_ADDRESS, prompt)
        self.assertIn(json.dumps('花"{铃}', ensure_ascii=False), prompt)
        self.assertEqual(prompt.count("花"), 1)
        tap.remember(self.ctx.agent_engine, "head1", "だいすきにゃ")
        note = self.ctx.agent_engine._memory[0]["content"]
        self.assertNotIn("花", note)
        self.assertNotIn(LEGACY_ADDRESS, note)
        self.assertTrue(note.startswith(tap.ACTION_PREFIXES))
        save_identity(OwnerIdentity(display_name="红豆"))
        self.assertIsNone(self.pop())
        self.assertIn("红豆", tap.build_prompt("body1", 1, "猫", "", []))
        save_identity(OwnerIdentity())
        self.assertEqual(self.pop()["ja"], "あにゃ")

    async def test_profile_change_while_refilling_discards_stale_name_before_synthesis(self):
        def rename(prompt):
            save_identity(OwnerIdentity(address_as="新名字"))
            return replies("ただいま")
        self.brain.side_effect = rename
        await self.fill()
        self.assertFalse(self.engine.calls)
        self.assertIsNone(self.pop())

    async def test_shared_fallback_file_filters_both_languages_before_warmup(self):
        tap.LINES_FILE.write_text(
            f"[摸头]\n{LEGACY_ADDRESS}にゃ|嘻嘻|4\nだいすき|{LEGACY_TRANSLATION}|4", encoding="utf-8")
        with bind_role("other"):
            self.cc.conf_uid = "other"
            await tap.warm_up(self.ctx, 0)
            self.assertIn(tap._TAP_LINES["ja"]["head1"][0], self.engine.calls)
            self.assertIn(tap.pick_fallback("head1")[0], tap._TAP_LINES["ja"]["head1"])
            self.assertNotIn(tap.DEFAULT_LINES["head1"][0][0], self.engine.calls)
            self.assertTrue(tap.parse_lines(replies("ご主人にゃ"), "head1"))
        self.assertNotIn(LEGACY_ADDRESS, str(self.engine.calls))
        self.assertNotIn("だいすき", self.engine.calls)
        self.assertIn(LEGACY_ADDRESS, tap.load_lines()["head1"][0][0])

    def test_watch_context_ignores_legacy_and_neutral_action_prefixes(self):
        from jikimao_server import websocket_handler as handler
        ws = SimpleNamespace(client_contexts={"fixture": self.ctx})
        lines = [{"role": "user", "content": line} for line in (
            f"（{LEGACY_ADDRESS}があなたの頭をなでた）", "（飼い主があなたの体をつんとつついた）",
            "这一集的魔法师是露露",
        )]
        with (patch.object(handler, "background_window", return_value=lines),
              patch.object(handler.jikimao_watch_memory, "current_work", return_value=("", None))):
            hint = handler.WebSocketHandler._get_watch_context_hint(ws, "fixture")
        self.assertEqual(hint, "主人: 这一集的魔法师是露露")

    async def test_legacy_migration_and_safe_release(self):
        path = tap._cache_path(self.engine, "にゃ", "gen-")
        path.write_bytes(b"shared")
        protected = [
            self.root / "outside.wav",
            self.cache / "unrelated.wav",
            tap._cache_path(self.engine, "にゃ"),
        ]
        for f in protected:
            f.write_bytes(b"preserve")
        valid = dict(sig=tap.voice_sig(self.engine), wav=path.name, ja="にゃ")
        bad = [
            dict(valid, wav=x)
            for x in [
                "../outside.wav",
                str(protected[0]),
                protected[1].name,
                protected[2].name,
            ]
        ]
        legacy = {
            "queues": {"head1": [*bad, valid, valid], "bodyN": [valid], "body1": None}
        }
        tap.QUEUE_FILE.write_text(json.dumps(legacy), encoding="utf-8")
        self.cc.conf_uid = "other"
        self.assertIsNone(self.pop())
        self.cc.conf_uid = "jikimao_001"
        with patch.dict(os.environ, JIKIMAO_PORTABLE="1"):
            self.assertIsNone(self.pop())
        first = self.pop()
        self.assertEqual(first["wav"], path.name)
        self.assertIsNone(self.pop())
        tap._store().release(first)
        self.assertTrue(path.is_file())
        tap._state = None
        tap._store().release(self.pop("bodyN"))
        self.assertFalse(path.exists())
        self.assertTrue(all(f.read_bytes() == b"preserve" for f in protected))

    async def test_failed_persistence_preserves_audio_and_previous_queue(self):
        await self.fill()
        before = tap.QUEUE_FILE.read_bytes()
        with patch(
            "jikimao_server.tap_queue.os.replace", side_effect=PermissionError()
        ):
            item = self.pop()
        self.assertFalse(item["saved"])
        self.assertEqual(before, tap.QUEUE_FILE.read_bytes())
        self.assertTrue((self.cache / item["wav"]).is_file())

    async def test_empty_wav_does_not_block_refill(self):
        await self.fill()
        for path in self.cache.glob("gen-*.wav"):
            path.write_bytes(b"")
        await self.fill()
        self.assertEqual(self.brain.call_count, 2)
        self.assertEqual(self.pop()["ja"], "あにゃ")

    def test_invalid_model_output(self):
        self.assertFalse(tap.parse_lines(None, "head1"))
        self.assertFalse(tap.parse_lines(replies("ご主人にゃ", "非假名"), "head1"))
        self.assertEqual(
            tap.parse_lines('[{"ja":"【日】ふにゃ","expr":99}]', "head1"),
            [("ふにゃ", "", 4)],
        )
