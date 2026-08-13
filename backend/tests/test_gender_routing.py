"""Gender routing through the brand graph and the brand gate (board 26 piece 2).

The slice this covers: a brand row says who it sells to, `select_brands` filters on it, and the
value the gate filters with is the RESOLVED per-query gender — the same one the Catalog filter
carries — rather than a second reading of the account.

WHAT THESE TESTS DO NOT PROVE, stated here so a green run is not over-read (board 64):
  - NOT that a women's feed is good. With zero women's rows in the graph the gate selects nothing
    for a woman and the feed goes UNSTEERED (tier 2 / tier 3), which is neither success nor
    regression. The re-author pass over the womenswear houses is a BLOCKER for a steered women's
    feed, not an enhancement.
  - NOT that the graph's gender data is TRUE. The load-time default is "no row says otherwise",
    and it is wrong in the safe direction for the 23 routable houses that do sell womenswear.
  - NOT that returned PRODUCT is womenswear — that is the Catalog tag plus the title backstop,
    covered separately.
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.fashion.brand_graph import BrandGraph, get_brand_graph
from services.fashion.brand_graph_schema import (
    GENDER_LEANS,
    GENDERS,
    canonical_gender,
    canonical_genders,
    validate_entry,
)
from services.mart.harness.brand_gate import plan_brand_gate_query, select_brands
from services.mart.harness.specs import ProductSpec

_DATA = Path(__file__).parent.parent / "services" / "fashion" / "data" / "brand_graph.jsonl"


def _spec(category="knitwear", taste="minimalist, refined", gender="men", query="merino crew"):
    return ProductSpec(
        spec_id="s",
        query=query,
        intent="vouched",
        category=category,
        constraints={"currency": "USD"},
        user_context={"gender": gender, "taste_identity": taste, "owned_brands": []},
    )


# --- the load-time default ----------------------------------------------------------------


def test_every_row_gets_genders_and_lean_without_the_curated_file_being_touched():
    """The whole argument for defaulting at load rather than migrating 138 rows: the curated file
    never moves FOR A DEFAULT, so the vouching ceremony (pre-commit hook + CI guard) is never spent
    on a value no human judged.

    BOARD 86 step 3 authored real values onto 15 rows, so the claim is now the sharper one it was
    always meant to be: a row WITHOUT the field is defaulted at load, a row WITH it keeps what a
    human wrote, and the only rows in the file are the authored ones. "Nothing is in the file"
    was the correct assertion while nothing had been authored; it would now assert that the
    editorial pass never happened."""
    graph = BrandGraph()
    rows = list(graph.brands.values())
    assert len(rows) > 100, "expected the real graph, not an empty load"
    assert all(r.get("genders") for r in rows), "every loaded row must carry a resolved genders list"
    assert all(r.get("gender_lean") for r in rows)

    on_disk = [json.loads(ln) for ln in _DATA.read_text().splitlines() if ln.strip()]
    assert on_disk, "fixture guard: the data file must be readable for this assertion to mean anything"
    authored = [r for r in on_disk if "genders" in r]
    # Every authored row says something the default could not. Step 3 authored men+women rows;
    # step 4 added women-ONLY rows, which the default can never produce and which are the whole
    # point of the women's expansion.
    assert authored, "expected the editorial passes on disk"
    assert all("women" in r["genders"] for r in authored), "an authored row that is men-only is just the default"
    assert any(r["genders"] == ["women"] for r in authored), "expected the step-4 women's-only rows"
    assert all(r.get("gender_lean") in ("men", "women", "balanced") for r in authored)
    # And the rows NOT authored carry nothing on disk — the default is still applied at load only.
    unauthored = [r for r in on_disk if "genders" not in r]
    assert unauthored, "a men's-only row should still be carrying no gender fields at all"
    assert all(graph.brands[r["brand"]]["genders"] == ["men"] for r in unauthored)


def test_a_plural_token_normalises_instead_of_deleting_the_brand():
    """CONDITION TWO (board 65). `setdefault` alone leaves a hole with teeth: a row reading
    ["womens"] HAS the key, so the default never fires, the plural matches neither a men's spec nor
    a women's, and the brand vanishes from every feed with no error anywhere.

    That vocabulary is not hypothetical — `mart_cache/gap_mapper.py` already uses `genders` with
    mens/womens, and the Catalog wire uses male/female. Prevention, not diagnosis:
    `eliminated_by_gender` would only show the brand being cut AFTER it silently stopped matching."""
    for raw, expect in (
        (["womens"], ["women"]),
        (["mens"], ["men"]),
        (["female"], ["women"]),
        (["male"], ["men"]),
        (["Women's"], ["women"]),
        (["men", "womens"], ["men", "women"]),
    ):
        rec = {"brand": "x", "genders": list(raw)}
        BrandGraph._enrich(rec)
        assert rec["genders"] == expect, f"{raw} should normalise to {expect}, got {rec['genders']}"


def test_an_unusable_gender_value_falls_back_rather_than_matching_nothing():
    """The same failure one step further out. An all-unmappable list resolves to [], and [] would
    match no spec at all — so it falls back to the default instead of deleting the row. A brand is
    never removed from the product by a typo."""
    for raw in ([], ["xyz"], ["", None], "not-a-list"):
        rec = {"brand": "x", "genders": raw}
        BrandGraph._enrich(rec)
        assert rec["genders"] == ["men"], f"{raw!r} must fall back, got {rec['genders']}"

    rec = {"brand": "x", "gender_lean": "nonsense"}
    BrandGraph._enrich(rec)
    assert rec["gender_lean"] == "men"


def test_the_schema_warns_on_a_bad_gender_and_never_errors_on_an_absent_one():
    """`genders` must NOT join REQUIRED_FIELDS: absence is the defaulted state for all 138 rows, so
    erroring would fail the entire graph lint on day one."""
    base = {
        "brand": "test_brand",
        "tier": "accessible",
        "price_range": "$100-$300",
        "taste_directions": ["minimalist"],
        "best_categories": ["knitwear"],
    }
    absent = validate_entry(dict(base))
    assert not any("gender" in e for e in absent["errors"])
    assert not any("gender" in w for w in absent["warnings"])

    bad = validate_entry({**base, "genders": ["nonbinary_token"], "gender_lean": "sideways"})
    assert not any("gender" in e for e in bad["errors"]), "a bad gender must warn, never error"
    assert sum("gender" in w for w in bad["warnings"]) == 2

    good = validate_entry({**base, "genders": ["men", "women"], "gender_lean": "balanced"})
    assert not any("gender" in w for w in good["warnings"])


def test_the_two_fields_answer_two_questions():
    """`genders` filters, `gender_lean` ranks — and nothing reads the second one yet. Kept apart on
    purpose: one field answering two questions is the failure mode this codebase produced five
    instances of in a single round. A.P.C. is balanced; Alex Mill sells both and leans men."""
    assert sorted(GENDERS) == ["men", "women"]
    assert sorted(GENDER_LEANS) == ["balanced", "men", "women"]
    assert canonical_gender("Womens") == "women"
    assert canonical_gender("unisex") is None, "unisex is a WIRE value with no graph counterpart yet"
    assert canonical_genders(["men", "mens", "male"]) == ["men"], "order-stable and de-duplicated"


# --- the gate filter ----------------------------------------------------------------------


def _graph_with(slug_genders):
    """A freshly-loaded graph (never the shared singleton) with specific rows re-gendered."""
    graph = BrandGraph()
    for slug, genders in slug_genders.items():
        assert slug in graph.brands, f"fixture brand {slug!r} left the graph — pick another"
        graph.brands[slug]["genders"] = genders
    return graph


def _knitwear_pool(graph, gender="men", **kw):
    return select_brands(_spec(gender=gender), graph, **kw)


def test_the_mens_filter_now_bites_because_womens_rows_exist():
    """SUPERSEDED CLAIM (board 92). This asserted that a men's spec and an unfiltered spec select the
    SAME pool — true while every row defaulted to men, which is what made the gender slice
    byte-identical for the shipped product when it landed.

    Step 4 authored women's-only rows, so the filter has something to cut and the equivalence is
    gone. That is the feature arriving, not a regression: what must still hold is that every brand a
    men's spec keeps sells to men, and that the cut is reported."""
    unfiltered, _ = select_brands(_spec(gender=None), get_brand_graph())
    graph = BrandGraph()
    mens, debug = _knitwear_pool(graph)
    assert debug["gender_filter"] == "men"
    assert all("men" in graph.brands[b]["genders"] for b in mens)
    # NOT a subset assertion: both lists are truncated to `max_brands`, so cutting the women's-only
    # rows PROMOTES men's brands into the visible six. The filter removes from the candidate POOL,
    # which is not the same object as the returned selection — a distinction worth stating, because
    # asserting the subset is the intuitive thing to write and it is false.
    assert mens != unfiltered, "the filter must now change what a men's spec sees"
    assert debug["eliminated_by_gender"], "women's-only rows exist, so the men's filter must cut some"


