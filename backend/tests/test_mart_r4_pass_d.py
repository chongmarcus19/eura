"""R4 Pass D — bidirectional card signals.

Pass D's Step 0 (board id 22) disproved four of the pass's own premises: the negative path already
writes a continuous brand score, its accumulation is already capped one band short of removal, the
interest signal is miswired rather than inert, and the sneaker carousel is a garment-category
phenomenon that no brand-level mechanism can reach. What survived is three fixes, and these pin
them.

  D1  a like deposits a CATEGORY affinity beside its brand boost, read at the brand gate
  D2  a `toward` term the score ledger has gone negative on stops being projected as a preference
  D3  the interest signal's two miswires — a dead category write and a brand write P1-B forbids
"""

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.fashion.brand_graph_schema import canonical_categories
from services.mart.harness.brand_gate import _CAT_AFFINITY_CAP, _category_verdict
from services.mart.harness.mart import W_CATEGORY, W_DIRECTION, W_GESTURE, Mart, _cat_targets

# ---------------------------------------------------------------------------
# Harness — a Mart with a fixed feed and no network
# ---------------------------------------------------------------------------


def _mart(feed_items, profile=None):
    m = Mart(profile=profile or {"name": "t", "preferences": [], "rejections": []})
    m.feed = {"feed": feed_items}

    async def _ensure():
        return None

    async def _commit(turn, regen_now=False, dirties=True):
        m.history.append(turn)
        return turn

    m.ensure_feed = _ensure
    m._commit_turn = _commit
    return m


def _item(title, brand, source, category=None):
    e = {"type": "item", "title": title, "brand": brand, "source": source}
    if category is not None:
        e["category"] = category
    return e


def _signal(m, kind, title, source):
    return asyncio.run(m.apply_signal(kind, {"title": title, "source": source}))


# ---------------------------------------------------------------------------
# D1 — the category affinity WRITE
# ---------------------------------------------------------------------------


def test_a_like_deposits_a_category_affinity_beside_the_brand_boost():
    """The dimension the positive path was blind to. Both halves land, at different weights."""
    m = _mart([_item("Filson Chelsea Boot", "Filson", "Filson", "boots")])
    _signal(m, "positive", "Filson Chelsea Boot", "Filson")
    assert m.brand_scores["filson"]["score"] == W_GESTURE
    assert m.cat_scores["boots"]["score"] == W_CATEGORY
    assert W_CATEGORY < W_GESTURE, "a save says a lot about the brand and only a little about the role"


def test_the_category_affinity_speaks_the_GRAPH_vocabulary_not_the_generators():
    """`sweatpants` is a need-gen label and `joggers` is the graph shelf. The write has to resolve
    to the graph's word or the affinity would never meet the brands the gate ranks."""
    m = _mart([_item("Some Sweatpant", "Nike", "Nike", "sweatpants")])
    _signal(m, "positive", "Some Sweatpant", "Nike")
    assert "joggers" in m.cat_scores and "sweatpants" not in m.cat_scores


def test_an_unmappable_category_writes_nothing_rather_than_a_junk_key():
    """`watches` is the one need-gen term with no canonical form (measured, 14 of 15 map)."""
    m = _mart([_item("A Watch", "Timex", "Timex", "watches")])
    _signal(m, "positive", "A Watch", "Timex")
    assert m.cat_scores == {}


def test_a_look_like_writes_no_category():
    """A look reacts as a UNIT and spans several roles — crediting its lane to one category would
    invent a signal the gesture never carried."""
    m = _mart(
        [
            {
                "type": "look",
                "look_id": "lk1",
                "name": "Old Money",
                "taste_lane": "old money",
                "palette": "muted earthy tones",
            }
        ]
    )
    _signal(m, "positive", "lk1", "")
    assert m.cat_scores == {}


def test_the_category_channel_cannot_be_reached_by_inference():
    """`_score_targets` matches taste by SUBSTRING. If category words were routable through it, any
    term containing one would write a garment affinity. Only an explicit caller may."""
    m = _mart([_item("X", "Filson", "Filson", "boots")])
    m._score("boots and braces", W_CATEGORY)  # the ordinary router
    assert m.cat_scores == {}
    assert _cat_targets("boots and braces") == [], "and the category router is exact, not substring"


