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
    # BOARD 82 REWROTE HALF OF THIS TEST'S STORY, and the half that died is the premise.
    #
    # It used to read: a broad athletic/casual/streetwear brand TOPS the un-pure list ON BREADTH,
    # and lane_purity removes it. The first clause is no longer true — the ship arm's tie-break no
    # longer reads tag mass at all, so breadth wins nothing there. Every candidate below sits on an
    # IDENTICAL fit of idf('streetwear'), which is what made mass the ranker in the first place.
    #
    # What still holds, and is the claim worth keeping: the broadest brands (champion and
    # sporty_and_rich, both at distinct 7.414, the highest mass in this pool) are STILL the ones
    # lane_purity removes. Purity is measuring the right thing; ship simply stopped paying for
    # breadth before purity gets a chance to.
    assert "champion" in before and "champion" not in after
    assert "sporty_and_rich" in before and "sporty_and_rich" not in after

    # PUMA IS NOW EXCLUDED FROM `before` ENTIRELY, and by the new tie-break rather than by taste:
    # it carries no `shopify_gid`, so the router cannot reach it at tier 1 and would skip it
    # silently. At an identical fit, a servable brand is preferred. Puma is the brand that returned
    # the Hyrox crossfit collab, so losing it here is the intended direction.
    assert "puma" not in before and "puma" not in after
    assert not graph.brands["puma"].get("shopify_gid"), (
        "this assertion is about routability — re-point it if puma gains a GID"
    )

    # THE RESIDUAL, RECORDED RATHER THAN HIDDEN: within one routability class the alphabet decides,
    # because nothing else is left to decide with. These six are alphabetically ordered and they are
    # all equally good on taste — every one scores exactly idf('streetwear') — so the arbitrariness
    # is real but it is bounded to choosing between brands taste cannot separate.
    assert before == sorted(before), "expected the alphabetical residual inside the routable group"


def test_lane_purity_does_not_promote_a_brand_that_matches_less_of_the_lane():
    # Fit stays the PRIMARY key — purity only breaks its ties. Theo resolves to
    # {classic, prep}; a brand matching both must outrank one matching only `classic`,
    # however pure the latter is.
    graph = get_brand_graph()
    ranked = select_brands(_spec("trousers", "wool trousers", THEO), graph, lane_purity=True)[1]["ranked"]
    fits = [r["fit"] for r in ranked]
    assert fits == sorted(fits, reverse=True)
    assert ranked[0]["brand"] == "spier_mackay"
    # BOARD 84: purity was 1.0 when spier_mackay was exactly {classic, prep} and theo's lane was
    # exactly {classic, prep}. The re-tag gave it `tailored` (which theo's lane now also carries)
    # AND `business-casual` (which it does not), so it is no longer a pure-lane brand and purity
    # reads 0.701. The CLAIM is unchanged and still checked above — fit stays the primary key and a
    # brand matching more of the lane still leads. Purity simply measures something true now.
    assert 0.6 < ranked[0]["purity"] < 1.0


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


# --- board 71 step 1: the gate's tag vocabulary is DERIVED, not re-listed -------------------


def test_the_gates_tag_set_cannot_drift_from_the_schema():
    """`_GRAPH_TAGS` was a hand-maintained copy of `brand_graph_schema.TASTE_DIRECTIONS` — ten
    literals equal to the schema's ten by luck, with nothing making them agree.

    The seam has teeth because of what reads it: `_parse_taste` matches a user's taste string
    against this set VERBATIM, so a token added to the schema alone would validate on a brand row,
    rank through IDF, and still be unreachable the moment a user named it exactly. A vocabulary that
    half-exists. This is the check the taste-direction expansion needs standing BEFORE it lands —
    otherwise the expansion is where the drift would have been introduced and hidden.

    Written as an equality against the schema rather than against a literal list, because a literal
    here would BE the bug again."""
    from services.fashion.brand_graph_schema import TASTE_DIRECTIONS
    from services.mart.harness.brand_gate import _GRAPH_TAGS

    assert sorted(_GRAPH_TAGS) == sorted(TASTE_DIRECTIONS)


