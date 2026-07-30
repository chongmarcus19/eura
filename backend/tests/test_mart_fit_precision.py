"""Offline tests for CD Pass D — taste-fit precision (board Problem 7).

Two real feed misses drove this, and each has a test below that fails on the
pre-Pass-D code path:

  1. Theo (old-money/tailored) queried "straight fit wool blend trousers charcoal grey"
     and the feed surfaced an A&F BAGGY trouser. Nothing in the pipeline compared the
     returned title's cut against the queried cut — the trend rules' exclude_terms only
     ever named the TIGHT side (skinny/slim), never the loose one.

  2. Dev (streetwear) had Puma in the tee brand OR-list and got a Puma x Hyrox
     (crossfit) tee. The brand ranker's `distinct` tie-break summed a brand's tag IDFs,
     so it rewarded BREADTH — and for a single-tag persona the tie-break IS the ranking.

No network, no LLM, no graph writes.
"""

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.fashion.brand_graph import get_brand_graph
from services.fashion.fit_vocab import (
    CUT_ORDER,
    contradicts_cut,
    cut_distance,
    cuts_in_text,
    looser_taste_cut,
    query_hint_for,
)
from services.mart.harness import mart_rules
from services.mart.harness.brand_gate import select_brands
from services.mart.harness.engine import run_spec_through_engine
from services.mart.harness.specs import ProductSpec

THEO = "clean old-money, tailored, neutral palette"
DEV = "streetwear, baggy fits, bold but intentional"


def setup_function(_):
    mart_rules.load_rules(force=True)


def _spec(category, query, taste, **constraints):
    return ProductSpec(
        spec_id="s",
        query=query,
        intent="vouched",
        category=category,
        constraints={"currency": "USD", **constraints},
        user_context={"gender": "men", "taste_identity": taste, "owned_brands": []},
    )


def _search_returning(rows):
    def fn(query, brands, max_results, start, max_price=None):
        return rows

    return fn


# --------------------------------------------------------------------------- #
# fit_vocab — the silhouette axis                                             #
# --------------------------------------------------------------------------- #


def test_cut_axis_is_ordered_tightest_to_loosest():
    assert CUT_ORDER.index("skinny") < CUT_ORDER.index("straight") < CUT_ORDER.index("wide")
    assert cut_distance("straight", "wide") == 2
    assert cut_distance("straight", "relaxed") == 1
    assert cut_distance("straight", "not_a_cut") is None


def test_title_cut_words_resolve_to_canonical_cuts():
    assert cuts_in_text("Men's Abercrombie & Fitch Baggy Trouser") == {"wide"}
    assert cuts_in_text("Wide Leg Pleated Trouser") == {"wide"}  # phrase beats bare 'wide'
    assert cuts_in_text("Relaxed Straight Leg Jean") == {"relaxed", "straight"}
    assert cuts_in_text("Charcoal Wool Trouser") == set()  # no cut named at all


def test_baggy_contradicts_straight_but_relaxed_does_not():
    assert contradicts_cut("Baggy Trouser", "straight")  # 2 steps -> the Theo miss
    assert contradicts_cut("Slim Fit Chino", "straight")  # symmetric: tight side too
    assert not contradicts_cut("Relaxed Fit Trouser", "straight")  # adjacent -> tolerated


def test_untagged_title_is_never_a_contradiction():
    # Most retailer titles omit the cut entirely. Reading silence as a mismatch would gut
    # the result set, so a title naming NO cut must always survive the guard.
    assert not contradicts_cut("Spier & Mackay Charcoal Wool Trouser", "straight")


def test_mixed_cut_title_survives_if_any_named_cut_matches():
    # 'Relaxed Straight Leg' IS an answer to a straight query. Requiring only ONE named cut
    # to contradict would drop the very item we asked for.
    assert not contradicts_cut("Relaxed Straight Leg Jean", "straight")
    assert contradicts_cut("Baggy Wide Leg Jean", "straight")  # every named cut is distant


