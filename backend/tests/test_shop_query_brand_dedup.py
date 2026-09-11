"""Offline tests for conversational-shop Problems 2+3 (board #17).

Part A — query construction: `_clean_shop_query` reduces a chatty utterance to a clean
garment phrase, never returns empty / bare-gender garbage.
Part B — brand extraction + dedup: `_resolve_brand` replaces retailer-as-brand with the
real brand; `_dedup` collapses the same product across retailers while keeping distinct
colorways and models. No network, no engine, no LLM.
"""

import pytest

import sys
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from controller.handlers.chat_handlers import _clean_shop_query
from services.mart import recommend as rc

# --- Part A: query construction ------------------------------------------------------


def test_strips_trailing_conversational_filler():
    q = _clean_shop_query(
        "find me a heavyweight overshirt, something I can wear as a light layer over a tee. Shop for one"
    )
    assert q == "heavyweight overshirt"


def test_keeps_garment_phrase_and_strips_budget():
    assert _clean_shop_query("find me a navy field jacket under $300") == "navy field jacket"


def test_keeps_stacked_modifiers_within_cap():
    # 6 content words after the lead-in strip — under the cap, nothing clipped.
    q = _clean_shop_query("recommend a dark olive heavyweight cotton twill chore jacket")
    assert q == "dark olive heavyweight cotton twill chore jacket"


def test_noun_less_request_asks_rather_than_searching_a_bare_gender():
    # A vague request must never become a bare q="mens" search. Since W7 (Round 2) "" is the
    # handler's empty-query deflect — she asks what he is after — so a request made only of
    # generic words ("something nice") returns "" on purpose.
    q = _clean_shop_query("find me something nice")
    assert q == ""
    assert q != "mens"
    # A NAME is not generic: an unknown brand still searches (SKIMS is not in the graph).
    assert _clean_shop_query("what's skims got") == "skims"


def test_strips_shop_for_a_lead_in():
    # board #19: "shop for a" was surviving -> q="mens Shop for a heavyweight overshirt".
    assert _clean_shop_query("Shop for a heavyweight overshirt") == "heavyweight overshirt"
    assert _clean_shop_query("buy me a navy field jacket") == "navy field jacket"


# --- Part B: brand extraction --------------------------------------------------------


@dataclass
class FakeProduct:
    title: str
    brand: str = ""
    source: str = ""
    domain: str = ""
    price_amount: float | None = field(default=None)


def test_resolve_brand_from_graph():
    # Uniqlo is in the brand graph -> canonical full_name, not the retailer.
    p = FakeProduct(title="Uniqlo Men's Supima Cotton Crew Neck T-Shirt", source="Walmart")
    assert rc._resolve_brand(p) == "Uniqlo"


def test_resolve_brand_accepts_a_feed_dict():
    # The feed passes product DICTS (not Product objects). _resolve_brand must read title/source
    # off a dict too — a bare getattr would return the default and silently blank the brand.
    # Same resolution as the object paths above.
    assert rc._resolve_brand({"title": "Uniqlo Men's Supima Cotton Crew Neck T-Shirt", "source": "Walmart"}) == "Uniqlo"
    # known-retailer title recovery works on a dict
    assert rc._resolve_brand({"title": "YETI Camino 20 Carryall", "source": "DICKS Sporting Goods"}) == "YETI"
    # graph miss + a NON-recovery source -> source preserved (no worse than today). (Huckberry
    # moved INTO the retailer recovery set in R2 Pass D2, so a Huckberry source now attempts a
    # title-brand guess instead of being kept as the brand — see the test_d2_*_huckberry_* cases.)
    assert (
        rc._resolve_brand({"title": "Some Unknown Maker Waxed Trucker Jacket", "source": "Roamers Supply"})
        == "Roamers Supply"
    )


def test_resolve_brand_falls_back_to_source_on_graph_miss():
    # Non-graph brand + a source that is neither a known retailer nor a bare domain -> keep the
    # source (board #19 dropped the garbage-prone title-prefix guess).
    #
    # The source used to be "Grailed", chosen because it was deliberately absent from
    # KNOWN_RETAILERS. CD #240's two-tier resale work added it to CURATED_RESALE_NAMES, so it IS
    # a known retailer now and the recovery path fires — which is correct for a real Grailed
    # listing and meaningless against this synthetic title. The CONTRACT here is unchanged and
    # still worth pinning; only the fixture needed a source that is genuinely unrecognised.
    p = FakeProduct(title="Some Unknown Maker Waxed Trucker Jacket", source="Kestrel Trading Post")
    assert rc._resolve_brand(p) == "Kestrel Trading Post"


