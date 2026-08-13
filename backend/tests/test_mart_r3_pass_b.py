"""R3 Pass B — rejection resolution (Problem 7), source tiering (Problem 10), link picking (17).

The through-line of this file: every fix in Pass B exists because a mechanism was SILENTLY doing
nothing. So most of these tests assert on the instrumentation as much as on the outcome — a
rejection that resolves to nothing must SAY so, because "the feed looks fine" was exactly the
signal that let Problem 7 survive.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.fashion.rejection_lexicon import RejectionLexicon, expand_rejection
from services.mart.harness.domains import classify_source
from services.mart.harness.engine import (
    Product,
    _apply_source_quality,
    _apply_taste_sourcing,
    _lift_discount_rank,
    _retailer_rank,
)
from services.mart.harness.specs import ProductSpec

# --------------------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------------------


def _product(title="Merino Crew", brand="Taylor Stitch", source="taylorstitch.com", price="$120"):
    return Product.from_raw(
        {"title": title, "brand": brand, "source": source, "price": price, "product_url": "https://x.com/p"}
    )


def _spec(**signals):
    return ProductSpec(
        spec_id="gen_tees_0",
        intent="vouched",
        query="crew tee",
        category="tees",
        constraints={},
        user_context={"taste_identity": "refined casual", "gender": "men", "mart_signals": signals},
    )


def _lexicon(tmp_path, *rows):
    import json

    p = tmp_path / "lex.jsonl"
    p.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
    return RejectionLexicon(p)


@pytest.fixture
def lexicon_with_fast_fashion(tmp_path, monkeypatch):
    """Install a test lexicon as the module singleton, so the engine + gate resolve through it."""
    import services.fashion.rejection_lexicon as rl

    lex = _lexicon(
        tmp_path,
        {
            "term": "fast fashion",
            "aliases": ["fast-fashion"],
            "brands": ["shein", "hm", "zara"],
            "merchants": ["old navy", "kohls"],
            "match": "any",
        },
        {"term": "mall brands", "brands": ["gap"], "merchants": ["gap"], "match": "source_only"},
    )
    monkeypatch.setattr(rl, "_singleton", lex)
    return lex


# --------------------------------------------------------------------------------------
# I1 — a rejection that resolves to nothing must say so
# --------------------------------------------------------------------------------------


def test_abstract_rejection_reports_itself_unresolved(tmp_path, monkeypatch):
    # THE Problem 7 signal. Before this the gate silently pruned nothing and looked identical to a
    # gate with no rejection at all, which is why it survived several passes undetected.
    #
    # The lexicon is pinned EMPTY here on purpose. Left ambient, this test would quietly change
    # meaning the moment Marcus authors a row for whatever term it names — passing for a reason
    # that has nothing to do with what it claims to check.
    import services.fashion.rejection_lexicon as rl
    from services.fashion.brand_graph import get_brand_graph
    from services.mart.harness.brand_gate import select_brands

    monkeypatch.setattr(rl, "_singleton", RejectionLexicon(tmp_path / "empty.jsonl"))
    _, debug = select_brands(_spec(away=["fast fashion", "streetwear"]), get_brand_graph())
    res = debug["rejection_resolution"]

    assert res["fast fashion"]["resolved"] is False
    assert res["fast fashion"]["tags"] == []
    # ...while a taste rejection resolves AND names the brands it actually acted on, so the two
    # cases are distinguishable in one read.
    #
    # R3 Pass G moved WHICH field carries that, and the distinction the test exists for is
    # untouched. A taste rejection now DEMOTES rather than excludes (Marcus's ruling: "less" is not
    # "none"), so the brands it acted on land in `brands_demoted`. `brands_excluded` staying empty
    # here is the new correct behaviour, not a silent rejection — which is precisely why the trace
    # had to gain a second list rather than reuse the first.
    assert res["streetwear"]["resolved"] is True
    assert "streetwear" in res["streetwear"]["tags"]
    assert res["streetwear"]["brands_demoted"]
    assert set(res["streetwear"]["brands_demoted"]) <= {d["brand"] for d in debug["demoted_by_rejection"]}
    assert res["streetwear"]["brands_excluded"] == []  # a tag no longer removes anything on its own


def test_drop_terms_are_instrumented_too():
    # `drop` terms never touch brand_gate. Instrumenting only the gate would let the acceptance
    # criterion ("every rejection term resolves") pass VACUOUSLY for this half of the ledger.
    counters: dict = {}
    rows = [_product(), _product(title="Uniqlo Supima Tee", brand="Uniqlo", source="Uniqlo")]
    kept = _apply_taste_sourcing(rows, _spec(drop=["uniqlo"]), None, counters=counters)

    trace = counters["taste_sourcing"]["drop_resolution"]
    assert len(kept) == 1
    assert trace["uniqlo"]["matched"] == 1
    assert trace["uniqlo"]["resolved"] is True  # a real graph brand
    assert counters["taste_sourcing"]["floor_fired"] is False


def test_a_rejection_that_empties_a_need_ships_short():
    # Marcus M1. This used to be `kept or products` — a rejection matching EVERY candidate
    # re-admitted every one of them, honouring the rejection right up until it was the only thing
    # standing between the user and an empty slot. The need now yields nothing.
    counters: dict = {}
    rows = [_product(title="Uniqlo Tee", brand="Uniqlo", source="Uniqlo")]
    kept = _apply_taste_sourcing(rows, _spec(drop=["uniqlo"]), None, counters=counters)

    assert kept == []  # no pick beats a junk pick
    assert counters["taste_sourcing"]["floor_fired"] is True  # the event is still recorded
    assert counters["taste_sourcing"]["dropped"] == 1


# --------------------------------------------------------------------------------------
# Step 14a — a rejection the user DECLARED must reach the search path
# --------------------------------------------------------------------------------------


def test_declared_profile_rejections_reach_mart_signals():
    # Richard's profile literally declares ["fast fashion", "trendy"], and before this they reached
    # only the need-generation prompt. The acceptance criterion would have passed against an EMPTY
    # ledger while the feed kept shipping the rejected thing.
    from services.mart.harness.mart import Mart

    m = Mart({"gender": "men", "rejections": ["fast fashion", "trendy"]}, looks=[])
    signals = m.mart_signals()

    assert signals["drop_exact"] == ["fast fashion", "trendy"]
    assert signals["drop"] == []  # typed-at-a-card negatives are a separate, substring-matched list


def test_declared_rejections_are_word_bounded_not_substring():
    # The roster declares terms like "tight". Under the shipped substring matcher that also kills
    # "Watertight Shell Jacket" — a legitimate product from a brand the user never mentioned.
    rows = [
        _product(title="Watertight Shell Jacket", brand="Arc'teryx", source="arcteryx.com"),
        _product(title="Tight Fit Jean", brand="Levi's", source="Levi's"),
    ]
    counters: dict = {}
    kept = [p.title for p in _apply_taste_sourcing(list(rows), _spec(drop_exact=["tight"]), None, counters=counters)]
    assert kept == ["Watertight Shell Jacket"]
    assert counters["taste_sourcing"]["drop_resolution"]["tight"]["matched"] == 1

    # ...and the shipped `drop` MATCHER is deliberately unchanged, so this pass moves no R2
    # matching behaviour: it still over-matches BOTH items. Under M1 that now empties the need
    # rather than quietly re-admitting them.
    substring: dict = {}
    left = _apply_taste_sourcing(list(rows), _spec(drop=["tight"]), None, counters=substring)
    assert substring["taste_sourcing"]["drop_resolution"]["tight"]["matched"] == 2
    assert substring["taste_sourcing"]["floor_fired"] is True
    assert left == []


# --------------------------------------------------------------------------------------
# Step 14b — the lexicon resolves abstract terms on BOTH retrieval paths
# --------------------------------------------------------------------------------------


def test_lexicon_expands_and_enforces_post_fetch(lexicon_with_fast_fashion):
    counters: dict = {}
    rows = [
        _product(title="Old Navy Everyday Crew", brand="Old Navy", source="Old Navy"),
        _product(),
    ]
    kept = _apply_taste_sourcing(rows, _spec(drop_exact=["fast fashion", "trendy"]), None, counters=counters)
    trace = counters["taste_sourcing"]["drop_resolution"]

    assert [p.title for p in kept] == ["Merino Crew"]
    assert trace["fast fashion"]["resolved"] is True
    # `merchants` AND `brands` both reach the post-fetch matcher. Without the brand half, a slug
    # the graph doesn't carry (forever_21, primark...) would be inert, and an in-graph one would
    # only ever be pruned pre-query — leaving the open-web requery free to hand it back.
    expanded = trace["fast fashion"]["expanded_to"]
    assert {"old navy", "kohls"} <= set(expanded)  # merchants
    assert "shein" in expanded and "h&m" in expanded  # brands, via graph full_name
    # "trendy" carries no lexicon row BY DESIGN (Marcus M3 row 2) — it resolves through the taste
    # tags instead, so it still reports enforceable.
    assert trace["trendy"]["resolved"] is True
    assert trace["trendy"]["expanded_to"] == []


def test_lexicon_prunes_the_brand_pool_before_the_search(lexicon_with_fast_fashion):
    # The pre-query half: a rejected brand never enters the OR-filter, so it is never searched for.
    from services.fashion.brand_graph import get_brand_graph
    from services.mart.harness.brand_gate import select_brands

    selected, debug = select_brands(_spec(drop_exact=["fast fashion"]), get_brand_graph())

    assert "shein" not in selected and "hm" not in selected
    assert {"hm", "shein"} & set(debug["eliminated_by_rejection"])
    assert debug["rejection_resolution"]["fast fashion"]["resolved"] is True


def test_source_only_rows_never_match_a_product_title(lexicon_with_fast_fashion):
    # `gap` is an ordinary English word. Word-bounding alone does NOT save "Anti-Gap Waistband
    # Chino" — only restricting the match to the source/brand fields does.
    rows = [
        _product(title="Anti-Gap Waistband Chino", brand="Bonobos", source="bonobos.com"),
        _product(title="Merino Crew", brand="Gap", source="Gap"),
    ]
    kept = [p.title for p in _apply_taste_sourcing(rows, _spec(drop_exact=["mall brands"]), None)]
    assert kept == ["Anti-Gap Waistband Chino"]


def test_punctuated_brand_names_actually_match(tmp_path, monkeypatch):
    # H&M was the ONLY item to survive a feed rejecting fast fashion, while the trace still read
    # `resolved: true`. Expanded names were normalized with `normalize_tokens` (which keeps "&")
    # but `_matches_name_set` normalizes its FIELDS with `_alnum_phrase` (which does not), so
    # "h&m" and "h m regular fit tee" never met. Same class for "A.P.C." and "Levi's".
    import services.fashion.rejection_lexicon as rl

    monkeypatch.setattr(
        rl, "_singleton", _lexicon(tmp_path, {"term": "fast fashion", "brands": ["hm"], "merchants": []})
    )
    rows = [_product(title="H&M Regular Fit Tee", brand="H&M", source="H&M"), _product()]
    kept = [p.title for p in _apply_taste_sourcing(rows, _spec(drop_exact=["fast fashion"]), None)]
    assert kept == ["Merino Crew"]


def test_trendy_resolves_through_taste_tags_not_the_lexicon():
    # Marcus M3 row 2: "trendy" is a style posture, so it resolves via _TASTE_ALIASES rather than
    # by forcing an arbitrary brand list into the lexicon.
    from services.mart.harness.brand_gate import _parse_taste

    assert _parse_taste("trendy") == {"fashion-forward"}


def test_a_posture_rejection_demotes_and_a_named_one_drops(lexicon_with_fast_fashion):
    # CD board #7, option 2 — the split that keeps a quality-first persona's own lane. Pruning
    # `trendy` on its tag cut Todd Snyder / Our Legacy / A.P.C. / Acne Studios, because
    # `fashion-forward` means design-led, not trend-chasing.
    from services.fashion.brand_graph import get_brand_graph

    rows = [
        _product(title="Our Legacy Box Shirt", brand="Our Legacy", source="ourlegacy.com"),
        _product(),
        _product(title="Old Navy Everyday Crew", brand="Old Navy", source="Old Navy"),
    ]
    counters: dict = {}
    out = _apply_taste_sourcing(
        rows, _spec(drop_exact=["fast fashion", "trendy"]), get_brand_graph(), counters=counters
    )
    titles = [p.title for p in out]

    assert "Old Navy Everyday Crew" not in titles  # NAMED by the lexicon -> dropped
    assert "Our Legacy Box Shirt" in titles  # POSTURE -> kept...
    assert titles[-1] == "Our Legacy Box Shirt"  # ...but sunk below everything else
    assert counters["taste_sourcing"]["demoted_terms"] == ["trendy"]


def test_a_literal_attribute_rejection_still_drops():
    # The third class, and the one the roster actually declares: "logos", "tight", "slim fits"
    # resolve to no tag and name no brand. They must keep their literal word-bounded drop —
    # routing them to the demote path would turn every attribute rejection on the roster into a
    # silent no-op, which is the failure this whole pass exists to remove.
    counters: dict = {}
    rows = [_product(title="Logos All-Over Print Tee"), _product()]
    kept = [p.title for p in _apply_taste_sourcing(rows, _spec(drop_exact=["logos"]), None, counters=counters)]

    assert kept == ["Merino Crew"]
    assert counters["taste_sourcing"]["demoted_terms"] == []


def test_a_posture_rejection_does_not_prune_the_brand_pool(lexicon_with_fast_fashion):
    # The gate half of the same decision, and the regression that drove it.
    from services.fashion.brand_graph import get_brand_graph
    from services.mart.harness.brand_gate import select_brands

    richard = {
        "taste_identity": "refined casual, quality-first, investment dressing, premium fabrics",
        "gender": "men",
    }
    spec = ProductSpec(
        spec_id="gen_knitwear_0",
        intent="vouched",
        query="knitwear",
        category="knitwear",
        constraints={},
        user_context={**richard, "mart_signals": {"drop_exact": ["fast fashion", "trendy"]}},
    )
    selected, debug = select_brands(spec, get_brand_graph())

    # R4 Pass B (B2): this test asserted TOP-SIX MEMBERSHIP as a proxy for "the pool was not pruned",
    # and the proxy moved twice in one pass as Richard's taste went from resolving to nothing, to
    # {classic}, to {classic, minimalist}. Both moves were the steer improving — the six now leading
    # are A.P.C., Ami Paris, Alex Mill, COS, Asket and John Smedley, which is a better read of
    # "quality-first, investment dressing" than the brands they displaced — and neither was a prune.
    #
    # Chasing the membership a third time would keep encoding today's ranking as though it were the
    # subject. It is not: the subject is that a POSTURE rejection ("trendy") demotes downstream and
    # never removes a brand at the pool. Assert exactly that, and let ranking move freely.
    assert "apc" in selected, "his lane still leads"
    assert set(debug["eliminated_by_rejection"]) == {"zara"}, "only the LEXICON-named brand is removed"
    assert debug["rejection_resolution"]["trendy"]["resolved"] is True  # still enforceable...
    assert debug["rejection_resolution"]["trendy"]["brands_excluded"] == []  # ...just not by pruning
    assert debug["demoted_by_rejection"] == []  # a POSTURE demotes downstream, never at the pool
    assert debug["n_category_candidates"] >= 15, "the pool itself is intact, not thinned by the posture"


def test_offgraph_lexicon_brands_still_enforce_post_fetch(tmp_path, monkeypatch):
    # Marcus's authored row lists forever_21 / boohoo / primark / fashion_nova, NONE of which have
    # a brand-graph row. Resolved as slugs alone they would be silently inert — four of seven
    # brands doing nothing. They must still match on name.
    import services.fashion.rejection_lexicon as rl

    monkeypatch.setattr(
        rl,
        "_singleton",
        _lexicon(tmp_path, {"term": "fast fashion", "brands": ["forever_21", "primark"], "merchants": []}),
    )
    rows = [
        _product(title="Forever 21 Boxy Tee", brand="Forever 21", source="Forever 21"),
        _product(),
    ]
    kept = [p.title for p in _apply_taste_sourcing(rows, _spec(drop_exact=["fast fashion"]), None)]
    assert kept == ["Merino Crew"]


@pytest.mark.asyncio
async def test_rejections_reach_locally_injected_rows(lexicon_with_fast_fashion, monkeypatch):
    """The claim the whole Step 25 answer rests on, and it had no test.

    Local (Shopify) rows enter through the search_fn wrapper, so the pre-query brand-pool prune
    cannot see them — the ONLY thing that reaches them is the post-fetch drop. If that hop ever
    stops covering local, a rejected merchant ships from the local index while the SerpAPI path
    looks clean, which is exactly the shape of the defect CD found on the look path.
    """
    import services.shopify.query as q
    import utils.config as config
    from services.mart.harness import runner

    monkeypatch.setattr(config, "SHOPIFY_LOCAL_INDEX_ENABLED", True)
    # A LOCAL row from a merchant the lexicon names. Shaped like row_to_feed_dict output.
    local_row = {
        "product_id": "shopify_old_navy_1",
        "title": "Old Navy Everyday Crew",
        "brand": "Old Navy",
        "source": "Old Navy",
        "price": "$15.00",
        "product_url": "https://oldnavy.gap.com/p",
        "immersive_token": "",
    }
    monkeypatch.setattr(q, "query_local_products", lambda spec, **kw: [dict(local_row)])

    def search_fn(query, brands, max_results, start, max_price=None, **kw):
        return [{"title": "Taylor Stitch Tee", "brand": "Taylor Stitch", "source": "taylorstitch.com", "price": "$65"}]

    res = await runner.run_spec(
        _spec(drop_exact=["fast fashion"]),
        "brand_gate_filtered_sourced",
        search_fn=search_fn,
        with_taste=False,
    )
    titles = [p["title"] for p in res["products"]]
    assert "Old Navy Everyday Crew" not in titles, "a rejected merchant survived via the LOCAL path"
    assert "Taylor Stitch Tee" in titles
    assert res["counters"]["shopify_local"]["injected"] == 1  # it really was injected, then dropped


@pytest.mark.asyncio
async def test_richard_end_to_end_through_build_feed(lexicon_with_fast_fashion):
    """The acceptance path itself: a declared rejection on a real profile, through build_feed.

    Every other test here exercises one stage. This one proves the stages are actually WIRED —
    profile -> mart_signals -> Need.user_context -> gate + post-fetch -> feed + counters. The two
    defects CD's slice found were both wiring, not logic, and no unit test could have caught
    either.
    """
    from services.mart.harness.feed import build_feed
    from services.mart.harness.mart import Mart

    richard = {
        "gender": "men",
        "taste_identity": "refined casual, quality-first, investment dressing",
        "rejections": ["fast fashion", "trendy"],
    }
    signals = Mart(richard, looks=[]).mart_signals()
    need = ProductSpec(
        spec_id="gen_tees_0",
        intent="vouched",
        query="crew tee",
        category="tees",
        constraints={},
        user_context={**richard, "mart_signals": signals},
    )

    def search_fn(query, brands, max_results, start, max_price=None, **kw):
        return [
            {"title": "Old Navy Everyday Crew", "brand": "Old Navy", "source": "Old Navy", "price": "$15"},
            {"title": "H&M Regular Fit Tee", "brand": "H&M", "source": "H&M", "price": "$12"},
            {
                "title": "Taylor Stitch Heavy Bag Tee",
                "brand": "Taylor Stitch",
                "source": "taylorstitch.com",
                "price": "$65",
            },
        ]

    res = await build_feed(
        [need], "brand_gate_filtered_sourced", search_fn=search_fn, with_taste=False, resolve_links=False
    )

    assert [i["title"] for i in res["feed"]] == ["Taylor Stitch Heavy Bag Tee"]
    row = res["per_need"][0]
    # Both halves of the ledger reported, which is the PRIMARY acceptance criterion.
    assert row["rejection_resolution"]["fast fashion"]["resolved"] is True
    assert row["rejection_resolution"]["trendy"]["resolved"] is True
    assert row["taste_sourcing"]["drop_resolution"]["fast fashion"]["matched"] >= 1
    assert row["taste_sourcing"]["demoted_terms"] == ["trendy"]  # posture demoted, not pruned
    assert row["taste_sourcing"]["floor_fired"] is False


@pytest.mark.asyncio
async def test_m1_ship_short_is_attributed_as_rejection_short_not_pool_empty(lexicon_with_fast_fashion):
    """R3 Pass C (C1) — the distinction M1 has needed since Pass B, end to end.

    An uncovered need has two unrelated causes and they were ONE number. M1 ship-short (a declared
    rejection matched every candidate, so the need yields nothing BY DESIGN) looked identical on a
    report to a search that simply came back dry. M1 has been ratified since Pass B and has never
    once been observable, because both landed in `zero_need`.

    Here EVERY candidate is fast fashion, which Richard rejects, so `floor_fired` trips and the need
    ships short deliberately. That must read `rejection_short`, never `pool_empty` — the pool was
    full."""
    from services.mart.harness.feed import build_feed
    from services.mart.harness.mart import Mart

    richard = {"gender": "men", "taste_identity": "refined casual", "rejections": ["fast fashion"]}
    signals = Mart(richard, looks=[]).mart_signals()
    need = ProductSpec(
        spec_id="gen_tees_0",
        intent="vouched",
        query="crew tee",
        category="tees",
        constraints={},
        user_context={**richard, "mart_signals": signals},
    )

    def search_fn(query, brands, max_results, start, max_price=None, **kw):
        # A FULL pool — three real results — every one of them a rejected merchant.
        return [
            {"title": "Old Navy Everyday Crew", "brand": "Old Navy", "source": "Old Navy", "price": "$15"},
            {"title": "H&M Regular Fit Tee", "brand": "H&M", "source": "H&M", "price": "$12"},
            {"title": "Shein Cotton Tee", "brand": "Shein", "source": "Shein", "price": "$8"},
        ]

    res = await build_feed(
        [need], "brand_gate_filtered_sourced", search_fn=search_fn, with_taste=False, resolve_links=False
    )

    assert res["feed"] == []  # M1: the need ships short rather than re-admitting the rejection
    row = res["per_need"][0]
    assert row["covered"] is False
    assert row["taste_sourcing"]["floor_fired"] is True

    reasons = res["short_reasons"]
    assert reasons["zero_need"] == 1  # retained as the SUM, so nothing that reads it breaks
    assert reasons["rejection_short"] == 1  # deliberate, and now visible as such
    assert "pool_empty" not in reasons  # the pool was full — mislabelling this was the whole bug

    # And it reaches the report face, which is the only place a reviewer would see it.
    from mart_mcp.server import _short_line

    assert "rejection_short 1" in _short_line({"standalone_meta": {"short_reasons": reasons}})


def test_a_missing_lexicon_changes_nothing(monkeypatch, tmp_path):
    # The file ships absent until Marcus authors it, so "no lexicon" must be exactly today's
    # behaviour rather than an error or an empty feed.
    import services.fashion.rejection_lexicon as rl

    monkeypatch.setattr(rl, "_singleton", RejectionLexicon(tmp_path / "nope.jsonl"))
    # `source_only` joins the shape in R4 Pass C (C3) — the per-NAME match override. Present
    # always, empty here, so "no lexicon" stays exactly today's behaviour.
    assert expand_rejection("fast fashion") == {
        "brands": [],
        "merchants": [],
        "match": "any",
        "source_only": [],
        "resolved": False,
    }
    rows = [_product()]
    assert len(_apply_taste_sourcing(rows, _spec(drop_exact=["fast fashion"]), None)) == 1


# --------------------------------------------------------------------------------------
# Step 15 — off-price / mass / outlet are tiers, and the demote lifts on budget
# --------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "source,expected",
    [
        ("Nordstrom Rack", "off_price"),
        ("TJ Maxx", "off_price"),
        ("Sierra", "off_price"),
        ("Kohl's", "mass"),  # apostrophe form — `_alnum_phrase` splits it to "kohl s"
        ("Kohls", "mass"),
        ("Macy's", "mass"),
        ("Old Navy", "mass"),
        ("Dick's Sporting Goods", "mass"),
        ("Gap Factory", "outlet"),
        ("Banana Republic Factory", "outlet"),
        ("Taylor Stitch", "unclassified"),  # the control: a vouched brand must stay untiered
        ("Walmart", "marketplace"),  # deliberately NOT moved to `mass` — that's Marcus's call
    ],
)
def test_discount_tiers_classify(source, expected):
    assert classify_source(source, "", "", "") == expected


def test_discount_tiers_rank_below_clean_retailers():
    def rank(src):
        return _retailer_rank({"source": src, "product_url": "", "brand": "", "title": ""})

    assert rank("Taylor Stitch") == 0
    assert rank("Kohl's") == rank("Nordstrom Rack") == rank("Gap Factory") == 1
    assert rank("Grailed") == 2


@pytest.mark.parametrize(
    "source,brand,title",
    [
        ("Backcountry", "Sierra Designs", "Sierra Designs Flashlight Tent"),  # "sierra" the brand
        ("Huckberry", "Taylor Stitch", "Target Practice Tee"),  # "target" the word
    ],
)
def test_ambiguous_merchant_tokens_never_match_a_brand_or_title(source, brand, title):
    assert classify_source(source, "", brand, title) == "unclassified"


@pytest.mark.parametrize(
    "price,ceiling,expected,why",
    [
        ("$180", 200.0, True, "ceiling under the brand's $500 entry, listing affordable"),
        ("$340", 200.0, False, "listing itself is over the ceiling"),
        ("$180", 600.0, False, "user can reach the brand at full price"),
        ("$180", None, False, "no ceiling resolved"),
        ("", 200.0, False, "listing carries no price — never read a blank as affordable"),
    ],
)
def test_conditional_lift(price, ceiling, expected, why):
    p = _product(title="Prada Nylon Cap", brand="Nordstrom Rack", source="Nordstrom Rack", price=price)
    assert _lift_discount_rank(p, ceiling) is expected, why


def test_off_graph_brand_never_lifts():
    p = _product(title="Kirkland Signature Crew", brand="Nordstrom Rack", source="Nordstrom Rack", price="$60")
    assert _lift_discount_rank(p, 200.0) is False


def test_the_lift_actually_reorders_through_the_source_quality_stage():
    # The predicate is unit-tested above; this pins the WIRING. Without it, `ceiling` could stop
    # being threaded into _apply_source_quality and every predicate test would still pass.
    off_price = _product(title="Prada Nylon Cap", brand="Nordstrom Rack", source="Nordstrom Rack", price="$180")
    clean = _product(title="Taylor Stitch Tee", source="taylorstitch.com", price="$65")
    rows = [clean, off_price]

    # No ceiling: the off-price listing is demoted below the clean retailer.
    assert [p.title for p in _apply_source_quality(list(rows))] == ["Taylor Stitch Tee", "Prada Nylon Cap"]
    # Ceiling under Prada's $500 entry and above the $180 listing: the user cannot reach the brand
    # at retail, so the demote lifts and the sort becomes a stable tie at rank 0.
    lifted = _apply_source_quality(list(rows), ceiling=200.0)
    assert [p.title for p in lifted] == ["Taylor Stitch Tee", "Prada Nylon Cap"]
    assert _retailer_rank(off_price, lift=_lift_discount_rank(off_price, 200.0)) == 0


def test_source_quality_is_byte_identical_without_a_ceiling():
    # The shop path, the look resolver and the frozen A/B all call this with no ceiling. Their
    # ordering must not move, or Step 15 silently rewrites measurements it has no business touching.
    rows = [
        _product(title="A", source="Kohl's"),
        _product(title="B", source="Taylor Stitch"),
        _product(title="C", source="Grailed"),
    ]
    assert [p.title for p in _apply_source_quality(list(rows))] == ["B", "A", "C"]


# --------------------------------------------------------------------------------------
# Step 17 — pick the best store, and say what link_calls=0 means
# --------------------------------------------------------------------------------------


def test_best_store_beats_serpapi_first_position():
    from services.mart.search_service import SearchService

    stores = [
        {"name": "winniemodo", "link": "https://winniemodo.com/p"},  # KNOWN_DROPSHIP, ranked first
        {"name": "Poshmark", "link": "https://poshmark.com/x"},
        {"name": "Nordstrom Rack", "link": "https://nordstromrack.com/p"},
        {"name": "Todd Snyder", "link": "https://toddsnyder.com/p"},
    ]
    assert SearchService._pick_best_store(stores) == "https://toddsnyder.com/p"


def test_best_store_still_returns_a_link_when_every_store_is_bad():
    # Better a scam link than silently falling back to the Google interstitial with no signal.
    from services.mart.search_service import SearchService

    assert SearchService._pick_best_store([{"name": "winniemodo", "link": "https://winniemodo.com/p"}])


@pytest.mark.parametrize("stores", [[], [{"name": "X"}], [{"name": "X", "link": "   "}]])
def test_best_store_handles_empty_and_linkless(stores):
    from services.mart.search_service import SearchService

    assert SearchService._pick_best_store(stores) == ""


def test_single_store_response_is_unchanged():
    from services.mart.search_service import SearchService

    assert SearchService._pick_best_store([{"name": "Kohls", "link": "https://kohls.com/p"}]) == "https://kohls.com/p"


# --------------------------------------------------------------------------------------
# CD board #9 — defects found by the behavioural slice
# --------------------------------------------------------------------------------------


def test_the_look_path_sees_declared_rejections():
    # DEFECT 1(a). `_apply_signals` enumerates the signal keys, and `drop_exact` was added without
    # updating it — so a user whose ONLY signals are declared rejections (Richard, the acceptance
    # persona) read as signal-less and the look path skipped the whole reaction pass. The feed
    # then shipped a clean standalone mix beside a look full of rejected sourcing.
    from services.mart.harness.mart import Mart

    signals = Mart({"gender": "men", "rejections": ["fast fashion", "trendy"]}, looks=[]).mart_signals()
    assert signals["drop_exact"] and not any(signals[k] for k in ("toward", "away", "drop"))

    from services.mart.harness.looks_resolver import SIGNAL_KEYS

    assert set(signals) <= set(SIGNAL_KEYS), (
        "every mart_signals key must appear in looks_resolver.SIGNAL_KEYS, or the look path "
        "silently ignores that entire signal class"
    )


@pytest.mark.parametrize(
    "title,source,expected,why",
    [
        ("Koio Capri Sneaker", "Grailed", "Koio", "resale merchant is a retailer, not the brand"),
        ("The Original Chino - Straight Fit", "bonobos.com", "Bonobos", "the host IS the brand"),
        ("Puma Suede Classic", "us.puma.com", "Puma", "subdomain host resolves"),
        ("Shein Cotton Tee", "Shein", "Shein", "a value brand IS its own seller — unchanged"),
        ("Flint and Tinder Waxed Jacket", "Huckberry", "Flint and Tinder", "known retailer — unchanged"),
    ],
)
def test_brand_resolution_defects(title, source, expected, why):
    # DEFECT 3. Both reported cases were GAPS, not regressions, with different roots: Grailed was
    # in domains' resale set but not brands' KNOWN_RETAILERS (two lists of "this is a merchant",
    # drifted), and a bare-domain source guessed from the title instead of reading the host.
    # This matters past cosmetics — the Step 15 lift looks up graph price_min on the resolved
    # brand, so a wrong brand makes the lift silently miss.
    from services.mart.harness.brands import resolve_brand

    assert resolve_brand(_product(title=title, brand=source, source=source)) == expected, why


def test_acceptance_counters_render_and_read_back():
    # THE VERIFICATION GAP. All four counters reached the ledger and none reached the report, so
    # the primary criterion could not be certified from the artifact that certifies it.
    from mart_mcp.server import _blend_report_html, _blend_stat_line, _parse_report

    r = {
        "who": {"name": "richard"},
        "profile": {"taste_identity": "refined casual"},
        "looks": [],
        "looks_included": 0,
        "origins": {},
        "items": [{"title": "Todd Snyder Tee", "brand": "Todd Snyder", "price": "$98", "source": "toddsnyder.com"}],
        "standalone_diag": {
            "per_need": [
                {
                    "rejection_resolution": {
                        "fast fashion": {"brands_excluded": ["hm"], "resolved": True},
                        "trendy": {"brands_excluded": [], "resolved": True},
                    },
                    "taste_sourcing": {
                        "drop_resolution": {"fast fashion": {"matched": 2, "expanded_to": ["old navy"]}},
                        "floor_fired": False,
                        "demoted_terms": ["trendy"],
                    },
                },
                {
                    "rejection_resolution": {"vintage vibes": {"brands_excluded": [], "resolved": False}},
                    "taste_sourcing": {"drop_resolution": {}, "floor_fired": True, "demoted_terms": []},
                },
            ]
        },
    }
    line = _blend_stat_line(r)
    assert "fast fashion ✓" in line and "trendy ✓ demoted" in line
    assert "vintage vibes ✗ NOT ENFORCEABLE" in line  # the Problem 7 failure, on the face of it
    assert "1 need(s) emptied" in line

    parsed = _parse_report(_blend_report_html([r]))[0]
    assert any("NOT ENFORCEABLE" in x for x in parsed["rejections"])
    assert any("demoted" in x for x in parsed["rejections"])
    assert parsed["diag"] == []  # the rejection panel must not bleed into the 'why these brands' harvest


def test_reports_without_counters_still_parse():
    # Every report already on disk predates this panel; none may become unreadable.
    from mart_mcp.server import _blend_report_html, _parse_report

    r = {"who": {"name": "x"}, "profile": {}, "looks": [], "looks_included": 0, "origins": {}, "items": []}
    parsed = _parse_report(_blend_report_html([r]))[0]
    assert parsed["rejections"] == []


# ------------------------------------------------------------------------------------
# R3 Pass C (C1) — the SAME verification gap, one layer over. `short_reasons` and
# `backfilled` were computed, merged into standalone_meta and persisted since Pass C
# phase 1, and rendered nowhere: zero of the 158+ reports on disk carry either string.
# ------------------------------------------------------------------------------------


def _short_result(**meta):
    return {
        "who": {"name": "richard"},
        "profile": {},
        "looks": [],
        "looks_included": 0,
        "origins": {},
        "items": [],
        "standalone_meta": meta,
    }


def test_short_reasons_and_pool_depth_render_on_the_report_face():
    from mart_mcp.server import _blend_report_html, _short_line

    r = _short_result(
        short_reasons={"zero_need": 2, "pool_empty": 1, "rejection_short": 1, "brand_cap": 3},
        backfilled={"reserve": 1},
        coverage={
            "pool_empty": 1,
            "rejection_short": 1,
            "needs_at_pool_depth_le_1": 4,
            "garment_key_empty": 2,
            "garment_key_from_category": 3,
        },
    )
    line = _short_line(r)
    # Both halves of the split must be legible, not just their sum — that is the whole point.
    assert "pool empty 1" in line and "rejection short 1" in line
    assert "zero_need 2" in line and "brand_cap 3" in line
    assert "backfilled {reserve 1}" in line
    assert "needs at pool depth ≤1 4" in line
    assert "no garment key 2" in line and "garment key from category 3" in line

    html = _blend_report_html([r])
    assert "class='short'" in html
    assert "pool empty 1" in html  # reached the document, not just the helper


def test_a_clean_drop_still_renders_every_counter_as_an_explicit_zero():
    """CD's RUN 2 blocker. A counter suppressed at zero cannot be told apart from a counter that
    was never computed — and RUN 2 exists to read the pool_empty and garment_key rates across five
    drops, so a clean arm would have rendered NOTHING and looked exactly like a broken instrument.
    That is the Pass B failure mode in a new form."""
    from mart_mcp.server import _short_line

    clean = _short_result(
        short_reasons={},  # nothing went wrong — sparse attribution stays empty, correctly
        backfilled={},
        coverage={
            "pool_empty": 0,
            "rejection_short": 0,
            "needs_at_pool_depth_le_1": 0,
            "garment_key_empty": 0,
            "garment_key_from_category": 0,
        },
    )
    line = _short_line(clean)
    assert "pool empty 0" in line
    assert "rejection short 0" in line
    assert "no garment key 0" in line
    # A drop with nothing to report says so, rather than going quiet.
    assert "short {" not in line and "backfilled {" not in line


def test_a_report_predating_the_counters_renders_no_fabricated_zero():
    """The other half of the same honesty: key PRESENCE is the computed/not-computed signal, so a
    result carrying no `coverage` block must stay silent rather than invent zeros."""
    from mart_mcp.server import _short_line

    assert _short_line(_short_result()) == ""
    assert _short_line({"who": {}, "profile": {}}) == ""


def test_short_panel_does_not_break_report_parsing():
    # Same contract the rejection panel had to honour: `_parse_report` splits on the literal card
    # div and regexes the meta div, so nothing here may touch either opening tag.
    from mart_mcp.server import _blend_report_html, _parse_report

    r = _short_result(short_reasons={"pool_empty": 1}, garment_key_empty=1)
    r["items"] = [{"title": "A Tee", "brand": "B", "price": "$10", "source": "b.com"}]
    parsed = _parse_report(_blend_report_html([r]))[0]
    assert parsed["diag"] == []  # must not bleed into the 'why these brands' harvest
    assert parsed["rejections"] == []  # nor into the rejection panel
    assert len(parsed["items"]) == 1  # the card contract is intact
    # And it survives the round trip a reviewer actually makes — the summary line reads back.
    assert "pool_empty 1" in parsed["judge"]


@pytest.mark.asyncio
async def test_link_calls_distinguishes_off_from_empty():
    # The counter that caused the misread: 0 used to mean "off", "no key" OR "no tokens".
    from services.mart.harness.feed import build_feed

    def search_fn(query, brands, max_results, start, max_price=None):
        return [{"title": "Merino Crew", "brand": "Taylor Stitch", "source": "taylorstitch.com", "price": "$120"}]

    needs = [_spec()]
    off = await build_feed(needs, "raw_serpapi", search_fn=search_fn, with_taste=False, resolve_links=False)
    assert off["link_calls"] == 0
    assert off["links_enabled"] is False  # ...because resolution was never asked for
    assert off["tokened_items"] == 0  # ...and nothing carried a token anyway
