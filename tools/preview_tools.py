"""Read-only stdio discovery for clients inspecting the desktop tool catalog.

Actual execution is scoped to a conversation inside the desktop process. External
stdio callers have neither a user turn nor permission to operate the desktop.
"""
import asyncio
from pathlib import Path
import sys

from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "body/jikimao-server/src"))
from jikimao_server.companion_tools import catalog  # noqa: E402

server = Server("jikimao")


@server.list_tools()
async def list_tools():
    return catalog()


async def main():
    async with stdio_server() as (reader, writer):
        await server.run(reader, writer, server.create_initialization_options())


if __name__ == "__main__":
    asyncio.run(main())
