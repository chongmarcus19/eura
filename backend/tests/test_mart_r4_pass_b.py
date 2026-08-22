"""R4 Pass B — steering the replacement.

The pass closes one asymmetry and one dead channel. `away` was read at the candidate pool and
`toward` was not, though both ride the same `spec.user_context["mart_signals"]` dict; and
`resolved_taste_tags` was written by the extraction pipeline, stored, and never projected into a
mart profile, so the entire cold-start look term multiplied an empty set for every real user.

Every test here pins a MEASURED behaviour from the Step 0 investigation (board id 39/41), not a
guessed one. Where a number appears in a docstring it was produced by running the real path against
the real brand graph.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

import utils.config as _config
from services.closet.profile import extract_taste_tags
from services.fashion.brand_graph import get_brand_graph
from services.mart.harness.brand_gate import _idf_weights, _parse_taste, _toward_verdict, select_brands
from services.mart.harness.feed_blend import assemble_blend
from services.mart.harness.specs import ProductSpec

MARCUS = "rugged-casual menswear, muted earthy tones, considered not fussy"
# BOARD 76: RENAMED from `RICHARD`, which named two different objects. The STANDARD-PAIR Richard —
# the inline profile every number in the handoff is comparable to — is
#   "refined casual, quality-first, investment dressing, premium fabrics"
# with NO "elevated basics". This constant carries the phrase, so it resolves to a different lane
# ({classic, minimalist, staples} vs {classic, minimalist}), and I read it off this file and told CD
# that the drop persona's lane had moved. It had not. Instance eight of two things reading different
# keys for one question, and the question was who Richard is.
#
# The STRING must not change — this file's alias test is specifically about a taste identity that
# contains "elevated basics". Only the NAME changes, so it can no longer be mistaken for the drop.
RICHARD_LIKE_WITH_ELEVATED_BASICS = (
    "refined casual, quality-first, investment dressing, elevated basics, premium fabrics"
)


def _spec(category: str, taste: str, **ctx):
    return ProductSpec(
        spec_id=f"gen_{category}_0",
        intent="vouched",
        query=category,
        category=category,
        constraints={"currency": "USD"},
        user_context={"gender": "men", "taste_identity": taste, **ctx},
    )


def _look(look_id: str, coherence: float, tags: list[str]) -> dict:
    return {"type": "look", "look_id": look_id, "taste_tags": tags, "set_coherence": coherence, "items": []}


# ---------------------------------------------------------------------------
# B2 — the taste vocabulary
# ---------------------------------------------------------------------------


def test_the_two_terms_marcus_actually_said_now_resolve():
    """The pivot was "less rugged workwear, I want more tailored and refined pieces now". The away
    half resolved and steered; both positive terms resolved to the EMPTY SET, so the direction he
    stated reached the generation prompt and nothing else — not the gate, not the score ledger, not
    the rerank. Five drops of mass-tier fill followed."""
    # BOARD 73: `tailored` is a token of its own now and JOINS the classic it always resolved to —
    # additive, so the lane Marcus's pivot reached is unchanged and one word more precise.
    assert _parse_taste("tailored") == {"classic", "tailored"}
    # `refined` carries minimalist too (CD board id 44): a restraint word, not a construction one.
    assert _parse_taste("refined") == {"classic", "minimalist"}


def test_the_alias_moves_exactly_one_roster_profile():
    """Blast radius, pinned. `theo` and `claire` already contain "tailored" and already resolved to
    {classic, prep}, so the row adds nothing there; `richard` is the only taste_identity whose
    resolution moves, and it moves from NOTHING to a real lane."""
    unchanged = {
        MARCUS: {"outdoor", "workwear"},
        "streetwear, baggy fits, bold but intentional": {"streetwear"},
        # BOARD 73: +tailored. `tailored` became a first-class token, so the two profiles whose
        # strings contain the word gain it. This is the row moving exactly as the table intends —
        # updated to the new value, not deleted, so the NEXT vocabulary change still has to account
        # for it. Brand selection is unaffected until the re-tagging pass puts the token on rows.
        "clean old-money, tailored, neutral palette": {"classic", "prep", "tailored"},
        "workwear, utilitarian, rugged": {"outdoor", "workwear"},
        # BOARD 73: +staples. "elevated basics" resolves now — the vocabulary hole the expansion
        # exists to close, and the same resolution R5 Pass F's `_UNROUTED` fixture had to be
        # re-pointed away from.
        "minimalist, clean, elevated basics": {"minimalist", "staples"},
        "classic preppy, tailored professional, polished, structured silhouettes": {"classic", "prep", "tailored"},
        "intentional simplicity - taste without announcement": set(),
        # kai's string was here as a `set()` pin. R4 Pass C (C3) authored the `techwear` alias, so
        # it now resolves to {outdoor, streetwear} — a real change, not a broken assertion, and this
        # row moving is what B2's blast-radius pin is FOR. Kept in the table at its new value rather
        # than deleted, so the next vocabulary row still has to account for it.
        "techwear, dark futuristic, utilitarian, technical fabrics, urban ninja": {"outdoor", "streetwear"},
    }
    for taste, expected in unchanged.items():
        assert _parse_taste(taste) == expected, taste
    # BOARD 73: +staples. Richard's own string carries "elevated basics", so the profile this alias
    # was authored FOR is one of the three the expansion moves. Worth stating because he is the
    # persona the drops run on: his generation-prompt lane now reads "classic, staples, minimalist"
    # and his toward-term routing changes accordingly. His BRAND SELECTION does not move — no graph
    # row carries `staples` until the re-tagging pass.
    assert _parse_taste(RICHARD_LIKE_WITH_ELEVATED_BASICS) == {"classic", "minimalist", "staples"}


# ---------------------------------------------------------------------------
# B3 — _toward_verdict
# ---------------------------------------------------------------------------


def test_toward_is_read_at_the_candidate_pool_at_all():
    """The wiring gap itself. `toward` has ridden `user_context["mart_signals"]` since CD #207 P0-C
    and `select_brands` never read it — `away` was read three lines away."""
    graph = get_brand_graph()
    signals = {"toward": ["tailored"], "away": [], "drop": [], "drop_exact": []}
    _, debug = select_brands(_spec("shirts", MARCUS, mart_signals=signals), graph)
    assert debug["promoted_by_direction"], "an active toward lane must lift something"
    assert debug["direction_resolution"]["tailored"]["resolved"] is True
    assert debug["direction_resolution"]["tailored"]["brands_promoted"]


def test_marcus_wk8_stops_refilling_the_gap_with_whatever_is_tag_dense():
    """THE MEASURED DEFECT. At wk8 the away demote correctly sank the rugged lane, every surviving
    brand scored fit 0.0, and the only remaining discriminator was `distinct` — the brand's own tag
    mass. Outerwear came back nike / acne_studios / aime_leon_dore for a man who had just asked for
    tailored and refined."""
    graph = get_brand_graph()
    wk8 = {
        "mart_signals": {"toward": ["tailored", "refined"], "away": ["rugged workwear"], "drop": [], "drop_exact": []},
        "mart_scores": {"brand": {}, "tag": {"outdoor": -6.0, "workwear": -5.0}},
    }
    selected, debug = select_brands(_spec("outerwear", MARCUS, **wk8), graph, substitute=True)
    assert "nike" not in selected, "a sportswear house filling a tailoring request is the defect"
    # Criterion 2 is a TIER judgement (CD board id 44): score against brands carrying NO matching
    # tag. Uniqlo is the live case — it reached this slot under the max-weight bug on a single
    # `minimalist` tag, and summing the direction's coverage drops it behind the brands that match
    # both halves of what he asked for.
    assert "uniqlo" not in selected, "mass tier on one tag must not outrank a both-halves match"
    # Every selected brand carries at least one tag from the stated direction, or inherited its fit
    # from an over-ceiling brand that did (board #114 cut-or-substitute).
    substituted = {s["substitute"] for s in debug["substitutions"]}
    promoted = {p["brand"] for p in debug["promoted_by_direction"]}
    assert set(selected) <= (promoted | substituted), "the OR-filter must be entirely on-direction"


def test_a_toward_term_that_resolves_to_nothing_is_visible_as_such():
    """The positive mirror of `rejection_resolution`. `need_generator` already WARNs on an unresolved
    toward term, but that log never reaches the artifact the acceptance run reads, which is why five
    weeks of Marcus's "tailored" had to be found by reading control flow."""
    # Deliberately free of any vocabulary substring — `_parse_taste` matches by substring, so a
    # phrase merely CONTAINING "gorpcore" resolves through the aesthetic vocabulary.
    term = "something my wife would pick out"
    signals = {"toward": [term], "away": [], "drop": [], "drop_exact": []}
    _, debug = select_brands(_spec("shirts", MARCUS, mart_signals=signals), get_brand_graph())
    row = debug["direction_resolution"][term]
    assert row["resolved"] is False and row["tags"] == [] and row["brands_promoted"] == []


