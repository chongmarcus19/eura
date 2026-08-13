"""R4 Pass A, Problem 7 — Marcus's 38 merchant rulings (board id 33) and the config-conditional
low_credibility drop (7a).

The whole point of the ruling was that "blocked" is a POLICY question, not a worklist entry: shein
was already tiered and cleared the gate by design, because low_credibility is documented
demote-and-keep. The resolution keeps that definition intact and raises the floor on the shipping
config only. These tests hold both halves — the tier each merchant lands in, and the fact that the
drop is confined to the config that asked for it.

Offline — pure classification, no network.
"""

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import pytest

from services.mart.harness.domains import classify_source
from services.mart.harness.engine import ENGINE_CONFIGS, _apply_source_quality

# Every merchant CD listed in board id 31, with the tier Marcus ruled in id 33.
RULINGS = {
    # already tiered before this pass — asserted so a later edit cannot silently move them
    "shein": "low_credibility",
    "nordstrom rack": "off_price",
    "etsy - seller": "marketplace",
    # junk — hard drop
    "unity puremax": "junk",
    "tokyocanvas": "junk",
    "sithimy.us": "junk",
    # low_credibility — demote in base, drops under the shipping config
    "pillarsusa.com": "low_credibility",
    "ananke": "low_credibility",
    "indigo1995.com": "low_credibility",
    "shihiko": "low_credibility",
    "overnightonsat.com": "low_credibility",
    # curated resale
    "sneak in peace": "curated_resale",
    # aggregator — ruled last, at board id 37
    "editorialist": "marketplace",
    # mass — demote, not block
    "academy sports and outdoors": "mass",
    "scheels": "mass",
    "dressinn.com": "mass",
    "aldo shoes": "mass",
    "bloomingdales": "mass",
    "tractor supply company": "mass",
    "midwayusa": "mass",
    "the workwear store": "mass",
    "purpose-built home of the trades": "mass",
    "duluth trading company": "mass",
    "florsheim shoes": "mass",
    # ok — credible specialists. These are the collateral CD warned about by name: several served
    # the best pulls of the validation run (the BAPE coach jacket, the Noah crewneck).
    "menzclub": "unclassified",
    "goodhood": "unclassified",
    "atelier new york": "unclassified",
    "svd-sivasdescalzo": "unclassified",
    "hepcat store": "unclassified",
    "redcast heritage co.": "unclassified",
    "urban industry store": "unclassified",
    "backcountry.com": "unclassified",
    "bronson mfg co": "unclassified",
    "the tbco heirloom quality": "unclassified",
    "nab leather co": "unclassified",
    "crazy horse craft": "unclassified",
    "the wool company": "unclassified",
    "hadley": "unclassified",
}


@pytest.mark.parametrize(("merchant", "tier"), sorted(RULINGS.items()))
def test_merchant_lands_in_the_ruled_tier(merchant, tier):
    assert classify_source(source=merchant) == tier


def test_editorialist_is_a_marketplace():
    """The 38th merchant. id 33 said "all 38 are now ruled" and listed 37; this one was held at
    `ok` behind a failing-visibly test until the ruling landed at id 37 — an editorial / affiliate
    interstitial, so the user reaches a write-up rather than the store. Same class as lyst."""
    assert classify_source(source="editorialist") == "marketplace"
    assert classify_source(product_url="https://www.editorialist.com/x") == "marketplace"


# --- token traps: the entries that cannot be bare NAME-set tokens --------------------------------


@pytest.mark.parametrize(
    ("field_title", "expected"),
    [
        ("Aldo Rossi Architectural Wool Coat", "unclassified"),  # given name, not the chain
        ("Ananke Necessity Wool Scarf", "unclassified"),  # Greek word in product copy
        ("Hadley Waxed Cotton Field Jacket", "unclassified"),
        ("Crazy Horse Leather Belt", "unclassified"),  # a leather TYPE, not the maker
        ("The Wool Company Merino Base Layer", "unclassified"),  # 'wool' must never tier anything
        ("Workwear Chore Jacket in Duck Canvas", "unclassified"),
        ("Atelier Cropped Trouser", "unclassified"),
        ("Backcountry Ski Shell", "unclassified"),
    ],
)
def test_token_traps_do_not_fire_on_product_copy(field_title, expected):
    assert classify_source(title=field_title, brand=field_title) == expected


def test_aldo_is_recognized_on_the_source_field():
    """Source-field-only, following the GOAT / sierra / target precedent — recognized as a merchant
    without ever matching a brand or title."""
    assert classify_source(source="ALDO") == "mass"
    assert classify_source(source="Aldo Shoes - seller") == "mass"


def test_nordstrom_rack_stays_off_price_after_nordstrom_became_mass():
    """OFF_PRICE is checked before MASS in both classify_domain and classify_source, so the token
    'nordstrom' inside 'Nordstrom Rack' cannot pull the Rack up into the department-store tier."""
    assert classify_source(source="Nordstrom Rack") == "off_price"
    assert classify_source(product_url="https://www.nordstromrack.com/s/x") == "off_price"
    assert classify_source(source="Nordstrom") == "mass"


