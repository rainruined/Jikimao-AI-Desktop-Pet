"""轻量版兼容测试。夹具不打开本机角色或立绘目录。"""
from contextlib import ExitStack
from pathlib import Path
import tempfile
from unittest import TestCase
from unittest.mock import patch

from pydantic import BaseModel

from jikimao_server import skin_library as skins
from jikimao_server.live2d_model import Live2dModel
from jikimao_server.role_studio import RoleStudio
from jikimao_server.studio_api import describe


class _Character(BaseModel):
    conf_uid: str = "orbit_fixture"
    live2d_model_name: str = skins.ORBIT_NAME


class _Template(BaseModel):
    character_config: _Character = _Character()


class OrbitTests(TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        root = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        stack.enter_context(patch.multiple(skins, SERVER=root, MANIFEST=root / "model_dict.json",
                                           CHOICE=root / "skin.local.json"))
        self.cat = skins.orbit_model()
        skins.save([self.cat])

    def test_builtin_needs_no_cubism_files(self):
        self.assertEqual(skins.preferred(), "jikimao_orbit")
        self.assertEqual(skins.register(), [])
        self.assertFalse((skins.SERVER / "live2d-models").exists())
        manager = RoleStudio(_Template(), "")
        config = manager.startup()
        self.assertEqual(config.character_config.live2d_model_name, skins.ORBIT_NAME)
        role = manager.catalog([self.cat])[manager.owner]
        self.assertEqual(manager.validate(role, [self.cat]).selected, skins.ORBIT_NAME)
        info = describe(manager.wardrobe([self.cat])[0])
        self.assertEqual((info["label"], len(info["expressions"]), len(info["motions"])), ("轻量版", 11, 6))
        self.assertEqual(info["motionGroups"], ["摸摸头", "轻轻跳", "挥爪", "甩尾巴", "打瞌睡", "回到待机"])
        self.assertEqual(info["motions"], ["摸摸头", "轻轻跳", "打招呼", "甩尾巴", "打瞌睡", "回到待机"])
        self.assertEqual((role.name, info["outfit"]["title"]), ("jikimao", "jikimao"))
        self.assertEqual(set(self.cat["emotionMap"].values()), {r["index"] for r in info["expressions"]})
        self.assertLessEqual(set(self.cat["touch"].values()), set(info["motions"]))
        model = Live2dModel(skins.ORBIT_NAME, str(skins.MANIFEST))
        self.assertEqual(model.extract_emotion("[joy] [sleepy] [blush]"), [4, 5, 6])
        self.assertEqual(model.remove_emotion_keywords("[joy]いいね。"), "いいね。")

    def test_real_model_overrides_then_can_switch_back(self):
        root = skins.SERVER / "live2d-models" / "fixture"
        root.mkdir(parents=True)
        (root / "other.model3.json").write_text(
            '{"FileReferences":{"Moc":"rig.moc3","Textures":["base.png"]}}', "utf8")
        for file in ("rig.moc3", "base.png"):
            (root / file).write_bytes(b"synthetic")
        self.assertEqual(skins.register(), ["other"])
        entries = skins.read(skins.MANIFEST)
        entries[1]["imported"] = True
        skins.save(entries)
        manager = RoleStudio(_Template(), "")
        manager.select("other", entries)
        self.assertEqual(manager.startup().character_config.live2d_model_name, "other")
        self.assertEqual(skins.preferred(), "other")
        manager.select(skins.ORBIT_NAME, entries)
        self.assertEqual(manager.startup().character_config.live2d_model_name, skins.ORBIT_NAME)
        self.assertEqual(skins.preferred(), skins.ORBIT_NAME)

    def test_legacy_label_does_not_change_expression_ids_positions_or_storage(self):
        old = {**self.cat, "outfit": {**self.cat["outfit"], "label": "迷你猫"},
               "label": "迷你猫", "description": "旧版简介", "kScale": .45, "initialXshift": -8}
        skins.save([old])
        before = skins.MANIFEST.read_bytes()
        live = Live2dModel(skins.ORBIT_NAME, str(skins.MANIFEST))
        tags = "neutral smile anger surprise joy sleepy blush sadness star wink think".split()
        self.assertEqual(live.extract_emotion(" ".join(f"[{tag}]" for tag in tags)), list(range(11)))
        for item in (live.model_info, describe(old), RoleStudio(_Template(), "").wardrobe([old])[0]):
            self.assertEqual((item["name"], item["url"]), (skins.ORBIT_NAME, skins.ORBIT_URL))
            self.assertEqual((item["label"], item["outfit"]["label"]), ("轻量版", "轻量版"))
            self.assertEqual((item["kScale"], item["initialXshift"]), (.45, -8))
            self.assertEqual(item["touch"], {"head": "摸摸头", "body": "轻轻跳"})
        self.assertEqual(skins.MANIFEST.read_bytes(), before)

    def test_lightweight_first_does_not_displace_installed_live2d_or_explicit_selection(self):
        root = skins.SERVER / "live2d-models" / "stock"
        root.mkdir(parents=True)
        (root / "rig.model3.json").write_text(
            '{"FileReferences":{"Moc":"rig.moc3","Textures":["pixel.png"]}}', "utf8")
        for name in ("rig.moc3", "pixel.png"):
            (root / name).write_bytes(b"synthetic")
        for name in ("StarCat_Reactions", "jikimao"):
            model = {"name": name, "url": "/live2d-models/stock/rig.model3.json"}
            skins.save([self.cat, model])
            self.assertEqual(skins.preferred(), name)
            self.assertEqual(RoleStudio(_Template(), "").startup().character_config.live2d_model_name, name)
        skins.select(skins.ORBIT_NAME)
        self.assertEqual(skins.preferred(), skins.ORBIT_NAME)
        self.assertEqual(RoleStudio(_Template(), "").startup().character_config.live2d_model_name, skins.ORBIT_NAME)

    def test_marker_cannot_bypass_import_validation(self):
        for changes in ({"name": "other"}, {"imported": True}, {"url": "builtin:other"}):
            entry = {**self.cat, **changes}
            self.assertFalse(skins.is_orbit(entry))
            with self.assertRaises(ValueError):
                describe(entry)
        self.assertFalse(skins.is_orbit({"name": "jikimao", "url": "/live2d-models/q.model3.json"}))

    def test_existing_local_defaults_survive_absent_catalog(self):
        skins.save([])
        self.assertEqual(skins.preferred(), "jikimao")
        skins.save([{"name": "jikimao", "url": "/live2d-models/q.model3.json"}, self.cat])
        self.assertEqual(skins.preferred(), "jikimao")
