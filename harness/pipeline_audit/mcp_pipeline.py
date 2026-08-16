"""MCP wrappers for the pipeline audit.

**Correction to the phase brief.** The brief specifies running the inspect
stages on `eura-profile-injection`. They are not there. All six `inspect_*`
tools live on **`eura-board`** (`backend/board_mcp/server.py`), and
`eura-profile-injection` (`backend/eura_mcp/server.py`) has none of them —
its 11 tools are set_profile/send_message/reset/etc. Conversely `eura-board`
has no `set_profile`.

So an audit needs BOTH servers up at once:

    BoardMCP   -> inspect_observation/read/room/taste/call/coaching
                  + the Drive helpers (read_from_drive, save_to_drive,
                    save_local_file_to_drive, list_drive_images, list_drive_folders)
    ProfileMCP -> set_profile (returns the resolved_uuid the inspect tools need),
                  reset, end_session

Both inherit the Phase 4b client, so the `{"error": ...}`-not-raised guard
applies to every call here too.

Argument shapes verified against board_mcp/server.py rather than assumed:
`weather` is `str | None` (e.g. "72F and clear"), NOT a dict — the brief's
sketch had it as a dict. `occasion` and `said` are `str | None`; the P1/B1/B4
templates deliberately omit `occasion`, which is how `needs_clarification` gets
exercised.
"""
from __future__ import annotations

from typing import Any

from ..mcp_client import MCPClient, MCPToolError

__all__ = ["BoardMCP", "ProfileMCP", "MCPToolError"]

# Stages that take no user_id — shared across personas, run once per photo x scenario.
SHARED_STAGES = ("observation", "read", "room")
# Stages that are per-persona.
PERSONA_STAGES = ("taste", "call", "coaching")


class BoardMCP(MCPClient):
    """`eura-board` — the inspect stages plus Drive I/O."""

    SERVER_MODULE = "board_mcp.server"

    # ---- shared stages (no user_id) ------------------------------------

    async def inspect_observation(self, image: str, occasion: str | None,
                                  weather: str | None, said: str | None,
                                  folder: str | None = None) -> dict:
        return await self._call("inspect_observation", _args(
            image=image, occasion=occasion, weather=weather, said=said, folder=folder))

    async def inspect_read(self, image: str, occasion: str | None,
                           weather: str | None, said: str | None,
                           folder: str | None = None) -> dict:
        return await self._call("inspect_read", _args(
            image=image, occasion=occasion, weather=weather, said=said, folder=folder))

    async def inspect_room(self, image: str, occasion: str | None,
                           weather: str | None, said: str | None,
                           folder: str | None = None) -> dict:
        return await self._call("inspect_room", _args(
            image=image, occasion=occasion, weather=weather, said=said, folder=folder))

    # ---- per-persona stages (user_id = the resolved UUID) ---------------

    async def inspect_taste(self, image: str, user_id: str, occasion: str | None,
                            weather: str | None, said: str | None,
                            folder: str | None = None) -> dict:
        return await self._call("inspect_taste", _args(
            image=image, user_id=user_id, occasion=occasion, weather=weather,
            said=said, folder=folder))

    async def inspect_call(self, image: str, user_id: str, occasion: str | None,
                           weather: str | None, said: str | None,
                           folder: str | None = None) -> dict:
        return await self._call("inspect_call", _args(
            image=image, user_id=user_id, occasion=occasion, weather=weather,
            said=said, folder=folder))

    async def inspect_coaching(self, image: str, user_id: str, occasion: str | None,
                               weather: str | None, said: str | None,
                               analysis_mode: bool = False,
                               folder: str | None = None) -> dict:
        return await self._call("inspect_coaching", _args(
            image=image, user_id=user_id, occasion=occasion, weather=weather,
            said=said, analysis_mode=analysis_mode, folder=folder))

    # ---- Drive ----------------------------------------------------------

    async def list_drive_images(self, folder: str | None = None) -> Any:
        r = await self._call("list_drive_images", _args(folder=folder))
        return r.get("_raw", r)

    async def list_drive_folders(self) -> Any:
        r = await self._call("list_drive_folders", {})
        return r.get("_raw", r)

    async def read_from_drive(self, filename: str, folder: str) -> dict:
        return await self._call("read_from_drive", {"filename": filename, "folder": folder})

    async def save_to_drive(self, filename: str, content: str, folder: str) -> dict:
        return await self._call("save_to_drive",
                                {"filename": filename, "content": content, "folder": folder})

    async def save_local_file_to_drive(self, path: str, folder: str,
                                       filename: str | None = None) -> dict:
        """Upload straight from disk — avoids round-tripping the report through
        context. SKILL.md flags the string round-trip as a real token tax
        (~25k for a ten-photo report) and names exactly this tool as the fix.
        """
        return await self._call("save_local_file_to_drive",
                                _args(path=path, folder=folder, filename=filename))


class ProfileMCP(MCPClient):
    """`eura-profile-injection` — persona seeding and teardown."""

    SERVER_MODULE = "eura_mcp.server"

    async def set_profile(self, **kwargs: Any) -> dict:
        return await self._call("set_profile", kwargs)

    async def reset(self, user_id: str) -> dict:
        return await self._call("reset", {"user_id": user_id})

    async def end_session(self, user_id: str) -> dict:
        return await self._call("end_session", {"user_id": user_id})


def _args(**kwargs: Any) -> dict:
    """Drop None values so the server applies its own defaults.

    Sending `occasion=None` explicitly is not the same as omitting it for the
    P1/B1/B4 probes, and the shared upstream run is keyed on these arguments —
    SKILL.md: "calling OBSERVATION bare and then THE ROOM with an occasion pays
    for two full runs and compares two different runs."
    """
    return {k: v for k, v in kwargs.items() if v is not None}