# ---------------------------------------------------------------------------
# D1 — persistence
# ---------------------------------------------------------------------------


def test_the_category_ledger_round_trips_and_is_present_only():
    m = _mart([_item("Filson Chelsea Boot", "Filson", "Filson", "boots")])
    _signal(m, "positive", "Filson Chelsea Boot", "Filson")
    ledger = m.snapshot()["ledger"]
    assert ledger["cat_scores"]["boots"]["score"] == W_CATEGORY
    assert Mart(profile=m.profile, state=ledger).cat_scores["boots"]["score"] == W_CATEGORY


def test_a_user_with_no_category_signal_serializes_a_byte_identical_ledger():
    """This dict is persisted into `users.mart_state`, so the absent case must not change shape."""
    m = _mart([_item("X", "Filson", "Filson", "boots")])
    assert "cat_scores" not in m.snapshot()["ledger"]
    assert set(m.mart_scores()) == {"brand", "tag"}


def test_a_pre_pass_d_blob_hydrates_without_inventing_a_category_signal():
    """Nothing ever wrote a category before D1, so there is nothing to migrate FROM — deriving one
    would be inventing state rather than recovering it."""
    m = Mart(profile={"name": "t"}, state={"toward": {"Filson": 3}, "brand_scores": {}, "tag_scores": {}})
    assert m.cat_scores == {}


# ---------------------------------------------------------------------------
# D1 — the gate READ
# ---------------------------------------------------------------------------


def test_the_gated_category_is_excluded_because_scoring_it_is_provably_inert():
    """`select_brands` only admits brands carrying `graph_cat`, so `cat_scores[graph_cat]` is the
    same constant for every candidate and cannot reorder anything. Two brands, one of which the
    ledger likes far more IN THE GATED CATEGORY, must score identically."""
    scores = {"boots": 9.0}
    a, _ = _category_verdict({"boots", "denim"}, scores, "boots", default_score=W_DIRECTION)
    b, _ = _category_verdict({"boots"}, scores, "boots", default_score=W_DIRECTION)
    assert a == b == 0.0


def test_the_affinity_lifts_a_brand_the_user_responds_to_on_ITS_OTHER_shelves():
    """The only non-inert reading at a category-filtered gate — 'tilt toward that register'."""
    scores = {"knitwear": 2.0}
    lifted, on = _category_verdict({"boots", "knitwear"}, scores, "boots", default_score=W_DIRECTION)
    flat, _ = _category_verdict({"boots", "denim"}, scores, "boots", default_score=W_DIRECTION)
    assert lifted > flat == 0.0
    assert on == ["knitwear"], "and the trace names the shelf that earned it"


def test_the_affinity_is_bounded_so_it_cannot_outweigh_being_in_the_users_lane():
    """A long-accumulated affinity buys no more than a fresh strong one, and never more than half
    the weakest tag IDF (classic, 1.926)."""
    huge, _ = _category_verdict(
        {"boots", "knitwear", "denim"}, {"knitwear": 99.0, "denim": 99.0}, "boots", default_score=W_DIRECTION
    )
    assert huge == _CAT_AFFINITY_CAP < 1.926


def test_a_negative_category_score_never_demotes():
    """No signal writes one today — the negative path is brand-level by ruling — and summing one
    here would invent a demote nobody asked for."""
    bonus, on = _category_verdict({"boots", "knitwear"}, {"knitwear": -5.0}, "boots", default_score=W_DIRECTION)
    assert (bonus, on) == (0.0, [])


