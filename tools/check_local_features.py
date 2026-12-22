"""On-device checks for the local preview. No live API calls or desktop actions."""
import asyncio
import os
from pathlib import Path
import sys

import httpx
from loguru import logger

import preview_server as preview


async def check(installed):
    logger.remove()
    preview.prepare()
    os.environ.update(JIKIMAO_DEV_PREVIEW="1", JIKIMAO_DESKTOP_SESSION="fixture-only",
                      JIKIMAO_PROVIDER="gemini", JIKIMAO_USE_INSTALLED_GEMINI="1")
    app = preview.create_server(installed / "body/jikimao-server/conf.yaml")
    from src.jikimao_server import companion_tools, companion_images, jikimao_tap, skin_library
    from src.jikimao_server.tts import reading_fix
    from src.jikimao_server.live2d_model import Live2dModel

    print("Catalog", len(companion_tools.catalog()))
    for path in (jikimao_tap.LINES_FILE, reading_fix.RULE_FILE):
        if path.parent != preview.ROOT or not path.is_file():
            raise ValueError("Local text assets missing")
        print(path.name, "matches original" if (installed / path.name).read_bytes() == path.read_bytes()
              else "locally customized")
    reading_fix._load()
    print("Reading rules", sum(len(reading_fix._cache[k]) for k in ("plain", "regex")),
          "tap lines", sum(len(v) for v in jikimao_tap.load_lines().values()))
    entries = skin_library.read(skin_library.MANIFEST)
    for item in entries:
        model = Live2dModel(item["name"])
        if model.model_info["name"] != item["name"]:
            raise ValueError("Skin initialization failed")
    app.default_context_cache.character_config = app.config.character_config
    if app.config.character_config.live2d_model_name != skin_library.preferred():
        raise ValueError("Different startup skin")
    chosen = app.config.character_config.live2d_model_name
    current = next(item for item in entries if item["name"] == chosen)
    print("Startup skin", skin_library.with_outfit(current).get("label") or chosen)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app.app), base_url="http://127.0.0.1:12493") as api:
        if (await api.get("/api/jkm/models")).status_code != 403:
            raise RuntimeError("Desktop session not enforced")
        api.headers["X-Jikimao-Desktop"] = "fixture-only"
        for route, key in [("gallery", "images"), ("models", "models"), ("tool-permissions", None)]:
            res = await api.get("/api/jkm/" + route)
            data = res.raise_for_status().json()
            size = len(data[key] if key else data)
            print(route, res.status_code, size)
            if route == "gallery" and size != min(60, len(companion_images.gallery_files())):
                raise ValueError("Different startup role and gallery owner")
        for item in entries:
            if item.get("reactionProfile") == "starcat":
                rig = Live2dModel(item["name"])
                if rig.extract_emotion("[joy][star][wink_r][wink_l][cheek]") != [4, 6, 11, 12, 13]:
                    raise RuntimeError("jikimao 常态表情映射失败")
                model = skin_library.manifest_path(skin_library.SERVER, item)
                files = skin_library.files(model)
                for file in files:
                    url = "/" + file.relative_to(skin_library.SERVER).as_posix()
                    asset = (await api.get(url)).raise_for_status()
                    if asset.content != file.read_bytes():
                        raise RuntimeError("Incorrect model asset returned")
                print("jikimao 常态运行文件", len(files), "个，表情标签正常")
            data = {"name": item["name"], "persist": False, "role_id": app.config.character_config.conf_uid}
            res = await api.post("/api/jkm/switch-model", json=data)
            print("Skin switch", skin_library.with_outfit(item).get("label") or item["name"], res.status_code)
            if res.raise_for_status().json()["model_info"]["name"] != data["name"]:
                raise RuntimeError("Skin did not switch")


if __name__ == "__main__":
    try:
        asyncio.run(check(Path(sys.argv[1]).resolve()))
    except Exception as exc:
        import traceback
        print(type(exc).__name__, [(Path(t.filename).name, t.lineno) for t in traceback.extract_tb(exc.__traceback__)[-4:]])
        sys.exit(1)