def test_resolve_brand_falls_back_to_source_when_no_title():
    p = FakeProduct(title="", source="Journeys")
    assert rc._resolve_brand(p) == "Journeys"


# --- Part B: known-retailer brand recovery (R3 P4) -----------------------------------
# A retailer display-name ("Nordstrom", "REI", "Kohls") is not domain-shaped, so P8 FIX 3's
# domain gate never fired and the retailer landed as the brand. These titles' brands are all
# OFF the brand graph, so they exercise `_brand_from_retailer_title`, not the graph path.


def test_resolve_brand_two_word_brand_from_gender_marked_title():
    # Gender marker -> clean pre-marker span, 2-word cap keeps the full brand.
    p = FakeProduct(title="Topo Designs Mens Dirt Utility Jacket", source="Nordstrom")
    assert rc._resolve_brand(p) == "Topo Designs"


def test_resolve_brand_single_token_no_garment_noun():
    # "Carryall" is not a garment noun; the retailer path drops that gate -> single leading token.
    p = FakeProduct(title="YETI Camino 20 Carryall", source="DICKS Sporting Goods")
    assert rc._resolve_brand(p) == "YETI"


def test_resolve_brand_single_word_brand_not_over_extracted():
    # No gender marker -> single token, so "KUHL" not "KUHL Renegade" (the old 2-word-cap bug).
    p = FakeProduct(title="KUHL Renegade Recon Pants", source="REI")
    assert rc._resolve_brand(p) == "KUHL"


def test_resolve_brand_single_token_no_garment_noun_khaki():
    p = FakeProduct(title="Haggar Wrinkle Free Khaki", source="Kohls")
    assert rc._resolve_brand(p) == "Haggar"


def test_resolve_brand_single_token_accessory():
    p = FakeProduct(title="Longchamp Le Pliage Tote", source="Nordstrom")
    assert rc._resolve_brand(p) == "Longchamp"


def test_resolve_brand_matches_walmart_substore_suffix():
    # "Walmart - Affordable Family Clothing" -> prefix-before-" - " matches "walmart".
    p = FakeProduct(title="Wrangler ATG Utility Pant", source="Walmart - Affordable Family Clothing")
    assert rc._resolve_brand(p) == "Wrangler"


def test_resolve_brand_gender_led_generic_title_falls_back_to_retailer():
    # Mass-retailer white-label titles lead with the gender marker and have NO brand before it.
    # Extracting the leading descriptor would surface "Men" / "Womens Quilted" as the brand
    # (worse than the retailer). Board criterion C: keep the source, no worse than today.
    assert rc._resolve_brand(FakeProduct(title="Men's Slim Fit Dress Shirt", source="Target")) == "Target"
    assert rc._resolve_brand(FakeProduct(title="Mens Cargo Pants", source="Kohls")) == "Kohls"
    assert rc._resolve_brand(FakeProduct(title="Womens Quilted Puffer Jacket", source="Walmart")) == "Walmart"


# --- R4 P4-A: newly-added known retailers recover the brand from the title -------------
# Step 16 branded Frye as "Dillards" and Kenneth Cole as "Mens Wearhouse" because neither
# retailer was in KNOWN_RETAILERS. Now they are, so the brand is recovered from the title.


def test_new_known_retailers_recognized():
    for src in ("Dillards", "Mens Wearhouse", "Men's Wearhouse", "Belk", "Costco", "Overstock", "Jos A Bank"):
        assert rc._is_known_retailer(src), src


def test_resolve_brand_from_new_known_retailer_source():
    # Off-graph brand + newly-known retailer source -> brand recovered from the title, not the source.
    p = FakeProduct(title="Kenneth Cole Mens Slim Fit Suit", source="Mens Wearhouse")
    assert rc._resolve_brand(p) == "Kenneth Cole"


# --- R4 P4-B: single-word brand before the gender marker (Braveman regression) --------
# Board Step 16 saw "Braveman ... from Kohls" surface brand="Kohls". Investigation (R4 Pass 2)
# found this was already fixed by R3 P4 (commit 0d8895f): the gender-marked path takes tokens[:2]
# which degrades gracefully to a single token, so a 1-word pre-marker brand extracts correctly.
# These pin that behavior so it can't silently regress. Brands are OFF the graph (retailer path).


def test_resolve_brand_single_word_before_gender_marker_braveman():
    p = FakeProduct(title="Braveman Mens Knee Length Wool Blend Overcoat", source="Kohls")
    assert rc._resolve_brand(p) == "Braveman"


