"""G3's two tokenizers must not drift, and this is the only tree where both are importable.

`coach_scorecard._mech_tokens` mirrors `controller.mechanism._tokens` rather than importing it,
so the scorer keeps working when the backend-import swallow fires — the same reason
`grounding.py` mirrors `garment_vocab` instead of importing it. A copy that drifts silently is
the `_PHRASE_SUPPRESSION_TAIL` trap in a new place, so it gets the same treatment: an assertion
rather than a comment.

It lives here and not in `backend/tests` because a backend test run has only `backend/` on the
path, so `harness.coach_scorecard` is not importable from there. That is the boundary the
mirror exists to respect, and putting the test on the wrong side of it would have meant
loosening the boundary to test it.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_REPO / "backend"))

from controller.mechanism import _DOMAIN_WORDS, _tokens  # noqa: E402
from harness.coach_scorecard import _mech_tokens  # noqa: E402


@pytest.mark.parametrize(
    "text",
    [
        "The navy blazer's drape and the waist line it creates",
        "Black leather has a reflective quality at night",
        "",
        "a an the",
    ],
)
def test_the_grounding_side_never_drops_a_token_the_claim_side_keeps(text):
    """THE ASYMMETRY IS DELIBERATE AND IT HAS A DIRECTION. `_tokens` additionally drops
    stopwords because it tokenises the CLAIM, where a stopword overlap is not evidence of
    anything. `_mech_tokens` tokenises the GROUNDING, where keeping more can only ground more
    and never less — the safe direction for a field whose failure mode is over-reporting.

    So the invariant is containment, not equality: everything the claim side keeps, the
    grounding side must also keep, or a real overlap would be invisible.
    """
    assert _tokens(text) <= _mech_tokens(text)


def test_both_apply_the_same_length_floor():
    assert all(len(w) > 2 for w in _mech_tokens("a an the it is of navy blazer"))
    assert all(len(w) > 2 for w in _tokens("a an the it is of navy blazer"))


def test_the_domain_vocabulary_is_not_the_garment_vocabulary():
    """G3's domain guard must not become a garment gate. "The pleat gives it structure" names
    no garment noun and is exactly the claim G3 is for, so the two vocabularies are allowed to
    disagree — asserted so a later edit does not quietly merge them."""
    from services.mart.garment_vocab import GARMENT_NOUNS

    assert _DOMAIN_WORDS - set(GARMENT_NOUNS), (
        "the domain words collapsed into the garment list"
    )
    assert {"pleat", "drape", "structure", "texture"} <= _DOMAIN_WORDS