def test_a_womens_brand_is_invisible_to_a_mens_spec_and_selectable_by_a_womens_one():
    """The behaviour the whole piece exists for.

    BOARD 86: the women's half used to assert "the only women's row must be the only women's
    selection", which was true while the graph had exactly one — the synthetic one this test made.
    Step 3 authored 15, so the claim is now the general one: every brand a women's spec selects
    must actually sell to women, and a women's-only row must not reach a men's feed."""
    mens_pool, _ = _knitwear_pool(BrandGraph())
    assert mens_pool, "fixture guard: the men's knitwear pool must be non-empty"
    victim = mens_pool[0]

    graph = _graph_with({victim: ["women"]})
    after, debug = _knitwear_pool(graph, gender="men")
    assert victim not in after, "a women's-only brand reached a men's feed"
    assert victim in [e["brand"] for e in debug["eliminated_by_gender"]]

    graph2 = BrandGraph()
    womens, wdebug = _knitwear_pool(graph2, gender="women")
    assert womens, "the authored rows must give a women's spec something to steer with"
    assert all("women" in graph2.brands[b]["genders"] for b in womens)
    assert wdebug["gender_filter"] == "women"


def test_a_brand_selling_both_is_selected_by_either_side():
    """Board 86: asserted against the REAL authored rows now rather than a synthetic one. Every one
    of the 15 is a brand measured to carry women's product, so each must be reachable from both."""
    graph = BrandGraph()
    both = [s for s, rec in graph.brands.items() if rec.get("genders") == ["men", "women"]]
    assert len(both) >= 15, f"expected the step-3 authored rows, found {len(both)}"
    mens = set(_knitwear_pool(graph, gender="men")[0])
    womens = set(_knitwear_pool(graph, gender="women")[0])
    assert womens, "a women's knitwear lane must now steer"
    # NOT `<= both`: step 4 authored women's-ONLY rows, which sell to women without selling to men.
    assert all("women" in graph.brands[b]["genders"] for b in womens)
    # A men's-only row can still reach the men's pool — the filter cuts one way only.
    assert any(graph.brands[b]["genders"] == ["men"] for b in mens)


