"""R4 Pass A, Problem 8 — the shared audience age gate.

The gate exists because a Timberland Pre-School Field Boot served into an adult men's feed
(CD board #31, Dev wk4). Everything here is a guard against the two ways that fix goes wrong:
missing the leak it was written for, or taking a real adult label with it.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import pytest

from services.mart.audience import drop_age_items, is_age_class


class _P:
    def __init__(self, title: str) -> None:
        self.title = title


# The leaks the round actually observed, plus the size-band vocabulary the original word-only
# rule could not see.
@pytest.mark.parametrize(
    "title",
    [
        "timberland pre-school field boot - black",  # the observed leak, as the sim logs spell it
        "Timberland Pre-School Field Boot",
        "Preschool Nike Dunk Low",
        "Pre School Air Force 1",
        "Grade School Jordan 1 Mid",
        "Grade-School Nike Blazer",
        "Nike Big Kid Air Force 1",
        "New Balance Little Kid 574",
        "Boys Puffer Jacket",  # the original word arm, still live
        "Girls' Rain Coat",
        "Kids' Fleece Hoodie",
        "Youth Medium Hoodie",
        "Toddler Chelsea Boot",
        "Children's Wool Mittens",
    ],
)
def test_age_class_is_caught(title):
    assert is_age_class(title)


# Every one of these is a real adult product or brand. A false positive here removes something a
# stylist would legitimately surface, which is strictly worse than missing a kids' boot.
@pytest.mark.parametrize(
    "title",
    [
        "PS Paul Smith Wool Trousers",  # why the standalone TD/PS/GS size-code arm was cut
        "Paul Smith PS Crewneck",
        "Boy Smells Candle",  # singular traps the original rule documented
        "Girlfriend Collective Legging",
        "Kid Leather Dress Gloves",
        "Juniper Ridge Big Sur Shirt",  # "big" adjacent to a noun, not "big kid"
        "Filson Mackinaw Cruiser",
        "Taylor Stitch The Democratic Jean",
        "Timberland Men's Britton Road Mid Lace-Up Waterproof Chukka Boots",
    ],
)
def test_adult_product_survives(title):
    assert not is_age_class(title)


def test_known_coverage_gap_is_deliberate():
    """The TD boot is NOT caught. Cutting the size-code arm to save PS Paul Smith cost this one.
    Asserted so the gap stays a decision rather than becoming a surprise."""
    assert not is_age_class('Timberland TD 6" Premium Waterproof Boot - Black')


def test_floor_keeps_the_set_when_the_drop_would_starve_it():
    """A thin drop signals the match is noise, not a reason to empty the feed."""
    products = [_P("Boys Puffer Jacket"), _P("Kids' Fleece Hoodie"), _P("Filson Mackinaw Cruiser")]
    assert drop_age_items(products, floor=2) == products  # 1 survivor < floor -> original set


def test_drop_applies_when_enough_survive():
    products = [_P("Boys Puffer Jacket"), _P("Filson Mackinaw Cruiser"), _P("Taylor Stitch Jean")]
    kept = drop_age_items(products, floor=2)
    assert [p.title for p in kept] == ["Filson Mackinaw Cruiser", "Taylor Stitch Jean"]


def test_clean_set_is_returned_untouched():
    products = [_P("Filson Mackinaw Cruiser"), _P("Taylor Stitch Jean")]
    assert drop_age_items(products) is products


def test_title_of_accessor_supports_dict_shaped_products():
    """The feed path carries dicts in places; the gate must not assume attribute access."""
    products = [{"title": "Boys Puffer Jacket"}, {"title": "Filson Cruiser"}, {"title": "Stan Ray Fatigue"}]
    kept = drop_age_items(products, floor=2, title_of=lambda p: p.get("title", ""))
    assert [p["title"] for p in kept] == ["Filson Cruiser", "Stan Ray Fatigue"]
