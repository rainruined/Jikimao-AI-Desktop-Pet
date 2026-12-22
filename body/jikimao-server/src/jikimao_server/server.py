"""
jikimao-server Server
========================
This module contains the WebSocket server for jikimao-server, which handles
the WebSocket connections, serves static files, and manages the web tool.
It uses FastAPI for the server and Starlette for static file serving.
"""

import asyncio
import os
import shutil

from fastapi import FastAPI
from starlette.middleware.cors import CORSMiddleware
from starlette.responses import Response
from starlette.staticfiles import StaticFiles as StarletteStaticFiles

from .routes import init_client_ws_route, init_webtool_routes, init_proxy_route
from .jikimao_api import init_jikimao_api_routes
from .service_context import ServiceContext
from .config_manager.utils import Config


# Create a custom StaticFiles class that adds CORS headers
class CORSStaticFiles(StarletteStaticFiles):
    """
    Static files handler that adds CORS headers to all responses.
    Needed because Starlette StaticFiles might bypass standard middleware.
    """

    async def get_response(self, path: str, scope):
        response = await super().get_response(path, scope)

        # Add CORS headers to all responses
        response.headers["Access-Control-Allow-Origin"] = "*"
        response.headers["Access-Control-Allow-Methods"] = "GET, OPTIONS"
        response.headers["Access-Control-Allow-Headers"] = "*"

        if path.endswith(".js"):
            response.headers["Content-Type"] = "application/javascript"

        return response


class AvatarStaticFiles(CORSStaticFiles):
    """
    Avatar files handler with security restrictions and CORS headers
    """

    async def get_response(self, path: str, scope):
        allowed_extensions = (".jpg", ".jpeg", ".png", ".gif", ".svg")
        if not any(path.lower().endswith(ext) for ext in allowed_extensions):
            return Response("Forbidden file type", status_code=403)
        response = await super().get_response(path, scope)
        return response


