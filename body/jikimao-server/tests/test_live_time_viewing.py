"""Exercise the conversation request that the chat model would actually receive."""
from contextlib import ExitStack
from datetime import datetime, timedelta
import inspect
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace as Obj
from unittest import IsolatedAsyncioTestCase
from unittest.mock import Mock, patch

from jikimao_server import chat_history_manager as history, watch_recall, turn_recall
from jikimao_server.agent.agents.basic_memory_agent import BasicMemoryAgent
from jikimao_server.agent.input_types import BatchInput, TextData, TextSource, ImageData, ImageSource
from jikimao_server.memory_scope import current_role
from jikimao_server.owner_identity import DEFAULT_ADDRESS, OwnerIdentity, save_identity


class TimeAndViewing(IsolatedAsyncioTestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        stack.enter_context(patch.dict(os.environ, {
            "JIKIMAO_MEMORY_DIR": str(root / "notes"), "JIKIMAO_HISTORY_DIR": str(root / "history"),
            "JIKIMAO_MEMORY_FILE": "", "JIKIMAO_ANIME_MEMORY_FILE": "",
        }))
        self.role = current_role()
        self.uid = history.create_new_history(self.role)
        self.owner = "上次看过的猫咪街角"
        history.store_message(self.role, self.uid, "human", self.owner)
        self.sent = []

        async def send(messages, system):
            self.sent.append((messages, system))
            yield "ok"
        self.agent = BasicMemoryAgent(llm=Obj(chat_completion=send), system="persona", live2d_model=Mock())
        self.chat = inspect.unwrap(self.agent.chat)

    async def ask(self, query, *, source=TextSource.INPUT, images=None, **attrs):
        ref = (self.role, self.uid, history.store_message(self.role, self.uid, "human", query))
        batch = BatchInput([TextData(source, query)], images=images, metadata={"_message_ref": ref, **attrs})
        self.assertEqual([x async for x in self.chat(batch)], ["ok"])
        return json.dumps(self.sent[-1], ensure_ascii=False)

    async def test_archive_question_has_no_current_screen_or_ordinary_history(self):
        photo = ImageData(ImageSource.SCREEN, "data:image/jpeg;base64,not-a-past-scene", "image/jpeg")
        with patch.object(watch_recall, "recall_block", return_value="【共同观看回忆】往日赛场") as archive:
            out = await self.ask("上周我们一起看了什么番？", images=[photo])
            archive.assert_called_once()
            self.assertIn("往日赛场", out)
            self.assertIn("【本机时间】", out)
            self.assertEqual(self.sent[-1][1], self.agent._base_system)
            for unrelated in (self.owner, "not-a-past-scene", "provided images"):
                self.assertNotIn(unrelated, out)
        for record in (str(self.agent._memory), str(history.get_history(self.role, self.uid))):
            self.assertNotIn("往日赛场", record)
            self.assertNotIn("【本机时间】", record)

    async def test_address_is_dynamic_for_first_chat_recall_and_proactive_turns(self):
        with patch.dict(os.environ, JIKIMAO_PORTABLE="1"):
            await self.ask("午安。")
            self.assertIn(DEFAULT_ADDRESS, self.sent[-1][1])
            save_identity(OwnerIdentity(address_as="船长"))
            with patch.object(watch_recall, "recall_block", return_value="过去的场景"):
                await self.ask("上周我们一起看了什么番？")
                self.assertIn("船长", self.sent[-1][1])
                self.assertNotIn(DEFAULT_ADDRESS, self.sent[-1][1])
                self.assertNotIn(self.owner, str(self.sent[-1]))
            await self.ask("一起看", proactive_speak=True)
            self.assertIn("船长", self.sent[-1][1])
            await self.ask("你好。", speaker="stranger")
            self.assertNotIn("船长", self.sent[-1][1])

    async def test_automatic_clipboard_and_stranger_questions_cannot_search_dates(self):
        with patch.object(watch_recall, "recall_block") as archive:
            for attrs in ({"proactive_speak": True}, {"speaker": "stranger"},
                          {"skip_memory": True}, {"source": TextSource.CLIPBOARD}):
                out = await self.ask("上周我们一起看了什么番？", **attrs)
                self.assertIn("【本机时间】", out)
            archive.assert_not_called()

    async def test_failed_archive_leaves_a_gap_and_does_not_retrieve_other_conversations(self):
        with patch.object(watch_recall, "recall_block", side_effect=OSError("secret marker")):
            out = await self.ask("昨天一起看了什么动画？")
        self.assertIn("不确定", out)
        self.assertNotIn(self.owner, out)
        self.assertNotIn("secret marker", out)

    async def test_yesterday_is_the_previous_local_date_in_one_frozen_turn(self):
        now = datetime(2026, 1, 1, 0, 5, 0)
        with patch.object(watch_recall, "recall_block", return_value="archive") as archive:
            got = turn_recall.prepare_recall([], "昨天我们一起看了什么番？", ref=None, scope=None,
                    brief=True, allow_history=True, now=now.timestamp())
        self.assertEqual(got.focus, "watch")
        self.assertIn("2026-01-01", got.clock)
        self.assertIn((now - timedelta(days=1)).strftime("%Y-%m-%d"), got.clock)
        self.assertEqual(archive.call_args.kwargs["now"], now.timestamp())
