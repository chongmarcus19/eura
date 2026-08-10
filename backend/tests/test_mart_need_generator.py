"""Unit tests for the need-generator — deterministic (fake completer + fake graph)."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.mart.harness.need_generator import build_generation_prompt, generate_needs
from services.mart.harness.personas import get_persona

_PROFILE = {
    "gender": "men",
    "taste_identity": "rugged-casual, heritage",
    "preferences": ["earthy tones"],
    "rejections": ["nothing flashy"],
    "owns": ["work boots", "flannels"],  # 2 items -> COLD (< COLD_ITEM_THRESHOLD)
}

# 8 logged items -> WARM (>= COLD_ITEM_THRESHOLD): gaps stay honest, the enhancement gate is off.
_WARM_PROFILE = {
    **_PROFILE,
    "owns": [
        "work boots",
        "flannels",
        "raw denim jeans",
        "waxed field jacket",
        "wool sweater",
        "white oxford shirt",
        "leather belt",
        "grey tee",
    ],
}


def test_prompt_rule_awareness_gated():
    # board #88 (a): with knowledge_rules on, the men's fit guidance is injected so the
    # generator stops emitting dated cuts; off (default) the prompt is unchanged.
    plain = build_generation_prompt(_PROFILE, n=7)
    ruled = build_generation_prompt(_PROFILE, n=7, knowledge_rules=True)
    assert "CURRENT FIT GUIDANCE" not in plain
    assert "CURRENT FIT GUIDANCE" in ruled
    assert "straight" in ruled.lower()


class _EmptyGraph:
    """No brands -> owned-brand inference never fires -> budgets fall to cold-start
    bands, so per-category budget is deterministic without loading the real graph."""

    brands: dict = {}


def _fake(content: str):
    async def _fn(prompt: str) -> str:
        return content

    return _fn


def test_generate_needs_parses_origins_and_resolves_per_category_budget():
    payload = json.dumps(
        [
            {
                "category": "outerwear",
                "query": "waxed cotton field jacket",
                "intent": "vouched",
                "origin": "gap",
                "rationale": "no jacket yet",
            },
            {
                "category": "knitwear",
                "query": "shawl-collar cardigan",
                "intent": "vouched",
                "origin": "affinity",
                "rationale": "very you",
            },
            {
                "category": "accessories",
                "query": "leather belt to match your boots",
                "intent": "open",
                "origin": "enhancement",
                "rationale": "ties the boots in",
            },
        ]
    )
    # WARM profile: origins pass through untouched (the cold-tier relabel/gate is off).
    needs = asyncio.run(generate_needs(_WARM_PROFILE, completer=_fake(payload), graph=_EmptyGraph()))
    assert [n.origin for n in needs] == ["gap", "affinity", "enhancement"]
    assert [n.category for n in needs] == ["outerwear", "knitwear", "accessories"]
    # budget is the per-category COLD-START band (not from the model), deterministic:
    assert needs[0].constraints["budget_max"] == 300  # outerwear band
    assert needs[1].constraints["budget_max"] == 200  # knitwear band
    assert needs[2].constraints["budget_max"] == 100  # accessories band (CD #118)
    assert all(n.user_context["gender"] == "men" for n in needs)
    assert needs[1].rationale == "very you"


def test_generate_needs_ignores_model_budget_and_coerces_bad_fields():
    payload = json.dumps(
        [
            {"category": "tees", "query": "boxy tee", "intent": "nonsense", "origin": "weird", "budget_max": 9999},
            {"category": "denim", "query": "", "origin": "gap"},  # no query -> dropped
        ]
    )
    needs = asyncio.run(generate_needs(_PROFILE, completer=_fake(payload), graph=_EmptyGraph()))
    assert len(needs) == 1  # the empty-query one is dropped
    n = needs[0]
    assert n.intent == "vouched"  # bad intent -> default
    assert n.origin == "affinity"  # bad origin -> default
    assert n.constraints["budget_max"] == 70  # tees cold-start band (CD #118), NOT the model's 9999


def test_generate_needs_folds_jorts_into_shorts():
    # CD #118: jorts and shorts are one category -> jorts gets the shorts band/mapping.
    payload = json.dumps([{"category": "jorts", "query": "denim jorts", "origin": "affinity"}])
    needs = asyncio.run(generate_needs(_PROFILE, completer=_fake(payload), graph=_EmptyGraph()))
    assert len(needs) == 1
    assert needs[0].category == "shorts"
    assert needs[0].constraints["budget_max"] == 80  # the shorts cold-start band


def test_generate_needs_empty_on_garbage():
    assert asyncio.run(generate_needs(_PROFILE, completer=_fake("not json"), graph=_EmptyGraph())) == []


# --- Cold-tier origin policy (CD Pass B): gap->affinity relabel + enhancement gate ---


def _gen(profile, payload):
    return asyncio.run(generate_needs(profile, completer=_fake(json.dumps(payload)), graph=_EmptyGraph()))


def test_cold_tier_relabels_gap_to_affinity():
    # Below the coverage threshold a "gap" (absence claim) is dishonest -> relabel to affinity.
    # The item, its category and its budget are untouched — only the label changes, so the
    # category-diversity spread is preserved.
    payload = [{"category": "outerwear", "query": "waxed field jacket", "origin": "gap", "rationale": "x"}]
    needs = _gen(_PROFILE, payload)  # _PROFILE owns 2 items -> cold
    assert len(needs) == 1
    assert needs[0].origin == "affinity"  # gap -> affinity at cold tier
    assert needs[0].category == "outerwear"  # category (diversity) untouched
    assert needs[0].constraints["budget_max"] == 300  # budget untouched


def test_warm_tier_keeps_gap_honest():
    # With real coverage, a gap is honest and valuable -> left as-is (warm tier untouched).
    payload = [{"category": "outerwear", "query": "waxed field jacket", "origin": "gap", "rationale": "x"}]
    needs = _gen(_WARM_PROFILE, payload)  # 8 items -> warm
    assert needs[0].origin == "gap"


def test_cold_enhancement_in_unowned_category_demoted():
    # Enhancement asserts "levels up something you OWN" — dishonest for a category the user
    # doesn't have. _PROFILE owns boots + flannels but no chinos -> demote to affinity.
    payload = [{"category": "chinos", "query": "slim chinos", "origin": "enhancement", "rationale": "x"}]
    needs = _gen(_PROFILE, payload)
    assert needs[0].origin == "affinity"


def test_cold_enhancement_in_owned_category_survives():
    # _PROFILE owns "work boots" -> an enhancement for boots is honest even at cold tier.
    payload = [{"category": "boots", "query": "resoleable service boot", "origin": "enhancement", "rationale": "x"}]
    needs = _gen(_PROFILE, payload)
    assert needs[0].origin == "enhancement"


def test_warm_enhancement_never_gated():
    # The enhancement gate is cold-only; at warm tier enhancement passes through regardless of
    # whether that exact category is in the (richer, real) closet.
    payload = [{"category": "chinos", "query": "slim chinos", "origin": "enhancement", "rationale": "x"}]
    needs = _gen(_WARM_PROFILE, payload)  # warm, and chinos not in owns
    assert needs[0].origin == "enhancement"


def test_cold_enhancement_gate_is_word_level_not_substring():
    # Regression: a substring gate leaks the WRONG way — "baggy jeans" must NOT count as owning
    # accessories ('bag' in 'baggy'), but MUST count as owning denim ('jean' in 'jeans').
    baggy = {**_PROFILE, "owns": ["baggy jeans"]}  # 1 item -> cold
    acc = _gen(baggy, [{"category": "accessories", "query": "leather belt", "origin": "enhancement", "rationale": "x"}])
    assert acc[0].origin == "affinity"  # accessories NOT owned -> demoted
    den = _gen(baggy, [{"category": "denim", "query": "raw selvedge denim", "origin": "enhancement", "rationale": "x"}])
    assert den[0].origin == "enhancement"  # denim IS owned -> survives


def test_logged_count_prefers_projection_owns_rows_over_owns_lines():
    # Production supplies the authoritative ACTIVE-row count in `_projection.owns_rows`; it wins
    # over the composed owns-line count. Pin both directions so the prod count source is covered.
    payload = [{"category": "outerwear", "query": "field jacket", "origin": "gap", "rationale": "x"}]
    warm_by_rows = {**_PROFILE, "owns": ["one thing"], "_projection": {"owns_rows": 10}}
    assert _gen(warm_by_rows, payload)[0].origin == "gap"  # rows=10 -> warm despite 1 owns line
    cold_by_rows = {**_WARM_PROFILE, "_projection": {"owns_rows": 3}}
    assert _gen(cold_by_rows, payload)[0].origin == "affinity"  # rows=3 -> cold despite 8 owns lines


def test_cold_relabel_preserves_diversity_and_budget():
    # The core safety invariant: the cold-tier relabel changes ONLY the origin label. Category,
    # query and per-category budget must be byte-identical to the warm run — so the diversity
    # spread and the feed's category cap are provably untouched. Guards against a future edit
    # that drops/reorders/re-budgets needs at cold tier.
    feed = [
        {"category": "outerwear", "query": "waxed field jacket", "origin": "gap", "rationale": "r"},
        {"category": "knitwear", "query": "shawl cardigan", "origin": "affinity", "rationale": "r"},
        {"category": "denim", "query": "raw selvedge denim", "origin": "gap", "rationale": "r"},
        {"category": "tees", "query": "boxy tee", "origin": "gap", "rationale": "r"},
    ]
    cold = _gen(_PROFILE, feed)  # 2 owns -> cold
    warm = _gen(_WARM_PROFILE, feed)  # 8 owns -> warm
    assert [n.category for n in cold] == [n.category for n in warm]
    assert [n.query for n in cold] == [n.query for n in warm]
    assert [n.constraints.get("budget_max") for n in cold] == [n.constraints.get("budget_max") for n in warm]
    assert "gap" not in [n.origin for n in cold]  # cold: absence claims removed
    assert "gap" in [n.origin for n in warm]  # warm: gaps stay honest


def test_cold_threshold_boundary_is_strict_less_than():
    # Pin the < operator: 7 logged items is cold (gap relabeled), 8 is warm (gap kept).
    payload = [{"category": "outerwear", "query": "field jacket", "origin": "gap", "rationale": "r"}]
    seven = _gen({**_PROFILE, "owns": ["x"] * 7}, payload)
    eight = _gen({**_PROFILE, "owns": ["x"] * 8}, payload)
    assert seven[0].origin == "affinity"  # 7 < 8 -> cold
    assert eight[0].origin == "gap"  # 8 >= 8 -> warm


def test_cold_prompt_frames_diversity_as_affinity():
    # The companion prompt line keeps the LLM-written rationale coherent with the relabel.
    cold = build_generation_prompt(_PROFILE)
    assert "NEW ACCOUNT" in cold and "frame EVERY item as affinity" in cold


def test_warm_prompt_omits_cold_directive():
    # Warm profile -> no cold directive (prompt stays byte-identical to the pre-Pass-B baseline).
    warm = build_generation_prompt(_WARM_PROFILE)
    assert "NEW ACCOUNT" not in warm


def test_palette_absent_prompt_unchanged():
    # board #96: no color_palette -> prompt is byte-identical (graceful degradation).
    assert "COLOR (soft preference" not in build_generation_prompt(_PROFILE, n=7)


def test_palette_warm_undertone_injects_earth_tones():
    p = {**_PROFILE, "color_palette": {"season": "autumn", "undertone": "warm", "best_colors": ["olive", "rust"]}}
    prompt = build_generation_prompt(p, n=7)
    assert "COLOR (soft preference" in prompt
    assert "earthy tones" in prompt and "camel" in prompt  # undertone logic, not raw JSONB
    assert "olive, rust" in prompt  # best_colors surfaced
    assert "never force it" in prompt  # stays a soft preference


def test_palette_cool_undertone_injects_jewel_tones():
    p = {**_PROFILE, "color_palette": {"undertone": "cool", "best_colors": []}}
    prompt = build_generation_prompt(p, n=7)
    assert "jewel tones" in prompt and "emerald" in prompt


def test_preferred_colors_render_as_distinct_line_from_analysis():
    # eura-board #42->#43: preference colors surface as their OWN labeled line, kept DISTINCT from
    # the analyzed best colors (the two axes can legitimately diverge and must not be merged).
    p = {
        **_PROFILE,
        "color_palette": {"undertone": "cool", "best_colors": ["navy", "charcoal"]},
        "preferred_colors": ["rust", "camel"],  # warm PREFERENCE, divergent from the cool analysis
    }
    prompt = build_generation_prompt(p, n=7)
    assert "his analyzed best colors are navy, charcoal" in prompt  # ANALYSIS axis
    assert "colors he gravitates toward are rust, camel" in prompt  # PREFERENCE axis, distinct
    # rust/camel appear ONLY on the preference line, never laundered into the analysis line.
    assert "analyzed best colors are navy, charcoal, rust" not in prompt


def test_preferred_colors_alone_still_emit_color_line():
    # No analysis palette at all, but preference colors present -> the COLOR line still fires.
    p = {k: v for k, v in _PROFILE.items() if k != "color_palette"}
    p["preferred_colors"] = ["forest green"]
    prompt = build_generation_prompt(p, n=7)
    assert "COLOR (soft preference" in prompt
    assert "colors he gravitates toward are forest green" in prompt


def test_palette_empty_or_unknown_undertone_no_line():
    # empty dict, or an undertone we don't map + no best_colors -> no line (still graceful).
    assert "COLOR (soft preference" not in build_generation_prompt({**_PROFILE, "color_palette": {}}, n=7)
    p = {**_PROFILE, "color_palette": {"undertone": "mysterious", "best_colors": []}}
    assert "COLOR (soft preference" not in build_generation_prompt(p, n=7)


def test_generation_prompt_surfaces_avoids_and_origin_mix():
    p = get_persona("theo")
    prompt = build_generation_prompt(p.profile("warm"))
    assert prompt == build_generation_prompt(p.profile("warm"))  # pure
    assert "clean old-money" in prompt  # taste surfaced
    assert "logos" in prompt and "streetwear" in prompt  # rejections -> AVOID list
    assert "AVOID" in prompt
    assert "gap" in prompt and "affinity" in prompt and "enhancement" in prompt
    assert "budget" not in prompt.split("Do NOT include")[0]  # model isn't asked for budget


def test_generate_needs_stamps_mart_signals_on_user_context():
    # CD #207 P0-C: the mart's reshape signals ride onto each Need's user_context so the
    # engine's graph_prefer stage can demote / drop / boost in the RESULTS.
    payload = json.dumps([{"category": "outerwear", "query": "field jacket", "intent": "vouched", "origin": "gap"}])
    profile = {**_PROFILE, "mart_signals": {"toward": ["old-money"], "away": ["streetwear"], "drop": ["Nike"]}}
    needs = asyncio.run(generate_needs(profile, completer=_fake(payload), graph=_EmptyGraph()))
    assert needs[0].user_context["mart_signals"]["away"] == ["streetwear"]
    assert needs[0].user_context["mart_signals"]["drop"] == ["Nike"]


def test_generate_needs_without_signals_omits_key():
    # a plain profile (no mart signals) leaves user_context clean — the eval/feed path is
    # byte-identical, no empty mart_signals dict leaking onto specs.
    payload = json.dumps([{"category": "outerwear", "query": "field jacket", "intent": "vouched", "origin": "gap"}])
    needs = asyncio.run(generate_needs(_PROFILE, completer=_fake(payload), graph=_EmptyGraph()))
    assert "mart_signals" not in needs[0].user_context


# --- CD Pass C (P5): gender-aware category pool ------------------------------------

from services.mart.harness.brand_gate import resolve_budget_ceiling  # noqa: E402
from services.mart.harness.need_generator import (  # noqa: E402
    _apply_cold_origin_policy,
    _category_pool,
    _coerce_need,
)


def test_mens_pool_has_watches_and_no_jewelry_without_a_signal():
    pool = _category_pool(_PROFILE)
    assert "watches" in pool
    assert "jewelry" not in pool  # fine jewelry is signal-gated, never inferred from silence
    # R5 Pass C §23: the `accessories` umbrella left the offered pool and belts/scarves/hats
    # replaced it. It stays reachable as `_coerce_need`'s fallback, which the tests below pin.
    assert "outerwear" in pool and {"belts", "scarves", "hats"} <= set(pool)
    assert "accessories" not in pool


def test_mens_jewelry_enters_the_pool_on_any_single_signal():
    owned = {**_PROFILE, "owns": ["work boots", "a gold signet ring"]}
    stated = {**_PROFILE, "preferences": ["earthy tones", "silver bracelets"]}
    toward = {**_PROFILE, "mart_signals": {"toward": ["chain necklaces"], "away": []}}
    for p in (owned, stated, toward):
        assert "jewelry" in _category_pool(p)  # OR across owns / preferences / toward


def test_womens_pool_has_jewelry_and_not_watches():
    pool = _category_pool({**_PROFILE, "gender": "women"})
    assert "jewelry" in pool and "watches" not in pool


def test_prompt_is_gendered_and_renders_the_pool():
    mens = build_generation_prompt(_PROFILE)
    womens = build_generation_prompt({**_PROFILE, "gender": "women"})
    assert "Men's items only." in mens and "Women's items only." not in mens
    assert "Women's items only." in womens  # was hardcoded men's regardless of gender
    assert "/watches" in mens and "jewelry" not in mens
    assert "/jewelry" in womens and "watches" not in womens


def test_gender_value_is_canonicalized():
    assert _category_pool({**_PROFILE, "gender": "female"}) == _category_pool({**_PROFILE, "gender": "women"})
    assert "Men's items only." in build_generation_prompt({**_PROFILE, "gender": "male"})


def test_off_pool_category_coerces_to_accessories():
    # R5 Pass C §23 re-points the example: `hats` is a first-class category now, so it is no longer
    # off-pool. `gloves` is the same shape the old fixture had — an accessory noun with no band and
    # no pool entry — which is what this test is actually about.
    allowed = frozenset(_category_pool(_PROFILE))
    spec = _coerce_need(
        {"category": "gloves", "query": "wool gloves", "origin": "affinity"}, "men", "t", [], 0, None, allowed
    )
    # an off-pool category has no price band -> no budget ceiling at all. Coerce, don't drop.
    assert spec.category == "accessories"
    # jorts normalization still runs first, and shorts IS in the pool
    jorts = _coerce_need(
        {"category": "jorts", "query": "denim jorts", "origin": "affinity"}, "men", "t", [], 1, None, allowed
    )
    assert jorts.category == "shorts"
    # a pool category is untouched
    watch = _coerce_need(
        {"category": "watches", "query": "field watch", "origin": "affinity"}, "men", "t", [], 2, None, allowed
    )
    assert watch.category == "watches"


def test_new_categories_have_budget_bands():
    def _ceiling(cat):
        spec = _coerce_need({"category": cat, "query": "q", "origin": "affinity"}, "men", "t", [], 0, None, None)
        return resolve_budget_ceiling(spec, graph=None)

    assert _ceiling("watches") == 250.0  # without a band this would be None = NO ceiling
    assert _ceiling("jewelry") == 150.0


def _spec(cat):
    return _coerce_need({"category": cat, "query": "q", "origin": "enhancement"}, "men", "t", [], 0, None, None)


def test_enhancement_gate_handles_plural_watches_and_no_longer_leaks_into_accessories():
    # an owned watch is a WATCH, not a blanket claim on bags/belts/hats
    watch_owner = {**_PROFILE, "owns": ["a vintage watch"]}
    needs = [_spec("watches"), _spec("accessories")]
    _apply_cold_origin_policy(needs, watch_owner)
    assert needs[0].origin == "enhancement"  # owned -> stays honest
    assert needs[1].origin == "affinity"  # accessories NOT owned -> demoted

    # "watches" folds to "watche" under the plural strip, so the plural form is carried explicitly
    plural = [_spec("watches")]
    _apply_cold_origin_policy(plural, {**_PROFILE, "owns": ["two watches"]})
    assert plural[0].origin == "enhancement"


def test_off_pool_but_banded_category_keeps_its_own_budget():
    """The pool offers 13 categories; the brand gate bands 9 more (suits/overshirt/...). Those are
    BOUNDED and graph-mapped, merely not offered — coercing them to accessories would swap a
    suit's $600 ceiling for the $100 accessories band. Only UNBANDED categories are the hazard."""
    allowed = frozenset(_category_pool(_PROFILE))
    suit = _coerce_need(
        {"category": "suits", "query": "charcoal business suit", "origin": "gap"}, "men", "t", [], 0, None, allowed
    )
    assert suit.category == "suits"
    assert resolve_budget_ceiling(suit, graph=None) == 600.0  # not the $100 accessories band

    # an UNBANDED off-pool category still coerces — it would otherwise get no ceiling at all.
    # R5 Pass C §23: `hats` is banded and pooled now, so the fixture moves to `gloves`.
    gloves = _coerce_need(
        {"category": "gloves", "query": "wool gloves", "origin": "gap"}, "men", "t", [], 1, None, allowed
    )
    assert gloves.category == "accessories"
    assert resolve_budget_ceiling(gloves, graph=None) == 100.0


