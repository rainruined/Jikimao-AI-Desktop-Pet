"""Synthetic Markdown, ASGI and role switching only. Never use personal files."""
import asyncio
from contextlib import ExitStack
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import threading
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

from fastapi import FastAPI
import httpx

from jikimao_server import jikimao_memory as memory, memory_cards_api as cards
from jikimao_server.desktop_session import DesktopSession
from jikimao_server.memory_scope import DEFAULT_ROLE, bind_role, current_role, facts_path


class MemoryCardTests(IsolatedAsyncioTestCase):
    route = "/api/jkm/memory/cards"
    uid = "fixture_2"

    async def asyncSetUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(TemporaryDirectory()))
        stack.enter_context(patch.dict(os.environ, {
            "JIKIMAO_MEMORY_DIR": str(self.root), "JIKIMAO_MEMORY_FILE": "",
            "JIKIMAO_HISTORY_DIR": str(self.root / "history"),
        }))
        self.studio = SimpleNamespace(active=self.uid, lock=asyncio.Lock())
        self.cache = SimpleNamespace(studio=self.studio, character_config=SimpleNamespace(conf_uid=self.uid))
        self.headers = {"X-Jikimao-Desktop": "fixture"}
        app = FastAPI()
        app.include_router(cards.memory_card_routes(self.cache))
        app.add_middleware(DesktopSession, secret="fixture")
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://local.test")
        self.addAsyncCleanup(self.client.aclose)
        with bind_role(self.uid):
            self.path = facts_path()

    async def get(self, role=None):
        return await self.client.get(self.route, params={"role_id": role or self.uid}, headers=self.headers)

    async def add(self, text="喜欢蓝色", tier="profile", **extra):
        body = {"role_id": self.uid, "tier": tier, "text": text, **extra}
        return await self.client.post(self.route, headers=self.headers, json=body)

    async def archive(self, text="喜欢蓝色", tier="profile", **extra):
        body = {"role_id": self.uid, "tier": tier, "text": text, **extra}
        return await self.client.post(self.route + "/archive", headers=self.headers, json=body)

    def put(self, data):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_bytes(data if isinstance(data, bytes) else data.encode("utf-8"))

    async def test_requires_desktop_token_middleware_and_studio(self):
        for headers in ({}, {"X-Jikimao-Desktop": "other"}):
            for method in ("GET", "POST"):
                r = await self.client.request(method, self.route, headers=headers)
                self.assertEqual(r.status_code, 403)
        unguarded = FastAPI()
        unguarded.include_router(cards.memory_card_routes(self.cache))
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=unguarded), base_url="http://local.test") as client:
            r = await client.get(self.route, params={"role_id": self.uid}, headers=self.headers)
            self.assertEqual(r.status_code, 403)
        self.cache.studio = None
        self.assertEqual((await self.add()).status_code, 403)
        self.assertEqual((await self.get()).status_code, 403)
        self.assertFalse(self.path.exists())

    async def test_empty_view_does_not_create_memory_or_fall_back_to_default(self):
        with bind_role(DEFAULT_ROLE):
            memory.add_fact("另一个角色不应显示的记录")
        r = await self.get()
        self.assertEqual(r.json(), {"role_id": self.uid, "cards": [], "truncated": False})
        self.assertEqual(r.headers["cache-control"], "private, no-store")
        self.assertFalse(self.path.parent.exists())
        self.assertEqual((await self.get(DEFAULT_ROLE)).status_code, 409)
        self.assertEqual((await self.add(role_id=DEFAULT_ROLE)).status_code, 409)
        self.assertFalse(self.path.exists())

    async def test_three_tiers_are_real_persistent_role_memories_and_no_tags(self):
        for tier, text in (("core", "不喜欢香菜"), ("profile", "喜欢蓝色"), ("recent", "明天去爬山")):
            r = await self.add(text, tier)
            self.assertEqual(r.json(), {"role_id": self.uid, "tier": tier, "added": True})
            self.assertEqual(r.headers["cache-control"], "private, no-store")
            with bind_role(self.uid):
                self.assertEqual(memory.load_sections()[tier][-1][1], text)
                self.assertIn(text, memory._snapshot()[0][tier][-1])
        self.assertEqual((await self.get()).json()["cards"], [
            {"tier": "core", "text": "不喜欢香菜"}, {"tier": "profile", "text": "喜欢蓝色"},
            {"tier": "recent", "text": "明天去爬山"},
        ])
        self.assertEqual(current_role(), DEFAULT_ROLE)
        self.assertFalse(facts_path().exists())

    async def test_archive_secrets_and_internal_notes_are_not_exposed_or_revived(self):
        self.put("# 主人的事\n## 核心记忆\n- [手写] 喜欢细雨\n- [私人备注] 不展示\n"
                 "- [私人备注 / 忘记=窗] 不应显示的线索\n- [密码是样本] 留空\n"
                 "- [private] 不对外的事情\n- （别人的声音）附近的谈话\n- （別人的聲音）访客原话\n"
                 "- [stranger] 不应显示的发言\n- [guest] 另一段\n- 用户: 我的原话\n- 极其猫：完整回复\n"
                 "- [2024 / 归档 2026-01-01] 手工移回的旧话\n"
                 "- 【桌宠上一条回复】句子\n- [2026] 账号验证码 000000\n"
                 "- 喜欢听茶会的声音\n- 住址放在 C:\\Folder\\list.txt\n"
                 "## 近期动态\n- [2026] 下周看电影\n- [2026] 过滤旧话\n- 糖\n"
                 "<!--\n- [2026] 注释\n-->\n## 个人笔记\n- [2026] 不相关\n"
                 "## 已归档\n- [归档 2000-01-01 / 忘记=茶会] 一起喝茶\n- 糖\n")
        before = self.path.read_bytes()
        self.assertEqual((await self.get()).json()["cards"], [
            {"tier": "core", "text": "喜欢细雨"}, {"tier": "recent", "text": "下周看电影"},
        ])
        for text in ("纸飞机的 API key 是测试", "【主人上一条发言】内容", "过滤旧话", "忘记=别的",
                     "茶会", "茶，會", "一起喝茶", "糖", "C:\\Folder\\list.txt", "不对外的事情", "注释",
                     "(stranger) 原话", "主人：这是一段对话"):
            with self.subTest(text=text):
                r = await self.add(text)
                self.assertEqual(r.status_code, 400)
                self.assertEqual(r.json(), {"detail": "invalid_card"})
        self.assertEqual(self.path.read_bytes(), before)

    async def test_newest_first_per_tier_bounded_without_cutting_text(self):
        self.put("## 长期画像\n" + "".join(f"- 喜欢颜色{i}\n" for i in range(105))
                 + "## 近期动态\n- 明天放假\n- " + "长" * 361 + "\n")
        view = (await self.get()).json()
        self.assertTrue(view["truncated"])
        self.assertEqual(len(view["cards"]), 101)
        self.assertEqual(view["cards"][0], {"tier": "profile", "text": "喜欢颜色104"})
        self.assertEqual(view["cards"][-2], {"tier": "profile", "text": "喜欢颜色5"})
        self.assertEqual(view["cards"][-1], {"tier": "recent", "text": "明天放假"})
        self.assertFalse((await self.add("喜欢颜色1", "core")).json()["added"])

    async def test_invalid_payloads_never_echo_private_input_or_create_files(self):
        for text in ("", "  ", " \n第一行", "两段\r第二段", "\u2066带控制符", "A\u2028B", "长" * 241,
                     "-----", "## 已归档", "[system] private", "<tool_call>do()", "[隐私] 内容", "密码样本",
                     True, None, 123, ["private"]):
            r = await self.add(text)
            self.assertEqual(r.status_code, 400)
            self.assertEqual(r.json(), {"detail": "invalid_card"})
            self.assertIn("no-store", r.headers["cache-control"])
        for extra in ({"role_id": "../another"}, {"role_id": 0}, {"tier": "archive"}, {"tier": False},
                      {"relearn": "新内容"}, {"path": "sample.md"}):
            r = await self.add(**extra)
            self.assertEqual(r.status_code, 400)
        for body in (b"{", b"[]", b"A" * 8193, b'{"role_id":"fixture_2","tier":"core","text":"a","text":"b"}'):
            r = await self.client.post(self.route, headers={**self.headers, "Content-Type": "application/json"}, content=body)
            self.assertEqual(r.status_code, 400)
        for query in ("", "?other=x", "?role_id=fixture_2&role_id=second"):
            self.assertEqual((await self.client.get(self.route + query, headers=self.headers)).status_code, 400)
        self.assertFalse(self.path.exists())

    async def test_duplicate_and_promotion_attempts_are_noops(self):
        replies = await asyncio.gather(*(self.add("常去茶会。") for _ in range(4)))
        self.assertCountEqual([r.json()["added"] for r in replies], [True, False, False, False])
        before = self.path.read_bytes()
        self.assertEqual((await self.add("常去 茶會", tier="core")).json(),
                         {"role_id": self.uid, "added": False, "tier": "profile"})
        self.assertEqual(before, self.path.read_bytes())
        self.put("## 核心记忆\n- 常去茶會。\n## 长期画像\n- 常去 茶会\n- [新写] 常去茶会！")
        self.assertEqual((await self.get()).json()["cards"], [{"tier": "core", "text": "常去茶會。"}])

    async def test_splice_preserves_handwritten_content_bom_and_line_breaks(self):
        for ending in ("\r\n", "\n"):
            original = ending.join(("\ufeff# 主人的事", "<!-- 覆盖笔记会丢失 -->", "## 长期画像",
                                    "- [2023] 先有的事情", "", "有意保留的内容", "## 已归档", "- 旧记录"))
            self.put(original)
            self.assertTrue((await self.add("桌面颜色为蓝色")).json()["added"])
            updated = self.path.read_bytes().decode("utf-8")
            self.assertEqual(re.sub(r"- \[[0-9 :\-]+\] 桌面颜色为蓝色" + ending, "", updated), original)
            self.assertEqual((await self.get()).json()["cards"][0], {"tier": "profile", "text": "桌面颜色为蓝色"})

    async def test_flat_legacy_and_missing_final_newline(self):
        for original in ("- 原有的事", "## 近期动态\n- 已有计划", "## 近期动态", "# 未整理的笔记\n正文"):
            self.put(original)
            r = await self.add("下周六旅行", "recent")
            self.assertTrue(r.json()["added"])
            self.assertTrue(self.path.read_bytes().startswith(original.encode()))
            with bind_role(self.uid):
                self.assertEqual(memory.load_sections()["recent"][-1][1], "下周六旅行")

    async def test_hidden_examples_and_repeated_titles_never_steal_an_insertion(self):
        self.put("## 长期画像\r\n- 可见的事实\n~~~~md\n- 示例 ~~~\n- 示例二\n~~~~\n"
                 "## 已归档\n# 主人的事\n- 不可见的内容\n")
        self.assertTrue((await self.add()).json()["added"])
        self.assertEqual([r["text"] for r in (await self.get()).json()["cards"]], ["喜欢蓝色", "可见的事实"])
        with bind_role(self.uid):
            self.assertEqual(memory.load_sections()["archive"], [("", "不可见的内容")])
        for prefix in ("<!--", "~~~md", "\x60\x60\x60"):
            self.put(prefix + "\n## 长期画像\n- 别写进注释")
            before = self.path.read_bytes()
            self.assertFalse((await self.get()).json()["cards"])
            self.assertEqual((await self.add()).status_code, 503)
            self.assertEqual(self.path.read_bytes(), before)

    async def test_changes_during_read_or_wait_do_not_cross_role(self):
        self.put("- 不应跨角色")
        before = self.path.read_bytes()
        def change():
            self.studio.active = self.cache.character_config.conf_uid = "other"
            return {"profile": [("", "不应跨角色")], "core": [], "recent": [], "archive": []}
        with patch.object(memory, "load_sections", side_effect=change):
            r = await self.get()
            self.assertEqual(r.status_code, 409)
            self.assertNotIn("不应跨角色", r.text)
        self.studio.active = self.cache.character_config.conf_uid = self.uid
        async with self.studio.lock:
            task = asyncio.create_task(self.add())
            await asyncio.sleep(0)
            self.assertFalse(task.done())
            change()
        self.assertEqual((await task).status_code, 409)
        self.assertEqual(self.path.read_bytes(), before)
        with bind_role("other"):
            self.assertFalse(facts_path().exists())

    async def test_file_failures_disclose_nothing_and_never_overwrite(self):
        for corrupt in (b"\xff\xfe", b"x" * (cards._MAX_FILE + 1)):
            self.put(corrupt)
            for response in (await self.add(), await self.get()):
                self.assertEqual(response.status_code, 503)
                self.assertEqual(response.json(), {"detail": "unavailable"})
            self.assertEqual(self.path.read_bytes(), corrupt)
        self.put("- 仅有一条")
        original = self.path.read_bytes()
        with patch.object(cards.os, "replace", side_effect=OSError("private path")):
            response = await self.add()
            self.assertEqual(response.status_code, 503)
            self.assertNotIn("private", response.text)
        self.assertEqual(self.path.read_bytes(), original)
        self.assertFalse(list(self.path.parent.glob(".jkm-*")))

    async def test_external_edits_win_under_file_lock(self):
        self.put("- 打开前")
        original = cards._replace
        def edit(*args):
            self.put("- 新的手写内容")
            original(*args)
        with patch.object(cards, "_replace", side_effect=edit):
            self.assertEqual((await self.add()).status_code, 503)
        self.assertEqual(self.path.read_bytes(), "- 新的手写内容".encode())

    async def test_linked_files_are_never_read_or_replaced(self):
        self.put("- 另一个角色的记忆")
        try:
            os.link(self.path, self.root / "other.md")
        except OSError:
            self.skipTest("The test volume does not support hard links")
        for r in (await self.get(), await self.add()):
            self.assertEqual(r.status_code, 503)
            self.assertEqual(r.json(), {"detail": "unavailable"})
        self.assertEqual(self.path.read_bytes(), "- 另一个角色的记忆".encode())

    async def test_client_disconnect_keeps_role_locked_until_commit_finishes(self):
        started, finish = threading.Event(), threading.Event()
        save = cards._save
        def write(*args):
            started.set()
            if not finish.wait(timeout=5):
                raise TimeoutError
            return save(*args)
        with patch.object(cards, "_save", side_effect=write):
            task = asyncio.create_task(self.add())
            try:
                self.assertTrue(await asyncio.to_thread(started.wait, 3))
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task
                self.assertTrue(self.studio.lock.locked())
            finally:
                finish.set()
            async with self.studio.lock:
                self.assertTrue(self.path.exists())
            self.assertFalse((await self.add()).json()["added"])

    async def test_archive_exactly_one_card_and_prevent_replay(self):
        await self.add("喜欢杏仁茶", "core")
        await self.add("喜欢杏仁糖")
        await self.add("周三要去茶会", "recent")
        with bind_role(self.uid):
            original = memory.load_sections()
            self.assertIn("喜欢杏仁茶", memory.memory_block())
        r = await self.archive("喜欢杏仁茶", "core")
        self.assertEqual(r.json(), {"role_id": self.uid, "tier": "core", "archived": True})
        self.assertEqual(r.headers["cache-control"], "private, no-store")
        with bind_role(self.uid):
            original["archive"].append(original["core"].pop())
            self.assertEqual(memory.load_sections(), original)
            self.assertNotIn("喜欢杏仁茶", memory.memory_block())
            self.assertTrue(memory.exclusion_filter()("以前说过喜欢杏仁茶。"))
            self.assertFalse(memory.exclusion_filter()("喜欢杏仁糖"))
            self.assertEqual(memory.add_fact("喜欢杏仁茶", relearn=""), (False, "archived"))
        self.assertEqual([c["text"] for c in (await self.get()).json()["cards"]],
                         ["喜欢杏仁糖", "周三要去茶会"])
        before = self.path.read_bytes()
        self.assertEqual((await self.archive("喜欢杏仁茶", "core")).status_code, 409)
        self.assertEqual((await self.add("喜欢杏仁茶", "recent")).status_code, 400)
        self.assertEqual(self.path.read_bytes(), before)

    async def test_archive_rejects_stale_hidden_ambiguous_or_overlapping_cards(self):
        for source, text, tier in (
            ("- 喜欢蓝色", "喜欢藍色", "profile"),
            ("- 喜欢蓝色", " 喜欢蓝色", "profile"),
            ("- 喜欢蓝色", "喜欢蓝色", "core"),
            ("- 喜欢蓝色", "喜欢蓝", "profile"),
            ("- 常去茶会\n- 以前常去 茶會散步", "常去茶会", "profile"),
            ("- 喜欢蓝色\n## 近期动态\n- [private] 喜欢蓝色的书", "喜欢蓝色", "profile"),
            ("- 喜欢蓝色\n- 喜欢蓝色", "喜欢蓝色", "profile"),
            ("- [private] 喜欢蓝色", "喜欢蓝色", "profile"),
            ("## 其它\n- 喜欢蓝色", "喜欢蓝色", "profile"),
            ("- 喜欢蓝色\n## 已归档\n- [过滤旧话 / 忘记=蓝色] 蓝色", "喜欢蓝色", "profile"),
            ("- 喜欢蓝色\n" + "".join(f"- 最近的事{i}\n" for i in range(100)), "喜欢蓝色", "profile"),
            ("- 喜欢蓝色\n  这是一条手写的换行注释", "喜欢蓝色", "profile"),
            ("- 茶。会", "茶。会", "profile"),
        ):
            with self.subTest(text=text, tier=tier):
                self.put(source)
                r = await self.archive(text, tier)
                self.assertEqual(r.status_code, 409)
                self.assertEqual(r.json(), {"detail": "card_conflict"})
                self.assertEqual(self.path.read_bytes(), source.encode())

    async def test_archive_moves_original_bytes_before_or_after_existing_archive(self):
        row = "- [手写]  喜欢蓝色  \r\n"
        old = "## 已归档\r\n- [2025] 旧的事实\r\n"
        current = "## 长期画像\n- 另一条记录\n" + row + "\r\n  笔记正文\n"
        for sections in (old + current, current + old):
            source = "\ufeff# 主人的事\r\n<!-- 自己写的东西 -->\n" + sections
            self.put(source)
            r = await self.archive()
            self.assertEqual(r.status_code, 200)
            expected = source.replace(row, "").replace(old, old + row)
            self.assertEqual(self.path.read_bytes(), expected.encode())
            with bind_role(self.uid):
                self.assertEqual(memory.load_sections()["archive"][-1], ("手写", "喜欢蓝色"))

    async def test_archiving_flat_legacy_entry_up_to_visible_limit_is_serialized(self):
        fact = "长" * 360
        self.put("- " + fact)
        responses = await asyncio.gather(self.archive(fact), self.archive(fact))
        self.assertCountEqual([r.status_code for r in responses], [200, 409])
        self.assertFalse((await self.get()).json()["cards"])
        with bind_role(self.uid):
            self.assertEqual(memory.load_sections()["archive"], [("", fact)])
        self.assertEqual((await self.archive(fact + "字")).status_code, 400)

    async def test_adding_and_archiving_around_handwritten_paragraphs_keeps_notes_together(self):
        before = ("## 长期画像\n- 旧的事实\n  不能拆开的段落\n"
                  "## 已归档\n- 归档内容\n  归档里的笔记")
        self.put(before)
        self.assertEqual((await self.add()).status_code, 200)
        self.assertTrue(self.path.read_bytes().startswith(before.encode()))
        self.assertEqual((await self.archive()).status_code, 200)
        self.assertTrue(self.path.read_bytes().startswith(before.encode()))
        with bind_role(self.uid):
            self.assertEqual(memory.load_sections()["profile"], [("", "旧的事实")])
            self.assertEqual([v for _, v in memory.load_sections()["archive"]], ["归档内容", "喜欢蓝色"])

    async def test_archive_bound_to_authenticated_current_role_and_strict_payload(self):
        self.put("- 喜欢蓝色")
        r = await self.client.post(self.route + "/archive", json={"role_id": self.uid})
        self.assertEqual(r.status_code, 403)
        for invalid in ({"tier": "archive"}, {"keyword": "喜欢"}, {"text": "两行\n内容"}):
            self.assertEqual((await self.archive(**invalid)).status_code, 400)
        self.assertEqual((await self.archive(role_id=DEFAULT_ROLE)).json(), {"detail": "role_changed"})
        async with self.studio.lock:
            task = asyncio.create_task(self.archive())
            await asyncio.sleep(0)
            self.studio.active = self.cache.character_config.conf_uid = "other"
        self.assertEqual((await task).json(), {"detail": "role_changed"})
        self.assertEqual(self.path.read_bytes(), "- 喜欢蓝色".encode())
