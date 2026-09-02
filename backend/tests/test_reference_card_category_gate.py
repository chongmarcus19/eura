"""C3 — the A8 gate never executed on a reference card.

`resolve_reference_cards` checks `category_matches(phrase, title)` and reads the title off
`card.get("title") or card.get("name")`. `_lookup` returned a STRICT TWO-KEY DICT --
`{item_name, image_url}` -- so `title` was always "", the `if title and ...` guard was always
False, and A8 HAS NEVER RUN ON THIS SURFACE. It runs on the shop path, which does carry titles.
A gate written for two surfaces, live on one, for its whole life.

WHY THE TITLE WAS DROPPED, AND WHY IT COMES BACK PRIVATELY. `_lookup`'s own comment: "THE LABEL IS
HER PHRASE, NOT THE SKU TITLE. The title is where the brand lives -- 'Stan Ray Painter Pant' --
so dropping the `brand` field while keeping the title would have moved the brand name one line up
rather than removed it." That reasoning is right and unchanged. So `_title` is underscore-prefixed,
read only by the gate, and popped before the card leaves the module -- the same treatment `_slot`
already gets.

This is the SECOND of the two structurally-unreachable gates this branch found, alongside
`LookState.NOT_CLOTHING`. Both were well-reasoned, both unit-tested, both dead, and both tests
passed because they called the gate directly instead of entering through the door production uses.
"""

from __future__ import annotations

from services.mart.reference_card import category_matches


def test_the_gate_itself_rejects_a_sneaker_for_a_knit():
    """The gate always worked. Nothing ever called it with a title."""
    assert not category_matches("fine knit", "GREATS Mens RoyaleKnit 2.0 Sneaker")
    assert category_matches("fine knit", "Merino Knit Crewneck")


def test_lookup_carries_the_title_privately():
    """The regression for the dead guard: a card must arrive at the gate with something to read."""
    import inspect

    from services.mart import reference_card

    src = inspect.getsource(reference_card)
    assert '"_title": str(row.get("title") or "").strip(),' in src, "_lookup stopped carrying the title"
    assert 'card.get("_title")' in src, "the A8 guard stopped reading it"


def test_the_private_title_is_stripped_before_the_card_ships():
    """`_title` is the SKU title and must not reach the client -- that is the whole reason it was
    dropped in the first place."""
    import inspect

    from services.mart import reference_card

    src = inspect.getsource(reference_card)
    assert 'c.pop("_title", None)' in src, "_title would leak to the client"


def test_the_gate_is_slot_based_not_string_based():
    """`category_matches` compares SLOTS, so a phrase and a title naming different garments in the
    same slot still pass -- intended: the card is a comprehension aid, not a SKU."""
    assert category_matches("chore coat", "Stan Ray Coverall Jacket")


def test_a_head_mismatch_fails_OPEN_and_that_is_the_current_design():
    """`_CATEGORY_STRICT_SLOTS` is {mid, bottom, feet, outer}. `head` and `accent` are excluded, so
    a watch cap shown for a chore coat PASSES.

    ASSERTED AS-IS RATHER THAN WIDENED. This commit is the first time the gate has ever executed on
    a reference card, and widening the slot set in the same commit that makes it reachable would
    change two things at once on a surface with no measured baseline -- exactly the move that
    produced the numbers this round has spent its time correcting.

    Flagged as a candidate now that it runs: `accent` is excluded for a stated reason (belt and
    watch nouns overlap garments), and `head` is excluded without one. A hat is not a coat. Worth a
    look once there is a card-match rate to measure the change against."""
    assert category_matches("chore coat", "Filson Wool Watch Cap")
    assert category_matches("shoes", "Filson Wool Watch Cap")
    # The strict pairs DO fire, which is the case C3 is about.
    assert not category_matches("fine knit", "GREATS Mens RoyaleKnit 2.0 Sneaker")
