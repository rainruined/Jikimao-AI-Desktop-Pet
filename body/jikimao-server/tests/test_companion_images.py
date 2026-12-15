"""Exercise both image protocols offline, without personal data or real credentials."""
import asyncio
import base64
from contextlib import ExitStack
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import httpx

from jikimao_server import companion_images as images
from jikimao_server.memory_scope import DEFAULT_ROLE, bind_role
from jikimao_server.model_policy import DEFAULT_PROXY, GEMINI_API, XAI_API


_PNG = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
_CLIENT = httpx.AsyncClient


def native(data=_PNG, mime="image/png"):
    return {"candidates": [{"content": {"parts": [
        {"thought": True, "inlineData": {"mimeType": mime, "data": "ignore-me"}},
        {"text": "ignored"},
        {"inlineData": {"mimeType": mime, "data": data}},
    ]}}]}


def proxy(url):
    return {"choices": [{"message": {"images": [{"image_url": {"url": url}}]}}]}


class PictureTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.gallery = Path(stack.enter_context(tempfile.TemporaryDirectory())) / "gallery"
        stack.enter_context(patch.object(images, "GALLERY_DIR", self.gallery))
        self.calls = []
        self.reply = lambda: httpx.Response(200, json=native())

        def handler(request):
            self.calls.append(request)
            return self.reply()

        def client(**kwargs):
            self.assertIs(kwargs.get("follow_redirects"), False)
            self.assertIs(kwargs.get("trust_env"), False)
            return _CLIENT(transport=httpx.MockTransport(handler), **kwargs)

        stack.enter_context(patch.object(images.httpx, "AsyncClient", side_effect=client))

    async def render(self, base_url=GEMINI_API, **args):
        return await images.generate_image(
            args.pop("prompt", "一朵云"), base_url=base_url, api_key=args.pop("api_key", "stub"), **args
        )

    async def test_gemini_sends_only_the_current_prompt_and_returns_gallery_filename(self):
        result = await self.render(GEMINI_API + "/")
        req, = self.calls
        self.assertEqual(req.method, "POST")
        self.assertEqual(
            str(req.url),
            "https://generativelanguage.googleapis.com/v1beta/models/gemini-3.1-flash-image:generateContent",
        )
        self.assertEqual(req.headers["x-goog-api-key"], "stub")
        self.assertNotIn("authorization", req.headers)
        self.assertEqual(json.loads(req.content), {
            "contents": [{"role": "user", "parts": [{"text": "一朵云"}]}],
            "generationConfig": {"responseModalities": ["TEXT", "IMAGE"]},
        })
        file, = images.gallery_files()
        self.assertEqual(file.read_bytes(), base64.b64decode(_PNG))
        self.assertTrue(file.name.isascii())
        self.assertEqual(file.suffix, ".png")
        self.assertEqual(images.image_name_from_result(result), file.name)
        self.assertIn(file.name, images.show_last_image())
        self.assertNotIn(str(self.gallery), result)

    async def test_proxy_uses_current_credentials_and_explicit_image_model(self):
        self.reply = lambda: httpx.Response(200, json=proxy("data:image/png;base64," + _PNG))
        await self.render(DEFAULT_PROXY, model="custom-image")
        req, = self.calls
        self.assertEqual(str(req.url), DEFAULT_PROXY + "/chat/completions")
        self.assertEqual(req.headers["authorization"], "Bearer stub")
        self.assertNotIn("x-goog-api-key", req.headers)
        self.assertEqual(json.loads(req.content), {
            "model": "custom-image", "messages": [{"role": "user", "content": "一朵云"}],
        })
        await self.render(DEFAULT_PROXY, api_key="")
        self.assertNotIn("authorization", self.calls[-1].headers)

    async def test_invalid_route_model_or_prompt_never_uses_another_service(self):
        for kwargs in ({"base_url": XAI_API}, {"base_url": ""}, {"base_url": DEFAULT_PROXY + "#"},
                       {"base_url": GEMINI_API + "/other"}, {"api_key": " "}, {"prompt": "  "},
                       {"prompt": "a" * 8001}, {"model": "../anything?secret"}):
            with self.subTest(kwargs=kwargs), self.assertRaises(images.ImageError):
                await self.render(**kwargs)
        self.assertFalse(self.calls)

    async def test_only_current_character_and_legacy_default_files_are_visible(self):
        self.assertIsNone(images.latest_image_name())
        with self.assertRaises(images.ImageError):
            images.show_last_image()
        self.gallery.mkdir()
        legacy = self.gallery / "20240203_100000.jpg"
        legacy.write_bytes(b"legacy")
        (self.gallery / "partial.tmp").write_bytes(b"")
        self.assertEqual(images.latest_image_name(), legacy.name)
        with bind_role("测试角色"):
            self.assertIsNone(images.image_name_from_result(legacy.name))
            self.assertEqual(images.gallery_files(), [])
            result = await self.render()
            name = images.latest_image_name()
            self.assertEqual(images.image_name_from_result(result), name)
            self.assertEqual(images.latest_image_name(DEFAULT_ROLE), legacy.name)
            self.assertIn(name, images.show_last_image())
        self.assertIsNone(images.image_name_from_result(result))
        self.assertEqual(images.latest_image_name(), legacy.name)
        self.assertEqual(images.image_name_from_result(result, "测试角色"), name)
        (self.gallery / name).unlink()
        self.assertIsNone(images.image_name_from_result(result, "测试角色"))

    async def test_concurrent_images_do_not_overwrite_each_other(self):
        a, b = await asyncio.gather(self.render(), self.render())
        self.assertNotEqual(a, b)
        self.assertEqual(len(images.gallery_files()), 2)
        self.assertEqual({f.name for f in images.gallery_files()},
                         {images.image_name_from_result(result) for result in (a, b)})

    async def test_reject_remote_urls_wrong_formats_and_text_only(self):
        for endpoint, response in (
            (DEFAULT_PROXY, proxy("https://example.invalid/a.png")),
            (GEMINI_API, native(_PNG, "image/jpeg")),
            (GEMINI_API, native("not-base64")),
            (GEMINI_API, native(base64.b64encode(b"<html>").decode())),
            (GEMINI_API, native(_PNG, "image/svg+xml")),
            (GEMINI_API, {"candidates": [{"content": {"parts": [{"text": "only"}]}}]}),
            (GEMINI_API, {"candidates": "malformed"}),
        ):
            with self.subTest(response=response):
                self.reply = lambda: httpx.Response(200, json=response)
                previous = len(self.calls)
                with self.assertRaises(images.ImageError):
                    await self.render(endpoint)
                self.assertEqual(len(self.calls), previous + 1)
        self.assertFalse(self.gallery.exists())

    async def test_size_limits(self):
        for limit in ("_MAX_IMAGE", "_MAX_RESPONSE"):
            with self.subTest(limit=limit), patch.object(images, limit, 20), self.assertRaises(images.ImageError):
                await self.render()
        self.assertFalse(self.gallery.exists())

    async def test_no_retry_redirect_or_raw_error_text(self):
        for status in (301, 401, 403, 429, 500):
            self.reply = lambda: httpx.Response(status, text="sensitive", headers={"Location": "https://example.invalid"})
            previous = len(self.calls)
            with self.assertRaises(images.ImageError) as caught:
                await self.render()
            self.assertEqual(len(self.calls), previous + 1)
            self.assertNotIn("sensitive", str(caught.exception))
            self.assertNotIn("stub", str(caught.exception))

        for exc in (httpx.ReadTimeout("sensitive"), httpx.ConnectError("sensitive")):
            def fail():
                raise exc
            self.reply = fail
            with self.assertRaises(images.ImageError) as caught:
                await self.render()
            self.assertNotIn("sensitive", str(caught.exception))
        self.assertFalse(self.gallery.exists())

    async def test_disk_error_cleans_up_incomplete_files(self):
        with patch.object(images.os, "replace", side_effect=OSError("sensitive")):
            with self.assertRaises(images.ImageError) as caught:
                await self.render()
        self.assertNotIn("sensitive", str(caught.exception))
        self.assertEqual(list(self.gallery.iterdir()), [])
