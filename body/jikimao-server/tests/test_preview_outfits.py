import importlib.util
import json
from pathlib import Path
import shutil
import tempfile
from unittest import TestCase
from unittest.mock import patch

import yaml

from jikimao_server import skin_library as skins
from jikimao_server.memory_scope import DEFAULT_ROLE


_BASE = Path(__file__).resolve().parents[1]
_SPEC = importlib.util.spec_from_file_location("assets_under_test", _BASE.parents[1] / "tools/import_local_assets.py")
assets = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(assets)


class PreviewOutfits(TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        self.source, self.preview = root / "original", root / "preview"
        for module, settings in (
            (skins, dict(SERVER=self.preview, MANIFEST=self.preview / "model_dict.json",
                         CHOICE=self.preview / "skin.local.json")),
            (assets, dict(SERVER=self.preview, ROOT=self.preview)),
        ):
            context = patch.multiple(module, **settings)
            context.start()
            self.addCleanup(context.stop)

    def original(self, name, url):
        manifest = self.source / url
        manifest.parent.mkdir(parents=True, exist_ok=True)
        refs = {"Textures": ["test.png"], "Moc": "test.moc3"}
        manifest.write_text(json.dumps({"FileReferences": refs}), "utf-8")
        for file in ("test.png", "test.moc3"):
            (manifest.parent / file).write_bytes(b"fixture")
        return {"name": name, "url": "/" + url}

    def test_stage_only_gemini_and_keep_manual_imports_and_selection(self):
        data = [
            self.original("other", "live2d-models/sample/m.model3.json"),
            self.original("jikimao", "live2d-models/wrong/m.model3.json"),
            self.original("jikimao", "live2d-models/jikimao/Gemini_Chan.model3.json"),
            self.original("StarCat_Reactions", "live2d-models/StarCat_Reactions/StarCat_Reactions.model3.json"),
        ]
        (self.source / "model_dict.json").write_text(json.dumps(data), "utf-8")
        self.assertEqual(assets.stage_models(self.source), 6)
        items = skins.read(skins.MANIFEST)
        self.assertEqual([i["name"] for i in items], ["jikimao", "StarCat_Reactions"])
        self.assertEqual([i["outfit"]["label"] for i in items], ["Q 版", "常态"])
        self.assertEqual({i["outfit"]["title"] for i in items}, {"jikimao"})
        self.assertFalse((self.preview / "live2d-models/sample").exists())
        self.assertFalse((self.preview / "live2d-models/wrong").exists())
        # A new, intentional local import remains available even after staging again.
        external = self.source / "live2d-models/sample"
        shutil.copytree(external, self.preview / "live2d-models/personal")
        self.assertEqual(skins.register(), ["m"])
        skins.select("m")
        skins.adjust("jikimao", scale=.28)
        before = skins.MANIFEST.read_bytes()
        self.assertEqual(assets.stage_models(self.source), 0)
        self.assertEqual(skins.MANIFEST.read_bytes(), before)
        self.assertEqual(skins.preferred(), "m")

    def test_bilingual_examples_use_the_agy_compatible_outfit(self):
        for name in ("conf.default.yaml", "conf.ZH.default.yaml"):
            config = yaml.safe_load((_BASE / "config_templates" / name).read_text("utf-8"))
            char = config["character_config"]
            self.assertEqual(char["live2d_model_name"], "jikimao")
            self.assertEqual(char["character_name"], "jikimao")
            self.assertIn("极其猫", char["persona_prompt"])
            if name == "conf.ZH.default.yaml":
                self.assertTrue(char["persona_prompt"].startswith("你是极其猫，"))
                self.assertNotIn("jikimao", char["persona_prompt"])
            self.assertEqual(char["conf_uid"], DEFAULT_ROLE)
            self.assertFalse(char["avatar"])
