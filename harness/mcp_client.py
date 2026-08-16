"""Thin wrapper around the eura-profile-injection MCP.

The one thing this module exists to enforce:

    The MCP NEVER raises on a business error. Every tool wraps its body in
    `except ProfileError as e: return {"error": str(e)}` — deliberately, because
    "a harness door must report its failure, never raise into the client".

    So `CallToolResult.isError` is False even when the call failed. A harness
    that trusts isError will happily record a scenario where nothing was seeded
    and every turn no-opped, and it will look like a pass.

Every call here checks for an "error" key and raises MCPToolError.
"""
from __future__ import annotations

import json
import os
import sys
from contextlib import AsyncExitStack
from pathlib import Path
from typing import Any

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

BACKEND_DIR = Path.home() / "eura-repo" / "backend"


class MCPToolError(RuntimeError):
    """A tool returned {"error": ...} — the MCP's way of reporting failure."""

    def __init__(self, tool: str, message: str, payload: dict | None = None):
        super().__init__(f"{tool}: {message}")
        self.tool = tool
        self.message = message
        self.payload = payload or {}


class MCPClient:
    """Spawns the MCP once and drives it over stdio for the life of the run.

    Subclasses point at a different server by overriding SERVER_MODULE — the
    pipeline audit needs `board_mcp.server` (eura-board), which carries the
    inspect_* tools, while this default is the profile-injection server.
    """

    SERVER_MODULE = "eura_mcp.server"

    def __init__(self, backend_dir: Path | None = None, python: str | None = None):
        self.backend_dir = Path(backend_dir or BACKEND_DIR)
        self.python = python or sys.executable
        self._stack: AsyncExitStack | None = None
        self.session: ClientSession | None = None
        self.tool_names: list[str] = []

    async def spawn(self) -> list[str]:
        """Start the MCP subprocess and initialize the session.

        Cold start is slow (~30-60s): the server loads FASHN + FashionCLIP at
        import. One spawn per orchestrator invocation amortizes that across all
        scenarios in the batch.
        """
        if not self.backend_dir.exists():
            raise FileNotFoundError(f"backend dir not found: {self.backend_dir}")

        params = StdioServerParameters(
            command=self.python,
            args=["-m", self.SERVER_MODULE],
            cwd=str(self.backend_dir),
            env={**os.environ, "PYTHONUNBUFFERED": "1"},
        )
        self._stack = AsyncExitStack()
        read, write = await self._stack.enter_async_context(stdio_client(params))
        self.session = await self._stack.enter_async_context(ClientSession(read, write))
        await self.session.initialize()
        tools = await self.session.list_tools()
        self.tool_names = sorted(t.name for t in tools.tools)
        return self.tool_names

    async def close(self) -> None:
        if self._stack is not None:
            await self._stack.aclose()
            self._stack = None
            self.session = None

    # ---- internals -----------------------------------------------------

    async def _call(self, tool: str, args: dict[str, Any]) -> dict:
        if self.session is None:
            raise RuntimeError("MCPClient.spawn() must be awaited before calling tools")

        result = await self.session.call_tool(tool, args)

        # Protocol-level failure (rare — usually a bad tool name / schema).
        if getattr(result, "isError", False):
            raise MCPToolError(tool, f"MCP protocol error: {_flatten(result)!r}")

        payload = _parse(result)

        # Business-level failure — the case that actually happens.
        if isinstance(payload, dict) and "error" in payload:
            raise MCPToolError(tool, str(payload["error"]), payload)

        return payload if isinstance(payload, dict) else {"_raw": payload}

    # ---- tools ---------------------------------------------------------

    async def reset(self, user_id: str) -> dict:
        return await self._call("reset", {"user_id": user_id})

    async def set_profile(self, user_id: str, persona: dict[str, Any]) -> dict:
        return await self._call("set_profile", {"user_id": user_id, **persona})

    async def set_scenario(self, user_id: str, scenario: dict[str, Any]) -> dict:
        return await self._call("set_scenario", {"user_id": user_id, **scenario})

    async def set_camera(self, user_id: str, **kwargs: Any) -> dict:
        return await self._call("set_camera", {"user_id": user_id, **kwargs})

    async def send_message(self, user_id: str, text: str, **kwargs: Any) -> dict:
        return await self._call("send_message", {"user_id": user_id, "text": text, **kwargs})

    async def inspect_state(self, user_id: str) -> dict:
        return await self._call("inspect_state", {"user_id": user_id})

    async def end_session(self, user_id: str) -> dict:
        return await self._call("end_session", {"user_id": user_id})


# ---- helpers -----------------------------------------------------------


def _flatten(result: Any) -> str:
    parts = []
    for c in getattr(result, "content", []) or []:
        t = getattr(c, "text", None)
        if t:
            parts.append(t)
    return "\n".join(parts)


def _parse(result: Any) -> Any:
    """MCP returns content blocks; the tools return JSON-encoded dicts."""
    structured = getattr(result, "structuredContent", None)
    if isinstance(structured, dict):
        # FastMCP wraps bare returns under "result"
        return structured.get("result", structured)

    text = _flatten(result)
    if not text:
        return {}
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return {"_text": text}
