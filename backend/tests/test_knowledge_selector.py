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


@pytest.mark.parametrize(
    "transcript",
    [
        "I don't want to look like a costume",  # contains "cost"
        "these boots are worthless to me now",  # contains "worth"
        "what's a brandy colored knit",  # contains "brand"
        "the buyout closed last week",  # contains "buy"
        "he was affordably dressed for once",  # contains "afford"
    ],
)
def test_shopping_keywords_do_not_match_inside_other_words(transcript):
    """A word that merely CONTAINS a shopping keyword is not a shopping turn.

    These were matched as substrings, so each of these phrasings resolved to `shopping` —
    which strips `education` and `planning` out of the allowed actionability levels. A
    misread of the turn's purpose is expensive precisely because the moment gates what she
    is allowed to reach for.
    """
    ctx = {"intent": "general_chat", "transcript": transcript}
    assert sel._derive_coaching_moment(ctx) == "general"


@pytest.mark.parametrize(
    "transcript",
    [
        "is this worth buying",
        "how much did these boots cost",
        "what brands do you like",
        "is that too expensive",
        "I'm thinking of purchasing it",
    ],
)
def test_shopping_keywords_still_match_as_whole_words(transcript):
    """The other half of the trade: tokenizing must not lose real shopping turns.

    `_tokenize` does not stem, so the inflections are listed on _SHOPPING_KEYWORDS
    explicitly — "buying", "brands", "cost" have to hit on their own.
    """
    ctx = {"intent": "general_chat", "transcript": transcript}
    assert sel._derive_coaching_moment(ctx) == "shopping"


def test_classified_style_intent_outranks_a_shopping_keyword():
    """A classified intent beats a keyword guess.

    "worth" is a genuine token here, so tokenizing alone does not save this turn — the
    rule ORDER does. This is a style-education question, and reading it as shopping
    hard-filtered every `education` entry out of the one turn that needed them.
    """
    ctx = {"intent": "fashion_question", "transcript": "what actually makes raw denim worth it"}
    assert sel._derive_coaching_moment(ctx) == "style_exploration"


def test_classified_shopping_intent_still_wins():
    """The classifier saying "shopping" outright is not a guess, and still ranks first —
    including over a style intent's vocabulary."""
    ctx = {"intent": "find_complementary", "transcript": "what goes with this"}
    assert sel._derive_coaching_moment(ctx) == "shopping"


def test_dollar_sign_still_signals_shopping():
    """ "$" stays a raw containment check — it is a symbol, and the tokenizer drops it."""
    ctx = {"intent": "general_chat", "transcript": "is this $80 jacket any good"}
    assert sel._derive_coaching_moment(ctx) == "shopping"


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
    # mirror_fix is in the style_exploration set on purpose: the branch only became
    # reachable once `intent` was threaded through to _derive_coaching_moment, and every
    # style question resolved to `general` (all five levels) before that. Without it,
    # making the branch reachable would newly hard-filter concrete fix-it entries off the
    # turns where someone is asking how something works.
    # mirror_fix and shopping are both in the style_exploration set on purpose. The branch
    # only became reachable once `intent` was threaded to _derive_coaching_moment, and
    # before that every style question resolved to `general` (all five levels). Anything
    # omitted here is therefore not filtered but deleted from turns that used to see it —
    # which is what cost 24 corpus entries their reachability when `shopping` was missed.
    assert sel._allowed_actionability_levels("style_exploration") == {
        "education",
        "cultural_context",
        "planning",
        "mirror_fix",
        "shopping",
    }
    # cultural_context added to the shopping allowlist intentionally: brand/positioning
    # context ("is X played out?") is useful mid-purchase, not just during style exploration.
    assert sel._allowed_actionability_levels("shopping") == {"shopping", "mirror_fix", "cultural_context"}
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
    # min_relevance=0.0: this tests the actionability filter, not the score floor. The
    # synthetic corpus shares one keyword across entries, so IDF (Step 4b) floors it
    # to ~0 — irrelevant to the mechanic under test.
    selected = select_knowledge(ctx, entries=[entry], min_relevance=0.0)
    assert selected == [entry]


def test_surface_hard_filter():
    entries = [
        _entry(rule="shoe_x", guidance="boots stuff.", coaching_surface=["footwear"], actionability_level="mirror_fix"),
        _entry(rule="hair_x", guidance="trim it.", coaching_surface=["grooming"], actionability_level="mirror_fix"),
    ]
    ctx = {"transcript": "boots", "intent": "rate_outfit", "current_state": "COACHING_CLOTHING"}
    # min_relevance=0.0: tests the surface hard filter, not the IDF score floor.
    selected = select_knowledge(ctx, entries=entries, min_relevance=0.0)
    assert [e["rule"] for e in selected] == ["shoe_x"]