def test_slim_straight_survives_a_straight_query():
    # The case that separates `all` from `any`, and the reason contradicts_cut uses `all`:
    # 'Slim Straight' is a real and extremely common retailer cut (Levi's 513). Under `any`,
    # the 'slim' token alone (2 steps from straight) would drop it — losing a literal
    # straight-leg jean from a straight-fit query.
    assert cuts_in_text("Levi's 513 Slim Straight Leg Jean") == {"slim", "straight"}
    assert not contradicts_cut("Levi's 513 Slim Straight Leg Jean", "straight")


def test_regular_is_not_a_cut_word():
    # 'Regular' is a SIZE word as often as a fit word; mapping it to `straight` would let a
    # stray "Regular 32x32" rescue a genuinely baggy title from the guard.
    assert cuts_in_text("Baggy Trouser Regular 32x32") == {"wide"}
    assert contradicts_cut("Baggy Trouser Regular 32x32", "straight")


def test_query_hint_maps_every_canonical_cut():
    # A positive re-steer needs a search phrase for whatever cut it lands on, so every cut on
    # the axis must have one — a new cut in CUT_ORDER without a phrase would silently steer nothing.
    assert query_hint_for("wide") == "wide leg"
    assert query_hint_for("relaxed") == "relaxed fit"
    assert all(query_hint_for(c) for c in CUT_ORDER)
    assert query_hint_for("not_a_cut") == ""


def test_looser_taste_cut_returns_only_a_single_looser_cut():
    # The re-steer is directional: a baggy taste re-points a straight default to `wide`...
    assert looser_taste_cut("streetwear, baggy fits", "straight") == "wide"
    assert looser_taste_cut("relaxed everyday fits", "straight") == "relaxed"  # one step, still looser
    # ...but a TIGHTER taste never re-steers toward a dated cut (the exclude_terms floor owns it),
    assert looser_taste_cut("skinny, slim, tight", "straight") is None
    # a taste naming NO cut or MORE THAN ONE is ambiguous -> no re-steer,
    assert looser_taste_cut("clean neutral palette", "straight") is None
    assert looser_taste_cut("sometimes slim, sometimes baggy", "straight") is None
    # and a non-canonical default can't be re-steered from.
    assert looser_taste_cut("baggy", "not_a_cut") is None


# --------------------------------------------------------------------------- #
# D1 — the taste override on query shaping                                     #
# --------------------------------------------------------------------------- #


def test_straight_fit_hint_still_applies_without_a_taste_signal():
    sq = mart_rules.shape_query("mens wool trousers", "trousers", "men")
    assert "straight fit" in sq.query.lower()
    assert sq.fit_default == "straight"
    assert sq.fit_suppressed == ()


def test_baggy_taste_resteers_the_hint_to_his_own_cut():
    # The men's trousers rule is scoped by {categories, gender} only, so before Pass D it
    # appended "straight fit" to a self-declared baggy-fits user's baggy query. Pass B does not
    # merely drop that steer — it re-points it to HIS cut (wide) so the guard is armed for him.
    sq = mart_rules.shape_query("mens baggy wool trousers", "trousers", "men", taste=DEV)
    assert "straight fit" not in sq.query.lower()
    assert "wide leg" in sq.query.lower()  # positive steer toward his silhouette
    assert sq.fit_default == "wide"  # -> the fit guard is armed to drop straight/slim for him
    assert "mens_chinos_default_straight_not_slim" in sq.fit_suppressed  # rule's OWN default overridden


def test_denim_baggy_taste_resteers_and_keeps_the_trend_floor():
    # The exact R1 miss (board Problem 3): the men's DENIM rule fired on Dev, its straight default
    # was suppressed by his baggy taste, and before Pass B that left fit_default=None -> the guard
    # never ran -> a Levi's 514 Straight survived. Now the default re-points to `wide`.
    sq = mart_rules.shape_query("mens jeans", "denim", "men", taste=DEV)
    assert sq.fit_default == "wide"
    assert "wide leg" in sq.query.lower()
    assert "straight fit" not in sq.query.lower()
    assert "mens_jeans_default_straight_not_skinny" in sq.applied  # the rule still FIRED, not skipped
    # CD review confirmation: the re-steer only touches fit_default/query_hint. The rule's
    # anti-skinny TREND floor (exclude_terms) is collected before the taste branch, so a
    # re-steered baggy query STILL excludes the dated tight cuts.
    assert "skinny" in sq.exclude_terms
    assert "slim" in sq.exclude_terms