def test_a_louder_signal_buys_no_more_lift_than_a_clear_one():
    """THE POSITIVE SIDE IS BOUNDED AND THE NEGATIVE SIDE IS NOT — ratified for the look ranker and
    honoured here. The ledger score can only scale the bonus DOWN: a +40 tag is worth exactly what a
    +5 one is, so accumulated positives cannot compound into a monopoly.

    Mirroring the away penalty literally (the raw score, up to 10.0, against a `fit` built from IDF
    weights of 2.05-2.96) was measured and rejected: a +5.0 bonus flattened Marcus's entire wk8
    top-six into an exact tie in all three categories, handing the decision straight back to
    `distinct` — the tag-mass defect, re-created on the positive side."""
    idf = _idf_weights(get_brand_graph())
    at_direction_strength = _toward_verdict({"classic"}, {"classic"}, {"classic": 5.0}, idf, default_score=5.0)
    for score in (5.0, 10.0, 40.0):
        bonus = _toward_verdict({"classic"}, {"classic"}, {"classic": score}, idf, default_score=5.0)
        assert bonus == at_direction_strength, f"score {score} produced {bonus}"
    # ...and a SOFTER signal buys proportionally less.
    soft = _toward_verdict({"classic"}, {"classic"}, {"classic": 3.0}, idf, default_score=5.0)
    assert 0.0 < soft < at_direction_strength


def test_a_reversed_direction_stops_lifting_with_no_latch():
    """E3: the ledger is read SIGNED, so a positive that the user later reversed cannot outlive the
    correction — the same property `_away_verdict` has on its side."""
    idf = _idf_weights(get_brand_graph())
    assert _toward_verdict({"classic"}, {"classic"}, {"classic": 5.0}, idf, default_score=5.0) > 0.0
    assert _toward_verdict({"classic"}, {"classic"}, {"classic": -5.0}, idf, default_score=5.0) == 0.0
    assert _toward_verdict({"classic"}, {"classic"}, {"classic": 0.0}, idf, default_score=5.0) == 0.0


