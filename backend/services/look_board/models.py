"""Typed wire models for the coordinated-look board."""

from __future__ import annotations

from typing import Literal, TypedDict

LookBoardSlotName = Literal["outerwear", "top", "bottom", "full", "feet", "accessory"]
LookBoardSource = Literal["reference", "owned"]


class LookBoardSlot(TypedDict):
    slot: LookBoardSlotName
    item_name: str
    image_url: str
    display_image_url: str
    source: LookBoardSource


class LookBoard(TypedDict):
    version: int
    board_id: str
    title: str
    slots: list[LookBoardSlot]