def test_resteer_hint_is_not_duplicated_when_query_already_names_the_cut():
    # The re-steer feeds the positive hint into the same append loop as the rule hints, which
    # dedups against the query. A baggy user whose need query already says "wide leg" must not
    # get a polluted "wide leg ... wide leg" search string.
    sq = mart_rules.shape_query("mens wide leg jeans", "denim", "men", taste=DEV)
    assert sq.fit_default == "wide"
    assert sq.query.lower().count("wide leg") == 1


def test_ambiguous_taste_falls_back_to_plain_suppression():
    # Two contradicting cuts named -> looser_taste_cut returns None -> shape_query must fall through
    # to the pre-Pass-B behavior (fit_default None, no positive hint), NOT pick one arbitrarily.
    sq = mart_rules.shape_query("mens jeans", "denim", "men", taste="sometimes slim, sometimes baggy")
    assert sq.fit_default is None
    assert "wide leg" not in sq.query.lower()
    assert "mens_jeans_default_straight_not_skinny" in sq.fit_suppressed


def test_tighter_taste_does_not_resteer_toward_a_dated_cut():
    # A user asking for skinny still contradicts the straight default (so the rule's steer is
    # suppressed), but Pass B must NOT re-arm the guard toward skinny — the exclude_terms floor
    # owns the tight side. fit_default stays None, and no "skinny" hint is appended to the query.
    sq = mart_rules.shape_query("mens jeans", "denim", "men", taste="skinny, slim, tight fits")
    assert sq.fit_default is None
    assert "skinny" not in sq.query.lower()  # never a positive steer toward the dated cut
    assert "mens_jeans_default_straight_not_skinny" in sq.fit_suppressed
    assert "skinny" in sq.exclude_terms  # the floor still drops it post-fetch


def test_non_conflicting_taste_leaves_shaping_untouched():
    sq = mart_rules.shape_query("mens wool trousers", "trousers", "men", taste=THEO)
    assert "straight fit" in sq.query.lower()
    assert sq.fit_suppressed == ()


# --------------------------------------------------------------------------- #
# D1 — the guard, end to end through the real engine                           #
# --------------------------------------------------------------------------- #

_THEO_ROWS = [
    {
        "product_id": "1",
        "title": "Abercrombie & Fitch Baggy Trouser",
        "brand": "Abercrombie & Fitch",
        "price": "$59.97",
        "source": "Abercrombie & Fitch",
        "product_url": "https://abercrombie.com/a",
    },
    {
        "product_id": "2",
        "title": "Bonobos Straight Fit Wool Trouser Charcoal",
        "brand": "Bonobos",
        "price": "$129.00",
        "source": "Bonobos",
        "product_url": "https://bonobos.com/b",
    },
    {
        "product_id": "3",
        "title": "Spier & Mackay Charcoal Wool Trouser",
        "brand": "Spier & Mackay",
        "price": "$98.00",
        "source": "Spier & Mackay",
        "product_url": "https://spiermackay.com/c",
    },
    {
        "product_id": "4",
        "title": "J.Crew Wide Leg Pleated Trouser",
        "brand": "J.Crew",
        "price": "$118.00",
        "source": "J.Crew",
        "product_url": "https://jcrew.com/d",
    },
    {
        "product_id": "5",
        "title": "Abercrombie Relaxed Straight Leg Trouser",
        "brand": "Abercrombie & Fitch",
        "price": "$70.00",
        "source": "Abercrombie & Fitch",
        "product_url": "https://abercrombie.com/e",
    },
]


def _titles(products):
    return [p.title for p in products]


