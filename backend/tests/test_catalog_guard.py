"""The guard's compatibility map, tested specifically.

CD's requirement, and the reason is asymmetric risk: a missed substitution shows a slightly-off
product, but a FALSE flag silently deletes a good one and looks identical to a brand having no
stock. So the map is tested from both directions — the measured true positives must stay
flagged, and the measured false positive must stay unflagged.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.mart.retrieval.guard import (
    _COMPATIBLE,
    FLAG_HARD_WRONG,
    FLAG_SILHOUETTE,
    STAMPED,
    apply_guard,
    classify,
)
from services.mart.retrieval.taxonomy import NEED_TAXONOMY

# --- map integrity -------------------------------------------------------------------------


def test_every_compat_noun_exists_in_garment_vocab():
    """A noun that canonical_garment can never emit is dead config — it looks like coverage
    and provides none. This catches a typo before it silently narrows the map."""
    from services.mart.garment_vocab import canonical_garment

    unreachable = []
    for category, nouns in _COMPATIBLE.items():
        for noun in nouns:
            # canonical_garment should map the bare noun to itself or a known singular form.
            if not canonical_garment(noun):
                unreachable.append((category, noun))
    assert not unreachable, f"nouns no title can ever resolve to: {unreachable}"


def test_compat_and_taxonomy_maps_agree_on_category_names():
    """Both maps key on the need generator's category strings. A category in one and not the
    other means one of the two silently does nothing for that need."""
    only_taxonomy = set(NEED_TAXONOMY) - set(_COMPATIBLE)
    # accessories is deliberately absent from NEED_TAXONOMY (routes to SerpAPI pre-call), and
    # a few taxonomy-only entries are fine — but a category the GUARD knows and the taxonomy
    # does not is the interesting direction, since that need runs unfiltered.
    unfiltered = set(_COMPATIBLE) - set(NEED_TAXONOMY) - {"accessories", "dress_shoes", "loafers"}
    assert not unfiltered, f"guard knows these but no taxonomy filter is sent: {unfiltered}"
    assert isinstance(only_taxonomy, set)


# --- the four measured TRUE POSITIVES must stay flagged --------------------------------------


@pytest.mark.parametrize(
    "title,need",
    [
        ("Sneakers Mirage blanches en cuir de veau", "boots"),  # Ami Paris, chelsea boot query
        ("Wide Twill Pant - Tan", "accessories"),  # belt query
        ("Jackson Pocket Shirt In Denim", "chinos"),  # Alex Mill, chinos query
        ("Hoodie gris en coton Ami de Coeur", "trousers"),  # wool trouser query
    ],
)
def test_measured_substitutions_stay_flagged(title, need):
    verdict, _ = classify(title, need)
    assert verdict == FLAG_SILHOUETTE, f"{title!r} under {need!r} should flag"


# --- the measured FALSE POSITIVE must stay unflagged -----------------------------------------


@pytest.mark.parametrize(
    "title",
    [
        "Men's Sea Island Cotton Knit Polo Shirt in Light Navy",
        "Men's Cotton Knit Polo Shirt in Navy",
        "Men's Piqué Polo Shirt in Forest",
    ],
)
def test_knit_polo_is_knitwear_not_a_substitution(title):
    """canonical_garment reads these head-final as `shirt`. Omitting `shirt` from knitwear
    produced 10 false flags in a 10-query sample — the calibration miss this map corrects."""
    verdict, _ = classify(title, "knitwear")
    assert verdict.startswith("stamped"), f"{title!r} is knitwear, must not flag"


# --- the 24% case: no garment noun -----------------------------------------------------------


@pytest.mark.parametrize(
    "title,need",
    [
        ("370", "outerwear"),  # Schott NYC
        ("689H", "outerwear"),
        ("RS-203x ~ Relaxed Straight ~ Black Selvedge", "denim"),  # 3sixteen
        ("SK // 15oz Stealth", "denim"),  # Rogue Territory
        ("Washed Canvas 6-Panel", "caps"),  # Noah
    ],
)
def test_unparseable_titles_are_stamped_not_dropped(title, need):
    """24% of first-party items carry no parseable garment noun. Dropping them loses Schott,
    3sixteen and Rogue Territory entirely — 100% of each."""
    verdict, _ = classify(title, need)
    assert verdict == STAMPED, f"{title!r} should stamp, got {verdict}"


# --- hard-wrong beats everything --------------------------------------------------------------


@pytest.mark.parametrize("need", ["shirts", "outerwear", "accessories", "denim", None])
def test_hard_wrong_flags_under_every_category(need):
    verdict, _ = classify("Form Tube Dress | Coffee Bean", need)
    assert verdict == FLAG_HARD_WRONG


def test_hard_wrong_outranks_a_compatible_noun():
    """ "Kith Women Elle U-Neck Active Bra" — the title also carries garment nouns. Hard-wrong
    must win, or a womenswear item stamps as a men's need."""
    verdict, _ = classify("Kith Women Elle U-Neck Active Bra - Black", "knitwear")
    assert verdict == FLAG_HARD_WRONG


# --- behaviour ---------------------------------------------------------------------------------


def test_guard_disabled_is_a_pure_passthrough(monkeypatch):
    monkeypatch.setattr("utils.config.EURA_CATALOG_GUARD_ENABLED", False)
    rows = [{"title": "Sneakers Mirage blanches"}, {"title": "Form Tube Dress"}]
    kept, flagged = apply_guard(rows, "boots")
    assert len(kept) == 2 and flagged == []


def test_apply_guard_splits_and_annotates(monkeypatch):
    monkeypatch.setattr("utils.config.EURA_CATALOG_GUARD_ENABLED", True)
    rows = [
        {"title": "Mill Shirt In Linen"},
        {"title": "Sneakers Mirage blanches en cuir de veau"},
        {"title": "370"},
    ]
    kept, flagged = apply_guard(rows, "shirts")
    assert {r["title"] for r in kept} == {"Mill Shirt In Linen", "370"}
    assert [r["title"] for r in flagged] == ["Sneakers Mirage blanches en cuir de veau"]
    assert flagged[0]["guard_evidence"]


def test_no_need_category_stamps_rather_than_guessing():
    verdict, _ = classify("Anything At All", None)
    assert verdict == STAMPED


def test_unmapped_need_category_stamps_rather_than_flagging_everything():
    """An unmapped category has no basis to judge on. Defaulting to an empty compat set would
    flag every resolvable title for any category the need generator invents — deleting good
    product across a whole need, invisibly. Stamping is the safe direction."""
    verdict, evidence = classify("Merino Wool Crew Sweater", "some_new_category_the_generator_invented")
    assert verdict == STAMPED
    assert "not in compat map" in evidence
