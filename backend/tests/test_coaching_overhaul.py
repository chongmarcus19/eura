"""
Tests for the coaching logic overhaul (Phases 1-4).

Covers:
- FSM state transitions (valid, invalid, IDLE reset)
- FSM camera_active single source of truth
- FSM escalation tracking
- MiraController FSM integration (init_fsm, set_camera, camera_active property)
- Coaching prompt construction + Voice Mode / Camera Mode variants
- eura_persona delegation shim (coaching_context opt-in vs fallback)
- Intent classifier: new intents (accessory, scent, grooming)
- Intent classifier: requires_4o flag
- Conversational entry regex pre-filter
- _build_coaching_context output shape
"""

import sys
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

sys.path.insert(0, str(Path(__file__).parent.parent))

import pytest

# ---------------------------------------------------------------------------
# FSM Session Layer
# ---------------------------------------------------------------------------

from controller.fsm_session import ESCALATION_LAYERS, EuraState, FSMSession


class TestFSMTransitions:
    def test_idle_to_coaching_clothing(self):
        fsm = FSMSession(user_id="test")
        assert fsm.transition(EuraState.COACHING_CLOTHING)
        assert fsm.state == EuraState.COACHING_CLOTHING
        assert fsm.previous_state == EuraState.IDLE

    def test_idle_to_building_outfit(self):
        fsm = FSMSession(user_id="test")
        assert fsm.transition(EuraState.BUILDING_OUTFIT)
        assert fsm.state == EuraState.BUILDING_OUTFIT

    def test_idle_to_ended(self):
        fsm = FSMSession(user_id="test")
        assert fsm.transition(EuraState.ENDED)
        assert fsm.state == EuraState.ENDED

    def test_ended_is_terminal(self):
        fsm = FSMSession(user_id="test")
        fsm.transition(EuraState.ENDED)
        assert not fsm.transition(EuraState.IDLE)
        assert fsm.state == EuraState.ENDED

    def test_idle_to_waiting_blocked(self):
        """WAITING requires coming from a coaching state, not IDLE."""
        fsm = FSMSession(user_id="test")
        assert not fsm.transition(EuraState.WAITING)
        assert fsm.state == EuraState.IDLE

    def test_coaching_clothing_to_accessories(self):
        fsm = FSMSession(user_id="test")
        fsm.transition(EuraState.COACHING_CLOTHING)
        assert fsm.transition(EuraState.COACHING_ACCESSORIES)
        assert fsm.state == EuraState.COACHING_ACCESSORIES

    def test_coaching_to_idle(self):
        fsm = FSMSession(user_id="test")
        fsm.transition(EuraState.COACHING_CLOTHING)
        assert fsm.transition(EuraState.IDLE)
        assert fsm.state == EuraState.IDLE

    def test_building_outfit_to_coaching(self):
        fsm = FSMSession(user_id="test")
        fsm.transition(EuraState.BUILDING_OUTFIT)
        assert fsm.transition(EuraState.COACHING_CLOTHING)

    def test_sleep_to_idle(self):
        fsm = FSMSession(user_id="test")
        fsm.transition(EuraState.SLEEP)
        assert fsm.transition(EuraState.IDLE)

    def test_all_states_can_reach_ended(self):
        """Every non-ENDED state should have ENDED as a valid transition."""
        for state in EuraState:
            if state == EuraState.ENDED:
                continue
            fsm = FSMSession(user_id="test")
            fsm.state = state  # Force state for testing
            assert fsm.transition(EuraState.ENDED), f"{state.value} cannot reach ENDED"


class TestFSMCameraState:
    def test_default_is_voice_mode(self):
        fsm = FSMSession(user_id="test")
        assert fsm.camera_active is False

    def test_set_camera_on(self):
        fsm = FSMSession(user_id="test")
        fsm.set_camera(True)
        assert fsm.camera_active is True

    def test_set_camera_off(self):
        fsm = FSMSession(user_id="test")
        fsm.set_camera(True)
        fsm.set_camera(False)
        assert fsm.camera_active is False


class TestFSMEscalation:
    def test_can_escalate_initially(self):
        fsm = FSMSession(user_id="test")
        for layer in ESCALATION_LAYERS:
            assert fsm.can_escalate_to(layer)

    def test_offer_blocks_further_escalation(self):
        fsm = FSMSession(user_id="test")
        fsm.offer_escalation("shoes")
        assert not fsm.can_escalate_to("shoes")
        assert fsm.can_escalate_to("grooming")  # others still available

    def test_decline_blocks_further_escalation(self):
        fsm = FSMSession(user_id="test")
        fsm.decline_escalation("scent")
        assert not fsm.can_escalate_to("scent")

    def test_offered_and_declined_are_independent(self):
        fsm = FSMSession(user_id="test")
        fsm.offer_escalation("shoes")
        fsm.decline_escalation("grooming")
        assert not fsm.can_escalate_to("shoes")
        assert not fsm.can_escalate_to("grooming")
        assert fsm.can_escalate_to("accessories")


