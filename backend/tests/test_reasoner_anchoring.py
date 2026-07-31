"""Selector anchoring Step 1 — occasion words stop being double-fed into B's keyword transcript.

Board #437 measured the defect, #444 §2 released Step 1 (reasoner-only; Step 2's prod-side gate is
deferred post-TestFlight, Step 3 is Wahab's data lane). The predicted delta lives in
`evals/reasoner/SELECTOR_ANCHORING_PROPOSAL.md` §6 and was written before this code.

These are the deterministic half. The retrieval half — which entries stop firing — is measured by
`scripts/reasoner_selector_probe.py`'s `[step1]` arm, which calls the same shipped helper.
"""

from __future__ import annotations

from services.reasoner.pipeline import _b_context, strip_occasion_tokens
from services.reasoner.schema import GarmentRef, SubjectBlock


def _subject(utterance: str | None, occasion: str | None) -> SubjectBlock:
    return SubjectBlock(
        subject_type="worn_outfit",
        provenance="camera",
        garments=[GarmentRef(role="bottom", description="wide-leg grey trousers")],
        occasion=occasion,
        utterance=utterance,
    )


def test_occasion_words_leave_the_utterance():
    assert strip_occasion_tokens("how does this look for date night", "date night") == "how does this look for"


def test_partial_occasion_overlap_is_handled():
    """The utterance names only part of the occasion — that part still goes."""
    assert strip_occasion_tokens("is this ok for a date", "date night") == "is this ok for a"


def test_matching_is_case_insensitive_and_word_bounded():
    # "Date" matches case-insensitively; "update" must NOT lose its middle.
    out = strip_occasion_tokens("Date plans, want to update the fit", "date night")
    assert "update" in out
    assert "Date" not in out


def test_non_occasion_content_survives():
    """The whole reason this is a subtraction and not a drop: the user's actual question stays."""
    out = strip_occasion_tokens("do these chinos look too slim for date night", "date night")
    assert "chinos" in out and "slim" in out
    assert "date" not in out.lower() and "night" not in out.lower()


def test_no_occasion_or_no_utterance_is_a_noop():
    assert strip_occasion_tokens("how does this look", None) == "how does this look"
    assert strip_occasion_tokens("how does this look", "") == "how does this look"
    assert strip_occasion_tokens(None, "date night") == ""
    assert strip_occasion_tokens("", "date night") == ""


def test_b_context_drops_occasion_words_from_the_transcript():
    ctx = _b_context(_subject("how does this look for date night", "date night"))
    assert "date" not in ctx["transcript"].lower()
    assert "night" not in ctx["transcript"].lower()


def test_b_context_still_passes_the_occasion_structurally():
    """The no-free-lunch property: the occasion is removed as a DUPLICATE, not as a signal. It
    still reaches the selector's hard gate as the structured field it always was."""
    ctx = _b_context(_subject("how does this look for date night", "date night"))
    assert ctx["occasion"] == "date night"


def test_b_context_keeps_garment_text_untouched():
    """Step 1 is scoped to the utterance. Garment/scaffolding words are channel (b) — Step 2's job,
    deferred — and if they vanished here the fix would have quietly re-scoped itself."""
    ctx = _b_context(_subject("how does this look for date night", "date night"))
    assert "wide-leg grey trousers" in ctx["transcript"]
    assert "bottom" in ctx["transcript"]


def test_b_context_still_carries_no_taste():
    """The diet is not weakened by this change."""
    ctx = _b_context(_subject("how does this look for date night", "date night"))
    assert "taste_identity" not in ctx