def test_the_cut_is_traced_because_an_empty_pool_has_two_causes():
    """NOT optional (board 64/65). `selected []` under a women's spec means "no women's rows" —
    indistinguishable from "no category fit" unless the filter says what it did. This round produced
    two traces that existed only because a filter cut silently."""
    _, debug = _knitwear_pool(BrandGraph(), gender="women")
    assert debug["gender_filter"] == "women"
    assert len(debug["eliminated_by_gender"]) > 0
    assert all(e["genders"] == ["men"] for e in debug["eliminated_by_gender"])
    # And the absent-filter case is distinguishable from a filter that cut nothing.
    _, nodebug = select_brands(_spec(gender=None), BrandGraph())
    assert nodebug["gender_filter"] is None and nodebug["eliminated_by_gender"] == []


# --- the seam: Option A, the resolved gender wins ------------------------------------------


def test_the_gate_filters_on_the_resolved_gender_not_the_account():
    """MARCUS'S OPTION A RULING (board 65). A woman asking for a "men's crewneck" must GET men's:
    `resolve_query_gender` owns that decision one layer up, and the gate is HANDED the answer.

    Read off `user_context` instead, this same request would select WOMEN'S brands and then search
    them with a MALE Catalog filter — not a wrong card, an empty cell, and a confusing one. Two
    readers for one question is the mechanism behind three of this round's bugs."""
    mens_pool, _ = _knitwear_pool(BrandGraph())
    victim = mens_pool[0]

    # Account says women, the resolved query gender says men -> the men's row stays selectable.
    graph = _graph_with({victim: ["men"]})
    spec = _spec(gender="women", query="men's merino crew")
    _, brands, debug = plan_brand_gate_query(spec, graph=graph, gender="men")
    assert debug["gender_filter"] == "men"
    assert brands and victim in brands

    # Without the override the same account steers the WOMEN'S rows instead — which is the half
    # that only became testable once step 3 authored some. Before that this asserted an empty list.
    graph_w = BrandGraph()
    _, brands_w, debug_w = plan_brand_gate_query(_spec(gender="women"), graph=graph_w, gender="women")
    assert debug_w["gender_filter"] == "women"
    assert brands_w and all("women" in graph_w.brands[b]["genders"] for b in brands_w)


def test_an_unsupplied_gender_falls_back_to_the_account_so_direct_callers_are_unchanged():
    """Every existing caller and test double passes no gender at all. They must keep the account
    behaviour rather than silently losing the filter."""
    _, debug = select_brands(_spec(gender="women"), BrandGraph())
    assert debug["gender_filter"] == "women", "an unsupplied gender must fall back, not disable"
    # And a profile value that is not men/women means DO NOT FILTER — never "filter by something
    # unrecognised". `both` is a real forward-looking profile value (board 65).
    _, both = select_brands(_spec(gender="both"), BrandGraph())
    assert both["gender_filter"] is None and both["eliminated_by_gender"] == []


def test_the_engine_hands_the_gate_the_same_gender_it_hands_the_search():
    """The composed half of Option A: `_build_query` takes the resolved value and forwards it. If
    this ever stops, the brand steer and the product filter disagree on the fluid case only — which
    is the hardest kind of drift to notice from a report."""
    import inspect

    from services.mart.harness import engine

    assert "gender" in inspect.signature(engine._build_query).parameters
    src = inspect.getsource(engine.run_spec_through_engine)
    assert "_build_query(spec, cfg, counters=counters, gender=gender)" in src, (
        "the resolved gender must reach the gate, not be re-derived inside it"
    )


# --- piece three: the title backstop, and the hole in it -----------------------------------
#
# The no-floor rule, the result-dict shape and the look path are already pinned by
# test_mart_r4_pass_b.py (the M1 ruling). Not duplicated here. What was missing is the BOUNDARY:
# what the backstop cannot do, which is the reason piece two's gate filter has to exist.