# ---------------------------------------------------------------------------
# MiraController FSM Integration
# ---------------------------------------------------------------------------


class TestMiraControllerFSM:
    def _make_controller(self):
        with (
            patch("controller.mira_controller.ClosetDatabase"),
            patch("controller.mira_controller.OpenAIClient"),
            patch("controller.mira_controller.UserMemoryModel"),
        ):
            from controller.mira_controller import MiraController

            return MiraController(user_id="test-user-id")

    def test_camera_active_default_without_fsm(self):
        ctrl = self._make_controller()
        assert ctrl.camera_active is False

    def test_init_fsm(self):
        ctrl = self._make_controller()
        fsm = ctrl.init_fsm()
        assert fsm is not None
        assert ctrl.fsm is fsm
        assert ctrl.get_fsm_state() == "idle"

    def test_init_fsm_idempotent(self):
        ctrl = self._make_controller()
        fsm1 = ctrl.init_fsm()
        fsm2 = ctrl.init_fsm()
        assert fsm1 is fsm2

    def test_set_camera_with_fsm(self):
        ctrl = self._make_controller()
        ctrl.init_fsm()
        ctrl.set_camera(True)
        assert ctrl.camera_active is True
        ctrl.set_camera(False)
        assert ctrl.camera_active is False

    def test_set_camera_auto_inits_fsm(self):
        """set_camera() should auto-initialize FSM if not yet created."""
        ctrl = self._make_controller()
        assert ctrl.fsm is None
        ctrl.set_camera(True)
        assert ctrl.fsm is not None  # FSM auto-initialized
        assert ctrl.camera_active is True  # Camera state persisted

    def test_camera_active_is_property_not_field(self):
        ctrl = self._make_controller()
        # camera_active should be a property, not settable directly
        with pytest.raises(AttributeError):
            ctrl.camera_active = True


# ---------------------------------------------------------------------------
# Coaching Prompt
# ---------------------------------------------------------------------------


class TestCoachingPrompt:
    def _make_context(self, **overrides):
        ctx = {
            "camera_active": False,
            "occasion": None,
            "weather": "mild",
            "current_season": "spring",
            "user_color_season": None,
            "cv_output": [],
            "closet_matched": [],
            "cold_identified": False,
            "aesthetic_fingerprint": {},
            "color_palette": {},
            "gender_preference": None,
            "items_mentioned_this_session": [],
            "decisions_made": [],
            "open_questions": [],
            "wardrobe_knowledge": [],
            "last_session_summary": None,
            "taste_ledger": {},
            "escalation_offered": [],
            "escalation_declined": [],
            "current_state": "idle",
            "context_gaps": "None",
            "transcript": "test input",
        }
        ctx.update(overrides)
        return ctx

    def test_voice_mode_in_prompt(self):
        from prompts.eura_coaching_system import build_coaching_prompt

        prompt = build_coaching_prompt(self._make_context(camera_active=False))
        assert "Voice Mode" in prompt

    def test_camera_mode_in_prompt(self):
        from prompts.eura_coaching_system import build_coaching_prompt

        prompt = build_coaching_prompt(self._make_context(camera_active=True))
        assert "Camera on" in prompt

    def test_bad_day_reframe_stands_with_user_not_perception_dispute(self):
        # The bad-day reframe must reattribute/bypass and STAND WITH the user — never
        # dispute their perception. "the mirror's lying" was the banned dismissive
        # move (same as "that's a feeling not a fact"); guard against it creeping back
        # in as positive guidance, and lock in that the reattribute/bypass move is
        # what's taught instead.
        from prompts.eura_coaching_system import build_coaching_prompt

        prompt = build_coaching_prompt(self._make_context(transcript="nothing looks good on me today")).lower()
        # perception-dispute phrasing must NOT appear as positive guidance
        assert "mirror's lying" not in prompt
        assert "lying to you" not in prompt
        # the replacement move IS taught
        assert "stand with them" in prompt
        assert "reattribute" in prompt

    def test_wardrobe_injected(self):
        from prompts.eura_coaching_system import build_coaching_prompt

        prompt = build_coaching_prompt(self._make_context(wardrobe_knowledge=["navy blazer", "white sneakers"]))
        assert "navy blazer" in prompt
        assert "white sneakers" in prompt

    def test_wardrobe_cap_uncategorized_at_10(self):
        # Phase A §1.2: the formatter buckets by source. Bare strings (legacy
        # shape, tolerated by the formatter) land in "Uncategorized", capped
        # at 10. The new source-tagged shape caps closet at 20, conversational
        # at 10 — covered in test_wardrobe_formatter.py.
        from prompts.eura_coaching_system import build_coaching_prompt

        items = [f"item_{i}" for i in range(50)]
        prompt = build_coaching_prompt(self._make_context(wardrobe_knowledge=items))
        assert "item_9" in prompt
        assert "item_10" not in prompt
        assert "and 40 more" in prompt

    def test_transcript_injected(self):
        from prompts.eura_coaching_system import build_coaching_prompt

        prompt = build_coaching_prompt(self._make_context(transcript="what should I wear?"))
        assert "what should I wear?" in prompt

    def test_escalation_context(self):
        from prompts.eura_coaching_system import build_coaching_prompt

        prompt = build_coaching_prompt(
            self._make_context(escalation_offered=["clothing"], escalation_declined=["shoes"])
        )
        assert "clothing" in prompt
        assert "shoes" in prompt

    def test_empty_context_no_crash(self):
        from prompts.eura_coaching_system import build_coaching_prompt

        prompt = build_coaching_prompt({})
        assert "Eura" in prompt


