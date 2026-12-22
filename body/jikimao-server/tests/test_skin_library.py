import json
from contextlib import ExitStack
from pathlib import Path
import tempfile
from unittest import TestCase
from unittest.mock import patch

from jikimao_server import skin_library as skins


class SkinTools(TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        stack.enter_context(patch.multiple(skins, SERVER=self.root, MANIFEST=self.root / "model_dict.json",
                                           CHOICE=self.root / "skin.local.json"))
        self.runtime = self.root / "live2d-models" / "my-skin" / "runtime"
        self.runtime.mkdir(parents=True)
        self.model = self.runtime / "outfit.model3.json"
        self.refs = {"Moc": "test.moc3", "Textures": ["test.png"], "Pose": "pose.json"}
        for name in ("test.moc3", "test.png", "pose.json"):
            (self.runtime / name).write_bytes(b"fixture")
        self.model.write_text(json.dumps({"FileReferences": self.refs}), encoding="utf8")

    def test_portable_starts_regular_but_keeps_a_saved_outfit(self):
        skins.register()
        sample, = json.loads(skins.MANIFEST.read_text(encoding="utf8"))
        entries = [dict(sample, name=name) for name in ("jikimao", "StarCat_Reactions")]
        skins.MANIFEST.write_text(json.dumps(entries), encoding="utf8")
        with patch.dict("os.environ", JIKIMAO_PORTABLE="0"):
            self.assertEqual(skins.preferred(), "jikimao")
        with patch.dict("os.environ", JIKIMAO_PORTABLE="1"):
            self.assertEqual(skins.preferred(), "StarCat_Reactions")
            self.assertEqual(skins.live2d_default(entries[:1]), "jikimao")
            skins.select("jikimao")
            self.assertEqual(skins.preferred(), "jikimao")

    def test_add_adjust_persist_and_recover(self):
        self.assertEqual(skins.register(), ["outfit"])
        self.assertEqual(skins.register(), [])
        self.assertEqual(skins.adjust("outfit", .3, 10, -20)["initialXshift"], 10)
        self.assertEqual(skins.adjust("outfit")["initialYshift"], -20)
        skins.select("outfit")
        self.assertEqual(skins.preferred(), "outfit")
        (self.runtime / "pose.json").unlink()
        self.assertEqual(skins.preferred(), "jikimao")
        with self.assertRaises(ValueError):
            skins.adjust("outfit", float("nan"))

    def test_missing_external_and_source_art_rejected(self):
        for file in ("missing.png", "../outside.png", "art.psd"):
            if file != "missing.png":
                (self.runtime / file).write_bytes(b"fixture")
            self.refs["Textures"] = [file]
            self.model.write_text(json.dumps({"FileReferences": self.refs}), encoding="utf8")
            with self.assertRaises(ValueError):
                skins.register()
            self.assertFalse(skins.MANIFEST.exists())