def test_fit_guard_drops_the_baggy_trouser_from_a_straight_query():
    counters = {}
    out = run_spec_through_engine(
        _spec("trousers", "straight fit wool blend trousers charcoal grey", THEO, budget_max=150),
        "brand_gate_filtered",
        _search_returning(_THEO_ROWS),
        counters=counters,
    )
    titles = _titles(out)
    assert "Abercrombie & Fitch Baggy Trouser" not in titles
    assert "J.Crew Wide Leg Pleated Trouser" not in titles
    # the straight, the untagged, and the relaxed-straight all survive
    assert "Bonobos Straight Fit Wool Trouser Charcoal" in titles
    assert "Spier & Mackay Charcoal Wool Trouser" in titles
    assert "Abercrombie Relaxed Straight Leg Trouser" in titles
    assert counters["fit_guard"]["fit_default"] == "straight"


def test_rollback_config_reproduces_the_original_miss():
    # brand_gate_filtered_nofitguard is the measurement baseline: it must still surface the
    # baggy trouser, or the guard's lift can't be attributed.
    out = run_spec_through_engine(
        _spec("trousers", "straight fit wool blend trousers charcoal grey", THEO, budget_max=150),
        "brand_gate_filtered_nofitguard",
        _search_returning(_THEO_ROWS),
    )
    assert "Abercrombie & Fitch Baggy Trouser" in _titles(out)


def test_fit_guard_is_rearmed_to_wide_for_a_baggy_taste_user():
    # Pass B: his baggy taste re-arms the guard to `wide` (was: disarmed to None). His own baggy /
    # wide / relaxed results are all within one step of wide, so the guard runs but drops nothing.
    counters = {}
    rows = [
        {
            "product_id": "1",
            "title": "Needles Baggy Track Trouser",
            "brand": "Needles",
            "price": "$140.00",
            "source": "Needles",
            "product_url": "https://needles.com/a",
        },
        {
            "product_id": "2",
            "title": "Carhartt WIP Wide Leg Trouser",
            "brand": "Carhartt WIP",
            "price": "$110.00",
            "source": "Carhartt WIP",
            "product_url": "https://carhartt-wip.com/b",
        },
        {
            "product_id": "3",
            "title": "Stussy Relaxed Trouser",
            "brand": "Stussy",
            "price": "$120.00",
            "source": "Stussy",
            "product_url": "https://stussy.com/d",
        },
    ]
    out = run_spec_through_engine(
        _spec("trousers", "baggy wool trousers", DEV, budget_max=150),
        "brand_gate_filtered",
        _search_returning(rows),
        counters=counters,
    )
    assert counters["fit_guard"]["fit_default"] == "wide"  # armed toward HIS cut
    assert counters["fit_guard"]["dropped"] == 0  # all three are within one step of wide
    assert "Needles Baggy Track Trouser" in _titles(out)
    q = counters["queries"][0]["query"].lower()
    assert "straight fit" not in q and "wide leg" in q  # steered to his cut, not the default


_DEV_DENIM_ROWS = [
    {
        "product_id": "1",
        "title": "Levi's 514 Straight Fit Jeans",
        "brand": "Levi's",
        "price": "$69.50",
        "source": "Levi's",
        "product_url": "https://levi.com/a",
    },
    {
        "product_id": "2",
        "title": "Levi's 568 Loose Straight Jeans",
        "brand": "Levi's",
        "price": "$79.50",
        "source": "Levi's",
        "product_url": "https://levi.com/b",
    },
    {
        "product_id": "3",
        "title": "Empyre Baggy Loose Fit Jeans",
        "brand": "Empyre",
        "price": "$54.95",
        "source": "Zumiez",
        "product_url": "https://zumiez.com/c",
    },
    {
        "product_id": "4",
        "title": "Levi's Stay Loose Denim",
        "brand": "Levi's",
        "price": "$98.00",
        "source": "Levi's",
        "product_url": "https://levi.com/d",
    },
]