def test_resolve_brand_single_word_before_gender_marker_variants():
    # Analogous single-word-before-marker cases the board worried about.
    assert rc._resolve_brand(FakeProduct(title="Nautica Mens Classic Fit Polo", source="Macys")) == "Nautica"
    assert rc._resolve_brand(FakeProduct(title="Dockers Mens Straight Fit Pants", source="Kohls")) == "Dockers"


def test_resolve_brand_two_word_before_gender_marker_unchanged():
    # The 2-word extraction must still work (no regression from the 1-word case).
    p = FakeProduct(title="Tommy Hilfiger Mens Slim Fit Chino", source="Macys")
    assert rc._resolve_brand(p) == "Tommy Hilfiger"


def test_resolve_brand_non_listed_retailer_still_falls_back_to_source():
    # A retailer NOT on the recovery list -> retailer path never fires, source is preserved
    # (guards the pre-existing graph-miss fallback contract). Was "Grailed" until CD #240 made it
    # a known curated-resale retailer; the fixture now uses a source that is actually off-list.
    p = FakeProduct(title="Some Unknown Maker Waxed Trucker Jacket", source="Kestrel Trading Post")
    assert rc._resolve_brand(p) == "Kestrel Trading Post"


# --- R2 Pass D2 (board #14): the six multi-brand retailers now recover the real brand ---------
# Previously Huckberry/SSENSE/Mr Porter/END/Nordstrom/Farfetch counted as the BRAND for
# max_per_brand (a Taylor Stitch listing via Huckberry surfaced brand="Huckberry"), letting one
# brand exceed its cap via two retailers. They are now known multi-brand retailers, so the brand
# is taken from the graph (title match) or recovered from the title, never the retailer name.


def test_d2_new_multi_brand_retailers_recognized():
    for src in ("Huckberry", "SSENSE", "Mr Porter", "END.", "Farfetch", "Nordstrom"):
        assert rc._is_known_retailer(src), src


def test_d2_taylor_stitch_via_huckberry_resolves_to_brand():
    # The reported bug: graph match on the title wins regardless of the retailer.
    p = FakeProduct(title="Taylor Stitch The Long Haul Jacket", source="Huckberry")
    assert rc._resolve_brand(p) == "Taylor Stitch"


def test_d2_taylor_stitch_via_own_site_converges_on_same_brand():
    # Same brand via its own domain resolves identically -> the two listings now share one
    # max_per_brand counter instead of counting as "Huckberry" + "Taylor Stitch" separately.
    p = FakeProduct(title="Taylor Stitch The Long Haul Jacket", source="taylorstitch.com")
    assert rc._resolve_brand(p) == "Taylor Stitch"


def test_d2_nike_on_own_site_no_regression():
    # Q4 non-regression: retailer-IS-brand. Nike is in the graph, so title detection returns
    # "Nike" and it agrees with the source — unchanged.
    p = FakeProduct(title="Nike Sportswear Tech Fleece Jacket", source="Nike")
    assert rc._resolve_brand(p) == "Nike"


def test_d2_carhartt_off_graph_keeps_real_brand_source():
    # The Carhartt trap: the graph has only carhartt_wip, so bare "Carhartt" misses the graph.
    # With a clean brand source (not a multi-brand retailer, not a domain) the source IS the
    # brand and is preserved — brand_graph.jsonl is left untouched.
    p = FakeProduct(title="Carhartt Detroit Jacket", source="Carhartt")
    assert rc._resolve_brand(p) == "Carhartt"


def test_d2_huckberry_house_label_keeps_retailer():
    # A retailer's own house label (title leads with the retailer name) correctly resolves back
    # to the retailer — membership in KNOWN_RETAILERS doesn't wrongly suppress it.
    p = FakeProduct(title="Huckberry Waffle Knit Henley", source="Huckberry")
    assert rc._resolve_brand(p) == "Huckberry"


def test_d2_off_graph_brand_via_huckberry_recovered_from_title():
    # An off-graph brand sold via Huckberry is recovered from the title (retailer path), not
    # surfaced as "Huckberry" — the concrete win for the newly-added retailers.
    p = FakeProduct(title="Topo Designs Mens Dirt Utility Jacket", source="Huckberry")
    assert rc._resolve_brand(p) == "Topo Designs"