def test_a_gated_category_affinity_reorders_no_real_pool_in_the_live_graph():
    """The measurement the exclusion rests on, run against the real graph rather than quoted from a
    board post. For every category cell, an affinity on the GATED category alone must leave every
    pooled brand on an identical bonus — that is what 'provably inert' means, and this fails loudly
    if the gate's pool rule ever stops requiring the category."""
    import json

    from services.mart.harness.brand_gate import _CATEGORY_TO_GRAPH

    path = Path(__file__).parent.parent / "services/fashion/data/brand_graph.jsonl"
    rows = [json.loads(x) for x in path.read_text().splitlines() if x.strip()]
    checked = 0
    for gcat in sorted(set(_CATEGORY_TO_GRAPH.values())):
        pool = [
            r
            for r in rows
            if gcat in canonical_categories(r.get("best_categories"))
            and gcat not in canonical_categories(r.get("skip_categories"))
        ]
        if len(pool) < 2:
            continue
        checked += 1
        bonuses = {
            _category_verdict(
                canonical_categories(r.get("best_categories")), {gcat: 5.0}, gcat, default_score=W_DIRECTION
            )[0]
            for r in pool
        }
        assert bonuses == {0.0}, f"{gcat}: a gated-category affinity must not discriminate"
    # 21 need labels collapse to 14 distinct graph cells (boots/boots_dress_shoes, shirts/shirt/
    # overshirt, outerwear/rugged_outerwear... all share one), and `joggers` pools a single brand,
    # so 13 WAS full coverage rather than a sample. Asserted so the sweep cannot silently shrink.
    # 14 SINCE BOARD 90/92: `dresses` became a canonical category and four dress houses were
    # authored into it, so it is a multi-brand cell like the rest. This guard is against the sweep
    # SHRINKING — a cell silently dropping out — and growing when a category is added is exactly
    # the coverage it wants.
    assert checked == 14, f"expected every multi-brand graph cell, swept {checked}"


# ---------------------------------------------------------------------------
# D2 — the stale `toward` count
# ---------------------------------------------------------------------------


def test_a_brand_the_user_has_since_disliked_stops_being_a_stated_preference():
    """Two likes then three dislikes. The score channel nets out; the COUNT channel never
    decrements, so the ledger went on calling Nike a preference after three refusals."""
    m = _mart([_item(f"Nike {i}", "Nike", "Nike", "sneakers") for i in range(8)])
    for i in (0, 1):
        _signal(m, "positive", f"Nike {i}", "Nike")
    assert "Nike" in m.effective_profile()["preferences"]
    for i in (2, 3, 4):
        _signal(m, "negative", f"Nike {i}", "Nike")
    assert m.brand_scores["nike"]["score"] < 0
    assert m.toward["Nike"] == 2, "the count stays — it is the record of what the user did"
    assert "Nike" not in m.effective_profile()["preferences"]
    assert "Nike" not in m.mart_signals()["toward"]


def test_suppression_is_not_a_latch():
    """R5 Pass E (36d): the RATIO moved, the property did not. A card dislike on a brand is now
    worth W_BRAND_DISLIKE (2.7) against a like's 1.0, so two dislikes take six likes to overturn
    rather than three. That asymmetry is Marcus's ruling, not a regression — the point this pin
    exists for is that suppression remains a threshold on a live value and never a latch."""
    m = _mart([_item(f"Nike {i}", "Nike", "Nike", "sneakers") for i in range(8)])
    for i in (0, 1):
        _signal(m, "negative", f"Nike {i}", "Nike")
    for i in range(2, 8):
        _signal(m, "positive", f"Nike {i}", "Nike")
    assert m.brand_scores["nike"]["score"] > 0
    assert "Nike" in m.mart_signals()["toward"], "enough later likes bring it straight back"


def test_a_term_that_resolves_to_nothing_is_never_withdrawn():
    """Pass G measured 62.5% of ledger terms in this state. Treating no evidence as negative
    evidence would mute the majority of the prompt channel."""
    m = _mart([])
    m.toward["elevated basics"] = 1
    assert "elevated basics" in m.effective_profile()["preferences"]


def test_a_resolvable_term_nobody_has_scored_is_never_withdrawn():
    """The defect the surface tests caught: `old-money` resolves to {classic, prep}, both unscored,
    so a naive `max(...) <= 0` read absence as refusal."""
    m = _mart([])
    m.toward["old-money"] = 1
    assert "old-money" in m.effective_profile()["preferences"]
    assert "old-money" in m.mart_signals()["toward"]


def test_an_exact_cancellation_is_not_a_withdrawal():
    """Net-zero evidence is not a 'no'.

    R5 Pass E (36d): the cancellation is now CONSTRUCTED rather than arising from one like and one
    dislike, because those no longer net to zero — a dislike is 2.7 and a like is 1.0, deliberately.
    The property under test is the withdrawal predicate's reading of an exact 0.0, not the gesture
    arithmetic that used to produce one, so the pin drives the score to 0.0 directly and keeps
    asserting what it was written to assert."""
    m = _mart([_item("Nike 0", "Nike", "Nike", "sneakers"), _item("Nike 1", "Nike", "Nike", "sneakers")])
    _signal(m, "positive", "Nike 0", "Nike")
    m._score("Nike", -m.brand_scores["nike"]["score"])
    assert m.brand_scores["nike"]["score"] == 0.0
    assert "Nike" in m.mart_signals()["toward"]