def test_fit_guard_drops_the_straight_jean_for_a_baggy_denim_query():
    # The whole point of Pass B, end to end: a straight jean must not survive Dev's baggy denim
    # feed. `Levi's 514 Straight` is 2 steps from `wide` -> dropped; the loose/baggy jeans (one
    # step or zero) survive.
    counters = {}
    out = run_spec_through_engine(
        _spec("denim", "mens jeans", DEV, budget_max=150),
        "brand_gate_filtered",
        _search_returning(_DEV_DENIM_ROWS),
        counters=counters,
    )
    titles = _titles(out)
    assert "Levi's 514 Straight Fit Jeans" not in titles  # the R1 miss, now caught
    assert "Empyre Baggy Loose Fit Jeans" in titles
    assert "Levi's Stay Loose Denim" in titles
    assert "Levi's 568 Loose Straight Jeans" in titles  # loose+straight, nearest reading is loose
    assert counters["fit_guard"]["fit_default"] == "wide"
    assert "Levi's 514 Straight Fit Jeans" in counters["fit_guard"]["dropped_titles"]


def test_fit_guard_never_empties_a_slot():
    # Every result contradicts the queried cut. The backfill floor must still return items —
    # a precision guard that empties the slot is worse than the imprecision.
    rows = [
        {
            "product_id": str(i),
            "title": f"Baggy Trouser {i}",
            "brand": "B",
            "price": "$50.00",
            "source": "B",
            "product_url": f"https://b.com/{i}",
        }
        for i in range(5)
    ]
    out = run_spec_through_engine(
        _spec("trousers", "straight fit trousers", THEO, budget_max=150),
        "brand_gate_filtered",
        _search_returning(rows),
    )
    assert len(out) >= 3


# --------------------------------------------------------------------------- #
# D0 — instrumentation                                                         #
# --------------------------------------------------------------------------- #


async def _feed_rows(diagnostics):
    from services.mart.harness.feed import build_feed

    needs = [_spec("trousers", "straight fit wool blend trousers charcoal grey", THEO, budget_max=150)]
    out = await build_feed(
        needs,
        "brand_gate_filtered",
        search_fn=_search_returning(_THEO_ROWS),
        with_taste=False,
        resolve_links=False,
        diagnostics=diagnostics,
    )
    return out["per_need"][0]


def test_per_candidate_diagnostics_are_off_by_default():
    # `per_need` is not a throwaway report structure: it rides standalone_diag into
    # Mart.state["ledger"]["feed"], which prod persists to users.mart_state and hydrates on every
    # feed open. The unbounded per-candidate array must not land in that column by default.
    row = asyncio.run(_feed_rows(diagnostics=False))
    assert "candidates" not in row
    assert "stage_drops" not in row
    # the cheap, bounded scalars are still there
    assert row["fit_default"] == "straight"
    assert row["floors"]["fit_guard"] == 2  # the drop COUNT always survives


def test_per_candidate_diagnostics_when_requested():
    row = asyncio.run(_feed_rows(diagnostics=True))
    titles = [c["title"] for c in row["candidates"]]
    assert "Bonobos Straight Fit Wool Trouser Charcoal" in titles
    assert sum(1 for c in row["candidates"] if c["picked"]) == 1
    assert "Abercrombie & Fitch Baggy Trouser" in row["stage_drops"]["fit_guard"]


def test_stage_counters_carry_the_dropped_titles():
    counters = {}
    run_spec_through_engine(
        _spec("trousers", "straight fit wool blend trousers charcoal grey", THEO, budget_max=150),
        "brand_gate_filtered",
        _search_returning(_THEO_ROWS),
        counters=counters,
    )
    guard = counters["fit_guard"]
    assert guard["before"] == 5 and guard["after"] == 3 and guard["dropped"] == 2
    # The count alone can't tell you WHICH item survived — that's the whole point of D0.
    assert set(guard["dropped_titles"]) == {
        "Abercrombie & Fitch Baggy Trouser",
        "J.Crew Wide Leg Pleated Trouser",
    }


# --------------------------------------------------------------------------- #
# D2 — lane purity in the brand ranker                                         #
# --------------------------------------------------------------------------- #


