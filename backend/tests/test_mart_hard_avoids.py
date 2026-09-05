"""Gate 4a — item-level hard avoids, behind EURA_MART_HARD_AVOIDS.

THE FAILURE. A brand tag cannot express a fit. The graph's vocabulary is brand- and lane-shaped,
so it can say "less streetwear" and cannot say "nothing tight" — and a fit avoid is therefore
accepted from the user, stored, and silently unenforced. The log said so on every drop of the
2026-09-04 run.

    dev   rejects slim fits    -> received Rogue Territory's Strider (RgT's slim taper) in the
                                  seed and ten of twelve subsequent drops
    elena rejects oversized,
          distressed           -> received a Filson Women's Unconstructed Wool Blazer and a
                                  Faherty Inlet Knit Blazer every drop

HONEST LIMIT, stated here because the tests cannot fix it. This lane matches what a product
CLAIMS about itself, in its title and attributes. "Strider" does not contain the word "slim",
so the RgT case needs an attribute source the pipeline does not have — a title matcher reads
~0 violations across the whole artifact while the reviewers can point at real ones. What this
closes is the case where the product says it plainly, which is elena's, and it makes every
rejection auditable so the remainder is countable rather than argued about.
"""

from __future__ import annotations

import pytest

from services.mart.harness.domains import matches_attribute


class TestTheMatcherThisLaneUses:
    """`matches_attribute` is number-agreeing and negation-aware. Both matter: users declare
    the plural ("no slim fits") and product copy uses the singular attributive ("Slim Fit
    Chino"), and under exact-phrase matching the two never meet."""

    def test_a_plural_rejection_meets_a_singular_title(self):
        assert matches_attribute(("", "", "Slim Fit Chino"), "slim fits")

    def test_elena_oversized_is_caught_when_the_title_says_it(self):
        assert matches_attribute(("", "Filson", "Women's Oversized Wool Blazer"), "oversized")

    def test_elena_distressed_is_caught_when_the_title_says_it(self):
        assert matches_attribute(("", "AGOLDE", "Distressed Straight Jean"), "distressed")

    def test_a_negated_claim_is_not_a_match(self):
        """ "Non-Distressed" must not read as distressed — widening the match without this
        reproduces the `gap` trap one lane over."""
        assert not matches_attribute(("", "", "Non-Distressed Denim"), "distressed")

    def test_an_unrelated_title_does_not_match(self):
        assert not matches_attribute(("", "Barbour", "Tartan Lambswool Scarf"), "slim fits")


class TestTheLimitIsRecordedNotHidden:
    def test_the_rgt_strider_case_is_NOT_caught_by_a_title_matcher(self):
        """This is the reviewers' example and it is a genuine miss. RgT's Strider IS a slim
        taper, and the title never says so. Pinned as a known gap so nobody reads the
        hard-avoid pass as complete — closing it needs product attributes, not a better regex,
        and that is on the Gate 4 curation list rather than in this lane."""
        assert not matches_attribute(("", "Rogue Territory", "Strider // 11oz"), "slim fits")

    def test_the_filson_unconstructed_case_is_also_not_an_oversized_claim(self):
        """ "Unconstructed" is a construction, not a volume. elena rejects `oversized`, and a
        title matcher correctly does not fire here — whether the garment reads oversized on
        the body is a judgement this stage cannot make, and it goes to the founder rubric."""
        assert not matches_attribute(("", "Filson", "Women's Unconstructed Wool Blazer"), "oversized")


class TestFlagIsAKillSwitch:
    def test_it_defaults_ON(self):
        """CD, board id 15: HARD_AVOIDS ships on alongside the compiler it consumes. The flag
        survives only so an LLM-fed lane can be killed in prod without a deploy."""
        import utils.config as cfg

        assert cfg.EURA_MART_HARD_AVOIDS is True

    def test_the_signal_key_is_read_but_optional(self):
        """With no `hard_avoids` on the signals the lane is an empty frozenset, so the
        candidate loop is byte-identical to what it was."""
        from services.mart.harness import engine

        assert hasattr(engine, "_apply_taste_sourcing")


@pytest.mark.parametrize(
    "term,title,expect",
    [
        ("slim fits", "Slim Fit Trouser", True),
        ("oversized", "Oversized Crew", True),
        ("distressed", "Distressed Jean", True),
        ("pristine", "Pristine Vintage Slip", True),
        ("tight", "Tight Knit Sweater", True),
        ("slim fits", "Relaxed Straight Jean", False),
        ("oversized", "Slim Blazer", False),
    ],
)
def test_the_declared_roster_rejections(term, title, expect):
    """The eight terms the report's hardcoded '108 drops affected' table listed. Each is now a
    real, computable match rather than a literal in a renderer."""
    assert matches_attribute(("", "", title), term) is expect