def test_the_backstop_does_not_catch_womenswear_that_never_says_so():
    """CHARACTERISATION TEST — IT PINS A KNOWN HOLE ON PURPOSE. IT IS NOT A BUG REPORT.

    IF YOU JUST CLOSED THIS HOLE, THIS TEST SHOULD FAIL, AND THE RIGHT RESPONSE IS TO DELETE IT
    (and the `assert` below will say so again at the point of failure).

    `_WRONG_GENDER` matches gender WORDS in a title. A women's-cut garment whose title carries no
    such word — "Merino Crew Sweater", "The Wrap Cardigan" — passes it untouched. That is not a
    defect in the regex; a title-matcher cannot know a cut. It is the reason the backstop is a
    BACKSTOP and why the real guarantee has to come from upstream: the Catalog `Target gender`
    filter (piece one) and the graph's `genders` field (piece two).

    Pinning it stops the next reader mistaking a backstop for a guarantee — which is exactly the
    mistake that would make someone think the gate filter is redundant and remove it."""
    from services.mart.harness.engine import _apply_gender_filter

    silent = [{"title": "Merino Crew Sweater"}, {"title": "The Wrap Cardigan"}]
    kept = _apply_gender_filter(silent, "men")
    assert len(kept) == len(silent), (
        "the title backstop now catches gender-silent womenswear. If that was deliberate, DELETE "
        "this test — it exists only to document the hole, not to defend it."
    )
    # The contrast, so the test cannot pass by the filter being broken outright.
    assert _apply_gender_filter([{"title": "Women's Merino Crew Sweater"}], "men") == []


def test_the_backstop_has_no_re_admit_floor_even_when_asked_for_one():
    """`min_results` survives in the signature, UNUSED, deliberately — four sibling filters still
    carry the identical re-admit shape, and a reader comparing them needs to see that this one's
    floor was REMOVED rather than never present (R4 Pass B, M1).

    So the parameter is inert, and it has to be inert even when a caller passes it: that is the
    difference between "the floor is gone" and "no caller happens to ask for it". A Filson Women's
    blazer reached a men's feed twice because the floor fired on a thin pool."""
    from services.mart.harness.engine import _apply_gender_filter

    womens = [{"title": "Filson Women's Unconstructed Wool Blazer"}]
    for floor in (0, 1, 3, 99):
        assert _apply_gender_filter(list(womens), "men", min_results=floor) == [], (
            f"min_results={floor} re-admitted womenswear into a men's feed"
        )


# --- board 67: the gender cut has to reach the artifact ------------------------------------
#
# CD ran the gender verification and reported that `eliminated_by_gender` did not render on the
# feed report line — so the supporting check our own verification plan specified ("confirm the
# filter cut nothing on a men's drop") was unreadable from the only artifact anyone reads. Third
# instance of the render-nowhere class in this thread, and the first one written into a plan.


def test_the_gender_cut_renders_on_the_need_line():
    """Emitting is not printing. The gate has computed this since fef5489e and the report showed
    none of it."""
    from mart_mcp.server import _diag_need_line

    # Filtered and cutting: both the filter and a sample of who it removed.
    line = _diag_need_line(
        {
            "category": "knitwear",
            "gender_filter": "women",
            "eliminated_by_gender": [{"brand": "taylor_stitch", "genders": ["men"]}, {"brand": "filson"}],
        }
    )
    assert "gender women" in line
    assert "cut 2" in line and "taylor_stitch" in line

    # Filtered and cutting NOTHING still prints. This is the state the men's verification check
    # needs, and it is the one that is indistinguishable from "no filter ran" unless it is said.
    quiet = _diag_need_line({"category": "knitwear", "gender_filter": "men", "eliminated_by_gender": []})
    assert "gender men" in quiet and "cut" not in quiet

    # Absent -> prints nothing at all, like every other present-only diagnostic on this line.
    assert "gender" not in _diag_need_line({"category": "knitwear"})


def test_the_per_need_row_carries_the_gender_trace_to_the_report():
    """The other half of the seam: `feed.py` copies gate debug into the per-need row through a
    HAND-MAINTAINED key list, which is the mechanism that dropped this value in the first place —
    that copy's own comment already notes one key it never took. Pinned so the next field is not
    lost the same way.

    Present-only, because the per-need row is persisted into `users.mart_state` and a spec with no
    gender must keep a byte-identical row."""
    import inspect

    from services.mart.harness import feed

    src = inspect.getsource(feed)
    assert '"gender_filter": gate["gender_filter"]' in src
    assert '"eliminated_by_gender": gate["eliminated_by_gender"]' in src
    assert 'if gate.get("gender_filter")' in src, "must be present-only, not an unconditional key"
    # Board 76: the resolved lane rides the same copy, and is the third field to be lost by it if
    # nobody pins it. `select_brands` has emitted `taste_tags` since R4 Pass B; this is the step
    # that was missing for every report in the archive.
    assert '"taste_tags": gate["taste_tags"]' in src
    assert 'if gate.get("taste_tags")' in src, "present-only — the row persists into users.mart_state"


