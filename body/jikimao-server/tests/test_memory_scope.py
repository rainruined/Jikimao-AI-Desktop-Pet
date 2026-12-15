"""Offline regression tests with fabricated memories and temporary role directories."""
import asyncio
import datetime
import json
import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import AsyncMock, patch

from jikimao_server import chat_history_manager as chat
from jikimao_server import jikimao_memory as facts
from jikimao_server import jikimao_idle_peek as peek
from jikimao_server.memory_scope import (
    DEFAULT_ROLE, bind_role, current_role, facts_path, history_dir, memory_dir,
)


class ScopeTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.root = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.stack.enter_context(patch.dict(os.environ, {
            "JIKIMAO_MEMORY_DIR": str(self.root / "memory"),
            "JIKIMAO_HISTORY_DIR": str(self.root / "history"),
            "JIKIMAO_MEMORY_FILE": "",
        }))
        self.stack.enter_context(patch.object(peek, "_states", {}))

    def test_old_flat_markdown_and_archives(self):
        path = facts_path()
        path.parent.mkdir()
        path.write_text("# 旧版\n- [2025] 喜欢樱花\n- 平铺的第二条\n", encoding="utf-8")
        self.assertIn("喜欢樱花", facts.memory_block())
        self.assertEqual(facts.add_fact("喜欢樱花", "core"), (True, "core"))
        self.assertEqual(facts.add_fact("喜欢樱花"), (False, "core"))
        self.assertEqual(facts.archive_matching("樱花"), ["喜欢樱花"])
        self.assertNotIn("樱花", facts.memory_block("樱花"))
        self.assertIn("樱花", facts.load_sections()["archive"][0][1])
        self.assertIn("平铺", facts.memory_block())

    def test_windows_alias_cannot_access_another_roles_files(self):
        with bind_role("night_dock"):
            first = memory_dir()
            first.mkdir(parents=True)
            (first / "watch.sqlite3").write_bytes(b"first character only")
            history_dir().mkdir(parents=True)
        with bind_role("NIGHT_DOCK"):
            if first.with_name("NIGHT_DOCK").exists():
                with self.assertRaises(PermissionError):
                    memory_dir()
                with self.assertRaises(PermissionError):
                    history_dir()
            else:
                self.assertFalse((memory_dir() / "watch.sqlite3").exists())
                self.assertFalse(history_dir().exists())
        with bind_role("night_dock"):
            self.assertEqual((memory_dir() / "watch.sqlite3").read_bytes(), b"first character only")

    def test_old_profile_recall(self):
        facts.add_fact("三年前看过天文展")
        facts.add_fact("最近喜欢下棋")
        with patch.object(facts, "MAX_PROFILE_CHARS", 8):
            self.assertNotIn("天文展", facts.memory_block())
            self.assertIn("天文展", facts.memory_block("你还记得天文展吗"))
            self.assertNotIn("天文展", facts.memory_block("食物"))

    def test_no_history_or_overrides_cross_roles(self):
        os.environ["JIKIMAO_MEMORY_FILE"] = str(self.root / "legacy.md")
        facts.add_fact("格外喜欢麦茶")
        uid = chat.create_new_history(DEFAULT_ROLE)
        chat.store_message(DEFAULT_ROLE, uid, "human", "麦茶")
        with bind_role("other"):
            self.assertNotIn("麦茶", facts.memory_block("麦茶"))
            facts.add_fact("喜欢听音乐")
            self.assertEqual(facts_path().parent, memory_dir())
            self.assertEqual(chat.get_history("other", uid), [])
        self.assertNotIn("音乐", facts.memory_block())
        self.assertIn("麦茶", facts.memory_block())
        self.assertEqual(current_role(), DEFAULT_ROLE)
        for invalid in ("", "..", "../a", "a/b", "x\\y", "NUL", "x:", ".hidden"):
            with self.assertRaises(ValueError):
                with bind_role(invalid):
                    self.fail("accepted invalid role")

    async def test_mcp_arguments_cannot_switch_roles(self):
        from jikimao_server.mcpp.mcp_client import MCPClient

        async def remember(role):
            with bind_role(role):
                result = await MCPClient.call_tool(None, "jikimao", "remember",
                    {"fact": f"private-{role}", "role": "other", "tier": "core"})
                self.assertIn("记住", result["content_items"][0]["text"])
                return facts.load_facts()
        self.assertEqual(await asyncio.gather(remember("one"), remember("two")),
                         [["private-one"], ["private-two"]])
        self.assertEqual(facts.load_facts(), [])

    def test_concurrent_fact_and_history_writes(self):
        uid = chat.create_new_history(DEFAULT_ROLE)
        def update(i):
            facts.add_fact(f"事实 {i}")
            chat.store_message(DEFAULT_ROLE, uid, "human", f"对话 {i}")
        with ThreadPoolExecutor(max_workers=5) as pool:
            list(pool.map(update, range(12)))
        self.assertEqual(len(facts.load_facts()), 12)
        messages = chat.get_history(DEFAULT_ROLE, uid)
        self.assertEqual(len([m for m in messages if m["role"] == "human"]), 12)
        self.assertFalse(list(self.root.rglob(".jkm-*")))

    def test_unreadable_history_never_overwritten(self):
        uid = chat.create_new_history(DEFAULT_ROLE)
        path = history_dir() / (uid + ".json")
        path.write_text("[broken", encoding="utf-8")
        chat.store_message(DEFAULT_ROLE, uid, "human", "new text")
        self.assertEqual(path.read_text(encoding="utf-8"), "[broken")

    def test_daily_checkpoint_inclusive_and_private(self):
        today = datetime.date(2026, 3, 8)
        facts._save_state({"last_date": "2026-03-07"})
        for role in (DEFAULT_ROLE, "elsewhere"):
            with bind_role(role):
                path = history_dir() / "test.json"
                path.parent.mkdir(parents=True)
                records = [{"timestamp": f"2026-03-{day:02}T10:00:00",
                            "role":"human", "content":f"{role}-day-{day}"}
                           for day in (6, 7, 8)]
                records.append({"timestamp":"2026-03-07T11:00:00", "role":"human",
                                "content":"stranger quote", "name":"别人"})
                path.write_text(json.dumps(records), encoding="utf-8")
        with patch.object(facts, "_ask_brain", return_value="invalid"):
            self.assertEqual(facts.run_daily_summary(today), [])
            self.assertEqual(facts._load_state()["last_date"], "2026-03-07")
        def mock_summary(prompt):
            self.assertIn(DEFAULT_ROLE+"-day-7", prompt)
            for excluded in ("elsewhere-day", "day-6", "day-8", "stranger quote"):
                self.assertNotIn(excluded, prompt)
            facts.add_fact("模型回复前写入")
            return '{"add_recent":["昨夜星空"]}'
        with patch.object(facts, "_ask_brain", side_effect=mock_summary) as call:
            facts.run_daily_summary(today)
            facts.run_daily_summary(today)
            call.assert_called_once()
        self.assertCountEqual(facts.load_facts(), ["模型回复前写入", "昨夜星空"])
        self.assertEqual(facts._load_state()["last_date"], today.isoformat())

    async def test_closed_peek_ignores_late_reply_and_unsolicited_frames(self):
        st = peek.PeekState(client_uid="id", enabled=True, speak_cb=AsyncMock())
        peek._states["id"] = st
        async def answer(*args):
            peek.set_enabled("id", False)
            peek.set_enabled("id", True)
            return True, "do not repeat"
        with patch.object(peek, "_judge_peek_frame", side_effect=answer) as judge:
            await peek.handle_peek_frame("id", "data:image/jpeg;base64,mock")
            judge.assert_not_awaited()
            target = peek.Foreground(123, 99, "fixture.exe", "window")
            st.pending = peek.Pending(target, "token", peek.time.monotonic())
            with patch.object(peek, "inspect_foreground_window", return_value=target):
                await peek.handle_peek_frame("id", "data:image/jpeg;base64,mock", "token", "123")
            judge.assert_awaited_once()
            st.speak_cb.assert_not_awaited()

    async def test_peek_rejects_mismatched_expired_and_replayed_frames(self):
        st = peek.PeekState(client_uid="id", enabled=True, speak_cb=AsyncMock())
        peek._states["id"] = st
        target = peek.Foreground(123, 99, "fixture.exe", "window")
        image = "data:image/jpeg;base64,mock"
        async def submit(token="token", hwnd="123"):
            await peek.handle_peek_frame("id", image, token, hwnd)
        with patch.object(peek, "_judge_peek_frame", return_value=(True, "ok")) as judge:
            now = peek.time.monotonic()
            st.pending = peek.Pending(target, "token", now)
            await submit(token="wrong")
            await submit(hwnd="124")
            await peek.handle_peek_frame("id", image)
            st.pending = peek.Pending(target, "token", now - 30)
            await submit()
            for changed in (None, peek.Foreground(124, 99, "fixture.exe", "window"),
                            peek.Foreground(123, 100, "fixture.exe", "window"),
                            peek.Foreground(123, 99, "other.exe", "window"),
                            peek.Foreground(123, 99, "fixture.exe", "changed")):
                st.pending = peek.Pending(target, "token", now)
                with patch.object(peek, "inspect_foreground_window", return_value=changed):
                    await submit()
            judge.assert_not_awaited()
            st.pending = peek.Pending(target, "token", now)
            with patch.object(peek, "inspect_foreground_window", return_value=target):
                await submit()
                await submit()
            judge.assert_awaited_once()
            st.speak_cb.assert_awaited_once()

    async def test_peek_cancelled_while_waiting_for_budget(self):
        frame = peek.Foreground(100, 101, "fixture.exe", "window")
        st = peek.PeekState(client_uid="id", enabled=True, speak_cb=AsyncMock())
        st.pending = peek.Pending(frame, "one", peek.time.monotonic())
        peek._states["id"] = st
        sent = AsyncMock()

        async def judge(image, fg_info, before_send):
            peek.set_enabled("id", False)
            await before_send(None)
            await sent()
            return True, "test"

        with patch.object(peek, "inspect_foreground_window", return_value=frame), \
             patch.object(peek, "_judge_peek_frame", side_effect=judge) as mock:
            await peek.handle_peek_frame("id", "data:image/jpeg;base64,mock", "one", "100")
            mock.assert_awaited_once()
            sent.assert_not_awaited()
            st.speak_cb.assert_not_awaited()
