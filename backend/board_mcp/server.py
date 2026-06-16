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

from mcp.server.fastmcp import FastMCP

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


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
