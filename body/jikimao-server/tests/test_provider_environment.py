"""The desktop and third-party endpoints must not inherit an OpenAI account."""
import os
from pathlib import Path
import runpy
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import httpx

from jikimao_server.agent.stateless_llm import openai_compatible_llm as llm
from jikimao_server.model_policy import GEMINI_API, XAI_API


ACCOUNT = {
    "OPENAI_API_KEY": "ambient-key",
    "OPENAI_ORG_ID": "ambient-org",
    "OPENAI_PROJECT_ID": "ambient-project",
    "OPENAI_WEBHOOK_SECRET": "ambient-webhook",
    "OPENAI_BASE_URL": "https://unused.invalid/v1",
    "OpenAI_Future_Option": "future-option",
}


class ProviderEnvironmentTests(unittest.IsolatedAsyncioTestCase):
    def test_packaged_backend_clears_openai_before_loading_services(self):
        launcher = Path(__file__).resolve().parents[3] / "tools/windows/serve.py"

        class StopBeforeStartup(Exception):
            pass

        def verify():
            self.assertEqual(os.environ["JIKIMAO_PORTABLE"], "1")
            self.assertFalse(any(key.upper().startswith("OPENAI_") for key in os.environ))
            raise StopBeforeStartup

        with patch.dict(os.environ, {**ACCOUNT, "JIKIMAO_DESKTOP_PORT": "12593"}), \
                patch.object(sys, "path", list(sys.path)), \
                patch.dict(sys.modules, preview_server=SimpleNamespace(prepare=verify)):
            with self.assertRaises(StopBeforeStartup):
                runpy.run_path(str(launcher))["prepare"](check=True)

    async def test_compatible_requests_only_send_the_selected_service_key(self):
        for endpoint, portable in ((GEMINI_API, "0"), (XAI_API, "0"), ("https://example.invalid/v1", "0"),
                                   ("https://api.openai.com/v1", "1"), ("https://example.invalid/v1", "1")):
            requests = []

            def respond(request):
                requests.append(request)
                return httpx.Response(200, json={"object": "list", "data": []})

            with self.subTest(endpoint=endpoint, portable=portable), \
                    patch.dict(os.environ, {**ACCOUNT, "JIKIMAO_PORTABLE": portable, "JIKIMAO_PROXY": ""}), \
                    patch.object(llm, "DefaultAsyncHttpxClient", return_value=httpx.AsyncClient(
                        transport=httpx.MockTransport(respond))):
                async with llm.new_client(endpoint, "chosen-key") as client:
                    await client.models.list()
                    self.assertFalse(client.webhook_secret)
                self.assertEqual(len(requests), 1)
                self.assertEqual(str(requests[0].url), endpoint + "/models")
                headers = requests[0].headers
                self.assertEqual(headers["Authorization"], "Bearer chosen-key")
                self.assertNotIn("OpenAI-Organization", headers)
                self.assertNotIn("OpenAI-Project", headers)
