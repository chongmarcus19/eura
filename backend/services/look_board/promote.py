"""Pure reference-strip to coordinated-board promotion."""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any

from services.mart.reference_card import slot_of_known

from .contract import MAX_LOOK_BOARD_SLOTS, whitelist_look_board
from .models import LookBoard

_PUBLIC_SLOT = {
    "outer": "outerwear",
    "mid": "top",
    "base": "top",
    "under": "top",
    "bottom": "bottom",
    "full": "full",
    "feet": "feet",
    "head": "accessory",
    "accent": "accessory",
}
_PUBLIC_ORDER = ("outerwear", "top", "full", "bottom", "feet", "accessory")
_SPOKEN_OUTERWEAR_RE = re.compile(
    r"\b(?:jacket|coat|blazer|bomber|parka|overshirt|vest|windbreaker|anorak|puffer|trench|raincoat|peacoat|overcoat|gilet)\b",
    re.IGNORECASE,
)


def _norm(value: Any) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(value or "").lower()).strip()


def _public_slot(value: str) -> str | None:
    known = slot_of_known(value)
    return _PUBLIC_SLOT.get(known or "")


def owned_slots_from_items(final_response: str, items: Iterable[dict]) -> list[dict]:
    """Find confidently-owned garments Eura actually named in her final words."""
    response = f" {_norm(final_response)} "
    out = []
    seen = set()
    for item in items or ():
        if not isinstance(item, dict):
            continue
        if str(item.get("lifecycle_state") or "ACTIVE").upper() != "ACTIVE":
            continue
        source = str(item.get("source") or "").lower()
        try:
            confidence = float(item.get("confidence") or 0)
        except (TypeError, ValueError):
            confidence = 0
        if source != "bought" and confidence < 0.85:
            continue
        name = str(item.get("name") or "").strip()
        category = str(item.get("subcategory") or item.get("item_type") or item.get("category") or "").strip()
        color = item.get("color")
        if isinstance(color, list):
            color = color[0] if color else ""
        color = str(color or "").strip()
        candidates = [name, f"{color} {category}".strip()]
        spoken = next(
            (
                candidate
                for candidate in candidates
                if len(_norm(candidate)) >= 4 and f" {_norm(candidate)} " in response
            ),
            "",
        )
        if not spoken:
            continue
        public = _public_slot(f"{category} {name}")
        if not public or public in seen:
            continue
        seen.add(public)
        out.append(
            {
                "slot": public,
                "item_name": name or spoken,
                "image_url": str(item.get("image_url") or ""),
                "display_image_url": str(item.get("display_image_url") or ""),
                "source": "owned",
            }
        )
    return out


def promote(
    cards: list[dict],
    final_response: str,
    marker: dict,
    owned_slots: Iterable[dict] = (),
) -> LookBoard | None:
    """Promote a resolved strip only when it is a complete, visual outfit."""
    # A board implies that all shown garments are appropriate for the same
    # presentation scope. Refuse to create that implication unless the handler
    # supplied either a known user scope or the explicit launch default.
    if marker.get("presentation_source") not in {"known", "launch_default"}:
        return None
    chosen: dict[str, dict] = {}

    for owned in owned_slots or ():
        if not isinstance(owned, dict):
            continue
        slot = str(owned.get("slot") or "")
        if slot in _PUBLIC_ORDER and slot not in chosen:
            chosen[slot] = {
                "slot": slot,
                "item_name": str(owned.get("item_name") or "").strip(),
                "image_url": str(owned.get("image_url") or "").strip(),
                "display_image_url": str(owned.get("display_image_url") or "").strip(),
                "source": "owned",
            }

    # The resolver already orders by SLOT_ORDER. Keep that semantic order and
    # select the first honest image for each public slot.
    for card in cards or ():
        if not isinstance(card, dict):
            continue
        item_name = str(card.get("item_name") or "").strip()
        image_url = str(card.get("image_url") or "").strip()
        slot = _public_slot(item_name)
        if not slot or slot in chosen or not item_name or not image_url:
            continue
        chosen[slot] = {
            "slot": slot,
            "item_name": item_name,
            "image_url": image_url,
            "display_image_url": "",
            "source": "reference",
        }

    slots = [chosen[name] for name in _PUBLIC_ORDER if name in chosen]
    # A dress/jumpsuit is the torso; do not present a separate top/bottom
    # formula beside it if both slipped through extraction.
    if any(slot["slot"] == "full" for slot in slots):
        slots = [slot for slot in slots if slot["slot"] not in {"top", "bottom"}]
    slots = slots[:MAX_LOOK_BOARD_SLOTS]
    image_count = sum(bool(slot.get("display_image_url") or slot.get("image_url")) for slot in slots)
    core_count = sum(slot["slot"] != "accessory" for slot in slots)
    # Accessories finish a look; they do not make a two-piece formula look like a
    # complete coordinated outfit. Keep the existing two-image allowance for a
    # confidently-owned text-only core slot.
    if len(slots) < 3 or core_count < 3 or image_count < 2:
        return None
    core_slots = {slot["slot"] for slot in slots if slot["slot"] != "accessory"}
    if "full" not in core_slots and not {"top", "bottom", "feet"}.issubset(core_slots):
        return None
    # When Eura names an outer layer, a board without it falsely presents a
    # three-piece subset as the recommended look. Refuse promotion; retrieval
    # gets a bounded Catalog chance to fill this before this final safeguard.
    if _SPOKEN_OUTERWEAR_RE.search(final_response or "") and "outerwear" not in core_slots:
        return None

    board = {
        "version": 1,
        "board_id": str(marker.get("turn_id") or "").strip(),
        "title": str(marker.get("title") or "Your look").strip(),
        "slots": slots,
    }
    return whitelist_look_board(board)