def test_policy_gated_categories_cannot_bypass_the_gender_or_signal_gate():
    """watches/jewelry carry price bands, so the "banded -> keep" rule above must NOT let the model
    name them past the gate the pool exists to enforce."""
    mens = frozenset(_category_pool(_PROFILE))  # no jewelry signal -> jewelry gated out
    jewel = _coerce_need(
        {"category": "jewelry", "query": "gold signet ring", "origin": "affinity"}, "men", "t", [], 0, None, mens
    )
    assert jewel.category == "accessories"  # gated, despite jewelry having a $150 band

    womens = frozenset(_category_pool({**_PROFILE, "gender": "women"}))
    watch = _coerce_need(
        {"category": "watches", "query": "field watch", "origin": "affinity"}, "women", "t", [], 0, None, womens
    )
    assert watch.category == "accessories"  # watches are not in the women's pool

    # ...but each is kept when its own pool offers it
    signalled = frozenset(_category_pool({**_PROFILE, "owns": ["a gold signet ring"]}))
    kept = _coerce_need(
        {"category": "jewelry", "query": "gold signet ring", "origin": "affinity"}, "men", "t", [], 0, None, signalled
    )
    assert kept.category == "jewelry"
    assert resolve_budget_ceiling(kept, graph=None) == 150.0


