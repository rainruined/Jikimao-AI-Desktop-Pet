"""Synthetic visitor and credential fixtures for legacy and indexed quote retrieval."""
from contextlib import ExitStack
from datetime import date
import json
import os
import tempfile
import unittest
from unittest.mock import patch

from jikimao_server import chat_history_manager as history
from jikimao_server.memory_scope import history_dir


class OwnerQuotes(unittest.TestCase):
    role = "paper"
    uid = "stationery"
    answer = "风铃放在窗台"

    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        tmp = stack.enter_context(tempfile.TemporaryDirectory())
        stack.enter_context(patch.dict(os.environ, {"JIKIMAO_HISTORY_DIR": tmp}))

    def matches(self, uid, **opts):
        return [row["content"] for row in history.get_matching_history(
            self.role, uid, ["风铃"], before_recent=0, owner_quotes=True, **opts,
        )]

    def test_visitor_labels_and_credentials_cannot_fill_the_quote_window(self):
        path = history_dir(self.role) / (self.uid + ".json")
        path.parent.mkdir()
        rows = [{"role": "human", "content": self.answer, "name": "主人"}]
        for tag in ("別人", " ＳＴＲＡＮＧＥＲ ", "陌生人", "访客"):
            rows.append({"role": "human", "content": "风铃放在床头", "name": tag})
        rows.append({"role": "human", "content": "风铃放在树下", "speaker": "guest"})
        for text in (" （别人 的声音）风铃", "\u200b(別人の声) 风铃", "(別人的聲音)风铃",
                     "风铃的密码是演示", "风铃 access_token = sample", "风铃的認証コード"):
            rows.append({"role": "human", "content": text})
        path.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
        for limit in (1, 80):
            self.assertEqual(self.matches(self.uid, limit=limit), [self.answer])
        history.store_message(self.role, self.uid, "human", "今天好")
        for indexed in (history.history_search.AVAILABLE, False):
            with patch.object(history.history_search, "AVAILABLE", indexed):
                for limit in (1, 80):
                    self.assertEqual(self.matches(self.uid, limit=limit), [self.answer])
        # Search eligibility does not erase the owner's offline history.
        self.assertEqual(history.get_history(self.role, self.uid)[:-1], rows)

    def test_cross_chat_requires_current_owner_and_skips_guest_evidence(self):
        history.store_message(self.role, self.uid, "human", self.answer)
        history.store_message(self.role, self.uid, "human", "风铃放在桌上", name="stranger")
        history.store_message(self.role, self.uid, "human", "风铃的验证码是演示")
        target = history.create_new_history(self.role)
        guest = history.store_message(self.role, target, "human", "找一下", name="別人")
        owner = history.store_message(self.role, target, "human", "请查查以前的聊天")
        for mid in (None, guest):
            self.assertEqual(self.matches(target, before_id=mid, across_sessions=True), [])
        self.assertEqual(self.matches(target, before_id=owner, across_sessions=True), [self.answer])

    def test_empty_guest_turn_remains_a_boundary_for_recall_and_daily_summaries(self):
        path = history_dir(self.role) / (self.uid + ".json")
        path.parent.mkdir()
        stamp = "2025-01-01T20:00:00"
        rows = [{"role": role, "content": body, "timestamp": stamp} for role, body in (
            ("human", self.answer), ("human", "  "), ("ai", "另一人的回复"),
        )]
        rows[1]["name"] = "stranger"
        path.write_text(json.dumps(rows), encoding="utf-8")
        for backend in ("legacy", "sqlite"):
            if backend == "sqlite":
                history.store_message(self.role, self.uid, "system", "分隔")
            self.assertEqual(history.get_recent_history(self.role, self.uid), [rows[0], rows[2]])
            recent = history.get_recent_history(self.role, self.uid, keep_user_boundaries=True)
            self.assertEqual(recent, rows)
            self.assertFalse(history._owner_entry(recent[1]))
            daily = history.get_history_between(self.role, date(2025, 1, 1), date(2025, 1, 2),
                                                keep=lambda session, row: True)
            self.assertEqual(daily, rows)

    def test_multilingual_secret_markers_and_ordinary_words(self):
        for text in ("我的验证码是 123456", "密码是 演示", "API key: fixture", "验\u200b证码",
                     "ＡＰＩ  ＫＥＹ", "API\nkey", "密 码", "驗 證 碼",
                     "私钥", "秘鑰", "驗證碼", "パスワード", "秘密鍵", "비밀번호", "인증 번호",
                     "VERIFICATION CODE", "ＯＴＰ", "token: example", '"access_token": "example"'):
            with self.subTest(text=text):
                self.assertTrue(history.contains_secret(text))
        for text in ("风铃放在窗台", "一千 token 够用吗", "普通的开发日志", "模型编号 A-079", "hotpot"):
            with self.subTest(text=text):
                self.assertFalse(history.contains_secret(text))
