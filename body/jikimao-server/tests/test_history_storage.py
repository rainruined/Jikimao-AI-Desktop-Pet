"""Synthetic history fixtures. Never read a person's chats or connect to a network."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from datetime import date
import json
import os
from pathlib import Path
import random
import sqlite3
import tempfile
from threading import Event
import unittest
from unittest.mock import patch

from jikimao_server import chat_history_manager as chat
from jikimao_server.memory_scope import history_dir


def entry(text, role="human", stamp="2026-04-20T10:00:00", **attrs):
    return {"role": role, "content": text, "timestamp": stamp, **attrs}


class HistoryTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        tmp = stack.enter_context(tempfile.TemporaryDirectory())
        stack.enter_context(patch.dict(os.environ, {"JIKIMAO_HISTORY_DIR": str(Path(tmp) / "聊天 #1")}))
        self.role = "blue"
        self.directory = history_dir(self.role)
        self.db_path = self.directory / "history.sqlite3"

    def legacy(self, uid, records, role="blue"):
        path = history_dir(role) / (uid + ".json")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(records, indent=2, ensure_ascii=False), encoding="utf-8-sig")
        return path

    def test_new_session_inserts_metadata_edit_export_and_list(self):
        uid = chat.create_new_history(self.role)
        self.assertTrue(self.db_path.is_file())
        self.assertFalse(list(self.directory.glob("*.json")))
        self.assertEqual(chat.get_history_list(self.role), [])
        self.assertTrue(chat.update_metadate(self.role, uid, {"resume_id": "a", "role": "ai"}))
        meta = chat.get_metadata(self.role, uid)
        self.assertEqual((meta["role"], meta["resume_id"]), ("metadata", "a"))
        chat.store_message(self.role, uid, "human", "要一起看吗？", name="小月", avatar="test.png")
        chat.store_message(self.role, uid, "ai", "好呀")
        chat.store_message(self.role, uid, "system", "[Interrupted by user]")
        self.assertFalse(chat.modify_latest_message(self.role, uid, "human", "他人的话"))
        self.assertTrue(chat.modify_latest_message(self.role, uid, "system", "[已打断]"))
        rows = chat.get_history(self.role, uid)
        self.assertEqual(rows[0]["avatar"], "test.png")
        self.assertEqual(rows[0]["name"], "小月")
        self.assertEqual(rows[2]["content"], "[已打断]")
        self.assertEqual(json.loads(chat.export_history_json(self.role, uid)), [meta, *rows])
        self.assertEqual(chat.get_history_list(self.role), [{
            "uid": uid, "timestamp": rows[-1]["timestamp"], "latest_message": rows[-1],
        }])
        self.assertEqual(chat.get_history("red", uid), [])
        self.assertEqual(chat.get_metadata("red", uid), {})
        self.assertFalse(history_dir("red").exists())

    def test_legacy_snapshot_is_read_only_and_first_write_does_not_duplicate(self):
        uid = "旧会话 A"
        meta = {"role": "metadata", "timestamp": "2026-01-26", "custom": [2]}
        records = [entry("同好会", name="主人", x={"n": 1}), entry("回应", role="ai", avatar=None)]
        path = self.legacy(uid, [meta, *records])
        empty = self.legacy("empty", [meta])
        raw = path.read_bytes()
        self.assertEqual(chat.get_history(self.role, uid), records)
        self.assertEqual(chat.get_metadata(self.role, uid), meta)
        self.assertEqual(chat.get_history_list(self.role)[0]["latest_message"], records[-1])
        self.assertTrue(empty.is_file())
        self.assertFalse(self.db_path.exists())
        chat.store_message(self.role, uid, "human", "新内容")
        self.assertEqual(chat.get_history(self.role, uid)[:2], records)
        self.assertEqual(json.loads(chat.export_history_json(self.role, uid))[:3], [meta, *records])
        self.assertEqual([r["uid"] for r in chat.get_history_list(self.role)], [uid])
        self.assertTrue(chat.update_metadate(self.role, uid, {"resume_id": 5}))
        self.assertEqual(chat.get_metadata(self.role, uid)["custom"], [2])
        self.assertEqual(path.read_bytes(), raw)
        self.assertTrue(empty.is_file())

    def test_search_and_recent_boundaries_identical_before_and_after_import(self):
        uid = "mixed"
        rows = [
            entry("朋友在东京"), entry("ＫＯＨＡＫＵ 在京都", "ai"), entry("岛上的小屋"),
            entry("今天东京下雪"), entry("忽略东京", "system"), entry("\t \n"),
            entry("再去东京"), entry("晚安", "ai"),
        ]
        self.legacy(uid, rows)
        for _ in range(2):
            with self.subTest(in_db=self.db_path.exists()):
                self.assertEqual(chat.get_recent_history(self.role, uid, 3), [rows[3], *rows[-2:]])
                self.assertEqual(chat.get_recent_history(self.role, uid, 0), [*rows[:4], *rows[-2:]])
                self.assertEqual(chat.get_matching_history(self.role, uid, ["东京", "Kohaku"], before_recent=2),
                                 [rows[3], rows[1], rows[0]])
                self.assertEqual(chat.get_matching_history(self.role, uid, "东京", before_recent=0, limit=2),
                                 [rows[-2], rows[3]])
                self.assertEqual(chat.get_matching_history(self.role, uid, ["东京"]), [])
                self.assertEqual(chat.get_matching_history(self.role, uid, ["京", "", None], before_recent=0), [])
                self.assertEqual(chat.get_matching_history(self.role, uid, ["%%", "_%"], before_recent=0), [])
                self.assertEqual(chat.get_matching_history(self.role, uid, ["小屋"], before_recent=4), [])
                self.assertEqual(chat.get_matching_history("other", uid, ["东京"], before_recent=0), [])
                self.assertTrue(chat.update_metadate(self.role, uid, {"title": "snapshot"}))

    def test_daily_range_interleaves_sql_and_old_files_without_leak(self):
        a = entry("前夜", stamp="2026-03-05T23:59:59")
        b = entry("昨天", stamp="2026-03-06T00:00:00")
        c = entry("未导入", "ai", stamp="2026-03-06T03:00:00")
        d = entry("晚安", "ai", stamp="2026-03-06T22:00:00")
        e = entry("今天", stamp="2026-03-07T00:00:00")
        self.legacy("older", [a, b, d, entry("失真", stamp="2026-03-06T1?"), e])
        self.legacy("prev", [c])
        self.legacy("older", [entry("另一个人的话", stamp=b["timestamp"])], "fish")
        since, until = date(2026, 3, 6), date(2026, 3, 7)
        self.assertEqual(chat.get_history_between(self.role, since, until), [b, c, d])
        self.assertTrue(chat.update_metadate(self.role, "older", {"title": "old"}))
        self.assertEqual(chat.get_history_between(self.role, since, until), [b, c, d])
        self.assertEqual(chat.get_history_between(self.role, since, since), [])
        self.assertEqual(chat.get_history_between(self.role, date(2026, 3, 7), date(2026, 3, 8)), [e])
        self.assertTrue(chat.delete_history(self.role, "older"))
        self.assertEqual(chat.get_history_between(self.role, since, until), [c])
        self.assertTrue(chat.delete_history(self.role, "prev"))
        self.assertEqual(chat.get_history_between(self.role, since, until), [])

    def test_legacy_delete_rename_and_stale_writes_cannot_revive(self):
        src = self.legacy("source", [entry("一天")])
        target = self.legacy("target", [entry("别人的记录")])
        raw = src.read_bytes(), target.read_bytes()
        self.assertFalse(chat.rename_history_file(self.role, "source", "target"))
        self.assertTrue(chat.rename_history_file(self.role, "source", "猫猫"))
        self.assertEqual(chat.get_history(self.role, "source"), [])
        self.assertEqual(chat.get_history(self.role, "猫猫"), [entry("一天")])
        self.assertTrue(chat.delete_history(self.role, "猫猫"))
        self.assertFalse(chat.delete_history(self.role, "猫猫"))
        for name in ("source", "猫猫"):
            chat.store_message(self.role, name, "ai", "迟到的话")
            self.assertEqual(chat.get_history(self.role, name), [])
        self.assertEqual([i["uid"] for i in chat.get_history_list(self.role)], ["target"])
        self.assertEqual((src.read_bytes(), target.read_bytes()), raw)

    def test_delayed_asr_identifies_one_of_two_same_utterances_and_bounds(self):
        uid = chat.create_new_history(self.role)
        first = chat.store_message(self.role, uid, "human", "依依")
        for _ in range(9):
            chat.store_message(self.role, uid, "ai", "等待")
        second = chat.store_message(self.role, uid, "human", "依依")
        self.assertNotEqual(first, second)
        self.assertFalse(chat.replace_recent_message(self.role, uid, "human", "依依", "一一", message_id=999))
        self.assertFalse(chat.replace_recent_message(self.role, uid, "ai", "依依", "一一", message_id=first))
        self.assertFalse(chat.replace_recent_message(self.role, uid, "human", "依依", "一一", message_id=True))
        self.assertTrue(chat.replace_recent_message(self.role, uid, "human", "依依", "一一", message_id=first))
        self.assertEqual(chat.get_history(self.role, uid)[0]["content"], "一一")
        self.assertEqual(chat.get_history(self.role, uid)[-1]["content"], "依依")
        self.assertFalse(chat.replace_recent_message(self.role, uid, "human", "依依", "错误", message_id=first))
        self.assertEqual(len(chat.get_matching_history(self.role, uid, "一一", before_recent=0)), 1)
        self.assertTrue(chat.pop_recent_message(self.role, uid, "human", "依依", message_id=second))
        third = chat.store_message(self.role, uid, "human", "依依")
        self.assertGreater(third, second)
        self.assertFalse(chat.pop_recent_message(self.role, uid, "human", "依依", message_id=second))
        self.assertFalse(chat.pop_recent_message(self.role, uid, "human", "一一"))
        self.assertTrue(chat.pop_recent_message(self.role, uid, "human", "一一", message_id=first))
        self.assertEqual(chat.get_matching_history(self.role, uid, "一一", before_recent=0), [])
        other = chat.create_new_history(self.role)
        self.assertFalse(chat.pop_recent_message(self.role, other, "human", "依依", message_id=third))

    def test_legacy_backfill_and_pop_are_scoped_to_recent_matching_role(self):
        path = self.legacy("a", [entry("早先"), entry("重复"), entry("重复", "ai"), entry("重复"), entry("已答", "ai")])
        raw = path.read_bytes()
        self.assertFalse(chat.pop_recent_message(self.role, "a", "human", "早先"))
        self.assertTrue(chat.replace_recent_message(self.role, "a", "human", "重复", "修正"))
        self.assertFalse(chat.replace_recent_message(self.role, "a", "human", "重复", "另一条", 3))
        self.assertTrue(chat.pop_recent_message(self.role, "a", "human", "修正", 2))
        self.assertEqual([m["content"] for m in chat.get_history(self.role, "a")], ["早先", "重复", "重复", "已答"])
        self.assertEqual(path.read_bytes(), raw)

    def test_concurrent_legacy_import_stores_every_message_once(self):
        self.legacy("one", [entry("旧内容")])
        with ThreadPoolExecutor(max_workers=6) as pool:
            ids = list(pool.map(lambda i: chat.store_message(self.role, "one", "human", f"记录{i}"), range(30)))
        self.assertNotIn(None, ids)
        self.assertEqual(len(set(ids)), 30)
        rows = chat.get_history(self.role, "one")
        self.assertEqual(rows[0]["content"], "旧内容")
        self.assertCountEqual([m["content"] for m in rows[1:]], [f"记录{i}" for i in range(30)])
        self.assertFalse(self.db_path.with_suffix(".sqlite3-journal").exists())

    def test_empty_history_survives_other_nonempty_session(self):
        a = chat.create_new_history(self.role)
        b = chat.create_new_history(self.role)
        chat.store_message(self.role, b, "human", "另一个连接")
        self.assertEqual([h["uid"] for h in chat.get_history_list(self.role)], [b])
        self.assertTrue(chat.get_metadata(self.role, a))
        chat.store_message(self.role, a, "human", "现在才发言")
        self.assertEqual([h["uid"] for h in chat.get_history_list(self.role)], [a, b])

    def test_malformed_file_or_wrong_database_does_not_receive_writes(self):
        path = self.legacy("unreadable", [entry("旧")])
        path.write_bytes(b"[broken")
        self.assertIsNone(chat.store_message(self.role, "unreadable", "human", "新"))
        self.assertEqual(path.read_bytes(), b"[broken")
        self.assertEqual(chat.get_history(self.role, "unreadable"), [])
        self.assertEqual(chat.get_history_list(self.role), [])
        self.legacy("healthy", [entry("仍能读取")])
        self.assertEqual(chat.get_history(self.role, "healthy"), [entry("仍能读取")])
        chat.create_new_history(self.role)
        db = sqlite3.connect(self.db_path)
        try:
            with db:
                db.execute("UPDATE owner SET role='another-role'")
        finally:
            db.close()
        self.assertEqual(chat.create_new_history(self.role), "")
        with self.assertRaises(chat.HistoryUnavailable):
            chat.get_history_between(self.role, date(2026, 1, 1), date(2026, 1, 2))

    def test_validation_and_missing_history(self):
        for uid in ("a/b", "..", "x:y", "x\\y", "CON", "NUL.dat", "bad.", "bad*file", "a?b", "a\nb"):
            with self.assertRaises(ValueError):
                chat.get_history(self.role, uid)
        with self.assertRaises(ValueError):
            chat.create_new_history("../fish")
        self.assertEqual(chat.get_history(self.role, "missing"), [])
        self.assertEqual(chat.get_recent_history(self.role, "missing"), [])
        self.assertEqual(chat.get_metadata(self.role, "missing"), {})
        self.assertEqual(json.loads(chat.export_history_json(self.role, "missing")), [])
        self.assertFalse(self.directory.exists())


    def test_literal_pairs_are_only_candidates_and_large_turns_are_searchable(self):
        uid = "large"
        rows = [
            entry("甲乙之后接乙丙"), entry("Ｃ＋＋和Ｃ＃"), entry("A.B 跟 a*b"), entry("甲乙丙"),
            entry("待" * 9000 + "甲乙丙"), entry("A%_B"), entry("甲乙丙", "system"),
        ]
        self.legacy(uid, rows)
        self.assertTrue(chat.update_metadate(self.role, uid, {}))
        self.assertEqual(chat.get_matching_history(self.role, uid, "甲乙丙", before_recent=0), [rows[4], rows[3]])
        self.assertEqual(chat.get_matching_history(self.role, uid, ["C++", "a.b", "%_"], before_recent=0),
                         [rows[5], rows[2], rows[1]])
        self.assertEqual(chat.get_matching_history(self.role, uid, "甲乙丙", before_recent=2), [rows[3]])
        self.assertTrue(chat.delete_history(self.role, uid))
        with chat._database(self.role) as (db, _):
            if chat.history_search.indexed(db):
                self.assertEqual(db.execute("SELECT COUNT(*) FROM history_terms WHERE history_terms MATCH ?",
                                            ("甲乙".encode().hex(),)).fetchone()[0], 0)

    def test_exact_queries_remain_correct_if_fts5_missing_or_swapped(self):
        uid = "no-fts"
        chat.store_message(self.role, uid, "human", "蜂蜜柠檬")
        with patch.object(chat.history_search, "AVAILABLE", False):
            self.assertTrue(chat.replace_recent_message(self.role, uid, "human", "蜂蜜柠檬", "薄荷可可"))
            self.assertTrue(chat.store_message(self.role, uid, "ai", "可可薄荷"))
            self.assertTrue(chat.store_message("red", uid, "ai", "可可牛奶"))
            self.assertEqual([m["content"] for m in chat.get_matching_history(self.role, uid, "可可", before_recent=0)],
                             ["可可薄荷", "薄荷可可"])
        self.assertEqual(chat.get_matching_history(self.role, uid, "蜂蜜", before_recent=0), [])
        self.assertEqual([m["content"] for m in chat.get_matching_history(self.role, uid, "可可", before_recent=0)],
                         ["可可薄荷", "薄荷可可"])
        self.assertEqual([m["content"] for m in chat.get_matching_history("red", uid, "可可", before_recent=0)],
                         ["可可牛奶"])

    def test_search_matches_legacy_with_mixed_languages_and_filters(self):
        uid = "random"
        rng = random.Random(32)
        fragments = ["abc", "ＡＢＣ", "Ｓｕｎ", "草", "月", "火", "ゑ", "天", "水", "すき", "好き", "山", "？", ".", "🐟", "😺"]
        rows = [entry("".join(rng.choices(fragments, k=rng.randint(0, 20))),
                      rng.choice(["ai", "system", "human"]), seq=i) for i in range(1000)]
        self.legacy(uid, rows)
        cases = [(["🐟😺", "水火", "すき", "月山"], 24, 86), (["ABc?", "好き", "火す", "草天", "水草月", "ゑ草", "山🐟", "🐟月"], 167, 320),
                 (["aBcSun", "？🐟", "😺.水"], 1, 200), (["火山"], 1001, 13)]
        expected = [chat.get_matching_history(self.role, uid, terms, n, before) for terms, before, n in cases]
        self.assertTrue(chat.update_metadate(self.role, uid, {}))
        chat.store_message(self.role, "other", "ai", "🐟😺火山")
        for i, (terms, before, n) in enumerate(cases):
            self.assertEqual(chat.get_matching_history(self.role, uid, terms, n, before), expected[i])
            with patch.object(chat.history_search, "AVAILABLE", False):
                self.assertEqual(chat.get_matching_history(self.role, uid, terms, n, before), expected[i])

    def test_optional_cursor_and_ids_are_sqlite_only_scoped_and_exclusive(self):
        uid = "window"
        old = entry("已有消息")
        self.legacy(uid, [dict(old, _mid=700)])
        self.assertEqual(chat.get_recent_history(self.role, uid, before_id=1, include_ids=True), [old])
        a = chat.store_message(self.role, uid, "human", "收到")
        chat.store_message(self.role, uid, "system", "中断")
        chat.store_message(self.role, uid, "ai", "  ")
        other = chat.store_message(self.role, "other", "ai", "不在本会话")
        b = chat.store_message(self.role, uid, "ai", "收到")
        c = chat.store_message(self.role, uid, "human", "下一句")
        self.assertLess(a, other)
        recent = chat.get_recent_history(self.role, uid, 2, before_id=c, include_ids=True)
        self.assertEqual([m["_mid"] for m in recent], [a, b])
        self.assertEqual([m["role"] for m in recent], ["human", "ai"])
        older = chat.get_recent_history(self.role, uid, 2, before_id=a, include_ids=True)
        self.assertEqual(older, [dict(old, _mid=a - 1)])
        self.assertEqual(chat.get_recent_history(self.role, uid, before_id=a - 1), [])
        self.assertEqual(chat.get_recent_history(self.role, uid, before_id=True), [])
        self.assertEqual(chat.get_recent_history(self.role, uid, 2, before_id=c),
                         [dict((k, v) for k, v in m.items() if k != "_mid") for m in recent])
        self.assertFalse(any("_mid" in m for m in chat.get_history(self.role, uid)))
        self.assertNotIn("_mid", chat.export_history_json(self.role, uid))
        self.assertEqual(chat.get_recent_history("fish", uid, 2, before_id=c, include_ids=True), [])

    def test_legacy_external_updates_and_first_copy_stay_consistent(self):
        uid = "fixture"
        self.assertTrue(chat.create_new_history(self.role))
        self.legacy(uid, [entry("苹果蜂蜜")])
        self.assertEqual(chat.get_matching_history(self.role, uid, "蜂蜜", before_recent=0), [entry("苹果蜂蜜")])
        self.legacy(uid, [entry("牛奶燕麦")])
        self.assertEqual(chat.get_matching_history(self.role, uid, "蜂蜜", before_recent=0), [])
        self.assertEqual(chat.get_matching_history(self.role, uid, "牛奶", before_recent=0), [entry("牛奶燕麦")])
        self.assertTrue(chat.store_message(self.role, uid, "ai", "我记住了"))
        path = self.legacy(uid, [entry("来自旧程序的蜂蜜")])
        self.assertEqual(chat.get_matching_history(self.role, uid, "蜂蜜", before_recent=0), [])
        self.assertEqual(chat.get_matching_history(self.role, uid, "牛奶", before_recent=1), [entry("牛奶燕麦")])
        self.assertTrue(chat.delete_history(self.role, uid))
        self.assertEqual(chat.get_matching_history(self.role, uid, ["蜂蜜", "牛奶"], before_recent=0), [])
        self.assertTrue(path.is_file())

    def test_read_after_commit_under_concurrent_indexed_writes(self):
        uid = chat.create_new_history(self.role)

        def write_and_read(i):
            text = f"便签 {i:04d}"
            mid = chat.store_message(self.role, uid, "human", text)
            self.assertIsInstance(mid, int)
            results = chat.get_matching_history(self.role, uid, text, before_recent=0)
            self.assertEqual([m["content"] for m in results], [text])
            if i % 3 == 0:
                self.assertTrue(chat.pop_recent_message(self.role, uid, "human", text, message_id=mid))
                self.assertEqual(chat.get_matching_history(self.role, uid, text, before_recent=0), [])
                return None
            fixed = f"夜空 {i:04d}"
            self.assertTrue(chat.replace_recent_message(self.role, uid, "human", text, fixed, message_id=mid))
            self.assertEqual(chat.get_matching_history(self.role, uid, text, before_recent=0), [])
            return mid, fixed

        with ThreadPoolExecutor(max_workers=5) as pool:
            live = sorted(filter(None, pool.map(write_and_read, range(45))), reverse=True)
        self.assertEqual(len(live), 30)
        for n in (0, 1, 24, 29, 30, 31):
            found = chat.get_matching_history(self.role, uid, "夜空", before_recent=n)
            self.assertEqual([m["content"] for m in found], [t for _, t in live[n:]])
        self.assertEqual(chat.get_matching_history(self.role, uid, "便签", before_recent=0), [])
        with chat._database(self.role, write=True) as (db, _):
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            if chat.history_search.indexed(db):
                db.execute("INSERT INTO history_terms(history_terms) VALUES ('integrity-check')")

    def test_scanning_old_files_does_not_hold_a_database_read_lock(self):
        uid = chat.create_new_history(self.role)
        self.legacy("slower", [entry("早先")])
        entered, release = Event(), Event()
        original = chat._legacy

        def pause(path):
            entered.set()
            release.wait(6)
            return original(path)

        with patch.object(chat, "_legacy", side_effect=pause), ThreadPoolExecutor(max_workers=2) as pool:
            listing = pool.submit(chat.get_history_list, self.role)
            try:
                self.assertTrue(entered.wait(3))
                write = pool.submit(chat.store_message, self.role, uid, "ai", "此刻")
                self.assertIsInstance(write.result(timeout=3), int)
            finally:
                release.set()
            self.assertEqual([m["uid"] for m in listing.result()], ["slower"])
        self.assertCountEqual([m["uid"] for m in chat.get_history_list(self.role)], [uid, "slower"])

    def test_matching_cursor_precedes_recent_window_even_when_later_turns_arrive(self):
        uid = "windows"
        rows = [entry("星空 甲"), entry("星空 乙"), entry("星空 丙"), entry("星空 丁"), entry("无关")]
        self.legacy(uid, rows + [entry("星空 系统", "system"), entry("  ")])
        self.assertEqual(chat.get_matching_history(self.role, uid, "星空", before_recent=2, before_id=1),
                         rows[2::-1])
        current = chat.store_message(self.role, uid, "human", "星空 本轮")
        self.assertIsInstance(current, int)
        chat.store_message(self.role, uid, "ai", "星空 回答")
        chat.store_message(self.role, "other", "human", "星空 另一会话")
        chat.store_message(self.role, uid, "human", "星空 下一轮")
        for available in (chat.history_search.AVAILABLE, False):
            with patch.object(chat.history_search, "AVAILABLE", available):
                for skip in (0, 1, 2, 4, 5, 6):
                    expected = [m for m in list(reversed(rows))[skip:] if "星空" in m["content"]]
                    found = chat.get_matching_history(self.role, uid, "星空", before_recent=skip, before_id=current)
                    self.assertEqual(found, expected)
                self.assertEqual(chat.get_matching_history(self.role, uid, "星空", 1, 2, before_id=current), [rows[2]])
                self.assertEqual(chat.get_matching_history(self.role, uid, "星空", 1, 0, before_id=None)[0]["content"],
                                 "星空 下一轮")
                self.assertEqual(chat.get_matching_history(self.role, uid, "星空", 1, 0, before_id=0), [])
                self.assertEqual(chat.get_matching_history(self.role, uid, "星空", 1, 0, before_id=True), [])
