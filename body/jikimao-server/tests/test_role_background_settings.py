"""Role-bound background preferences. All endpoints and stores are synthetic."""
from contextlib import ExitStack
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from jikimao_server import backend_api as api, background_settings as prefs, initiative, task_budget
from jikimao_server.memory_scope import DEFAULT_ROLE, bind_role
from jikimao_server.model_policy import DEFAULT_PROXY, GEMINI_API, GEMINI_FLASH, GEMINI_HELIUM, XAI_API


def options(*, watch="", limit=20, **kwargs):
    tasks = {task: {"limit": limit - 1, "model": watch if task == "watch" else ""} for task in prefs.TASKS}
    return prefs.BackgroundOptions(profile="balanced", limit=limit, tasks=tasks, **kwargs)


class RoleBackgroundTests(TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        use = stack.enter_context
        self.root = Path(use(TemporaryDirectory())).resolve()
        self.original = self.root / "original.json"
        self.other = self.root / "memory" / "roles" / "second" / "background.local.json"
        use(patch.dict(os.environ))
        for key in tuple(os.environ):
            if key.startswith("JIKIMAO_"):
                del os.environ[key]
        os.environ.update(JIKIMAO_MEMORY_DIR=str(self.root / "memory"),
                          JIKIMAO_SETTINGS_FILE=str(self.original), JIKIMAO_BUDGET_DB=str(self.root / "db"))
        use(patch.object(api, "_configured", api._Configured()))
        use(patch.multiple(prefs, _active={}, _role_options={}))
        use(patch.multiple(initiative, _running={}, _cast_version=0, _speech_version=0, _facts_version=0))

    @staticmethod
    def activate(role, *, url=GEMINI_API, model=GEMINI_FLASH, background=True):
        api.configure_backend(url, "synthetic", model, role_id=role, scoped=True, background=background)
        prefs.load_preferences()

    def test_same_provider_separate_settings_across_restart(self):
        self.activate(DEFAULT_ROLE)
        prefs.save_preferences(options(watch=GEMINI_HELIUM, initiative="active", auto_cast=True,
                                       watch_facts=True, efforts={"chat": "high"}, watch_parallels="off"))
        original = self.original.read_bytes()
        version = initiative.version("cast")
        self.activate("second")
        self.assertGreater(initiative.version("cast"), version)
        fresh = prefs.panel_state()
        self.assertEqual((fresh["role_id"], fresh["profile"], fresh["initiative"]), ("second", "low", "low"))
        self.assertFalse(fresh["auto_cast"] or fresh["watch_facts"])
        self.assertEqual(fresh["total"]["limit"], task_budget._TOTAL)
        self.assertEqual(fresh["tasks"]["watch"]["override"], "")
        self.assertEqual(fresh["foreground"]["chat"]["effort_override"], "auto")
        self.assertFalse(self.other.exists())
        prefs.save_preferences(options(limit=31, watch=GEMINI_FLASH, initiative="quiet",
                                       watch_parallels="asked", efforts={"chat": "medium", "watch": "low"}))
        self.assertEqual(self.original.read_bytes(), original)
        self.assertNotIn("synthetic", self.other.read_text("utf-8"))
        self.assertNotIn(GEMINI_API, self.other.read_text("utf-8"))
        prefs._role_options.clear()
        self.activate(DEFAULT_ROLE)
        owner = prefs.panel_state()
        self.assertEqual(owner["initiative"], "active")
        self.assertEqual(owner["tasks"]["watch"]["model"], GEMINI_HELIUM)
        self.assertEqual(owner["foreground"]["chat"]["effort"], "high")
        self.activate("second")
        state = prefs.panel_state()
        self.assertEqual((state["total"]["limit"], state["tasks"]["watch"]["limit"]), (31, 30))
        self.assertEqual((state["initiative"], state["watch_parallels"]), ("quiet", "asked"))
        self.assertEqual(state["foreground"]["chat"]["effort"], "medium")
        self.assertEqual(api.backend_api("watch").model, GEMINI_FLASH)
        self.assertEqual(api.backend_api("watch").effort, "low")

    def test_owner_launch_overrides_stay_with_original_role(self):
        os.environ.update(JIKIMAO_WATCH_MODEL=GEMINI_HELIUM, JIKIMAO_CHAT_EFFORT="high",
                          JIKIMAO_INITIATIVE="active", JIKIMAO_BG_DAILY_LIMIT="1",
                          JIKIMAO_WATCH_DAILY_LIMIT="1", JIKIMAO_WATCH_AUTO_CAST="1",
                          JIKIMAO_WATCH_FALLBACK_MODEL=GEMINI_FLASH, JIKIMAO_MODEL_PROFILE="quality")
        self.activate(DEFAULT_ROLE)
        original = prefs.panel_state()
        self.assertTrue(original["total"]["limit_locked"])
        self.assertTrue(original["auto_cast"])
        self.assertEqual(original["tasks"]["watch"]["model"], GEMINI_HELIUM)
        self.activate("second", url=XAI_API, model="grok-4.7")
        fresh = prefs.panel_state()
        self.assertEqual((fresh["foreground_endpoint"], fresh["foreground_model"]), (XAI_API, "grok-4.7"))
        self.assertEqual(fresh["foreground"]["chat"]["effort"], "low")
        self.assertEqual(fresh["foreground"]["vision"]["effort"], "low")
        self.assertEqual(fresh["tasks"]["watch"]["effort"], "low")
        self.assertEqual(fresh["watch_reply_model"], "grok-4.7")
        self.assertFalse(fresh["profile_locked"] or fresh["auto_cast"] or fresh["total"]["limit_locked"])
        self.assertFalse(fresh["foreground"]["chat"]["effort_locked"])
        self.assertEqual(fresh["tasks"]["watch"]["limit"], task_budget._TASKS["watch"])
        self.assertEqual(api.backend_api("watch").fallback, "")
        prefs.save_preferences(options(limit=37, watch="grok-4.6", watch_reply="deep", initiative="quiet"))
        self.assertEqual(prefs.panel_state()["watch_reply_model"], "grok-4.6")
        self.assertNotIn("gemini", self.other.read_text("utf-8"))
        self.activate(DEFAULT_ROLE)
        self.assertEqual(prefs.panel_state()["total"]["limit"], 1)

    def test_background_disabled_keeps_foreground_and_remembers_service(self):
        self.activate("second", url=XAI_API, model="grok-4.7")
        prefs.save_preferences(options(watch="grok-4.6"))
        self.activate("second", url=XAI_API, model="grok-4.7", background=False)
        state = prefs.panel_state()
        self.assertEqual(state["foreground"]["chat"]["model"], "grok-4.7")
        self.assertEqual((state["watch_reply_model"], state["destination"]), ("", ""))
        self.assertTrue(all(not item["model"] and not item["override"] for item in state["tasks"].values()))
        prefs.save_preferences(options(limit=7))
        self.activate("second", url=XAI_API, model="grok-4.7")
        self.assertEqual(prefs.panel_state()["watch_reply_model"], "grok-4.6")
        self.assertEqual(prefs.panel_state()["total"]["limit"], 7)
        api.configure_backend(DEFAULT_PROXY, "", "proxy-only", role_id="second", scoped=True, foreground_only=True)
        self.assertFalse(prefs.panel_state()["watch_reply_model"])

    def test_bound_legacy_scope_and_explicit_test_root(self):
        os.environ.pop("JIKIMAO_MEMORY_DIR")
        api.configure_backend(GEMINI_API, "synthetic", GEMINI_FLASH, background=True)
        with bind_role("second"):
            prefs.save_preferences(options(limit=14))
            self.assertEqual(prefs.panel_state()["role_id"], "second")
        other = self.root / "roles" / "second" / "background.local.json"
        self.assertEqual(json.loads(other.read_bytes())["limit"], 14)
        self.assertFalse(self.original.exists())
        self.assertEqual(prefs.panel_state()["total"]["limit"], task_budget._TOTAL)

    def test_abandoned_scope_cannot_read_or_write_the_new_role(self):
        self.activate("second")
        prefs.save_preferences(options(limit=91, initiative="active"))
        before = self.other.read_bytes()
        with bind_role(DEFAULT_ROLE):
            self.assertEqual(prefs.effective_env()["JIKIMAO_BG_DAILY_LIMIT"], "0")
            self.assertEqual(initiative.mode(), "quiet")
            with self.assertRaises(ValueError):
                prefs.save_preferences(options())
            with self.assertRaises(ValueError):
                prefs.panel_state()
        self.assertEqual(self.other.read_bytes(), before)
        self.assertFalse(self.original.exists())
        self.assertEqual(prefs.panel_state()["initiative"], "active")

    def test_new_connection_during_panel_read_discards_mixed_response(self):
        self.activate("second")
        snapshot = task_budget.snapshot

        def switch():
            api.configure_backend(XAI_API, "synthetic", "grok-4.7", role_id=DEFAULT_ROLE, scoped=True)
            return snapshot()

        with patch.object(task_budget, "snapshot", switch), self.assertRaises(ValueError):
            prefs.panel_state()

    def test_connection_change_during_save_cannot_move_settings_between_services(self):
        self.activate("second")
        select = prefs._selected_models

        def switch(active, endpoint):
            api.configure_backend(XAI_API, "synthetic", "grok-4.7", role_id="second", scoped=True)
            return select(active, endpoint)

        with patch.object(prefs, "_selected_models", switch), self.assertRaises(ValueError):
            prefs.save_preferences(options(watch=GEMINI_HELIUM))
        self.assertFalse(self.other.exists())
        self.assertFalse(self.original.exists())