# --- board 76: the resolved lane reaches the report ----------------------------------------
#
# CD ran the standard pair on the vocabulary expansion and could not prove from either report which
# commit the process was running: the six-door instrument and ceiling_hit proved currency up to the
# commit before it, and nothing on the line named a taste token. Filed as unfalsified rather than
# verified — the weaker claim, and the one the evidence supported.


def test_the_resolved_lane_and_the_vocabulary_size_reach_the_rendered_line():
    """Two jobs in one bit, and the second is the one CD actually asked for.

    The LANE is the thing that branches — it is what the gate ranks on and, since board 73, what
    drives signal counting and narrowing. `debug["taste_tags"]` has carried it since R4 Pass B and
    no report ever printed it.

    `vocab N` is the stale detector, and it exists because THE LANE ALONE IS NOT ONE: both
    standard-pair personas resolve identically before and after the expansion, so a lane line would
    have proved nothing about which commit was live. The count moves whenever the vocabulary does."""
    from mart_mcp.server import _lane_line
    from services.fashion.brand_graph_schema import TASTE_DIRECTIONS

    line = _lane_line({"per_need": [{"category": "knitwear", "ceiling": 200, "taste_tags": ["classic", "minimalist"]}]})
    assert "lane classic, minimalist" in line
    assert f"vocab {len(TASTE_DIRECTIONS)}" in line


def test_the_lane_line_tells_an_empty_lane_apart_from_an_absent_one():
    """ABSENT and EMPTY are different findings. A profile whose taste string reaches no token is the
    exact state that made `techwear` invisible for a whole round — it has to be visible. A run
    recorded before this field existed has no key at all, and printing `lane none` for those would
    state a measurement never taken."""
    from mart_mcp.server import _lane_line

    # The gate ran (a ceiling was resolved) and the lane resolved to nothing.
    assert "lane none" in _lane_line({"per_need": [{"category": "knitwear", "ceiling": 200}]})
    # No gated need at all -> print nothing rather than assert an empty lane.
    assert _lane_line({"per_need": [{"category": "knitwear"}]}) == ""
    assert _lane_line({}) == ""


def test_the_lane_prints_once_per_drop_not_once_per_need():
    """The lane is identical across every need of a drop. Seven copies would bury the one thing the
    line is for."""
    from mart_mcp.server import _lane_line

    per_need = [{"category": c, "ceiling": 200, "taste_tags": ["classic"]} for c in ("tees", "denim", "boots")]
    assert _lane_line({"per_need": per_need}).count("lane ") == 1


def test_the_tier_table_says_it_is_standalone_only():
    """Board 76 ask three. CD read `belts t1` beside a SerpAPI belt and asked whether the stamp
    lied. It did not: `served_tier` is the standalone need's top pick, `looks_resolver` contributes
    no per-need row, and the belt CD saw was a LOOK ACCENT on a different path while the standalone
    belt was eaten by the caps. Two objects, one word — the label now separates them."""
    from mart_mcp.server import _catalog_tier_line

    line = _catalog_tier_line({"per_need": [{"category": "belts", "served_tier": "1"}]})
    assert "tiers (standalone):" in line and "belts t1" in line


def test_the_looks_selector_names_the_tokens_it_matched_on():
    """`tier15_tags` and `tokens` have been in the look-selection trace since R4 Pass B and R5 Pass D
    and neither was ever rendered, so the line said a look matched without saying what it matched
    ON — unreadable the moment two looks match on different tokens, which the 21-token vocabulary
    makes common."""
    from mart_mcp.server import _look_selection_line

    line = _look_selection_line(
        {
            "look_selection": {
                "pool_size": 4,
                "tier15_matched": ["rugged_casual_fall"],
                "tier15_tags": ["outdoor", "workwear"],
                "lexical_matched": ["streetwear_everyday"],
                "tokens": ["baggy"],
            }
        }
    )
    assert "string-matched rugged_casual_fall on outdoor, workwear" in line
    assert "token-matched streetwear_everyday on baggy" in line


# --- board 90: the vocabulary can name a dress -----------------------------------------------
#
# `canonical_category("dresses")` returned None until now. Because `best_categories` decides
# CONSIDERATION and not ranking, a dress house could not be looked at — and because the generator
# had no such category either, a women's feed could not ask for a dress at all.


