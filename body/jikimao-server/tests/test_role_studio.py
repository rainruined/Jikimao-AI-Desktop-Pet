"""Character studio regressions. All role and model writes target temporary storage."""
import json
import os
import tempfile
from contextlib import ExitStack
from pathlib import Path
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch
from zipfile import ZipFile

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from pydantic import BaseModel, ValidationError

from legacy_identity_fixture import LEGACY_ADDRESS, use_preview_address
from jikimao_server import backend_api, conversation_language as language
from jikimao_server import jikimao_tap as tap, skin_library as skins
from jikimao_server.live2d_import import install
from jikimao_server.memory_scope import DEFAULT_ROLE, bind_role, current_role, memory_dir
from jikimao_server.owner_identity import (
    DEFAULT_ADDRESS, OwnerIdentity, identity_block, owner_address, read_identity, save_identity,
)
from jikimao_server.role_studio import Profile, PUBLIC_PERSONA, RoleStudio
from jikimao_server.studio_api import Binding, bind, studio_routes


class Character(BaseModel):
    conf_uid: str = DEFAULT_ROLE
    human_name: str = "private-owner"
    character_name: str = "极其猫"
    conf_name: str = "default"
    live2d_model_name: str = "q"
    persona_prompt: str = "private-prompt"
    avatar: str = "private.png"
    agent_config: BaseModel = Profile(name="x", models=["q"], selected="q")
    tts_config: str = "voice"


class Config(BaseModel):
    character_config: Character = Character()


class FakeCache:
    config = Config()
    character_config = config.character_config
    tts_engine = DEFAULT_ROLE

    def init_tts(self, config, force):
        assert force
        self.tts_engine = current_role()

    async def init_agent(self, config, prompt, force):
        assert force
        self.system_prompt = prompt
        self.agent_engine = current_role()