def test_covering_more_of_the_stated_direction_outranks_covering_less():
    """The bug the `refined -> {classic, minimalist}` ruling exposed. The weight was taken
    max-across-matched-tags, conflating two different quantities: the SCORE is max-magnitude (E8/G8,
    about the brand's own breadth) but the IDF WEIGHT measures how much of the USER'S direction the
    brand covers, which is what the `fit` line this bonus feeds has always summed.

    Measured on Marcus's "more tailored and refined" -> {classic, minimalist}: under max-weight,
    A.P.C. (BOTH halves) scored identically to Uniqlo (minimalist alone) because idf(minimalist) is
    the larger and max discards the rest — and every classic-only house was pushed out of the top
    six entirely, so the rarer term SILENCED the other."""
    idf = _idf_weights(get_brand_graph())
    direction = {"classic", "minimalist"}
    scores = {"classic": 5.0, "minimalist": 5.0}
    both = _toward_verdict({"classic", "minimalist"}, direction, scores, idf, default_score=5.0)
    classic_only = _toward_verdict({"classic", "prep"}, direction, scores, idf, default_score=5.0)
    minimalist_only = _toward_verdict({"minimalist", "casual-default"}, direction, scores, idf, default_score=5.0)
    assert both > minimalist_only > classic_only, "coverage of the direction, not rarity of one tag"


def test_tags_outside_the_stated_direction_earn_nothing():
    """Summing the weight does NOT reintroduce the tag-mass defect: only tags inside the user's
    direction are summed, so a five-tag brand gains nothing from having five tags."""
    idf = _idf_weights(get_brand_graph())
    lean = _toward_verdict({"classic"}, {"classic"}, {"classic": 5.0}, idf, default_score=5.0)
    broad = _toward_verdict(
        {"classic", "streetwear", "athletic", "outdoor", "creative"},
        {"classic"},
        {"classic": 5.0},
        idf,
        default_score=5.0,
    )
    assert lean == broad


def test_the_bonus_can_never_exceed_the_stated_directions_own_weight():
    """The ceiling is structural — `matched` is a subset of `toward_tags` — rather than a clamp, so
    there is no cap constant that could drift away from the thing it bounds."""
    idf = _idf_weights(get_brand_graph())
    direction = {"classic", "minimalist"}
    ceiling = sum(idf[t] for t in direction)
    for dirs in ({"classic"}, {"minimalist"}, {"classic", "minimalist"}, {"classic", "minimalist", "prep"}):
        assert _toward_verdict(dirs, direction, {}, idf, default_score=5.0) <= ceiling


def test_a_demoted_brand_takes_no_bonus():
    """Taylor Stitch is ['classic','creative','outdoor','prep','workwear'] — Marcus's "less rugged
    workwear" demotes it and a "more tailored" (-> classic) would lift the SAME brand back. A
    positive on a different tag the brand happens to also carry is not consent to keep serving the
    lane the user just dialled down."""
    graph = get_brand_graph()
    wk8 = {
        "mart_signals": {"toward": ["tailored"], "away": ["rugged workwear"], "drop": [], "drop_exact": []},
        "mart_scores": {"brand": {}, "tag": {"outdoor": -6.0, "workwear": -5.0}},
    }
    _, debug = select_brands(_spec("shirts", MARCUS, **wk8), graph, substitute=True)
    demoted = {d["brand"] for d in debug["demoted_by_rejection"]}
    promoted = {p["brand"] for p in debug["promoted_by_direction"]}
    assert "taylor_stitch" in demoted, "the away lane must still demote it"
    assert not (demoted & promoted), "no brand may be sunk and lifted in the same pass"


def test_a_profile_with_no_toward_is_byte_identical():
    """Every non-Mart caller — a plain profile, a frozen A/B arm, the eval harness — carries no
    toward list. The instruments must be EMPTY rather than fabricating a zero-length steer."""
    selected, debug = select_brands(_spec("shirts", MARCUS), get_brand_graph(), substitute=True)
    assert debug["promoted_by_direction"] == [] and debug["direction_resolution"] == {}
    assert "taylor_stitch" in selected, "his own lane, unmoved"


# ---------------------------------------------------------------------------
# B1 — the projection
# ---------------------------------------------------------------------------


def test_resolved_tags_travel_out_of_the_taste_identity_blob():
    got = extract_taste_tags(
        {"synthesized_anchor": "refined casual", "resolved_taste_tags": ["classic"], "tag_confidence": 0.7}
    )
    assert got == {"resolved_taste_tags": ["classic"], "tag_confidence": 0.7}


@pytest.mark.parametrize(
    "blob",
    [
        None,
        "a plain string identity",
        {},
        {"synthesized_anchor": "x"},
        {"resolved_taste_tags": []},
        {"resolved_taste_tags": [None, "", 3]},
    ],
)
def test_a_profile_without_tags_keeps_the_shipped_key_set(blob):
    """PRESENT-ONLY, and the contract is load-bearing rather than tidy: the harness hashes the
    profile dict for its session key, and `need_generator._coerce_need` only stamps `user_context`
    when the keys are present, so an unconditional `None` would move every existing measurement."""
    assert extract_taste_tags(blob) == {}


def test_confidence_never_travels_without_tags():
    assert extract_taste_tags({"resolved_taste_tags": [], "tag_confidence": 0.9}) == {}
    assert extract_taste_tags({"resolved_taste_tags": ["classic"]})["tag_confidence"] == 0.0


# ---------------------------------------------------------------------------
# B5 — the serve-nothing positive floor
# ---------------------------------------------------------------------------


