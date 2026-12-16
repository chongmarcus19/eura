"""
Pass 2.1 — check_compatibility must not bounce on in-session context.

Round 1 Cole T3: after coaching carpenter pants + brown flannel, the user asked
a one-item shoe question ("brown boots or should I look for something else?").
The classifier extracted < 2 named items, so the old guard returned the
"I'd need at least two items" bounce *before* any coaching context was built
(prompt_captured=false, all "why" fields null).

The fix: when fewer than 2 items are named, reroute to _handle_fashion_question
(the same exit already used for unresolved items at L756-760), which builds full
coaching context and engages real coaching. These tests verify the reroute fires
on < 2 items and does NOT fire when two resolvable items are present.
"""

import sys
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

backend_path = Path(__file__).parent.parent
sys.path.insert(0, str(backend_path))


def _make_controller():
    """Return a EuraController whose __init__ is bypassed."""
    with patch("controller.eura_controller.EuraController.__init__", return_value=None):
        from controller.eura_controller import EuraController

        ctrl = EuraController()  # __init__ is a no-op
    return ctrl


_BOUNCE = "I'd need at least two items"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "item_names",
    [
        [],  # nothing extracted this turn
        ["brown boots"],  # one item — the Cole T3 shape
    ],
)
async def test_under_two_items_reroutes_to_fashion_question(item_names):
    """< 2 named items → reroute to coaching, never the bounce string."""
    ctrl = _make_controller()
    sentinel = {"response": "real coaching", "data": {"k": "v"}}
    ctrl._handle_fashion_question = AsyncMock(return_value=sentinel)

    params = {"item_names": item_names}
    result = await ctrl._handle_check_compatibility(params, "brown boots or something else?", {})

    ctrl._handle_fashion_question.assert_awaited_once_with(params, "brown boots or something else?", {})
    assert result is sentinel
    assert _BOUNCE not in (result.get("response") or "")


@pytest.mark.asyncio
async def test_two_resolvable_items_does_not_reroute():
    """Two named, resolvable items → run the compatibility path, not the reroute."""
    ctrl = _make_controller()
    ctrl._handle_fashion_question = AsyncMock()
    ctrl.user_id = "u1"
    ctrl.db = MagicMock()
    ctrl._resolve_items_by_name = AsyncMock(
        return_value=[
            {"item_id": "a", "name": "navy blazer"},
            {"item_id": "b", "name": "white sneakers"},
        ]
    )

    params = {"item_names": ["navy blazer", "white sneakers"]}
    # A SCORED pairing. This fixture used to pass composite_score=0, which is the
    # no-edge case and now reroutes on its own (I3) — it would have exercised the
    # wrong guard while claiming to test this one.
    ctrl._narrate_selection_coaching = AsyncMock(side_effect=lambda verdict, *a, **k: verdict)

    with (
        patch(
            "services.compatibility.get_edge_explanation",
            return_value={"composite_score": 0.8, "reasons": ["Their colors are tonally harmonious"]},
        ),
        patch("utils.image_utils.get_image_bytes_from_item", return_value=None),
    ):
        result = await ctrl._handle_check_compatibility(params, "do my blazer and sneakers go together?", {})

    # The new < 2 guard must NOT fire when two items resolve.
    ctrl._handle_fashion_question.assert_not_awaited()
    assert _BOUNCE not in (result.get("response") or "")
    assert "navy blazer" in result["response"]


@pytest.mark.asyncio
async def test_no_graph_edge_reroutes_instead_of_claiming_a_database():
    """I3 — there is no compatibility database, so she must not describe one.

    This path shipped, verbatim and in no one's voice (the narration step was
    deliberately skipped for it): "I don't have compatibility data for your {a} and
    {b} yet. Try wearing them together and I'll learn!" — a store of pairing data she
    does not have, plus a promise to learn from an action she cannot observe, since
    there is no user-facing closet to record it in.

    A thin graph is not the same as having nothing to say: whether a navy blazer goes
    with black Chelseas is exactly what the fashion knowledge layer is for.
    """
    ctrl = _make_controller()
    sentinel = {"response": "Navy blazer over black Chelseas works — keep the denim dark.", "data": {}}
    ctrl._handle_fashion_question = AsyncMock(return_value=sentinel)
    ctrl.user_id = "u1"
    ctrl.db = MagicMock()
    ctrl._resolve_items_by_name = AsyncMock(
        return_value=[
            {"item_id": "a", "name": "navy wool blazer"},
            {"item_id": "b", "name": "black leather chelsea boots"},
        ]
    )

    params = {"item_names": ["navy wool blazer", "black leather chelsea boots"]}
    with patch(
        "services.compatibility.get_edge_explanation",
        return_value={"composite_score": 0, "reasons": []},
    ):
        result = await ctrl._handle_check_compatibility(params, "do these go together?", {})

    ctrl._handle_fashion_question.assert_awaited_once()
    assert result is sentinel
    assert "compatibility data" not in (result.get("response") or "").lower()
    assert "i'll learn" not in (result.get("response") or "").lower()