class Studio(IsolatedAsyncioTestCase):
    def setUp(self):
        use_preview_address(self)
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch.object(backend_api, "_configured", backend_api._Configured()))
        stack.enter_context(patch("jikimao_server.background_settings.load_preferences"))
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        stack.enter_context(patch.multiple(skins, SERVER=self.root, MANIFEST=self.root / "model_dict.json",
                                          CHOICE=self.root / "skin.local.json"))
        stack.enter_context(patch.dict(os.environ, {
            "JIKIMAO_MEMORY_DIR": str(self.root / "memory"), "JIKIMAO_PORTABLE": "0",
        }))
        self.source = self.root / "source"
        self.source.mkdir()
        self.model = self.source / "制服.model3.json"
        self.refs = {"Moc": "test.moc3", "Textures": ["face.png"],
                     "Expressions": [{"Name": "微笑", "File": "smile.exp3.json"}],
                     "Motions": {"TapHead": [{"File": "wave.motion3.json"}]}}
        self.document()
        for filename, body in (("test.moc3", b"MOC3\x06" + b"\0" * 65), ("face.png", b"\x89PNG\r\n\x1a\n"),
                               ("wave.motion3.json", b"{}"), ("smile.exp3.json", b"{}"),
                               ("private.psd", b"never"), ("unused.json", b"never")):
            (self.source / filename).write_bytes(body)
        skins.save([])

    def document(self):
        self.model.write_text(json.dumps({"Version": 3, "FileReferences": self.refs}), "utf-8")

    def test_manifest_folder_zip_and_dedup(self):
        uid = install(self.model)["model"]
        self.assertTrue(install(self.source)["reused"])
        with ZipFile(self.root / "ok.zip", "w") as file:
            for item in self.source.iterdir():
                file.write(item, "角色/" + item.name)
        self.assertEqual(install(self.root / "ok.zip"), {"model": uid, "reused": True})
        installed, = skins.read(skins.MANIFEST)
        self.assertEqual(installed["label"], "制服")
        self.assertEqual(installed["emotionMap"]["joy"], 0)
        self.assertEqual(installed["touch"]["head"], "TapHead")
        folder = skins.manifest_path(self.root, installed).parent
        self.assertEqual(len(list(folder.iterdir())), 5)
        self.assertFalse((folder / "private.psd").exists())

    def test_archive_traversal_or_multiple_manifests(self):
        for extra in ("../outside.json", "other.model3.json", "D:/bad.json", "ads:bad"):
            with ZipFile(self.root / "bad.zip", "w") as archive:
                archive.write(self.model, self.model.name)
                archive.writestr(extra, b"{}")
            with self.assertRaises(ValueError):
                install(self.root / "bad.zip")
        self.assertEqual(skins.read(skins.MANIFEST), [])

    def test_invalid_local_assets_not_installed(self):
        for ref in ("../face.png", "D:/face.png", "//server/share.png", "private.psd", "face.png:other"):
            self.refs["Textures"] = [ref]
            self.document()
            with self.assertRaises(ValueError):
                install(self.model)
        self.refs["Textures"] = ["missing.png"]
        self.document()
        with self.assertRaises(OSError):
            install(self.model)
        self.assertEqual(skins.read(skins.MANIFEST), [])
        self.assertFalse(list(self.root.glob(".rig-*")))

    def test_reject_bad_moc(self):
        (self.source / "test.moc3").write_bytes(b"not a model")
        with self.assertRaises(ValueError):
            install(self.model)

    def test_rig_bindings_must_match_runtime(self):
        uid = install(self.model)["model"]
        req = Binding(model=uid, label="测试", emotions={"surprise": 0}, touch={"head": "", "body": "TapHead"})
        self.assertEqual(bind(req, skins.read(skins.MANIFEST))["emotionMap"], {"surprise": 0})
        for changes in ({"emotions": {"joy": 1}}, {"touch": {"head": "unknown", "body": ""}},
                        {"model": "q"}, {"emotions": {"untrusted": 0}}):
            with self.assertRaises(ValueError):
                bind(req.model_copy(update=changes), skins.read(skins.MANIFEST))

    def test_author_tags_survive_edits_without_exposing_them_as_free_form_bindings(self):
        uid = install(self.model)["model"]
        items = skins.read(skins.MANIFEST)
        items[0]["emotionMap"].update(wink_r=0, invalid=5)
        req = Binding(model=uid, label="测试", emotions={"blush": 0}, touch={"head": "", "body": ""})
        self.assertEqual(bind(req, items)["emotionMap"], {"wink_r": 0, "blush": 0})
        with self.assertRaises(ValueError):
            bind(req.model_copy(update={"emotions": {"wink_r": 0}}), items)
        self.assertEqual(skins.read(skins.MANIFEST)[0]["emotionMap"], {"wink_r": 0, "blush": 0})

    def roles(self):
        uid = install(self.model)["model"]
        item, = skins.read(skins.MANIFEST)
        stock = [{**item, "name": key, "imported": False,
                  "outfit": {"group": "jikimao", "order": i, "label": key}} for i, key in enumerate(("normal", "q"))]
        entries = [*stock, item]
        skins.save(entries)
        manager = RoleStudio(Config(), "generic")
        new = manager.validate(Profile(name="小夜", persona="看星星", models=[uid, "q"], selected=uid), entries)
        return manager, entries, new

    def stock_outfits(self):
        # Match the public identifiers and URLs but keep all model files synthetic.
        catalog = Path(__file__).resolve().parents[3] / "tools/public_live2d.json"
        # Only the cat's outfits can be lent to new characters as stock.
        entries = [row for row in skins.read(catalog)["models"] if row["name"] in {"jikimao", "StarCat_Reactions"}]
        self.assertEqual({item["name"] for item in entries}, {"jikimao", "StarCat_Reactions"})
        entries.append(skins.orbit_model())
        for row in entries:
            if skins.is_orbit(row):
                continue
            manifest = skins.manifest_path(self.root, row)
            manifest.parent.mkdir(parents=True)
            manifest.write_bytes(self.model.read_bytes())
            for name in ("test.moc3", "face.png", "smile.exp3.json", "wave.motion3.json"):
                (manifest.parent / name).write_bytes((self.source / name).read_bytes())
        skins.save(entries)
        return entries

    async def test_stock_loan_survives_activation_and_restart_without_stealing_owner_outfits(self):
        entries = self.stock_outfits()
        stock = {row["name"] for row in entries}
        manager = RoleStudio(Config(), "generic")
        cache = FakeCache()
        self.assertNotIn(DEFAULT_ROLE, manager.profiles)
        for index, item in enumerate(entries):
            name = item["name"]
            other = manager.validate(Profile(name=f"Friend {index}", persona="Different story",
                                             models=[name], selected=name), entries)
            manager.persist(other, DEFAULT_ROLE)
            self.assertNotIn(DEFAULT_ROLE, manager.profiles)
            self.assertEqual({m["name"] for m in manager.wardrobe(entries)}, stock)
            await manager.activate(cache, other)
            self.assertEqual([m["name"] for m in manager.wardrobe(entries)], [name])
            with bind_role(other.id):
                self.assertEqual(memory_dir().name, other.id)
            # A later wardrobe selection by the owner must still be accepted.
            skins.select(name)
            manager = RoleStudio(Config(), "generic")
            self.assertEqual(manager.startup().character_config.conf_uid, other.id)
            owner = manager.catalog(entries)[DEFAULT_ROLE]
            self.assertEqual(owner.selected, name)
            self.assertEqual(set(owner.models), stock)
            self.assertEqual(owner.persona, "")

        await manager.activate(cache, owner)
        self.assertEqual(cache.character_config.conf_uid, DEFAULT_ROLE)
        self.assertEqual({m["name"] for m in manager.wardrobe(entries)}, stock)
        self.assertNotIn("Different story", cache.system_prompt)

    def test_new_character_rejects_replaced_or_ambiguous_stock_identifiers(self):
        entries = self.stock_outfits()
        manager = RoleStudio(Config(), "generic")
        for index, item in enumerate(entries):
            key = item["name"]
            draft = Profile(name=f"Friend {index}", persona="My story", models=[key], selected=key)
            alternatives = [m for m in entries if m["name"] != key]
            for records in ([dict(item, imported=True)], [dict(item, imported=None)], [dict(item, imported=0)],
                            [dict(item, url="/live2d-models/users/local.model3.json")],
                            [item, dict(item, imported=True)], [dict(item, imported=True), item]):
                with self.subTest(name=key, records=len(records)), self.assertRaisesRegex(ValueError, "内置立绘已变化"):
                    manager.validate(draft, alternatives + records)
            # A legacy character may own a similarly named private model. Its
            # name or outfit group must not turn that model into a public one.
            manager.persist(draft.model_copy(update={"id": f"other_{index}"}), DEFAULT_ROLE)
            self.assertNotIn(key, manager.catalog(alternatives + [dict(item, imported=True)])[DEFAULT_ROLE].models)
            self.assertNotIn(key, manager.catalog(alternatives + [dict(item, url="other")])[DEFAULT_ROLE].models)

    async def test_save_only_then_replace_starter_with_import_keeps_wardrobes_independent(self):
        entries = self.stock_outfits()
        cache = FakeCache()
        cache.studio = RoleStudio(Config(), "generic")
        app = FastAPI()
        app.include_router(studio_routes(cache, lambda: skins.read(skins.MANIFEST)))
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            catalog = (await client.get("/studio")).raise_for_status().json()
            starter = next(m["name"] for m in catalog["models"] if m["name"] == "jikimao")
            owner, = catalog["roles"]
            self.assertFalse(cache.studio.path.exists())
            draft = Profile(name="Sora", persona="Late-night host", models=[starter], selected=starter)
            response = await client.post("/studio/save", json={"profile": draft.model_dump(), "activate": False})
            saved = response.raise_for_status().json()
            self.assertNotEqual(saved["id"], owner["id"])
            cache.studio = RoleStudio(Config(), "generic")
            self.assertEqual(cache.studio.active, owner["id"])
            self.assertEqual(cache.studio.catalog(entries)[DEFAULT_ROLE].model_dump(), owner)
            response = await client.post("/studio/import", json={"path": str(self.model)})
            imported = response.raise_for_status().json()["item"]
            self.assertTrue(imported["imported"])
            item = imported["name"]
            # Importing the file leaves both saved wardrobes untouched until save.
            updated = (await client.get("/studio")).raise_for_status().json()
            self.assertEqual(updated["roles"], [owner, saved])
            saved.update(models=[item], selected=item)
            response = await client.post("/studio/save", json={"profile": saved, "activate": True})
            self.assertEqual(response.raise_for_status().json(), saved)

        restored = RoleStudio(Config(), "generic")
        installed = skins.read(skins.MANIFEST)
        self.assertEqual(restored.active, saved["id"])
        self.assertEqual(restored.startup().character_config.live2d_model_name, item)
        self.assertEqual([row["name"] for row in restored.wardrobe(installed)], [item])
        self.assertEqual(restored.catalog(installed)[DEFAULT_ROLE].model_dump(), owner)

    def test_owner_does_not_adopt_another_roles_legacy_stock_or_picker_choice(self):
        manager, entries, other = self.roles()
        extra = {**entries[0], "name": "other-stock", "outfit": {}}
        entries.append(extra)
        skins.save(entries)
        other.models.append("other-stock")
        manager.persist(Profile(id=DEFAULT_ROLE, name="小雪", models=["normal"], selected="normal"), DEFAULT_ROLE)
        manager.persist(other, DEFAULT_ROLE)
        # Even a newer picker file cannot silently create a cross-role binding.
        skins.select("other-stock")
        newer = manager.path.stat().st_mtime_ns + 2_000_000_000
        os.utime(skins.CHOICE, ns=(newer, newer))
        restored = RoleStudio(Config(), "generic")
        owner = restored.catalog(entries)[DEFAULT_ROLE]
        self.assertEqual((owner.models, owner.selected), (["normal"], "normal"))
        self.assertEqual([m["name"] for m in restored.wardrobe(entries)], ["normal"])
        self.assertEqual(restored.validate(owner, entries).models, ["normal"])
        self.assertEqual(restored.startup().character_config.live2d_model_name, "normal")
        # Explicit sharing still works, including reloading the saved wardrobe.
        owner.models.append("other-stock")
        restored.persist(restored.validate(owner, entries), DEFAULT_ROLE)
        shared = RoleStudio(Config(), "generic")
        self.assertEqual([m["name"] for m in shared.wardrobe(entries)], ["normal", "other-stock"])
        self.assertIn("other-stock", shared.catalog(entries)[other.id].models)

    def test_missing_wardrobe_uses_only_runtime_fallback_without_changing_role(self):
        from jikimao_server.live2d_model import Live2dModel

        manager, entries, other = self.roles()
        manager.persist(other, DEFAULT_ROLE)
        entries = entries[2:]  # Only another character's imported model is installed.
        skins.save(entries)
        skins.select(other.selected)
        before = (manager.path.read_bytes(), skins.MANIFEST.read_bytes(), skins.CHOICE.read_bytes())
        template = Config()
        template.character_config.live2d_model_name = other.selected
        restored = RoleStudio(template, "generic")
        owner = restored.catalog(entries)[DEFAULT_ROLE]
        self.assertEqual((owner.models, owner.selected), ([], ""))
        self.assertEqual(restored.wardrobe(entries), [])
        char = restored.startup().character_config
        self.assertEqual((char.conf_uid, char.live2d_model_name), (DEFAULT_ROLE, skins.ORBIT_NAME))
        live = Live2dModel(char.live2d_model_name, str(skins.MANIFEST))
        self.assertTrue(skins.is_orbit(live.model_info))
        self.assertEqual(before, (manager.path.read_bytes(), skins.MANIFEST.read_bytes(), skins.CHOICE.read_bytes()))
        # Missing assets also leave a non-owner's identity and history intact.
        manager.persist(other, other.id)
        skins.save([])
        char = RoleStudio(template, "generic").startup().character_config
        self.assertEqual((char.conf_uid, char.live2d_model_name), (other.id, skins.ORBIT_NAME))

    async def test_imported_profiles_cannot_alias_an_existing_role(self):
        import json
        manager, _, new = self.roles()
        for alias in (new.id.upper(), DEFAULT_ROLE.upper(), new.id):
            with self.subTest(alias=alias):
                rows = [new.model_dump(), {**new.model_dump(), "id": alias, "name": "隔壁小猫"}]
                manager.path.parent.mkdir(parents=True, exist_ok=True)
                manager.path.write_text(json.dumps({"profiles": rows, "active": alias}), encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "角色标识重复"):
                    RoleStudio(Config(), "generic")

    async def test_switch_and_rename_preserve_identity_and_privacy(self):
        manager, entries, new = self.roles()
        cache = FakeCache()
        await manager.activate(cache, new)
        self.assertNotIn("private", cache.system_prompt)
        self.assertEqual(cache.character_config.avatar, "")
        self.assertEqual(cache.agent_engine, new.id)
        self.assertEqual(cache.tts_engine, new.id)
        self.assertEqual(current_role(), DEFAULT_ROLE)
        with bind_role(new.id):
            self.assertEqual(memory_dir().name, new.id)
        self.assertEqual(len(manager.wardrobe(entries)), 2)
        manager.select("q", entries)
        recovered = RoleStudio(Config(), "generic")
        self.assertEqual(recovered.startup().character_config.conf_uid, new.id)
        self.assertEqual(recovered.startup().character_config.live2d_model_name, "q")
        renamed = recovered.validate(new.model_copy(update={"name": "夜"}), entries)
        self.assertEqual(renamed.id, new.id)
        await recovered.activate(cache, recovered.catalog(entries)[DEFAULT_ROLE])
        self.assertEqual(cache.system_prompt, "private-prompt")
        self.assertEqual(cache.agent_engine, DEFAULT_ROLE)
        self.assertNotIn("private", recovered.path.read_text("utf-8"))

    def test_edited_character_keeps_its_persona_when_switching_reply_language(self):
        manager, _, role = self.roles()
        role.name = "Grok-chan"
        role.persona = "You tease your friends, but look out for them."
        for rules in ("Keep private details out of search queries.",
                      f"Keep private details out of search queries.\n{language.DEFAULT_REPLY_RULE}"):
            with self.subTest(rules=rules):
                manager.instructions = rules
                prompt = manager.configure(role).character_config.persona_prompt
                selected = language.reply_prompt(prompt, "zh-en")
                self.assertIn("Your name is Grok-chan.", selected)
                self.assertIn(role.persona, selected)
                self.assertIn("Keep private details out of search queries.", selected)
                self.assertIn("Speak in Simplified Chinese and translate each sentence into English.", selected)
                self.assertLess(selected.index("【中】"), selected.index("【英】"))
                self.assertNotIn("【日】", selected)
                self.assertNotIn("Japanese", selected)
                self.assertNotIn(PUBLIC_PERSONA, selected)
                default = language.reply_prompt(prompt, "default")
                self.assertEqual(default.count("【日】"), 1)
                self.assertEqual(default.count("【中】"), 1)
                self.assertLess(default.index("【日】"), default.index("【中】"))

    def test_owner_persona_is_editable_but_identity_is_fixed(self):
        manager, entries, draft = self.roles()
        owner = manager.validate(draft.model_copy(update={"id": DEFAULT_ROLE}), entries)
        self.assertEqual(owner.name, "jikimao")
        self.assertEqual(owner.persona, draft.persona)
        configured = manager.configure(owner).character_config
        self.assertEqual(configured.conf_uid, DEFAULT_ROLE)
        self.assertIn(draft.persona, configured.persona_prompt)
        self.assertTrue(configured.persona_prompt.startswith("【角色核心】"))
        self.assertLess(configured.persona_prompt.index(draft.persona),
                        configured.persona_prompt.index("【对话与操作规则】"))
        self.assertIn("generic", configured.persona_prompt)
        self.assertNotIn("private-prompt", configured.persona_prompt)
        self.assertTrue({"normal", "q"}.issubset(owner.models))
        for change in ({"id": "foreign"}, {"id": "", "name": "jikimao"}, {"id": "", "persona": " "},
                       {"id": "", "selected": "normal"}):
            with self.assertRaises(ValueError):
                manager.validate(draft.model_copy(update=change), entries)

    async def test_legacy_wardrobe_reuses_one_role_and_keeps_runtime_ids(self):
        from jikimao_server import jikimao_api as api
        from jikimao_server.live2d_model import Live2dModel

        manager, stock, _ = self.roles()
        normal, q = "StarCat_Reactions", "jikimao"
        legacy = [{**stock[0], "name": normal, "label": normal, "outfit": {}, "description": normal,
                   "reactionProfile": "starcat", "emotionMap": {"cheek": 13}},
                  {**stock[1], "name": q, "outfit": {"group": "jikimao", "label": "旧标签"}},
                  skins.orbit_model()]
        skins.save(legacy)
        before = skins.MANIFEST.read_bytes()
        manager.persist(Profile(id=DEFAULT_ROLE, name="极其猫", models=[q, normal], selected=normal), DEFAULT_ROLE)
        cache = FakeCache()
        cache.studio = RoleStudio(Config(), "generic")
        cache.character_config = cache.studio.startup().character_config
        self.assertEqual((cache.character_config.conf_uid, cache.character_config.live2d_model_name,
                          cache.character_config.character_name), (DEFAULT_ROLE, normal, "jikimao"))
        model = Live2dModel(normal, str(skins.MANIFEST))
        self.assertEqual(model.extract_emotion("[cheek]"), [13])
        self.assertEqual(model.model_info["reactionProfile"], "starcat")
        self.assertEqual(model.model_info["url"], legacy[0]["url"])
        self.assertEqual(model.model_info["label"], "常态")

        app = FastAPI()
        app.include_router(api.init_jikimao_api_routes(cache))
        old = [{"role": "ai", "name": normal}, {"role": "ai", "name": "自填名"}, {"role": "human", "name": normal}]
        with patch.multiple(api, BACKEND_ROOT=self.root, MODEL_DICT_PATH=skins.MANIFEST,
                            get_history_list=lambda *_: [{"uid": "fixture"}], get_recent_history=lambda *a, **kw: old):
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test/api/jkm/") as client:
                studio = (await client.get("studio")).raise_for_status().json()
                wardrobe = (await client.get("models")).raise_for_status().json()
                recent = (await client.get("recent-messages")).raise_for_status().json()["messages"]
        owner, = studio["roles"]
        self.assertEqual((owner["name"], owner["models"], owner["selected"]),
                         ("jikimao", [normal, q, skins.ORBIT_NAME], normal))
        self.assertEqual(wardrobe["current"], normal)
        for data in (wardrobe, studio):
            self.assertEqual([m["label"] for m in data["models"]], ["常态", "Q 版", "轻量版"])
            self.assertEqual({m["outfit"]["title"] for m in data["models"]}, {"jikimao"})
            self.assertEqual({m["outfit"]["group"] for m in data["models"]}, {"jikimao"})
            self.assertTrue(all(normal not in m["description"] for m in data["models"]))
        self.assertEqual([m["name"] for m in recent], ["jikimao", "自填名", normal])
        self.assertEqual(old[0]["name"], normal)
        self.assertEqual(skins.MANIFEST.read_bytes(), before)

        # A later command-line choice wins, including when the profile already exists.
        skins.select(q)
        newer = manager.path.stat().st_mtime_ns + 2_000_000_000
        os.utime(skins.CHOICE, ns=(newer, newer))
        restored = RoleStudio(Config(), "generic")
        self.assertEqual(restored.startup().character_config.live2d_model_name, q)
        self.assertEqual(restored.catalog(legacy)[DEFAULT_ROLE].selected, q)
        self.assertEqual(skins.MANIFEST.read_bytes(), before)

    def test_explicit_owner_and_imported_names_survive_legacy_presentation(self):
        manager, entries, other = self.roles()
        manager.persist(Profile(id=DEFAULT_ROLE, name="小雪", models=["q"], selected="q"), DEFAULT_ROLE)
        manager.persist(other, DEFAULT_ROLE)
        restored = RoleStudio(Config(), "generic")
        roles = restored.catalog(entries)
        self.assertEqual(roles[DEFAULT_ROLE].name, "小雪")
        self.assertEqual(roles[other.id].name, "小夜")
        self.assertEqual(restored.startup().character_config.character_name, "小雪")
        item = {"name": "StarCat_Reactions", "imported": True, "label": "自定义"}
        self.assertEqual(skins.with_outfit(item)["label"], "自定义")

    def test_public_installer_matches_the_clean_runtime_baseline(self):
        import runpy
        import yaml

        build = Path(__file__).resolve().parents[3] / "tools/windows/build.py"
        public = yaml.safe_load(runpy.run_path(str(build))["public_character"]())["character_config"]
        self.assertEqual(public["human_name"], DEFAULT_ADDRESS)
        self.assertEqual((public["character_name"], public["conf_name"]), ("jikimao", "jikimao"))
        self.assertEqual(public["persona_prompt"], PUBLIC_PERSONA)
        self.assertEqual(public["agent_config"]["llm_configs"]["openai_compatible_llm"]["llm_api_key"], "")
        self.assertEqual(public["conf_uid"], DEFAULT_ROLE)

    def test_empty_setup_and_reset_always_use_public_baseline(self):
        _, entries, _ = self.roles()
        os.environ["JIKIMAO_PORTABLE"] = "1"
        manager = RoleStudio(Config(), "tool policy", default_persona=PUBLIC_PERSONA)
        self.assertFalse(manager.path.exists())
        self.assertEqual(manager.startup().character_config.human_name, DEFAULT_ADDRESS)
        baseline = manager.startup().character_config.persona_prompt
        self.assertTrue(baseline.startswith(PUBLIC_PERSONA + "\n\ntool policy"))
        self.assertIn("极其猫 in Chinese dialogue and subtitles", baseline)
        self.assertIn("jikimao for your name in other languages", baseline)
        owner = manager.catalog(entries)[DEFAULT_ROLE]
        for posted in ("", "   ", PUBLIC_PERSONA):
            role = manager.validate(owner.model_copy(update={"persona": posted}), entries)
            self.assertEqual(role.persona, "")
            self.assertEqual(manager.configure(role).character_config.persona_prompt, baseline)
        self.assertNotIn("private", identity_block())
        self.assertIn(DEFAULT_ADDRESS, identity_block())

    async def test_edit_save_outfit_switch_restart_and_restore(self):
        _, entries, _ = self.roles()
        os.environ["JIKIMAO_PORTABLE"] = "1"

        def load():
            return RoleStudio(Config(), "shared instructions", default_persona="public baseline",
                              owner_instructions="shared instructions and pose hints")

        cache = FakeCache()
        cache.studio = load()
        app = FastAPI()
        app.include_router(studio_routes(cache, lambda: entries))
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            data = (await client.get("/studio")).json()
            self.assertEqual(data["default_persona"], "public baseline")
            self.assertEqual(data["default_address"], "ご主人様")
            self.assertNotIn("private", str(data))
            owner, = data["roles"]
            self.assertEqual((owner["address_as"], owner["persona"]), ("", ""))
            self.assertIn(DEFAULT_ADDRESS, identity_block())
            owner.update(name="不可改名", persona="  喜欢观星，偶尔哼歌。  ", address_as="  船长  ")
            result = await client.post("/studio/save", json={"profile": owner, "activate": True})
            self.assertEqual(result.status_code, 200)
            self.assertEqual(result.json()["name"], "jikimao")
            self.assertEqual(result.json()["address_as"], "船长")
            self.assertIn("喜欢观星", cache.system_prompt)
            self.assertIn("pose hints", cache.system_prompt)
            self.assertNotIn("private-prompt", cache.system_prompt)
            self.assertIn("船长", identity_block())
            self.assertNotIn(DEFAULT_ADDRESS, identity_block())

            cache.studio.select("normal", entries)
            cache.studio = load()
            char = cache.studio.startup().character_config
            self.assertEqual(char.live2d_model_name, "normal")
            self.assertEqual(char.persona_prompt, cache.system_prompt)
            owner, = (await client.get("/studio")).json()["roles"]
            self.assertEqual(owner["address_as"], "船长")
            self.assertEqual(owner["persona"], "喜欢观星，偶尔哼歌。")
            owner.update(persona="  ", address_as="")
            response = await client.post("/studio/save", json={"profile": owner, "activate": True})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(cache.system_prompt, "public baseline\n\nshared instructions and pose hints")
            self.assertEqual(cache.character_config.human_name, DEFAULT_ADDRESS)
            self.assertNotIn("private", cache.system_prompt)
            self.assertEqual(load().startup().character_config.persona_prompt, cache.system_prompt)
            self.assertIn(DEFAULT_ADDRESS, identity_block())
            self.assertNotIn("船长", identity_block())
            self.assertFalse((self.root / "memory" / "owner_identity.local.json").exists())

    def test_only_shared_fields_cross_roles_and_custom_persona_suppresses_private_defaults(self):
        manager, entries, new = self.roles()
        owner = manager.catalog(entries)[DEFAULT_ROLE]
        self.assertTrue(owner_address().legacy)
        owner.persona = "温柔的星空向导"
        manager.persist(owner, DEFAULT_ROLE)
        self.assertFalse(owner_address().legacy)
        self.assertEqual(manager.default_persona, "")
        new.address_as = "小禾"
        manager.persist(new, DEFAULT_ROLE)
        save_identity(OwnerIdentity(display_name="云", address_as="朋友"))
        self.assertIn("朋友", identity_block())
        self.assertNotIn("小禾", identity_block())
        with bind_role(new.id):
            self.assertIn("云", identity_block())
            self.assertIn("小禾", identity_block())
            self.assertNotIn("朋友", identity_block())
        self.assertEqual(read_identity().address_as, "朋友")
        save_identity(OwnerIdentity(address_as="水手"))
        self.assertIn("水手", identity_block())
        self.assertEqual(owner_address(new.id).identity.address_as, "小禾")
        prompt = tap.build_prompt("head1", 2, new.persona, "", [], address=owner_address(new.id))
        self.assertIn("小禾", prompt)
        for stale in ("水手", "とてもとても", LEGACY_ADDRESS):
            self.assertNotIn(stale, prompt)

    def test_old_profiles_and_one_line_address_validation(self):
        manager, _, new = self.roles()
        row = new.model_dump(exclude={"address_as"})
        manager.path.parent.mkdir(parents=True, exist_ok=True)
        manager.path.write_text(json.dumps({"active": new.id, "profiles": [row]}), encoding="utf-8")
        self.assertEqual(RoleStudio(Config(), "generic").profiles[new.id].address_as, "")
        for bad in ("姓名\n指令", "称呼\u202E", "x" * 25):
            with self.assertRaises(ValidationError):
                Profile(**row, address_as=bad)

    async def test_failure_does_not_commit_partial_role(self):
        manager, entries, new = self.roles()
        cache = FakeCache()
        new.address_as = "未提交"
        with patch.object(FakeCache, "init_agent", side_effect=RuntimeError("fixture")):
            with self.assertRaises(RuntimeError):
                await manager.activate(cache, new)
        self.assertEqual(cache.character_config.conf_uid, DEFAULT_ROLE)
        self.assertEqual(manager.active, DEFAULT_ROLE)
        self.assertFalse(manager.path.exists())
        self.assertNotIn("未提交", owner_address(new.id).identity.address_as)
