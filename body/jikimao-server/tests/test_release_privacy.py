"""Exercise the preflight with isolated synthetic files. No real profile is read."""
from contextlib import redirect_stdout
from importlib.util import module_from_spec, spec_from_file_location
from io import StringIO
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch


spec = spec_from_file_location("check_release", Path(__file__).resolve().parents[3] / "tools/check_release.py")
review = module_from_spec(spec)
spec.loader.exec_module(review)


class ReleasePrivacy(TestCase):
    def test_private_paths_rejected_even_when_tracked(self):
        for name in ("HANDOFF.md", "data/Handoff.md", "auths-off/record.json", ".runtime/out.md",
                     "body/jikimao-server/legacy_address.local.json", "qq/config.json",
                     "body/jikimao-server/model_dict.json", "body/jikimao-server/characters/owner.yaml",
                     "db/chat.sqlite3-wal", "data.db-shm", "frontend-app/public/assets/photo.png",
                     "credentials.json", "tools/.env.test", "keys.p12", "preview.bat.local"):
            with self.subTest(name=name):
                self.assertIsNotNone(review.REJECT.search(name))
        for name in ("body/jikimao-server/config_templates/conf.default.yaml",
                     "body/jikimao-server/src/jikimao_server/owner_identity.py", "docs/media/setup.gif"):
            self.assertIsNone(review.REJECT.search(name))

    def test_credential_formats_and_clean_examples(self):
        token = b"synthetic-1234" * 3
        for value in (b"sk-" + token, b"AIza" + token, b"ghp_" + b"a" * 32,
                      b"hf_" + b"a" * 26, b"ya29." + token, b"eyJ" + b".".join([token] * 3),
                      b'"api_key": "' + token + b'"', b"my_access_token = '" + token + b"'",
                      b"apiKey: " + b"a" * 30, b"AKIA" + b"A" * 16,
                      b"$env:JIKIMAO_KEY = '" + token + b"'", b"Authorization: Bearer " + token,
                      b"keyless?api_key=" + token, b"https://example:" + token + b"@example.org/",
                      b"-----BEGIN " + b"PRIVATE KEY-----"):
            self.assertTrue(review.secret_reasons(value))
        for value in (b"api_key = os.getenv('JIKIMAO_KEY')", b'api_key: "YOUR API KEY"',
                      b"Bearer user-provided-secret", b"http://localhost:11434/v1/chat/completions",
                      b'{"authorization": "Bearer {configured_key}"}', b"api_key: ''"):
            self.assertFalse(review.secret_reasons(value))

    def test_report_does_not_repeat_secret_or_private_filename(self):
        token = "sk-" + "synthetic-1234" * 3
        candidates = [token + ".md", "test.md", "auths-off/personal.json", "test.txt"]
        with TemporaryDirectory() as tmp, patch.object(review, "ROOT", Path(tmp)), \
                patch.object(review, "candidates", return_value=candidates):
            Path(tmp, "test.md").write_text(token, encoding="utf-8")
            Path(tmp, "test.txt").write_bytes(b"abc\0xyz")
            output = StringIO()
            with redirect_stdout(output):
                self.assertEqual(review.main(), 1)
            report = output.getvalue()
            self.assertIn("provider token", report)
            self.assertIn("binary in text file", report)
            self.assertNotIn(token, report)
            self.assertNotIn("personal.json", report)

    @skipUnless(shutil.which("git"), "Git required to exercise file selection")
    def test_force_added_local_file_is_still_checked(self):
        with TemporaryDirectory() as tmp, patch.object(review, "ROOT", Path(tmp)):
            env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
            subprocess.run(["git", "init", "-q"], cwd=tmp, env=env, check=True)
            Path(tmp, ".gitignore").write_text("HANDOFF.md\n*.local.json\n.runtime/\n", encoding="utf-8")
            Path(tmp, "HANDOFF.md").write_text("fixture", encoding="utf-8")
            Path(tmp, "private.local.json").write_text("{}", encoding="utf-8")
            self.assertEqual(review.candidates(), [".gitignore"])
            subprocess.run(["git", "add", "-f", "HANDOFF.md"], cwd=tmp, env=env, check=True)
            self.assertIn("HANDOFF.md", review.candidates())
            with redirect_stdout(StringIO()):
                self.assertEqual(review.main(), 1)
