"""
Tests for the regex intent fast path in intent_classifier.py.
Verifies true positives, true negatives, flow bypass, and multi-intent bail-out.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import pytest

from controller.intent_classifier import _try_regex_fast_path, classify_intents


class TestRegexFastPathPositives:
    """True positives — these should match."""

    @pytest.mark.skip(reason="Phase 0 — generate_outfit routing severed; returns to taxonomy in a future phase")
    @pytest.mark.parametrize(
        "text,expected",
        [
            ("make me a casual outfit", "generate_outfit"),
            ("create an outfit for work", "generate_outfit"),
            ("put together a look for dinner", "generate_outfit"),
            ("suggest an outfit", "generate_outfit"),
            ("what should I wear tomorrow", "generate_outfit"),
            ("dress me for a wedding", "generate_outfit"),
            ("style me for tonight", "generate_outfit"),
        ],
    )
    def test_generate_outfit(self, text, expected):
        result = _try_regex_fast_path(text)
        assert result is not None
        assert result[0]["intent"] == expected

    @pytest.mark.parametrize(
        "text,expected",
        [
            ("rate my outfit", "rate_outfit"),
            ("rate this out of 10", "rate_outfit"),
            ("give me a score", "rate_outfit"),
            ("give me a rating", "rate_outfit"),
            ("rate the outfit", "rate_outfit"),
        ],
    )
    def test_rate_outfit(self, text, expected):
        result = _try_regex_fast_path(text)
        assert result is not None
        assert result[0]["intent"] == expected

    @pytest.mark.skip(reason="Phase 0 — show_closet routing severed (closet management retired)")
    @pytest.mark.parametrize(
        "text,expected",
        [
            ("show me my closet", "show_closet"),
            ("show closet", "show_closet"),
            ("what's in my wardrobe", "show_closet"),
            ("what's in my closet", "show_closet"),
        ],
    )
    def test_show_closet(self, text, expected):
        result = _try_regex_fast_path(text)
        assert result is not None
        assert result[0]["intent"] == expected

    @pytest.mark.parametrize(
        "text,expected",
        [
            ("how do I look", "analyze_outfit"),
            ("what do you think", "analyze_outfit"),
            ("does this look good", "analyze_outfit"),
            ("does this work", "analyze_outfit"),
            ("thoughts on this outfit", "analyze_outfit"),
            # 2026-05-27: Fix 4 — after narrowing `what do you think`, the
            # outfit-pointing forms must still match (regression coverage).
            ("what do you think of this outfit", "analyze_outfit"),
            ("what do you think of my fit", "analyze_outfit"),
            ("what do you think about my outfit", "analyze_outfit"),
            ("what do you think of it", "analyze_outfit"),
            ("what do you think?", "analyze_outfit"),
        ],
    )
    def test_analyze_outfit(self, text, expected):
        result = _try_regex_fast_path(text)
        assert result is not None
        assert result[0]["intent"] == expected

    @pytest.mark.parametrize(
        "text",
        [
            # 2026-05-27: Fix 4 — brand/concept questions used to short-circuit
            # to analyze_outfit via the bare `^what do you think\b` pattern.
            # After narrowing, they must fall through (return None) so the LLM
            # classifier can route them to fashion_question / brand_preference.
            "what do you think of bode",
            "what do you think of samuel zelig",
            "what do you think of gorpcore",
            "what do you think of nike",
            # Note: "what do you think of the row" still over-matches because
            # `the` has to be allowed for "of the fit/outfit". Known limitation
            # surfaced in /validate-changes remaining risks.
        ],
    )
    def test_analyze_outfit_does_not_match_brand_questions(self, text):
        result = _try_regex_fast_path(text)
        assert result is None, (
            f"Brand/concept question {text!r} unexpectedly matched a regex pattern "
            f"(would short-circuit the LLM classifier). Got: {result}"
        )

    # 2026-05-27: Fix 9 — "What does X look like" must route to fashion_question
    # (concept/style description), NOT analyze_outfit (asking about the user's
    # current outfit). Live bug: "So what does that look like?" → LLM returned
    # analyze_outfit → FSM went to RATING → "What are you wearing?" — wrong.
    @pytest.mark.parametrize(
        "text",
        [
            "So what does that look like?",
            "What does gorpcore look like?",
            "What does creative director style look like?",
            "what does old money look like",
            "how does preppy look like",
        ],
    )
    def test_look_like_concept_routes_to_fashion_question(self, text):
        result = _try_regex_fast_path(text)
        assert result is not None, f"Concept 'look like' query {text!r} did not match fast-path"
        assert result[0]["intent"] == "fashion_question", (
            f"{text!r} matched as {result[0]['intent']!r}, expected fashion_question "
            f"(would otherwise misroute to analyze_outfit via LLM)"
        )

    # Self-referential "look like" must NOT match the fashion_question fast-path
    # — it should fall through to either an existing analyze_outfit pattern or
    # the LLM (which routes "my outfit" / "this" cases to analyze_outfit).
    @pytest.mark.parametrize(
        "text",
        [
            "What does my outfit look like?",
            "What does my fit look like?",
            "How does this look like?",
        ],
    )
    def test_self_referential_look_like_does_not_match_fashion_question(self, text):
        result = _try_regex_fast_path(text)
        if result is not None:
            assert result[0]["intent"] != "fashion_question", (
                f"{text!r} routed to fashion_question — self-referential 'my/this' "
                f"should fall through to analyze_outfit via LLM"
            )

    @pytest.mark.skip(reason="Phase 0 — add_to_closet routing severed (closet management retired)")
    @pytest.mark.parametrize(
        "text,expected",
        [
            ("add this to my closet", "add_to_closet"),
            ("save this to my wardrobe", "add_to_closet"),
            ("save it to closet", "add_to_closet"),
        ],
    )
    def test_add_to_closet(self, text, expected):
        result = _try_regex_fast_path(text)
        assert result is not None
        assert result[0]["intent"] == expected


class TestRegexFastPathNegatives:
    """True negatives — these should NOT match (fall through to LLM)."""

    @pytest.mark.parametrize(
        "text",
        [
            "got a date on Friday",  # implicit generate — needs LLM
            "I had a bad day",  # small_talk
            "what colors go with navy",  # fashion_question
            "something more casual",  # refine_outfit (flow_aware, but needs active flow)
            "do my blazer and sneakers go together",  # check_compatibility
            "I'm excited for tonight",  # small_talk
            # "thanks" moved out at CD6 (2026-09-04) — see test_thanks_is_intercepted_earlier.
        ],
    )
    def test_no_match(self, text):
        """These inputs should NOT match any regex pattern when flow is idle/None."""
        result = _try_regex_fast_path(text)
        assert result is None

    def test_thanks_is_intercepted_earlier_than_this_function(self):
        """ "thanks" DOES match CD6's closure branch, and never reaches it in production.

        `classify_intents` runs `classify_chat_type` (intent_classifier.py:737) BEFORE
        `_try_regex_fast_path` (:744), and "thanks" classifies as `thanks` there — so the pipeline
        short-circuits above CD6. This test calls the fast path directly, which the real path
        never does with this input.

        Kept as an explicit assertion rather than deleted: the ORDERING is the thing that makes
        it true, and if someone reorders those two calls this fails and says why.
        """
        from controller.intent_classifier import classify_chat_type

        assert classify_chat_type("thanks") != "unknown"
        result = _try_regex_fast_path("thanks")
        assert result is not None
        assert result[0]["params"].get("closure_signal") is True

    @pytest.mark.skip(reason="Phase 0 — reject_item and wardrobe_analytics routing severed")
    @pytest.mark.parametrize(
        "text,expected_intent",
        [
            ("change the top", "reject_item"),
            ("what are my most versatile pieces", "wardrobe_analytics"),
        ],
    )
    def test_new_idle_patterns_match(self, text, expected_intent):
        """Inputs that now match regex patterns added for non-generation intents."""
        result = _try_regex_fast_path(text)
        assert result is not None
        assert result[0]["intent"] == expected_intent


class TestRegexFastPathFlowBypass:
    """During active flows, regex should always return None."""

    @pytest.mark.parametrize("flow", ["generation", "rating", "addition", "search"])
    def test_active_flow_bypasses_regex(self, flow):
        result = _try_regex_fast_path("make me an outfit", current_flow=flow)
        assert result is None

    def test_idle_flow_allows_regex(self):
        # Phase 0: "make me an outfit" no longer matches any regex (generate_outfit removed).
        # Use a kept intent's pattern instead.
        result = _try_regex_fast_path("rate my outfit", current_flow="idle")
        assert result is not None

    def test_no_flow_allows_regex(self):
        # Phase 0: same as above — use a kept intent.
        result = _try_regex_fast_path("rate my outfit", current_flow=None)
        assert result is not None


class TestRegexFastPathMultiIntent:
    """Multi-intent inputs should bail out to the LLM."""

    @pytest.mark.parametrize(
        "text",
        [
            "rate my outfit and add to closet",
            "rate this and save it",
            "add this to closet and also rate it",
            "rate this, then save it",
            "rate this & save it",
            "show closet, and then my best basics",
            "make me an outfit plus schedule it",
            "rate my outfit, and add to closet",
        ],
    )
    def test_multi_intent_bails_out(self, text):
        result = _try_regex_fast_path(text)
        assert result is None


class TestRegexFastPathClosingSignals:
    """Pass 2.3 — closing signals route to general_chat, not analyze_outfit.

    These miss the bare-confirmation pattern and otherwise fall to the LLM,
    which reads "this/it" as an outfit ref → analyze_outfit → blind re-ask.
    general_chat is flow_aware, so they fire even during an active rating flow
    (the realistic scenario — the user just got a read and is settling).
    """

    @pytest.mark.parametrize(
        "text",
        [
            "cool, I'll do that",
            "I am going with this",
            "that works, I'm good",
            "I feel good about this now, thanks",
            "I'm going with this",
            "I'm rolling with it",
            "works for me",
            "I'll do that",
            "I'm set",
            # "we ('re/are) good/set/done" variants + trailing "?" (Pass 2.3 coverage gap)
            "we good",
            "we're good",
            "we are good",
            "we're set",
            "we done",
            "we good now?",
            "we're good?",
        ],
    )
    def test_closing_signals_route_to_general_chat(self, text):
        result = _try_regex_fast_path(text)
        assert result is not None, f"closing signal missed regex: {text!r}"
        assert result[0]["intent"] == "general_chat"

    def test_closing_signal_fires_during_active_rating_flow(self):
        # general_chat is flow_aware → must still fire mid-rating.
        result = _try_regex_fast_path("I'm going with this", current_flow="rating")
        assert result is not None
        assert result[0]["intent"] == "general_chat"

    @pytest.mark.parametrize(
        "text",
        [
            "that works but the shoes are off",  # genuine follow-up — needs LLM
            "I'm going to the gym",  # not a closing — needs LLM
            "should I go with this or that",  # a question — needs LLM
            "were good",  # past tense, not "we're" — apostrophe required in the pattern
            "we're good at matching colors",  # not a closing — has a trailing clause
            "we're going out tonight",  # not good/set/done — needs LLM
        ],
    )
    def test_real_followups_do_not_match_closing_signal(self, text):
        result = _try_regex_fast_path(text)
        # Must NOT fast-path as general_chat via the closing-signal pattern.
        assert result is None or result[0]["intent"] != "general_chat"

    # Integration: prove closing signals survive the REAL entry point
    # (classify_intents runs classify_chat_type before the regex fast-path).
    # These phrases short-circuit at the regex, so no OpenAI call is made —
    # the test stays offline. A regression where classify_chat_type or ordering
    # swallowed the phrase would surface here, not in the isolated-helper tests.
    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "text",
        [
            "I'm going with this",
            "cool, I'll do that",
            "that works, I'm good",
            "I feel good about this now, thanks",
            "works for me",
            # new 2.3 variants must survive the REAL entry point (classify_chat_type
            # runs first — proves the "we"-branch + "?"-tail aren't swallowed there)
            "we good now?",
            "we're good",
        ],
    )
    async def test_closing_signal_routes_via_classify_intents(self, text):
        intents = await classify_intents(text, current_flow="rating")
        assert intents, f"no intent returned for {text!r}"
        assert intents[0]["intent"] == "general_chat", (
            f"{text!r} routed to {intents[0]['intent']!r} via the real entry point, "
            f"expected general_chat (closing signal must not reach analyze_outfit)"
        )


# ----------------------------------------------------------------------------- #
# Pass 26.3 — styling-pairing phrases skip the LLM → find_complementary           #
# ----------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "text",
    [
        "What do I build around it?",
        "what goes with this?",
        "what pairs with these?",
        "how do I style this with my boots?",
        "what should I pair with the blazer?",
        "what matches the navy blazer?",
        "what works with cargos?",
        # The adverb form. A real voice run asked this, matched NOTHING here, and reached
        # find_complementary only because the LLM happened to agree — two phrasings of one
        # question taking two different routes.
        "what goes well with this?",
        "what goes best with these?",
    ],
)
def test_pass26_3_styling_pairing_routes_to_find_complementary(text):
    """DESTINATION CHANGED 2026-09-02; the guarantee did not.

    26.3 existed to keep these off shop_for_item, and parked them on fashion_question because
    find_complementary's handler then ran a 117-second CV pipeline. That handler now reads the
    photo once and delegates to `_handle_fashion_question`, so the ANSWER is produced by the
    same code either way — what moves is the intent label, and with it the knowledge-selector
    entry set (_SHOPPING_INTENTS), the FSM state (COACHING_CLOTHING), the handler budget, and
    whether the turn is a countable commerce entry point.
    """
    result = _try_regex_fast_path(text)
    assert result is not None, f"{text!r} did not match fast-path"
    assert result[0]["intent"] == "find_complementary", (
        f"{text!r} matched as {result[0]['intent']!r}, expected find_complementary (Pass 26.3)"
    )


@pytest.mark.parametrize("text", ["what goes wrong with this outfit?", "what goes on with these?"])
def test_the_adverb_widening_is_an_allowlist_not_a_wildcard(text):
    """`goes (well|best) with`, not `goes \w+ with`. "What goes wrong with this" is a complaint."""
    result = _try_regex_fast_path(text)
    got = result[0]["intent"] if result else None
    assert got != "find_complementary", f"{text!r} should not fast-path as a pairing question"


@pytest.mark.parametrize(
    "text,expected",
    [
        ("buy me a new jacket", "shop_for_item"),
        ("where can I get chelsea boots", "shop_for_item"),
        ("show me tops that match this skirt", "find_complementary"),
    ],
)
def test_pass26_3_does_not_oversteal_shop_or_find(text, expected):
    # The 26.3 regex must only grab bare "what goes/pairs/works with" styling questions —
    # explicit shop intents and find/show-me-complementary phrasing keep their intents.
    result = _try_regex_fast_path(text)
    got = result[0]["intent"] if result else None
    assert got == expected, f"{text!r} → {got!r}, expected {expected!r} (26.3 over-steal guard)"


@pytest.mark.parametrize(
    "text",
    [
        "Find me some pants",
        "Can you look for a lightweight jacket?",
        "pull up some chelsea boots",
        "show me options for boots",
        "search for a waxed jacket",
        "where can I get chelsea boots under $300",
        # P3 ("I'm looking for …") is INTENTIONALLY explicit search, not a desire leak —
        # active-search register, sibling of "look for". Do not narrow P3 (board #31).
        "I'm looking for a good overshirt",
    ],
)
def test_board31_explicit_search_routes_to_shop(text):
    # Explicit search verbs fast-path to shop_for_item and auto-fire SerpAPI (when enabled).
    result = _try_regex_fast_path(text)
    got = result[0]["intent"] if result else None
    assert got == "shop_for_item", f"{text!r} → {got!r}, expected shop_for_item (board #31)"


@pytest.mark.parametrize(
    "text",
    [
        "I kinda want some different pants",
        "I've been thinking I need better boots",
        "I need a good overshirt",
        "recommend me a crewneck",
        "suggest a jacket",
    ],
)
def test_board31_desire_language_does_not_fast_path_to_shop(text):
    # board #31 recommend-then-ask: implicit desire/interest must NOT auto-fire a product
    # search. Desire verbs (i need / i want / i'd like / recommend / suggest / get) were
    # dropped from the shop regex, so these fall through to the LLM (which routes them to
    # suggest_improvements). The fast-path must never return shop_for_item here.
    result = _try_regex_fast_path(text)
    got = result[0]["intent"] if result else None
    assert got != "shop_for_item", (
        f"{text!r} fast-pathed to shop_for_item — desire language must not auto-search (board #31)"
    )
