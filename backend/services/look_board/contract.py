"""Strict sidecar whitelist for look boards."""

from __future__ import annotations

from typing import Any

from .models import LookBoard

MAX_LOOK_BOARD_SLOTS = 5
LOOK_BOARD_FIELDS = ("version", "board_id", "title", "slots")
LOOK_BOARD_SLOT_FIELDS = ("slot", "item_name", "image_url", "display_image_url", "source")
LOOK_BOARD_SLOTS = frozenset({"outerwear", "top", "bottom", "full", "feet", "accessory"})
LOOK_BOARD_SOURCES = frozenset({"reference", "owned"})


def whitelist_look_board(board: Any) -> LookBoard | None:
    """Return the safe V1 payload, or None when its required shape is invalid."""
    if not isinstance(board, dict) or board.get("version") != 1:
        return None
    board_id = str(board.get("board_id") or "").strip()
    title = str(board.get("title") or "").strip()
    raw_slots = board.get("slots")
    if not board_id or not title or not isinstance(raw_slots, list):
        return None

    slots = []
    seen = set()
    for raw in raw_slots[:MAX_LOOK_BOARD_SLOTS]:
        if not isinstance(raw, dict):
            continue
        slot = str(raw.get("slot") or "")
        source = str(raw.get("source") or "")
        item_name = str(raw.get("item_name") or "").strip()
        if slot not in LOOK_BOARD_SLOTS or source not in LOOK_BOARD_SOURCES or not item_name or slot in seen:
            continue
        seen.add(slot)
        slots.append(
            {
                "slot": slot,
                "item_name": item_name,
                "image_url": str(raw.get("image_url") or "").strip(),
                "display_image_url": str(raw.get("display_image_url") or "").strip(),
                "source": source,
            }
        )
    if len(slots) < 3:
        return None
    return {"version": 1, "board_id": board_id, "title": title[:64], "slots": slots}
