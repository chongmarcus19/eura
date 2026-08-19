"""Phase 0 — net-new behavior tests.

Covers:
- _handle_weather_check happy path / Tomorrow.io error / no-location ask
- _resolve_weather_location chain (params, input parse, known_facts, all-fail)
- _handle_unclear_request fashion-aware redirects (outfit / closet / schedule)
- weather_check regex fast-path coverage
- clarification_response severance (no longer reaches _handle_outfit_generation)

These tests do NOT instantiate the full MiraController — handler-mixin methods
are bound to a minimal stub with the attributes each method needs.
"""

import sys
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from controller.handlers.chat_handlers import ChatHandlersMixin


# ---------------------------------------------------------------------------
# Stub harness — gives ChatHandlersMixin the minimum attributes it expects.
# ---------------------------------------------------------------------------


class _Stub(ChatHandlersMixin):
    """Concrete subclass so we can call the mixin's methods without the full
    MiraController init chain (DB, OpenAI, FSM, etc.)."""

    def __init__(self, *, tier1=None, persona_response="response from llm"):
        self.modality = "voice"
        self._tier1_memory = tier1
        self.persona_llm = MagicMock()
        self.persona_llm.analyze_with_text_async = AsyncMock(return_value={"response": persona_response})

    async def _ensure_tier1_loaded(self):
        # Tests preset _tier1_memory; no DB load needed.
        return None

    async def _build_coaching_context(self, user_input: str = "") -> dict:
        return {"transcript": user_input, "camera_active": False, "current_state": "idle"}

    def _get_taste_context_block(self) -> str:
        return ""


# ---------------------------------------------------------------------------
# #12 — _resolve_weather_location chain
# ---------------------------------------------------------------------------


class TestResolveWeatherLocation:
    @pytest.mark.asyncio
    async def test_params_location_used_first(self):
        stub = _Stub()
        loc = await stub._resolve_weather_location({"location": "Brooklyn"}, "doesn't matter")
        assert loc == "Brooklyn"

    @pytest.mark.asyncio
    async def test_params_weather_descriptor_is_NOT_used_as_location(self):
        # Phase 0 fix #2: weather descriptor ("rainy", "cold") must not be
        # treated as a location — would feed garbage to Tomorrow.io.
        stub = _Stub(tier1={"known_facts": {"city": "NYC"}})
        loc = await stub._resolve_weather_location({"weather": "rainy"}, "is it raining")
        assert loc == "NYC"  # falls through to known_facts

    @pytest.mark.asyncio
    async def test_params_stopword_rejected(self):
        # Phase 0 fix #8: "outside" / "today" should not be treated as a location.
        stub = _Stub(tier1={"known_facts": {"city": "Brooklyn"}})
        loc = await stub._resolve_weather_location({"location": "outside"}, "is it cold outside")
        assert loc == "Brooklyn"

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "text,expected",
        [
            ("what's the weather like in brooklyn", "brooklyn"),
            ("WHAT'S THE WEATHER IN MANHATTAN", "MANHATTAN"),
            ("is it raining in new york city", "new york city"),
            ("weather at home", None),  # 'home' is a stopword, falls through
            ("for today", None),  # all stopwords
        ],
    )
    async def test_input_parse_case_insensitive(self, text, expected):
        # Phase 0 fix #1: regex must be case-insensitive (voice STT lowercase).
        stub = _Stub()  # no known_facts fallback
        loc = await stub._resolve_weather_location({}, text)
        if expected is None:
            assert loc == ""
        else:
            assert loc.lower() == expected.lower()

    @pytest.mark.asyncio
    async def test_known_facts_fallback(self):
        stub = _Stub(tier1={"known_facts": {"location": "Austin"}})
        loc = await stub._resolve_weather_location({}, "what's the weather")
        assert loc == "Austin"

    @pytest.mark.asyncio
    async def test_known_facts_keys_priority(self):
        # Order: location > city > home_city
        stub = _Stub(tier1={"known_facts": {"city": "Brooklyn", "home_city": "Boston"}})
        loc = await stub._resolve_weather_location({}, "what's the weather")
        assert loc == "Brooklyn"

    @pytest.mark.asyncio
    async def test_all_paths_fail_returns_empty(self):
        stub = _Stub(tier1={"known_facts": {}})
        loc = await stub._resolve_weather_location({}, "what's the weather")
        assert loc == ""


# ---------------------------------------------------------------------------
# #11 — _handle_weather_check
# ---------------------------------------------------------------------------