# ---------------------------------------------------------------------------
# eura_persona Delegation Shim
# ---------------------------------------------------------------------------


class TestPersonaDelegation:
    def test_coaching_context_delegates(self):
        from controller.eura_persona import get_system_prompt

        ctx = TestCoachingPrompt()._make_context()
        prompt = get_system_prompt("general_chat", coaching_context=ctx)
        assert "Voice Mode" in prompt  # from coaching prompt, not old blocks

    def test_no_coaching_context_uses_old_prompt(self):
        from controller.eura_persona import get_system_prompt

        prompt = get_system_prompt("general_chat")
        assert "Voice Mode" not in prompt  # old-style prompt
        assert "Eura" in prompt  # still has identity

    def test_intent_classifier_never_delegates(self):
        from controller.eura_persona import get_system_prompt

        ctx = TestCoachingPrompt()._make_context()
        prompt = get_system_prompt("intent_classifier", coaching_context=ctx)
        assert "Voice Mode" not in prompt  # should NOT delegate

    def test_combiner_never_delegates(self):
        from controller.eura_persona import get_system_prompt

        ctx = TestCoachingPrompt()._make_context()
        prompt = get_system_prompt("combiner", coaching_context=ctx)
        assert "Voice Mode" not in prompt  # should NOT delegate

    def test_backoff_rule_appended_to_coaching_prompt(self):
        """2026-05-27: Fix 5 — BACKOFF RULE must land in every coaching-delegated
        prompt, after the SESSION CONTEXT marker so the cache prefix stays stable.
        """
        from controller.eura_persona import get_system_prompt

        ctx = TestCoachingPrompt()._make_context()
        prompt = get_system_prompt("general_chat", coaching_context=ctx)
        assert "BACKOFF RULE:" in prompt, "BACKOFF RULE block missing from coaching prompt"
        # Must come AFTER the cache split marker to keep the prefix stable.
        marker_idx = prompt.find("SESSION CONTEXT")
        backoff_idx = prompt.find("BACKOFF RULE:")
        assert marker_idx != -1 and backoff_idx > marker_idx, (
            "BACKOFF RULE must be appended in the per-turn block (after the "
            "SESSION CONTEXT cache marker), not in the cached prefix."
        )

    def test_backoff_rule_not_in_non_coaching_handlers(self):
        """BACKOFF RULE is a coaching-prompt feature; intent_classifier and
        combiner take the old modular path and should not include it.
        """
        from controller.eura_persona import get_system_prompt

        ctx = TestCoachingPrompt()._make_context()
        for handler in ("intent_classifier", "combiner"):
            prompt = get_system_prompt(handler, coaching_context=ctx)
            assert "BACKOFF RULE:" not in prompt, (
                f"{handler} should not delegate to coaching prompt; BACKOFF RULE leaked in"
            )

    def test_recent_conversation_appended_when_provided(self):
        """Confirms the existing Fix 1 RECENT CONVERSATION injection still
        fires — sits in the same get_system_prompt branch as the new BACKOFF
        RULE; a refactor that broke one would likely break the other.
        """
        from controller.eura_persona import get_system_prompt

        ctx = TestCoachingPrompt()._make_context()
        ctx["recent_conversation"] = "user: hi\nEura: hey there"
        prompt = get_system_prompt("general_chat", coaching_context=ctx)
        assert "RECENT CONVERSATION" in prompt
        assert "user: hi" in prompt

    def test_text_mode_density_block_appended_in_text_mode(self):
        """2026-05-27: Fix 3 — TEXT MODE DENSITY must fire when modality='text'
        (the default API path). Lands in the per-turn block after SESSION
        CONTEXT marker so the cache prefix stays stable.
        """
        from controller.eura_persona import get_system_prompt

        ctx = TestCoachingPrompt()._make_context()
        prompt = get_system_prompt("general_chat", modality="text", coaching_context=ctx)
        assert "TEXT MODE DENSITY:" in prompt
        marker_idx = prompt.find("SESSION CONTEXT")
        density_idx = prompt.find("TEXT MODE DENSITY:")
        assert marker_idx != -1 and density_idx > marker_idx, (
            "TEXT MODE DENSITY must be appended in the per-turn block, not in the cached prefix."
        )

    def test_text_mode_density_block_skipped_in_voice_mode(self):
        """Voice mode already has brevity discipline inside build_coaching_prompt;
        the TEXT MODE DENSITY block is text-only and should not duplicate.
        """
        from controller.eura_persona import get_system_prompt

        ctx = TestCoachingPrompt()._make_context()
        prompt = get_system_prompt("general_chat", modality="voice", coaching_context=ctx)
        assert "TEXT MODE DENSITY:" not in prompt

    def test_text_mode_density_uses_2_sentence_cap(self):
        """2026-05-27: Fix 22 — tightened from "3 sentences max" + few-shot
        Bad/Good pair (Fix 16) to "2 sentences max. Lead with the answer,
        follow with one detail. That's it." after three rounds of prompt-only
        rules failed to bind. Pairs with Fix 21 token cap (150) so the cap
        is both prompt-side AND structural."""
        from controller.eura_persona import get_system_prompt

        ctx = TestCoachingPrompt()._make_context()
        prompt = get_system_prompt("general_chat", modality="text", coaching_context=ctx)
        assert "2 sentences max" in prompt
        assert "Lead with the answer" in prompt
        assert "follow with one detail" in prompt
        # The verbose Fix 16 few-shot pair is gone — Fix 22 explicitly replaced
        # (not appended) so competing rules don't split Haiku's bet.
        assert "Bad (too long)" not in prompt
        assert "990v6" not in prompt

    def test_text_mode_density_block_replaces_does_not_append(self):
        """Only ONE 'TEXT MODE DENSITY' header in the prompt. Fix 16's
        explicit comment says 'Replace, don't append' — competing density
        instructions would split Haiku's bet."""
        from controller.eura_persona import get_system_prompt

        ctx = TestCoachingPrompt()._make_context()
        prompt = get_system_prompt("general_chat", modality="text", coaching_context=ctx)
        assert prompt.count("TEXT MODE DENSITY:") == 1, (
            f"expected exactly 1 TEXT MODE DENSITY header, got {prompt.count('TEXT MODE DENSITY:')}"
        )

    def test_banned_fillers_block_appended_in_coaching_prompts(self):
        """2026-05-27: Fix 13 — 'Okay so' / 'So basically' ban is buried in a
        30-line 'Never do this' list inside eura_coaching_system.py. Restated
        at the END of the assembled prompt (more heavily weighted by Haiku)
        with negative-then-positive framing.
        """
        from controller.eura_persona import get_system_prompt

        ctx = TestCoachingPrompt()._make_context()
        prompt = get_system_prompt("general_chat", modality="text", coaching_context=ctx)
        assert "BANNED FILLERS:" in prompt
        assert '"Okay so"' in prompt
        # Negative-then-positive framing — present in the final block so a
        # later refactor that drops the "Do say" half regresses Haiku's hit rate.
        assert "Don't say" in prompt and "Do say" in prompt

    def test_banned_fillers_at_end_of_prompt(self):
        """BANNED FILLERS must come AFTER TEXT MODE DENSITY (last block in the
        per-turn section) so Haiku's recency bias weights it most heavily —
        that was the explicit reason for re-stating a rule already present in
        the cached prefix."""
        from controller.eura_persona import get_system_prompt

        ctx = TestCoachingPrompt()._make_context()
        prompt = get_system_prompt("general_chat", modality="text", coaching_context=ctx)
        density_idx = prompt.find("TEXT MODE DENSITY:")
        banned_idx = prompt.find("BANNED FILLERS:")
        assert density_idx != -1 and banned_idx > density_idx, (
            "BANNED FILLERS must be after TEXT MODE DENSITY — the rationale was to leverage Haiku's recency bias"
        )

    def test_banned_fillers_present_in_voice_mode_too(self):
        """Fillers ('Okay so', 'So basically') sound just as bad in TTS as in
        text — verifies the BANNED FILLERS block is unconditional, not gated on
        modality. A future refactor that nests it inside the text-only branch
        would silently regress voice."""
        from controller.eura_persona import get_system_prompt

        ctx = TestCoachingPrompt()._make_context()
        prompt = get_system_prompt("general_chat", modality="voice", coaching_context=ctx)
        assert "BANNED FILLERS:" in prompt, "voice mode lost the filler ban"

    def test_banned_fillers_skipped_for_non_coaching_handlers(self):
        """intent_classifier and combiner take the legacy modular prompt path —
        BANNED FILLERS is a coaching-prompt feature; leaking it into the
        classifier's minimal prompt would confuse intent extraction."""
        from controller.eura_persona import get_system_prompt

        ctx = TestCoachingPrompt()._make_context()
        for handler in ("intent_classifier", "combiner"):
            prompt = get_system_prompt(handler, coaching_context=ctx)
            assert "BANNED FILLERS:" not in prompt, (
                f"{handler} should not delegate to coaching prompt; BANNED FILLERS leaked in"
            )


