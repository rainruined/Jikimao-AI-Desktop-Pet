"""Exercise the preflight with reviewed public assets and isolated synthetic files."""
from contextlib import redirect_stdout
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
from io import StringIO
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch


spec = spec_from_file_location("check_release", Path(__file__).resolve().parents[3] / "tools/check_release.py")
review = module_from_spec(spec)
spec.loader.exec_module(review)


class ReleasePrivacy(TestCase):
    def test_private_paths_rejected_even_when_tracked(self):
        for name in ("HANDOFF.md", "data/Handoff.md", "auths-off/record.json", ".runtime/out.md",
                     "drafts/character.persona.en.txt", "Character.PERSONA.txt", "docs/characters/draft.txt",
                     "docs/characters/grok-chan.en.private.txt", "docs/characters/GROK-CHAN.EN.TXT",
                     "body/jikimao-server/legacy_address.local.json", "qq/config.json",
                     "body/jikimao-server/model_dict.json", "body/jikimao-server/characters/owner.yaml",
                     "body/jikimao-server/characters/connections.local.json", "private/rig.can3",
                     "private/working.CMO3", "Source/layers.psd", "Source/layers.PSB.backup.png",
                     "Source/art.clip", "Source/art.sai2", "Source/art.kra", "reference_audio/demo.wav",
                     "db/chat.sqlite3-wal", "data.db-shm", "frontend-app/public/assets/photo.png",
                     "credentials.json", "tools/.env.test", "keys.p12", "preview.bat.local"):
            with self.subTest(name=name):
                self.assertIsNotNone(review.REJECT.search(name))
        for name in ("body/jikimao-server/config_templates/conf.default.yaml", "docs/characters/grok-chan.en.txt",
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


class PublicCharacters(TestCase):
    def test_grok_runtime_is_complete_and_separate_from_jikimao(self):
        catalog = review.public_catalog()
        models = {row["name"]: row for row in catalog["models"]}
        grok = models["GrokChan"]
        self.assertEqual(grok["url"], "/live2d-models/GrokChan/GrokChan.model3.json")
        self.assertEqual(grok["outfit"]["group"], "grokchan")
        self.assertEqual({name for name, row in models.items() if row["outfit"]["group"] == "jikimao"},
                         {"StarCat_Reactions", "jikimao"})
        self.assertEqual(set(grok), {"name", "url", "label", "kScale", "initialXshift", "initialYshift", "kXOffset",
                                     "idleMotionGroupName", "motionGroups", "emotionMap", "tapMotions", "touch", "outfit"})
        prefix = review.PUBLIC_MODEL_DIR + "GrokChan/"
        model = "GrokChan.model3.json"
        refs = json.loads(review.source_bytes(prefix + model))["FileReferences"]
        expressions = [item["File"] for item in refs["Expressions"]]
        motions = {item["File"] for items in refs["Motions"].values() for item in items}
        self.assertEqual(expressions, [f"Expressions/Expr{i:02}.exp3.json" for i in range(18)])
        self.assertEqual(sorted(grok["emotionMap"].values()), list(range(18)))
        self.assertEqual(len(motions), 6)
        self.assertEqual(set(grok["motionGroups"]), set(refs["Motions"]))
        self.assertLessEqual(set(grok["touch"].values()), set(grok["motionGroups"]))
        files = {model, refs["Moc"], refs["Physics"], refs["DisplayInfo"], *refs["Textures"], *expressions, *motions}
        self.assertEqual(len(files), 29)
        self.assertEqual({name for name in review.public_live2d_files() if name.startswith(prefix)},
                         {prefix + name for name in files})
        for name in files:
            self.assertTrue(review.source_bytes(prefix + name))  # Includes the per-file digest check.

    @skipUnless(shutil.which("git"), "Git required to exercise file selection")
    def test_only_reviewed_grok_exports_survive_git_selection(self):
        prefix = review.PUBLIC_MODEL_DIR + "GrokChan/"
        wanted = {name for name in review.public_live2d_files() if name.startswith(prefix)}
        private = ("GrokChan.psd", "GrokChan.cmo3", "GrokChan.zip", "extra.moc3", "work.model3.json",
                   "preview.png", "GrokChan.4096/texture_01.png", "Expressions/Expr18.exp3.json",
                   "Motions/TapBody.motion3.json", "Motions/notes.json", "voice.wav", "private.persona.txt")
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            shutil.copyfile(review.ROOT / ".gitignore", root / ".gitignore")
            for name in wanted | {prefix + extra for extra in private}:
                asset = root / name
                asset.parent.mkdir(parents=True, exist_ok=True)
                asset.write_bytes(b"synthetic")
            preset = root / review.PUBLIC_GROK_PERSONA
            preset.parent.mkdir(parents=True)
            preset.write_bytes(b"synthetic")
            preset.with_name("draft.txt").write_bytes(b"synthetic")
            with patch.object(review, "ROOT", root):
                self.assertEqual(set(review.candidates()), {".gitignore", review.PUBLIC_GROK_PERSONA, *wanted})
        for extra in private:
            self.assertFalse(review.is_public_live2d(prefix + extra))
            self.assertIsNone(review.PUBLIC_LIVE2D.fullmatch("GrokChan/" + extra))


class PublicWardrobe(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.tools = review.ROOT / "tools"
        self.server = self.root / "body/jikimao-server"
        self.server.mkdir(parents=True)
        self.models = [{"name": "jikimao"}, {"name": "StarCat_Reactions"}, {"name": "GrokChan"}]
        self.asset = "jikimao/Example.moc3"
        self.asset_file = self.root / review.PUBLIC_MODEL_DIR / self.asset
        self.asset_file.parent.mkdir(parents=True)
        self.asset_file.write_bytes(b"runtime")
        data = json.dumps({"models": self.models, "files": {
            self.asset: sha256(b"runtime").hexdigest()}}).encode()
        self.catalog = self.root / review.PUBLIC_CATALOG
        self.catalog.parent.mkdir()
        self.catalog.write_bytes(data)
        self.preset = self.root / review.PUBLIC_GROK_PERSONA
        self.preset.parent.mkdir(parents=True)
        self.preset.write_bytes(review.source_bytes(review.PUBLIC_GROK_PERSONA))
        self.local = self.root / review.PUBLIC_MODEL_MANIFEST
        self.local.write_text('[{"name":"jikimao","label":"private"},{"name":"new-role"}]', encoding="utf-8")
        override = patch.multiple(review, ROOT=self.root, PUBLIC_CATALOG_SHA256=sha256(data).hexdigest())
        override.start()
        self.addCleanup(override.stop)

    def load_tool(self, name):
        spec = spec_from_file_location("test_tool", self.tools / name)
        module = module_from_spec(spec)
        with patch.dict(sys.modules, check_release=review), patch.object(sys, "path", list(sys.path)):
            spec.loader.exec_module(module)
        return module

    @skipUnless(shutil.which("git"), "Git required to exercise file selection")
    def test_ignored_wardrobe_is_replaced_and_new_role_stays_local(self):
        (self.root / ".gitignore").write_text(
            "model_dict.json\n*.local.json\nbody/jikimao-server/live2d-models/new-role/\n.runtime/\n",
            encoding="utf-8")
        private = self.root / review.PUBLIC_MODEL_DIR / "new-role/texture.png"
        private.parent.mkdir()
        private.write_bytes(b"private")
        (self.server / "connections.local.json").write_text("{}", encoding="utf-8")
        candidates = review.candidates()
        self.assertEqual(set(candidates), {
            ".gitignore", review.PUBLIC_CATALOG, review.PUBLIC_MODEL_MANIFEST,
            review.PUBLIC_GROK_PERSONA, review.PUBLIC_MODEL_DIR + self.asset})
        self.assertEqual(json.loads(review.source_bytes(review.PUBLIC_MODEL_MANIFEST)), self.models)
        with redirect_stdout(StringIO()):
            self.assertEqual(review.main(), 0)

    def test_grok_preset_accepts_windows_newlines_but_rejects_replacement_or_omission(self):
        candidates = [review.PUBLIC_CATALOG, review.PUBLIC_MODEL_MANIFEST, review.PUBLIC_MODEL_DIR + self.asset]
        exporter = self.load_tool("export_source.py")
        self.assertIn(review.PUBLIC_GROK_PERSONA, exporter.REQUIRED)
        preset = self.preset.read_bytes().replace(b"\r\n", b"\n")
        review.check_grok_persona(preset)
        self.preset.write_bytes(preset.replace(b"\n", b"\r\n"))
        with patch.object(review, "candidates", return_value=candidates), redirect_stdout(StringIO()):
            self.assertEqual(review.main(), 1)
            candidates.append(review.PUBLIC_GROK_PERSONA)
            self.assertEqual(review.main(), 0)
            self.preset.write_bytes(preset + b"unreviewed replacement")
            self.assertEqual(review.main(), 1)
        with self.assertRaises(ValueError):
            review.source_bytes(review.PUBLIC_GROK_PERSONA)
        with self.assertRaises(ValueError):
            exporter.read_source(review.PUBLIC_GROK_PERSONA)

    def test_source_uses_only_public_template_with_or_without_local_manifest(self):
        exporter = self.load_tool("export_source.py")
        self.assertEqual(json.loads(exporter.read_source(review.PUBLIC_MODEL_MANIFEST)), self.models)
        self.assertIn("new-role", self.local.read_text("utf-8"))
        self.local.unlink()
        self.assertEqual(json.loads(exporter.read_source(review.PUBLIC_MODEL_MANIFEST)), self.models)
        self.catalog.write_text('{"models":[]}', encoding="utf-8")
        with self.assertRaises(ValueError):
            exporter.read_source(review.PUBLIC_MODEL_MANIFEST)

    def test_only_approved_synthetic_voice_files_can_enter_source(self):
        exporter = self.load_tool("export_source.py")
        names = list(review.PUBLIC_AUDIO)
        self.assertIn("tools/windows/samples/brat.wav", names)
        for name in names:
            original = self.tools.parent / name
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(original.read_bytes())
            self.assertEqual(sha256(exporter.read_source(name)).hexdigest(), review.PUBLIC_AUDIO[name])
            path.write_bytes(b"unreviewed replacement")
            with self.assertRaises(ValueError):
                exporter.read_source(name)
        (self.root / "tools/windows/samples/other.wav").write_bytes(b"personal")
        with self.assertRaises(ValueError):
            exporter.read_source("tools/windows/samples/other.wav")

    def test_installed_speech_requires_exact_weights_and_samples(self):
        build = self.load_tool("windows/build.py")
        paths = {**build.RECOGNITION_FILES, **build.TTS_FILES}
        build.audit_voice_files(paths)
        for path in build.TTS_FILES:
            with self.assertRaises(ValueError):
                build.audit_voice_files({**paths, path: "0" * 64})
        for extra in ("my-voice.wav", "brat/old.gguf", "voices/extra.bin", "bii/14.vvm", "runtime/hook.py"):
            with self.assertRaises(ValueError):
                build.audit_voice_files({**paths, build.TTS_DIR + extra: "0" * 64})
        paths.pop(build.TTS_DIR + "brat/brat.wav")
        with self.assertRaises(ValueError):
            build.audit_voice_files(paths)

    def test_runtime_requires_exact_public_file_and_hash(self):
        exporter = self.load_tool("export_source.py")
        self.assertEqual(exporter.read_source(review.PUBLIC_MODEL_DIR + self.asset), b"runtime")
        for name in ("jikimao/Extra.png", "new-role/Example.moc3", "jikimao/Notes.json"):
            path = self.root / review.PUBLIC_MODEL_DIR / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"private")
            with self.assertRaises(ValueError):
                exporter.read_source(review.PUBLIC_MODEL_DIR + name)
        self.asset_file.write_bytes(b"unreviewed replacement")
        with self.assertRaises(ValueError):
            exporter.read_source(review.PUBLIC_MODEL_DIR + self.asset)

    def test_installer_ignores_local_changes_and_rejects_late_additions(self):
        build = self.load_tool("windows/build.py")
        build.ROOT, build.SERVER, build.RECOGNITION_FILES = self.root, self.server, {}
        build.TTS_FILES = {}
        stage = self.root / "stage"
        build.add_default_outfits(stage)
        preset = stage / review.PUBLIC_GROK_PERSONA
        build.copy(self.preset, preset, self.root)
        manifest = stage / review.PUBLIC_MODEL_MANIFEST
        self.assertEqual(json.loads(manifest.read_bytes()), [self.models[1], self.models[0], self.models[2]])
        core = stage / "client/resources/app/dist/libs/live2dcubismcore.min.js"
        core.parent.mkdir(parents=True)
        core.write_bytes(b" " * 100001)
        build.audit(stage)
        for rel in ("body/jikimao-server/characters/connections.local.json",
                    review.PUBLIC_MODEL_DIR + "new-role/texture.png", review.PUBLIC_MODEL_DIR + "GrokChan/preview.png",
                    "Source/rig.can3", "Source/art.psd", "docs/characters/extra.txt"):
            extra = stage / rel
            extra.parent.mkdir(parents=True, exist_ok=True)
            extra.write_bytes(b"private")
            with self.assertRaises(ValueError):
                build.audit(stage)
            extra.unlink()
        preset.write_text("unreviewed replacement", encoding="utf-8")
        with self.assertRaises(ValueError):
            build.audit(stage)
        preset.write_bytes(self.preset.read_bytes())
        manifest.write_bytes(self.local.read_bytes())
        with self.assertRaises(ValueError):
            build.audit(stage)