_FAKE_WEATHER_OK = {
    "temperature_f": 45,
    "feels_like_f": 41,
    "description": "Cloudy with a chance of rain",
    "outfit_context": "midweight layer + something water-resistant",
}


class TestHandleWeatherCheck:
    @pytest.mark.asyncio
    async def test_no_location_asks_user(self):
        stub = _Stub(tier1={"known_facts": {}})
        with patch("services.research.research_service.get_weather", new=AsyncMock()) as mock_get:
            result = await stub._handle_weather_check({}, "what's the weather", {})
        assert "where are you" in result["response"].lower()
        assert result["data"] is None
        mock_get.assert_not_called()  # no point calling Tomorrow.io without location

    @pytest.mark.asyncio
    async def test_happy_path_narrates_through_llm(self):
        stub = _Stub(persona_response="Wear a midweight knit. Where are you headed?")
        with patch(
            "services.research.research_service.get_weather",
            new=AsyncMock(return_value=_FAKE_WEATHER_OK),
        ):
            result = await stub._handle_weather_check(
                {"location": "Brooklyn"}, "what's the weather like in brooklyn", {}
            )
        assert "midweight knit" in result["response"]
        assert result["data"]["weather"] == _FAKE_WEATHER_OK
        assert result["data"]["location"] == "Brooklyn"

    @pytest.mark.asyncio
    async def test_tomorrow_io_error_returns_fallback(self):
        stub = _Stub()
        with patch(
            "services.research.research_service.get_weather",
            new=AsyncMock(return_value={"error": "API key missing"}),
        ):
            result = await stub._handle_weather_check({"location": "Brooklyn"}, "what's the weather", {})
        assert "weather isn't loading" in result["response"].lower()
        assert result["data"] is None

    @pytest.mark.asyncio
    async def test_llm_error_falls_back_to_canned_response(self):
        stub = _Stub()
        stub.persona_llm.analyze_with_text_async = AsyncMock(side_effect=RuntimeError("LLM down"))
        with patch(
            "services.research.research_service.get_weather",
            new=AsyncMock(return_value=_FAKE_WEATHER_OK),
        ):
            result = await stub._handle_weather_check({"location": "Brooklyn"}, "what's the weather", {})
        # Fallback path: should still produce a non-empty response, not raise.
        assert result["response"]
        assert "Brooklyn" in result["response"]


# ---------------------------------------------------------------------------
# #13 — _handle_unclear_request fashion redirects
# ---------------------------------------------------------------------------