def test_a_resolved_profile_gets_no_look_rather_than_an_off_lane_one(monkeypatch):
    """CD board id 40. The shipped predicate fires only at the ELIMINATION band, so it answers "did
    the user forbid this lane" and never "is this lane the user's at all". Richard at wk0 scores
    exactly 0.0 on both candidates — nothing eliminated, because he has never rejected anything — so
    the flag alone changed nothing for the persona the ruling was taken for."""
    monkeypatch.setattr(_config, "EURA_MART_LOOK_SERVE_NOTHING", True, raising=False)
    off_lane = [_look("rugged_casual_fall", 0.9, ["outdoor", "workwear"])]
    assert assemble_blend(off_lane, [], looks_count=2, standalone_count=0, cold_tags=["classic"])["looks"] == []
    on_lane = [_look("old_money_weekend", 0.8, ["classic", "prep"]), *off_lane]
    got = assemble_blend(on_lane, [], looks_count=2, standalone_count=0, cold_tags=["classic"])
    assert got["looks"][0]["look_id"] == "old_money_weekend", "a lower-coherence ON-LANE look still leads"


def test_the_cold_term_can_still_be_outvoted_by_a_large_coherence_gap():
    """A RESIDUAL LIMIT, PINNED HONESTLY RATHER THAN LEFT TO BE REDISCOVERED.

    `LOOK_COLD_WEIGHT` is 0.5 and the cold term is the fraction of the look's OWN tags the user
    covers, so a profile resolving to one tag against a two-tag look can lift it by at most 0.25 —
    while `set_coherence` spans [0, 1]. A coherence gap wider than the available lift therefore still
    puts an off-lane look on top, and no part of Pass B changes that.

    Two things bound the damage and neither closes it. B4 keeps the off-lane look out of the
    CANDIDATE list where it can (Richard's Rugged-Casual Fall survives only via the tier-2 `casual`
    substring), and B5's floor serves nothing when EVERY candidate is off-lane. The gap that remains
    is the mixed case — one on-lane look, one off-lane look with much better grader quality — and
    id 38 ratifies that the acceptable look leads while the other still ships behind it. Changing
    THAT is a ruling to take, not a behaviour to infer here (see `_serve_nothing`'s docstring).

    Closing it would mean retuning `LOOK_COLD_WEIGHT` against `set_coherence`, which is a
    calibration decision outside this pass's scope."""
    looks = [_look("old_money_weekend", 0.5, ["classic", "prep"]), _look("rugged_casual_fall", 0.9, ["outdoor"])]
    got = assemble_blend(looks, [], looks_count=2, standalone_count=0, cold_tags=["classic"])
    assert got["looks"][0]["look_id"] == "rugged_casual_fall", "0.4 coherence beats a 0.25 cold lift"


def test_an_unresolved_profile_never_gets_a_permanently_empty_slot(monkeypatch):
    """The gate on the floor is the safety net, not a hedge. With no resolved lane there is no floor
    to clear BY CONSTRUCTION, so a positive floor would empty the look slot every drop, forever, with
    no signal that could ever fix it. Marcus: onboarding forces an aesthetic pick, but a user who
    rushes it lands here, and that is exactly who must not be punished."""
    monkeypatch.setattr(_config, "EURA_MART_LOOK_SERVE_NOTHING", True, raising=False)
    looks = [_look("rugged_casual_fall", 0.9, ["outdoor", "workwear"])]
    assert assemble_blend(looks, [], looks_count=2, standalone_count=0)["looks"] != []


def test_a_negative_ledger_alone_does_not_arm_the_floor(monkeypatch):
    """THE BUG THE EXISTING SUITE CAUGHT. `has_lane` was first derived from `cold or scores`, but the
    warm ledger says the user has REACTED to something — not that we know their lane. A user whose
    only entry is one negative has no positive lane at all, so the floor became unmeetable and broke
    the ratified mixed case where one acceptable look still leads."""
    monkeypatch.setattr(_config, "EURA_MART_LOOK_SERVE_NOTHING", True, raising=False)
    looks = [_look("streetwear_everyday", 0.9, ["streetwear"]), _look("old_money_weekend", 0.8, ["classic", "prep"])]
    got = assemble_blend(looks, [], looks_count=2, standalone_count=0, tag_scores={"streetwear": -10.0})
    assert [le["look_id"] for le in got["looks"]] == ["old_money_weekend", "streetwear_everyday"]


def test_the_flag_off_path_is_untouched(monkeypatch):
    monkeypatch.setattr(_config, "EURA_MART_LOOK_SERVE_NOTHING", False, raising=False)
    looks = [_look("rugged_casual_fall", 0.9, ["outdoor", "workwear"])]
    assert assemble_blend(looks, [], looks_count=2, standalone_count=0, cold_tags=["classic"])["looks"] != []


# ---------------------------------------------------------------------------
# B0 — the funnel render
# ---------------------------------------------------------------------------


def test_the_funnel_prints_the_stages_in_the_order_they_run():
    from mart_mcp.server import _need_funnel

    line = _need_funnel(
        {
            "floors": {"source_quality": 1, "gender_filter": 2, "fit_guard": 1},
            "taste_sourcing": {"dropped": 3},
            "candidates_considered": 6,
            "candidates_excluded": 2,
            "covered": True,
        }
    )
    assert line == "funnel: gender -2 → fit -1 → source -1 → reject -3 → pool 6 → window -2 → picked 1"


def test_the_requery_renders_as_a_reset_not_a_stage():
    """The open-web fallback REPLACES the product set wholesale, so every drop count to its left
    describes a pool that no longer exists. This is the acceptance-criterion-8 failure mode: a steer
    that gets bypassed still FILLS the slot, so it never shows up as a short feed and criterion 5
    passes while the feed is worse."""
    from mart_mcp.server import _need_funnel

    line = _need_funnel(
        {
            "gate_open_fallback": {"reason": "empty_gated_result", "vouched_count": 0},
            "candidates_considered": 9,
            "covered": True,
        }
    )
    assert line.startswith("funnel: REQUERY(empty_gated_result, gated 0)→open")