def test_dresses_and_skirts_exist_in_every_place_a_category_has_to_exist():
    """FIVE places, not the three that were obvious. A category that exists in only some of them is
    worse than one that does not exist at all, because it validates and then never serves."""
    from services.fashion.brand_graph_schema import CANONICAL_CATEGORIES, canonical_category
    from services.mart.harness.brand_gate import _CATEGORY_TO_GRAPH
    from services.mart.harness.need_generator import _CATEGORY_TERMS
    from services.mart.retrieval.taxonomy import taxonomy_ids_for

    for cat in ("dresses", "skirts"):
        assert cat in CANONICAL_CATEGORIES, f"{cat}: a brand cannot claim the shelf"
        assert cat in _CATEGORY_TERMS, f"{cat}: the generator can never emit the need"
        assert _CATEGORY_TO_GRAPH.get(cat) == cat, f"{cat}: the need resolves to no graph shelf"
        assert taxonomy_ids_for(cat), f"{cat}: tier 2 would take tier2_skipped_unmapped"

    # Aliases, so an authored row can say "dress" or "midi_dress" and still resolve.
    assert canonical_category("dress") == "dresses"
    assert canonical_category("midi_skirt") == "skirts"
    # `blouses` deliberately absent — it collapses into shirts honestly (board 90).
    assert canonical_category("blouses") is None


def test_a_mens_drop_can_never_be_widened_into_a_dress():
    """THE HAZARD THIS PASS INTRODUCED, guarded where it was introduced.

    `_widen_categories` is mechanical — it walks `_CATEGORY_TERMS` and takes the first free
    category with no idea who the feed is for. That was safe while every category was
    gender-neutral. It stopped being safe the moment `dresses` existed, and the title backstop
    would not reliably catch the result: a dress whose title carries no gender word is exactly the
    hole `_WRONG_GENDER` is pinned as having.

    Ordering `dresses`/`skirts` last in the vocabulary is the mitigation; this is the fix. Asserted
    at the position where it actually bites — with everything above them already used, so the
    chooser is forced to reach them."""
    from services.mart.harness.feed_blend import _widen_categories

    class _Need:
        def __init__(self, category, gender):
            self.category = category
            self.user_context = {"gender": gender}

    used = [
        "tees",
        "knitwear",
        "shirts",
        "sweatshirts",
        "denim",
        "trousers",
        "chinos",
        "sweatpants",
        "shorts",
        "outerwear",
        "sneakers",
        "boots",
        "belts",
        "scarves",
        "hats",
    ]
    blend = {"items": [], "looks": []}

    assert _widen_categories(blend, [_Need(c, "men") for c in used], 3) == []
    assert _widen_categories(blend, [_Need(c, "women") for c in used], 3) == ["dresses", "skirts"]
    # No gender at all (a frozen arm, a direct caller) keeps today's unrestricted behaviour.
    assert _widen_categories(blend, [_Need(c, None) for c in used], 3) == ["dresses", "skirts"]


def test_a_womens_generator_can_actually_ask_for_a_dress():
    """BOARD 98 — THE SIXTH VOCABULARY, and the reason `dresses` shipped inert.

    `_CATEGORY_TERMS`, `CANONICAL_CATEGORIES`, `_CATEGORY_TO_GRAPH` and `taxonomy.py` all describe
    what the system UNDERSTANDS. `_BASE_CATEGORIES` is what the generator may ASK FOR, and it is a
    different list — so the category was legible everywhere downstream and unrequestable at the
    source. Measured across four women's drops: the generator never emitted `dresses`, two personas
    had the word in their own taste string, and all four authored dress houses served nothing.

    Asserted on the PROMPT, not just the pool, because the prompt is what the model actually sees —
    the same emitting-is-not-printing distinction the report line taught."""
    from services.mart.harness.need_generator import _category_pool, build_generation_prompt

    womens = _category_pool({"gender": "women"})
    assert "dresses" in womens and "skirts" in womens
    assert "dresses" in build_generation_prompt({"gender": "women", "taste_identity": "prairie dresses"}, n=7)

    # And a men's pool must not offer them — the hazard fixed at its SOURCE rather than only at the
    # widening chooser, which stays as defence in depth (board 90).
    mens = _category_pool({"gender": "men"})
    assert "dresses" not in mens and "skirts" not in mens
    assert "dresses" not in build_generation_prompt({"gender": "men", "taste_identity": "rugged workwear"}, n=7)

    # The gender-conditional pieces that were already here keep their behaviour.
    assert "watches" in mens and "watches" not in womens
    assert "jewelry" in womens


# --- board 102: the fit floor -----------------------------------------------------------------
#
# Marcus's option (c): seat only brands the lane actually matched, backfilled to `min_brands`.
# The rule it enforces is his — a wrong-but-vouched item is worse than a right-but-unknown one —
# and it does not stop being true because the user is a man.


def _pool(taste, category, gender="women"):
    spec = ProductSpec(
        spec_id="s",
        query="q",
        intent="vouched",
        category=category,
        constraints={"currency": "USD"},
        user_context={"gender": gender, "taste_identity": taste, "owned_brands": []},
    )
    return select_brands(spec, BrandGraph())


_ROMANTIC = "romantic feminine, vintage prints, prairie dresses, soft silhouettes"
_MINIMALIST = "minimalist, clean, elevated basics"
_RICHARD = "refined casual, quality-first, investment dressing, premium fabrics"


