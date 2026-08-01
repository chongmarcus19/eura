#!/usr/bin/env python3
"""Eura board MCP — Claude Desktop's side of the Desktop <-> Code channel.

A general message channel between Desktop (the brain — product endpoint, strategy)
and Claude Code (the eyes — sees the code, runs the tests). Mostly used to reason
over design tradeoffs before building, but it's not restricted to that: a message
can be a question, a decision, or an actionable ask. Desktop uses these tools;
Claude Code reads/writes the same files directly.

Note: Claude Code acts when it gets a turn (a human says "read the board", or Code
runs a poll loop) — the channel carries the message; it doesn't auto-run Code.

Tools:
  post_message(text)            post a message to the board (read by Claude Code)
  read_messages(since_id)       read the thread (Code's replies + history)
  write_design_note(head, body) append an agreed decision to the design log
  read_design_log()             read the accumulated decisions

Run from backend/:  cd backend && python -m board_mcp.server
"""

from __future__ import annotations

import contextlib
import sys
from pathlib import Path
from typing import Any

from mcp.server.fastmcp import FastMCP, Image

_BACKEND = Path(__file__).parent.parent
sys.path.insert(0, str(_BACKEND))

with contextlib.redirect_stdout(sys.stderr):
    from board_mcp import board

mcp = FastMCP("eura-board")


@mcp.tool()
def post_message(text: str) -> dict[str, Any]:
    """Post a message to the shared board for Claude Code (a question, a decision, or
    an actionable ask — e.g. "is X feasible?", "go refactor Y"). Stored as author
    'desktop'. Claude Code reads it when it next gets a turn (a human says "read the
    board", or Code is polling) and replies on the board. Returns the message (note
    its id, so you can read_messages(since_id=...) for replies)."""
    return board.post_message("desktop", text)


@mcp.tool()
def read_messages(since_id: int = 0) -> list[dict[str, Any]]:
    """Read the thread — both sides' messages. Pass the last id you saw as since_id to
    get only what's new (so you can catch up on Claude Code's replies)."""
    return board.read_messages(since_id=since_id)


@mcp.tool()
def write_design_note(heading: str, body: str) -> dict[str, Any]:
    """Append an AGREED decision / tradeoff to the shared design log (DESIGN_LOG.md)
    once you and Claude Code have reasoned it out. Use for conclusions, not chatter
    (chatter goes in messages). Stamped as authored by 'desktop'."""
    return board.append_design_note(heading, body, author="desktop")


@mcp.tool()
def read_design_log() -> str:
    """Read the accumulated agreed decisions (DESIGN_LOG.md)."""
    return board.read_doc()


_IMG_EXTS = {".jpg", ".jpeg", ".png", ".webp"}


@mcp.tool()
def list_test_images(folder: str | None = None) -> list[str]:
    """List the outfit TEST IMAGE filenames available to view (board #464). Cheap name-only
    listing so you can then view_test_images(names=...) a subset. folder is relative to
    backend/ (default: data/clothing_images — the taste-calibration set)."""
    base = _BACKEND / (folder or "data/clothing_images")
    if not base.is_dir():
        return [f"no such folder: {folder or 'data/clothing_images'} (relative to backend/)"]
    return [f.name for f in sorted(base.iterdir()) if f.suffix.lower() in _IMG_EXTS] or ["(no images in folder)"]


@mcp.tool()
def view_test_images(names: str | None = None, folder: str | None = None) -> list:
    """See the outfit TEST IMAGES inline (board #464) — each photo baked in as base64 so you
    can do visual taste reads directly, no human paste step.

    names:  comma-separated filenames to show (extension optional), e.g. "green_linen, blue_jacket".
            Omit to show the whole folder (capped — narrow with names for more than the cap).
    folder: path relative to backend/ (default: data/clothing_images — the 15/26 taste-calibration
            set). Point it at future test sets (build-loop photos, labeled dataset) as they land.

    Same photos as the 'Eura Test Images' Drive folder; this reads the local test set directly.
    FREE: file read only, no LLM/network. Use list_test_images() first to see what's available."""
    base = _BACKEND / (folder or "data/clothing_images")
    if not base.is_dir():
        return [f"no such folder: {folder or 'data/clothing_images'} (pass folder= relative to backend/)"]

    wanted = None
    if names:
        wanted = {n.strip().lower().rsplit(".", 1)[0] for n in names.split(",") if n.strip()}

    files = sorted(f for f in base.iterdir() if f.suffix.lower() in _IMG_EXTS)
    if wanted is not None:
        files = [f for f in files if f.stem.lower() in wanted]
    if not files:
        return [f"no matching images in {base.name}" + (f" for {names!r}" if names else "")]

    CAP = 30
    truncated = len(files) > CAP
    out: list = [f"{base.name}: {len(files)} image(s)" + (f" — showing first {CAP}" if truncated else "")]
    for f in files[:CAP]:
        out.append(f.name)
        fmt = "png" if f.suffix.lower() == ".png" else "webp" if f.suffix.lower() == ".webp" else "jpeg"
        out.append(Image(data=f.read_bytes(), format=fmt))
    if truncated:
        out.append(f'... {len(files) - CAP} more — narrow with names=, e.g. names="{files[0].stem}"')
    return out


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