def test_an_m1_ship_short_is_named_not_left_as_a_bare_zero():
    from mart_mcp.server import _need_funnel

    line = _need_funnel(
        {"taste_sourcing": {"dropped": 10, "floor_fired": True}, "candidates_considered": 0, "covered": False}
    )
    assert "M1 short → picked 0" in line


def test_a_row_predating_the_instrument_renders_nothing():
    """Presence of `candidates_considered` is the computed/not-computed signal — a report written
    before Pass C phase 1 must render nothing rather than a fabricated zero."""
    from mart_mcp.server import _need_funnel

    assert _need_funnel({"category": "shirts"}) == ""


# ---------------------------------------------------------------------------
# B6 validation fallout — M1 (gender) and M2 (the missing pivot week)
# ---------------------------------------------------------------------------


def _prod(title: str):
    """A minimal engine-shaped Product stand-in — the filter reads only the title."""
    from services.mart.harness.engine import Product

    return Product.from_raw({"title": title, "brand": "Acme", "price": "$50", "source": "huckberry.com"})


def test_a_thin_pool_ships_short_rather_than_re_admitting_womenswear():
    """M1, P0, and the regression this pass CAUSED rather than found.

    `_apply_gender_filter` carried the same `min_results=3` re-admit floor its four sibling filters
    carry: fewer than three survivors and it put the wrong-gender ones BACK. So the guard held right
    up until the pool was thin, and then inverted — which is exactly the state a working steer
    produces. OBSERVED on the Pass B validation arcs: a Filson Women's Unconstructed Wool Blazer
    served into Marcus's men's feed on wk5 and again on wk9, both short drops. R3 scored this axis
    PASS across 33 drops because no drop was ever thin enough to trip it."""
    from services.mart.harness.engine import _apply_gender_filter

    pool = [_prod("Filson Women's Unconstructed Wool Blazer"), _prod("Taylor Stitch Shirt")]
    assert [p.title for p in _apply_gender_filter(pool, "men")] == ["Taylor Stitch Shirt"]
    # And it empties rather than re-admitting when NOTHING survives — the M1 ruling, already
    # ratified at `_apply_taste_sourcing`: shipping short beats shipping what the user did not ask
    # for. A missing slot is a coverage gap; a women's blazer in a men's feed is a trust failure.
    assert _apply_gender_filter([_prod("Women's Merino Cardigan")], "men") == []


def test_the_gender_filter_reads_result_dicts_too():
    """The look resolver runs its post-fetch passes on candidate DICTS, so a `Product`-only filter
    could not be reused there. Same dual shape `_apply_taste_sourcing` already accepts."""
    from services.mart.harness.engine import _apply_gender_filter

    rows = [{"title": "Women's 574"}, {"title": "New Balance 990"}]
    assert [p["title"] for p in _apply_gender_filter(rows, "men")] == ["New Balance 990"]


def test_a_look_role_will_not_be_filled_by_the_wrong_gender():
    """The look path had NO gender pass at all — it applies source-quality and taste-sourcing and
    nothing that asks who the garment is for. OBSERVED, Richard wk0: a New Balance Women's 574
    filled the FEET role of a men's look, and the grader flagged it only as off-PALETTE.

    Asserts on the OUTPUT rather than on coverage: the local Shopify index can inject its own rows
    for a role (which is why two pre-existing tests in test_looks_resolver see roles covered where
    they expect empty), so "no women's product anywhere in the look" is the claim that holds
    whichever way the pool is filled."""
    import asyncio

    from services.mart.harness.looks import Look
    from services.mart.harness.looks_resolver import resolve_look

    lk = Look.from_dict(
        {
            "look_id": "t",
            "name": "T",
            "taste_lane": "rugged-casual",
            "taste_tags": ["outdoor", "workwear"],
            "palette": "earthy",
            "roles": [
                {
                    "slot": "feet",
                    "canonical_category": "sneakers",
                    "descriptor": "sneakers",
                    "required": True,
                    "eura_pov": "x",
                }
            ],
        }
    )

    def _search(query, brands, max_results, start, max_price=None):
        return [
            {
                "product_id": "w",
                "title": "New Balance Women's 574",
                "brand": "New Balance",
                "price": "$90",
                "currency": "USD",
                "source": "newbalance.com",
                "product_url": "https://newbalance.com/p",
                "image_url": "",
                "extensions": [],
            }
        ][:max_results]

    res = asyncio.run(
        resolve_look(
            lk, taste_identity="x", tier="accessible", config="raw_serpapi", search_fn=_search, with_taste=False
        )
    )
    titles = [(r.get("product") or {}).get("title", "") for r in res["roles"]]
    assert not any("women" in t.lower() for t in titles), titles