def test_p8_bare_domain_path_keeps_garment_gate():
    # Regression pin for "P8 FIX 3 bare-domain path unchanged": a bare domain (NOT a known
    # retailer display-name) still routes through the conservative _brand_from_title, whose
    # garment-noun gate rejects an accessory title -> falls back to the domain. The retailer
    # path is the ONLY one that drops that gate — so the same title under a known-retailer
    # source resolves to the brand. The pair proves the two paths stayed distinct.
    # "somestore.com", not "nordstrom.com": R4 Pass A (7b) tiered Nordstrom as `mass`, and
    # `_RETAILER_TIERS` DERIVES the known-retailer set from classify_source by design, so
    # nordstrom.com is now a known retailer and correctly takes the retailer path. That is the
    # intended knock-on — a Longchamp bag sold via Nordstrom should resolve to Longchamp, which is
    # the retailer-as-brand defect this module exists to fix. The bare-domain path still needs an
    # unaffiliated domain to be pinned against.
    assert rc._resolve_brand(FakeProduct(title="Longchamp Le Pliage", source="somestore.com")) == "somestore.com"
    assert rc._resolve_brand(FakeProduct(title="Longchamp Le Pliage", source="Nordstrom")) == "Longchamp"


def test_resolve_brand_dotted_retailer_uses_retailer_extractor():
    # "amazon.com" / "6pm.com" are on the board list AND domain-shaped. The retailer check runs
    # FIRST, so they use the (gate-free) retailer extractor and recover a real brand from a
    # no-garment title, instead of the conservative domain path returning the domain.
    assert rc._resolve_brand(FakeProduct(title="Anker Powerline Cable", source="amazon.com")) == "Anker"
    assert rc._resolve_brand(FakeProduct(title="Skechers Go Walk Shoe", source="6pm.com")) == "Skechers"


def test_is_known_retailer_is_not_substring_matched():
    # "Reiss" (a real brand as source) must not match the "rei" retailer entry.
    assert not rc._is_known_retailer("Reiss")
    assert rc._is_known_retailer("REI")
    assert rc._is_known_retailer("Walmart - Digital Aboard")
    # empty / whitespace-only source -> not a retailer (diff-introduced early return).
    assert not rc._is_known_retailer("")
    assert not rc._is_known_retailer("   ")


# --- Part B: dedup -------------------------------------------------------------------


def _p(title, source, price, domain=""):
    return FakeProduct(title=title, source=source, domain=domain, price_amount=price)


# NOTE: dedup groups by resolved brand. After board #19 (drop the title-prefix guess),
# a non-graph brand resolves to its RETAILER, so the same product from two retailers gets
# two keys and does NOT collapse. Cross-retailer dedup therefore works for IN-GRAPH brands
# (e.g. Uniqlo) — which is what these tests use.


def test_dedup_collapses_same_category_across_retailers():
    # Same (in-graph) brand + no color + same garment noun -> one group, tolerant of
    # title-format differences. The major retailer (Nordstrom) wins over Walmart.
    prods = [
        _p("Uniqlo Men's Leather Boots", "Walmart", 90),
        _p("Uniqlo Leather Boot", "Nordstrom", 85),
    ]
    for p in prods:
        p.brand = rc._resolve_brand(p)
    out = rc._dedup(prods)
    assert len(out) == 1
    assert out[0].source == "Nordstrom"


def test_dedup_color_distinguishes_models():
    # A colored variant has a different key, so it is NOT collapsed into the other color.
    prods = [
        _p("Uniqlo Brown Leather Boots", "Nordstrom", 90),
        _p("Uniqlo Black Leather Boots", "Zappos", 85),
    ]
    for p in prods:
        p.brand = rc._resolve_brand(p)
    out = rc._dedup(prods)
    assert len(out) == 2


def test_dedup_lowest_price_when_no_major_retailer():
    prods = [
        _p("Uniqlo Wool Overcoat", "SomeShop", 400),
        _p("Uniqlo Wool Overcoat", "OtherShop", 350),
    ]
    for p in prods:
        p.brand = rc._resolve_brand(p)
    out = rc._dedup(prods)
    assert len(out) == 1
    assert out[0].price_amount == 350


# --- Part C: category inference + coverage guard (board #25 Fix C) --------------------


def test_infer_category_head_noun():
    # first_garment_noun returns the HEAD noun, so compound garments resolve correctly.
    assert rc.infer_spec_category("navy field jacket") == "outerwear"
    assert rc.infer_spec_category("chore coat") == "outerwear"
    assert rc.infer_spec_category("chelsea boots") == "boots"
    assert rc.infer_spec_category("merino sweater") == "knitwear"
    assert rc.infer_spec_category("white sneakers") == "sneakers"


