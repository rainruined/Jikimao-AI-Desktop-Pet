"""Import and recovery tests. No installed profile or live API is used."""
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

_PATH = Path(__file__).resolve().parents[3] / "tools/migrate_memory.py"
_SPEC = importlib.util.spec_from_file_location("import_under_test", _PATH)
transfer = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(transfer)


class MemoryMigration(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        stop = patch.object(transfer, "check_closed")
        stop.start()
        self.addCleanup(stop.stop)
        self.folder = Path(temp.name)
        self.old = self.folder / "installed"
        self.dev = self.folder / "preview"
        (self.dev / transfer.SERVER).mkdir(parents=True)
        (self.old / transfer.CHATS).mkdir(parents=True)
        (self.old / transfer.MEMORY / "声纹/samples").mkdir(parents=True)
        self.put(transfer.CARDS, "# 主人的事\n## 核心记忆\n- 小鱼爱集邮\n")
        self.put(transfer.DIARY, "- [2026-01-01] 小船飘向了灯塔。\n")
        self.put(transfer.REVIEWS, '[{"content":"一段外部观点"}]')
        self.put(transfer.MEMORY / "声纹/samples/sample.wav", "excluded")
        self.put(transfer.MEMORY / "unrelated.txt", "excluded")
        self.put(transfer.MEMORY / "owner_identity.local.json", "excluded")
        self.put(transfer.SETTINGS, "excluded")
        self.put(transfer.VECTOR, "excluded")
        self.put(transfer.STATE[0], '{"last_date":"2026-01-01"}')
        self.put(transfer.STATE[1], '{"count":42}')
        self.put(transfer.HISTORY / "fish/other.json", "excluded")
        self.put(transfer.CHATS / "z.json", [
            {"role": "metadata", "timestamp": "2026-01-01T16:01:10", "custom": 2},
            {"role": "human", "timestamp": "2026-01-01T16:01:11", "content": "把风铃放在窗台上",
             "name": "小鱼", "extra": ["さかな", None], "avatar": "b.png"},
            {"role": "ai", "timestamp": "2026-01-01T16:01:12", "content": "好呀"},
            {"role": "system", "timestamp": "2026-01-01T16:01:13", "content": "系统提示"},
        ])
        self.put(transfer.CHATS / "a.json", [
            {"role": "metadata", "timestamp": "2026-02-01T08:00:00"},
            {"role": "human", "timestamp": "2026-02-01T08:00:01", "content": "下雪了"},
        ])
        self.put(transfer.CHATS / "empty.json", [{"role": "metadata"}])

    def put(self, rel, value):
        path = self.old / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if not isinstance(value, str):
            value = json.dumps(value, ensure_ascii=False)
        path.write_text(value, "utf-8")

    def run_import(self, apply=True):
        return transfer.migrate(self.old, self.dev, apply=apply)

    def assert_unpublished(self):
        for path in [transfer.MEMORY, transfer.HISTORY]:
            self.assertFalse((self.dev / path).exists())

    def test_rehearsal_publish_exact_backup_and_refuse_second_import(self):
        before = transfer.snapshot(self.old, False)
        preview = self.run_import(False)
        self.assert_unpublished()
        self.assertFalse((self.folder / "jikimao-backups").exists())
        self.assertEqual((preview["sessions"], preview["messages"], preview["latest_messages"]), (3, 4, 1))
        self.assertEqual((preview["in_default_prompt"], preview["in_diary_prompt"]), (1, 1))
        result = self.run_import()
        backup = Path(result["backup"])
        self.assertTrue((backup / "verified.txt").is_file())
        with ZipFile(backup / "original.zip") as saved:
            self.assertEqual(set(saved.namelist()), {p.as_posix() for p in before})
            for rel, data in before.items():
                self.assertEqual(saved.read(rel.as_posix()), data)
        manifest = json.loads((backup / "manifest.json").read_bytes())
        self.assertEqual(manifest["files"], transfer.checksums(before))
        self.assertEqual(result["search_probes"], 2)
        self.assertEqual(result["earlier_chats_retrieved"], 1)
        self.assertEqual(transfer.snapshot(self.old, False), before)
        self.assertEqual({p.relative_to(self.dev) for p in self.dev.rglob("*") if p.is_file()},
                         {transfer.CARDS, transfer.DIARY, transfer.REVIEWS, *transfer.STATE,
                          transfer.CHATS / "history.sqlite3"})
        with self.assertRaises(transfer.Refused):
            self.run_import()
        self.assertEqual(transfer.verify(self.dev, before, transfer.conversations(before)), manifest["report"])

    def test_latest_guest_turn_cannot_authorize_earlier_quotes(self):
        self.put(transfer.CHATS / "a.json", [
            {"role": "metadata", "timestamp": "2026-02-01T08:00:00"},
            {"role": "human", "timestamp": "2026-02-01T08:00:01", "content": "下雪了", "name": "stranger"},
        ])
        result = self.run_import(False)
        self.assertEqual(result["guest_rows"], 1)
        self.assertEqual(result["earlier_chats_retrieved"], 0)
        self.assert_unpublished()

    def test_refuse_malformed_input_or_unexpected_target(self):
        self.put(transfer.CHATS / "broken.json", [{"role": "human", "content": "缺少元数据"}])
        with self.assertRaises(transfer.Refused):
            self.run_import()
        self.assert_unpublished()
        existing = self.dev / transfer.MEMORY
        existing.mkdir()
        (existing / "data").write_bytes(b"keep")
        with self.assertRaisesRegex(transfer.Refused, "不覆盖"):
            self.run_import()
        self.assertEqual((existing / "data").read_bytes(), b"keep")

    def test_source_changed_before_commit(self):
        make = transfer.backup

        def edited(*args):
            path = make(*args)
            self.put(transfer.CARDS, "- 写入了新内容\n")
            return path

        with patch.object(transfer, "backup", side_effect=edited), self.assertRaisesRegex(transfer.Refused, "变化"):
            self.run_import()
        self.assert_unpublished()

    def test_rollback_when_verification_fails_keeps_backup(self):
        validate = transfer.verify

        def fail_final(root, *args):
            if root == self.dev.resolve():
                raise transfer.Refused("模拟核对失败")
            return validate(root, *args)

        with patch.object(transfer, "verify", side_effect=fail_final), self.assertRaisesRegex(transfer.Refused, "模拟"):
            self.run_import()
        self.assert_unpublished()
        saved, = (self.folder / "jikimao-backups").iterdir()
        self.assertTrue((saved / "original.zip").is_file())
        self.assertTrue((saved / "incomplete-记忆/主人的事.md").is_file())
        self.assertTrue((saved / "incomplete-chat_history" / transfer.ROLE / "history.sqlite3").is_file())
        self.assertFalse((saved / "verified.txt").exists())

    def test_refuse_same_path_or_escape(self):
        with self.assertRaises(transfer.Refused):
            transfer.migrate(self.old, self.old)
        with self.assertRaises(transfer.Refused):
            transfer.safe(self.dev, Path("../installed"))
