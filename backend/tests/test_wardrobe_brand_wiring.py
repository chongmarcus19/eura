"""Wiring test — closet_items.brand reaches the assembled coaching prompt.

Board #100/#101: `brand` was written by closet_db on every camera read and the Tier-1
wardrobe SELECT never asked for it, so CLAUDE.md's phrasing discipline ("Bought (0.95) ->
full confidence: 'the Taylor Stitch blazer'") named data the prompt structurally could not
see. Driven capture on main confirmed it: a seeded brand did not appear in an 80k-char
assembled prompt.

These pin the whole chain rather than the formatter alone, because a formatter unit test
passes happily while the query that feeds it omits the column:
  SELECT (session_memory)  ->  _shape_wardrobe  ->  _format_wardrobe_for_prompt  ->  prompt

No behavioural assertion here. Brand being PRESENT is the contract; how assertively Eura
uses it is the confidence tiers' job, and those are untouched.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from controller.eura_persona import get_system_prompt
from services.memory import session_memory
from services.memory.session_memory import _shape_wardrobe

# --------------------------------------------------------------------------- #
# Link 1 — the SELECT asks for the column
# --------------------------------------------------------------------------- #


def test_tier1_wardrobe_query_selects_brand():
    """The read layer must request `brand`. Without this the rest of the chain is fed NULL
    and every downstream test still passes — which is exactly how this shipped broken."""
    src = Path(session_memory.__file__).read_text()
    # The closet_items wardrobe query, isolated from the distilled_sessions SELECT * above it.
    start = src.index("FROM closet_items")
    select = src[src.rindex("cursor.execute", 0, start) : start]
    assert "brand" in select, "Tier-1 wardrobe SELECT no longer requests closet_items.brand"


# --------------------------------------------------------------------------- #
# Link 2 — the shaper carries it through
# --------------------------------------------------------------------------- #


def test_shape_wardrobe_carries_brand():
    row = {"text": "navy blazer", "source": "bought", "confidence": 0.95, "last_referenced_at": None}
    assert _shape_wardrobe([{**row, "brand": "Taylor Stitch"}])[0]["brand"] == "Taylor Stitch"


@pytest.mark.parametrize("raw", [None, "", "   "])
def test_shape_wardrobe_normalises_missing_brand_to_none(raw):
    """A blank brand must not render as an empty parenthetical."""
    row = {"text": "navy blazer", "source": "seen", "confidence": 0.85, "last_referenced_at": None, "brand": raw}
    assert _shape_wardrobe([row])[0]["brand"] is None


def test_shape_wardrobe_tolerates_row_without_brand_key():
    """An unmigrated / partial row must not raise."""
    row = {"text": "navy blazer", "source": "seen", "confidence": 0.85, "last_referenced_at": None}
    assert _shape_wardrobe([row])[0]["brand"] is None


# --------------------------------------------------------------------------- #
# Link 3 — it lands in the ASSEMBLED PROMPT (not just the formatter's return)
# --------------------------------------------------------------------------- #


def _ctx(wardrobe):
    return {
        "transcript": "test",
        "modality": "voice",
        "current_state": "idle",
        "taste_identity": {},
        "camera_active": True,
        "occasion": "brunch with friends",
        "weather": None,
        "current_season": "unknown",
        "user_color_season": None,
        "cv_output": [],
        "aesthetic_fingerprint": {},
        "escalation_offered": [],
        "escalation_declined": [],
        "items_mentioned_this_session": [],
        "decisions_made": [],
        "open_questions": [],
        "wardrobe_knowledge": wardrobe,
        "known_facts": {},
        "recent_sessions": [],
        "taste_ledger": "empty",
        "recent_conversation": "",
        "_primary_intent": "fashion_question",
        "_prior_substantive_turn": True,
    }


def _prompt(wardrobe):
    return get_system_prompt("general_chat", "voice", coaching_context=_ctx(wardrobe))


@pytest.mark.parametrize("source", ["bought", "seen", "heard"])
def test_brand_reaches_prompt_for_every_source_tier(source):
    """#101: include brand for ALL tiers where it is known — the confidence tiers, not the
    query, decide how confidently she may name it."""
    wardrobe = [{"text": "navy blazer", "source": source, "confidence": 0.95, "brand": "Taylor Stitch"}]
    assert "Taylor Stitch" in _prompt(wardrobe)


def test_item_without_brand_renders_unchanged():
    """Additive only — a brandless item must not gain a parenthetical or lose its text."""
    out = _prompt([{"text": "navy blazer", "source": "seen", "confidence": 0.85, "brand": None}])
    assert "navy blazer" in out
    assert "navy blazer (" not in out


def test_brand_not_duplicated_when_name_already_carries_it():
    """ "Taylor Stitch blazer" must not render as "Taylor Stitch blazer (Taylor Stitch)"."""
    out = _prompt([{"text": "Taylor Stitch blazer", "source": "bought", "confidence": 0.95, "brand": "Taylor Stitch"}])
    assert "Taylor Stitch blazer" in out
    assert "(Taylor Stitch)" not in out


def test_stale_heard_item_stays_suppressed_even_with_a_brand():
    """Brand must widen what she can see, not defeat the staleness floor that decides
    what is surfaced proactively."""
    out = _prompt([{"text": "ancient parka", "source": "heard", "confidence": 0.3, "brand": "Arc'teryx"}])
    assert "ancient parka" not in out
    assert "Arc'teryx" not in out