# ---------------------------------------------------------------------------
# Intent Classifier: New Intents + requires_4o
# ---------------------------------------------------------------------------


class TestNewIntents:
    def test_accessory_question_regex(self):
        from controller.intent_classifier import _try_regex_fast_path

        result = _try_regex_fast_path("what watch should I wear with this?")
        assert result is not None
        assert result[0]["intent"] == "accessory_question"

    def test_scent_question_regex(self):
        from controller.intent_classifier import _try_regex_fast_path

        result = _try_regex_fast_path("what cologne for a date?")
        assert result is not None
        assert result[0]["intent"] == "scent_question"

    def test_scent_bare_word_at_start(self):
        from controller.intent_classifier import _try_regex_fast_path

        result = _try_regex_fast_path("cologne suggestions?")
        assert result is not None
        assert result[0]["intent"] == "scent_question"

    def test_scent_midsentence_no_match(self):
        """'I read about cologne' should NOT match — no ^ anchor."""
        from controller.intent_classifier import _try_regex_fast_path

        result = _try_regex_fast_path("I read about cologne in a magazine")
        assert result is None  # Falls through to LLM

    def test_grooming_question_regex(self):
        from controller.intent_classifier import _try_regex_fast_path

        result = _try_regex_fast_path("should I do something with my hair?")
        assert result is not None
        assert result[0]["intent"] == "grooming_question"

    def test_grooming_tuck_regex(self):
        from controller.intent_classifier import _try_regex_fast_path

        result = _try_regex_fast_path("tuck or untuck?")
        assert result is not None
        assert result[0]["intent"] == "grooming_question"


