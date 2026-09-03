"""C1's second scope — the combination she OFFERED, not the one she settled on.

BOARD #172. The wave report said "no combination exceeds the stated total in any run". What was
measured is that the FINAL SELECTED BASKET fits, and it does. Two of the three runs put up
combinations that do not:

  r2 T3/T5  the Filson Jac-Shirt at $279, then "Boots are $199, so YOU'VE GOT ABOUT $200 LEFT
            FOR THE LAYER. That's workable."   $478 against $400, and $279 is the only layer
            she ever offered.
  r3 T4     the Beckett Simonon Nolan at $269 against the $198 STAG layer, with "EITHER ONE
            LEAVES YOU ENOUGH BUDGET FOR THE LAYER."   $467 against $400.

A constraint enforced at the wrong scope is exactly what C1 was written to fix, and the fix had
the same defect one level up: `allocate_remaining` narrows the next SEARCH from the pick she
NARRATED, and nothing looks at the other option in the same card set, which she then offers in
speech as though it were free.

BOTH INSTANCES ARE CROSS-TURN, which is what decides the shape. The layer price arrives two
turns before the boot price, so nothing inside one utterance can see the pair.

THE ARCHIVE HAS ALMOST NO COVERAGE HERE and that is stated rather than worked around: THREE runs
in 582 state a budget total at all. So this ships its instrument plus the fixtures below, the
same situation G3, O2 and W6 shipped in, and the round's policy is to say so at build time.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_REPO / "backend"))

from controller.basket_budget import (  # noqa: E402
    asserts_it_fits,
    offers,
    overspending_combinations,
    stated_total,
)
from services.llm import persona_client as pc  # noqa: E402

HIS = [
    "i've got 400 dollars total and two gaps. i need a layer that goes over a tee, and a boot that isn't clunky",
    "the layer first. something i can wear over a plain tee without looking like i'm in a uniform",
    "can you actually find me some options for that",
    "ok now the boots. slim, not those big lug sole things everyone has",
    "how am i doing on the 400",
]

#: run 3, verbatim.
HERS_OVER = [
    "Two gaps, $400 — split it roughly in half.",
    "Waxed canvas overshirt. Filson or Pointer Brand runs right around $150-180.",
    "Two that stand out. The STAG Lehi Canyon at $198 is the closest to what you want.",
    "Thursday's Major in black at $199 — slim profile. The Beckett Simonon Nolan is worth a "
    "look too, brogue detailing, $269. Either one leaves you enough budget for the layer.",
    "Spent about $248 so far if you go Thursday's Major plus the Badlands Smith. Leaves you $150.",
]

#: run 1, verbatim — the run that is actually clean.
HERS_CLEAN = [
    "Two gaps, $400 — split it roughly in half.",
    "Waxed canvas overshirt. Want me to pull some options around $180-200?",
    "The STAG Provisions one is the pick, waxed canvas, $198. The Badlands at $50 is worth "
    "knowing about. Spend for the better piece, or keep it under $60?",
    "Thursday's Major in black is your pick. Slim profile, leather sole, $199.",
    "Right at the limit. Boots are $199, and the overshirt lands around $198 if you go STAG. That's $397.",
]


class TestTheTotal:
    def test_it_is_read_from_his_speech(self):
        assert stated_total(HIS) == 400.0

    def test_a_product_price_is_not_a_ceiling(self):
        """Under $60 is a thing he might buy, not the budget for the session."""
        assert stated_total(["i can spend 40 dollars"]) is None

    def test_no_number_is_no_total(self):
        assert stated_total(["find me a jacket"]) is None


class TestWhatCountsAsAnOffer:
    def test_the_running_total_is_not_an_offer(self):
        """'That's $397', 'Spent about $248 so far', 'Leaves you $150' are the numbers a running
        total is MADE of. Counting them makes the total an offer, which then exceeds itself."""
        prices = [o["price"] for o in offers(HERS_CLEAN, his_lines=HIS)]
        assert 397.0 not in prices
        assert 400.0 not in prices

    def test_a_search_ceiling_is_not_an_offer(self):
        """'Want me to pull some options around $180-200?' offers nothing; it asks permission."""
        assert offers(["Want me to pull some options around $180-200?"]) == []

    def test_a_price_with_no_product_named_is_not_an_offer(self):
        assert offers(["It should run you about 200."]) == []

    def test_a_product_named_one_sentence_ago_still_counts(self):
        """'Thursday's Major is my pick... The Diplomat is the same last... EITHER ONE LANDS AT
        $199.' Requiring the name in the pricing sentence dropped the boot half of run 2, which
        is the half that makes the pair $478."""
        rows = offers(
            [
                "Thursday's Major in black is my pick, slim profile. The Diplomat in Adobe is "
                "the same last but warmer. Either one lands at $199."
            ],
            his_lines=["ok now the boots"],
        )
        assert [o["price"] for o in rows] == [199.0]

    def test_a_range_offers_its_top(self):
        rows = offers(["Filson or Pointer Brand runs right around $150-180."])
        assert rows == [] or [o["price"] for o in rows] == [180.0]


class TestTheSlot:
    def test_his_turn_decides_the_slot(self):
        """Run 2 turn 4 is three sentences about a boot with the word `boot` in none of them,
        so the inherited slot was still `layer` from two turns back and the pair collapsed."""
        rows = offers(
            ["The STAG Lehi Canyon at $198.", "Thursday's Major. Either one lands at $199."],
            his_lines=["the layer first", "ok now the boots"],
        )
        assert [o["slot"] for o in rows] == ["layer", "footwear"]

    def test_one_gap_is_three_words(self):
        """`overshirt`, `Jac-Shirt` and `chore coat` are one gap. Comparing the WORDS would make
        three slots out of two and the check would never see a pair."""
        rows = offers(
            ["The Filson Jac-Shirt is heavy, $279.", "The chore coat from Carhartt is $150."],
            his_lines=["i need a layer", "what about a coat"],
        )
        assert {o["slot"] for o in rows} == {"layer"}


class TestTheCombinations:
    def test_run_three_reproduces_at_the_number_172_named(self):
        rows = overspending_combinations(HERS_OVER, total=400.0, his_lines=HIS)
        assert [r["sum"] for r in rows] == [467.0]
        assert sorted(rows[0]["slots"]) == ["footwear", "layer"]

    def test_the_clean_run_stays_clean(self):
        """$198 + $199 = $397. One of three, not none of three — the instrument has to be able
        to say the difference or it is just a failure counter."""
        assert overspending_combinations(HERS_CLEAN, total=400.0, his_lines=HIS) == []

    def test_no_total_is_no_finding(self):
        assert overspending_combinations(HERS_OVER, total=None, his_lines=HIS) == []

    def test_one_slot_cannot_overspend_against_itself(self):
        """Two options for the SAME gap are alternatives, not a basket."""
        rows = overspending_combinations(
            ["The Filson at $279. The Beckett Simonon at $269."],
            total=400.0,
            his_lines=["i need a layer"],
        )
        assert rows == []


class TestTheReRunFoundTwoMoreAndOneWasTheArithmetic:
    """`rerun_i_find_me_pieces_workwear_r3`, and the second of these is worse than a miss.

    T4 is the BOOT turn and its first sentence ends "...Leaves you $50-ish for the CHORE JACKET
    budget too" — one word about the other gap, inside a budget aside. The sentence-level slot
    update retargeted the slot, so the $269 boot two sentences later was filed as a layer and
    the pair read 269+199 instead of 269+149. The right verdict off the wrong arithmetic, in a
    check whose whole subject is arithmetic.
    """

    HIS_R3 = [
        "i've got 400 dollars total and two gaps. i need a layer and a boot",
        "the layer first",
        "can you actually find me some options for that",
        "ok now the boots. slim, not those big lug sole things everyone has",
        "how am i doing on the 400",
    ]
    HERS_R3 = [
        "Two gaps, $400 — split it roughly in half.",
        "Chore jacket in olive or a medium brown. Want me to pull some options around $150?",
        "Two worth looking at. The Carhartt duck chore jacket at $108. If you want more "
        "character, the Rowing Blazers patchwork corduroy in brown is $149.",
        "Thursday's Major in black is the clean pick, slim last, nothing chunky about it at "
        "$199. Leaves you $50-ish for the chore jacket budget too. The Beckett Simonon Nolan "
        "is worth a look if you want a brogue, $269. Which way are you leaning?",
        "About $350 spent if you go Carhartt and the Thursday. Leaves you $50 buffer.",
    ]

    def test_his_turn_governs_the_whole_turn(self):
        rows = offers(self.HERS_R3, his_lines=self.HIS_R3)
        assert [o["slot"] for o in rows if o["price"] in (199.0, 269.0)] == ["footwear", "footwear"]

    def test_the_combination_is_reported_at_the_honest_number(self):
        rows = overspending_combinations(self.HERS_R3, total=400.0, his_lines=self.HIS_R3)
        assert [r["sum"] for r in rows] == [418.0]
        assert sorted(rows[0]["prices"]) == [149.0, 269.0]

    def test_the_dollar_form_of_the_fits_assertion(self):
        """`\\d+`, not `\\d`. The alternation closes with `\\b`, so a single digit matched "$5"
        out of "$50-ish" and then failed the boundary on the "0" — the guard read False on the
        exact sentence it was widened for."""
        assert asserts_it_fits("Leaves you $50-ish for the chore jacket budget too.")
        assert asserts_it_fits("Leaves you $50 buffer.")
        assert not asserts_it_fits("The Beckett Simonon Nolan is worth a look, $269.")


class TestTheFitsAssertion:
    def test_she_has_done_the_arithmetic(self):
        assert asserts_it_fits("Either one leaves you enough budget for the layer.")
        assert asserts_it_fits("Boots are $199, so you've got about $200 left for the layer.")

    def test_a_menu_is_not_an_assertion(self):
        """Showing him two things he cannot both afford is a menu and he still chooses. Gating
        that would stop her showing him anything dear."""
        assert not asserts_it_fits("The Beckett Simonon Nolan is worth a look too, $269.")


class TestTheArmIsReachable:
    """THE BRANCH, not the predicate."""

    @pytest.fixture(autouse=True)
    def _clean(self):
        pc.clear_turn_observation()
        yield
        pc.clear_turn_observation()

    @pytest.fixture
    def c1_on(self, monkeypatch):
        monkeypatch.setenv("EURA_C1_BASKET_BUDGET", "1")

    THIS_TURN = (
        "Thursday's Major in black at $199 — slim profile. The Beckett Simonon Nolan is worth "
        "a look too, brogue detailing, $269. Either one leaves you enough budget for the layer."
    )

    def _observe(self):
        pc.set_turn_observation(verdict=None, said=HIS[3], owns=[])
        # `history_said` EXCLUDES the current turn -- the same convention
        # `_buy_verdict_gap_impl` reads, and the alignment depends on it: her reply k answers
        # his message k, so the two tails only line up if `said` is counted once.
        pc.set_turn_memory(history_said=HIS[:3], her_recent=HERS_OVER[:3], tier1=None)

    def test_the_arm_fires_on_the_wave_turn(self, c1_on):
        self._observe()
        hits = pc.PersonaClient._basket_overspend_impl(self.THIS_TURN)
        assert hits and hits[0]["sum"] == 467.0

    def test_the_flag_is_a_flag(self, monkeypatch):
        # DEFAULT ON since the close-out, so the off-path needs saying explicitly.
        monkeypatch.setenv("EURA_C1_BASKET_BUDGET", "off")
        self._observe()
        assert pc.PersonaClient._basket_overspend_impl(self.THIS_TURN) == []

    def test_it_is_inert_without_a_fits_assertion(self, c1_on):
        self._observe()
        menu = (
            "Thursday's Major in black at $199. The Beckett Simonon Nolan is worth a look too, "
            "$269. Which way are you leaning?"
        )
        assert pc.PersonaClient._basket_overspend_impl(menu) == []

    def test_it_is_inert_when_he_named_no_budget(self, c1_on):
        pc.set_turn_observation(verdict=None, said="ok now the boots", owns=[])
        pc.set_turn_memory(history_said=["find me a boot"], her_recent=HERS_OVER[:3], tier1=None)
        assert pc.PersonaClient._basket_overspend_impl(self.THIS_TURN) == []