def test_breadth_no_longer_beats_lane_purity():
    graph = get_brand_graph()
    spec = _spec("tees", "heavyweight boxy tee", DEV)
    before, _ = select_brands(spec, graph)
    after, _ = select_brands(spec, graph, lane_purity=True)
    # A broad athletic/casual/streetwear brand tops the un-pure list on breadth of match, but
    # lane_purity removes it — breadth of taste_directions shouldn't beat brands that sit squarely
    # in the persona's lane. sporty_and_rich was this test's original #1 example until board id 52
    # corrected its taste_directions (dropped minimalist+prep, the over-breadth this feature guards
    # against); champion now tops `before` the same way. Both are still removed by lane_purity.
    assert before[0] == "champion"
    assert "champion" not in after
    assert "sporty_and_rich" in before and "sporty_and_rich" not in after
    # Puma (athletic + streetwear) is what returned the Hyrox crossfit collab.
    assert "puma" in before and "puma" not in after


def test_lane_purity_does_not_promote_a_brand_that_matches_less_of_the_lane():
    # Fit stays the PRIMARY key — purity only breaks its ties. Theo resolves to
    # {classic, prep}; a brand matching both must outrank one matching only `classic`,
    # however pure the latter is.
    graph = get_brand_graph()
    ranked = select_brands(_spec("trousers", "wool trousers", THEO), graph, lane_purity=True)[1]["ranked"]
    fits = [r["fit"] for r in ranked]
    assert fits == sorted(fits, reverse=True)
    assert ranked[0]["brand"] == "spier_mackay"  # classic+prep, purity 1.0
    assert ranked[0]["purity"] == 1.0


def test_zero_fit_brands_are_floored_not_starved():
    graph = get_brand_graph()
    # Dev's streetwear knitwear lane has exactly ONE on-lane brand in the graph. A strict
    # zero-fit cut would leave a 1-brand OR-filter, which retrieves almost nothing and then
    # burns a second SerpAPI call on the open-web requery.
    selected, debug = select_brands(_spec("knitwear", "heavy knit", DEV), graph, lane_purity=True)
    assert len(selected) >= 3
    assert debug["eliminated_by_zero_fit"]  # the rest of the zero-fit pool was still cut


def test_lane_purity_off_by_default_keeps_selection_byte_identical():
    graph = get_brand_graph()
    for taste in (THEO, DEV):
        for category in ("tees", "trousers", "knitwear", "denim"):
            spec = _spec(category, "x", taste)
            assert select_brands(spec, graph)[0] == select_brands(spec, graph, lane_purity=False)[0]


# --------------------------------------------------------------------------- #
# Seams the Pass D diff introduced that the cases above don't reach            #
# --------------------------------------------------------------------------- #

_NEEDS_JSON = (
    '[{"category": "trousers", "query": "straight fit wool trousers", "intent": "vouched", '
    '"origin": "affinity", "rationale": "him"}]'
)


async def _blend(diagnostics):
    from services.mart.harness.feed_blend import build_blended_feed

    async def _completer(_prompt):
        return _NEEDS_JSON

    return await build_blended_feed(
        {"gender": "men", "taste_identity": THEO, "owns": [], "preferences": [], "rejections": []},
        None,
        standalone_count=1,
        config="brand_gate_filtered",
        with_taste=False,
        resolve_links=False,
        use_vision=False,
        search_fn=_search_returning(_THEO_ROWS),
        need_completer=_completer,
        diagnostics=diagnostics,
    )


def test_persisted_blend_carries_no_per_candidate_diagnostics():
    # The seam that matters: `standalone_diag.per_need` rides into Mart.state["ledger"]["feed"],
    # which prod writes to users.mart_state and hydrates on every feed open. build_feed's default
    # is not enough — build_blended_feed must not silently turn diagnostics on.
    rows = asyncio.run(_blend(diagnostics=False))["standalone_diag"]["per_need"]
    assert rows and all("candidates" not in r and "stage_drops" not in r for r in rows)