class TestRequires4o:
    @pytest.mark.skip(reason="Phase 0 — generate_outfit regex severed; requires_4o still True for kept intents")
    def test_general_chat_does_not_require_4o(self):
        from controller.intent_classifier import _try_regex_fast_path

        # generate_outfit was used as a stand-in for "regex match that requires_4o".
        # Use a kept intent (analyze_outfit) once the test is rewritten.
        result = _try_regex_fast_path("build me an outfit")
        assert result is not None
        assert result[0]["requires_4o"] is True

    def test_rate_outfit_requires_4o(self):
        from controller.intent_classifier import _try_regex_fast_path

        result = _try_regex_fast_path("rate my outfit")
        assert result is not None
        assert result[0]["requires_4o"] is True

    @pytest.mark.skip(reason="Phase 0 — show_closet routing severed (closet management retired)")
    def test_show_closet_requires_4o(self):
        """show_closet is not in MINI_ONLY_INTENTS, so requires_4o should be True."""
        from controller.intent_classifier import _try_regex_fast_path

        result = _try_regex_fast_path("show my closet")
        assert result is not None
        assert result[0]["requires_4o"] is True


# ---------------------------------------------------------------------------
# Conversational Entry Regex Pre-filter
# ---------------------------------------------------------------------------


class TestConversationalEntryRegex:
    def test_ownership_match(self):
        from services.memory.conversational_entry_service import _OWNERSHIP_PATTERN

        assert _OWNERSHIP_PATTERN.search("I have a navy blazer")
        assert _OWNERSHIP_PATTERN.search("my white sneakers")
        assert _OWNERSHIP_PATTERN.search("I bought new jeans")
        assert _OWNERSHIP_PATTERN.search("those boots are old")
        assert _OWNERSHIP_PATTERN.search("I wear that jacket all the time")

    def test_no_match_on_bare_chat(self):
        from services.memory.conversational_entry_service import _OWNERSHIP_PATTERN

        assert not _OWNERSHIP_PATTERN.search("yeah")
        assert not _OWNERSHIP_PATTERN.search("okay")
        assert not _OWNERSHIP_PATTERN.search("what about that?")
        assert not _OWNERSHIP_PATTERN.search("I'm excited for tonight")
        assert not _OWNERSHIP_PATTERN.search("make it more casual")

    def test_no_match_on_question_only(self):
        from services.memory.conversational_entry_service import _OWNERSHIP_PATTERN

        assert not _OWNERSHIP_PATTERN.search("what should I wear?")

    def test_voice_phrasing_match(self):
        # L1 fix: natural voice ownership phrasing the old pattern dropped.
        from services.memory.conversational_entry_service import _OWNERSHIP_PATTERN

        # The failing harness transcript: acquisition verb "picked up" + compound
        # noun "overcoat" (old pattern wanted an ownership token + bare \bcoat\b).
        assert _OWNERSHIP_PATTERN.search(
            "i picked up a navy wool overcoat last week and i'm honestly obsessed with it, wearing it constantly"
        )
        assert _OWNERSHIP_PATTERN.search("i just copped a leather jacket")
        assert _OWNERSHIP_PATTERN.search("been living in my flannel lately")
        # Compound-noun suffix matching + neck compounds.
        assert _OWNERSHIP_PATTERN.search("i grabbed a sweatshirt")
        assert _OWNERSHIP_PATTERN.search("my turtleneck")

    def test_no_match_on_buy_intent_or_dislike(self):
        # Over-capture guard: a wear/ownership signal is still required, so
        # buy-intent and dislikes stay OUT of the wardrobe-extraction path.
        from services.memory.conversational_entry_service import _OWNERSHIP_PATTERN

        assert not _OWNERSHIP_PATTERN.search("what goes with olive green")
        # Intent to buy, not ownership — must not pre-filter-pass.
        assert not _OWNERSHIP_PATTERN.search("should i buy a peacoat")
        # A dislike belongs to the L2b taste path, not wardrobe extraction.
        assert not _OWNERSHIP_PATTERN.search("i hate skinny jeans")


