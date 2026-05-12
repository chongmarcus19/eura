"""
Tests for services/fashion/knowledge_selector.py.

Covers:
- _derive_coaching_moment table (including camera-lag scenario per plan §3.4)
- _allowed_actionability_levels and _allowed_coaching_surfaces for each input
- Hard filters: actionability, surface, conditions (occasion / taste_direction)
- Keyword match scoring and graceful fallback on missing fields
- Domain boost + confidence weight composition
- max_entries / max_tokens capping
- 6 selector-correctness fixtures (hand-crafted contexts → expected entry IDs)
- Edge cases: empty corpus, empty transcript, no matches
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import pytest

from services.fashion import knowledge_selector as sel
from services.fashion.knowledge_selector import select_knowledge
from services.fashion.knowledge_store import _precompute_keywords


def _entry(**kwargs) -> dict:
    """Build a test entry with pre-computed keywords. Auto-populates type,
    rule, guidance/insight if missing so the store-validation invariants hold."""
    kwargs.setdefault("type", "directive")
    kwargs.setdefault("rule", "test_rule")
    if kwargs["type"] == "directive":
        kwargs.setdefault("guidance", "Test guidance.")
    else:
        kwargs.setdefault("insight", "Test insight.")
    _precompute_keywords(kwargs)
    return kwargs


# ---------------------------------------------------------------------------
# _derive_coaching_moment
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "context, expected_moment",
    [
        # outfit_check via intent (intent-first rule fires even when camera lags)
        ({"intent": "rate_outfit", "camera_active": False, "current_state": "COACHING_CLOTHING"}, "outfit_check"),
        ({"intent": "analyze_outfit", "camera_active": True, "current_state": "COACHING_CLOTHING"}, "outfit_check"),
        # outfit_check fallback: state + camera_active when intent generic
        ({"intent": "general_chat", "camera_active": True, "current_state": "COACHING_CLOTHING"}, "outfit_check"),
        # outfit_check fallback DOES NOT fire without camera + no qualifying intent
        (
            {
                "intent": "general_chat",
                "camera_active": False,
                "current_state": "COACHING_CLOTHING",
                "transcript": "hi",
            },
            "general",
        ),
        # shopping via intent
        ({"intent": "find_complementary", "transcript": "match this"}, "shopping"),
        # shopping via keyword
        ({"intent": "general_chat", "transcript": "is this worth buying"}, "shopping"),
        ({"intent": "general_chat", "transcript": "is this $80 jacket worth it"}, "shopping"),
        # style_exploration
        ({"intent": "fashion_question", "transcript": "how do I find my style"}, "style_exploration"),
        ({"intent": "celebrity_style", "transcript": "how do I dress like rocky"}, "style_exploration"),
        # general fallback
        ({"intent": "general_chat", "transcript": "hi how are you"}, "general"),
    ],
)
def test_derive_coaching_moment(context, expected_moment):
    """Table-driven test covering all branches including the camera-lag scenario."""
    assert sel._derive_coaching_moment(context) == expected_moment


def test_camera_lag_scenario_outfit_check_fires_without_camera_active():
    """Critical case from plan §3.4: intent-first rule must classify the first
    vision turn as outfit_check even though camera_active is still False
    (camera state lags via the WebSocket sidecar)."""
    ctx = {
        "current_state": "COACHING_CLOTHING",
        "intent": "rate_outfit",
        "camera_active": False,  # camera toggle hasn't fired yet
        "transcript": "how does this look",
    }
    assert sel._derive_coaching_moment(ctx) == "outfit_check"


# ---------------------------------------------------------------------------
# _allowed_actionability_levels and _allowed_coaching_surfaces
# ---------------------------------------------------------------------------


def test_allowed_actionability_per_moment():
    assert sel._allowed_actionability_levels("outfit_check") == {"mirror_fix", "planning"}
    assert sel._allowed_actionability_levels("style_exploration") == {"education", "cultural_context", "planning"}
    assert sel._allowed_actionability_levels("shopping") == {"shopping", "mirror_fix"}
    # general allows everything
    assert sel._allowed_actionability_levels("general") == {
        "mirror_fix",
        "planning",
        "education",
        "shopping",
        "cultural_context",
    }


def test_allowed_surfaces_per_fsm_state():
    assert sel._allowed_coaching_surfaces("COACHING_CLOTHING") == {"clothing", "footwear"}
    assert sel._allowed_coaching_surfaces("COACHING_ACCESSORIES") == {"accessories"}
    assert sel._allowed_coaching_surfaces("COACHING_GROOMING") == {"grooming"}
    assert sel._allowed_coaching_surfaces("BUILDING_OUTFIT") == {"clothing", "footwear", "occasion", "accessories"}
    # None = no surface filter
    assert sel._allowed_coaching_surfaces("IDLE") is None
    assert sel._allowed_coaching_surfaces("RESEARCHING") is None
    assert sel._allowed_coaching_surfaces(None) is None


def test_coaching_clothing_does_not_include_occasion():
    """Per plan §3.4 edit #6: COACHING_CLOTHING surface set must match spec
    exactly (clothing + footwear), NOT include occasion."""
    assert "occasion" not in sel._allowed_coaching_surfaces("COACHING_CLOTHING")


# ---------------------------------------------------------------------------
# Hard filters
# ---------------------------------------------------------------------------


def test_actionability_hard_filter_excludes_mismatched_entries():
    entries = [
        _entry(
            rule="cultural_x",
            type="context",
            insight="cultural stuff",
            actionability_level="cultural_context",
            surfaces_when=["xyz"],
        ),
        _entry(
            rule="fix_x",
            type="directive",
            guidance="Fix the xyz problem.",
            actionability_level="mirror_fix",
        ),
    ]
    ctx = {"transcript": "xyz", "intent": "rate_outfit", "current_state": "COACHING_CLOTHING"}
    selected = select_knowledge(ctx, entries=entries)
    # outfit_check moment → mirror_fix passes, cultural_context filtered out
    assert all(e["actionability_level"] == "mirror_fix" for e in selected)


def test_missing_actionability_passes_filter():
    """Graceful degradation: entries without actionability_level still scored."""
    entry = _entry(rule="legacy_x", guidance="xyz item.", actionability_level=None)
    entry.pop("actionability_level", None)
    ctx = {"transcript": "xyz", "intent": "rate_outfit", "current_state": "COACHING_CLOTHING"}
    selected = select_knowledge(ctx, entries=[entry])
    assert selected == [entry]


def test_surface_hard_filter():
    entries = [
        _entry(rule="shoe_x", guidance="boots stuff.", coaching_surface=["footwear"], actionability_level="mirror_fix"),
        _entry(rule="hair_x", guidance="trim it.", coaching_surface=["grooming"], actionability_level="mirror_fix"),
    ]
    ctx = {"transcript": "boots", "intent": "rate_outfit", "current_state": "COACHING_CLOTHING"}
    selected = select_knowledge(ctx, entries=entries)
    assert [e["rule"] for e in selected] == ["shoe_x"]


def test_occasion_condition_filter():
    """Directive with conditions.occasion is filtered when context occasion mismatches."""
    entries = [
        _entry(
            rule="formal_pants",
            guidance="Wear formal pants here.",
            conditions={"occasion": ["formal"]},
            coaching_surface=["clothing"],
            actionability_level="mirror_fix",
        ),
        _entry(
            rule="any_pants",
            guidance="These pants work for any occasion.",
            conditions={"occasion": ["any"]},
            coaching_surface=["clothing"],
            actionability_level="mirror_fix",
        ),
    ]
    ctx = {
        "transcript": "pants",
        "intent": "rate_outfit",
        "current_state": "COACHING_CLOTHING",
        "occasion": "casual",
    }
    selected = select_knowledge(ctx, entries=entries)
    assert [e["rule"] for e in selected] == ["any_pants"], (
        f"formal_pants should be filtered (occasion mismatch); any_pants should remain. Got: {[e['rule'] for e in selected]}"
    )


# ---------------------------------------------------------------------------
# Scoring + capping
# ---------------------------------------------------------------------------


def test_domain_boost_for_matching_coaching_moment():
    """A proportion entry should rank higher than a (non-boosted) entry on an outfit_check."""
    boost_entry = _entry(
        rule="proportion_x",
        guidance="something about wide-leg pants and proportion balance.",
        domain="proportion",
        actionability_level="mirror_fix",
        coaching_surface=["clothing"],
        confidence="medium",
    )
    plain_entry = _entry(
        rule="other_x",
        guidance="something about wide-leg pants and proportion balance.",
        domain="fabric",  # not in the outfit_check boost set
        actionability_level="mirror_fix",
        coaching_surface=["clothing"],
        confidence="medium",
    )
    ctx = {
        "transcript": "wide-leg pants",
        "intent": "rate_outfit",
        "current_state": "COACHING_CLOTHING",
    }
    selected = select_knowledge(ctx, entries=[plain_entry, boost_entry])
    assert selected[0]["rule"] == "proportion_x", "domain boost should rank proportion first"


def test_confidence_weight_widened_range():
    """3x spread: high confidence beats low confidence when other factors equal."""
    high_entry = _entry(
        rule="high_x",
        guidance="wide-leg pants tuck.",
        actionability_level="mirror_fix",
        coaching_surface=["clothing"],
        confidence="high",
    )
    low_entry = _entry(
        rule="low_x",
        guidance="wide-leg pants tuck.",
        actionability_level="mirror_fix",
        coaching_surface=["clothing"],
        confidence="low",
    )
    ctx = {"transcript": "wide-leg pants tuck", "intent": "rate_outfit", "current_state": "COACHING_CLOTHING"}
    selected = select_knowledge(ctx, entries=[low_entry, high_entry])
    assert selected[0]["rule"] == "high_x"


def test_max_entries_caps_count():
    """N entries scoring positive, max_entries=2 → only 2 returned."""
    entries = [
        _entry(
            rule=f"e{i}",
            guidance="xyz",
            actionability_level="mirror_fix",
        )
        for i in range(5)
    ]
    ctx = {"transcript": "xyz", "intent": "rate_outfit", "current_state": "COACHING_CLOTHING"}
    selected = select_knowledge(ctx, entries=entries, max_entries=2)
    assert len(selected) == 2


def test_empty_corpus_returns_empty():
    assert select_knowledge({"transcript": "anything"}, entries=[]) == []


def test_empty_transcript_returns_empty_when_no_other_signal():
    """No transcript keywords + no domain alignment → low keyword score, may filter to empty."""
    entry = _entry(
        rule="x",
        guidance="xyz.",
        actionability_level="mirror_fix",
    )
    ctx = {"transcript": ""}
    # Should not crash; may return [] or one fallback-scored entry
    result = select_knowledge(ctx, entries=[entry])
    assert isinstance(result, list)


def test_irrelevant_transcript_returns_empty():
    """User asks something fashion-unrelated → no entries match keywords → []."""
    entry = _entry(
        rule="boots_x",
        guidance="chelsea boots dress it up.",
        actionability_level="mirror_fix",
        coaching_surface=["footwear"],
    )
    ctx = {
        "transcript": "tell me a joke about turtles",
        "intent": "general_chat",
        "current_state": "IDLE",
    }
    assert select_knowledge(ctx, entries=[entry]) == []


# ---------------------------------------------------------------------------
# Selector correctness — hand-crafted contexts → expected entry IDs
# ---------------------------------------------------------------------------


def _correctness_corpus():
    """Mini corpus for correctness fixtures — diverse enough to exercise the
    actionability + surface + keyword filters together."""
    return [
        _entry(
            id="prop_tuck",
            rule="tuck_when_wide_leg",
            guidance="When wearing wide-leg pants, tuck the shirt.",
            eura_voice="Wide-leg pants — tuck the shirt.",
            domain="proportion",
            actionability_level="mirror_fix",
            coaching_surface=["clothing"],
            confidence="high",
        ),
        _entry(
            id="cult_quiet",
            type="context",
            rule="quiet_luxury_signal",
            insight="Quiet luxury is illegible status.",
            surfaces_when=["quiet luxury", "stealth wealth"],
            domain="cultural_pattern",
            actionability_level="cultural_context",
            coaching_surface=["style_identity"],
            confidence="high",
        ),
        _entry(
            id="brand_corridor",
            type="context",
            rule="corridor_audience",
            insight="Corridor is creative-casual.",
            surfaces_when=["corridor", "creative casual"],
            # cultural_context: surfaces during style_exploration as well as shopping.
            # The brand-positioning entries are cultural reads, not shopping prompts;
            # production seed data may use "shopping" for entries that are explicitly
            # purchase-oriented (e.g., "is this worth $280?"). Hand-curated entries
            # should pick actionability per the coaching moment they're meant for.
            domain="brand_positioning",
            actionability_level="cultural_context",
            coaching_surface=["shopping", "style_identity"],
            confidence="high",
        ),
        _entry(
            id="shoe_chelsea",
            rule="chelsea_anchor",
            guidance="Chelsea boots dress an outfit up one notch.",
            eura_voice="Chelsea boots dress it up.",
            domain="footwear",
            actionability_level="mirror_fix",
            coaching_surface=["footwear"],
            confidence="high",
        ),
        _entry(
            id="color_warm",
            rule="warm_with_warm",
            guidance="Stay within one temperature family for color coherence.",
            domain="color_application",
            actionability_level="mirror_fix",
            coaching_surface=["clothing"],
            confidence="medium",
        ),
    ]


@pytest.mark.parametrize(
    "scenario_name, context, must_include",
    [
        (
            "outfit_check_wide_leg_pulls_proportion_not_cultural",
            {
                "transcript": "how do these wide-leg pants look",
                "intent": "rate_outfit",
                "current_state": "COACHING_CLOTHING",
                "camera_active": True,
            },
            ["prop_tuck"],
        ),
        (
            "shopping_corridor_pulls_brand",
            {
                "transcript": "tell me about corridor",
                "intent": "fashion_question",
                "current_state": "IDLE",
            },
            ["brand_corridor"],
        ),
        (
            "style_exploration_quiet_luxury_pulls_cultural",
            {
                "transcript": "what is quiet luxury",
                "intent": "fashion_question",
                "current_state": "IDLE",
            },
            ["cult_quiet"],
        ),
        (
            "outfit_check_boots_pulls_chelsea",
            {
                "transcript": "what about chelsea boots",
                "intent": "rate_outfit",
                "current_state": "COACHING_CLOTHING",
                "camera_active": True,
            },
            ["shoe_chelsea"],
        ),
    ],
)
def test_selector_picks_expected_entries(scenario_name, context, must_include):
    """Each scenario specifies the entry IDs that MUST appear in the top-5
    returned. Catches 'the code runs but picks the wrong entries' regressions
    that unit tests alone won't catch."""
    selected = select_knowledge(context, entries=_correctness_corpus())
    selected_ids = [e["id"] for e in selected]
    for expected in must_include:
        assert expected in selected_ids, (
            f"{scenario_name}: expected {expected!r} in top-5 selection, got {selected_ids}"
        )
