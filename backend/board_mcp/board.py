"""Shared planning board — the meeting point for Claude Desktop (the brain: product
endpoint + strategy) and Claude Code (the eyes: sees the code, runs the tests).

Two files, both sides read/write the SAME ones:
  - board.jsonl   the message thread (each side leaves notes; the other reads them)
  - DESIGN_LOG.md the agreed decisions / tradeoffs, appended over time

Desktop reaches these through the board MCP (it has no file access); Claude Code
reaches them directly (it does). A general channel — mostly design-tradeoff
discussion, but a message can also be an actionable ask. It carries messages; Claude
Code acts only when it gets a turn (a human prompt, or a poll loop), never on its own.

Storage dir: $EURA_BOARD_DIR, else <repo>/planning/. Both clients run on the same
machine, so the default path is shared automatically.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_VALID_AUTHORS = ("code", "desktop", "human")


def _board_dir() -> Path:
    # Read the env each call so tests can repoint it; default to <repo>/planning.
    return Path(os.getenv("EURA_BOARD_DIR") or (Path(__file__).resolve().parents[2] / "planning"))


def _messages_path() -> Path:
    return _board_dir() / "board.jsonl"


def _doc_path() -> Path:
    return _board_dir() / "DESIGN_LOG.md"


def _ensure_dir() -> None:
    _board_dir().mkdir(parents=True, exist_ok=True)


def read_messages(since_id: int = 0, limit: int = 100) -> list[dict[str, Any]]:
    """Messages with id > since_id (newest `limit`). Pass the last id you saw to get
    only what's new — that's how each side catches up on the other's replies."""
    path = _messages_path()
    if not path.exists():
        return []
    msgs = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    return [m for m in msgs if int(m.get("id", 0)) > since_id][-limit:]


def post_message(author: str, text: str, *, ref: int | None = None) -> dict[str, Any]:
    """Append a message to the thread. `author` is 'code' | 'desktop' | 'human';
    `ref` optionally points at the message id you're replying to."""
    author = author.strip().lower()
    if author not in _VALID_AUTHORS:
        return {"error": f"author must be one of {_VALID_AUTHORS}"}
    if not text.strip():
        return {"error": "empty message"}
    _ensure_dir()
    existing = read_messages(limit=10_000)
    next_id = (max((int(m.get("id", 0)) for m in existing), default=0)) + 1
    entry: dict[str, Any] = {
        "id": next_id,
        "author": author,
        "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "text": text.strip(),
    }
    if ref is not None:
        entry["ref"] = int(ref)
    with _messages_path().open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return entry


def read_doc() -> str:
    """The current DESIGN_LOG.md (the agreed decisions)."""
    path = _doc_path()
    return path.read_text(encoding="utf-8") if path.exists() else ""


def append_design_note(heading: str, body: str, *, author: str = "code") -> dict[str, Any]:
    """Append a decision/tradeoff to DESIGN_LOG.md, stamped with who wrote it."""
    if not heading.strip() or not body.strip():
        return {"error": "heading and body are required"}
    _ensure_dir()
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    block = f"\n## {heading.strip()}\n_{author} · {stamp}_\n\n{body.strip()}\n"
    with _doc_path().open("a", encoding="utf-8") as f:
        f.write(block)
    return {"ok": True, "heading": heading.strip()}