class WebSocketServer:
    """
    API server for jikimao-server. This contains the websocket endpoint for the client, hosts the web tool, and serves static files.

    Creates and configures a FastAPI app, registers all routes
    (WebSocket, web tools, proxy) and mounts static assets with CORS.

    Args:
        config (Config): Application configuration containing system settings.
        default_context_cache (ServiceContext, optional):
            Pre‑initialized service context for sessions' service context to reference to.
            **If omitted, `initialize()` method needs to be called to load service context.**

    Notes:
        - If default_context_cache is omitted, call `await initialize()` to load service context cache.
        - Use `clean_cache()` to clear and recreate the local cache directory.
    """

    def __init__(self, config: Config, default_context_cache: ServiceContext = None):
        from contextlib import asynccontextmanager
        from .background_transport import close_background_clients

        @asynccontextmanager
        async def lifespan(app):
            try:
                yield
            finally:
                await close_background_clients()
                from .agent.stateless_llm.openai_compatible_llm import AsyncLLM
                agent = getattr(self.default_context_cache, "agent_engine", None)
                if isinstance(llm := getattr(agent, "_llm", None), AsyncLLM):
                    await llm.close()

        self.app = FastAPI(title="Jikimao Pet Server", lifespan=lifespan)
        self.config = config
        self.default_context_cache = (
            default_context_cache or ServiceContext()
        )  # Use provided context or initialize a new empty one waiting to be loaded
        # It will be populated during the initialize method call

        # Add global CORS middleware
        self.app.add_middleware(
            CORSMiddleware,
            allow_origins=["null"],
            allow_origin_regex=r"http://(?:localhost|127\.0\.0\.1)(?::[0-9]+)?",
            allow_credentials=False,
            allow_methods=["*"],
            allow_headers=["*"],
        )

        # Include routes, passing the context instance
        # The context will be populated during the initialize step
        self.app.include_router(
            init_client_ws_route(default_context_cache=self.default_context_cache),
        )
        self.app.include_router(
            init_webtool_routes(default_context_cache=self.default_context_cache),
        )
        # 极其猫补丁：独立前端管理 API（皮套/角色/图廊/API导入）
        self.app.include_router(
            init_jikimao_api_routes(default_context_cache=self.default_context_cache),
        )

        from .watch_calendar_api import watch_calendar_routes
        self.app.include_router(watch_calendar_routes(self.default_context_cache))
        from .memory_cards_api import memory_card_routes
        self.app.include_router(memory_card_routes(self.default_context_cache))

        # Initialize and include proxy routes if proxy is enabled
        system_config = config.system_config
        if hasattr(system_config, "enable_proxy") and system_config.enable_proxy:
            # Construct the server URL for the proxy
            host = system_config.host
            port = system_config.port
            server_url = f"ws://{host}:{port}/client-ws"
            self.app.include_router(
                init_proxy_route(server_url=server_url),
            )

        # Mount cache directory first (to ensure audio file access)
        if not os.path.exists("cache"):
            os.makedirs("cache")
        self.app.mount(
            "/cache",
            CORSStaticFiles(directory="cache"),
            name="cache",
        )

        # Mount static files with CORS-enabled handlers
        self.app.mount(
            "/live2d-models",
            CORSStaticFiles(directory="live2d-models"),
            name="live2d-models",
        )
        self.app.mount(
            "/bg",
            CORSStaticFiles(directory="backgrounds"),
            name="backgrounds",
        )
        self.app.mount(
            "/avatars",
            AvatarStaticFiles(directory="avatars"),
            name="avatars",
        )

        # 极其猫补丁：把生成的图片挂成静态目录，前端才能用 http 地址显示
        if not os.path.exists("generated-images"):
            os.makedirs("generated-images")
        self.app.mount(
            "/generated-images",
            CORSStaticFiles(directory="generated-images"),
            name="generated-images",
        )

        # Mount web tool directory separately from frontend
        self.app.mount(
            "/web-tool",
            CORSStaticFiles(directory="web_tool", html=True),
            name="web_tool",
        )

        # Mount main frontend last (as catch-all)
        self.app.mount(
            "/",
            CORSStaticFiles(directory="frontend", html=True),
            name="frontend",
        )

    async def initialize(self):
        """Asynchronously load the service context from config.
        Calling this function is needed if default_context_cache was not provided to the constructor."""
        from .backend_api import configure_backend
        from .background_settings import load_preferences

        cfg = getattr(self.config.character_config.agent_config.llm_configs, "openai_compatible_llm", None)
        studio = getattr(self.default_context_cache, "studio", None)
        if studio is not None:
            studio.connections.activate(self.config.character_config)
        else:
            load_preferences()
        if studio is None and cfg is not None:
            from .model_policy import GEMINI_API, normalize_endpoint
            direct = (os.getenv("JIKIMAO_PROVIDER") == "gemini" and
                      normalize_endpoint(cfg.base_url) == GEMINI_API)
            # New downloads start without permission for background model calls.
            local = getattr(cfg, "local_model", False)
            background = getattr(cfg, "local_background", False) if local else direct
            configure_backend(cfg.base_url, cfg.llm_api_key, cfg.model, local_model=local,
                              background=background and os.getenv("JIKIMAO_PORTABLE") != "1")
        await self.default_context_cache.load_from_config(self.config)

        # 极其猫补丁：每天第一次启动时，在后台把之前的对话压成长期记忆
        from .jikimao_memory import start_daily_summary

        from .memory_scope import bind_role
        with bind_role(self.config.character_config.conf_uid):
            start_daily_summary()
        if studio is not None:
            self._housekeeping = asyncio.create_task(studio.tidy())

    @staticmethod
    def clean_cache():
        """Clean the cache directory by removing and recreating it."""
        cache_dir = "cache"
        if os.path.exists(cache_dir):
            shutil.rmtree(cache_dir)
            os.makedirs(cache_dir)
