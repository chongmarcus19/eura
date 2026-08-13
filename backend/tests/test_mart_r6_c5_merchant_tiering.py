"""R6 C5 — the R5-validation merchant sweep, applied to the source tiers.

Board id 2 listed 120 merchant judgements, ratified by Marcus. Board id 6 ruling 3 mapped them onto
the tiers `domains.py` actually has. This pins BOTH halves of that ruling, because two of the three
things it decided are invisible in a diff:

  * the 56 APPLIED merchants land in the tier they were ruled into, and the tiers are not
    interchangeable — `low_credibility` is DROPPED under the ship config while `curated_resale` is
    demoted-and-kept, so a name in the wrong set is a silently different product decision;
  * the 47 KEEPS need no code at all (`classify_source` returns "unclassified" by default) — so the only way
    to make that ratification durable is to assert it, or a future sweep quietly absorbs one;
  * the 15 DEFERRED DTC brands must STILL classify "unclassified", so the deferral is a pinned fact rather
    than an omission nobody notices.

NOT A DATA COMMIT, despite board id 2's framing. Merchant tiering lives in Python frozensets; the
curated-data guard covers four JSONL files under services/fashion/data/ and none of them is this.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import pytest

from services.mart.harness.domains import classify_source

# ---------------------------------------------------------------------------
# The 56 applied, by ruled tier
# ---------------------------------------------------------------------------

LOW_CREDIBILITY = [
    # Group A — blank/wholesale/promotional
    "Aviva Wholesale",
    "Independent Trading Company",
    "TFashion Mart",
    "AI Fashion Mart",
    "2nd To None",
    "League Outfitters",
    "All American Clothing Co",
    "Shaka Wear",
    "The Hat Pros Inc.",  # authored normalised; the matcher strips the punctuation off the FIELD
    "East American Sports LLC",
    "Valetpress",
    "Superline",
    "Ridge and River",
    # Group C — no-name / marketplace-tier / dropship
    "Dubinik",
    "India Ethnicity",
    "Fioboc",
    "Talentless",
    "Renova Fashion",
    "Atorie",
    "Martin Valen",
    "Aldridge and Hart",
    "Babylon Leather",
    "Cove USA",
    "Monvaline",
    "JustFab",
    # Group E — western / workwear
    "Work World",
    "Workwear Warehouse",
    "Boot Country",
    "Country View Western Store",
    "Irvine Tack and Western Wear",
    "Prineville Mens Wear",
    # Group E — unverifiable unknowns
    "The Cabot Shop",
    "The Bear Mountain",
    "Coontail",
    "Archery Close",
    "Superette",
    "Less 17",
    "108Warehouse",
    "Uniforum",
    "Transports LLC",
    # Group C / E, matched source-field-only (see the title-collision tests below)
    "Red Ribbon",
    "NRS",
]

JUNK_RESALE = [
    # `Berkeley Supply` was tiered curated_resale at board id 6 and MOVED here at board id 10:
    # its inventory across the arcs is "Red Wing Seconds", and policy ruling 2 puts factory
    # seconds below resale rather than beside it.
    "Berkeley Supply",
    "Shop Lindas Stuff",
    "Snagged and Bagged",
    "Walk Into Fashion",
    "KMLuxury",
    "Rubbersoled",
    "Kon Nichiwa Mart",
    "Fantasia Moda",
]

CURATED_RESALE = ["HypeSelection"]

LOW_CREDIBILITY_BY_DOMAIN = ["bigtopshirtshop.com", "fas-bee.com", "outbacktrading.com"]
JUNK_RESALE_BY_DOMAIN = ["jomashop.com", "reussprivate.li"]


@pytest.mark.parametrize("merchant", LOW_CREDIBILITY)
def test_low_credibility_merchants_are_tiered(merchant):
    assert classify_source(merchant, "", "", "") == "low_credibility"


@pytest.mark.parametrize("merchant", JUNK_RESALE)
def test_junk_resale_merchants_are_tiered(merchant):
    assert classify_source(merchant, "", "", "") == "junk_resale"


@pytest.mark.parametrize("merchant", CURATED_RESALE)
def test_curated_resale_merchants_are_demoted_but_kept(merchant):
    assert classify_source(merchant, "", "", "") == "curated_resale"


@pytest.mark.parametrize("host", LOW_CREDIBILITY_BY_DOMAIN)
def test_domain_named_merchants_are_tiered_by_host(host):
    """Authored as DOMAINS because `_matches_name_set` normalises the field and not the name, so a
    dotted NAME entry can never match — dead on arrival while looking perfectly applied."""
    assert classify_source("", f"https://{host}/p/1", "", "") == "low_credibility"


@pytest.mark.parametrize("host", JUNK_RESALE_BY_DOMAIN)
def test_grey_market_watch_dealers_are_dropped_by_host(host):
    assert classify_source("", f"https://{host}/p/1", "", "") == "junk_resale"


def test_the_demote_list_reconciles_to_seventy_four():
    """56 APPLIED, not the 59 I first reported on the board. 59 was 74 minus the 15 deferred DTC
    brands and nothing else; it missed the three that are demoted but need no entry here —
    `stockx` and `marrkt` were already classified `curated_resale`, and `patagonia worn wear` is
    routed to the brand graph. Reconciled in full so the number cannot drift again:

        40  low_credibility by name          (A 13, C 12, E-west 6, E-unknown 9)
         2  low_credibility, source-only     (red ribbon, nrs)
         3  low_credibility by domain        (bigtopshirtshop, fas-bee, outbacktrading)
         8  junk_resale by name              (incl. berkeley supply, moved at board id 10)
         2  junk_resale by domain            (jomashop, reussprivate.li)
         1  curated_resale by name           (hypeselection)
        --
        56  applied by this commit
         2  already present                  (stockx, marrkt -> curated_resale, left as-is)
         1  routed to brand_graph            (patagonia worn wear, separate guarded branch)
        15  deferred DTC brands
        --
        74  the demote list
    """
    named = len(LOW_CREDIBILITY) + len(JUNK_RESALE) + len(CURATED_RESALE)
    by_domain = len(LOW_CREDIBILITY_BY_DOMAIN) + len(JUNK_RESALE_BY_DOMAIN)
    applied = named + by_domain
    assert (named, by_domain, applied) == (51, 5, 56)
    assert applied + 2 + 1 + len(DEFERRED_DTC) == 74


# ---------------------------------------------------------------------------
# The 47 keeps — ratified, and needing no code
# ---------------------------------------------------------------------------

KEEPS = [
    # Group D (34), unchanged
    "Beckett Simonon",
    "Taylor Stitch",
    "Faherty Brand",
    "Duer",
    "Parke",
    "Kotn",
    "Naadam",
    "Tracksmith",
    "Hamilton and Adams",
    "London Brogues",
    "Lems Shoes",
    "Main Street Forge",
    "Homestead Brand",
    "STAG Provisions",
    "Uncle Otis Clothing",
    "Dutil Denim",
    "Yards Store",
    "Percival Menswear",
    "Goodhood",
    "END. Clothing",
    "Huckberry",
    "Commonwealth Running Co.",
    "7000 Feet Running Company",
    "Alexandra Sports",
    "The Latest Drop",
    "King and Fifth Supply Co.",
    "Rugged North Supply Co.",
    "Weekends Boulder",
    "Mt Waddingtons Outdoors",
    "Kenco Outfitters",
    "Autumnheadwear",
    "Amsterdam Heritage",
    "amishmadebelts.com",
    "Mission Mercantile Leather Goods",
    # Group E promotions to keep (13)
    "Naked and Famous Denim",
    "Outerknown",
    "Unbound Merino",
    "Paka",
    "Collars and Co.",
    "American Tall",
    "Slam Jam",
    "DSMNY E-Shop",
    "Amekaji",
    "Dixxon Flannel Co.",
    "Deep South Mercantile",
    "P and Co USA",
    "Mavi Jeans",
]


@pytest.mark.parametrize("merchant", KEEPS)
def test_kept_merchants_classify_ok(merchant):
    """They already do — none was in `domains.py` before this commit. Asserted so a future sweep
    cannot quietly absorb one, which is the only durable form a "keep" ruling can take."""
    assert classify_source(merchant, "", "", "") == "unclassified"


def test_the_keep_count_is_forty_seven_not_forty_six():
    """Board id 2 totals 46; Group D is 34 and the Group E promotions are 13. The demote side
    reconciles exactly at 74 (14+14+14+15+8+9), so the discrepancy is on this side."""
    assert len(KEEPS) == 47


# ---------------------------------------------------------------------------
# The 15 deferred — a pinned fact, not an omission
# ---------------------------------------------------------------------------

DEFERRED_DTC = [
    "U.S. Polo Assn.",
    "Perry Ellis",
    "Members Only",
    "True Classic",
    "Psycho Bunny",
    "Steel City",
    "Altru Apparel",
    "Hard Jewelry",
    "Garcon Underwear",
    "Ardelio",
    "Mitchell Barocio",
    "HouseofOh",
    "Field and Stream",
    "Colorado Gearlab",
    "Apex Shoes",
]


@pytest.mark.parametrize("brand", DEFERRED_DTC)
def test_deferred_dtc_brands_are_not_in_domains(brand):
    """Ruling 3: "these are brands, not merchants. domains.py tiers sources." Deferred with the
    Uniqlo criterion-2 question to the brand graph. NOT an oversight — assert it."""
    assert classify_source(brand, "", "", "") == "unclassified"


def test_the_deferred_count_is_fifteen():
    assert len(DEFERRED_DTC) == 15


# ---------------------------------------------------------------------------
# Title collisions — the hazard on a tier that DROPS
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("merchant_token", "title"),
    [
        ("red ribbon", "Wool Overcoat with Red Ribbon Trim"),
        ("nrs", "NRS Ranch Work Shirt"),
    ],
)
def test_collision_prone_names_never_match_a_product_title(merchant_token, title):
    """SOURCE-FIELD ONLY. Both were measured firing on constructed menswear copy through the NAME
    matcher, and `low_credibility` is dropped under the ship config — so a false match would delete
    a legitimate product outright. Same hazard the `ananke` and `gap`/`cos` precedents document."""
    assert classify_source("", "", "", title) == "unclassified"  # title alone: never matched
    assert classify_source(merchant_token, "", "", "") == "low_credibility"  # source: matched


def test_patagonia_worn_wear_is_not_tiered_here():
    """Ruling 3 routes it to brand_graph seller_class=excluded — the same treatment
    resale.arcteryx.com and secondhand.levi.com got — on a separate guarded-data branch. A second
    mechanism for one class is how the two drift."""
    assert classify_source("Patagonia Worn Wear", "", "", "") == "unclassified"


def test_a_patagonia_product_is_untouched_by_that_absence():
    """And the phrase must not leak into matching Patagonia itself."""
    assert classify_source("Patagonia", "", "", "Better Sweater Fleece Jacket") == "unclassified"


# ---------------------------------------------------------------------------
# BGX Step 0 — the blank BRAND, after the merchant sweep failed to hold it
# ---------------------------------------------------------------------------


def test_pro_club_is_caught_from_a_merchant_that_is_not_on_the_list():
    """THE POINT OF A BRAND-LEVEL ENTRY. C5 tiered three of the four storefronts serving Pro Club
    on disk; the blanks kept shipping from "BROTHERS", which is not one of them. Each new merchant
    is a new row, and the brand is one row for all of them."""
    assert (
        classify_source("BROTHERS", "", "Pro Club", "Pro Club Men's Heavyweight 13oz Crew Neck Fleece Pullover")
        == "low_credibility"
    )


def test_brooks_brothers_survives_the_pro_club_entry():
    """THE NAME NOT ADDED, PINNED. "brothers" was the obvious merchant to tier and it hits
    "Brooks Brothers Men's Braided Cotton Belt" through the whole-word matcher — on a tier that
    DROPS, that deletes Brooks Brothers from every feed. If a future sweep adds it, this fails."""
    assert (
        classify_source("Brooks Brothers", "", "Brooks Brothers", "Brooks Brothers Men's Braided Cotton Belt")
        == "unclassified"
    )


def test_gildan_is_caught_by_brand_not_only_by_its_merchant():
    """On disk Gildan arrived via Aviva Wholesale, which was already tiered — so this changes
    nothing measured and everything prospective: the merchant catch does not survive a new
    storefront."""
    assert (
        classify_source("Some New Blank Shop", "", "Gildan", "18000 Gildan Heavy Blend Adult Crewneck Sweatshirt")
        == "low_credibility"
    )


def test_hanes_is_source_only_because_hanes_owns_champion():
    """A CORPORATE COLLISION, NOT A LINGUISTIC ONE. `champion` carries a routable shop GID, so the
    tier-1 fix on this branch makes it a Catalog-served brand — and a NAME-set "hanes" would drop
    any licensed title that names the parent. Source-only tiers the blank merchant and leaves the
    graph brand alone."""
    assert classify_source("Champion", "", "Champion", "Champion Powerblend Fleece Hoodie by Hanes") == "unclassified"
    assert classify_source("Hanes", "", "", "") == "low_credibility"