# ---------------------------------------------------------------------------
# D3 — the interest miswire
# ---------------------------------------------------------------------------


def test_an_interest_tap_on_a_category_now_reaches_the_ledger():
    """It routed through `_score_targets` and MEASURED, no need-gen category resolves there — so
    every category tap in the product's history was dropped with a warning."""
    m = _mart([_item("Filson Chelsea Boot", "Filson", "Filson", "boots")])
    _signal(m, "interest", "Filson Chelsea Boot", "Filson")
    assert m.cat_scores["boots"]["score"] == 0.5
    assert m.brand_scores == {}, "and it must not touch the brand — CD #207 P1-B"


def test_two_taps_equal_one_like_on_the_category_channel_too():
    m = _mart([_item("Filson Chelsea Boot", "Filson", "Filson", "boots")])
    _signal(m, "interest", "Filson Chelsea Boot", "Filson")
    _signal(m, "interest", "Filson Chelsea Boot", "Filson")
    assert m.cat_scores["boots"]["score"] == W_CATEGORY * 2


def test_a_tap_on_a_card_with_no_category_records_nothing_anywhere():
    """The fallback wrote +0.5 to the BRAND — precisely what P1-B forbids ('a tap signals the
    GARMENT CATEGORY, not the retailer'). The one case that reached the ledger reached the wrong
    channel.

    EVERY DOWNSTREAM SURFACE IS ASSERTED, and the first cut of this test is why it has to be.
    Removing only the SCORE write left `_bump` writing the brand into `self.interest`, where
    INTEREST_THRESHOLD projects it into `mart_signals["toward"]` and into `preferences` — so the
    brand signal the ruling forbids simply arrived through the count channel instead of the score
    one. MEASURED before the fix: three taps produced `toward: ['New Balance']` over an empty score
    ledger. A test that checked only the score buckets called that a no-op."""
    m = _mart([_item("New Balance 608v5", "New Balance", "Famous Footwear")])
    for _ in range(3):
        _signal(m, "interest", "New Balance 608v5", "Famous Footwear")
    assert m.brand_scores == {}
    assert m.cat_scores == {}
    assert m.interest == {}, "the count is a brand signal too — it must not accumulate either"
    assert m.mart_signals()["toward"] == []
    assert "New Balance" not in m.effective_profile()["preferences"]


def test_a_brandless_tap_stops_promising_a_drop_effect():
    """Recording nothing forces the reply to stop promising one. It falls to the bare
    acknowledgment the copy already carries for the no-terms case."""
    m = _mart([_item("New Balance 608v5", "New Balance", "Famous Footwear")])
    assert _signal(m, "interest", "New Balance 608v5", "Famous Footwear")["reply"] == "Noted."


def test_interest_on_a_look_still_routes_through_the_taste_router():
    """A look's terms are `taste_lane` + `palette`; a lane is MEANT to resolve to graph tags. That
    half was never broken and must not be caught by the fix."""
    m = _mart(
        [
            {
                "type": "look",
                "look_id": "lk1",
                "name": "Old Money",
                "taste_lane": "old money",
                "palette": "muted earthy tones",
            }
        ]
    )
    _signal(m, "interest", "lk1", "")
    assert m.tag_scores, "the lane resolved to graph tags"
    assert m.cat_scores == {}


# ---------------------------------------------------------------------------
# D1 — instrumentation (board id 26: the arc could not see the channel)
# ---------------------------------------------------------------------------


def test_the_category_channel_reaches_the_per_need_score_row():
    """The blocker CD's first validation arc hit. The write fired, reached `effective_profile` and
    reached the Need — and `_spec_scores` dropped it with a hardcoded ("brand", "tag") tuple, one
    layer below the report. So a category affinity that never fired and one that fired and was
    never rendered looked identical."""
    from services.mart.harness.feed import _spec_scores

    class _Need:
        user_context = {"mart_scores": {"brand": {"alex_mill": 1.0}, "tag": {}, "cat": {"shirts": 0.5}}}

    assert _spec_scores(_Need()) == {"brand:alex_mill": 1.0, "cat:shirts": 0.5}