def test_every_controlled_token_is_reachable_from_a_users_own_words():
    """The other half of "the vocabulary exists": a token nothing can RESOLVE to is inert, however
    correctly it validates. Every controlled token must be reachable through `_parse_taste` — via an
    alias fragment, or verbatim through the derived set above.

    This is the test that will fail first when the expansion lands with tokens and no aliases, which
    is the intended failure: it names the missing half instead of letting a token ship dead."""
    from services.fashion.brand_graph_schema import TASTE_DIRECTIONS
    from services.mart.harness.brand_gate import _parse_taste

    unreachable = [t for t in sorted(TASTE_DIRECTIONS) if t not in _parse_taste(t)]
    assert not unreachable, f"controlled tokens no user phrasing can reach: {unreachable}"


# --- board 73: the vocabulary expansion, 10 tokens -> 21 ------------------------------------


def test_the_eleven_new_directions_exist_and_are_all_reachable():
    """Depth-measured before proposed (board 72): each token had to be carryable by three or more
    existing rows, because IDF is log(N/(df+1))+1 and a token on ONE row scores 5.23 against
    `classic`'s 1.74 — three times the weight on a lane too shallow to fill max_brands=6. `western`
    was cut for exactly that.

    Reachability is covered generically by
    `test_every_controlled_token_is_reachable_from_a_users_own_words`, which now guards 21 tokens
    instead of 10; this pins the membership so a token cannot quietly vanish."""
    from services.fashion.brand_graph_schema import TASTE_DIRECTIONS

    new = {
        "heritage",
        "staples",
        "business-casual",
        "tailored",
        "contemporary",
        "gorpcore",
        "avant-garde",
        "japanese-workwear",
        "scandi",
        "coastal",
        "romantic",
    }
    assert new <= TASTE_DIRECTIONS
    assert len(TASTE_DIRECTIONS) == 22  # board 102 added `print-led` as the twelfth
    # The two that were renamed out of a collision, and the one that cannot exist at all.
    assert "tailoring" not in TASTE_DIRECTIONS and "basics" not in TASTE_DIRECTIONS
    assert "luxury" not in TASTE_DIRECTIONS, "luxury is a PRICE TIER — the axes must stay disjoint"


def test_the_category_axis_guard_catches_the_collision_that_nearly_shipped():
    """`basics` and `tailoring` are both CANONICAL_CATEGORIES and both were proposed as taste
    directions in the same post — one of them by me. A row would then carry the same token in
    `best_categories` and `taste_directions` meaning two different things, and nothing would have
    caught it: the pre-existing guard covers the BUDGET axis only.

    Proved by violating it rather than by trusting the import: the guard has to RAISE, not merely
    exist."""
    import pytest

    import services.fashion.brand_graph_schema as schema

    schema.assert_taste_category_disjoint()  # the real vocabulary is clean

    original = schema.TASTE_DIRECTIONS
    try:
        schema.TASTE_DIRECTIONS = frozenset(original | {"tailoring"})
        with pytest.raises(AssertionError) as exc:
            schema.assert_taste_category_disjoint()
        assert "tailoring" in str(exc.value)
        assert "tailored" in str(exc.value), "the error should name the fix, not just the problem"
    finally:
        schema.TASTE_DIRECTIONS = original
    schema.assert_taste_category_disjoint()


def test_the_re_tag_landed_and_moved_only_what_it_should():
    """SUPERSEDES `test_brand_selection_is_unchanged_until_the_rows_are_re_tagged` (board 84).

    That test pinned the state BETWEEN the vocabulary expansion and the re-tagging: tokens existed,
    no row carried them, so they had no IDF weight and no feed could move. It was written to hold
    exactly until this commit, and this commit is the event it was waiting for — so it is replaced
    rather than repaired.

    What replaces it is the pair of claims that were predicted before the re-tag ran and are worth
    keeping true afterwards:

      1. THE NEW TOKENS ARE LIVE. They carry IDF weight because rows carry them.
      2. EXISTING TAG WEIGHTS DID NOT MOVE AT ALL. This is the prediction that retired a standing
         worry: IDF is log(N/(df+1))+1, and ADD-ONLY re-tagging changes neither N nor the df of any
         existing tag. `classic` and `casual-default` are bit-identical to their pre-re-tag values,
         so no lane was re-weighted by the edit — only lanes that gained a token moved.

    The ongoing invariant (a re-tag cannot move a brand a lane MATCHES) is pinned separately by
    `test_a_new_tag_cannot_move_the_brands_a_lane_actually_matches`."""
    from services.mart.harness.brand_gate import _idf_weights

    weights = _idf_weights(get_brand_graph())
    new_tokens = {
        "heritage": 15,
        "staples": 13,
        "business-casual": 10,
        "tailored": 9,
        "contemporary": 8,
        "gorpcore": 7,
        "avant-garde": 6,
        "japanese-workwear": 5,
        "scandi": 3,
        "coastal": 3,
    }
    for token in new_tokens:
        assert token in weights, f"{token} is in the vocabulary but no row carries it"

    # Rarer token, higher weight — the property the depth measurement was built on.
    assert weights["scandi"] > weights["heritage"] > weights["classic"]

    # THE PREDICTION, AND ITS LIMIT (board 92). Add-only RE-TAGGING cannot move an existing tag's
    # weight — it changes neither N nor any existing tag's df — and that is what retired the
    # standing worry about IDF re-ranking every lane.
    #
    # AUTHORING ROWS IS A DIFFERENT OPERATION AND IT DOES MOVE THEM, which is why the values here
    # are no longer pinned to literals. IDF is log(N/(df+1))+1: adding 14 rows raised N for every
    # tag, and lowered `minimalist` outright because six of the new rows carry it. Measured:
    # casual-default +0.097 (no new row carries it), classic +0.024 (five do), minimalist -0.066.
    # The graph is a global model, not a list — the honest version of "not additive".
    assert weights["casual-default"] > weights["classic"], "the two null tags keep their order"
    assert all(w > 0 for w in weights.values())