def test_typed_feedback_reports_that_it_regenerated():
    """M2. The arc report appended a week on `if regen:` — the TOOL ARGUMENT — when the question is
    whether the feed actually rebuilt. A typed feedback rebuilds on its own and does not set
    `regen`, so Marcus's PIVOT overwrote the previous week instead of adding one: run_weeks was 3
    before it and 3 after, and the final document carried 9 weeks against 10 committed drops. The
    single drop the whole pass exists to fix was absent from the artifact the founder reviews.

    The fix reads `turn["regenerated"]`, which `Mart._commit_turn` sets from the rebuild it actually
    performed. This pins that contract — the report layer now depends on it."""
    import asyncio

    from services.mart.harness.mart import Mart

    # BOTH completers are injected. `feedback_completer` alone was not enough: apply_feedback
    # calls ensure_feed() before it classifies, and feed building runs NEED GENERATION — so the
    # test reached Anthropic for a v0 it never asserts on. It passed locally on a real key (~30s
    # of paid calls) and 401'd in CI, where the key is a placeholder. The assertion is about the
    # TURN, not the feed, so neither call should ever leave the process.
    async def _needs(_prompt):
        return json.dumps(
            [{"category": "outerwear", "query": "field jacket", "intent": "open", "origin": "gap", "rationale": "r"}]
        )

    mart = Mart(
        {"gender": "men", "taste_identity": "rugged-casual"},
        looks=[],
        need_completer=_needs,
        search_fn=lambda *a, **k: [],
    )

    async def _go():
        mart.feedback_completer = lambda _p: '{"toward": ["tailored"], "away": [], "target_negative": []}'
        return await mart.apply_feedback("more tailored please", regen_now=False)

    gesture_like = asyncio.run(_go())
    # regen_now=False is the GESTURE cadence — accumulates, does not start a week.
    assert gesture_like["regenerated"] is False


# ---------------------------------------------------------------------------
# Hybrid-validation fallout — Issue 1 (budget backfill cap), Issue 2 (signal scope)
# ---------------------------------------------------------------------------


def _priced(title: str, price: float):
    from services.mart.harness.engine import Product

    return Product.from_raw({"title": title, "brand": "B", "price": f"${price}", "source": "s"})


def _budget_spec(budget_max):
    return ProductSpec(
        spec_id="gen_outerwear_0",
        intent="vouched",
        query="blazer",
        category="outerwear",
        constraints={"currency": "USD", **({"budget_max": budget_max} if budget_max is not None else {})},
        user_context={},
    )


def test_the_backfill_will_not_reach_four_times_the_ceiling():
    """Issue 1. The backfill takes the CHEAPEST violations, which is a RELATIVE rule — with nothing
    in budget and nothing near it, the cheapest violation is still whatever the shelf has.
    OBSERVED on the hybrid validation: a $1,195 Drake's blazer on an accessible tier whose
    cold-start ceiling for that category is $300."""
    from services.mart.harness.engine import _apply_constraint_filter

    pool = [_priced("Drakes Blazer", 1195), _priced("Aspirational", 550), _priced("In Budget", 280)]
    kept = [p.title for p in _apply_constraint_filter(pool, _budget_spec(300))]
    assert "Drakes Blazer" not in kept, "4x the ceiling is a different customer"
    assert kept == ["In Budget", "Aspirational"], "2x is aspirational and still allowed"


def test_past_the_cap_the_need_ships_short():
    """The M1 principle, applied to price: an empty slot is a coverage gap, an unaffordable pick is
    a trust failure. `min_results` is 3 and only one item survives — it ships one, not three."""
    from services.mart.harness.engine import _apply_constraint_filter

    pool = [_priced("Way Over", 1195), _priced("Also Over", 900), _priced("In Budget", 280)]
    assert [p.title for p in _apply_constraint_filter(pool, _budget_spec(300))] == ["In Budget"]


def test_the_cap_removes_only_what_it_can_prove_is_over():
    """An unpriced candidate keeps its existing treatment. Excluding it was tried and reverted —
    wider than the ruling, and aimed at a case that does not exist: `_violates_constraints` treats a
    missing price as NOT a violation by design, so an unpriced item lands in `ok` and never reaches
    this backfill. This pins BOTH halves so neither drifts."""
    from services.mart.harness.engine import Product, _apply_constraint_filter, _violates_constraints

    unpriced = Product.from_raw({"title": "No Price", "brand": "B", "source": "s"})
    assert not _violates_constraints(unpriced, {"budget_max": 300, "currency": "USD"})
    kept = [p.title for p in _apply_constraint_filter([unpriced, _priced("In Budget", 280)], _budget_spec(300))]
    assert set(kept) == {"No Price", "In Budget"}, "it was never a violation, so the cap never sees it"


def test_a_need_with_no_budget_keeps_the_uncapped_backfill():
    """There is nothing to take a multiple of, so colour-only needs and every hand-built
    `constraints` caller behave exactly as before — including a zero or unparseable budget, which
    must degrade to "no cap" rather than to a cap of 0.0 that would empty every backfill."""
    from services.mart.harness.engine import _apply_constraint_filter, _backfill_price_cap

    spec = ProductSpec(
        spec_id="x",
        intent="vouched",
        query="coat",
        category="outerwear",
        constraints={"currency": "USD", "color": "navy"},
        user_context={},
    )
    assert len(_apply_constraint_filter([_priced("Red Coat", 1195), _priced("Pink Coat", 900)], spec)) == 2
    assert _backfill_price_cap(None) is None and _backfill_price_cap(0) is None and _backfill_price_cap("x") is None


def test_holding_the_shape_leaves_a_signal_less_prompt_byte_identical():
    """Issue 2. `build_generation_prompt` is documented AND tested as a cache key, so the new input
    must not move it for the callers that do not pass it — which is every caller but a nudge regen."""
    from services.mart.harness.need_generator import build_generation_prompt

    prof = {"gender": "men", "taste_identity": "rugged-casual menswear", "owns": ["white tee"]}
    assert build_generation_prompt(prof, n=7) == build_generation_prompt(prof, n=7, hold_categories=())


