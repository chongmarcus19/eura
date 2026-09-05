"""Gate 4b/4c/4d — same-role tier, accessory source floor, and the vintage channel gate.

THREE LEVELS, and the artifact says which one actually bites. Measured over all 192 arm-drops
of the 2026-09-04 run:

  within one drop, within one role   0 of 192. The rule is correct and almost never fires — a
                                     drop rarely carries two cards of the same category.
  across drops, one role             9 of 16 personas have a role whose tier moves. hana's
                                     skirts run budget to luxury; richard's watches accessible
                                     to luxury.
  against the persona's register     the one the reviewers were actually pointing at. elena's
                                     $20.61 BloomChic skirt, luca's $16.28 Boots N Bags Heaven
                                     watch, hana's $20.99 Oxidised earring.

Their examples are not within-role conflicts at all: elena's "$20.61 skirt beside a $398
blazer" is skirt vs blazer, two roles. What they share is a card far below the register the
brief states.

NO GLOBAL BAN ON HIGH-LOW DRESSING, which the plan rules out explicitly. A cheap tee with an
expensive coat is a wardrobe. All three rules are one-sided or role-scoped for that reason.
"""

from __future__ import annotations

import pytest

from services.mart.tier_floor import (
    TIERS,
    accessory_floor_ok,
    parse_price,
    persona_register_violations,
    role_tier,
    role_tier_drift,
    tier_of,
    tier_violations,
    vintage_title_only,
    vintage_unblocks,
)


class TestPrices:
    @pytest.mark.parametrize(
        "raw,want", [("$12.74", 12.74), ("$1,188.00", 1188.0), (49, 49.0), ("", None), ("free", None), (None, None)]
    )
    def test_parsing(self, raw, want):
        assert parse_price(raw) == want

    def test_a_zero_price_is_not_a_price(self):
        """A missing price and a free product are different things, and coercing one to 0.0
        makes it the cheap end of every band it lands in."""
        assert parse_price("$0.00") is None

    @pytest.mark.parametrize(
        "price,tier",
        [("$12.74", "budget"), ("$68.00", "accessible"), ("$398.00", "premium"), ("$1,188.00", "luxury")],
    )
    def test_banding(self, price, tier):
        assert tier_of(price) == tier


class TestWithinRole:
    def test_elenas_two_skirts_are_two_bands_apart(self):
        v = tier_violations(
            [
                {"category": "skirts", "price": "$20.61", "title": "BloomChic Skirt"},
                {"category": "skirts", "price": "$398.00", "title": "Buck Mason Skirt"},
            ]
        )
        assert len(v) == 1 and v[0]["tier"] == "budget" and v[0]["role_tier"] == "premium"

    def test_adjacent_bands_are_allowed(self):
        """accessible beside premium in one role is a normal wardrobe, not a defect."""
        assert not tier_violations(
            [
                {"category": "tees", "price": "$68.00", "title": "A"},
                {"category": "tees", "price": "$200.00", "title": "B"},
            ]
        )

    def test_one_card_defines_no_band(self):
        assert not tier_violations([{"category": "tees", "price": "$1000.00", "title": "A"}])

    def test_the_median_defines_the_band_so_one_outlier_cannot(self):
        prices = ["$60.00", "$68.00", "$70.00", "$1200.00"]
        assert role_tier(prices) == "accessible"

    def test_an_unparsable_price_is_never_a_violation(self):
        """Otherwise every card without a price gets dropped for not having one."""
        assert not tier_violations(
            [
                {"category": "tees", "price": "", "title": "A"},
                {"category": "tees", "price": "$68.00", "title": "B"},
            ]
        )


class TestAcrossDrops:
    def test_omars_tee_slot_swinging_is_caught(self):
        """Each drop is internally consistent and the slot still swings — `tier_violations`
        cannot see this, which is why it is a separate function rather than a mode."""
        drops = [
            [{"category": "tees", "price": "$12.00"}],
            [{"category": "tees", "price": "$68.00"}],
            [{"category": "tees", "price": "$500.00"}],
        ]
        d = role_tier_drift(drops)
        assert d and d[0]["low"] == "budget" and d[0]["high"] == "luxury"

    def test_a_stable_slot_is_not_flagged(self):
        drops = [[{"category": "tees", "price": "$62.00"}], [{"category": "tees", "price": "$68.00"}]]
        assert not role_tier_drift(drops)

    def test_a_role_seen_once_cannot_drift(self):
        assert not role_tier_drift([[{"category": "tees", "price": "$12.00"}]])