def test_known_scam_storefronts_now_report_their_tier():
    """They were always hard-dropped by _is_scam, but classify_source read 'ok' — so they ranked
    level with taylorstitch.com wherever the legitimacy filter did not run, and never appeared in a
    tier histogram."""
    assert classify_source(source="Pomuyoo") == "junk"
    assert classify_source(source="winniemodo") == "junk"


# --- 7a: the config-conditional drop -------------------------------------------------------------


class _P:
    def __init__(self, title, source):
        self.title, self.source, self.brand, self.product_url = title, source, "", ""


def test_low_credibility_drops_only_where_the_config_asks():
    products = [
        _P("Cropped Cargo Trouser", "SHEIN"),
        _P("Taylor Stitch Democratic Jean", "Taylor Stitch"),
        _P("Filson Mackinaw Cruiser", "Filson"),
    ]
    kept_default = _apply_source_quality(products)
    assert any(p.source == "SHEIN" for p in kept_default)  # ratified demote-and-keep, untouched

    kept_sourced = _apply_source_quality(products, drop_low_credibility=True)
    assert not any(p.source == "SHEIN" for p in kept_sourced)
    assert len(kept_sourced) == 2


def test_the_drop_has_no_floor_and_that_is_the_ruling():
    """Marcus's reasoning turns on the thin-pool case: "it can appear when the pool is thin, which
    is exactly when first impressions matter most". A never-empty floor here would re-admit SHEIN in
    the only situation the ruling was written about."""
    products = [_P("Cropped Cargo Trouser", "SHEIN"), _P("Bodycon Dress", "Fashion Nova")]
    assert _apply_source_quality(products, drop_low_credibility=True) == []


def test_only_the_mart_feed_configs_carry_the_flag():
    for name in ("raw_serpapi", "brand_gate", "brand_gate_filtered", "brand_gate_filtered_budget"):
        assert ENGINE_CONFIGS[name].drop_low_credibility is False
    assert ENGINE_CONFIGS["brand_gate_filtered_sourced"].drop_low_credibility is True
    assert ENGINE_CONFIGS["brand_gate_filtered_sourced_purity"].drop_low_credibility is True


def test_junk_resale_floor_still_backfills_underneath_the_new_drop():
    """The two drops have different contracts and must not be conflated: junk-resale is
    floor-backed so a slot is never emptied, low_credibility is not."""
    products = [_P("Todd Snyder Chore Coat", "eBay"), _P("Filson Cruiser", "Filson")]
    kept = _apply_source_quality(products, drop_low_credibility=True)
    assert len(kept) == 2  # the eBay listing is backfilled in under the floor


# --- board 102: `ok` -> `unclassified` ------------------------------------------------------


def test_the_fallthrough_class_says_unrecognised_rather_than_fine():
    """The rename is load-bearing, not cosmetic (board 97/98).

    `ok` was the FALLTHROUGH — "nothing recognised this merchant" — and it read as approval. Measured
    on the women's ungated counterfactual: 30 of 30 results classified `ok`, including VICI,
    ShopPromesa and Impressions Online Boutique, which is the same value Taylor Stitch gets. A
    source-quality-filtered fallback cannot be built on a signal whose default answer looks like a
    pass, which is why this had to land before the fit floor."""
    from services.mart.harness.domains import classify_domain, classify_source

    assert classify_domain("") == "unclassified"
    assert classify_domain("taylorstitch.com") == "unclassified"
    assert classify_source("Some Boutique Nobody Knows", "", "", "") == "unclassified"
    # The recognised classes are untouched — this renamed one value, not the taxonomy.
    assert classify_domain("aliexpress.com") == "junk"
    assert classify_source("Nordstrom Rack", "", "", "") == "off_price"


def test_every_class_the_classifier_can_return_has_a_source_rank():
    """THE COINCIDENCE THIS RENAME NEARLY SHIPPED ON.

    `engine._retailer_rank` holds a dict keyed by source class with `.get(cls, 0)`. `ok` ranked 0 and the
    default is 0 — so renaming the returned value while leaving the KEY stale would have kept
    working, by arithmetic accident, with a dict entry that matched nothing and read as
    authoritative. It was the eighth gating site and my own re-enumeration missed it.

    Asserted structurally so the next rename cannot half-land: every class the classifier can
    produce must appear in the rank map."""
    import inspect

    from services.mart.harness import domains, engine

    src = inspect.getsource(domains)
    returned = set(re.findall(r'return "([a-z_]+)"', src))
    ranked = set(re.findall(r'^\s+"([a-z_]+)": \d,', inspect.getsource(engine._retailer_rank), re.M))
    missing = {c for c in returned if c not in ranked and c != "unclassified"} - {"junk"}
    assert "unclassified" in ranked, "the fallthrough class must be an explicit key, not the default"
    assert not missing, f"classes the classifier returns with no rank entry: {missing}"