# ---------------------------------------------------------------------------
# _build_coaching_context Output Shape
# ---------------------------------------------------------------------------


class TestBuildCoachingContext:
    @pytest.mark.asyncio
    async def test_output_has_all_required_keys(self):
        with (
            patch("controller.mira_controller.ClosetDatabase"),
            patch("controller.mira_controller.OpenAIClient"),
            patch("controller.mira_controller.UserMemoryModel"),
        ):
            from controller.mira_controller import MiraController

            ctrl = MiraController(user_id="test-user-id")
            ctrl.init_fsm()
            # Mock the profile cache to avoid DB calls
            ctrl._user_profile_cache = {}
            ctrl._tier1_memory = {}

            ctx = await ctrl._build_coaching_context("hello")

        required_keys = [
            "camera_active",
            "occasion",
            "weather",
            "current_season",
            "cv_output",
            "closet_matched",
            "cold_identified",
            "aesthetic_fingerprint",
            "color_palette",
            "gender_preference",
            "items_mentioned_this_session",
            "decisions_made",
            "open_questions",
            "wardrobe_knowledge",
            "last_session_summary",
            "taste_ledger",
            "taste_identity",
            "consultation_active",
            "is_first_session",
            "session_count",
            "escalation_offered",
            "escalation_declined",
            "current_state",
            "transcript",
        ]
        for key in required_keys:
            assert key in ctx, f"Missing key: {key}"

    @pytest.mark.asyncio
    async def test_is_first_session_defaults_to_returning(self):
        """This builder is reached by test doubles that never ran a turn, and on a
        real turn process_user_request resolves the memo before anything reads it.
        Absent evidence she treats the user as returning — over-claiming would put a
        returning user back through the guided first-session flow."""
        with (
            patch("controller.mira_controller.ClosetDatabase"),
            patch("controller.mira_controller.OpenAIClient"),
            patch("controller.mira_controller.UserMemoryModel"),
        ):
            from controller.mira_controller import MiraController

            ctrl = MiraController(user_id="test-user-id")
            ctrl.init_fsm()
            ctrl._user_profile_cache = {}
            ctrl._tier1_memory = {}

            ctx = await ctrl._build_coaching_context("hello")
            assert ctx["is_first_session"] is False
            assert ctx["session_count"] is None

            ctrl._first_session = True
            ctrl._distilled_session_count = 0
            ctx = await ctrl._build_coaching_context("hello")
            assert ctx["is_first_session"] is True
            assert ctx["session_count"] == 0

    @pytest.mark.asyncio
    async def test_transcript_passed_through(self):
        with (
            patch("controller.mira_controller.ClosetDatabase"),
            patch("controller.mira_controller.OpenAIClient"),
            patch("controller.mira_controller.UserMemoryModel"),
        ):
            from controller.mira_controller import MiraController

            ctrl = MiraController(user_id="test-user-id")
            ctrl.init_fsm()
            ctrl._user_profile_cache = {}
            ctrl._tier1_memory = {}

            ctx = await ctrl._build_coaching_context("what should I wear?")

        assert ctx["transcript"] == "what should I wear?"

    @pytest.mark.asyncio
    async def test_camera_active_reflects_fsm(self):
        with (
            patch("controller.mira_controller.ClosetDatabase"),
            patch("controller.mira_controller.OpenAIClient"),
            patch("controller.mira_controller.UserMemoryModel"),
        ):
            from controller.mira_controller import MiraController

            ctrl = MiraController(user_id="test-user-id")
            ctrl.init_fsm()
            ctrl._user_profile_cache = {}
            ctrl._tier1_memory = {}

            ctx1 = await ctrl._build_coaching_context("test")
            assert ctx1["camera_active"] is False

            ctrl.set_camera(True)
            ctx2 = await ctrl._build_coaching_context("test")
            assert ctx2["camera_active"] is True

    @pytest.mark.asyncio
    async def test_cv_context_flows_through(self):
        """cv_context set on process_user_request should appear in coaching context."""
        with (
            patch("controller.mira_controller.ClosetDatabase"),
            patch("controller.mira_controller.OpenAIClient"),
            patch("controller.mira_controller.UserMemoryModel"),
        ):
            from controller.mira_controller import MiraController

            ctrl = MiraController(user_id="test-user-id")
            ctrl.init_fsm()
            ctrl._user_profile_cache = {}
            ctrl._tier1_memory = {}

            # Simulate what process_user_request does
            cv_data = {"items": [{"category": "top", "color": "blue"}], "source": "closet"}
            ctrl._current_cv_context = cv_data

            ctx = await ctrl._build_coaching_context("how does this look?")
            assert ctx["cv_output"] == [{"category": "top", "color": "blue"}]

    @pytest.mark.asyncio
    async def test_cv_context_absent_defaults_empty(self):
        with (
            patch("controller.mira_controller.ClosetDatabase"),
            patch("controller.mira_controller.OpenAIClient"),
            patch("controller.mira_controller.UserMemoryModel"),
        ):
            from controller.mira_controller import MiraController

            ctrl = MiraController(user_id="test-user-id")
            ctrl.init_fsm()
            ctrl._user_profile_cache = {}
            ctrl._tier1_memory = {}

            ctx = await ctrl._build_coaching_context("hello")
            assert ctx["cv_output"] == []
            assert ctx["cold_identified"] is False


