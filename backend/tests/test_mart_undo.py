"""Board id 5(c)/20 — taking a reaction back.

§1 of the score model says "no signal at any magnitude is irreversible". Until this, that was
true of everything a user could SAY and of nothing they could TAP: a like or a dislike puts the
item on a terminal shelf that `_terminal_excludes` reads to bar it from every future drop, so a
mis-tap removed a product from the feed permanently.

APPROXIMATE UNDER CLAMPING, by CD's ruling (board id 11): `_score` floors negative accumulation
monotonically, so a score clamped on the way down does not return to exactly where it started.
The exact version means rebuilding from an event log, which is a different project.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.mart.harness.mart import SIGNALS, W_BRAND_DISLIKE, W_CATEGORY, W_GESTURE, Mart


def _mart(items):
    m = Mart(profile={"name": "t", "preferences": [], "rejections": []})
    m.feed = {"feed": list(items)}

    async def _ensure():
        return m.feed

    m.ensure_feed = _ensure  # type: ignore[method-assign]
    return m


def _item(title="Waxed Trucker Jacket", brand="Filson", source="filson.com", category="outerwear"):
    return {"type": "item", "title": title, "brand": brand, "source": source, "category": category}


def _signal(m, kind, title="Waxed Trucker Jacket", source="filson.com"):
    return asyncio.run(m.apply_signal(kind, {"title": title, "source": source}))


REF = {"title": "Waxed Trucker Jacket", "source": "filson.com"}


def test_undo_is_a_signal_kind():
    assert "undo" in SIGNALS


# --- the round trip ---------------------------------------------------------------------------


def test_undoing_a_like_restores_the_ledger():
    m = _mart([_item()])
    _signal(m, "positive")
    assert m.score_for("brand", "filson") == W_GESTURE
    _signal(m, "undo")

    assert m.score_for("brand", "filson") == 0.0
    assert m.score_for("cat", "outerwear") == 0.0
    assert m.toward == {}, "the integer bucket comes back too"
    assert m.saved_collection == []


def test_undoing_a_dislike_restores_the_ledger():
    m = _mart([_item()])
    _signal(m, "negative")
    assert m.score_for("brand", "filson") == -W_BRAND_DISLIKE
    assert m.disliked_items
    _signal(m, "undo")

    assert m.score_for("brand", "filson") == 0.0
    assert m.disliked_items == []


def test_undoing_a_like_lets_the_item_be_shown_again():
    """The half that actually matters to the user. Reversing only the score would leave the card
    permanently barred with the boost removed — strictly worse than not undoing."""
    m = _mart([_item()])
    _signal(m, "positive")
    assert ("waxed trucker jacket", "filson.com") in m.exclusion_set()
    _signal(m, "undo")
    assert ("waxed trucker jacket", "filson.com") not in m.exclusion_set()


def test_undoing_a_dislike_lets_the_item_be_shown_again():
    m = _mart([_item()])
    _signal(m, "negative")
    assert ("waxed trucker jacket", "filson.com") in m.exclusion_set()
    _signal(m, "undo")
    assert ("waxed trucker jacket", "filson.com") not in m.exclusion_set()


def test_the_category_score_is_reversed_too():
    m = _mart([_item()])
    _signal(m, "positive")
    assert m.score_for("cat", "outerwear") == W_CATEGORY
    _signal(m, "undo")
    assert m.score_for("cat", "outerwear") == 0.0


# --- what it must NOT do ------------------------------------------------------------------------


def test_undoing_something_never_reacted_to_writes_nothing():
    m = _mart([_item()])
    m.dirty = False  # a Mart is born dirty; clear it so this measures the undo and not the ctor
    turn = _signal(m, "undo")
    assert turn["unresolved"] is True
    assert m.toward == {} and m.saved_collection == [] and m.disliked_items == []
    assert not m.dirty, "nothing changed, so nothing to rebuild"


def test_a_successful_undo_says_nothing_at_all():
    """Board id 23: an undo is a UI TOGGLE — tap the thumb, tap again to clear it. A toggle that
    answers back is Eura narrating a button press."""
    m = _mart([_item()])
    _signal(m, "positive")
    assert _signal(m, "undo")["reply"] == ""

    m2 = _mart([_item()])
    _signal(m2, "negative")
    assert _signal(m2, "undo")["reply"] == ""


def test_an_undo_of_nothing_still_reports_that_nothing_happened():
    """The unresolved path is not Eura copy — it is how the client knows the tap did not land."""
    turn = _signal(_mart([_item()]), "undo")
    assert turn["unresolved"] is True
    assert "undone" not in (turn["reply"] or "").lower()


def test_undo_twice_is_a_no_op_the_second_time():
    m = _mart([_item()])
    _signal(m, "positive")
    _signal(m, "undo")
    before = m.score_for("brand", "filson")
    turn = _signal(m, "undo")
    assert turn["unresolved"] is True
    assert m.score_for("brand", "filson") == before


def test_it_never_pushes_a_term_past_zero():
    """An undo is not a negation. Reversing a like the user never gave must not deposit a dislike."""
    m = _mart([_item()])
    m.saved_collection = [_item()]  # on the shelf with no matching toward count
    _signal(m, "undo")
    assert "Filson" not in m.toward and m.toward == {}


def test_it_undoes_only_the_card_named():
    """`remove_saved` matches substrings for a human typing; an undo names ONE card and a
    forgiving match would silently delete a second saved item sharing a word."""
    m = _mart([_item(), _item(title="Waxed Trucker Vest", source="filson.com")])
    _signal(m, "positive")
    _signal(m, "positive", title="Waxed Trucker Vest")
    assert len(m.saved_collection) == 2
    _signal(m, "undo")
    assert [s["title"] for s in m.saved_collection] == ["Waxed Trucker Vest"]


def test_a_like_then_undo_leaves_a_dislike_available():
    """Undo restores neutral; it does not lock the card out of a later reaction."""
    m = _mart([_item()])
    _signal(m, "positive")
    _signal(m, "undo")
    _signal(m, "negative")
    assert m.disliked_items and m.score_for("brand", "filson") == -W_BRAND_DISLIKE


# --- the turn + the reactions map ---------------------------------------------------------------


def test_the_turn_says_which_reaction_it_reversed():
    """ "undo" alone cannot tell a restored like from a lifted dislike, and they read differently."""
    m = _mart([_item()])
    _signal(m, "positive")
    assert _signal(m, "undo")["undid"] == "positive"

    m2 = _mart([_item()])
    _signal(m2, "negative")
    assert _signal(m2, "undo")["undid"] == "negative"


def test_an_undo_dirties_the_feed():
    """Unlike a repeat, something genuinely changed: the item is eligible again, which is most of
    what the user was asking for."""
    m = _mart([_item()])
    _signal(m, "positive")
    m.dirty = False
    _signal(m, "undo")
    assert m.dirty


@pytest.mark.parametrize("kind", ["positive", "negative"])
def test_the_reactions_map_clears_so_the_client_can_follow(kind):
    m = _mart([_item()])
    _signal(m, kind)
    assert m.reactions()
    _signal(m, "undo")
    assert m.reactions() == {}


def test_the_ledger_round_trips_after_an_undo():
    m = _mart([_item()])
    _signal(m, "positive")
    _signal(m, "undo")
    restored = Mart(profile={"name": "t"}, looks=[], state=m.snapshot()["ledger"])
    assert restored.saved_collection == [] and restored.toward == {}