def test_chinos_infers_its_category_through_the_singular():
    """Board id 5 P4 — the silent Catalog bypass. `chino` joined GARMENT_NOUNS in board R4 P1,
    which made `_norm` fold chinos -> chino; the category map only had the plural, so every
    "find me some chinos" inferred '', sent no taxonomy filter, skipped Catalog tier 2 and went
    to the open web. Measured before the fix: `reason=no_catalog_brand need=None` at 2518ms,
    against `engine=catalog tier=2` for a blazer at 725ms.
    """
    assert rc.infer_spec_category("chinos") == "chinos"
    assert rc.infer_spec_category("slim fit chinos") == "chinos"
    assert rc.infer_spec_category("chino") == "chinos"


def test_r4_nouns_that_stopped_being_deflected_also_infer_a_category():
    """The other half of the same class. Board R4 P1 added these words so a bare request would
    stop being deflected by the noun-less guard, but never added them here — so they passed the
    guard and then bypassed the engine. Fixing the deflect without fixing the category just moved
    where the request was lost.
    """
    for q in ("bomber", "windbreaker", "puffer", "anorak", "peacoat", "overcoat", "raincoat", "gilet"):
        assert rc.infer_spec_category(q) == "outerwear", q
    for q in ("turtleneck", "mockneck"):
        assert rc.infer_spec_category(q) == "knitwear", q


class _T:
    """Minimal stand-in for an engine Product — `_colour_first` reads the title and nothing else."""

    def __init__(self, title):
        self.title = title


def _colour(items, query):
    """What `_colour_first` used to do, now one stage of `_apply_constraints`.

    The helper keeps these three tests readable and keeps them pointed at the BEHAVIOUR rather
    than at a function name — which is the reason they survived the rewrite instead of being
    deleted with it.
    """
    kept, _misses = rc._apply_constraints(items, rc._query_constraints(query))
    return kept


def test_a_stated_colour_now_FILTERS_rather_than_leading():
    """Prod: "Find me red pants" -> "None of these are actually red", "blue trousers" -> khaki.
    Shopify returned red pants; `_apply_taste_sourcing` then ranked on the taste anchor, which
    knows nothing about the word the user typed, and the slice finished the job. Taste is an
    inference about what they like; a colour in the query is a fact about what they asked for.

    PROMOTION WAS NOT ENOUGH, which is why this test changed. Leading with the matches still
    SHIPPED the rest: prod logged `colour_first colour='red' matched=3 of 5` and put all five on
    screen, so two pairs of not-red trousers went out under a request for red ones. A user reading
    a five-card strip does not experience the last two as "ranked lower", they experience them as
    wrong. Now that at least one product matches, the ones that contradict are dropped.
    """
    out = _colour(
        [_T("Khaki Chino"), _T("Peter Millar Pants Red Size 34"), _T("Linen Pant"), _T("32 Red Cotton Pants")],
        "red pants",
    )
    assert [t.title for t in out] == ["Peter Millar Pants Red Size 34", "32 Red Cotton Pants"]


def test_a_colour_no_product_carries_can_never_empty_the_result():
    """The guard that survived the change intact, and the more important half of the rule: drop
    only when we have something better. A zero-match is at least as likely to be a title-detection
    failure as a real absence — merchant titles routinely omit colour — so nothing is dropped and
    the miss is REPORTED instead, for the narrator to lead with."""
    items = [_T("Khaki Chino"), _T("Olive Pant")]
    kept, misses = rc._apply_constraints(items, rc._query_constraints("red pants"))
    assert kept == items
    assert misses == {"colour": "red"}
    # No colour in the query -> untouched.
    assert _colour(items, "pants") == items
    # Everything matches -> untouched (no work to do, and no reordering to justify).
    both = [_T("Red Chino"), _T("Red Pant")]
    assert _colour(both, "red pants") == both


def test_grey_and_gray_are_the_same_colour():
    out = _colour([_T("Navy Pant"), _T("Gray Flannel Trouser")], "grey trousers")
    assert [t.title for t in out] == ["Gray Flannel Trouser"]


def test_a_generic_shoe_query_carries_no_category():
    """Prod, three turns in a row: "Find me some Kobe shoes", "Can you find me some Nike shoes",
    "Find me some on shoes" — every one inferred `boots`, which sends Shopify the taxonomy node
    taxonomy.py labels "Boots, NOT Shoes". Shopify obeyed and returned hiking boots, and Eura
    opened three consecutive answers by disowning her own results. Measured with the filter off:
    "mens kobe shoes" returns the Kobe 11 Protro. A word that names a silhouette keeps its
    mapping; a word that names the whole category does not.
    """
    assert rc.infer_spec_category("kobe shoes") == ""
    assert rc.infer_spec_category("nike shoes") == ""
    assert rc.infer_spec_category("dress shoes") == ""
    # Silhouette words still steer.
    assert rc.infer_spec_category("chelsea boots") == "boots"
    assert rc.infer_spec_category("black boots") == "boots"
    assert rc.infer_spec_category("white sneakers") == "sneakers"