# ---------------------------------------------------------------------------
# items_worn Type Coercion in Prompt
# ---------------------------------------------------------------------------


class TestItemsWornCoercion:
    def _make_context(self, items_worn_value):
        return {
            "camera_active": False,
            "last_session_summary": {
                "occasion": "work",
                "outcome": "satisfied",
                "items_worn": items_worn_value,
            },
            "wardrobe_knowledge": [],
            "aesthetic_fingerprint": {},
            "transcript": "test",
        }

    def test_list_of_strings(self):
        from prompts.eura_coaching_system import build_coaching_prompt

        prompt = build_coaching_prompt(self._make_context(["navy blazer", "chinos"]))
        assert "navy blazer" in prompt

    def test_none_items_worn(self):
        from prompts.eura_coaching_system import build_coaching_prompt

        prompt = build_coaching_prompt(self._make_context(None))
        assert "none recorded" in prompt

    def test_string_items_worn(self):
        from prompts.eura_coaching_system import build_coaching_prompt

        prompt = build_coaching_prompt(self._make_context("navy blazer"))
        assert "navy blazer" in prompt

    def test_empty_list(self):
        from prompts.eura_coaching_system import build_coaching_prompt

        prompt = build_coaching_prompt(self._make_context([]))
        assert "none recorded" in prompt


# ---------------------------------------------------------------------------
# FSM Mutator Wiring
# ---------------------------------------------------------------------------


