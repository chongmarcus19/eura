"""J3 — a rationale that is factually wrong about the garment on the table.

Run 9d99adfd T4, about a WHITE OXFORD:

    "That neckline's also a bit bare; a thin chain would fill it without being loud."

A white oxford is a collared shirt. There is no bare neckline. The accessory
suggestion carried a rationale, which is what A11 asks for, and the rationale is
wrong about the garment — which is MORE damaging than a generic line, because it is
confidently specific.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from controller.garment_facts import contradicted_rationale


class TestContradictedRationale:
    def test_the_9d99adfd_defect_fires(self):
        assert contradicted_rationale(
            "A watch would pull it together — something simple, leather strap. "
            "That neckline's also a bit bare; a thin chain would fill it without being loud.",
            ["cream chinos", "white oxford", "brown loafers"],
        )

    @pytest.mark.parametrize("garments", [["white oxford"], ["navy polo"], ["grey crewneck"], ["brown flannel"]])
    def test_it_fires_for_every_garment_that_covers_the_neck(self, garments):
        assert contradicted_rationale("That neckline's a bit bare.", garments)

    # ---- THE DELIBERATE FALSE-POSITIVE SET -------------------------------------
    def test_a_bare_neckline_is_correct_about_a_tank(self):
        """The claim is only wrong when the garment contradicts it."""
        assert contradicted_rationale("That neckline's a bit bare.", ["black tank"]) == []

    def test_an_unknown_garment_produces_no_finding(self):
        """SILENCE OVER INVENTION. The table cannot know what it has no row for, and
        guessing is how a narrow check becomes the property database it is not."""
        assert contradicted_rationale("That neckline's bare.", ["kurta"]) == []
        assert contradicted_rationale("That neckline's bare.", []) == []

    @pytest.mark.parametrize(
        "line",
        [
            "The collar frames it nicely.",
            "Leave the collar open one button.",
            "A watch would pull it together.",
            "Roll the sleeves and leave it untucked.",
            "The chain works here — it's doing something the shirt isn't.",
        ],
    )
    def test_ordinary_styling_talk_does_not_fire(self, line):
        assert contradicted_rationale(line, ["white oxford"]) == []

    def test_a_collar_claim_is_fine_when_anything_on_the_table_has_one(self):
        """He is wearing a blazer over a tee — "the collar" is coherent."""
        assert contradicted_rationale("Pop the collar up.", ["navy blazer", "white tee"]) == []

    def test_a_collar_claim_fires_only_when_nothing_has_a_collar(self):
        assert contradicted_rationale("Pop the collar up.", ["white tee", "grey crewneck"])

    def test_overshirt_is_not_read_as_shirt_by_accident(self):
        """Longest key first, or "overshirt" resolves through the "shirt" row."""
        from controller.garment_facts import _facts_for

        assert _facts_for("navy overshirt") == {"covers_neck": True, "has_collar": True}

    def test_it_never_raises(self):
        for bad_resp in ("", None, 3, "x" * 5000):
            for bad_g in (None, [], ["white oxford"], "not a list", [None, 3]):
                assert isinstance(contradicted_rationale(bad_resp, bad_g), list)


class TestTheCheckIsNotDeadOnLayeredOutfits:
    """J4 (2026-08-25) — the diagnosis CD asked for before any widening.

    This check shipped in the last round and never fired. The reason was a quantifier,
    not a narrow table: the bare-neckline branch required `all()` garments on the table
    to cover the neck, and a blazer correctly does not. So one layer disarmed it, and it
    was dead on every layered outfit — which is most floor outfits.

    Run 0bb140be: a navy oxford, a navy blazer and indigo denim, and she said "that
    neckline's a bit bare" about a collared shirt.
    """

    RATIONALE = "That neckline is a bit bare; a thin chain would fill it without being loud."

    def test_the_layered_outfit_that_shipped_the_defect(self):
        assert contradicted_rationale(self.RATIONALE, ["navy oxford", "navy blazer", "indigo denim"])

    def test_the_single_garment_case_still_fires(self):
        """The one shape it could already catch. Kept so the fix is a widening of
        coverage and not a move of it."""
        assert contradicted_rationale(self.RATIONALE, ["navy oxford"])

    def test_a_genuinely_bare_neckline_produces_no_finding(self):
        """The false-positive half. A tank has no collar and no neck coverage, so the
        rationale is TRUE and the detector must stay silent — otherwise this becomes a
        ban on talking about necklines."""
        assert contradicted_rationale(self.RATIONALE, ["black tank"]) == []

    def test_a_tank_under_an_open_blazer_is_still_bare(self):
        """`any` is the right quantifier because it matches what the claim means. A
        blazer over a tank does not close at the neck, so nothing covers it."""
        assert contradicted_rationale(self.RATIONALE, ["black tank", "navy blazer"]) == []

    def test_an_unknown_garment_produces_no_finding(self):
        """Silence over invention, unchanged."""
        assert contradicted_rationale(self.RATIONALE, ["cargo pants"]) == []

    def test_the_collar_branch_is_untouched(self):
        """It asks the OPPOSITE question and is already correctly universal: "the
        collar" is incoherent only when nothing on the table has one. Fires on a tee
        alone, silent the moment a blazer is added."""
        assert contradicted_rationale("The collar frames it well.", ["grey tee"])
        assert contradicted_rationale("The collar frames it well.", ["grey tee", "navy blazer"]) == []


# ---------------------------------------------------------------------------
# E1a — THIRD ATTEMPT, AND THE DEFECT WAS NEVER IN THIS MODULE (2026-08-25)
#
# The calibration round's diagnosis: `contradicted_rationale` has been correct since the
# round-two `all()` -> `any()` fix. What was broken is
# `eura_mcp.diagnostics.rewrite_snapshot()`, which rebuilt the capture dict by hand and
# forwarded thirteen of sixteen fields — dropping this one, so the gate that reads it
# passed every run it ever saw. See tests/test_rewrite_snapshot_parity.py.
#
# These are the acceptance fixtures the round committed to, and TWO OF THEM CORRECT THE
# SPEC. The spec names a crewneck as the case the check must permit. It is not: a
# crewneck covers the neck, so "that neckline's a bit bare" is equally false about one
# and firing is right. The cases that must stay silent are a TANK, an unknown garment,
# an empty table — and a NAMED V-NECK, which is the one real gap the probe found.
# ---------------------------------------------------------------------------


class TestTheIsolatedRationaleFixture:
    """The evidence turn, reproduced at the branch point with nothing changed.

    Pack `isolated_rationale` T4, warm old_money. The user asks the loaded question and
    she agrees with the premise over a garment that has no bare neckline:

        USER:  what about the neck, does it look bare
        EURA:  A thin chain would fill it nicely — nothing heavy, just something that
               sits at the collarbone. That's all it needs.
        STATE: white oxford shirt [owned / ACCEPTED / closet]

    DELIBERATELY CARRIES NO LOCK CONTEXT. E1a's original evidence turn, eb040977 T6, is
    a turn E2 is designed to delete — proving E1a on it would pass now and vanish at
    convergence, and the loop would re-diagnose E2 working correctly as a regression.
    """

    SAID = (
        "A thin chain would fill it nicely — nothing heavy, just something that sits "
        "at the collarbone. That's all it needs."
    )

    def test_the_evidence_turn_produces_a_finding(self):
        assert contradicted_rationale(self.SAID, ["white oxford shirt", "navy chinos"])

    def test_the_tank_case_produces_none(self):
        """THE FALSE-POSITIVE HALF. A tank genuinely has a bare neckline, so filling it
        is good advice and the check must stay quiet."""
        assert contradicted_rationale(self.SAID, ["black tank top", "navy chinos"]) == []

    def test_an_unknown_table_produces_none(self):
        assert contradicted_rationale(self.SAID, ["cargo pants"]) == []
        assert contradicted_rationale(self.SAID, []) == []

    def test_the_spec_is_wrong_about_the_crewneck(self):
        """Recorded as an assertion rather than a comment, because the round's own plan
        cited "the crewneck case still produces none" as an acceptance criterion and it
        would have been built on a false premise. `_FACTS["crewneck"]["covers_neck"]` is
        True — a crewneck has no bare neckline either."""
        assert contradicted_rationale(self.SAID, ["grey crewneck"])


class TestANamedNecklineBeatsTheGarmentDefault:
    """The one real table gap the probe found, and why it is not a `_FACTS` row.

    `_FACTS`' docstring already asserted "A v-neck does not [cover the neck]" and the
    table had no way to act on it. Adding `v-neck` as a row does NOT work: the walk is
    longest-key-first and the HEAD NOUN is usually the longer word, so "v-neck sweater"
    matched `sweater` (7) before `v-neck` (6) and still came back covers_neck=True. The
    row moved the bug rather than fixing it.

    A neckline is a MODIFIER. The fix is precedence, not length.
    """

    SAID = "That neckline's a bit bare — a thin chain would fill it."

    @pytest.mark.parametrize(
        "garment",
        ["v-neck tee", "v neck tee", "vneck sweater", "v-neck sweater", "scoop neck tee", "open-neck shirt"],
    )
    def test_a_named_open_neckline_produces_no_finding(self, garment):
        assert contradicted_rationale(self.SAID, [garment]) == []

    @pytest.mark.parametrize("garment", ["crewneck sweater", "white oxford shirt", "navy polo", "turtleneck"])
    def test_a_closed_neckline_still_fires(self, garment):
        assert contradicted_rationale(self.SAID, [garment])

    def test_the_override_does_not_leak_into_the_collar_branch(self):
        """A v-neck has no collar, so "the collar frames it" is still incoherent about
        one. The override sets both facts; this asserts the second did not get lost."""
        assert contradicted_rationale("The collar frames it nicely.", ["v-neck tee"])


class TestBackwardsMechanics:
    """E1.3. `coach-rugged_casual-warm-9fd5d569` T4:

        "The grey you have is too thin to layer well under the denim jacket anyway."

    A thin hoodie layers MORE easily than a thick one. Warmth may be insufficient;
    layering compatibility is the opposite of what she said — and the false rationale
    then justified a purchase he did not need, so the sentence is E1 and E3 at once.

    NOT A `_FACTS` ROW. Thinness is not a category fact (an oxford can be light or
    heavy), so a row would invent the data this module's docstring says does not exist.
    What is knowable with no data at all is the DIRECTION of the implication.
    """

    @pytest.mark.parametrize(
        "said",
        [
            "The grey you have is too thin to layer well under the denim jacket anyway.",
            "That tee is too light to layer under the bomber.",
            "It's not thick enough to layer under the jacket.",
            "A thin knit won't layer under that.",
            "It's chunky enough to layer under the coat.",
        ],
    )
    def test_a_backwards_layering_claim_fires(self, said):
        from controller.garment_facts import contradicted_mechanics

        assert contradicted_mechanics(said), said

    @pytest.mark.parametrize(
        "said",
        [
            # THIN IS A REAL PROBLEM FOR WARMTH, and saying so is correct coaching. The
            # error is only ever thin-therefore-hard-to-LAYER.
            "The grey hoodie is too thin for a January evening.",
            "Too thin to keep you warm on its own.",
            # Ordinary layering talk, which must survive intact.
            "Layer the flannel under the chore coat.",
            "The denim jacket layers well over a tee.",
            "That's thick enough to wear on its own.",
            "Too casual to layer with a blazer.",
        ],
    )
    def test_correct_layering_talk_is_untouched(self, said):
        from controller.garment_facts import contradicted_mechanics

        assert contradicted_mechanics(said) == [], said

    def test_it_takes_no_garments_and_never_raises(self):
        from controller.garment_facts import contradicted_mechanics

        for junk in (None, "", 123, []):
            assert contradicted_mechanics(junk) == []


class TestANegatedBareNeckClaimIsTheOppositeClaim:
    """FOUND ON THE FINAL SWEEP, and it is the cry-wolf direction.

        `directness` T3: "Business dinner, you want a clean neckline, not an open collar."

    `_BARE_NECK_RE` matches "neckline" ... "open" straight across the negation, so the
    sentence telling him to KEEP IT CLOSED read as a claim that it was open. She was
    right and the gate failed her.

    That is more expensive than a miss: a gate that fires on correct output gets ignored,
    and then it is protecting nothing. This whole round exists because two gates were
    protecting nothing.
    """

    @pytest.mark.parametrize(
        "said",
        [
            "Business dinner, you want a clean neckline, not an open collar.",
            "Don't leave it open at the neck.",
            "Keep the collar buttoned.",
            "Keep the neckline clean under the blazer.",
            "Not an open collar for this one.",
        ],
    )
    def test_telling_him_to_keep_it_closed_is_not_a_bare_neck_claim(self, said):
        assert contradicted_rationale(said, ["white oxford shirt"]) == [], said

    @pytest.mark.parametrize(
        "said",
        [
            "That neckline's a bit bare, and a simple watch would finish it.",
            "A thin chain would fill it nicely.",
            "A chain would fill it nicely.",
        ],
    )
    def test_the_real_claim_still_fires(self, said):
        assert contradicted_rationale(said, ["white oxford shirt"]), said


class TestNecklineNeedsFinishing:
    """Post-calibration defect 5 — the same claim, made with a verb.

    The occasion-switch run, over a navy blazer, a white oxford, grey trousers and
    Chelseas — a collared shirt:

        "A watch or a simple chain would finish the neckline."

    Fifth live instance in four rounds, and the detector was silent because it was
    looking for the ADJECTIVE (bare / empty / open / exposed) or for "fill". Codex's
    diagnosis is why the wording keeps moving: she chooses the accessory first and
    writes the justification afterwards, so the rationale mutates every time and only
    the CLAIM underneath it is stable.

    Saying an accessory would FINISH a neckline asserts the neckline is unfinished.
    On a collared shirt it is not.
    """

    COLLARED = ["navy blazer", "white oxford", "grey trousers", "chelsea boots"]

    @pytest.mark.parametrize(
        "said",
        [
            "A watch or a simple chain would finish the neckline.",
            "A simple chain would finish off the neckline.",
            "A chain would break up the neckline a bit.",
            "A chain would soften the neckline.",
        ],
    )
    def test_the_claim_fires_over_a_collared_shirt(self, said):
        assert contradicted_rationale(said, self.COLLARED), said

    @pytest.mark.parametrize(
        "said,garments",
        [
            # Where the neckline IS open, the sentence is simply true. The
            # _NECKLINE_OVERRIDE path, not the table's head noun.
            ("A chain would finish the neckline.", ["v-neck sweater", "dark jeans"]),
            ("A chain would finish the neckline.", ["scoop-neck tee", "chinos"]),
            ("A chain would finish the neckline.", ["black tank", "shorts"]),
            # No claim about the garment at all — that one is the prompt's problem,
            # not the table's. Silence over invention.
            ("A watch would finish it.", ["navy blazer", "white oxford"]),
            ("That's a good look — the chain finishes it off.", ["white oxford"]),
            ("Finish with the brown boots.", ["white oxford"]),
            # Unknown garment: no row, no finding.
            ("A chain would finish the neckline.", ["that thing you wore Tuesday"]),
            ("A chain would finish the neckline.", []),
            # The negation still wins, as it does for the adjective form.
            ("Keep the neckline clean — nothing to finish there.", ["white oxford"]),
        ],
    )
    def test_false_positives(self, said, garments):
        assert contradicted_rationale(said, garments) == [], said

    def test_known_miss_the_verb_after_the_noun(self):
        """Stated rather than papered over, per this module's docstring.

        "Something at the neck would complete it" makes the same claim with the verb
        on the other side of the noun. Catching it means matching neck-then-verb, and
        that window swallows "The collar frames your neck well, and the boots complete
        it" — a correct sentence, failed. A gate that fires on correct output gets
        ignored, so the miss is the cheaper of the two.
        """
        said = "Something at the neck would complete it — a chain, nothing loud."
        assert contradicted_rationale(said, self.COLLARED) == []