def test_a_future_channel_cannot_repeat_the_omission():
    """Derived from the payload's keys rather than a widened literal — the point of the fix."""
    from services.mart.harness.feed import _spec_scores

    class _Need:
        user_context = {"mart_scores": {"brand": {}, "tag": {}, "somethingelse": {"x": 2.0}}}

    assert _spec_scores(_Need()) == {"somethingelse:x": 2.0}


def test_the_summary_cap_reserves_a_slot_for_the_weakest_channel():
    """`cat` is structurally the smallest magnitude (half a card like, against a typed elimination
    at -10), and the summary orders by descending magnitude — so a plain top-six truncates exactly
    the channel a reviewer is checking for."""
    from mart_mcp.server import _short_line

    scores = {
        "tag:fashion-forward": -10.0,
        "brand:a": -4.0,
        "brand:b": 3.0,
        "brand:c": -3.0,
        "brand:d": 2.0,
        "brand:e": -2.0,
        "brand:f": 2.0,
        "cat:shirts": 0.5,
    }
    row = {"signal_effect": {"needs": 1, "scores": scores, "requeried": 0, "reranked": 0, "reordered": 0}}
    out = _short_line(row)
    assert "cat:shirts" in out, "the weakest channel must survive the cap"
    assert "more" in out, "and the truncation must still be declared"
    assert "tag:fashion-forward" in out, "without displacing the strongest signal"


def test_a_short_drop_carrying_scores_still_renders():
    """THE REGRESSION FROM BOARD ID 28, and the shape of the gap that let it ship.

    The cap loop was written inline and bound a local named `_kv` — the name of a nested helper
    defined ninety lines above and called sixty lines below, only when `short_reasons` or
    `backfilled` are non-empty. So the crash needed scores AND a short drop TOGETHER, my test row
    carried scores alone, and 5,103 tests passed over a deterministic failure on the primary read
    path of the feature the commit existed to expose.

    Every drop in CD's arc that shipped short died here. The assertion is the combination, not the
    cap."""
    from mart_mcp.server import _short_line

    out = _short_line(
        {
            "signal_effect": {
                "needs": 1,
                "scores": {"brand:alex_mill": 1.0, "cat:shirts": 0.5},
                "requeried": 0,
                "reranked": 0,
                "reordered": 0,
            },
            "short_reasons": {"pool_empty": 1, "zero_need": 1},
            "backfilled": {"reserve": 2},
        }
    )
    assert "cat:shirts" in out
    assert "pool_empty 1" in out and "reserve 2" in out, "the nested renderer must still be callable"


# ---------------------------------------------------------------------------
# D1 — the read, driven through the REAL gate and the REAL resolver
# ---------------------------------------------------------------------------


def test_select_brands_actually_reads_the_cat_channel_off_user_context():
    """Every other D1 read test calls `_category_verdict` directly. This one drives
    `select_brands`, which is the only thing that proves the channel is WIRED — a helper that
    computes the right number and is never called is exactly the failure this pass already shipped
    once, at `_spec_scores`.

    Asserted as a DELTA against the same call with no ledger, so it cannot pass by coincidence."""
    from services.fashion.brand_graph import get_brand_graph
    from services.mart.harness import mart_rules
    from services.mart.harness.brand_gate import select_brands
    from services.mart.harness.specs import ProductSpec

    mart_rules.load_rules(force=True)
    graph = get_brand_graph()

    def _spec(cat_scores):
        uc = {"gender": "men", "taste_identity": "classic", "owned_brands": []}
        if cat_scores is not None:
            uc["mart_scores"] = {"brand": {}, "tag": {}, "cat": cat_scores}
        return ProductSpec(
            spec_id="s",
            query="q",
            intent="vouched",
            category="boots",
            constraints={"currency": "USD"},
            user_context=uc,
        )

    _, base = select_brands(_spec(None), graph)
    _, lifted = select_brands(_spec({"knitwear": 5.0}), graph)

    assert base["promoted_by_category"] == [], "no ledger -> the verdict must never be consulted"
    assert lifted["promoted_by_category"], "a cat ledger must reach the gate and lift somebody"
    for row in lifted["promoted_by_category"]:
        assert row["on"] == ["knitwear"], "and the trace names the shelf that earned it"
        assert 0 < row["bonus"] <= 1.0


