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
