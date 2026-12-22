"""Ordered bilingual settings stay local to each role and each conversation turn."""
import asyncio
from contextlib import ExitStack
from itertools import permutations
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

from fastapi import FastAPI
import httpx

from jikimao_server import conversation_language as language, owner_identity as identity
from jikimao_server.jikimao_api import init_jikimao_api_routes
from jikimao_server.memory_scope import bind_role


TAGS = {"en": "【英】", "zh": "【中】", "ja": "【日】", "ko": "【韩】"}
PAIRS = {f"{a}-{b}": (a, b) for a, b in permutations(TAGS, 2)}
LEGACY_RULES = (
    "逐句按【日】自然简短的日语。【中】对应的简体中文翻译。的格式交替输出。"
    "会話の形式は過去ログや入力言語に関係なく毎回同じ。必要なら表情タグ一つ、その後に"
    "【日】日本語の台詞を一行、改行して【中】同じ台詞の自然な簡体字訳を一行。"
    "長い時もこの順に短い二行を繰り返す。必ず翻訳を完了する。"
)


class PairSettingsTests(IsolatedAsyncioTestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(TemporaryDirectory()))
        stack.enter_context(patch.dict(os.environ, {
            "JIKIMAO_MEMORY_DIR": str(self.root), "JIKIMAO_PORTABLE": "1",
        }))
        stack.enter_context(patch.object(identity, "_role_addresses", {}))

    def test_prompt_replaces_both_legacy_instructions_in_either_order(self):
        prompt = "Grok-chan\n" + LEGACY_RULES + "\nKeep your tools private."
        self.assertEqual(language.LANG_TAGS, TAGS)
        self.assertEqual(language.reply_prompt(prompt, "default"), prompt)
        for code in ("default", *TAGS):
            self.assertIsNone(language.language_pair(code))
            self.assertEqual(language.primary_language(code), code)
        for code, (first, second) in PAIRS.items():
            with self.subTest(code=code):
                self.assertEqual(language.language_pair(code), (first, second))
                self.assertEqual(language.primary_language(code), first)
                result = language.reply_prompt(prompt, code)
                self.assertIn("Grok-chan", result)
                self.assertIn("Keep your tools private.", result)
                self.assertIn("[silent]", result)
                self.assertIn("expression tag", result)
                if "ja" not in (first, second):
                    self.assertNotIn("Japanese", result)
                    self.assertNotIn("【日】", result)
                self.assertNotIn("逐句按", result)
                self.assertNotIn("会話の形式", result)
                markers = [line[:3] for line in result.splitlines() if line[:3] in TAGS.values()]
                self.assertEqual(markers, [TAGS[first], TAGS[second]])

    def test_new_and_legacy_formats_do_not_conflict_when_changing_language(self):
        prompt = f"Profile\n{language.DEFAULT_REPLY_RULE}\n{LEGACY_RULES}\nProtect the user's privacy."
        for code in (*TAGS, *PAIRS):
            with self.subTest(code=code):
                result = language.reply_prompt(prompt, code)
                self.assertIn("Protect the user's privacy.", result)
                self.assertNotIn("会話の形式", result)
                self.assertNotIn("逐句按", result)
                expected = PAIRS.get(code, ())
                for name, tag in TAGS.items():
                    self.assertEqual(result.count(tag), int(name in expected))
                if "ja" not in code:
                    self.assertNotIn("Japanese", result)
        self.assertEqual(language.reply_prompt(prompt, "default"), prompt)

    async def test_api_accepts_all_twelve_pairs_and_rejects_invalid_or_stale_requests(self):
        role = "second"
        cache = SimpleNamespace(
            character_config=SimpleNamespace(conf_uid=role),
            studio=SimpleNamespace(active=role, lock=asyncio.Lock()),
        )
        app = FastAPI()
        app.include_router(init_jikimao_api_routes(cache))
        url = "/api/jkm/conversation-language"
        path = self.root / "roles" / role / "conversation_language.local.json"
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://fixture") as api:
            for code in PAIRS:
                body = {"role_id": role, "language": code}
                self.assertEqual((await api.post(url, json=body)).json(), body)
                self.assertEqual((await api.get(url)).json(), body)
                self.assertEqual(json.loads(path.read_bytes()), {"language": code})
            saved = path.read_bytes()
            for invalid in ("en-en", "ja-ja", "ko-ko", "zh-zh", "en-fr", "ja-en-zh", "default-ja", "zh_en"):
                request = {"role_id": role, "language": invalid}
                self.assertEqual((await api.post(url, json=request)).status_code, 422)
            cache.studio.active = cache.character_config.conf_uid = "third"
            self.assertEqual((await api.get(url)).json(), {"language": "default", "role_id": "third"})
            stale = {"role_id": role, "language": "en-ja"}
            self.assertEqual((await api.post(url, json=stale)).status_code, 409)
            self.assertEqual(path.read_bytes(), saved)
            self.assertFalse((self.root / path.name).exists())

    async def test_primary_language_controls_only_unspecified_names_and_stays_pinned(self):
        expected = {"en": "Master", "ja": "ご主人様", "zh": "ご主人様", "ko": "주인님"}
        for code, (first, _) in PAIRS.items():
            language.save_language(language.ConversationLanguage(language=code))
            self.assertEqual(identity.owner_address().identity.address_as, expected[first])
        self.assertFalse(identity._path().exists())
        with bind_role("second"):
            language.save_language(language.ConversationLanguage(language="en-ko"))
        with language.language_turn("second"):
            language.save_language(language.ConversationLanguage(language="ko-en"))
            self.assertEqual(await asyncio.to_thread(language.current_language), "en-ko")
            self.assertEqual(identity.owner_address().identity.address_as, "Master")
        self.assertEqual(identity.owner_address("second").identity.address_as, "주인님")
        identity.save_identity(identity.OwnerIdentity(address_as="Jin"))
        identity.publish_role_addresses({"second": "Captain"})
        self.assertEqual(identity.owner_address("second").identity.address_as, "Captain")
        self.assertEqual(identity.owner_address().identity.address_as, "Jin")