def test_the_gate_output_is_byte_identical_for_every_pre_pass_d_caller():
    """`mart_scores` emits `cat` present-only, so a frozen arm, a plain profile and any non-Mart
    caller must produce exactly the list they produced before this branch."""
    from services.fashion.brand_graph import get_brand_graph
    from services.mart.harness import mart_rules
    from services.mart.harness.brand_gate import select_brands
    from services.mart.harness.specs import ProductSpec

    mart_rules.load_rules(force=True)
    graph = get_brand_graph()

    def _spec(uc_extra):
        return ProductSpec(
            spec_id="s",
            query="q",
            intent="vouched",
            category="knitwear",
            constraints={"currency": "USD"},
            user_context={"gender": "men", "taste_identity": "classic", "owned_brands": [], **uc_extra},
        )

    plain, _ = select_brands(_spec({}), graph)
    two_channel, _ = select_brands(_spec({"mart_scores": {"brand": {}, "tag": {}}}), graph)
    assert plain == two_channel


def test_a_cat_only_ledger_still_counts_as_having_signals_on_the_look_path(monkeypatch):
    """`looks_resolver` gated its taste pass on a hardcoded ("brand", "tag") pair, so a user whose
    only scores are category affinities — every liked brand off-graph, so nothing ever reaches
    `brand_scores` — read as signal-less and the pass silently never ran. Same
    hardcoded-enumeration shape as `feed._spec_scores`, one file over.

    Driven through the real resolver with a spy on the pass, rather than by re-stating the
    predicate: a test that asserts a copy of the expression it checks passes whether or not the
    shipped code still says it."""
    from services.mart.harness import engine, looks_resolver
    from services.mart.harness.looks import Look

    calls = []
    real = engine._apply_taste_sourcing

    def _spy(products, spec, graph, **kw):
        calls.append(spec)
        return real(products, spec, graph, **kw)

    monkeypatch.setattr(engine, "_apply_taste_sourcing", _spy)

    look = Look(
        look_id="lk1",
        name="Test",
        taste_lane="old money",
        palette="muted earthy tones",
        silhouette="relaxed",
        roles=[{"slot": "feet", "canonical_category": "boots", "descriptor": "a boot", "required": True}],
    )

    def _fake(query, brands, max_results, start, max_price=None):
        return [{"title": "A Boot", "brand": "Filson", "source": "filson.com", "price": "$200.00", "link": "u"}]

    asyncio.run(
        looks_resolver.resolve_look(
            look,
            taste_identity="rugged-casual",
            tier="accessible",
            config="raw_serpapi",
            search_fn=_fake,
            with_taste=False,
            resolve_links=False,
            use_vision=False,
            mart_scores={"brand": {}, "tag": {}, "cat": {"knitwear": 1.0}},
        )
    )
    assert calls, "a cat-only ledger must still count as having signals"


def test_a_faded_category_leaves_the_rerank_input_entirely(monkeypatch):
    """Same contract the brand channel already has: a decayed-to-noise target stops appearing
    rather than shipping a ~0.0 every consumer would have to know to ignore. And because `cat` is
    PRESENT-ONLY, a faded category must take its whole key with it.

    Pins decay LIVE, following `test_pass_e_signal_model._decay_live` and for its reason: the
    ambient `EURA_MART_DISABLE_SCORE_DECAY` is set in `backend/.env` for validation runs, so a test
    OF decay that reads the switch FOR decay passes in CI and fails on the validation machine. The
    first cut of this test did exactly that."""
    import utils.config as config

    monkeypatch.setattr(config, "EURA_MART_DISABLE_SCORE_DECAY", False)
    m = _mart([])
    m.cat_scores = {"boots": {"score": 0.5, "ts": "2020-01-01T00:00:00+00:00"}}
    assert "cat" not in m.mart_scores(), "a faded category leaves, and takes its key with it"
    assert m.cat_scores["boots"]["score"] == 0.5, "the ledger itself is not mutated"