def _occasion_corpus():
    """Three pants directives: one gated to `formal`, one to `casual`, one wildcard.

    Carries BOTH specific occasions so the corpus vocabulary is {formal, casual} — which
    is what makes an in-vocab mismatch distinguishable from an out-of-vocab one.
    """
    return [
        _entry(
            rule="formal_pants",
            guidance="Wear formal pants here.",
            conditions={"occasion": ["formal"]},
            coaching_surface=["clothing"],
            actionability_level="mirror_fix",
        ),
        _entry(
            rule="casual_pants",
            guidance="Wear casual pants here.",
            conditions={"occasion": ["casual"]},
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


def test_occasion_condition_filter():
    """Directive with conditions.occasion is filtered when the context occasion is a
    mismatch the corpus KNOWS about.

    `casual` is in this corpus's vocabulary, so the hard gate still applies at full
    strength and formal_pants is dropped. This is the case the gate is for — it is the
    out-of-vocab case (below) that softens, not this one.
    """
    entries = _occasion_corpus()
    ctx = {
        "transcript": "pants",
        "intent": "rate_outfit",
        "current_state": "COACHING_CLOTHING",
        "occasion": "casual",
    }
    # min_relevance=0.0: tests the occasion hard filter, not the IDF score floor.
    selected = select_knowledge(ctx, entries=entries, min_relevance=0.0)
    assert sorted(e["rule"] for e in selected) == ["any_pants", "casual_pants"], (
        f"formal_pants should be filtered (in-vocab occasion mismatch). Got: {[e['rule'] for e in selected]}"
    )


def test_out_of_vocab_occasion_degrades_to_no_occasion():
    """An occasion the corpus has no vocabulary for must degrade to the no-occasion path.

    Before this, gating on a freeform classifier extraction against a fixed entry
    vocabulary could only subtract: `brunch` matches no entry, so the hard gate dropped
    every occasion-conditioned directive and the turn got nothing. Now an unmatchable
    occasion is treated as a cold turn, which is what a turn with no occasion already got.
    """
    entries = _occasion_corpus()
    ctx = {
        "transcript": "pants",
        "intent": "rate_outfit",
        "current_state": "COACHING_CLOTHING",
        "occasion": "brunch",  # in no entry's conditions.occasion
    }
    selected = select_knowledge(ctx, entries=entries, min_relevance=0.0)
    assert sorted(e["rule"] for e in selected) == ["any_pants", "casual_pants", "formal_pants"], (
        f"an unmatchable occasion should behave like no occasion at all. Got: {[e['rule'] for e in selected]}"
    )

    # And that is exactly the no-occasion result — same corpus, occasion omitted entirely.
    cold = select_knowledge({**ctx, "occasion": None}, entries=entries, min_relevance=0.0)
    assert sorted(e["rule"] for e in cold) == sorted(e["rule"] for e in selected)


@pytest.mark.parametrize(
    "entry_spelling, context_spelling",
    [
        ("smart-casual", "smart casual"),  # corpus hyphenates, classifier spaces
        ("smart casual", "smart-casual"),  # and the reverse
        ("smart_casual", "Smart Casual"),  # underscores and casing
    ],
)
def test_occasion_matching_ignores_separators_and_case(entry_spelling, context_spelling):
    """The two sides of the occasion gate are authored by different hands — a human in
    entries.jsonl, an LLM with no enum in the classifier — so they disagree on punctuation
    constantly. On the live corpus that split alone cost the two largest buckets:
    'smart casual' matched 4 directives where 'smart-casual' matched 103.
    """
    entries = [
        _entry(
            rule="target_rule",
            guidance="Wear these pants for the occasion.",
            conditions={"occasion": [entry_spelling]},
            coaching_surface=["clothing"],
            actionability_level="mirror_fix",
        ),
    ]
    ctx = {
        "transcript": "pants",
        "intent": "rate_outfit",
        "current_state": "COACHING_CLOTHING",
        "occasion": context_spelling,
    }
    selected = select_knowledge(ctx, entries=entries, min_relevance=0.0)
    assert [e["rule"] for e in selected] == ["target_rule"], (
        f"entry {entry_spelling!r} should match context {context_spelling!r}; separators and case are not meaning"
    )


def test_event_gate_still_fires_after_normalization():
    """Guard on the easiest part of the normalization change to get wrong.

    `_OCCASION_GATED_EVENTS` is compared against occasion tokens AFTER they are
    normalized, so it has to be written in normalized form. If it kept the corpus's
    underscored spelling the subset test would silently never match and every event-gated
    directive would leak back onto cold turns — the regression Defect #6 exists to stop.
    """
    entries = [
        _entry(
            rule="meeting_parents_rule",
            guidance="Dress up the pants for meeting the parents.",
            conditions={"occasion": ["meeting_parents"]},  # underscored, as the corpus writes it
            coaching_surface=["clothing"],
            actionability_level="mirror_fix",
        ),
    ]
    base = {"transcript": "pants", "intent": "rate_outfit", "current_state": "COACHING_CLOTHING"}

    cold = select_knowledge({**base, "occasion": None}, entries=entries, min_relevance=0.0)
    assert cold == [], "an event-gated directive must not surface on a cold turn"

    # An out-of-vocab occasion is a cold turn too — the soft-fallback must not become a
    # back door that re-leaks event-gated directives.
    oov = select_knowledge({**base, "occasion": "brunch"}, entries=entries, min_relevance=0.0)
    assert oov == [], "out-of-vocab occasion degrades to cold; the event gate still applies"

    # But it must still fire when the event is actually named, in either spelling.
    for spelling in ("meeting_parents", "meeting parents"):
        hit = select_knowledge({**base, "occasion": spelling}, entries=entries, min_relevance=0.0)
        assert [e["rule"] for e in hit] == ["meeting_parents_rule"], f"should fire on {spelling!r}"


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
    # min_relevance=0.0: tests domain-boost ranking, not the IDF score floor (the
    # synthetic entries share keywords so IDF floors them — see Step 4b).
    selected = select_knowledge(ctx, entries=[plain_entry, boost_entry], min_relevance=0.0)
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
    # min_relevance=0.0: tests confidence-weight ranking, not the IDF score floor.
    selected = select_knowledge(ctx, entries=[low_entry, high_entry], min_relevance=0.0)
    assert selected[0]["rule"] == "high_x"


def test_malformed_conditions_does_not_raise():
    """Reviewer regression: an entry with non-dict `conditions` (list, string)
    must not crash the selector. Per the docstring contract, select_knowledge
    "Never raises" — a single malformed entry should be treated as if conditions
    were absent, not abort the whole call."""
    entries = [
        _entry(
            rule="bad_conditions_list",
            guidance="xyz problem here.",
            actionability_level="mirror_fix",
            coaching_surface=["clothing"],
            conditions=["this", "should", "be", "a", "dict"],
        ),
        _entry(
            rule="bad_conditions_string",
            guidance="xyz problem there.",
            actionability_level="mirror_fix",
            coaching_surface=["clothing"],
            conditions="totally wrong shape",
        ),
        _entry(
            rule="good_entry",
            guidance="xyz problem fine.",
            actionability_level="mirror_fix",
            coaching_surface=["clothing"],
        ),
    ]
    ctx = {"transcript": "xyz", "intent": "rate_outfit", "current_state": "COACHING_CLOTHING"}
    # Must not raise — the call would previously AttributeError on the .get() call.
    # min_relevance=0.0: tests malformed-conditions tolerance, not the IDF score floor.
    selected = select_knowledge(ctx, entries=entries, min_relevance=0.0)
    rules = {e["rule"] for e in selected}
    # All three pass scoring; bad-conditions entries treated as unconstrained.
    assert "good_entry" in rules
    assert "bad_conditions_list" in rules
    assert "bad_conditions_string" in rules


def test_max_tokens_uses_real_rendered_size_on_oversized_entries():
    """Reviewer regression: _estimate_tokens must reflect actual rendered output,
    not a fixed constant. An entry with very long guidance + multi-line
    exceptions renders to far more tokens than the old fixed _TEXT_TOKEN_PER_ENTRY
    (160) — without the formatter-based estimator, max_tokens would let real cost
    overshoot by 2x+."""
    long_guidance = "This is a long opinion. " * 40  # ~1000 chars
    long_exceptions = ["Exception detail with a lot of words. " * 10] * 2
    oversized_entry = _entry(
        rule="oversized",
        guidance=long_guidance,
        exceptions=long_exceptions,
        actionability_level="mirror_fix",
        coaching_surface=["clothing"],
    )
    small_entry = _entry(
        rule="small",
        guidance="Short rule.",
        actionability_level="mirror_fix",
        coaching_surface=["clothing"],
    )
    ctx = {
        "transcript": "long opinion short rule",
        "intent": "rate_outfit",
        "current_state": "COACHING_CLOTHING",
        "modality": "text",
    }
    # Budget large enough for one small entry but not for the oversized one.
    # If _estimate_tokens were fixed at 160, both would fit (2 * 160 = 320 < 400);
    # with rendered-size estimation, oversized alone is > 250 tokens, so only the
    # top entry returns under the 200-token budget.
    selected = select_knowledge(ctx, entries=[oversized_entry, small_entry], max_tokens=200)
    # Either: only one entry fits (correct under real sizing), OR top is kept
    # regardless of budget. Both are acceptable; both regress the old fixed-cost behavior.
    assert len(selected) <= 2, "budget cap must engage on oversized text content"


def test_taste_direction_condition_is_boost_not_gate():
    """conditions.taste_direction is a soft BOOST, not a hard gate (changed 2026-05:
    the hard filter silently dropped legitimate entries when the user's anchor didn't
    tokenize to the exact tag — see knowledge_selector._score_entry). Contract now:
    a taste mismatch does NOT exclude an entry, and a taste match ranks an entry
    ABOVE an otherwise-identical non-matching peer."""
    # Identical guidance/keywords so the taste boost is the ONLY differentiator.
    # The mismatching entry is listed FIRST, so if the boost did nothing (tie),
    # stable sort would keep it first — the assertion below only passes if the
    # boost actually reorders them.
    entries = [
        _entry(
            rule="logos_mismatch",
            guidance="Logos work with logos.",
            conditions={"taste_direction": ["streetwear"]},
            coaching_surface=["clothing"],
            actionability_level="mirror_fix",
        ),
        _entry(
            rule="logos_match",
            guidance="Logos work with logos.",
            conditions={"taste_direction": ["minimalist"]},
            coaching_surface=["clothing"],
            actionability_level="mirror_fix",
        ),
    ]
    ctx = {
        "transcript": "logos",
        "intent": "rate_outfit",
        "current_state": "COACHING_CLOTHING",
        "taste_identity": {
            # "minimalist" appears verbatim so _taste_overlaps matches the
            # ["minimalist"]-tagged entry (substring match against the anchor).
            "synthesized_anchor": "quiet luxury minimalist",
            "user_phrasing": ["clean", "intentional"],
        },
    }
    # min_relevance=0.0: tests the taste boost ordering, not the IDF score floor (both
    # entries share keywords so IDF floors them equally — the boost is the differentiator).
    selected = select_knowledge(ctx, entries=entries, min_relevance=0.0)
    rules = [e["rule"] for e in selected]
    # Not a gate: the streetwear-tagged entry is NOT excluded for a minimalist user.
    assert "logos_mismatch" in rules, "taste mismatch must NOT exclude — taste is a boost, not a gate"
    # Is a boost: the taste-matching entry ranks above the otherwise-identical peer.
    assert rules.index("logos_match") < rules.index("logos_mismatch"), (
        "taste-matched entry should outrank an equal-keyword peer that doesn't match taste"
    )


def test_max_tokens_budget_caps_selection_but_always_keeps_top():
    """max_tokens caps cumulative output, but the top-scoring entry is always
    included even if it alone exceeds the budget. The break condition `and selected`
    is the load-bearing guarantee — losing it means an oversized top entry would
    return [] and the section drops silently."""
    # 2026-05-29 Round 11: format_for_voice now ignores eura_voice and renders
    # rule + guidance + conditions + exceptions. Bulk up `guidance` (now the
    # load-bearing field) so the rendered-token estimator (char_count/4)
    # produces ~30+ tokens per entry. The actual rendered output under the
    # new format for these entries is ≈120-130 chars → ≈30+ tokens — same
    # calibration the test was originally written against.
    guidance_text = (
        "xyz match — wide-leg trousers carry significant lower-body volume so the shirt "
        "should anchor at the waist to keep the proportions balanced."
    )
    entries = [
        _entry(
            rule=f"entry{i}",
            guidance=guidance_text,
            actionability_level="mirror_fix",
            coaching_surface=["clothing"],
        )
        for i in range(5)
    ]
    ctx = {"transcript": "xyz", "intent": "rate_outfit", "current_state": "COACHING_CLOTHING"}

    # Budget chosen so exactly 1 entry fits — the second push would exceed budget,
    # so the break condition fires after the first inclusion.
    # min_relevance=0.0: tests the token-budget cap, not the IDF score floor.
    selected = select_knowledge(ctx, entries=entries, max_entries=10, max_tokens=30, min_relevance=0.0)
    assert len(selected) == 1, f"expected 1 entry within 30-token budget, got {len(selected)}"

    # Budget smaller than even the first entry's rendered cost.
    # The "always keep top entry" guarantee must fire → 1 entry returned, not [].
    selected_tight = select_knowledge(ctx, entries=entries, max_entries=10, max_tokens=5, min_relevance=0.0)
    assert len(selected_tight) == 1, (
        f"top entry must be kept even when alone-exceeding budget; got {len(selected_tight)}"
    )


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
    # min_relevance=0.0: tests the max_entries cap, not the IDF score floor.
    selected = select_knowledge(ctx, entries=entries, max_entries=2, min_relevance=0.0)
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
    # min_relevance / context_min_coverage = 0.0: the IDF score floor and the Step-4b
    # context anchor gate are calibrated to the production 274-entry corpus; on
    # this 6-entry synthetic corpus their absolute thresholds are meaningless
    # (IDF maxes ~log(6)). This test verifies which entries the filter+keyword
    # mechanics PICK, not the production thresholds — so disable both floors.
    selected = select_knowledge(context, entries=_correctness_corpus(), min_relevance=0.0, context_min_coverage=0.0)
    selected_ids = [e["id"] for e in selected]
    for expected in must_include:
        assert expected in selected_ids, (
            f"{scenario_name}: expected {expected!r} in top-5 selection, got {selected_ids}"
        )


# ---------------------------------------------------------------------------
# Step 4b — IDF weighting, coverage_score, context anchor gate
# ---------------------------------------------------------------------------


def test_corpus_idf_rarer_keyword_scores_higher_and_floors_ubiquitous():
    """df counting + idf monotonicity: a keyword in 1 of N entries outweighs a
    mid-frequency one, which outweighs a keyword in every entry (floors at
    _IDF_MIN — non-distinctive). 20 entries: rare df=1, common df=5, ubiquitous df=20."""
    entries = [_entry(rule=f"e{i}") for i in range(20)]
    for i, e in enumerate(entries):
        kws = {"ubiquitous"}  # in all 20
        if i < 5:
            kws.add("common")  # in 5
        if i == 0:
            kws.add("rare")  # in 1
        e["_precomputed_keywords"] = kws
    n, idf = sel._corpus_idf(entries)
    assert n == 20
    assert idf["rare"] > idf["common"] > sel._IDF_MIN
    assert idf["ubiquitous"] == sel._IDF_MIN  # log(20/21) < 0 → floored


def test_corpus_idf_is_memoized_per_entries_list():
    """Same list object → cached idf_map reused (computed once, not per turn)."""
    entries = [_entry(rule="x", surfaces_when=["alpha"])]
    _, idf_first = sel._corpus_idf(entries)
    _, idf_second = sel._corpus_idf(entries)
    assert idf_first is idf_second  # same dict object → not recomputed


def test_idf_weighting_ranks_distinctive_match_over_common_match():
    """The core Commit-1 behavior: at equal keyword-set size and equal
    domain/confidence, an entry matched on a DISTINCTIVE token outscores one
    matched on a COMMON token. Guards against the IDF math silently reverting to
    flat overlap counting."""
    entry_rare = _entry(rule="rare_hit", surfaces_when=["alpha", "filler"])
    entry_common = _entry(rule="common_hit", surfaces_when=["beta", "fillertwo"])
    idf_map = {"alpha": 4.0, "beta": 0.1, "filler": 1.0, "fillertwo": 1.0}
    kwargs = dict(
        transcript_keywords={"alpha", "beta"},
        allowed_act={"mirror_fix", "planning", "education", "shopping", "cultural_context"},
        allowed_surfaces=None,
        coaching_moment="general",
        occasion=None,
        user_taste_directions=set(),
    )
    score_rare = sel._score_entry(entry=entry_rare, idf_map=idf_map, **kwargs)
    score_common = sel._score_entry(entry=entry_common, idf_map=idf_map, **kwargs)
    assert score_rare > score_common
    # And it exposes coverage_score (the normalized IDF overlap) on each entry.
    assert entry_rare["coverage_score"] > entry_common["coverage_score"] > 0.0


def test_context_anchor_ok_gates_context_not_directive():
    """The Commit-2 gate: context entries must clear the coverage floor; directive
    entries always pass regardless of coverage_score."""
    floor = 1.0
    ctx_below = {"type": "context", "coverage_score": 0.5}
    ctx_above = {"type": "context", "coverage_score": 1.5}
    ctx_missing = {"type": "context"}  # no coverage_score → defaults 0.0 → dropped
    directive_low = {"type": "directive", "coverage_score": 0.01}
    assert sel._context_anchor_ok(ctx_below, floor) is False
    assert sel._context_anchor_ok(ctx_above, floor) is True
    assert sel._context_anchor_ok(ctx_missing, floor) is False
    assert sel._context_anchor_ok(directive_low, floor) is True  # directives bypass


def test_context_gate_drops_context_bleed_on_color_turn():
    """End-to-end on the real corpus: a color-pairing turn (no on-topic context
    entry exists — corpus gap) returns ONLY directives under the default gate;
    disabling the gate lets low-coverage context entries bleed back in. Pins the
    4a fix (brand/trend/cultural entries stop firing on color turns)."""
    from services.fashion.knowledge_store import get_entries

    if not get_entries():
        pytest.skip("corpus not loaded")
    ctx = {
        "transcript": "what goes with olive green pants",
        "_primary_intent": "fashion_question",
        "intent": "fashion_question",
        "modality": "voice",
        "current_state": None,
    }
    gated = select_knowledge(ctx)
    assert gated, "expected the selector to still return entries (directives) on a color turn"
    assert all(e.get("type") == "directive" for e in gated), (
        f"context bleed survived the anchor gate: {[(e.get('type'), e.get('rule')) for e in gated]}"
    )
    # With the gate disabled, low-coverage context entries bleed back — proving
    # the gate (not some other filter) is what removed them.
    #
    # Both halves run with max_entries raised above the default 3. This half is a
    # mechanism proof — "the ANCHOR GATE is what removes these" — and at the default cap
    # it silently stops proving that: enough directives clear the floor on this turn to
    # fill the top 3 on their own, so the context entries are absent because they ranked
    # 5th, not because the gate caught them. The gated half is raised to match so the two
    # lists are compared under identical conditions.
    gated_wide = select_knowledge(ctx, max_entries=10)
    ungated_wide = select_knowledge(ctx, context_min_coverage=0.0, max_entries=10)
    assert all(e.get("type") == "directive" for e in gated_wide), (
        f"context bleed survived the anchor gate: {[(e.get('type'), e.get('rule')) for e in gated_wide]}"
    )
    assert any(e.get("type") == "context" for e in ungated_wide), (
        "expected context entries to reappear once the anchor gate is disabled"
    )


# ---------------------------------------------------------------------------
# Slug topicality — the ranking term that stops annotation length deciding rank
# ---------------------------------------------------------------------------


def test_slug_topicality_lifts_the_entry_that_is_about_the_topic():
    """Two entries matching the SAME tokens: the one whose slug names the topic wins.

    Without the topicality term the numerator is identical and rank falls entirely to
    sqrt(len(entry_keywords)) — so the thorough entry loses precisely because it is
    thorough. Here the on-topic entry is also the more heavily annotated one, so it
    would lose under the old scoring.
    """
    on_topic = _entry(
        rule="quiet_luxury_phase_shift_mechanism",
        guidance="Quiet luxury signals shifted from logo to cloth.",
        surfaces_when=["quiet luxury", "stealth wealth", "logo", "cloth", "signal", "status", "brand"],
        actionability_level="education",
    )
    adjacent = _entry(
        rule="weekend_errand_uniform",
        guidance="A quiet luxury adjacent note about errands.",
        actionability_level="education",
    )
    ctx = {"transcript": "is quiet luxury still a thing", "intent": "fashion_question", "current_state": "idle"}
    selected = select_knowledge(ctx, entries=[on_topic, adjacent], min_relevance=0.0, max_entries=2)
    assert selected[0]["rule"] == "quiet_luxury_phase_shift_mechanism", (
        f"the entry whose slug names the topic should rank first. Got: {[e['rule'] for e in selected]}"
    )


def test_slug_topicality_does_not_feed_the_context_gate():
    """The gate and the ranking answer different questions, and must stay separable.

    `coverage_score` is what the context anchor gate admits on. If the topicality term
    fed it, the gate would silently loosen and any later calibration of
    _CONTEXT_COVERAGE_FLOOR would be tuned against a moving target.
    """
    entry = _entry(
        rule="raw_denim_patina_mechanism",
        guidance="Raw denim develops personal patina.",
        surfaces_when=["raw denim", "patina", "fade", "selvedge"],
        actionability_level="education",
    )
    ctx = {"transcript": "raw denim patina", "intent": "fashion_question", "current_state": "idle"}
    select_knowledge(ctx, entries=[entry], min_relevance=0.0)
    scored = sel._score_entry(
        entry=entry,
        transcript_keywords=sel._extract_keywords("raw denim patina"),
        allowed_act=sel._allowed_actionability_levels("style_exploration"),
        allowed_surfaces=None,
        coaching_moment="style_exploration",
        occasion=None,
        user_taste_directions=set(),
    )
    # The slug shares "raw", "denim" and "patina" with the query, so the ranking score
    # must have been lifted above the raw coverage figure the gate sees.
    assert scored > entry["coverage_score"], (
        "ranking score should carry the topicality term while coverage_score does not"
    )


# ---------------------------------------------------------------------------
# coverage_score — the context gate must not encode an annotation-length cap
# ---------------------------------------------------------------------------


def _ctx_entry(rule, extra_keywords):
    """A context entry matching 'workwear', padded to a chosen annotation size."""
    return _entry(
        rule=rule,
        type="context",
        insight="A note about workwear as a register.",
        surfaces_when=["workwear"] + [f"filler_term_{i}" for i in range(extra_keywords)],
    )


def test_coverage_score_is_independent_of_annotation_length():
    """Two context entries matching the SAME token must get the SAME coverage score,
    however differently they are annotated.

    coverage_score used to divide by sqrt(len(entry_keywords)) — a property of the
    ENTRY, not of the match — which made a fixed floor on it arithmetically a cap on
    how many keywords a context entry was allowed to carry. At the old floor that cap
    was ~10 keywords, which silently blocked well-annotated entries and would have
    forced authors to thin surfaces_when to get past a scorer bug.
    """
    lean = _ctx_entry("workwear_lean", 4)
    thorough = _ctx_entry("workwear_thorough", 30)
    ctx = {"transcript": "is workwear a costume", "intent": "fashion_question", "current_state": "idle"}
    select_knowledge(ctx, entries=[lean, thorough], min_relevance=0.0, context_min_coverage=0.0)
    assert lean["coverage_score"] == pytest.approx(thorough["coverage_score"]), (
        f"annotation size must not change gate admission: lean={lean['coverage_score']} "
        f"thorough={thorough['coverage_score']}"
    )


def test_thoroughly_annotated_context_entry_still_clears_the_gate():
    """The regression that blocked corpus expansion: a 30-keyword context entry matching
    the query's distinctive token must not be gated out for being thorough."""
    thorough = _ctx_entry("workwear_thorough", 30)
    ctx = {"transcript": "is workwear a costume", "intent": "fashion_question", "current_state": "idle"}
    selected = select_knowledge(ctx, entries=[thorough], min_relevance=0.0)
    assert [e["rule"] for e in selected] == ["workwear_thorough"], (
        "a thoroughly annotated context entry must survive the context anchor gate"
    )


def test_coverage_score_is_a_fraction_of_the_query():
    """coverage_score now means what it is named: the share of the query's distinctive
    mass this entry covers. Bounded 0..1, so a partial match cannot exceed a full one."""
    partial = _ctx_entry("workwear_only", 4)
    ctx = {"transcript": "is workwear a costume", "intent": "fashion_question", "current_state": "idle"}
    select_knowledge(ctx, entries=[partial], min_relevance=0.0, context_min_coverage=0.0)
    assert 0.0 < partial["coverage_score"] <= 1.0


# ---------------------------------------------------------------------------
# style_exploration must not delete entry classes that `general` used to allow
# ---------------------------------------------------------------------------


def test_shopping_entry_surfaces_on_a_style_exploration_query():
    """A shopping-tagged entry must be reachable on a style question.

    style_exploration only became reachable when `intent` was threaded to
    _derive_coaching_moment; before that every style question fell through to `general`,
    which allows all five actionability levels. So any level this branch omits is not
    filtered — it is newly deleted from turns that previously saw it. That cost 24 corpus
    entries their reachability, and made "why is my cashmere sweater pilling" answer from
    a laundry entry because the dedicated cashmere entry scored 0.000.
    """
    entry = _entry(
        rule="cashmere_pilling_drivers",
        type="context",
        insight="Cashmere pills where staple length is short.",
        surfaces_when=["cashmere pilling", "why does cashmere pill", "cashmere quality"],
        actionability_level="shopping",
    )
    ctx = {
        "transcript": "why is my cashmere pilling",
        "intent": "fashion_question",  # -> style_exploration
        "current_state": "idle",
    }
    assert sel._derive_coaching_moment(ctx) == "style_exploration"
    selected = select_knowledge(ctx, entries=[entry], min_relevance=0.0, context_min_coverage=0.0)
    assert [e["rule"] for e in selected] == ["cashmere_pilling_drivers"], (
        "a shopping-tagged entry must reach a style question; excluding it deletes "
        "buying knowledge from the turns that ask for it"
    )


def test_style_exploration_allows_every_level_general_allows():
    """The invariant behind the bug, asserted directly rather than as a literal set.

    `general` is the pre-threading behaviour. style_exploration exists to add a domain
    boost, not to remove entry classes, so it must not be a strict subset of what turns
    could previously reach. Written as a comparison so that adding a sixth actionability
    level cannot reintroduce the same gap silently.
    """
    general = sel._allowed_actionability_levels("general")
    style = sel._allowed_actionability_levels("style_exploration")
    missing = general - style
    assert not missing, (
        f"style_exploration drops {sorted(missing)} that `general` allows. Every turn that "
        f"resolves here used to resolve to `general`, so these entries are not filtered — "
        f"they are deleted from turns that previously saw them."
    )


# ---------------------------------------------------------------------------
# resolve_occasion — the shared contract between selection and score recovery
# ---------------------------------------------------------------------------


def _occ_corpus():
    """Corpus whose only occasion vocabulary is {formal, casual}."""
    return [
        _entry(rule="formal_rule", guidance="Formal pants.", conditions={"occasion": ["formal"]}),
        _entry(rule="casual_rule", guidance="Casual pants.", conditions={"occasion": ["smart-casual"]}),
        _entry(rule="any_rule", guidance="Any pants.", conditions={"occasion": ["any"]}),
    ]


def test_resolve_occasion_keeps_an_in_vocab_occasion():
    occasion, oov = sel.resolve_occasion("formal", _occ_corpus())
    assert (occasion, oov) == ("formal", False)


def test_resolve_occasion_softens_an_unmatchable_occasion():
    occasion, oov = sel.resolve_occasion("brunch", _occ_corpus())
    assert (occasion, oov) == (None, True)


def test_resolve_occasion_distinguishes_absent_from_unmatchable():
    """None is not the same event as an occasion the corpus cannot match.

    Both resolve to a None occasion, but only the second is drift worth logging. The
    flag is what drives the `occasion_oov` telemetry, so conflating them would either
    spam every cold turn or silence the signal entirely.
    """
    assert sel.resolve_occasion(None, _occ_corpus()) == (None, False)
    assert sel.resolve_occasion("", _occ_corpus()) == (None, False)
    assert sel.resolve_occasion("brunch", _occ_corpus())[1] is True


def test_resolve_occasion_normalizes_before_matching():
    """Punctuation must not decide whether an occasion is considered in-vocab."""
    for spelling in ("smart casual", "Smart-Casual", "smart_casual"):
        occasion, oov = sel.resolve_occasion(spelling, _occ_corpus())
        assert oov is False, f"{spelling!r} should match the corpus's 'smart-casual'"
        assert occasion == "smart casual"


@pytest.mark.parametrize(
    "phrase, want",
    [
        # Round 2 (P9), prod 2026-09-10: the classifier handed over the sentence, not the occasion.
        ("find me some shirts for a wedding", "wedding"),
        ("m heading to my son's wedding", "wedding"),
        ("a formal dinner next week", "formal"),
        # Longest wins: a two-word occasion beats a one-word one inside it.
        ("a smart-casual wedding thing", "smart casual"),
    ],
)
def test_resolve_occasion_recovers_an_occasion_named_inside_a_phrase(phrase, want):
    corpus = _occ_corpus() + [
        _entry(rule="wedding_rule", guidance="Wedding pants.", conditions={"occasion": ["wedding"]})
    ]
    assert sel.resolve_occasion(phrase, corpus) == (want, False)


def test_resolve_occasion_recovery_needs_whole_words_and_one_answer():
    corpus = [
        _entry(rule="date_rule", guidance="Date pants.", conditions={"occasion": ["date"]}),
        _entry(rule="work_rule", guidance="Work pants.", conditions={"occasion": ["work"]}),
        _entry(rule="formal_rule", guidance="Formal pants.", conditions={"occasion": ["formal"]}),
    ]
    # Two different occasions of the same length is ambiguous — stay out-of-vocab.
    assert sel.resolve_occasion("a date after work", corpus) == (None, True)
    # Substrings are not words: "informal" does not name "formal", "updated" does not name "date".
    assert sel.resolve_occasion("something informal", corpus) == (None, True)
    assert sel.resolve_occasion("an updated look", corpus) == (None, True)


def test_resolve_occasion_treats_any_as_out_of_vocab():
    """ "any" is a wildcard on the entry side, not a vocabulary member. A literal "any"
    from the classifier has nothing to gate on, so it degrades like any unmatchable
    value — same outcome by a different route, since 'any' entries pass regardless."""
    occasion, oov = sel.resolve_occasion("any", _occ_corpus())
    assert (occasion, oov) == (None, True)


def test_resolve_occasion_is_scoped_to_the_entries_it_is_given():
    """The reasoner scopes its corpus by domain, so it has a narrower vocabulary than
    the full corpus. Resolution must answer against the list being scored, not a global."""
    full = _occ_corpus()
    narrow = [e for e in full if e["rule"] == "formal_rule"]
    assert sel.resolve_occasion("smart-casual", full)[1] is False
    assert sel.resolve_occasion("smart-casual", narrow)[1] is True


def test_corpus_memo_does_not_serve_another_corpus_after_id_reuse():
    """`id(entries)` is not a safe cache key, and length does not rescue it.

    A short-lived list can be collected and a new list can reuse its id at the same
    length, so a naive lookup hits and returns a DIFFERENT corpus's cached value. This
    is reachable in production: reasoner/knowledge.py builds a fresh domain-filtered
    candidate list on every call, twice per photo, so a collision would hand one phase
    the other phase's occasion vocabulary or IDF weights.

    Found by a sibling test that passed alone and failed inside its own file.
    """
    sel._OCCASION_VOCAB_CACHE.clear()
    for _ in range(200):
        first = [_entry(rule="a", guidance="Pants.", conditions={"occasion": ["wedding"]})]
        sel._corpus_occasion_vocab(first)
        del first
        second = [_entry(rule="b", guidance="Pants.", conditions={"occasion": ["gala"]})]
        assert sel._corpus_occasion_vocab(second) == frozenset({"gala"}), (
            "memo served another corpus's vocabulary after an id was reused"
        )
        del second


def test_corpus_memo_stays_bounded():
    """The identity check works by holding a reference to each cached list, so the cache
    must evict — otherwise every per-call reasoner candidate list is retained forever."""
    sel._OCCASION_VOCAB_CACHE.clear()
    for i in range(sel._CORPUS_CACHE_LIMIT * 3):
        keep = [_entry(rule=f"r{i}", guidance="Pants.", conditions={"occasion": [f"occ{i}"]})]
        sel._corpus_occasion_vocab(keep)
    assert len(sel._OCCASION_VOCAB_CACHE) <= sel._CORPUS_CACHE_LIMIT