def test_every_mapped_category_is_actually_steerable():
    """A category that isn't a steerable graph cell is dropped by the caller, so mapping a noun
    to one is a no-op wearing the appearance of a fix."""
    assert set(rc._NOUN_TO_CATEGORY.values()) <= rc._steerable_cells()


def test_dress_stays_unmapped_so_a_mens_query_cannot_land_in_the_dresses_cell():
    """garment_vocab already ruled on this: mapping dress -> dresses "steers a MEN'S dress-shirt
    query into the dresses cell". The modifier rule covers compounds with a later head noun, but
    not one whose head is outside the vocabulary — "dress socks" would inherit the women's-dress
    taxonomy node. Left unmapped on purpose; the women's lane needs its own pass.
    """
    assert rc.infer_spec_category("dress shirt") == "shirts"
    assert rc.infer_spec_category("dress boots") == "boots"
    assert rc.infer_spec_category("dress socks") == ""


def test_infer_category_ambiguous_and_unknown_stay_unmapped():
    # oxford = shirt vs shoe -> intentionally unmapped; bare 'chukkas' not in vocab;
    # noun-less request -> "". All fall back to open-web (no regression).
    assert rc.infer_spec_category("oxford shirt") == ""
    assert rc.infer_spec_category("chukkas") == ""
    assert rc.infer_spec_category("find me something nice") == ""


def test_coverage_guard_excludes_thin_cells():
    # Thin graph cells must NOT be steerable, or a 1-brand steer starves the voice path
    # (engine requery off). Well-covered cells steer.
    #
    # 2026-07-21: this asserted "boots"/"suits" are thin — true at ~30 brands (boots was
    # our_legacy alone), false at 105 (boots 24, suits 21). Curation, not a regression. The
    # named-cell check is replaced by the invariant it was standing in for, computed from the
    # graph, so growth can't silently turn the guard into a no-op again. `sweatpants` is
    # today's thin cell (joggers: 1 brand) and pins that SOME cell is still excluded — without
    # it, a guard that returned every cell would satisfy the invariant vacuously.
    from services.fashion.brand_graph import get_brand_graph
    from services.fashion.brand_graph_schema import canonical_categories
    from services.mart.harness.brand_gate import _CATEGORY_TO_GRAPH

    counts: dict[str, int] = {}
    for rec_ in get_brand_graph().brands.values():
        for gcat in canonical_categories(rec_.get("best_categories")):
            counts[gcat] = counts.get(gcat, 0) + 1

    steer = rc._steerable_cells()
    thin = {cell for cell, gcat in _CATEGORY_TO_GRAPH.items() if counts.get(gcat, 0) < rc.MIN_STEER_BRANDS}

    assert thin, "no thin cell left in the graph — this guard is now untested, pick a new probe"
    assert not (thin & steer), f"thin cells leaked into the steerable set: {sorted(thin & steer)}"
    assert "sweatpants" in thin and "sweatpants" not in steer
    assert {"knitwear", "shirts", "outerwear", "sneakers"} <= steer


# --- Part D: hard budget cap, no backfill (board #25 Fix A) ---------------------------


def test_within_budget_drops_over_and_keeps_unpriced():
    assert rc._within_budget(_p("X Boot", "S", 150), 150) is True  # at the cap -> kept
    assert rc._within_budget(_p("X Boot", "S", 250), 150) is False  # over -> dropped
    assert rc._within_budget(_p("X Boot", "S", None), 150) is True  # unpriced -> kept


def test_budget_cap_has_no_backfill():
    # The engine backfills cheapest violators to min-3; recommend.py's cap does NOT —
    # an all-over-budget set yields an empty list (handler then deflects gracefully).
    prods = [_p("A Boot", "S", 250), _p("B Boot", "S", 300), _p("C Boot", "S", 400)]
    kept = [p for p in prods if rc._within_budget(p, 150)]
    assert kept == []


# --- Part E: dislikes negative-match (board #25 Fix D) --------------------------------


def test_matches_dislike_whole_token_conservative():
    assert rc._matches_dislike("Slim Fit Stretch Chinos", ["slim"]) is True
    assert rc._matches_dislike("Relaxed Tapered Chinos", ["slim"]) is False
    # whole-token matching: 'tan' must NOT match inside 'mountain'
    assert rc._matches_dislike("Mountain Hardwear Jacket", ["tan"]) is False
    # normalizes hyphen/underscore like the taste extractor
    assert rc._matches_dislike("Low Cut Linen Vest", ["low-cut"]) is True


