"""The card memory, at the SEAM the resolver cannot see.

`test_reference_card.py` covers the suppression rule — a picture already shown does not come
back, and a repeat demotes the row rather than silencing the garment. All of that is tested
against `resolve_reference_cards`, which is a pure function of one reply.

WHAT THAT CANNOT COVER is the half that lives in the handler: accumulating the window,
trimming it to `CARD_MEMORY_TURNS`, deciding which turns count, and clearing it at session
end. The split is deliberate — the resolver is pure and the memory is session state, the same
line `last_shop_products` draws — so the seam needs its own tests or the state machine is
exercised by nothing.

Written during validation, and it found one defect: the writeback guarded on `cards` being
truthy rather than on any of them carrying a picture.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from controller.handlers.chat_handlers import ChatHandlersMixin
from controller.session_state import SessionState
from services.mart.reference_card import CARD_MEMORY_TURNS


class _Handler(ChatHandlersMixin):
    """The mixin needs `state` and `_tier1_memory`; nothing else on this path."""

    def __init__(self, state: SessionState) -> None:
        self.state = state
        self._tier1_memory: dict = {}


def _turn(handler: _Handler, cards: list[dict]) -> list[dict]:
    """One coaching turn whose resolver returns `cards`."""

    async def _fake(*args, **kwargs):
        return cards

    async def _run():
        with patch("services.mart.reference_card.resolve_reference_cards", side_effect=_fake):
            return await handler._maybe_reference_cards("A navy blazer works.", "hi")

    return asyncio.run(_run())


def _card(name: str, image: str = "") -> dict:
    return {"item_name": name, "image_url": image or f"https://cdn.example.com/{name}.jpg"}


@pytest.fixture
def handler() -> _Handler:
    return _Handler(SessionState(user_id="u"))


def test_each_carding_turn_pushes_its_pictures(handler):
    _turn(handler, [_card("a"), _card("b")])
    assert handler.state.recent_card_images == [["https://cdn.example.com/a.jpg", "https://cdn.example.com/b.jpg"]]


def test_the_window_holds_the_last_three_carding_turns(handler):
    for name in ("a", "b", "c", "d", "e"):
        _turn(handler, [_card(name)])
    assert len(handler.state.recent_card_images) == CARD_MEMORY_TURNS
    assert handler.state.recent_card_images == [
        ["https://cdn.example.com/c.jpg"],
        ["https://cdn.example.com/d.jpg"],
        ["https://cdn.example.com/e.jpg"],
    ]


def test_a_turn_that_cards_nothing_does_not_consume_a_slot(handler):
    """The window counts turns that SHOWED something, not turns that happened. Counting quiet
    turns would age a real picture out of the window while the user was still looking at it."""
    _turn(handler, [_card("a")])
    _turn(handler, [])
    _turn(handler, [])
    assert handler.state.recent_card_images == [["https://cdn.example.com/a.jpg"]]


def test_a_card_with_no_picture_does_not_consume_a_slot_either(handler):
    """THE DEFECT THIS FILE FOUND. The guard was `if cards and state is not None`, and `cards`
    being truthy does not mean any of them carries an image — so an imageless card pushed `[]`,
    which suppresses nothing and burns a slot, aging a real picture out one turn early.

    `_lookup` rejects an imageless row today, which is what keeps it unreachable in production
    and is exactly why nothing would have caught it."""
    _turn(handler, [_card("a")])
    _turn(handler, [{"item_name": "b", "image_url": ""}])
    _turn(handler, [{"item_name": "c", "image_url": "   "}])
    assert handler.state.recent_card_images == [["https://cdn.example.com/a.jpg"]]


def test_a_shop_turn_owns_the_card_surface_and_leaves_the_window_alone(handler):
    """`shop_pending_offered` short-circuits before the resolver, so a shop turn must neither
    card nor disturb what the coaching turns remembered."""
    _turn(handler, [_card("a")])
    handler.state.shop_pending_offered = True
    assert _turn(handler, [_card("b")]) == []
    assert handler.state.recent_card_images == [["https://cdn.example.com/a.jpg"]]


def test_the_window_clears_with_the_rest_of_the_temporary_state(handler):
    """A fresh session must not suppress a picture the user has never seen."""
    _turn(handler, [_card("a")])
    assert handler.state.recent_card_images
    handler.state.clear_temporary_state()
    assert handler.state.recent_card_images == []


def test_a_resolver_failure_costs_the_cards_and_not_the_answer(handler):
    """ "A card must never cost the answer" is this function's stated contract. A raising
    resolver returns [] and leaves the window untouched rather than propagating."""
    _turn(handler, [_card("a")])

    async def _boom(*args, **kwargs):
        raise RuntimeError("index down")

    async def _run():
        with patch("services.mart.reference_card.resolve_reference_cards", side_effect=_boom):
            return await handler._maybe_reference_cards("A navy blazer works.", "hi")

    assert asyncio.run(_run()) == []
    assert handler.state.recent_card_images == [["https://cdn.example.com/a.jpg"]]