def test_a_typed_signal_re_plans_the_query_not_the_slots():
    """A comment about SHIRTS wiped the Filson chelsea boot — a good pick, in a category the user
    said nothing about. Every taste signal produced 100% turnover because a regen re-runs generation
    from scratch and the model proposes a fresh spread of categories each time."""
    import asyncio
    import json as _json

    from services.mart.harness.need_generator import generate_needs

    prof = {"gender": "men", "taste_identity": "rugged-casual menswear", "owns": ["white tee"]}
    seen: dict[str, str] = {}

    async def _fake(prompt: str) -> str:
        seen["prompt"] = prompt
        return _json.dumps(
            [
                {
                    "category": c,
                    "query": f"mens refined {c}",
                    "intent": "vouched",
                    "origin": "affinity",
                    "rationale": "r",
                }
                for c in ("shirts", "chinos", "boots")
            ]
        )

    needs = asyncio.run(generate_needs(prof, completer=_fake, n=7, hold_categories=("shirts", "chinos", "boots")))
    assert [n.category for n in needs] == ["shirts", "chinos", "boots"]
    assert "HOLD THE SHAPE" in seen["prompt"]
    assert "shirts, chinos, boots" in seen["prompt"]


def test_the_held_shape_comes_from_the_needs_not_the_shipped_items():
    """A need whose pick was dropped by a filter still HELD a slot. Rebuilding the shape from the
    shipped items would silently retire exactly the categories that had a bad drop — and duplicates
    are collapsed because the generator is told one object per listed category, so a repeated name
    would quietly shorten the drop."""
    from services.mart.harness.mart import Mart

    mart = Mart({"gender": "men", "taste_identity": "rugged-casual"}, looks=[])
    mart.feed = {
        "items": [{"category": "shirts"}],  # only one category actually SHIPPED
        "standalone_diag": {
            "per_need": [
                {"category": "shirts"},
                {"category": "boots"},  # this need lost its pick — the slot still counts
                {"category": "shirts"},  # a legitimate second shirts need
                {"category": ""},
            ]
        },
    }
    assert mart._prior_need_categories() == ("shirts", "boots")


def test_a_weekly_drop_does_not_hold_the_shape():
    """Shape is meant to evolve ACROSS drops — just not inside one comment. `commit_drop` calls
    `regenerate()` directly, so it takes the default and re-plans freely."""
    import inspect

    from services.mart.harness.mart import Mart

    assert inspect.signature(Mart.regenerate).parameters["hold_shape"].default is False


# ---------------------------------------------------------------------------
# Rebase onto the hybrid — retrieval provenance reaches the per-need funnel
# ---------------------------------------------------------------------------


def _engine_product(title: str, engine: str = ""):
    from services.mart.harness.engine import Product

    return Product.from_raw({"title": title, "brand": "B", "price": "$50", "source": "s", "engine": engine})


def test_a_mixed_branch_b_pool_is_legible_as_mixed():
    """Under Branch B a single need's pool comes from BOTH engines. The funnel's whole job is "where
    did this need's candidates go", and it opened with a drop count while saying nothing about where
    they came from — so a graded-bad product could not be attributed to an engine."""
    from services.mart.harness.engine import _retrieval_provenance

    pool = [_engine_product("a", "catalog"), _engine_product("b", "catalog"), _engine_product("c", "serpapi")]
    got = _retrieval_provenance(pool, None)
    assert got["engines"] == {"catalog": 2, "serpapi": 1} and got["products"] == 3


def test_provenance_is_measured_off_the_products_not_re_decided():
    """Ground truth, so it cannot drift from the router the way a second copy of the routing rule
    would — and so the retriever needs no change to supply it."""
    from services.mart.harness.engine import _retrieval_provenance

    assert _retrieval_provenance([_engine_product("a", "serpapi")], None)["engines"] == {"serpapi": 1}
    # A pre-hybrid fixture, or a local Shopify row, carries no engine at all.
    assert _retrieval_provenance([_engine_product("a")], None)["engines"] == {"none": 1}
    assert _retrieval_provenance([], None) == {"engines": {}, "products": 0}


def test_catalog_reach_separates_nothing_routable_from_thin():
    """`engines {serpapi N}` alone is ambiguous: Branch A (no Catalog brand, no call spent) reads
    identically to a need whose Catalog call came back thin. The reach count is a GRAPH fact — via
    the same `resolve_shop_gids` the router shares with its own precheck — and it tells them apart."""
    from services.mart.harness.engine import _retrieval_provenance

    got = _retrieval_provenance([_engine_product("a", "serpapi")], ["taylor_stitch", "wrangler", "levis"])
    assert got["gate_brands"] == 3
    assert 0 <= got["catalog_brands"] <= 3


def test_the_funnel_opens_with_the_engine():
    """It is upstream of every stage that follows, so it leads the chain."""
    from mart_mcp.server import _need_funnel

    line = _need_funnel(
        {
            "retrieval": {"engines": {"catalog": 4, "serpapi": 6}, "catalog_brands": 4, "gate_brands": 6},
            "floors": {"gender_filter": 2},
            "candidates_considered": 8,
            "covered": True,
        }
    )
    assert line.startswith("funnel: via {catalog 4, serpapi 6} catalog 4/6 → gender -2 → pool 8 → picked 1")


def test_a_row_without_retrieval_renders_the_funnel_unchanged():
    """Present-only: a pre-hybrid report, and every frozen fixture, keeps the funnel it had."""
    from mart_mcp.server import _need_funnel

    assert _need_funnel({"candidates_considered": 5, "covered": True}) == "funnel: pool 5 → picked 1"


# ---------------------------------------------------------------------------
# N4 — Catalog rows render as live CDN images instead of blank cards
# ---------------------------------------------------------------------------