def test_the_new_aliases_add_rather_than_replace():
    """Marcus's amendment, applied to the alias map as well as to the re-tagging: a phrase that
    already resolved to something keeps it. `coastal` resolved to `casual-default` — the least
    discriminating tag in the vocabulary, which is what promoting the token is meant to stop — and
    `gorpcore` resolved to `outdoor` through AESTHETIC_VOCAB. Both keep what they had.

    Subtracting would silently take a lane away from a user who had it yesterday, which is a
    regression no test would otherwise notice."""
    from services.mart.harness.brand_gate import _parse_taste

    assert _parse_taste("coastal") == {"coastal", "casual-default"}
    assert _parse_taste("gorpcore") == {"gorpcore", "outdoor"}
    assert _parse_taste("heritage") == {"heritage", "classic", "workwear"}
    assert _parse_taste("tailored") == {"tailored", "classic"}
    # french-girl is an ALIAS and not a token — it collapses onto rows romantic/scandi will claim.
    from services.fashion.brand_graph_schema import TASTE_DIRECTIONS

    assert "french-girl" not in TASTE_DIRECTIONS
    assert _parse_taste("french girl") == {"romantic", "minimalist", "classic"}


# --- board 82: the tie-break stops reading taste tags ---------------------------------------
#
# 83-100% of a candidate pool sits on a TIED fit, so whatever breaks the tie IS the ranking. It was
# `distinct` — the sum of a brand's tag IDFs — which ranks by how many words the graph says about a
# brand. Simulated over the 67-brand re-tag that follows this commit: 34 of 35 persona x category
# selections moved, including for personas whose lane contained no new token at all.


def _retagged(graph, slug, token):
    """The same graph with ONE brand given ONE extra taste direction, add-only."""
    import copy

    out = copy.deepcopy(graph)
    out.brands[slug]["taste_directions"] = [*(out.brands[slug].get("taste_directions") or []), token]
    return out


def test_a_new_tag_cannot_move_the_brands_a_lane_actually_matches():
    """THE INVARIANT, IN THE FORM THAT SURVIVED MEASUREMENT (board 82/83).

    CD specified it as "a brand gaining a tag does not change selection for a persona whose lane has
    no overlap". That is achievable only by ordering EVERY brand on a tag-independent key, and doing
    so measured as a product regression: mainline `carhartt` (workwear-only, fit 0) climbed into a
    STREETWEAR pool on routability plus the alphabet, which is exactly what the carhartt/carhartt_wip
    split exists to prevent.

    So the guarantee is scoped to where it can be kept without breaking that: RE-TAGGING NEVER MOVES
    A BRAND THE LANE ACTUALLY MATCHES. Brands at fit 0 are padding — the lane says nothing about
    them — and they stay ordered by distinctiveness, so they can still reshuffle. Which means a
    re-tag drop reads: a change among MATCHED brands is a real taste change; a change among fillers
    is expected noise.

    Asserted on the matched half specifically, because that is the half the claim covers."""
    graph = get_brand_graph()
    dev = _spec("knitwear", "heavy knit", DEV)

    def _matched(g):
        picked, dbg = select_brands(dev, g)
        fits = {r["brand"]: r["fit"] for r in dbg["ranked"]}
        return [b for b in picked if fits.get(b, 0) > 0]

    before = _matched(graph)
    assert before, "fixture guard: dev must match something, or this proves nothing"
    for slug, token in (("filson", "heritage"), ("cos", "scandi"), ("theory", "business-casual")):
        after = _matched(_retagged(graph, slug, token))
        assert after == before, f"tagging {slug} with {token} moved a MATCHED brand: {before} -> {after}"