def test_a_lane_that_matches_nothing_steers_nothing_and_says_why():
    """The Cotopaxi case. Every candidate in the romantic hats pool was fit 0.000 — nothing matched
    — and the gate seated six brands anyway, ordered by tag mass, because `fit` was a RANKING
    quantity with no floor under it.

    Returning [] routes the need to the open-web requery, which is the path `select_brands`' own
    docstring already documents. `reason` has to distinguish that from a category with no graph
    MAPPING: two different states that both return [], and an instrument that cannot tell them
    apart is exactly the defect this round keeps finding."""
    picked, debug = _pool(_ROMANTIC, "hats")
    assert picked == [], "a lane with no taste basis must not steer"
    assert "fit floor" in debug["reason"]
    assert debug["fit_floor"] == {"applied": True, "on_lane": 0, "padded": 0, "pool": debug["fit_floor"]["pool"]}
    assert debug["fit_floor"]["pool"] > 0, "the pool was non-empty — this is a floor cut, not an empty shelf"

    # ...and it is distinguishable from the no-mapping state, which also returns [].
    _, nomap = _pool(_ROMANTIC, "not_a_category")
    assert nomap.get("reason") and "graph-category mapping" in nomap["reason"]
    assert "fit_floor" not in nomap


def test_a_partial_match_seats_three_not_six():
    """Option (c) over strict positives, and Marcus's reason: a one-brand OR-filter retrieves almost
    nothing and burns the requery anyway. The lane matches some of the shelf, so it seats those
    plus filler up to `min_brands` — not the six it used to, and not the bare matches strict would
    give.

    BOARD 106: this said "matches exactly one brand" and the romantic lane then matched TWO, because
    `print-led` landed and her own taste string says "vintage PRINTS". Her lane went {romantic} ->
    {romantic, print-led}, which is the token doing precisely what it was added for. The claim is the
    SEATING RULE, so it is asserted against the measured match count rather than a hardcoded one.

    BOARD 125: THE FIXTURE MOVED FROM `knitwear` TO `outerwear`, and the guard below is what caught
    it. Four women's houses were authored (sezane, ganni, doen, reformation) and all four carry
    knitwear, so the romantic lane there went 2 -> 6 — a FULL match, which tests nothing about
    padding. `outerwear` is the cell that still matches partially: 2 on-lane, padded to 3.

    Twice now this fixture has been invalidated by the graph growing under it, which is the class
    test_mart_r4_pass_c names: a fixture chosen because it is PARTIAL is a fixture a later authoring
    pass can silently revoke. The guard assertion is what keeps that loud rather than vacuous, so it
    stays first and the re-point is recorded here rather than done quietly."""
    picked, debug = _pool(_ROMANTIC, "outerwear")
    on_lane = debug["fit_floor"]["on_lane"]
    assert 0 < on_lane < 3, "fixture guard: this must be a PARTIAL match or it tests nothing"
    assert len(picked) == 3, "positives padded up to min_brands, never to max_brands"
    assert debug["fit_floor"]["padded"] == 3 - on_lane
    assert debug["fit_floor"]["applied"] is True

    # The lane really did gain the new token — pinned, because it is why the count moved.
    from services.mart.harness.brand_gate import _parse_taste

    assert _parse_taste(_ROMANTIC) == {"romantic", "print-led"}


def test_a_lane_with_depth_is_untouched():
    """THE REGRESSION HALF. Richard matches on every category, so the floor must change nothing for
    him — he is CD's control persona and the stop condition says he must not move at all."""
    for category in ("knitwear", "trousers", "tees", "outerwear", "shirts", "boots", "hats"):
        picked, debug = _pool(_RICHARD, category, gender="men")
        assert len(picked) == 6, f"{category}: richard should keep a full steer"
        assert debug["fit_floor"]["applied"] is False, f"{category}: the floor must not fire on a deep lane"
        assert debug["fit_floor"]["dropped"] == 0


def test_a_demoted_brand_is_never_backfilled_in():
    """`== 0`, not `<= 0`. A brand at NEGATIVE fit was dialled down by a rejection, and letting fit
    go negative is precisely so it sinks. Backfilling one in as padding would re-admit what the user
    asked to see less of — the padding pool is brands the lane is SILENT about, not brands it spoke
    against."""
    import inspect

    from services.mart.harness import brand_gate

    src = inspect.getsource(brand_gate.select_brands)
    assert "padding = sorted((t for t in scored if t[0] == 0)" in src

    # Behavioural half: a lane whose only extra candidates are demoted keeps its size honest.
    spec = ProductSpec(
        spec_id="s",
        query="q",
        intent="vouched",
        category="tees",
        constraints={"currency": "USD"},
        user_context={
            "gender": "men",
            "taste_identity": "streetwear",
            "owned_brands": [],
            "mart_signals": {"away": ["streetwear"]},
        },
    )
    picked, _ = select_brands(spec, BrandGraph())
    graph = BrandGraph()
    for b in picked:
        assert "streetwear" not in (graph.brands[b].get("taste_directions") or []), (
            f"{b} carries the dialled-down tag and was seated anyway"
        )


