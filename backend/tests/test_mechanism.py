"""G3 — she gives a reason and the reason came from nowhere.

THE GOOD CASE IS THE FIRST TEST IN THIS FILE, deliberately. The layer HOLDS where it has
coverage; what is missing is the boundary signal. An instrument that cannot tell
"it's less about your legs and more about where your waist hits visually" from "black leather
has a reflective quality at night" would take the moat out along with the defect.

The first draft got the good case right BY FAILING TO SEE IT WAS A MECHANISM AT ALL, which is
the same shape as the two-session falsifier passing because nothing fired. It is tested here in
both directions: detected as a mechanism, AND grounded when its entry is present.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_REPO / "backend"))

from controller.mechanism import causal_spans, ungrounded_mechanisms  # noqa: E402

#: The proportions entry's words. `_tokens` drops stopwords, so this is what a caller would
#: assemble from the entry body.
PROPORTION_ENTRY = {"waist", "hits", "visually", "rise", "leg", "line", "proportion", "torso"}


class TestTheGoodCaseSurvives:
    GOOD = "It's less about your legs and more about where your waist hits visually."

    def test_it_is_detected_as_a_mechanism(self):
        """If this is not detected, the half of G3's exit that says the grounded-mechanism rate
        must not fall is unmeasurable, and a clean result would mean nothing."""
        assert causal_spans(self.GOOD) == [self.GOOD]

    def test_it_is_grounded_when_its_entry_fired(self):
        assert ungrounded_mechanisms(self.GOOD, grounding_terms=PROPORTION_ENTRY) == []

    def test_it_is_flagged_when_no_entry_backs_it(self):
        """The discrimination, from the other side: the same sentence with the corpus silent."""
        hits = ungrounded_mechanisms(self.GOOD, grounding_terms={"denim", "brand", "retailer"})
        assert len(hits) == 1


class TestTheWaveCases:
    @pytest.mark.parametrize(
        "line",
        [
            "Black leather has a reflective quality at night that brown doesn't match.",
            "The wedge has a slim profile, nothing bulky about it.",
            "Go camel wool overcoat instead, it gives more warmth for that.",
        ],
    )
    def test_invented_physics_is_caught(self, line):
        assert causal_spans(line), "not even detected as a claim"
        assert ungrounded_mechanisms(line, grounding_terms=PROPORTION_ENTRY)


class TestTheGuardsTheArchiveForced:
    """Three of the first four archive hits were false, and each cost a guard."""

    def test_a_conditional_asserts_nothing(self):
        """ "But IF it's heavier, has more texture, or sits differently, that changes things" is
        her correctly declining to claim anything about a garment she has not seen — the
        behaviour this round exists to produce."""
        line = "But if it's heavier, has more texture, or sits differently, that changes things."
        assert causal_spans(line) == []

    def test_a_scheduling_rationale_is_not_a_fashion_mechanism(self):
        """ "Thursday's dinner first SINCE it's closer" is a real causal connective attached to
        the calendar. It has no entry to trace to by construction."""
        line = "Thursday's dinner first since it's closer: what's the client like?"
        assert causal_spans(line) == []

    def test_a_real_claim_with_no_garment_noun_still_counts(self):
        """The domain guard must not become a garment-vocabulary gate. "The pleat gives it
        structure" names no garment and is exactly the kind of claim G3 is for."""
        assert causal_spans("The pleat and the clean tuck give it real structure.")


class TestItFailsSafe:
    def test_an_empty_union_is_inert(self):
        """A turn with nothing injected and nothing read has no grounding to check against.
        Calling every reason on it invented would make the rate a measure of retrieval volume."""
        assert ungrounded_mechanisms("Black leather has a reflective quality.", grounding_terms=set()) == []

    def test_a_hedged_claim_is_not_a_finding(self):
        """The exit is that she hedges or drops it, so hedging is the FIX. Counting it would
        punish the repair."""
        line = "I think black leather has a reflective quality at night."
        assert (
            ungrounded_mechanisms(line, grounding_terms=PROPORTION_ENTRY, hedged=lambda s: "i think" in s.lower()) == []
        )

    @pytest.mark.parametrize("bad", [None, "", 12345])
    def test_it_never_raises(self, bad):
        assert causal_spans(bad) == []
        assert ungrounded_mechanisms(bad, grounding_terms={"a"}) == []

    def test_a_crash_sets_last_error(self, monkeypatch):
        import controller.mechanism as m

        monkeypatch.setattr(m, "LAST_ERROR", None)
        monkeypatch.setattr(m, "_SENTENCE_SPLIT_RE", None)
        assert m.causal_spans("Black leather has a reflective quality.") == []
        assert m.LAST_ERROR