def test_matches_dislike_empty_is_noop():
    assert rc._matches_dislike("Anything At All", []) is False


# --- Part F: brand-graph membership partition (board #25 Fix B) -----------------------


def test_partition_demotes_off_graph_stable():
    # A graph brand (Uniqlo) sorts above an unknown; order preserved WITHIN each group.
    a = _p("Uniqlo Wool Coat", "Nordstrom", 120)  # in graph
    b = _p("Acme Nobody Field Jacket", "RandomShop", 90)  # off graph
    c = _p("Uniqlo Down Parka", "Zappos", 110)  # in graph
    out = rc._partition_by_graph([b, a, c])
    assert out == [a, c, b]  # graph brands first (a before c), off-graph last


def test_partition_drops_nothing():
    prods = [_p("Acme One", "S1", 10), _p("Acme Two", "S2", 20)]
    assert len(rc._partition_by_graph(prods)) == 2


# ---------------------------------------------------------------------------
# OUT OF CATEGORY NEVER REACHES HER MOUTH (2026-08-26, board Goal 5).
#
# A tee returned for a jacket ask is not an under-specified pick, it is a different garment,
# and the 20-run batch found her narrating them. This is the only BINARY constraint in the
# chain — colour and material are fuzzy title matches whose zero-match is more likely a
# detection failure than a real absence, and a body slot is not.
#
# THE GRANULARITY IS THE WHOLE DESIGN, and the first attempt got it wrong in a way this file
# already had a guard for. Comparing `canonical_garment` keys directly looks obviously right
# and empties correct results: that key is a TYPE, so "red pants" keys `pant`, a perfectly good
# "Khaki Chino" keys `chino`, and the chino is dropped. `slot_of` is the level the user means.
# ---------------------------------------------------------------------------


def test_a_different_body_slot_is_a_different_garment():
    kept, misses = rc._apply_constraints(
        [_T("Pocket T-Shirt"), _T("Chore Coat"), _T("Field Parka")],
        rc._query_constraints("chore jacket"),
    )
    assert [t.title for t in kept] == ["Chore Coat", "Field Parka"], "the tee is not a jacket"
    assert misses == {}


def test_the_slot_is_a_family_not_a_type():
    """A parka IS a jacket and a chino IS a pair of pants. Dropping either would be the
    `canonical_garment`-equality bug, which reads two correct answers as contradictions."""
    kept, _ = rc._apply_constraints(
        [_T("Khaki Chino"), _T("Olive Pant"), _T("Selvedge Jean")],
        rc._query_constraints("pants"),
    )
    assert len(kept) == 3


def test_a_query_that_names_no_garment_constrains_nothing():
    """ "something for the wedding" must not empty the result. The fallback slot is UNKNOWN,
    not different — on either side of the comparison."""
    items = [_T("Khaki Chino"), _T("Pocket T-Shirt")]
    kept, misses = rc._apply_constraints(items, rc._query_constraints("something for the wedding"))
    assert kept == items
    assert "slot" not in misses


def test_a_title_that_will_not_resolve_is_kept_rather_than_dropped():
    """The same asymmetry the colour rule uses, for the same reason: a zero-resolve is at
    least as likely to be a title-parsing failure as a real mismatch."""
    kept, _ = rc._apply_constraints(
        [_T("Mule ~ Natural Calf Leather"), _T("Service Boot")], rc._query_constraints("boots")
    )
    assert len(kept) == 2


# ---------------------------------------------------------------------------
# THE BRAND STEER (2026-08-26, CD's validation wave — shop_live 6fe399ba T3).
#
#   USER: any chance you can find something like that from taylor stitch
#   EURA: What are you hunting for? Name the piece and I'll pull some options.
#
# He named a HOUSE and referred to the jacket under discussion, two turns running. A brand
# steer is an adjustment to the prior query — the same shape as a colour or a material — and
# it was the one adjustment shape with no branch, so it fell through to normal extraction,
# found no garment noun, and deflected.
#
# Worse than a miss: on the same pack that morning she searched Taylor Stitch and narrated the
# miss honestly, which is better. And a question that does not change the recommendation, asked
# instead of acting, is exactly what Goal 4 exists to suppress.
# ---------------------------------------------------------------------------

PRIOR = "lightweight jacket for spring"