# --- board 106: both instruments have to REACH THE PAGE ------------------------------------
#
# The floor landed and rendered nowhere; the looks_note fix shipped INERT. CD read a drop the floor
# had visibly rewritten and could not find a number saying where it fired, and read the same
# wrong-cause looks message a second time. Both are asserted on the RENDERED artefact here, because
# asserting the dict is what let both through.


def test_the_fit_floor_reaches_the_rendered_report():
    """Ninth instance of the render-nowhere class, and the one my own rule names: an instrument is
    not done when it is emitted, only when it is printed.

    Rendered on the BLEND summary rather than a per-need row, because `_diag_need_line` is reached
    only by `_feed_board` and `_feed_report_html` — a blended drop calls neither. Emitting into a
    function this report never calls is exactly how it went missing."""
    from mart_mcp.server import _fit_floor_line

    line = _fit_floor_line(
        {
            "per_need": [
                # matched nothing -> [] -> requery
                {"category": "hats", "fit_floor": {"applied": True, "on_lane": 0, "padded": 0}, "selected_brands": []},
                # matched one, padded to min_brands
                {"category": "knitwear", "fit_floor": {"applied": True, "on_lane": 1, "padded": 2}},
                # deep lane, floor did nothing -> must not appear
                {"category": "tees", "fit_floor": {"applied": False, "on_lane": 6, "padded": 0}},
            ]
        }
    )
    assert "fit floor:" in line
    assert "no-steer hats" in line, "a lane the floor emptied must be named"
    assert "padded knitwear 1+2" in line, "a padded lane must show how many matched"
    assert "tees" not in line, "a lane the floor did not touch must not print"

    # Sparse: a drop where the floor never fired prints nothing at all.
    assert _fit_floor_line({"per_need": [{"category": "tees"}]}) == ""
    assert _fit_floor_line({}) == ""


def test_the_fit_floor_line_is_actually_wired_into_the_page():
    """THE HALF THE TEST ABOVE CANNOT PROVE, and I only found it by reintroducing the bug: calling
    `_fit_floor_line` directly shows the string is BUILT, not that anything prints it. Deleting the
    call from the summary left the test above green — which is precisely the emitted-but-not-printed
    failure this whole fix exists for, reproduced inside its own test.

    So this renders the real report and greps the HTML."""
    from mart_mcp.server import _blend_report_html

    html = _blend_report_html(
        [
            {
                "who": {"persona_id": "romantic"},
                "ratio": "0:3",
                "looks_included": 0,
                "looks_requested": 2,
                "standalone_included": 3,
                "size": 3,
                "thin": True,
                "origins": {},
                "looks": [],
                "items": [],
                "per_need": [
                    {
                        "category": "hats",
                        "fit_floor": {"applied": True, "on_lane": 0, "padded": 0},
                        "selected_brands": [],
                    },
                    {"category": "knitwear", "fit_floor": {"applied": True, "on_lane": 1, "padded": 2}},
                ],
            }
        ]
    )
    assert "fit floor:" in html, "the floor line is built but nothing on the page calls it"
    assert "no-steer hats" in html and "padded knitwear 1+2" in html


def test_the_looks_note_names_the_real_cause_and_reads_the_profile():
    """SHIPPED INERT AT BOARD 102 AND I REPORTED IT AS LANDED.

    It took `who` — the display dict, `{"source": "inline"}` or `{"persona_id", "name", "tier"}` —
    which has never carried a gender. So it read "" on every real call, fell through to the file
    note, and CD read the same wrong-cause message on the next drop. The gender lives on the
    PROFILE. Asserted with a real persona profile rather than a hand-built dict, because a
    hand-built dict is what made the first version look correct."""
    from mart_mcp.server import _looks_note
    from services.mart.harness.personas import get_persona

    womens = _looks_note({"looks_available": 0}, get_persona("ava").profile("cold"))
    assert "authored for women" in womens
    assert "PR #270" not in womens, "a women's drop must not be sent to merge a file that is present"
    assert "gender filter" in womens

    # A men's drop with no looks IS the file case, and keeps the original message.
    mens = _looks_note({"looks_available": 0}, get_persona("marcus").profile("cold"))
    assert "PR #270" in mens

    # The display dict must not be what this reads — passing it must not silently produce the
    # men's message for a woman, which is the exact failure being fixed.
    assert _looks_note({"looks_available": 0}, {"persona_id": "ava", "name": "Ava"}) == mens


def test_the_floor_trace_survives_the_hand_maintained_per_need_copy():
    """`feed.py` copies gate debug into the per-need row through a hand-maintained key list — the
    mechanism that already dropped `eliminated_by_gender` and `taste_tags`. `fit_floor` is the
    fourth field to ride it, and the render above is worthless if the carry is missing."""
    import inspect

    from services.mart.harness import feed

    src = inspect.getsource(feed)
    assert '"fit_floor": gate["fit_floor"]' in src
    assert 'if gate.get("fit_floor")' in src, "present-only — the row persists into users.mart_state"