def test_blended_feed_forwards_the_diagnostics_flag():
    rows = asyncio.run(_blend(diagnostics=True))["standalone_diag"]["per_need"]
    assert rows and all("candidates" in r for r in rows)


def test_stage_counter_attributes_drops_across_a_reordering_stage():
    # `_apply_source_quality` DROPS junk resale and then RE-SORTS what remains, so `after` is
    # neither a prefix nor a positional subsequence of `before`. Attribution has to key on the
    # Product objects; a positional before/after diff would name the wrong title.
    from services.mart.harness.engine import Product, _apply_source_quality, _stage_counter

    before = [
        Product.from_raw(
            {"product_id": str(i), "title": t, "brand": "X", "price": "$40", "source": s, "product_url": u}
        )
        for i, (t, s, u) in enumerate(
            [
                ("Clean Tee A", "Noah", "https://noah.com/a"),
                ("Marketplace Tee", "Amazon", "https://amazon.com/b"),
                ("Clean Tee B", "Stussy", "https://stussy.com/c"),
                ("Resale Tee", "Poshmark", "https://poshmark.com/d"),
            ]
        )
    ]
    after = _apply_source_quality(before)
    # the stage really does reorder (the marketplace item sinks below the clean ones)...
    assert [p.title for p in after] == ["Clean Tee A", "Clean Tee B", "Marketplace Tee"]
    # ...and the counter still names the one item that was actually dropped.
    assert _stage_counter(before, after) == {
        "before": 4,
        "after": 3,
        "dropped": 1,
        "dropped_titles": ["Resale Tee"],
    }


def test_shape_query_tolerates_a_null_taste():
    # need_generator builds user_context["taste_identity"] from profile.get("taste_identity", ""),
    # so a profile row with a NULL taste hands `None` straight into the regex path.
    sq = mart_rules.shape_query("mens wool trousers", "trousers", "men", taste=None)
    assert "straight fit" in sq.query.lower()
    assert sq.fit_suppressed == ()


def test_engine_survives_a_null_taste_identity():
    spec = ProductSpec(
        spec_id="s",
        query="wool trousers",
        intent="vouched",
        category="trousers",
        constraints={"currency": "USD"},
        user_context={"gender": "men", "taste_identity": None, "owned_brands": []},
    )
    out = run_spec_through_engine(spec, "brand_gate_filtered", _search_returning(_THEO_ROWS))
    assert out  # no crash, and the guard still ran off the rule's straight default
    assert "Abercrombie & Fitch Baggy Trouser" not in _titles(out)


def test_resolve_config_accepts_the_new_flags_from_a_dict():
    from services.mart.harness.engine import resolve_config

    cfg = resolve_config({"name": "custom", "fit_guard": True, "lane_purity": True})
    assert cfg.fit_guard and cfg.lane_purity
    assert cfg.describe()["fit_guard"] is True


def test_chained_knowledge_and_fit_floors_never_empty_the_slot():
    # knowledge_filter drops the slim ones (trend rule) and backfills; fit_guard then drops the
    # baggy ones and backfills. Two floors in a row, each with its own min_results, must not
    # interact into an empty result.
    rows = [
        {
            "product_id": "1",
            "title": "Slim Fit Trouser",
            "brand": "B",
            "price": "$50",
            "source": "B",
            "product_url": "https://b.com/1",
        },
        {
            "product_id": "2",
            "title": "Skinny Trouser",
            "brand": "B",
            "price": "$50",
            "source": "B",
            "product_url": "https://b.com/2",
        },
        {
            "product_id": "3",
            "title": "Baggy Trouser",
            "brand": "B",
            "price": "$50",
            "source": "B",
            "product_url": "https://b.com/3",
        },
        {
            "product_id": "4",
            "title": "Wide Leg Trouser",
            "brand": "B",
            "price": "$50",
            "source": "B",
            "product_url": "https://b.com/4",
        },
    ]
    out = run_spec_through_engine(
        _spec("trousers", "straight fit trousers", THEO, budget_max=150),
        "brand_gate_filtered",
        _search_returning(rows),
    )
    assert len(out) >= 3
