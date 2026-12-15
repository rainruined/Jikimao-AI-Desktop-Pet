"""Use synthetic dialogue and isolated storage without contacting a model."""
import json
import os
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from jikimao_server import conversation_recall as recall
from jikimao_server.memory_scope import history_dir


class RecallVisibility(unittest.TestCase):
    def setUp(self):
        # Use the production filter, including its no-memory-file path.
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        env = patch.dict(os.environ, {
            "JIKIMAO_MEMORY_DIR": temp.name, "JIKIMAO_MEMORY_FILE": "",
            "JIKIMAO_HISTORY_DIR": os.path.join(temp.name, "chats"),
        })
        env.start()
        self.addCleanup(env.stop)
        self.scope = (recall.current_role(), "synthetic")

    def test_guest_replies_stay_private_until_the_next_owner_message(self):
        for marker in ({"name": "stranger"}, {"name": "別人"}, {"speaker": "guest"},
                       {"content": "（别人的声音）我喜欢帆船"}, {"content": "（別人の声）我喜欢帆船"},
                       {"name": "stranger", "content": ""}):
            with self.subTest(marker=marker):
                rows = [
                    {"role": "user", "content": "我喜欢火车"},
                    {"role": "assistant", "content": "哪种火车？"},
                    {"role": "user", "content": "我喜欢帆船", **marker},
                    {"role": "assistant", "content": "帆船很漂亮。"},
                    {"role": "assistant", "content": "是哪种帆船？"},
                    {"role": "user", "content": "蒸汽火车"},
                    {"role": "assistant", "content": "我记住了。"},
                ]
                expected = rows[:2] + rows[-2:]
                self.assertEqual(recall.prompt_window(rows, ""), (expected, ""))
                agent = SimpleNamespace(_history_scope=self.scope, _memory=rows)
                self.assertEqual(recall.background_window(agent, len(rows)), expected)
                self.assertEqual(recall.prompt_window(rows[:-2], "我上一句说了什么？"), ([], ""))

    def test_stored_rows_hide_private_turns_and_secrets_in_replies(self):
        for content in ("我的验证码是 123456", "密码是 演示", "API key: fixture"):
            with self.subTest(content=content):
                rows = [
                    {"role": "human", "name": "stranger", "content": "访客发言"},
                    {"role": "ai", "content": "访客回复"},
                    {"role": "human", "content": content},
                    {"role": "ai", "content": "关联回复"},
                    {"role": "human", "content": "今天吃什么"},
                    {"role": "ai", "content": content},
                ]
                with patch.object(recall.history, "get_recent_history", return_value=rows):
                    view = recall.prompt_window([], "", ref=(*self.scope, 100))
                self.assertEqual(view, ([{"role": "user", "content": "今天吃什么"}], ""))

    def test_blank_guest_row_still_separates_replies_before_and_after_migration(self):
        rows = [
            {"role": "human", "content": "我喜欢火车"},
            {"role": "human", "name": "stranger", "content": " "},
            {"role": "ai", "content": "访客回复"},
        ]
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"JIKIMAO_HISTORY_DIR": tmp}):
            role, uid = self.scope
            folder = history_dir(role)
            folder.mkdir(parents=True)
            path = folder / (uid + ".json")
            path.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
            expected = ([{"role": "user", "content": "我喜欢火车"}], "")
            self.assertEqual(recall.prompt_window([], "", ref=(role, uid, 1)), expected)
            cursor = recall.history.store_message(role, uid, "human", "新问题")
            self.assertEqual(recall.prompt_window([], "", ref=(role, uid, cursor)), expected)

    def test_old_quotes_check_speaker_and_secret_before_ranking(self):
        rows = [
            {"role": "human", "content": "铁路模型编号为一号", "name": "別人"},
            {"role": "human", "content": "（别人的声音）铁路模型编号为二号"},
            {"role": "human", "content": "铁路模型编号为三号，密码是 演示"},
            {"role": "human", "content": "铁路模型编号为四号"},
        ]
        with patch.object(recall.history, "get_matching_history", return_value=rows):
            _, block = recall.prompt_window([], "还记得我说过的铁路模型编号吗？", scope=self.scope)
        self.assertIn("四号", block)
        self.assertNotRegex(block, "[一二三]号")