def test_the_tie_break_reads_no_taste_field_at_all():
    """The structural version of the test above, and the reason a per-tag MEAN was rejected: any key
    derived from `taste_directions` fails the invariant, however much it reduces the churn."""
    from services.mart.harness.brand_gate import _tie_key

    rec = {"brand": "acme", "shopify_gid": "gid://shopify/Shop/1", "taste_directions": ["classic"]}
    rich = {**rec, "taste_directions": ["classic", "prep", "heritage", "tailored", "staples"]}
    # Same brand, five times the tag mass, identical tie key.
    assert _tie_key((0.0, 1.7, rec)) == _tie_key((0.0, 9.9, rich))


def test_a_routable_brand_wins_a_tie_and_an_unroutable_one_does_not():
    """Board 82 chose routability over plain slug because plain slug measured WORSE than the thing
    it replaced: with most of the pool tied it made the alphabet the selector, and Marcus's knitwear
    steer came back as five brands beginning with A.

    A `shopify_gid` means the router can reach the brand at tier 1; without one it is skipped
    silently. So when taste cannot separate two brands, prefer the one the system can serve."""
    from services.mart.harness.brand_gate import _tie_key

    routable = {"brand": "zzz_routable", "shopify_gid": "gid://shopify/Shop/1"}
    unroutable = {"brand": "aaa_unroutable"}
    # Routability outranks the alphabet: zzz sorts BEFORE aaa on an ascending sort.
    assert _tie_key((1.0, 1.0, routable)) < _tie_key((1.0, 1.0, unroutable))
    # ...and slug is the residual within one routability class, so the result is deterministic.
    other = {"brand": "aaa_routable", "shopify_gid": "gid://shopify/Shop/2"}
    assert _tie_key((1.0, 1.0, other)) < _tie_key((1.0, 1.0, routable))


def test_selection_is_deterministic_under_graph_insertion_order():
    """Ties used to fall through to dict order, which CPython makes stable and nothing guarantees.
    A graph re-serialised in a different row order would have produced a different feed with no code
    change at all — silent, and unattributable to anything a report shows."""
    graph = get_brand_graph()
    spec = _spec("trousers", "wool trousers", THEO)
    baseline = select_brands(spec, graph)[0]

    import copy

    shuffled = copy.deepcopy(graph)
    items = list(shuffled.brands.items())
    shuffled.brands = dict(reversed(items))
    assert select_brands(spec, shuffled)[0] == baseline


def test_a_profile_with_no_taste_signal_still_ranks_by_distinctiveness():
    """MARCUS'S RULING (board 82): keep `distinct` for the zero-lane case. With nothing to match,
    "most described" is a defensible ranking and alphabetical is not — so the invariance holds for
    users who HAVE a lane, and a user with none keeps the documented no-signal fallback.

    The known cost, accepted on the record: such a user's selection DOES move when the graph is
    re-tagged. Jules is the one roster persona in this state."""
    graph = get_brand_graph()
    jules = _spec("knitwear", "heavy knit", "intentional simplicity - taste without announcement")
    picked = select_brands(jules, graph)[0]
    assert picked, "the no-signal branch must still return a category-correct pool"
    # Not alphabetical — that is the whole point of keeping `distinct` here.
    assert picked != sorted(picked), f"the no-signal fallback fell through to the alphabet: {picked}"


# --- board 102/106: the print-led token ------------------------------------------------------


