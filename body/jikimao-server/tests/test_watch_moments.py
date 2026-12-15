"""Synthetic viewing actions only. Tests never open a user database or contact a service."""
import asyncio
from collections import OrderedDict
from contextlib import closing, ExitStack
from datetime import datetime
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from jikimao_server import jikimao_anime_memory as anime, jikimao_memory as facts
from jikimao_server import watch_archive as archive, watch_calendar as calendar
from jikimao_server import watch_moments as moments, watch_recall as recall
from jikimao_server.memory_scope import bind_role, memory_dir


class WatchMomentTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        use = stack.enter_context
        self.root = Path(use(tempfile.TemporaryDirectory()))
        use(patch.dict(os.environ, {
            "JIKIMAO_MEMORY_DIR": str(self.root), "JIKIMAO_MEMORY_FILE": "", "JIKIMAO_ANIME_MEMORY_FILE": "",
            "JIKIMAO_HISTORY_DIR": str(self.root / "history"),
        }))
        use(bind_role("first-reader"))
        use(patch.object(anime, "backend_api", side_effect=AssertionError("offline")))
        use(patch.object(moments, "_prior", OrderedDict()))
        self.start = datetime(2026, 12, 12, 23, 57).timestamp()
        self.now = datetime(2026, 12, 14, 14).timestamp()
        use(patch.object(moments, "time", SimpleNamespace(time=lambda: self.now, monotonic=time.monotonic)))
        self.title = "雨港學院的夏天"
        self.sid = "7" * 32
        self.notes = [
            "[23:57] 远处车站里传来铃声",
            "[23:58] 秋野鼓起勇气站出来保护队友",
            "[23:59] 一束阳光晃过长椅",
            "[00:00] 小林终于坦白那封信被他藏进了书包",
            "[00:01] 花梨原谅了姐姐，两人终于和解",
            "[00:02] 河堤上只剩下一辆自行车",
        ]
        self.times = tuple(self.start+60*i+5 for i in range(len(self.notes)))

    def selected(self):
        return archive.excerpts({"scenes": [1, 3, 6], "user": [1], "assistant": [2]}, self.notes, [
            ("user", "我觉得河边风景不错"), ("assistant", "我想到去年夏天的海风"),
        ])

    def save(self, *, raw=None, title=None, episode=2, start=None, sid=None, notes=None, current=False):
        """Construct the eight-column old format directly, bypassing modern enrichment."""
        title = self.title if title is None else title
        start = self.start if start is None else start
        notes = self.notes if notes is None else notes
        sid = sid or self.sid
        if current:
            archive.record(title, episode, self.selected(), notes, started=start, ended=start+350,
                           note_times=[start+i*60+5 for i in range(len(notes))],
                           dialogue_times=[start+65, start+241], watch_id="b"*32, segment_id=sid)
            return
        memory_dir().mkdir(parents=True, exist_ok=True)
        day = datetime.fromtimestamp(start).date().isoformat()
        with closing(sqlite3.connect(self.path())) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS sessions
                          (id TEXT PRIMARY KEY, started REAL, day TEXT, title TEXT, title_key TEXT,
                           episode INTEGER, excerpts TEXT, notes TEXT)""")
            db.execute("CREATE INDEX IF NOT EXISTS by_time ON sessions(started DESC)")
            db.execute("INSERT INTO sessions VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                       (sid, start, day, title, archive.title_key(title), episode,
                        raw if raw is not None else json.dumps(self.selected(), ensure_ascii=False),
                        json.dumps(notes, ensure_ascii=False)))

    def path(self):
        return memory_dir() / "watch.sqlite3"

    def page(self, *, key="", now=None):
        now = self.now if now is None else now
        return calendar.read_page(self.start-86400, now+.001, now=now, key=key, diary=False)

    def ask(self, text):
        return recall.recall_block(text, now=self.now)

    def test_current_archive_preserves_selected_ids_and_adds_three_real_observations(self):
        self.save(current=True)
        with closing(sqlite3.connect(self.path().as_uri()+"?mode=ro", uri=True)) as db:
            raw, observations = db.execute("SELECT excerpts,notes FROM sessions").fetchone()
        data = json.loads(raw)
        self.assertEqual(json.loads(observations), self.notes)
        self.assertEqual([s["id"] for s in data["scenes"]], [1, 3, 6])
        self.assertEqual([s["id"] for s in data["moments"]], [2, 4, 5])
        for moment in data["moments"]:
            index = moment["id"]-1
            self.assertEqual(moment["text"], self.notes[index])
            self.assertEqual(moment["at"], self.times[index])
            self.assertNotIn("speaker", moment)
        self.assertEqual(moments.prepare_old(), 0)
        lines = self.page().rows[0].lines
        scenes = [line for line in lines if line.kind == "scenes"]
        self.assertEqual([line.number for line in scenes], [1, 2, 3, 4, 5, 6])
        self.assertEqual([line.at for line in scenes], list(self.times))
        # The original archive view remains the model's selection.
        main = archive.history("《雨港學院的夏天》")[0][3]
        self.assertEqual([s["id"] for s in main["scenes"]], [1, 3, 6])
        self.assertNotIn("书包", str(main))
        block = self.ask("上次看《雨港学院》有哪些印象深刻的片段？")
        self.assertEqual(block.count("画面#"), 3)
        self.assertLess(block.index("保护队友"), block.index("书包"))
        self.assertLess(block.index("书包"), block.index("和解"))
        self.assertIn("画面#4", block)
        self.assertNotIn("海风", block)
        self.assertNotIn("书包", self.ask("上次看《雨港学院》时我提过书包吗"))
        self.assertNotIn("书包", self.ask("上次看《雨港学院》看到第几集"))
        self.assertIn("共1次", self.ask("最近几天我们看了几次番"))

    def test_day_views_and_as_of_cutoff_are_shared_by_old_and_new_records(self):
        for current in (False, True):
            with self.subTest(current=current), bind_role("new-viewer" if current else "old-viewer"):
                self.save(current=current)
                self.assertEqual(moments.prepare_old(), 0 if current else 1)
                first = self.ask("前天晚上看《雨港学院》的剧情到哪了")
                second = self.ask("昨天看《雨港学院》的剧情是什么")
                self.assertIn("保护队友", first)
                self.assertNotIn("书包", first)
                self.assertIn("书包", second)
                self.assertNotIn("保护队友", second)
                cutoff = str(self.page(now=self.start+110).rows)
                self.assertIn("保护队友", cutoff)
                self.assertNotIn("书包", cutoff)
                days = calendar.browse_watch_days("2026-12-12", "2026-12-13", now=self.now)["days"]
                later, earlier = [d["items"][0] for d in days]
                self.assertTrue(earlier["continuesNext"])
                self.assertTrue(later["continuesFromPrevious"])
                self.assertNotIn("书包", str(earlier))
                self.assertNotIn("保护队友", str(later))
                self.assertEqual(earlier["assistant"], [])
                self.assertEqual(later["owner"], [])
                if current:
                    self.assertIn("河边", str(earlier["owner"]))
                    self.assertIn("海风", str(later["assistant"]))
                else:
                    self.assertEqual(earlier["owner"], [])
                    self.assertEqual(later["assistant"], [])

    def test_calendar_previews_are_capped_but_do_not_shrink_stored_evidence(self):
        self.notes = [f"[21:0{i}] " + line[8:] for i, line in enumerate(self.notes)]
        self.save(start=datetime(2026, 12, 12, 21).timestamp(), current=True)
        preview = calendar.browse_watch_days("2026-12-12", "2026-12-12", now=self.now)
        self.assertEqual(len(preview["days"][0]["items"][0]["scenes"]), 4)
        self.assertEqual(sum(line.kind == "scenes" for line in self.page().rows[0].lines), 6)
        self.assertIn("和解", self.ask("上次《雨港学院》的剧情是什么"))

    def test_selection_checks_source_privacy_and_repetition_before_ranking(self):
        base = [self.notes[0], self.notes[1], self.notes[1].replace("23:58", "23:59"),
                "[00:01] 小林在播放菜单里留下了信件", "[00:02] 朋友或许会原谅夏子",
                "[00:03] 登录界面出现聊天记录和一封信", "[00:04] 同伴终于坦白了秘密",
                "小林主动站出来保护同伴", "[25:99] 花梨原谅了姐姐，两人终于和解"]
        original = archive.excerpts({"scenes": [1]}, base, [])

        def exclude(text):
            return "秘密" in text

        selected = moments.attach(original, base, self.title, exclude)["moments"]
        self.assertEqual(len(selected), 1)
        self.assertIn(selected[0]["id"], (2, 3))
        self.assertNotIn("moments", original)
        for bad in ({"scenes": []}, {"scenes": [{"id": 1, "text": "不是原来的观察"}]},
                    {"scenes": [{"id": True, "text": base[0]}]}, {"scenes": [{"id": 50}]}):
            self.assertNotIn("moments", moments.attach(bad, base, self.title, exclude))
        for title in ("", "D:/example/sample.mkv"):
            self.assertNotIn("moments", moments.attach(original, base, title, exclude))
        self.assertNotIn("moments", moments.attach(original, base[:3], self.title, exclude))
        self.assertNotIn("moments", moments.attach(original, base, self.title, lambda s: "铃声" in s))
        self.assertNotIn("moments", moments.attach(original, base, self.title, lambda s: s == self.title))

    def test_sampling_and_storage_limits(self):
        notes = [self.notes[0]] + [self.notes[1]] * 4095
        details = archive.excerpts({"scenes": [1]}, notes, [])
        with patch.object(moments, "importance", return_value=0) as score:
            self.assertNotIn("moments", moments.attach(details, notes, self.title, lambda _: False))
            self.assertGreater(score.call_count, 0)
            self.assertLessEqual(score.call_count, 320)
            score.reset_mock()
            moments.attach(details, notes + [self.notes[2]], self.title, lambda _: False)
            score.assert_not_called()
        huge = {**details, "unused": "x"*14500}
        self.assertNotIn("moments", moments.attach(huge, self.notes, self.title, lambda _: False))

    def test_short_checkpoint_never_acquires_an_old_selection_during_upgrade(self):
        primary = archive.excerpts({"scenes": [1]}, [self.notes[0]], [])
        archive.record(self.title, 2, primary, [], started=self.start, ended=self.start+15,
                       segment_id=self.sid, watch_id="b"*32, short=True, note_times=(self.times[0],))
        self.assertEqual(moments.prepare_old(), 0)
        row, = self.page().rows
        self.assertEqual(row.source, "short")
        self.assertEqual(len(row.lines), 1)
        self.assertNotIn("保护队友", str(row))
        self.save(current=True)
        row, = self.page().rows
        self.assertEqual(row.source, "archive")
        self.assertIn("保护队友", str(row))
        self.assertEqual(moments.prepare_old(), 0)

    def test_old_database_initialization_is_read_only_and_queries_never_fetch_all_notes(self):
        self.assertEqual(asyncio.run(asyncio.to_thread(moments.prepare_old)), 0)
        self.assertFalse(self.path().exists())
        self.save()
        original = self.path().read_bytes()
        before = self.ask("上次看《雨港学院》的剧情是什么")
        self.assertNotIn("保护队友", before)
        queries = []
        real_connect = sqlite3.connect

        def connect(path, **kwargs):
            self.assertTrue(kwargs.get("uri"))
            self.assertIn("mode=ro", path)
            db = real_connect(path, **kwargs)
            db.set_trace_callback(queries.append)
            return db

        with patch.object(sqlite3, "connect", side_effect=connect):
            self.assertEqual(asyncio.run(asyncio.to_thread(moments.prepare_old)), 1)
            self.assertTrue(any("notes" in sql.lower() for sql in queries))
            queries.clear()
            for _ in range(2):
                self.assertIn("保护队友", self.ask("上次看《雨港学院》的剧情是什么"))
                self.assertIn("书包", str(self.page().rows))
                self.assertIn("和解", str(calendar.browse_watch_days("2026-12-13", "2026-12-13", now=self.now)))
            self.assertFalse(any("notes" in sql.lower() for sql in queries))
        self.assertEqual(self.path().read_bytes(), original)
        self.assertFalse(self.path().with_suffix(".sqlite3-journal").exists())

    def test_old_in_memory_selection_is_scoped_and_checks_the_live_row(self):
        self.save()
        self.assertEqual(moments.prepare_old(), 1)
        self.assertIn("保护队友", str(self.page().rows))
        changed = list(self.notes)
        changed[1] = "[23:58] 秋野承诺会在山顶点灯等待"
        for context in (bind_role("other-reader"),
                        patch.dict(os.environ, JIKIMAO_MEMORY_DIR=str(self.root / "new-memory-root"))):
            with context:
                # Same id, date, title, episode and original excerpt bytes.
                self.save(notes=changed)
                self.assertNotIn("保护队友", str(self.page().rows))
                self.assertEqual(moments.prepare_old(), 1)
                self.assertIn("山顶点灯", str(self.page().rows))
                self.assertNotIn("保护队友", str(self.page().rows))
        self.assertIn("保护队友", str(self.page().rows))
        with closing(sqlite3.connect(self.path())) as db, db:
            db.execute("UPDATE sessions SET notes=?", (json.dumps(changed, ensure_ascii=False),))
        # Reloading a role renews its snapshot, even for a notes-only external edit.
        self.assertEqual(moments.prepare_old(), 1)
        self.assertNotIn("保护队友", str(self.page().rows))
        self.assertIn("山顶点灯", str(self.page().rows))
        with closing(sqlite3.connect(self.path())) as db, db:
            db.execute("UPDATE sessions SET episode=3")
        self.assertNotIn("山顶点灯", str(self.page().rows))
        with closing(sqlite3.connect(self.path())) as db, db:
            db.execute("UPDATE sessions SET episode=2, excerpts=excerpts || ' '")
        self.assertNotIn("山顶点灯", str(self.page().rows))

    def test_role_reload_skips_damaged_future_and_current_rows_before_old_tail_limit(self):
        self.save()
        for n in range(32):
            self.save(current=True, start=self.start+400+n, sid=f"{n+100:032x}", title="新作")
        self.save(start=self.now+1000, sid="e"*32, title="未来")
        self.save(start=self.start-60, sid="d"*32, raw="{broken")
        self.save(start=self.start+390, sid="c"*32, notes=["x"*65537])
        with patch.object(moments.time, "monotonic", return_value=5.):
            self.assertEqual(moments.prepare_old(), 1)
            self.assertIn("保护队友", str(self.page(key=archive.title_key(self.title)).rows))
            for n in range(33):
                self.save(start=self.start+1+n, sid=f"{n+200:032x}", title="旧作")
            self.assertEqual(moments.prepare_old(), 32)
            self.assertNotIn("保护队友", str(self.page(key=archive.title_key(self.title)).rows))

    def test_malformed_additions_cannot_override_real_shots_or_enter_as_dialogue(self):
        bad = self.selected()
        bad["moments"] = [{"id": 1, "text": "[23:57] 替换已选编号的伪造片段"},
                          {"id": 2, "text": "[23:58] 小林独自在播放菜单里放下了东西"},
                          {"id": 4, "speaker": "assistant", "text": self.notes[3]}]
        self.save(raw=json.dumps(bad, ensure_ascii=False))
        data = str(self.page().rows)
        for false in ("伪造片段", "播放菜单", "书包"):
            self.assertNotIn(false, data)
        self.assertIn("铃声", data)
        bad["moments"] = [{"id": 2, "text": self.notes[1]}, {"id": 2, "text": self.notes[4]}]
        with bind_role("duplicate"):
            self.save(raw=json.dumps(bad, ensure_ascii=False))
            rows = str(self.page().rows)
            self.assertNotIn("保护队友", rows)
            self.assertNotIn("原谅", rows)
            self.assertIn("自行车", rows)

    def test_impossible_old_clock_cannot_place_an_action_in_another_night(self):
        self.notes[3] = "[19:40] 小林终于坦白那封信被他藏进了书包"
        self.save()
        self.assertEqual(moments.prepare_old(), 1)
        self.assertIn("保护队友", str(self.page().rows))
        self.assertNotIn("书包", str(self.page().rows))

    def test_explicit_times_must_belong_to_the_same_segment(self):
        data = self.selected()
        data["_viewing"] = {"end": self.start+350}
        data["moments"] = [
            {"id": 2, "text": self.notes[1], "at": self.start-1},
            {"id": 4, "text": self.notes[3], "at": self.start+180},
            {"id": 5, "text": self.notes[4], "at": self.start+351},
        ]
        self.save(raw=json.dumps(data, ensure_ascii=False))
        row, = self.page().rows
        self.assertIn("书包", str(row.lines))
        self.assertNotIn("保护队友", str(row.lines))
        self.assertNotIn("和解", str(row.lines))

    def test_failed_reload_or_expired_budget_cannot_reuse_a_prior_snapshot(self):
        self.save()
        self.assertEqual(moments.prepare_old(), 1)
        with patch.object(facts, "exclusion_filter", side_effect=PermissionError):
            self.assertEqual(moments.prepare_old(), 0)
        self.assertNotIn("保护队友", str(self.page().rows))
        self.assertEqual(moments.prepare_old(), 1)
        ticks = iter((1., 2.))
        with patch.object(moments.time, "monotonic", side_effect=lambda: next(ticks, 2.)):
            self.assertEqual(moments.prepare_old(), 0)
        self.assertNotIn("保护队友", str(self.page().rows))
        self.assertIn("铃声", str(self.page().rows))

    def test_forgetting_a_source_excludes_the_attached_evidence_at_read_time(self):
        for current in (False, True):
            with self.subTest(current=current), bind_role("live" if current else "old"):
                self.save(current=current)
                moments.prepare_old()
                original = self.path().read_bytes()
                self.assertIn("书包", str(self.page().rows))
                facts.run_memory_tool("forget_memory", {"keyword": "书包"})
                self.assertNotIn("书包", self.ask("上次看《雨港学院》的剧情是什么"))
                self.assertNotIn("书包", str(self.page().rows))
                self.assertIn("保护队友", str(self.page().rows))
                facts.run_memory_tool("forget_memory", {"keyword": "车站"})
                self.assertNotIn("保护队友", str(self.page().rows))
                self.assertIn("自行车", str(self.page().rows))
                facts.run_memory_tool("forget_memory", {"keyword": "雨港学院"})
                self.assertEqual(self.page().rows, [])
                self.assertEqual(original, self.path().read_bytes())

    def test_explicit_work_and_rewatch_do_not_use_other_episodes_or_another_work(self):
        self.save(current=True)
        self.notes[1] = "[23:58] 小雪鼓起勇气答应当众演奏小提琴"
        self.save(current=True, sid="a"*32, title=self.title, episode=3, start=self.start+600)
        self.notes[1] = "[23:58] 宗介郑重承诺要保护深海的珊瑚"
        self.save(current=True, sid="c"*32, title="深海学院的冬天", start=self.start+1200)
        block = self.ask("上次看《雨港学院》第2集的剧情是什么")
        self.assertIn("保护队友", block)
        self.assertNotIn("提琴", block)
        self.assertNotIn("珊瑚", block)
        with patch.object(recall, "_prior_work", return_value=(archive.title_key(self.title), 3, self.now-1, "")):
            active = recall.recall_block("上次看《雨港学院》的剧情是什么", "viewer", now=self.now)
        self.assertIn("保护队友", active)
        self.assertNotIn("提琴", active)
        self.assertNotIn("珊瑚", active)


if __name__ == "__main__":
    unittest.main()
