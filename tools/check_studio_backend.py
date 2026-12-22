"""Exercise the authenticated API with real model exports and isolated on-disk profiles."""
import asyncio
import os
from pathlib import Path
import shutil
import sys
import tempfile
from unittest.mock import patch

import httpx
from loguru import logger

import preview_server as preview


async def exercise(source, temp):
    preview.prepare()
    os.environ.update(JIKIMAO_MEMORY_DIR=str(temp / "memory"), JIKIMAO_HISTORY_DIR=str(temp / "history"),
                      JIKIMAO_DEV_PREVIEW="1", JIKIMAO_DESKTOP_SESSION="fixture-only",
                      JIKIMAO_PROVIDER="gemini", GEMINI_API_KEY="offline-fixture",
                      JIKIMAO_BUDGET_DB=str(temp / "budget.sqlite3"))
    from src.jikimao_server import jikimao_api as api, skin_library as skins
    from src.jikimao_server.memory_scope import bind_role, facts_path
    entries = {r["name"]: r for r in skins.read(skins.MANIFEST)}
    original = skins.manifest_path(skins.SERVER, entries["jikimao"])
    normal = skins.manifest_path(skins.SERVER, entries["StarCat_Reactions"])
    for file in skins.files(original):
        dest = temp / file.relative_to(skins.SERVER)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(file, dest)
    config_path = source / "body/jikimao-server/conf.yaml"
    with (patch.multiple(skins, SERVER=temp, MANIFEST=temp / "model_dict.json", CHOICE=temp / "skin.local.json"),
          patch.multiple(api, BACKEND_ROOT=temp, MODEL_DICT_PATH=temp / "model_dict.json")):
        skins.save([entries["jikimao"]])
        server = preview.create_server(config_path)
        cache = server.default_context_cache
        cache.config = server.config
        cache.character_config = server.config.character_config
        cache.system_config = server.config.system_config
        owner = cache.character_config.conf_uid
        with bind_role(owner):
            facts_path().parent.mkdir(parents=True, exist_ok=True)
            facts_path().write_text("fixture-owner-only", "utf-8")
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app),
                                     base_url="http://127.0.0.1:12493/api/jkm/") as client:
            assert (await client.get("studio")).status_code == 403
            client.headers["X-Jikimao-Desktop"] = "fixture-only"
            db = (await client.get("studio")).raise_for_status().json()
            assert db["active"] == owner and not db["roles"][0]["persona"]
            for path in (original, normal):
                res = await client.post("studio/import", json={"path": str(path)})
                if res.status_code != 200:
                    print("Failed import", res.status_code, res.json().get("detail", "")[:90])
                item = res.raise_for_status().json()["item"]
                print("Imported rig", len(item["motions"]), "groups", len(item["expressions"]), "expressions")
            rig = item["name"]
            binding = dict(model=rig, label="fixture", emotions={"joy": 4},
                           touch={"head": "TapHead", "body": "TapBody"})
            assert (await client.post("studio/bindings", json=binding)).raise_for_status().json()["emotionMap"] == {"joy": 4}
            draft = dict(name="fixture", persona="Test persona", models=[rig], selected=rig)
            saved = (await client.post("studio/save", json=dict(profile=draft, activate=False))).raise_for_status().json()
            assert (await client.get("studio")).json()["active"] == owner
            (await client.post("studio/save", json=dict(profile=saved, activate=True))).raise_for_status()
            assert cache.character_config.conf_uid == saved["id"] and "Test persona" in cache.system_prompt
            assert "fixture-owner-only" not in cache.agent_engine._system
            assert cache.live2d_model.extract_emotion("[joy]") == [4]
            assert cache.tts_engine.path.parent.name == saved["id"]
            transport = cache.agent_engine._llm
            (await client.post("studio/save", json=dict(profile=saved, activate=True))).raise_for_status()
            assert cache.agent_engine._llm is transport
            assert cache.agent_engine._live2d_model is cache.live2d_model
            assert cache.agent_engine._memory == []
            assert (await client.get("models", params={"role_id": owner})).status_code == 409
            models = (await client.get("models", params={"role_id": saved["id"]})).raise_for_status().json()
            assert models["role_id"] == saved["id"]
            assert models["current"] == rig and len(models["models"]) == 1
            for stale in ({}, {"role_id": owner}):
                assert (await client.post("switch-model", json=dict(name=rig, persist=True, **stale))).status_code == 409
            assert (await client.post("switch-model", json=dict(name="jikimao", persist=True, role_id=saved["id"]))).status_code == 404
            assert not (await client.get("recent-messages")).json()["messages"]
            os.environ["JIKIMAO_DESKTOP_SESSION"] = "fixture-only"
            restart = preview.create_server(config_path)
            assert restart.config.character_config.conf_uid == saved["id"]
            assert restart.config.character_config.live2d_model_name == rig
            (await client.post("studio/save", json=dict(profile=db["roles"][0], activate=True))).raise_for_status()
            assert cache.character_config.conf_uid == owner and "Test persona" not in cache.system_prompt
            assert cache.live2d_model.model_info["name"] == "jikimao"
            print("Desktop authorization, profile switch, independent voice, history, wardrobe, restart and restore OK")


def main():
    logger.remove()
    source = Path(sys.argv[1]).resolve()
    with tempfile.TemporaryDirectory(dir=preview.ROOT / ".runtime/temp") as folder:
        try:
            asyncio.run(exercise(source, Path(folder)))
        except Exception as exc:
            import traceback
            print(type(exc).__name__, [(Path(t.filename).name, t.lineno)
                                       for t in traceback.extract_tb(exc.__traceback__)[-6:]])
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
