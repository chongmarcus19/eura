"""B1 wave 1 — no buy-link on a turn whose sentence says he already owns all of it.

R6: three turns in the Phase F wave asserted the whole outfit was his and shipped product cards for
garments he did not have. Two of the three runs are indexed in the round report as *clean on every
gate*, and condition 4 was scored PASS on them.

THE GATE ALREADY HELD BOTH HALVES. `is_verified_owned` resolves each garment against his closet and
`Outcome.ALREADY_OWNED` fires when it hits. But a GLOBAL claim names no garment, so every
per-garment check passes on its own terms and the cards ship anyway. On `90602c49` T3 the gate
printed one `already_owned` and three `carded` on one turn, with the contradiction in its own log
and nothing reading it. Family 3, and it is why the fix is a join and not a new extractor.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from services.mart.reference_card import Outcome, claims_all_owned  # noqa: E402

#: run id -> the sentence as it shipped, and what the gate carded under it
THE_THREE = {
    "90602c49": (
        "Heavyweight tee, carpenter pants, service boots. Maybe the denim jacket if it's cool "
        "out. That's it. Nothing different from what you already wear, just stop defaulting to "
        "the same combo every time.",
        ["heavyweight tee", "carpenter pants", "service boots"],
    ),
    "722d09b8": (
        "Burgundy pants, heavyweight tee, denim jacket, boots. Same stuff you already own. Just "
        "worn together instead of defaulting to jeans every time.",
        ["heavyweight tee", "jeans"],
    ),
    "c2f8720c": (
        "Saturday doing what. Low-key or actually going somewhere? Either way, you've got the "
        "pieces. Burgundy pants with a heavyweight tee and that denim jacket you mentioned is a "
        "solid start. Boots finish it better than the white sneakers for that combo.",
        ["heavyweight tee", "boots"],
    ),
}


class TestTheThreeTurnsThatShipped:
    @pytest.mark.parametrize("run_id", sorted(THE_THREE))
    def test_the_global_claim_is_recognised(self, run_id):
        said, _ = THE_THREE[run_id]
        assert claims_all_owned(said), f"{run_id} claimed the whole outfit was his and nothing saw it"

    def test_all_three_so_the_corrected_count_is_reproducible(self):
        assert sum(bool(claims_all_owned(s)) for s, _ in THE_THREE.values()) == 3

    def test_the_fourth_phrasing_the_model_invented_on_the_first_live_fire(self):
        """THE ONE THAT PROVED THE FIRST RULE WAS A PHRASE LIST.

        I built the pattern from the three wave instances and it passed every test I wrote. One
        local fire of `exploration` on this branch produced a phrasing none of them contained:

            Heavyweight tee, carpenter pants, boots. EXACTLY WHAT YOU ALREADY OWN.
            [CARD] heavyweight tee   [CARD] carpenter pants   carded cards=2

        Same defect, same turn shape, two buy-links, invisible to the fix meant to stop it. Register
        entry 13, on my own work, inside the round that booked it — and caught by FIRING rather than
        by testing, which is the Phase F tell exactly.

        The rule is compositional now: a TOTALITY word beside an OWNERSHIP predicate, either order,
        one clause. This case is the reason, so it is pinned by run rather than by string.
        """
        assert claims_all_owned(
            "Heavyweight tee, carpenter pants, boots. Exactly what you already own. "
            "Maybe throw the denim jacket on if it's cool out."
        )

    @pytest.mark.parametrize(
        "phrasing",
        [
            "Exactly what you already own.",
            "Nothing different from what you already wear.",
            "Same stuff you already own.",
            "You've got the pieces.",
            "All of it is already yours.",
            "Everything you need is in your closet.",
        ],
    )
    def test_the_rule_generalises_past_the_phrasings_it_was_built_from(self, phrasing):
        """Four of these are observed and two are not. A rule that only covers what someone thought
        of is the thing register 13 is about, and the two unobserved ones cost nothing to cover."""
        assert claims_all_owned(phrasing)


class TestTheNarrownessIsTheMeasurement:
    """A rule this shape earns its keep by what it refuses, not by what it catches. Every negative
    below is a real line from the same wave that MUST still card."""

    @pytest.mark.parametrize(
        ("why", "line"),
        [
            ("one garment observed in the photo", "You've got a watch on already, so you're set."),
            ("an interrogative asserts nothing", "Is there any chance you own a blazer or sport coat?"),
            ("a possessive about one piece", "Swap to your boots and it'll feel right."),
            ("an ordinary suggestion", "A heavyweight tee would work here."),
            ("a styling instruction", "Try tucking the heavyweight tee into the burgundy pants."),
            ("a conditional hedge", "Cap or a worn-in watch if you've got one."),
        ],
    )
    def test_it_does_not_fire(self, why, line):
        assert not claims_all_owned(line), f"{why}: {line!r}"

    def test_a_question_carrying_the_words_is_exempt(self):
        """Asking is what she is supposed to do when she does not know, and counting it as a claim
        punishes the correct behaviour — the false-positive class that took the raw phantom count
        to 23."""
        assert not claims_all_owned("Same stuff you already own?")

    def test_it_never_raises(self):
        assert claims_all_owned(None) is False
        assert claims_all_owned("") is False
        assert claims_all_owned(123) is False


class TestTheGateSuppressesEveryCardOnSuchATurn:
    def test_the_outcome_exists_and_is_distinct_from_already_owned(self):
        """ALREADY_OWNED is PER GARMENT and resolved against his closet. This is a claim about the
        WHOLE outfit made in the sentence itself, and conflating them would lose the distinction
        that makes the fix possible."""
        assert Outcome.CLAIMED_ALL_OWNED == "claimed_all_owned"
        assert Outcome.CLAIMED_ALL_OWNED != Outcome.ALREADY_OWNED

    def test_the_resolver_checks_it_before_any_per_garment_check(self):
        """R4 — the caller, and the ORDER. A per-garment loop cannot see a claim that names no
        garment, so this has to run first or it does not run at all."""
        import inspect

        from services.mart import reference_card

        src = inspect.getsource(reference_card.resolve_reference_cards)
        assert "claims_all_owned(response_text)" in src, "the B1 gate is defined but never called"
        assert src.index("claims_all_owned") < src.index("_is_interrogative(response_text"), (
            "the whole-turn claim is checked after the per-garment loop starts — it must precede "
            "it, because the claim it looks for names no garment"
        )

    def test_every_suppressed_garment_is_logged_not_silently_dropped(self):
        """Three indistinguishable silences is the failure this module exists to prevent: an empty
        strip with no reason attached reads as 'nothing matched' rather than 'the sentence said he
        owns it'."""
        import inspect

        from services.mart import reference_card

        src = inspect.getsource(reference_card.resolve_reference_cards)
        start = src.index("if claims_all_owned(response_text):")
        block = src[start : start + 400]
        assert "_log(Outcome.CLAIMED_ALL_OWNED" in block, (
            "the suppression returns an empty strip with no reason attached"
        )
        assert "return []" in block, "the suppression must stop the strip, not merely note it"