def test_category_pool_survives_degenerate_profiles():
    """_category_pool feeds the prompt on every path; a missing/None field must default men-first
    rather than raise, and a None/unicode owns line must not blow up the word folder."""
    for profile in ({}, {"gender": None}, {"gender": "men", "owns": [None, "café jacket"]}, {"mart_signals": None}):
        pool = _category_pool(profile)
        assert "watches" in pool and "jewelry" not in pool  # men-first default, no jewelry signal


def test_rejections_do_not_open_the_jewelry_gate():
    """The signal is an OR over POSITIVE fields only (owns / toward / preferences). A dislike lives
    in `rejections`, which must never be read as interest — that would invert the gate."""
    p = {**_PROFILE, "rejections": ["no jewelry", "chains", "signet rings"]}
    assert "jewelry" not in _category_pool(p)


def test_inline_profile_taste_key_reaches_generation_prompt():
    """R2 Pass E: an inline profile carrying a plain ``taste`` key (no ``taste_identity``)
    must still thread its taste into the generation prompt. Without the fallback, need-gen
    builds an untasted feed under a correct-looking header — a false-green validation."""
    inline = {k: v for k, v in _PROFILE.items() if k != "taste_identity"}
    inline["taste"] = "quiet-luxury minimalist"
    prompt = build_generation_prompt(inline, n=7)
    assert "quiet-luxury minimalist" in prompt