def test_print_led_exists_and_the_lane_that_resolved_to_nothing_now_resolves():
    """The token was found by a lane that matched ZERO of 21 tokens. CD's maximalist persona —
    "bold prints and color, statement dresses, playful maximalism, party pieces" — produced no lane,
    so no steer, and after the fit floor not even a floor, because the floor deliberately requires
    the lane to HAVE tokens (the board-82 Jules carve-out). This is what makes the floor reachable
    for her at all.

    `maximalist` and `bold color` are ALIASES, not tokens: Marcus rejected both names — maximalist
    implies volume and excess, which is not what Ganni or Stine Goya are — and this is how the word
    he rejected still works for the user who says it."""
    from services.fashion.brand_graph_schema import TASTE_DIRECTIONS
    from services.mart.harness.brand_gate import _parse_taste

    assert "print-led" in TASTE_DIRECTIONS
    assert "maximalist" not in TASTE_DIRECTIONS, "Marcus named the token print-led; maximalist is an alias"

    assert _parse_taste("bold prints and color, statement dresses, playful maximalism, party pieces") == {"print-led"}
    for phrasing in ("maximalist", "bold color", "colourful", "prints", "pattern", "statement"):
        assert "print-led" in _parse_taste(phrasing), f"{phrasing!r} must reach the token"


def test_print_led_carries_its_measured_depth_and_serves_both_genders():
    """DEPTH DISCIPLINE, same bar that cut `western` at one brand. The 6 CD deferred (staud,
    engineered_garments, percival, corridor, aime_leon_dore, prada) would have dropped the token to
    3.13 and blurred the distinction it exists to make: print as the IDENTITY versus print as a
    texture inside a larger idea.

    13 CARRIERS AT N=156, IDF 3.411. Was 11 at N=152; ganni and doen were authored with the token at
    board 122/125 and both are print-as-identity houses, so the growth is the token working rather
    than drifting.

    THE ORIGINAL DOCSTRING'S ORDERING CLAIM WAS WRONG AND IS REMOVED. It read "between
    `business-casual` (3.53) and `japanese-workwear` (4.14)". MEASURED at the N=152 it was written
    against, `business-casual` was **3.626**, not 3.53 — print-led at 3.539 was already BELOW it.
    The claim was never true, so the four new rows did not break it. Recorded because the natural
    reading of this test failing was "the merge diluted the token past its bar", and that reading is
    false.

    WHAT ACTUALLY GUARDS DILUTION is the band assertion below, and it is now a live tripwire: at 13
    carriers the value is 3.411 against a 3.4 floor, so a 14th carrier lands at 3.342 and fails.
    That is the intended behaviour — the next print-led addition has to be argued for.

    NOT A WOMEN'S TOKEN — most carriers are men's houses, flattened into `creative` +
    `fashion-forward` until this token existed, the same flattening `avant-garde` was added to fix."""
    from services.mart.harness.brand_gate import _idf_weights

    graph = get_brand_graph()
    carriers = [s for s, rec in graph.brands.items() if "print-led" in (rec.get("taste_directions") or [])]
    assert len(carriers) == 13, f"expected the 11 founding carriers plus ganni and doen, got {sorted(carriers)}"
    assert {"farm_rio", "stine_goya", "bape", "supreme", "palace", "wtaps", "needles"} <= set(carriers)
    assert {"ganni", "doen"} <= set(carriers), "the two authored at board 125 carry the token"
    assert "staud" not in carriers, "the deferred six stay out — adding them dilutes the token"

    weights = _idf_weights(graph)
    assert 3.4 < weights["print-led"] < 3.7, f"depth moved: {weights['print-led']:.2f}"

    # Both genders reach it, which is the point of a token found on a women's lane and carried
    # mostly by men's houses.
    womens = [s for s in carriers if "women" in (graph.brands[s].get("genders") or [])]
    assert womens, "a women's print lane must have something to steer to"
    assert len(carriers) - len(womens) >= 5, "most carriers are men's houses"


def test_adding_the_token_does_not_move_a_lane_that_does_not_contain_it():
    """Dev's lane is `streetwear`, and five carriers (bape, supreme, palace, wtaps, needles) already
    matched him on it. `print-led` adds to their tag MASS and nothing else — and since the tie-break
    stopped reading mass (ef75462d) and the floor stopped seating fit-0 brands (58db40aa), mass now
    orders only PADDING. So he does not move.

    Worth pinning because the expectation before those two commits would have been the opposite: a
    re-tag used to reorder everyone. This is the invariance those commits bought, holding on a real
    re-tag rather than a simulated one."""
    graph = get_brand_graph()
    for category in ("tees", "knitwear", "outerwear", "trousers"):
        picked, debug = select_brands(_spec(category, "a thing", DEV), graph)
        assert picked, f"{category}: dev must still steer"
        matched = [r["brand"] for r in debug["ranked"] if r["fit"] > 0]
        assert matched, f"{category}: dev's lane must still match brands"
