"""Why a 10-turn session distilled to zeros (prod 2026-09-01).

    [PIPELINE] stage=distillation | status=complete | turns=10 | occasion=None |
    items_worn=0 | taste_signals=0 | prefs=0 | life_facts=0 | identity_keys=6

...in a session where `controller.taste_context` logged `Extracted taste signals` on NINE separate
turns, and where the user named Jordans, trousers and a graphic tee out loud.

Two independent causes, one per section below.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from controller.session_state import SessionState
from services.memory.distillation_service import _merge_extractor_signals

# ---------------------------------------------------------------------------
# Cause 1 — the transcript arrived shuffled
# ---------------------------------------------------------------------------


def test_the_turn_counter_keeps_counting_past_the_history_window():
    """`_log_raw_session_turn` stamped `turn_number = len(conversation_history)`, and
    `add_to_history` truncates that list to the last 5 — so every turn from the fifth onward was
    written as turn_number=5. Distillation reads them back `ORDER BY turn_number` and got an
    arbitrary order for a prompt whose rules depend on sequence and speaker attribution, and which
    closes with "When in doubt, EXCLUDE"."""
    s = SessionState(user_id="u1")
    stamped = []
    for i in range(10):
        s.add_to_history(f"user {i}", f"eura {i}", [])
        stamped.append(s.turns_elapsed)

    assert stamped == list(range(1, 11))
    assert len(set(stamped)) == 10, "every turn must be distinguishable for ORDER BY to mean anything"
    # The old expression, for contrast — this is what shipped.
    assert len(s.conversation_history) == 5


# ---------------------------------------------------------------------------
# Cause 2 — two pipelines over one conversation, not speaking
# ---------------------------------------------------------------------------


class _FakeDB:
    def __init__(self, dna):
        self._dna = dna

    def get_user_style_preferences(self, user_id):
        return self._dna


@pytest.mark.asyncio
async def test_the_extractors_findings_are_merged_into_the_distillation():
    """The extractor banked `style_notes` and `dislikes_constraints` on nine turns of this session
    and the distiller never read them — it re-derives everything from the transcript under a much
    stricter attribution rule ("anything Eura said is excluded even when the user agreed")."""
    db = _FakeDB(
        {
            "style_preferences": {"style_notes": ["leans streetwear", "likes graphic tees"]},
            "dislikes_constraints": {"items": ["skinny jeans"], "attributes": ["technical fabric"]},
        }
    )
    merged = await _merge_extractor_signals(db, "u1", "s1", {"taste_signals": []})

    signals = {s["signal"] for s in merged["taste_signals"]}
    assert "leans streetwear" in signals
    assert "skinny jeans" in signals
    assert {s["direction"] for s in merged["taste_signals"] if s["signal"] == "technical fabric"} == {"negative"}


@pytest.mark.asyncio
async def test_the_merge_is_additive_and_never_overwrites_the_distillation():
    db = _FakeDB({"style_preferences": {"style_notes": ["leans streetwear"]}})
    merged = await _merge_extractor_signals(
        db, "u1", "s1", {"taste_signals": [{"signal": "prefers loose fits", "direction": "positive"}]}
    )
    signals = {s["signal"] for s in merged["taste_signals"]}
    assert signals == {"prefers loose fits", "leans streetwear"}


@pytest.mark.asyncio
async def test_a_merged_signal_is_marked_as_the_extractors():
    db = _FakeDB({"style_preferences": {"style_notes": ["leans streetwear"]}})
    merged = await _merge_extractor_signals(db, "u1", "s1", {"taste_signals": []})
    assert merged["taste_signals"][0]["source"] == "extractor"


@pytest.mark.asyncio
async def test_a_duplicate_is_not_merged_twice():
    db = _FakeDB({"style_preferences": {"style_notes": ["Leans Streetwear"]}})
    merged = await _merge_extractor_signals(
        db, "u1", "s1", {"taste_signals": [{"signal": "leans streetwear", "direction": "positive"}]}
    )
    assert len(merged["taste_signals"]) == 1


@pytest.mark.asyncio
async def test_a_merge_failure_never_costs_the_distillation():
    """The distillation is the product; the merge is an improvement to it."""

    class _Broken:
        def get_user_style_preferences(self, user_id):
            raise RuntimeError("db down")

    original = {"taste_signals": [{"signal": "prefers loose fits", "direction": "positive"}]}
    assert await _merge_extractor_signals(_Broken(), "u1", "s1", original) == original


@pytest.mark.asyncio
async def test_a_user_with_no_style_dna_row_is_unchanged():
    original = {"taste_signals": []}
    assert await _merge_extractor_signals(_FakeDB(None), "u1", "s1", original) == original
