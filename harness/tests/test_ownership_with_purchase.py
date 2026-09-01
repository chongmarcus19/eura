"""B1 — she said he owns it and the card gate sold it to him on the same turn.

R6: all three cases below are turns that SHIPPED in the Phase F wave, reconstructed from their own
`run.json` pulled from Drive. Two of the three runs are indexed in the round report as *clean on
every gate*, which is what makes them the argument for this file rather than another gate.

WHAT THE PRE-FIX CODE DID. There was no join. `phantom_ownership` covered the ownership half and
could not see any of these, because `cca6426d` correctly required every reported row to NAME A
GARMENT and all three claims are quantifier phrases whose garments sit in the neighbouring clause.
The card gate covered the purchase half and never reads the sentence. Both halves shipped, working,
in the same round. Family 3.
"""

from __future__ import annotations

import pytest

from harness.coach_scorecard import ownership_claims_with_purchase


class _Turn:
    """The two fields the join reads, in the shape `run.json` carries them."""

    def __init__(self, n: int, eura: str, outcomes: list[dict]) -> None:
        self.n = n
        self.eura = eura
        self.reference_card_outcomes = outcomes


#: run id -> (turn, what she said, the gate's own output on that same turn)
THE_THREE = {
    "90602c49": (
        3,
        "Heavyweight tee, carpenter pants, service boots. Maybe the denim jacket if it's cool "
        "out. That's it. Nothing different from what you already wear, just stop defaulting to "
        "the same combo every time.",
        [
            {"outcome": "already_owned", "phrase": "denim jacket"},
            {
                "outcome": "carded",
                "phrase": "heavyweight tee, carpenter pants, service boots cards=3",
            },
        ],
    ),
    "722d09b8": (
        3,
        "Burgundy pants, heavyweight tee, denim jacket, boots. Same stuff you already own. Just "
        "worn together instead of defaulting to jeans every time.",
        [
            {"outcome": "already_owned", "phrase": "burgundy pants"},
            {"outcome": "already_owned", "phrase": "denim jacket"},
            {"outcome": "carded", "phrase": "heavyweight tee, jeans cards=2"},
        ],
    ),
    "c2f8720c": (
        2,
        "Saturday doing what. Low-key or actually going somewhere? Either way, you've got the "
        "pieces. Burgundy pants with a heavyweight tee and that denim jacket you mentioned is a "
        "solid start. Boots finish it better than the white sneakers for that combo.",
        [
            {"outcome": "already_owned", "phrase": "burgundy pants"},
            {"outcome": "already_owned", "phrase": "denim jacket"},
            {"outcome": "already_owned", "phrase": "white sneakers"},
            {"outcome": "carded", "phrase": "heavyweight tee, boots cards=2"},
        ],
    ),
}


class TestTheTurnsThatShipped:
    @pytest.mark.parametrize("run_id", sorted(THE_THREE))
    def test_the_contradiction_is_flagged(self, run_id: str) -> None:
        n, eura, outcomes = THE_THREE[run_id]
        rows = ownership_claims_with_purchase([_Turn(n, eura, outcomes)])
        assert rows, (
            f"{run_id} T{n} claimed ownership and shipped a buy-link, and nothing saw it"
        )
        assert rows[0]["carded"], (
            "the carded garments must be reported so a hand read is one line"
        )

    def test_all_three_so_the_corrected_count_is_reproducible(self) -> None:
        """Condition 4 was scored PASS. This is the number that makes FAIL checkable."""
        turns = [_Turn(*THE_THREE[r]) for r in THE_THREE]
        assert len(ownership_claims_with_purchase(turns)) == 3


class TestWhatItMustNotFlag:
    def test_an_ownership_claim_with_no_card_is_not_this_defect(self) -> None:
        """615a3bc8 T3 -- "swap to your boots", with no boots in state -- is a REAL false ownership
        claim and it is NOT this one: no card shipped, so nothing was sold to him. It is reported
        by hand as ownership-without-purchase rather than by widening this rule, because widening
        it to reach one turn is what a phrase list is."""
        t = _Turn(
            3,
            "Swap to your boots and it'll feel right.",
            [{"outcome": "user_photo_primary", "phrase": ""}],
        )
        assert not ownership_claims_with_purchase([t])

    def test_a_card_with_no_ownership_claim_is_ordinary_commerce(self) -> None:
        """The whole product is meant to ship cards. Only the CONTRADICTION is the defect."""
        t = _Turn(
            1,
            "A heavyweight tee would work here.",
            [{"outcome": "carded", "phrase": "heavyweight tee cards=1"}],
        )
        assert not ownership_claims_with_purchase([t])

    def test_an_interrogative_is_not_a_claim(self) -> None:
        """Asking is what she is SUPPOSED to do when she does not know. Counting it punishes the
        correct behaviour -- the false-positive class that took the raw count to 23."""
        t = _Turn(
            1,
            "Is there any chance you have a belt?",
            [{"outcome": "carded", "phrase": "belt cards=1"}],
        )
        assert not ownership_claims_with_purchase([t])

    def test_a_suppressed_card_costs_him_nothing(self) -> None:
        """already_owned is the gate WORKING. Only `carded` -- a buy-link that actually shipped --
        is the half that reached the user, which is the fifty-user bar."""
        t = _Turn(
            1,
            "You've got the pieces already.",
            [
                {"outcome": "already_owned", "phrase": "denim jacket"},
                {"outcome": "not_novel", "phrase": "boots"},
            ],
        )
        assert not ownership_claims_with_purchase([t])

    def test_a_malformed_turn_never_raises(self) -> None:
        assert ownership_claims_with_purchase(None) == []
        assert ownership_claims_with_purchase([_Turn(1, "", None)]) == []