class TestUnclearRedirects:
    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "phrase",
        [
            "create me an outfit",
            "make me a look for tonight",
            "build me an outfit for the wedding",
            "put together an outfit for me",
            "style me for tonight",
            "dress me for a date",
            "what should i wear",
            "I need an outfit for tomorrow",
            "help me put together a look",
        ],
    )
    async def test_outfit_creation_is_coached_not_declined(self, phrase):
        """CONTRACT CHANGED, deliberately. This used to assert one of two canned declines
        ("Outfit-from-scratch isn't my thing right now").

        That decline was never protecting a limit. The same phrasing classifies as
        suggest_improvements on other turns, and when it does the user gets a real outfit —
        "Wide-leg cargos, a graphic tee, and a chunky sneaker" — so which reply you got was a
        coin flip on the classifier, and the decline made a misclassification unrecoverable.

        Phase 0's severing is untouched: that severed outfit GENERATION (the dormant
        methods/generation pipeline), this branch never reached it, and coaching in prose is
        what she was already doing on the turns that classified elsewhere.

        Still asserted: the turn reaches the COACHING handler, and no canned decline survives.
        """
        stub = _Stub()
        called: dict = {}

        async def _coach(params, user_input, context):
            called["user_input"] = user_input
            return {"response": "Wide-leg cargos and a graphic tee.", "data": {"question": user_input}}

        stub._handle_fashion_question = _coach
        result = await stub._handle_unclear_request({}, phrase, {})

        assert called.get("user_input") == phrase, f"{phrase!r} did not reach the coaching handler"
        assert "Outfit-from-scratch" not in result["response"]
        assert "not building full outfits yet" not in result["response"]

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "phrase",
        [
            "show my closet",
            "what's in my wardrobe",
            "add this to my closet",
            "save this to my wardrobe",
            "remove that from my closet",
            "what are my most versatile pieces",
            "show my best basics",
            "what about my staples",
        ],
    )
    async def test_closet_redirects(self, phrase):
        stub = _Stub()
        result = await stub._handle_unclear_request({}, phrase, {})
        assert (
            "Closet upload isn't a thing" in result["response"] or "I don't keep an inventory" in result["response"]
        ), f"Expected closet redirect for {phrase!r}, got: {result['response']!r}"

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "phrase",
        [
            "schedule this for Saturday",
            "schedule my outfit",
            "save this for tomorrow",
            "what's planned for Friday",
            "put this on my calendar",
        ],
    )
    async def test_schedule_redirects(self, phrase):
        stub = _Stub()
        result = await stub._handle_unclear_request({}, phrase, {})
        assert "I don't do calendars yet" in result["response"]

    @pytest.mark.asyncio
    async def test_off_topic_still_deflects(self):
        # Mode 2 (off-topic) untouched by Phase 0.
        stub = _Stub()
        result = await stub._handle_unclear_request({}, "give me a cookie recipe", {})
        # One of the off-topic deflection strings.
        assert (
            "outside my lane" in result["response"]
            or "better with outfits" in result["response"]
            or "leave that to someone else" in result["response"]
        )

    @pytest.mark.asyncio
    async def test_genuinely_unclear_still_asks(self):
        # 2026-05-28 (Fix A): Mode 3 (genuinely unclear) now routes to the coaching
        # LLM via _handle_general_chat instead of a canned "say that again", so Eura
        # responds in context with conversation history. Still never silence — and
        # the old canned Mode-3 strings must no longer be returned.
        stub = _Stub()
        result = await stub._handle_unclear_request({}, "mumble fragment xyz", {})
        assert result["response"] and result["response"].strip()  # never silence
        assert "didn't quite catch" not in result["response"]
        assert "Say that again" not in result["response"]
        assert "Hmm, I missed that" not in result["response"]

    @pytest.mark.asyncio
    async def test_overmatch_guard_closet_door(self):
        # Phase 0 fix #6: tightened closet_re. "the closet door" still trips
        # the bare \bcloset\b alternative — accept this as Phase 0's tradeoff:
        # the redirect is a softer failure than letting the LLM hallucinate.
        # This test documents the current behavior so future tightening is intentional.
        stub = _Stub()
        result = await stub._handle_unclear_request({}, "the closet door is stuck", {})
        # Currently routes to closet redirect because of \bcloset\b alternative.
        # If we ever tighten further, this assertion changes.
        assert "Closet upload isn't a thing" in result["response"] or "I don't keep an inventory" in result["response"]

    @pytest.mark.asyncio
    async def test_overmatch_guard_add_to_my_list(self):
        # Phase 0 fix #6: "add this to my list" should NOT trigger closet redirect.
        stub = _Stub()
        result = await stub._handle_unclear_request({}, "add this to my list", {})
        # Should fall through to genuinely-unclear, not hit closet redirect.
        assert "Closet upload" not in result["response"]
        assert "I don't keep an inventory" not in result["response"]


# ---------------------------------------------------------------------------
# #14 — weather_check regex fast-path
# ---------------------------------------------------------------------------


class TestWeatherCheckRegex:
    @pytest.mark.parametrize(
        "phrase",
        [
            "what's the weather like",
            "whats the weather",
            "how's the weather today",
            "is it weather appropriate",  # matches "is it ... weather"
            "is it raining",
            "should i bring an umbrella",
            "do i need a jacket",
            "is it jacket weather",
            "will it be sweater weather",
            "should i bring layers",
            "should i pack a coat",
            "do i bring a sweater",
        ],
    )
    def test_weather_phrases_match(self, phrase):
        from controller.intent_classifier import _try_regex_fast_path

        result = _try_regex_fast_path(phrase, current_flow="idle")
        assert result is not None, f"Expected weather_check match for {phrase!r}"
        assert result[0]["intent"] == "weather_check"

    @pytest.mark.parametrize(
        "phrase",
        [
            "what should i wear",  # outfit creation, not weather
            "rate my outfit",
            "my closet",
        ],
    )
    def test_non_weather_phrases_dont_match_weather(self, phrase):
        from controller.intent_classifier import _try_regex_fast_path

        result = _try_regex_fast_path(phrase, current_flow="idle")
        # Either no match, or a different intent. Just assert it isn't weather_check.
        if result is not None:
            assert result[0]["intent"] != "weather_check"