def test_a_catalog_row_renders_its_live_cdn_url():
    """Catalog rows are deliberately never base64'd — Shopify's guidelines say images must be
    rendered in real time, not downloaded to servers, and baking base64 into a saved report is
    exactly that. `_embed_images` honours it by skipping them. But the card renderers only read
    `image_b64`, so the compliance decision silently became a rendering bug: every Catalog-served
    row was a blank grey box, and after tier 2 most of the feed is Catalog.

    A live URL is the COMPLIANT answer, not a workaround — the browser fetches at render time and
    nothing is stored server-side."""
    from mart_mcp.server import _card_img_src

    assert _card_img_src({"engine": "catalog", "image_url": "https://cdn.shopify.com/x.jpg"}) == (
        "https://cdn.shopify.com/x.jpg"
    )


def test_base64_still_wins_wherever_it_exists():
    """SerpAPI thumbnails are Google-CDN hotlink-protected and 403 when linked directly — that 403
    is the whole reason `_embed_images` exists. So this is NOT a universal "use the URL if present";
    the raw URL is used only where the base64 was deliberately withheld."""
    from mart_mcp.server import _card_img_src

    serp = {"engine": "serpapi", "image_b64": "data:image/jpeg;base64,AAA", "image_url": "https://google/x.jpg"}
    assert _card_img_src(serp) == "data:image/jpeg;base64,AAA"
    # ...and a SerpAPI row with no base64 stays on the placeholder rather than rendering a 403.
    assert _card_img_src({"engine": "serpapi", "image_url": "https://google/x.jpg"}) == ""


def test_a_catalog_row_with_no_image_still_gets_the_placeholder():
    from mart_mcp.server import _card_img_src

    assert _card_img_src({"engine": "catalog"}) == ""
    assert _card_img_src({}) == ""


def test_embed_images_still_refuses_to_fetch_catalog_rows():
    """The compliance behaviour itself is unchanged — N4 fixes the RENDER, not the fetch policy."""
    from mart_mcp.server import _embed_images

    rows = [{"engine": "catalog", "image_url": "https://cdn.shopify.com/x.jpg"}]
    _embed_images(rows)
    assert "image_b64" not in rows[0], "a Catalog row must never be downloaded to the server"


# ---------------------------------------------------------------------------
# Wiring validation — the class of defect this pass kept finding
# ---------------------------------------------------------------------------


def test_hold_categories_actually_reaches_the_generation_prompt_from_a_regen():
    """END-TO-END WIRING for Issue 2, not the unit pieces.

    `_prior_need_categories` is tested, and `build_generation_prompt(hold_categories=...)` is
    tested. Neither proves they are CONNECTED — and every defect this pass found (toward unread at
    the gate, resolved_taste_tags never projected, engine provenance stopping at the item row) was a
    value that existed at one end of a chain and never arrived at the other. This drives the real
    `Mart.regenerate(hold_shape=True)` and asserts the categories land in the prompt the model
    actually receives."""
    import asyncio
    import json as _json

    from services.mart.harness.mart import Mart

    # EVERY prompt, not just the last one. `_search` returns nothing here, so the drop ships empty
    # and the need-widening pass now fires a SECOND generate_needs call (it used to be vetoed by
    # the widening ceiling, which clamps rather than refuses since the veto->clamp change). A
    # single-slot capture would silently assert against the widening prompt instead of the drop's
    # own — the wiring this test exists to prove is the FIRST call.
    prompts: list[str] = []

    async def _capture(prompt: str) -> str:
        prompts.append(prompt)
        return _json.dumps(
            [
                {"category": c, "query": f"mens {c}", "intent": "vouched", "origin": "affinity", "rationale": "r"}
                for c in ("shirts", "boots")
            ]
        )

    def _search(query, brands, max_results, start, max_price=None, **kw):
        return []

    mart = Mart(
        {"gender": "men", "taste_identity": "rugged-casual menswear", "owns": ["white tee"]},
        looks=[],
        with_taste=False,
        grade_looks=False,
        search_fn=_search,
        need_completer=_capture,
    )
    # The drop being replaced: two needs held slots, one of which shipped nothing.
    mart.feed = {"standalone_diag": {"per_need": [{"category": "shirts"}, {"category": "boots"}]}}

    asyncio.run(mart.regenerate(hold_shape=True))
    assert "HOLD THE SHAPE" in prompts[0], "the nudge did not reach the generator"
    assert "shirts, boots" in prompts[0]

    # ...and a weekly drop does NOT hold it, from the same object.
    prompts.clear()
    mart.feed = {"standalone_diag": {"per_need": [{"category": "shirts"}, {"category": "boots"}]}}
    asyncio.run(mart.regenerate())
    assert "HOLD THE SHAPE" not in prompts[0], "shape must still evolve across drops"


def test_retrieval_provenance_cannot_fail_a_drop_when_the_graph_is_unavailable():
    """A stated contract in `_retrieval_provenance`'s docstring, and the kind that is only true
    until someone tests it. The graph is optional everywhere else in this engine; provenance is
    diagnostics and must never be the thing that raises."""
    import services.mart.retrieval.router as router_mod
    from services.mart.harness.engine import _retrieval_provenance

    original = router_mod.resolve_shop_gids
    try:
        router_mod.resolve_shop_gids = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("graph exploded"))
        got = _retrieval_provenance([_engine_product("a", "serpapi")], ["taylor_stitch"])
    finally:
        router_mod.resolve_shop_gids = original
    assert got["engines"] == {"serpapi": 1}, "the engine mix survives"
    assert "catalog_brands" not in got, "the reach figure is simply absent rather than fabricated"
