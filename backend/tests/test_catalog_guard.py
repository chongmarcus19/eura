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
    STAMPED_CONFIRMED,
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
    # `"men"` is explicit since board 118 — it always WAS the question this asks ("must never be
    # stamped as a MEN'S need"), and men was simply the only lane when it was written.
    verdict, _ = classify("Form Tube Dress | Coffee Bean", need, "men")
    assert verdict == FLAG_HARD_WRONG


def test_hard_wrong_outranks_a_compatible_noun():
    """ "Kith Women Elle U-Neck Active Bra" — the title also carries garment nouns. Hard-wrong
    must win, or a womenswear item stamps as a men's need."""
    verdict, _ = classify("Kith Women Elle U-Neck Active Bra - Black", "knitwear", "men")
    assert verdict == FLAG_HARD_WRONG


# --- the guard is gender-scoped (board 116/118) -------------------------------------------------


@pytest.mark.parametrize(
    ("title", "need"),
    [
        ("Calvin Klein Classic Fit Non-Iron White Dress Shirt", "shirts"),
        ("Allen Edmonds Park Avenue Dress Shoe", "dress_shoes"),
        ("Leather Dress Belt", "belts"),
        ("Tissot Classic Dress Watch", "accessories"),
        ("Bonobos Dress Pant", "trousers"),
    ],
)
def test_the_guard_no_longer_deletes_mens_formalwear(title, need):
    """The men's-lane half of this fix, and the one nobody was looking for.

    `dress` was matched as raw title text, and in menswear it is overwhelmingly a MODIFIER —
    measured 59 times against 8 head-noun uses across the 274 eval reports on disk. So the guard
    was dropping the most common formal menswear there is, in the false-flag direction this
    module's docstring names as the dangerous one: invisible, and indistinguishable from a brand
    having no stock. Judging the RESOLVED head noun reads all five correctly.
    """
    verdict, _ = classify(title, need, "men")
    assert verdict != FLAG_HARD_WRONG, f"{title!r} is menswear and must not be hard-dropped"


@pytest.mark.parametrize(
    "title",
    [
        "Stine Goya Floral Midi Dress",
        "Stine Goya Echoes In Flowers Elastic Tank Crewneck Dress",
        "Rouje Gabin Dress",
        "Zaraya Sequin Mini Skirt",
        "Silk Blouse",
    ],
)
def test_womens_silhouettes_reach_a_womens_need(title):
    """Trace 2's root cause. One gender-blind list meant `apply_guard(rows, 'dresses')` kept 1 of
    11 real dress titles — and the one it kept was a men's shirt. Every women's need fell through
    Catalog to SerpAPI, which is the one retrieval path the guard does not sit on.
    """
    verdict, _ = classify(title, "dresses", "women")
    assert verdict != FLAG_HARD_WRONG


def test_the_mens_protection_survives():
    """The invariance pin. The point of scoping the guard was never to remove it — a dress must
    still never be stamped as a men's need."""
    assert classify("Stine Goya Floral Midi Dress", "shirts", "men")[0] == FLAG_HARD_WRONG
    assert classify("Zaraya Sequin Mini Skirt", "trousers", "men")[0] == FLAG_HARD_WRONG
    assert classify("Kith Women Elle U-Neck Active Bra", "knitwear", "men")[0] == FLAG_HARD_WRONG


def test_the_womens_lane_gets_its_own_guard():
    # Small on purpose — see `_WRONG_FOR_WOMEN`. Menswear has almost no silhouette womenswear
    # lacks, so a symmetric list would be invented rather than evidenced.
    assert classify("Calvin Klein Boxer Brief 3-Pack", "trousers", "women")[0] == FLAG_HARD_WRONG
    # ...and a garment both genders wear is not menswear.
    assert classify("Wool Flannel Trousers", "trousers", "women")[0] != FLAG_HARD_WRONG