@pytest.mark.parametrize(
    "said",
    [
        "any chance you can find something like that from taylor stitch",
        "anything from taylor stitch",
        "same thing but taylor stitch",
    ],
)
def test_a_brand_steer_adjusts_the_prior_query(said):
    from controller.handlers.chat_handlers import _maybe_adjust_prior_query

    assert _maybe_adjust_prior_query(said, PRIOR) == f"Taylor Stitch {PRIOR}"


def test_the_brand_is_not_doubled_if_the_prior_already_carries_it():
    from controller.handlers.chat_handlers import _maybe_adjust_prior_query

    prior = "Taylor Stitch lightweight jacket"
    assert _maybe_adjust_prior_query("anything else from taylor stitch", prior) == prior


def test_the_other_adjustment_shapes_still_take_their_own_branch():
    """The brand branch sits after the attribute ones and before the general one, so a colour
    or material steer is unaffected and a bare re-search still reuses the prior verbatim."""
    from controller.handlers.chat_handlers import _maybe_adjust_prior_query

    assert _maybe_adjust_prior_query("in olive", PRIOR) == f"olive {PRIOR}"
    assert _maybe_adjust_prior_query("show me more", PRIOR) == PRIOR
    assert _maybe_adjust_prior_query("cheaper ones", PRIOR) == PRIOR


def test_a_brand_with_no_prior_turn_is_not_an_adjustment():
    """Nothing to adjust. The normal extraction path owns a first-mention brand query."""
    from controller.handlers.chat_handlers import _maybe_adjust_prior_query

    assert _maybe_adjust_prior_query("anything from taylor stitch", None) is None


def test_a_named_garment_is_still_a_fresh_search_even_with_a_brand():
    """A type switch is not an adjustment — "taylor stitch chinos" is a new request, and the
    guard that bails on a garment noun runs before every branch including this one."""
    from controller.handlers.chat_handlers import _maybe_adjust_prior_query

    assert _maybe_adjust_prior_query("taylor stitch chinos instead", PRIOR) is None


# ---------------------------------------------------------------------------
# THE SAME FIVE PRODUCTS, TWICE (2026-08-27, Codex via CD — shop_live T2).
#
#   USER: the second one's closer to what i had in mind. why that one over the others
#
# A question ABOUT the picks, answered with the identical five products drawn again
# underneath. Cross-turn dedup covered reference cards; nothing covered product results.
#
# The signature is stored rather than the rows, and NOT cleared fire-time — for the same
# reason `last_shop_query` is not. `last_shop_products` is wiped at the start of every shop
# turn so the async-bridge window reads empty, which means by narration time there would be
# nothing left to compare against.
# ---------------------------------------------------------------------------


def test_the_same_products_in_a_different_order_are_the_same_set():
    """A re-rank is not new information to a user who has already seen all five."""
    from controller.handlers.chat_handlers import _shop_result_signature

    rows = [
        {"product_url": "https://a/1", "brand": "A", "title": "One"},
        {"product_url": "https://b/2", "brand": "B", "title": "Two"},
    ]
    assert _shop_result_signature(rows) == _shop_result_signature(list(reversed(rows)))


def test_a_different_set_gets_a_different_signature():
    from controller.handlers.chat_handlers import _shop_result_signature

    rows = [{"product_url": "https://a/1"}, {"product_url": "https://b/2"}]
    assert _shop_result_signature(rows) != _shop_result_signature(rows[:1])


def test_rows_with_no_url_still_key_on_brand_and_title():
    """Open-web rows do not always carry a resolvable product_url; a set of them is still a
    set the user has seen."""
    from controller.handlers.chat_handlers import _shop_result_signature

    assert _shop_result_signature([{"brand": "Taylor Stitch", "title": "The Longshore"}])
    assert _shop_result_signature([{"brand": "A", "title": "X"}]) != _shop_result_signature(
        [{"brand": "A", "title": "Y"}]
    )


def test_nothing_to_identify_is_the_empty_signature():
    """An empty signature must never compare equal to a real one, or an empty search would
    suppress the next real strip."""
    from controller.handlers.chat_handlers import _shop_result_signature

    assert _shop_result_signature([]) == ""
    assert _shop_result_signature(None) == ""
    assert _shop_result_signature([{"brand": "", "title": ""}]) == ""


def test_the_signature_clears_with_the_rest_of_the_session():
    """A fresh session must redraw a strip it has never shown."""
    import sys
    from pathlib import Path as _P

    sys.path.insert(0, str(_P(__file__).parent.parent))
    from controller.session_state import SessionState

    st = SessionState(user_id="u")
    st.last_shop_result_sig = "deadbeef"
    st.clear_temporary_state()
    assert st.last_shop_result_sig is None