# ---------------------------------------------------------------------------
# #1+#2 (round 2) — params null/non-dict coercion in classifier validation
# ---------------------------------------------------------------------------


class TestParamsCoercion:
    """Phase 0 round-2 fix: LLM output occasionally returns {"params": null}
    or {"params": "..."}. Handlers downstream call params.get(...) and would
    crash on non-dict input. The classifier's validation pass coerces to {}.
    """

    @pytest.mark.asyncio
    async def test_null_params_coerced_to_empty_dict(self):
        from controller import intent_classifier

        # Patch the OpenAI client to return malformed JSON with params=null.
        fake_response = [
            {"intent": "fashion_question", "params": None, "priority": 1},
        ]
        mock_client = MagicMock()
        mock_client.analyze_with_text_async = AsyncMock(return_value=fake_response)

        with patch.object(intent_classifier, "_get_intent_client", return_value=mock_client):
            # Bypass regex/chat fast-paths by giving an input that doesn't match.
            result = await intent_classifier.classify_intents(
                user_input="explain how denim is made",
                current_flow="idle",
            )

        assert len(result) == 1
        assert result[0]["intent"] == "fashion_question"
        assert isinstance(result[0]["params"], dict)
        assert result[0]["params"] == {}

    @pytest.mark.asyncio
    async def test_string_params_coerced_to_empty_dict(self):
        from controller import intent_classifier

        fake_response = [
            {"intent": "fashion_question", "params": "garbage string", "priority": 1},
        ]
        mock_client = MagicMock()
        mock_client.analyze_with_text_async = AsyncMock(return_value=fake_response)

        with patch.object(intent_classifier, "_get_intent_client", return_value=mock_client):
            result = await intent_classifier.classify_intents(
                user_input="explain how denim is made",
                current_flow="idle",
            )

        assert len(result) == 1
        assert isinstance(result[0]["params"], dict)
        assert result[0]["params"] == {}

    @pytest.mark.asyncio
    async def test_well_formed_params_preserved(self):
        from controller import intent_classifier

        fake_response = [
            {
                "intent": "celebrity_style",
                "params": {"celebrity_name": "Zendaya"},
                "priority": 1,
            },
        ]
        mock_client = MagicMock()
        mock_client.analyze_with_text_async = AsyncMock(return_value=fake_response)

        with patch.object(intent_classifier, "_get_intent_client", return_value=mock_client):
            result = await intent_classifier.classify_intents(
                user_input="dress me like Zendaya please",
                current_flow="idle",
            )

        assert result[0]["params"] == {"celebrity_name": "Zendaya"}


# ---------------------------------------------------------------------------
# #15 — clarification_response severance
# ---------------------------------------------------------------------------


class TestClarificationSeverance:
    """Verify the clarification_response branch falls through to unclear and
    does NOT call _handle_outfit_generation. Without instantiating the full
    MiraController we can at least verify the source-level invariant: the
    branch in process_user_request no longer references _handle_outfit_generation.
    """

    def test_clarification_branch_does_not_call_outfit_generation(self):
        from pathlib import Path

        controller_src = (Path(__file__).parent.parent / "controller" / "mira_controller.py").read_text()

        # Find the clarification_response block and assert it doesn't invoke
        # outfit generation. We slice ~30 lines after the branch header to
        # bound the search.
        marker = 'intents[0]["intent"] == "clarification_response"'
        idx = controller_src.find(marker)
        assert idx > 0, "clarification_response branch missing from controller"
        block = controller_src[idx : idx + 1200]
        assert "_handle_outfit_generation" not in block, (
            "clarification_response branch still calls _handle_outfit_generation — Phase 0 severance regression"
        )
        assert "_handle_unclear_request" in block, (
            "clarification_response branch must fall through to _handle_unclear_request"
        )

    def test_history_logged_under_unclear_not_clarification_response(self):
        # Phase 0 fix #3: severance must log under ["unclear"], not
        # ["clarification_response"], so analytics see the redirect correctly.
        from pathlib import Path

        controller_src = (Path(__file__).parent.parent / "controller" / "mira_controller.py").read_text()
        marker = 'intents[0]["intent"] == "clarification_response"'
        idx = controller_src.find(marker)
        block = controller_src[idx : idx + 1500]
        # Find the add_to_history call within the block.
        # The fix changed the third arg from ["clarification_response"] to ["unclear"].
        assert 'add_to_history(user_input, response["response"], ["unclear"])' in block, (
            "clarification severance must log under ['unclear']"
        )