class TestAgainstTheDeclaredRegister:
    def test_elenas_bloomchic_skirt_is_below_her_brief(self):
        v = persona_register_violations([{"category": "skirts", "price": "$20.61", "title": "BloomChic"}], "premium")
        assert len(v) == 1 and v[0]["reason"] == "below_declared_register"

    def test_lucas_boots_n_bags_heaven_watch_is_below_his_brief(self):
        v = persona_register_violations(
            [{"category": "watches", "price": "$16.28", "title": "Retro Vinyl Records Quartz"}], "premium"
        )
        assert len(v) == 1

    def test_serving_ABOVE_the_register_is_not_a_violation(self):
        """One-sided on purpose. Flagging this would make it the high-low ban the plan rules
        out."""
        assert not persona_register_violations([{"category": "bags", "price": "$4000.00", "title": "X"}], "accessible")

    def test_one_band_below_is_tolerated(self):
        assert not persona_register_violations([{"category": "tees", "price": "$68.00", "title": "X"}], "premium")

    def test_an_undeclared_register_flags_nothing(self):
        assert not persona_register_violations([{"category": "tees", "price": "$5.00", "title": "X"}], "")


class TestAccessoryFloor:
    def test_an_unvouched_watch_is_refused(self):
        """Boots N Bags Heaven watches and Dutyman duty belts, against a heritage brief."""
        ok, why = accessory_floor_ok({"category": "watches", "source_tier": "unclassified"}, in_graph=False)
        assert not ok and why == "accessory_floor:unvouched"

    def test_a_graph_vouched_accessory_passes_regardless_of_tier(self):
        """The graph vouch is the POSITIVE signal, because the tier system has none —
        `unclassified` was 98.4% of the run and is mostly legitimate DTC."""
        ok, _ = accessory_floor_ok({"category": "watches", "source_tier": "unclassified"}, in_graph=True)
        assert ok

    def test_a_weak_tier_is_refused_by_name(self):
        ok, why = accessory_floor_ok({"category": "belts", "source_tier": "marketplace"}, in_graph=False)
        assert not ok and "marketplace" in why

    def test_GARMENTS_are_not_subject_to_this_floor(self):
        """The asymmetry is the point: a garment from an unknown storefront is usually still a
        garment. Accessories run at 0.60 graph coverage against garments' 0.90."""
        ok, _ = accessory_floor_ok({"category": "trousers", "source_tier": "unclassified"}, in_graph=False)
        assert ok


class TestTheVintageRulingIsOneValue:
    """Gate 4d is a founder decision. CC builds the mechanism and does not pick."""

    def test_option_C_none_unblocks_nothing(self):
        assert vintage_unblocks("none") == frozenset()

    def test_option_A_curated_unblocks_authenticated_resale_only(self):
        assert vintage_unblocks("curated") == frozenset({"curated_resale"})

    def test_option_B_all_unblocks_junk_resale_too(self):
        assert vintage_unblocks("all") == frozenset({"curated_resale", "junk_resale"})

    def test_a_typo_falls_to_none_and_does_not_silently_open_a_floor(self):
        assert vintage_unblocks("curatd") == frozenset()

    def test_the_default_is_the_zero_build_cost_option(self):
        import utils.config as cfg

        assert cfg.EURA_MART_VINTAGE_UNBLOCK == "none"


class TestVintageIsNotAMarketingWord:
    """Independent of the ruling, and it applies whichever way that lands."""

    def test_a_new_good_calling_itself_vintage_does_not_satisfy_a_vintage_intent(self):
        assert vintage_title_only({"title": "VINTAGE *PRISTINE* 1960's Slip", "source_tier": "unclassified"})

    def test_a_real_resale_listing_is_not_flagged(self):
        assert not vintage_title_only({"title": "Vintage 90s Carhartt Carpenter Pants", "source_tier": "junk_resale"})

    def test_a_title_without_the_word_is_not_flagged(self):
        assert not vintage_title_only({"title": "Straight Painter Pant", "source_tier": "unclassified"})


def test_tiers_are_ordered_cheapest_first():
    assert TIERS == ("budget", "accessible", "premium", "luxury")