@pytest.mark.parametrize("title", ["Oversized Disc Layered Chandelier Earrings", "Miansai Cuban Chain Necklace"])
@pytest.mark.parametrize("gender", ["men", "women"])
def test_unisex_pieces_are_hard_dropped_for_neither_gender(title, gender):
    """Marcus's ruling, board 116. Corpus evidence for it: "Todd Snyder Men's Miansai Cuban Chain
    Necklace" is a real product that reached a real feed, and the old list dropped it."""
    assert classify(title, "jewelry", gender)[0] != FLAG_HARD_WRONG


@pytest.mark.parametrize(
    ("title", "need"),
    [
        ("Stine Goya Floral Midi Dress", "dresses"),
        ("STAUD Rio Coverup Dress", "dresses"),
        ("FARM Rio Women's Banana Foliage Puffed Sleeve Midi Dress", "dresses"),
        ("Zaraya Sequin Mini Skirt", "skirts"),
        ("Edikted Women's Sabina Low-Rise Sequin Mini Skirt", "skirts"),
    ],
)
def test_a_womens_need_can_now_confirm_its_own_silhouette(title, need):
    """Board 118 G3. An unmapped need category stamps rather than flags ("no basis to flag"), so a
    `dresses` need previously had no basis on which to reject anything — the guard was blind in the
    one direction it exists for. These are real titles off the women's reports on disk.
    """
    verdict, _ = classify(title, need, "women")
    assert verdict == STAMPED_CONFIRMED


def test_a_womens_need_still_rejects_the_wrong_silhouette():
    # The other half: having a basis means using it. A boot is not a dress.
    verdict, _ = classify("Thursday Captain Boot", "dresses", "women")
    assert verdict == FLAG_SILHOUETTE


def test_unspecified_gender_hard_drops_nothing():
    """Marcus's third case. The two lists are disjoint, so the "intersection only" alternative he
    named is the empty set — same outcome, stated once."""
    assert classify("Stine Goya Floral Midi Dress", "dresses", "")[0] != FLAG_HARD_WRONG
    assert classify("Calvin Klein Boxer Brief 3-Pack", "trousers", "")[0] != FLAG_HARD_WRONG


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


# ---------------------------------------------------------------------------
# A NON-GARMENT IS NOT AN UNRESOLVABLE ONE (2026-08-26, found in self-review).
#
# `_resolve_category` returns None for two different facts, and `classify` read them as one:
# a title that will not RESOLVE (Schott's "370", 3sixteen's "RS-203x") and a title whose head
# noun is on the deliberate non-garment denylist (gift card, sock, pin, mug). The first
# correctly stamps — no garment noun to disagree with, so the need's category stands. The
# second stamped too, which put a gift card into ANY need category.
#
# THIS IS A SIDE EFFECT OF THIS ROUND'S OWN SYNC-SIDE FIX, not a hole someone else left.
# Measured on "Rowing Blazers Gift Card" across six need categories:
#
#     before D12   flag_silhouette x5, stamped_confirmed x1
#     after D12    stamped x6
#
# The card used to resolve to `blazer` — via the brand name, which is the D12 defect — and
# disagreeing with the need is what dropped it. Fixing the resolution removed the accident
# that was protecting this path. The whole denylist family was stamping through for the same
# reason, so this closes the class.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "title",
    [
        "Rowing Blazers Gift Card",
        "Gift Card",
        "Filson Gift Certificate",
        "Merino Hiking Sock",
        "Enamel Pin ~ Type 3s Jacket",
    ],
)
def test_a_non_garment_is_dropped_rather_than_stamped(title):
    verdict, evidence = classify(title, "boots")
    assert verdict == FLAG_HARD_WRONG, f"{title} -> {verdict} ({evidence})"


@pytest.mark.parametrize("title", ["370", "RS-203x"])
def test_a_title_that_merely_will_not_resolve_still_stamps(title):
    """The 24% case, and the whole reason stamping exists. A model number is not a claim that
    the product is the wrong thing — it is no claim at all."""
    verdict, _ = classify(title, "boots")
    assert verdict == STAMPED


def test_real_garments_are_unaffected_in_both_directions():
    assert classify("Service Boot", "boots")[0] == STAMPED_CONFIRMED
    assert classify("Croquet Blazer", "boots")[0] == FLAG_SILHOUETTE