class TestFSMMutatorWiring:
    def _make_controller(self):
        with (
            patch("controller.mira_controller.ClosetDatabase"),
            patch("controller.mira_controller.OpenAIClient"),
            patch("controller.mira_controller.UserMemoryModel"),
        ):
            from controller.mira_controller import MiraController

            ctrl = MiraController(user_id="test-user-id")
            ctrl.init_fsm()
            return ctrl

    def test_update_fsm_from_generation_result(self):
        ctrl = self._make_controller()
        result = {
            "response": "Here's an outfit for date night",
            "data": {
                "occasion": "date",
                "items": [
                    {"category": "top", "display_name": "navy blazer"},
                    {"category": "pants", "display_name": "dark jeans"},
                ],
            },
        }
        ctrl._update_fsm_from_handler_result("generate_outfit", result)
        assert ctrl.fsm.occasion == "date"
        assert "navy blazer" in ctrl.fsm.in_session_state["items_mentioned"]
        assert "dark jeans" in ctrl.fsm.in_session_state["items_mentioned"]

    def test_update_fsm_from_decision(self):
        ctrl = self._make_controller()
        result = {"response": "Saved to closet!", "data": {"success": True}}
        ctrl._update_fsm_from_handler_result("add_to_closet", result)
        assert len(ctrl.fsm.in_session_state["decisions_made"]) == 1

    def test_update_fsm_no_crash_on_empty_result(self):
        ctrl = self._make_controller()
        ctrl._update_fsm_from_handler_result("general_chat", {"response": "Hey!", "data": None})
        # Should not crash, no state changes

    def test_update_fsm_reads_display_name_from_semantics(self):
        """Generation handlers put display_name under item["semantics"], not top-level."""
        ctrl = self._make_controller()
        result = {
            "response": "Here's your outfit",
            "data": {
                "items": [
                    {"category": "top", "semantics": {"display_name": "navy oxford shirt"}},
                    {"category": "pants", "semantics": {"display_name": "slim chinos"}},
                ],
            },
        }
        ctrl._update_fsm_from_handler_result("generate_outfit", result)
        mentioned = ctrl.fsm.in_session_state["items_mentioned"]
        assert "navy oxford shirt" in mentioned
        assert "slim chinos" in mentioned
        # Must NOT store bare category labels
        assert "top" not in mentioned
        assert "pants" not in mentioned

    def test_update_fsm_reads_occasion_from_params(self):
        """Occasion comes from classifier params, not handler data."""
        ctrl = self._make_controller()
        result = {"response": "ok", "data": {"items": []}}
        ctrl._update_fsm_from_handler_result("generate_outfit", result, params={"occasion": "date"})
        assert ctrl.fsm.occasion == "date"

    def test_update_fsm_handles_multi_outfit_data(self):
        """Multi-outfit responses put items inside data['outfits'][i]['items']."""
        ctrl = self._make_controller()
        result = {
            "response": "Here are 2 options",
            "data": {
                "outfits": [
                    {"items": [{"category": "top", "semantics": {"display_name": "white tee"}}]},
                    {"items": [{"category": "top", "semantics": {"display_name": "black hoodie"}}]},
                ]
            },
        }
        ctrl._update_fsm_from_handler_result("generate_outfit", result)
        mentioned = ctrl.fsm.in_session_state["items_mentioned"]
        assert "white tee" in mentioned
        assert "black hoodie" in mentioned

    def test_update_fsm_falls_back_to_color_category(self):
        """When no display_name, fall back to 'color category' not bare category."""
        ctrl = self._make_controller()
        result = {
            "response": "ok",
            "data": {
                "items": [
                    {"category": "blazer", "semantics": {"color": "navy"}},
                ],
            },
        }
        ctrl._update_fsm_from_handler_result("generate_outfit", result)
        assert "navy blazer" in ctrl.fsm.in_session_state["items_mentioned"]


class TestOnSessionEnd:
    """Transport-layer integration: on_session_end() fires distillation + ENDED transition."""

    def _make_controller(self):
        with (
            patch("controller.mira_controller.ClosetDatabase"),
            patch("controller.mira_controller.OpenAIClient"),
            patch("controller.mira_controller.UserMemoryModel"),
        ):
            from controller.mira_controller import MiraController

            return MiraController(user_id="test-user-id")

    def test_on_session_end_transitions_to_ended(self):
        from controller.fsm_session import EuraState

        ctrl = self._make_controller()
        ctrl.init_fsm()
        ctrl.fsm.transition(EuraState.COACHING_CLOTHING)
        with patch("asyncio.create_task"):  # swallow the fire-and-forget
            ctrl.on_session_end()
        assert ctrl.fsm.state == EuraState.ENDED

    def test_on_session_end_no_fsm_noop(self):
        ctrl = self._make_controller()
        # FSM never initialized — should not crash
        ctrl.on_session_end()

    def test_on_session_end_idempotent(self):
        from controller.fsm_session import EuraState

        ctrl = self._make_controller()
        ctrl.init_fsm()
        ctrl.fsm.transition(EuraState.ENDED)
        # Calling again while already ENDED should not trigger distillation again
        with patch("asyncio.create_task") as mock_task:
            ctrl.on_session_end()
            assert mock_task.call_count == 0

    def test_on_session_end_is_public(self):
        """Transport layer calls this method — must be public API."""
        from controller.mira_controller import MiraController

        assert not MiraController.on_session_end.__name__.startswith("_")
