"""Unit tests for the post-processing response rewriter.

Phase A cycle 5 added this safety net after prompt-only iteration failed to
stop the coaching LLM from saying "your navy blazer" about conversational-
only items. These tests lock in the rewrite rules so a future prompt
adjustment or LLM swap can't silently reintroduce the leak.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import controller.response_rewriter as _rw  # noqa: E402
from controller.response_rewriter import (
    defuse_premature_closure,
    detect_capability_leaks,
    detect_density_overage,
    reduce_em_dash_density,
    rewrite_assertive_conversational,
    scrub_phrase_tics,
)


def _wardrobe(items: list[tuple[str, str]]) -> list[dict]:
    """(text, source) pairs → Tier 1 shape."""
    return [{"text": t, "source": s} for t, s in items]


class TestEmptyInputs:
    def test_none_response_passthrough(self):
        assert rewrite_assertive_conversational(None, _wardrobe([])) is None

    def test_empty_response_passthrough(self):
        assert rewrite_assertive_conversational("", _wardrobe([])) == ""

    def test_empty_wardrobe_passthrough(self):
        text = "Throw on your navy blazer and white sneakers."
        assert rewrite_assertive_conversational(text, []) == text

    def test_none_wardrobe_passthrough(self):
        text = "Throw on your navy blazer."
        assert rewrite_assertive_conversational(text, None) == text


class TestConversationalOnlyRewrite:
    def test_your_rewrites_to_that_you_mentioned(self):
        text = "Pair your navy blazer with dark chinos."
        out = rewrite_assertive_conversational(text, _wardrobe([("navy blazer", "conversational")]))
        assert out == "Pair that navy blazer you mentioned with dark chinos."

    def test_those_keeps_those_adds_you_mentioned(self):
        text = "Try those brown oxford shoes."
        out = rewrite_assertive_conversational(text, _wardrobe([("brown oxford shoes", "conversational")]))
        assert out == "Try those brown oxford shoes you mentioned."

    def test_multi_word_item_matches_whole_phrase(self):
        text = "Those wide-leg cargos would work."
        out = rewrite_assertive_conversational(text, _wardrobe([("wide-leg cargos", "conversational")]))
        assert out == "Those wide-leg cargos you mentioned would work."

    def test_multiple_items_in_one_response_all_rewritten(self):
        text = "Your navy blazer with those brown oxford shoes and your white dress shirt."
        out = rewrite_assertive_conversational(
            text,
            _wardrobe(
                [
                    ("navy blazer", "conversational"),
                    ("brown oxford shoes", "conversational"),
                    ("white dress shirt", "conversational"),
                ]
            ),
        )
        # Sentence-start "that" gets title-cased; subsequent ones stay lower.
        lower = out.lower()
        assert "that navy blazer you mentioned" in lower
        assert "those brown oxford shoes you mentioned" in lower
        assert "that white dress shirt you mentioned" in lower

    def test_case_insensitive_match_preserves_leading_caps_for_sentence_start(self):
        text = "Your navy blazer is the move."
        out = rewrite_assertive_conversational(text, _wardrobe([("navy blazer", "conversational")]))
        assert out.startswith("That navy blazer")


class TestClosetItemsLeftAlone:
    def test_your_closet_item_not_rewritten(self):
        text = "Throw on your navy blazer."
        out = rewrite_assertive_conversational(text, _wardrobe([("navy blazer", "closet")]))
        assert out == text  # closet = assertive phrasing is correct

    def test_mixed_sources_only_conversational_rewritten(self):
        text = "Pair your navy blazer with your white sneakers."
        out = rewrite_assertive_conversational(
            text,
            _wardrobe(
                [
                    ("navy blazer", "closet"),  # confirmed — keep assertive
                    ("white sneakers", "conversational"),  # hedge this one
                ]
            ),
        )
        assert "your navy blazer" in out  # unchanged
        # "those", not "that" — a plural item takes a plural determiner. This assertion read
        # "that white sneakers" until 2026-08-14, which is not English; the rewriter now agrees
        # in number (see _is_plural). Grammar fix, not a contract change: the hedge, the source
        # split and the untouched confirmed item are all still asserted exactly as before.
        assert "those white sneakers you mentioned" in out

    def test_item_in_both_sources_treated_as_closet(self):
        # If the item appears in both closet AND conversational (e.g., user
        # photographed AND mentioned it in voice), closet wins — assertive
        # is correct because we have visual confirmation.
        text = "Your navy blazer works here."
        out = rewrite_assertive_conversational(
            text,
            _wardrobe(
                [
                    ("navy blazer", "closet"),
                    ("navy blazer", "conversational"),
                ]
            ),
        )
        assert out == text  # unchanged


class TestInternalClosetSourceTags:
    """The internal closet emits seen/bought/heard (session_memory._shape_wardrobe), not the
    legacy closet/conversational. heard = hedge; seen/bought = confirmed (assertive OK)."""

    def test_heard_item_is_hedged(self):
        text = "Pair your navy blazer with chinos."
        out = rewrite_assertive_conversational(text, _wardrobe([("navy blazer", "heard")]))
        assert out == "Pair that navy blazer you mentioned with chinos."

    def test_seen_item_left_assertive(self):
        text = "Throw on your navy blazer."
        out = rewrite_assertive_conversational(text, _wardrobe([("navy blazer", "seen")]))
        assert out == text  # camera-confirmed — assertive is correct

    def test_bought_item_left_assertive(self):
        text = "Throw on your Taylor Stitch blazer."
        out = rewrite_assertive_conversational(text, _wardrobe([("taylor stitch blazer", "bought")]))
        assert out == text  # purchase-confirmed — assertive is correct

    def test_seen_confirmation_beats_heard_hedge(self):
        # Same item both seen (camera) and heard (mention) → confirmed wins, stays assertive.
        text = "Your navy blazer works here."
        out = rewrite_assertive_conversational(text, _wardrobe([("navy blazer", "seen"), ("navy blazer", "heard")]))
        assert out == text

    def test_mixed_seen_and_heard(self):
        text = "Pair your navy blazer with your white sneakers."
        out = rewrite_assertive_conversational(text, _wardrobe([("navy blazer", "seen"), ("white sneakers", "heard")]))
        assert "your navy blazer" in out  # seen — unchanged
        # "those", not "that" — a plural item takes a plural determiner. This assertion read
        # "that white sneakers" until 2026-08-14, which is not English; the rewriter now agrees
        # in number (see _is_plural). Grammar fix, not a contract change: the hedge, the source
        # split and the untouched confirmed item are all still asserted exactly as before.
        assert "those white sneakers you mentioned" in out  # heard — hedged


class TestAlreadyHedgedSkip:
    def test_i_think_you_mentioned_nearby_skips_rewrite(self):
        text = "I think you mentioned a navy blazer — pair your navy blazer with chinos."
        out = rewrite_assertive_conversational(text, _wardrobe([("navy blazer", "conversational")]))
        # The "I think you mentioned" near the first reference tells us the
        # LLM already hedged adjacently; don't double-hedge the second
        # mention in the same clause.
        assert out.count("you mentioned") == 1

    def test_if_you_have_nearby_skips_rewrite(self):
        text = "If you have your navy blazer, throw it on."
        out = rewrite_assertive_conversational(text, _wardrobe([("navy blazer", "conversational")]))
        # "if you have" within proximity — skip
        assert out == text

    def test_didnt_you_say_nearby_skips_rewrite(self):
        text = "Didn't you say you had those brown oxford shoes?"
        out = rewrite_assertive_conversational(text, _wardrobe([("brown oxford shoes", "conversational")]))
        assert out == text


class TestNoCollateral:
    def test_does_not_rewrite_unrelated_your_phrases(self):
        # "your closet", "your vibe", "your best" — none of these are in
        # the wardrobe, so none should be touched.
        text = "Based on your closet, I'd keep it your best vibe."
        out = rewrite_assertive_conversational(text, _wardrobe([("navy blazer", "conversational")]))
        assert out == text

    def test_does_not_rewrite_unrelated_substring_match(self):
        # "blazer" by itself shouldn't be confused with "navy blazer".
        text = "Your blazer is fine."
        out = rewrite_assertive_conversational(text, _wardrobe([("navy blazer", "conversational")]))
        # "navy blazer" as a phrase doesn't appear, so no rewrite.
        assert out == text

    def test_legacy_list_of_strings_skipped(self):
        # Legacy shape (no source tags) → nothing is conversational-only →
        # no rewrites.
        text = "Your navy blazer works."
        out = rewrite_assertive_conversational(text, ["navy blazer"])
        assert out == text


class TestHardenedDeterminers:
    """A9 — 'your'/'those' weren't the only overclaiming determiners; 'my' and
    'these' on a conversational-only item are the same leak."""

    def test_my_rewrites_to_that_you_mentioned(self):
        text = "Grab my navy blazer for that."
        out = rewrite_assertive_conversational(text, _wardrobe([("navy blazer", "conversational")]))
        assert out == "Grab that navy blazer you mentioned for that."

    def test_these_rewrites_to_those_you_mentioned(self):
        text = "These wide-leg cargos would work."
        out = rewrite_assertive_conversational(text, _wardrobe([("wide-leg cargos", "conversational")]))
        assert out == "Those wide-leg cargos you mentioned would work."

    def test_my_closet_item_left_alone(self):
        text = "Grab my navy blazer."
        out = rewrite_assertive_conversational(text, _wardrobe([("navy blazer", "closet")]))
        assert out == text


class TestCapabilityLeakDetector:
    """A3 detection-only backstop — flags camera-reach framings; must NOT flag
    A3-compliant phrasing."""

    def test_show_me_is_no_longer_a_leak_she_can_open_the_camera_now(self):
        # RETIRED with Eura-invokes-camera: "show me" dead-ended when she couldn't open the camera.
        # She can now (she emits [LOOK] and it opens on the phone), so this is intended behaviour —
        # flagging it would poison the build-loop's capability_leak metric with her own feature.
        assert detect_capability_leaks("Show me what you've got on.") == []

    def test_take_a_photo_is_no_longer_a_leak(self):
        assert detect_capability_leaks("Take a photo from the side so I can see the drape.") == []

    def test_compliant_verbal_elicitation_not_flagged(self):
        # A3-compliant: elicits by question, no camera reach.
        assert detect_capability_leaks("What are you working with up top?") == []

    def test_ordinary_coaching_not_flagged(self):
        assert detect_capability_leaks("That navy blazer works — keep the proportions and you're set.") == []

    def test_camera_on_acknowledgment_not_flagged(self):
        # The prompt KEEPS this line (camera turned on by the user) — it must NOT
        # count as a camera reach, or it pollutes the leak metric.
        assert detect_capability_leaks("Oh okay, let me see... yeah that's working better than I expected.") == []

    def test_thinking_aloud_let_me_see_not_flagged(self):
        assert detect_capability_leaks("Let me see what works here — dark jeans, clean top.") == []

    def test_commerce_fetch_promise_not_flagged(self):
        # Post shop-launch (board #1): offering to fetch items is desired behavior,
        # not a leak — the commerce_deadend category was removed. Pins the new contract.
        assert detect_capability_leaks("Love it. I'll find you a few options.") == []

    def test_commerce_offer_question_not_flagged(self):
        # Same: an offer-question ("want me to find some?") is now allowed, not a dead-end.
        assert detect_capability_leaks("That'd look great — want me to find some?") == []


class TestDensityOverageDetector:
    """A4 detection-only — flags substantive (knowledge/prescription/probe) turns
    over the word cap; must NOT flag relational, weather, or camera-narration turns,
    or in-cap turns. Detection only — never mutates the response. The token-ceiling
    enforcement lever was rejected in verification (it truncates the rich knowledge
    turns mid-generation), so this measures the overage instead."""

    @staticmethod
    def _words(n: int) -> str:
        return " ".join(["word"] * n)

    def test_substantive_over_cap_flagged_with_math(self):
        over = detect_density_overage(self._words(60), "fashion_question")
        assert over is not None
        assert over["words"] == 60
        # V1 (2026-08-25) — `cap` became `preference`, and the rename IS the deliverable.
        # The spec asked whether this is a cap or a preference and for the code to say
        # so; nothing enforces it, and a key called `cap` told every reader otherwise.
        assert over["preference"] == 40
        assert over["over_by"] == 20
        assert over["intent"] == "fashion_question"

    def test_celebrity_style_over_cap_flagged(self):
        # The Rocky offender's intent — the hardest one to bind.
        assert detect_density_overage(self._words(70), "celebrity_style") is not None

    def test_prescription_over_cap_flagged(self):
        assert detect_density_overage(self._words(55), "suggest_improvements") is not None

    def test_substantive_in_cap_not_flagged(self):
        assert detect_density_overage(self._words(30), "fashion_question") is None

    def test_exactly_at_cap_not_flagged(self):
        # 40 == cap is in-bounds; only strictly over flags.
        assert detect_density_overage(self._words(40), "fashion_question") is None

    def test_one_over_cap_flagged(self):
        over = detect_density_overage(self._words(41), "venue_dress_code")
        assert over is not None and over["over_by"] == 1

    def test_relational_over_cap_exempt(self):
        # Long relational turns are NOT flagged — capping them would starve the
        # turns that already pass (Round 2 had them at 9-21w).
        for intent in ("general_chat", "small_talk", "greeting", "emotional", "clarification_response"):
            assert detect_density_overage(self._words(80), intent) is None

    def test_camera_narration_and_weather_exempt(self):
        # Camera narration (rate/analyze) and weather have different length budgets.
        for intent in ("rate_outfit", "analyze_outfit", "weather_check"):
            assert detect_density_overage(self._words(80), intent) is None

    def test_empty_or_none_response_not_flagged(self):
        assert detect_density_overage("", "fashion_question") is None
        assert detect_density_overage(None, "fashion_question") is None

    def test_unknown_or_none_intent_not_flagged(self):
        assert detect_density_overage(self._words(80), None) is None
        assert detect_density_overage(self._words(80), "some_future_intent") is None


class TestPhraseScrub:
    """Pass 5A — deterministic phrase-tic scrub. Prompt-level bans don't hold on
    Haiku (4 A/B iterations); these lock in the post-gen excisions so a regression
    can't silently reintroduce the tics."""

    def test_empty_and_non_str_passthrough(self):
        assert scrub_phrase_tics("") == ""
        assert scrub_phrase_tics(None) is None
        assert scrub_phrase_tics(123) == 123

    def test_clean_text_unchanged(self):
        # NB: a trailing "Done." is now cut by Pass 15.1 (chatbot punctuation), so the
        # clean-text fixture no longer ends with it — see TestWrapUpScrub.
        text = "Cargos, a graphic tee, chunky sneakers."
        assert scrub_phrase_tics(text) == text

    def test_cuts_without_trying_family(self):
        # The dominant real leak across the A/B runs.
        for text in (
            "That's your fit — shows up without trying too hard.",
            "you show up looking like you know what you're doing without trying.",
            "you want to look good without looking like you tried.",
        ):
            out = scrub_phrase_tics(text)
            assert "trying" not in out.lower() and "tried" not in out.lower(), out
            assert not out.endswith(" .") and " ," not in out, f"punctuation not repaired: {out!r}"

    def test_swaps_intentional(self):
        out = scrub_phrase_tics("Simple, looks intentional without trying.")
        assert "intentional" not in out.lower()
        assert "put-together" in out
        assert "trying" not in out.lower()

    def test_cuts_thats_the_move(self):
        out = scrub_phrase_tics("Olive knit, dark jeans, boots. That's the move.")
        assert "the move" not in out.lower()
        # the real outfit content survives the cut
        assert "Olive knit" in out

    def test_cuts_pronoun_subject_is_the_move_variants(self):
        # Pass 10.1 — widened beyond "that's the move" to the full pronoun-subject
        # set + verb forms. All pronoun subjects are throwaway → clean cut.
        for text in (
            "It's the move with those jeans.",
            "This is the move for tonight.",
            "Those are the move with that jacket.",
            "They're the move, honestly.",
        ):
            out = scrub_phrase_tics(text)
            assert "the move" not in out.lower(), out
            assert not out.endswith(" .") and " ," not in out, f"punctuation not repaired: {out!r}"

    def test_noun_subject_is_the_move_is_detected_not_cut(self):
        # Pass 10.1 — a real noun subject carries meaning; cutting the predicate
        # orphans it, so noun-subject "X is the move" is DETECT-logged, NOT excised.
        for text in ("The henley is the move tonight.", "Those boots are the move."):
            out = scrub_phrase_tics(text)
            assert out == text, f"noun-subject must be left intact: {out!r}"

    def test_noun_subject_is_the_move_logs_detect(self, caplog):
        # The detect path must actually fire on the noun-subject variant.
        import logging

        with caplog.at_level(logging.WARNING):
            scrub_phrase_tics("The henley is the move tonight.")
        assert "PHRASE_TIC_DETECT" in caplog.text

    def test_is_the_move_negatives_untouched(self):
        # The "(the|your) move" anchor must not trip on unrelated uses of "move".
        for text in ("Make a move on that jacket.", "Move on to the shoes.", "Move the belt up a notch."):
            assert scrub_phrase_tics(text) == text, text

    def test_cuts_overdressed_family(self):
        # Pass 10.1 — "without overdressing" / "not overdressed" cut unconditionally.
        for text in ("Sharp without overdressing.", "You look put-together, not overdressed."):
            out = scrub_phrase_tics(text)
            low = out.lower()
            assert "overdress" not in low, out
            assert not out.endswith(" .") and " ," not in out, f"punctuation not repaired: {out!r}"

    def test_predicate_tics_are_detect_only_not_mutated(self):
        # "grounds it" / "does the work" are the sentence's verb — cutting mangles,
        # so they're logged, never excised. Text must come back unchanged.
        text = "The darker shoes ground it and it does the work."
        assert scrub_phrase_tics(text) == text

    def test_returns_str_and_never_raises(self):
        # Stress odd punctuation/spacing — the live caller must always get a usable string.
        for text in (
            "without trying",  # whole response is the tic
            "intentional. intentional. intentional.",
            "That's the move — without trying too hard, that's the move.",
        ):
            out = scrub_phrase_tics(text)
            assert isinstance(out, str)


class TestGenuinelyScrub:
    """Pass 20.1 — "genuinely + positive adjective" compliment intensifier (a
    Claude-specific AI tic). Lookahead-gated SWAP: only the adverb is replaced with
    "really"; the adjective and ordinary uses of "genuinely" stay intact."""

    def test_swaps_genuinely_before_positive_adjective(self):
        out = scrub_phrase_tics("That fit is genuinely strong.")
        assert "genuinely" not in out.lower(), out
        assert out == "That fit is really strong."

    def test_keeps_the_adjective_after_swap(self):
        # The lookahead must leave the adjective in place — only the adverb swaps.
        out = scrub_phrase_tics("This is genuinely clean and sharp.")
        assert out == "This is really clean and sharp.", out

    def test_swaps_each_vocab_adjective(self):
        # Spot-check across the vocab so a future trim of the list is caught.
        for adj in ("good", "great", "solid", "sharp", "nice", "fire", "perfect", "dope"):
            out = scrub_phrase_tics(f"Honestly genuinely {adj}.")
            assert "genuinely" not in out.lower(), out
            assert f"really {adj}" in out, out

    def test_leaves_genuinely_without_positive_adjective(self):
        # The compliment-intensifier gate: "genuinely" + non-vocab word is untouched.
        for text in ("I genuinely don't know.", "She's genuinely curious about the fit.", "Genuinely, try the boots."):
            assert scrub_phrase_tics(text) == text, text

    def test_word_boundary_blocks_adjacent_word(self):
        # "goodlooking" is not the adjective "good" — the trailing \b must reject it.
        assert scrub_phrase_tics("That's genuinely goodlooking.") == "That's genuinely goodlooking."

    def test_de_overlaps_with_intentional_swap(self):
        # Both SWAP entries fire on one string without colliding in the de-overlap loop.
        out = scrub_phrase_tics("More intentional and genuinely solid.")
        assert "intentional" not in out.lower() and "genuinely" not in out.lower(), out
        assert "put-together" in out.lower() and "really solid" in out, out

    def test_preserves_capital_at_mid_response_sentence_start(self):
        # A capitalized "Genuinely" opening an interior sentence must swap to a
        # capitalized "Really" — _phrase_cleanup only fixes the response's first char.
        assert scrub_phrase_tics("Nice fit. Genuinely strong.") == "Nice fit. Really strong."
        # Same guarantee for the existing intentional swap.
        assert scrub_phrase_tics("Cool. Intentional choice.") == "Cool. Put-together choice."
        # Lowercase mid-sentence "genuinely" stays lowercase (no spurious capitalization).
        assert scrub_phrase_tics("That is genuinely strong.") == "That is really strong."


class TestWrapUpScrub:
    """Pass 15.1 — staccato adjective wrap-ups and "Done."/"Next." closers. AI summary
    cadence; vocab-gated so legit standalone lists ("Navy, grey, cream.") survive."""

    def test_wrapup_that_is_the_whole_turn_is_left_alone(self):
        # CHANGED 2026-08-21 (A2). These asserted == "" -- deleting the entire response.
        # That is where the empty spoken turns came from: the excision is only correct
        # when the wrap-up TRAILS content, and a bare wrap-up is the whole turn. The
        # cut still fires in every trailing position (the tests below), which is the
        # behaviour Pass 15.1 was actually built for.
        for text in ("Easy, put-together, done.", "Clean, simple, sharp.", "Cool, easy, relaxed."):
            assert scrub_phrase_tics(text) == text, text

    def test_cuts_wrapup_but_keeps_real_outfit_content(self):
        out = scrub_phrase_tics("Solid fit. Clean, simple, sharp.")
        assert out == "Solid fit.", out
        out = scrub_phrase_tics("Olive knit, dark jeans, boots. Sharp, clean, done.")
        assert out == "Olive knit, dark jeans, boots.", out

    def test_cuts_two_adjective_wrapup(self):
        # Lower bound of the {1,2} repeat — a 2-word wrap-up must also go.
        assert scrub_phrase_tics("Solid fit. Clean, sharp.") == "Solid fit."

    def test_cuts_wrapup_with_trailing_and(self):
        # The optional "and" before the last adjective (board-spec variant). Cut when it
        # trails content; left alone when it IS the turn (see the whole-turn test above).
        assert scrub_phrase_tics("Solid fit. Easy, put-together, and done.") == "Solid fit."
        assert scrub_phrase_tics("Easy, put-together, and done.") == "Easy, put-together, and done."

    def test_cuts_wrapup_followed_by_another_sentence(self):
        # The realistic production shape: wrap-up mid-response, more text after.
        # Exercises the `\s+[A-Z]` right-anchor branch (not just end-of-string).
        assert scrub_phrase_tics("Clean, simple, sharp. Now add a watch.") == "Now add a watch."

    def test_cuts_easy_next_family(self):
        assert scrub_phrase_tics("Throw it on. Easy. Next.") == "Throw it on."
        # Whole-turn case: nothing would survive the cut, so it is declined (A2).
        assert scrub_phrase_tics("Easy. Next.") == "Easy. Next."

    def test_cuts_standalone_done_closer(self):
        assert scrub_phrase_tics("Cargos, a graphic tee, chunky sneakers. Done.") == (
            "Cargos, a graphic tee, chunky sneakers."
        )
        # CHANGED 2026-08-21 (A2): "Done." alone is the 2-5 word confirm-and-release
        # turn the coaching prompt teaches, not chatbot punctuation. Cutting it returned
        # an empty spoken response.
        assert scrub_phrase_tics("Done.") == "Done."

    def test_negatives_left_untouched(self):
        # Short declaratives, embedded color lists, and a vocab word used mid-sentence
        # must all survive — the target is the standalone-sentence wrap-up only.
        for text in (
            "You're good.",
            "Stick with the jacket.",
            "Try navy, grey, and cream.",  # embedded list, not a standalone wrap-up
            "Navy, grey, cream.",  # standalone list but not closure-adjectives
            "The fit is clean and simple.",  # vocab words mid-sentence, not comma-list
            "Keep it cool, easy, relaxed under the jacket.",  # not a standalone sentence
        ):
            assert scrub_phrase_tics(text) == text, text

    def test_em_dash_ended_wrapup_not_cut(self):
        # Anchored on a closing PERIOD; a wrap-up that runs into an em-dash aside
        # ("Clean, sharp, done — that's you.") is a different shape and left alone.
        text = "Clean, sharp, done — that's you."
        assert scrub_phrase_tics(text) == text


class TestThatsYourOutfitGating:
    """Pass 15.1 — "That's your outfit" routed through defuse_premature_closure so it
    inherits the accessory gate: cut only when the close is genuinely premature."""

    def test_cut_when_no_accessory_covered(self):
        out = defuse_premature_closure("That's your outfit.", [])
        assert "your outfit" not in out.lower()
        assert "that's the base" in out.lower()

    def test_preserved_when_accessory_covered(self):
        # An accessory in the same turn means the close has earned it — leave it.
        text = "That's your outfit, now grab a watch."
        assert defuse_premature_closure(text, []) == text

    def test_preserved_when_accessory_in_prior_turn(self):
        text = "That's your outfit."
        prior = ["Add a leather belt to pull it together."]
        assert defuse_premature_closure(text, prior) == text

    def test_cuts_thats_your_fit_variant(self):
        # The |fit alternation, same premature-close family as |outfit.
        out = defuse_premature_closure("That's your fit.", [])
        assert "your fit" not in out.lower() and "that's the base" in out.lower()


class TestEmDashDensity:
    """Pass 15.2 (Phase 2, 2026-08-24) — em dashes are never acceptable, so every
    occurrence is rewritten rather than just logged. Paired dashes (even count)
    become commas; an unpaired trailing dash becomes a sentence break. Logging
    still only fires at 2+ (unchanged trigger from Phase 1)."""

    def test_no_dash_and_empty_unchanged_and_no_log(self, caplog):
        import logging

        with caplog.at_level(logging.WARNING):
            for text in ("No dashes here.", ""):
                assert reduce_em_dash_density(text) == text
        assert "EM_DASH_DENSITY" not in caplog.text

    def test_single_dash_becomes_sentence_break_and_no_log(self, caplog):
        import logging

        with caplog.at_level(logging.WARNING):
            out = reduce_em_dash_density("Clean, sharp, done — that's you.")
        assert out == "Clean, sharp, done. That's you."
        assert "EM_DASH_DENSITY" not in caplog.text  # only one dash, under the log gate

    def test_single_dash_at_end_of_string(self):
        # Nothing follows the dash to capitalize -- just close the sentence.
        assert reduce_em_dash_density("Wait —") == "Wait."

    def test_single_dash_before_non_letter(self):
        # A digit (or other non-letter) after the break needs no capitalization.
        assert reduce_em_dash_density("Try this — 50% off") == "Try this. 50% off"

    def test_paired_dashes_become_commas_and_logs(self, caplog):
        import logging

        for text, expected in (
            ("A — B — C", "A, B, C"),
            ("list -- item -- another", "list, item, another"),
            (
                "Canvas pants — heavyweight tee — that's the base.",
                "Canvas pants, heavyweight tee, that's the base.",
            ),
        ):
            with caplog.at_level(logging.WARNING):
                caplog.clear()
                assert reduce_em_dash_density(text) == expected
                assert "EM_DASH_DENSITY" in caplog.text

    def test_odd_count_pairs_then_breaks_on_the_last(self, caplog):
        import logging

        with caplog.at_level(logging.WARNING):
            out = reduce_em_dash_density("A — B — C — D")
        # First pair becomes a comma aside; the trailing, unpaired dash breaks.
        assert out == "A, B, C. D"
        assert "EM_DASH_DENSITY" in caplog.text

    def test_realistic_coaching_response(self):
        text = "The navy blazer's clean — the cargo pants are fighting it. Try slim trousers instead."
        assert reduce_em_dash_density(text) == (
            "The navy blazer's clean. The cargo pants are fighting it. Try slim trousers instead."
        )

    def test_non_str_passthrough(self):
        assert reduce_em_dash_density(None) is None
        assert reduce_em_dash_density(123) == 123


class TestPass15PipelineOrdering:
    """Pass 15 — scrub_phrase_tics runs before reduce_em_dash_density in the controller.
    The wrap-up is excised first, so the em-dash counter sees the post-scrub text."""

    def test_scrub_then_emdash_counts_post_scrub(self, caplog):
        import logging

        # Real cut-able wrap-up sentence + 2 em dashes elsewhere.
        raw = "Canvas pants — heavyweight tee — that's the base. Clean, simple, sharp."
        scrubbed = scrub_phrase_tics(raw)
        assert scrubbed == "Canvas pants — heavyweight tee — that's the base.", scrubbed
        with caplog.at_level(logging.WARNING):
            out = reduce_em_dash_density(scrubbed)
        # Still 2 em dashes after the wrap-up is gone → density fires on scrubbed text,
        # and (Phase 2) the paired dashes are rewritten to commas.
        assert out == "Canvas pants, heavyweight tee, that's the base."
        assert "EM_DASH_DENSITY" in caplog.text


# ---------------------------------------------------------------------------
# A1/A2 (2026-08-21) — the malformed and empty responses that blocked release.
#
# Six lines shipped to TTS in the 2026-08-20 batch as grammatical fragments, and
# the diagnosis they were given ("the closure SWAP patterns") was wrong. Every one
# reproduces from _PHRASE_CUT_PATTERNS: a CUT removed a COMPLEMENT and left the
# subject and copula standing. The empties came from the same table plus the
# closure send-off cuts, on the exact turns where the coaching prompt asks for a
# 2-5 word confirmation -- so the prompt was teaching a register the post-processor
# deleted.
#
# THE ASSERTION THAT MATTERS IS THE PAIRED ONE. Each case checks BOTH that the
# malformation is gone AND that the banned phrase is still gone. Checking only the
# first passes trivially if a future change reverts the swaps to cuts and leans on
# the validity floor, which ships the tic instead -- the failure moving from a
# broken sentence to a phrase ban that silently stopped working.
# ---------------------------------------------------------------------------

import pytest  # noqa: E402

from controller.response_rewriter import (  # noqa: E402
    _is_malformed,
    begin_rewrite_capture,
    rewrite_capture,
)

# GROUP 1 — ORPHANED COMPLEMENTS. A CUT removed the predicate and left the subject
# and copula standing. The source strings below are reconstructions, but they are
# not guesses: each reproduces its reported fragment character-for-character through
# the real module, and no other pattern in the file produces that shape.
# (source, the fragment it shipped as, phrase that must stay banned)
A1_ORPHANED_COMPLEMENTS = [
    (
        "Bomber, graphic tee, cargos — you're not trying too hard. You wear a chain or watch with this?",
        "you're.",
        "trying too hard",
    ),
    (
        "Brown flannel, faded indigo chinos, white sneakers — you're not trying too hard and it shows.",
        "you're and it shows",
        "trying too hard",
    ),
    (
        "That's a great look for a first date — you're not overdressed, you nailed it",
        "you're, you nailed it",
        "overdressed",
    ),
    (
        "Clean but not trying too hard — that's the sweet spot for this.",
        "Clean but —",
        "trying too hard",
    ),
]

# GROUP 2 — ADJUNCT RESIDUE. A different and lesser defect: cutting a "without ..."
# adjunct leaves a whole sentence behind, just an awkward one ("considered for it").
# These stay CUT on purpose -- see the note in _PHRASE_SWAP_PATTERNS: swapping them
# re-buries the larger critic-speak tic the cut exists to expose.
#
# The assertion is correspondingly weaker, and honestly so. Group 1's sources are
# forced by the fragment; these two are not, so the reconstruction is a hypothesis and
# the test pins only what is verifiable without the transcript -- shippable output, ban
# still enforced. Fully diagnosing them needs the real turns:
# coach-old_money-cold-0ec83f4d T1 and coach-smoke_jordan-cold-f2df335a T3.
A1_ADJUNCT_RESIDUE = [
    (
        "That hits the sweet spot: considered without looking like you're trying too hard for it.",
        "trying too hard",
    ),
    ("That's the base without overthinking it with that", "overthinking it"),
]


class TestSeveredInfinitive:
    """The send-off cut ate the verb out of an infinitive, and nothing caught it.

    Found on a live multi_occasion run, 2026-08-22. She said "That'll tell me how
    sharp we need to go." and the user got "...how sharp we need to". Same defect
    class as _PHRASE_CUT_PATTERNS — a cut that excises a complement and leaves its
    subject standing — and it shipped because no rule described "ends on an
    infinitive marker with the punctuation gone with it".

    Both halves are covered here: the cut can no longer make it, and the gate catches
    the shape if any other pattern ever produces it.
    """

    @pytest.mark.parametrize(
        "src",
        [
            # Round 1 of this bug: a `to` infinitive.
            "That'll tell me how sharp we need to go.",
            # Round 2, one run later: a plain SUBJECT. The first fix added a
            # `(?<!\\bto)` lookbehind, which repaired that one sentence and nothing
            # else — the class is "go with something in front of it", not "go after
            # the word to". A separator carrying punctuation is the rule the pattern's
            # own comment always claimed it enforced.
            "Client dinner — what's the industry? That decides how sharp we go.",
            "Tell me where you want to go.",
            "Let me know how it goes before you go.",
        ],
    )
    def test_a_verb_with_a_subject_is_not_a_send_off(self, src):
        from controller.response_rewriter import defuse_premature_closure

        out = defuse_premature_closure(src, ["a", "b", "c"], camera_active=False, user_closed=False)
        assert out == src
        assert _is_malformed(out) is None

    def test_the_infinitive_survives_the_cut(self):
        from controller.response_rewriter import defuse_premature_closure

        src = "Client dinner — what's the industry? That'll tell me how sharp we need to go."
        assert defuse_premature_closure(src, ["a", "b", "c"], camera_active=False, user_closed=False) == src

    def test_a_real_send_off_is_still_cut(self):
        """The control. Without it the lookbehind could have disabled the pattern."""
        from controller.response_rewriter import defuse_premature_closure

        out = defuse_premature_closure("That is the fit. Go.", ["a", "b", "c"], camera_active=False, user_closed=False)
        assert "Go." not in out

    @pytest.mark.parametrize(
        "text,reason",
        [
            ("That'll tell me how sharp we need to", "severed_complement"),
            # A SUBJECT pronoun left dangling. Object pronouns are deliberately absent
            # from the rule — English ends sentences on it/you/that constantly and
            # never on i/we/they.
            ("That decides how sharp we", "severed_complement"),
            ("The part that matters is they", "severed_complement"),
            ("Navy blazer and", "dangling_clause"),
            ("You want to go into", "severed_complement"),
        ],
    )
    def test_the_gate_names_the_shape(self, text, reason):
        assert _is_malformed(text) == reason

    @pytest.mark.parametrize(
        "text",
        [
            "I don't want to.",
            "That's what it's for.",
            "What are you working with?",
            "Throw it on.",
            "That's a great look for a first date — it's pitched right, you nailed it",
            "That's the base with that",
            "Navy blazer, dark denim, black Chelseas.",
        ],
    )
    def test_it_does_not_cry_wolf_on_correct_english(self, text):
        """A gate that fires on good sentences gets waved through, and then it is
        worth less than no gate. Two of these are the A1 repair's OWN output."""
        assert _is_malformed(text) is None


class TestStrandedPreposition:
    """English strands prepositions at the end of finished sentences constantly.

    Live celebrity run: "The JAW thing works because it's simple enough to not think
    about." failed the release gate as `dangling_preposition`. That is correct
    English, and a gate that cries wolf on correct English is a gate people learn to
    wave through — which is worth less than no gate.

    The signature of the REAL defect is the missing full stop: a cut that severs a
    prepositional object takes the punctuation with it. The documented failure this
    rule was written for was "That's the base to", with no period.
    """

    @pytest.mark.parametrize(
        "text",
        [
            "The JAW thing works because it's simple enough to not think about.",
            "Nothing to worry about.",
            "That's what it's made of.",
            "What are you working with?",
            "Something you don't have to think about.",
        ],
    )
    def test_a_finished_sentence_is_not_a_fragment(self, text):
        assert _is_malformed(text) is None

    @pytest.mark.parametrize(
        "text",
        ["That's the base with", "Clean, and nothing to worry about"],
    )
    def test_the_severed_shape_is_still_caught(self, text):
        assert _is_malformed(text) is not None


class TestDoubledSubject:
    """A SWAP that replaced a predicate without consuming the subject in front of it.

    The second defect of this exact class the packs have found, after the severed
    infinitive. `\block it in\b` fired inside "That'll lock it in." and shipped
    "That'll that's the base." — two subjects, one sentence, and the output gate read
    the turn as clean because it ends in a period and no word dangles.
    """

    def test_the_swap_consumes_the_subject(self):
        from controller.response_rewriter import defuse_premature_closure

        src = "Dark jeans and a clean top. That'll lock it in."
        out = defuse_premature_closure(src, ["a", "b", "c"], camera_active=False, user_closed=False)
        assert out == "Dark jeans and a clean top. That's the base."
        assert _is_malformed(out) is None

    @pytest.mark.parametrize(
        "src,subject",
        [
            ("Dark jeans and a clean top. That'll lock it in.", "That'll"),
            ("Give me the vibe and I'll lock it in.", "I'll"),
            ("Tell me the shoes and we'll lock it in.", "we'll"),
            ("Send me a photo and you'll lock it in.", "you'll"),
        ],
    )
    def test_any_subject_is_consumed_not_just_the_observed_ones(self, src, subject):
        """The first version of this fix listed the four subjects that had been seen,
        and "Give me the vibe and I'll lock it in." shipped as "...and I'll that's the
        base." one run later. Fix the class, not the instance."""
        from controller.response_rewriter import defuse_premature_closure

        out = defuse_premature_closure(src, ["a", "b", "c"], camera_active=False, user_closed=False)
        assert subject not in out or "lock it in" not in out
        assert _is_malformed(out) is None

    def test_the_bare_idiom_still_swaps(self):
        """The control. A wider entry that shadows the bare one would silently
        disable the swap it was added to protect."""
        from controller.response_rewriter import defuse_premature_closure

        out = defuse_premature_closure(
            "Navy trousers and a white oxford. Lock it in.",
            ["a", "b", "c"],
            camera_active=False,
            user_closed=False,
        )
        assert "Lock it in" not in out
        assert "that's the base" in out.lower()

    @pytest.mark.parametrize(
        "text",
        [
            "That'll that's the base.",
            "It's that's the base.",
            "You're you're good.",
            # First person, added after it shipped past the first version of this rule.
            "Give me the vibe and I'll that's the base.",
            "Tell me and we'll that's the base.",
        ],
    )
    def test_the_gate_names_it(self, text):
        assert _is_malformed(text) == "doubled_subject"

    @pytest.mark.parametrize(
        "text",
        [
            "That's the base.",
            "You're set, and that's the base.",
            "That's it — you're good.",
            "It's the shoes that's doing it.",
            # A RELATIVE PRONOUN IS NOT A SUBJECT. Widening the first half of this
            # rule to bare pronouns made it fire on this exact sentence in a live
            # correction run — "that you're thinking" is ordinary English and the
            # turn was failed for it. The contraction on BOTH halves is the rule.
            "What else do you have up top that you're thinking about for Friday?",
            "I know that you're busy.",
            "The thing that's working is the knit.",
        ],
    )
    def test_it_does_not_cry_wolf(self, text):
        assert _is_malformed(text) is None


class TestA1MalformedFragments:
    @pytest.mark.parametrize("source,old_fragment,banned", A1_ORPHANED_COMPLEMENTS)
    def test_orphaned_complement_repaired_and_still_banned(self, source, old_fragment, banned):
        out = scrub_phrase_tics(source)
        assert _is_malformed(out) is None, f"{out!r} is still malformed"
        assert banned.lower() not in out.lower(), f"ban leaked back into {out!r}"
        assert old_fragment.lower() not in out.lower()
        assert out.strip()

    @pytest.mark.parametrize("source,banned", A1_ADJUNCT_RESIDUE)
    def test_adjunct_residue_is_shippable_and_still_banned(self, source, banned):
        out = scrub_phrase_tics(source)
        assert _is_malformed(out) is None, f"{out!r} is not shippable"
        assert banned.lower() not in out.lower()

    def test_pronoun_is_the_move_no_longer_empties_the_turn(self):
        # Was a CUT: "That's the move." matched the whole response and cut to "".
        assert scrub_phrase_tics("That's the move.").strip()
        assert "the move" not in scrub_phrase_tics("That's the move.").lower()

    def test_ordinary_speech_untouched(self):
        for line in [
            "Navy blazer, white oxford, dark denim. That reads right for a wedding.",
            "Roll the sleeves once and cuff the hem.",
            "I'd go with the boots over the sneakers here.",
        ]:
            assert scrub_phrase_tics(line) == line


class TestA2EmptyResponses:
    """The 2-5 word confirm-and-release tier the coaching prompt teaches at
    eura_coaching_system.py:154 and :294 -- "Yeah. Way better. Go." / "Done." --
    must survive the chain. It did not: the single-word closer CUT was anchored
    `^|`, so it matched a whole one-word turn and returned nothing."""

    @pytest.mark.parametrize("line", ["Done.", "Perfect.", "Easy.", "Set.", "Clean.", "Solid."])
    def test_one_word_confirmation_survives(self, line):
        assert scrub_phrase_tics(line) == line

    def test_trailing_closer_still_stripped_when_it_trails_content(self):
        # The pattern's actual purpose is intact: strip a chatbot closer appended
        # to real content, never the content itself.
        assert scrub_phrase_tics("Olive knit, dark jeans, boots. Done.") == "Olive knit, dark jeans, boots."
        assert scrub_phrase_tics("Nice. Next.") == "Nice."

    @pytest.mark.parametrize("line", ["Have fun tonight.", "Go have fun tonight.", "Go kill it.", "Have a great one."])
    def test_whole_turn_sendoff_is_never_silence(self, line):
        out = defuse_premature_closure(line)
        assert out.strip(), f"{line!r} defused to silence"
        assert _is_malformed(out) is None

    def test_sendoff_trailing_content_still_cut(self):
        out = defuse_premature_closure("Olive knit, dark jeans, boots. Have fun tonight.")
        assert "have fun" not in out.lower()
        assert "Olive knit" in out


class TestDefuseFixedPoint:
    def test_good_to_go_keeps_its_sentence(self):
        # Was "That's the base to" -- a SWAP matched "you're good" inside "you're
        # good to go" and the trailing-"go" CUT then ate " go.", dropping the period.
        out = defuse_premature_closure("You're good to go.")
        assert out == "That's the base."
        assert _is_malformed(out) is None

    def test_swap_then_cut_converges(self):
        out = defuse_premature_closure("You're set, go have fun.")
        assert _is_malformed(out) is None
        assert "have fun" not in out.lower()
        assert out.strip()

    def test_close_that_earned_it_is_untouched(self):
        line = "Add the watch and you're set. Have fun tonight."
        assert defuse_premature_closure(line) == line


class TestValidityGuardAndCapture:
    def test_capture_records_every_stage(self):
        begin_rewrite_capture("you're not trying too hard.")
        scrub_phrase_tics("you're not trying too hard.")
        cap = rewrite_capture()
        assert cap["captured"] is True
        stages = [s["stage"] for s in cap["stages"]]
        assert "scrub_phrase_tics" in stages
        entry = next(s for s in cap["stages"] if s["stage"] == "scrub_phrase_tics")
        assert entry["before"] != entry["after"]
        assert entry["patterns_fired"], "a mutation with no attributable pattern is not diagnosable"

    def test_clean_run_fires_no_validity_check(self):
        begin_rewrite_capture("x")
        for source, _old, _banned in A1_ORPHANED_COMPLEMENTS:
            scrub_phrase_tics(source)
        for source, _banned in A1_ADJUNCT_RESIDUE:
            scrub_phrase_tics(source)
        assert rewrite_capture()["validity_fires"] == 0

    def test_guard_restores_input_and_counts_when_a_stage_breaks_it(self, monkeypatch):
        import controller.response_rewriter as rw

        begin_rewrite_capture("seed")
        good = "Navy blazer and dark denim."
        broken = rw._guard("synthetic_stage", good, "Navy blazer and", ["synthetic"])
        assert broken == good, "a stage that orphans a clause must not ship it"
        cap = rewrite_capture()
        assert cap["validity_fires"] == 1
        entry = cap["stages"][-1]
        assert entry["rejected"] == "dangling_clause"
        assert entry["patterns_fired"] == ["synthetic"]

    def test_inherited_malformation_is_not_a_validity_fire(self):
        # The coaching call truncates mid-sentence at its token ceiling. Blaming the
        # rewriter for a fragment it INHERITED sends I1 chasing the wrong stage.
        import controller.response_rewriter as rw

        begin_rewrite_capture("seed")
        out = rw._guard("synthetic_stage", "the fit works and", "the fit works but", ["synthetic"])
        assert out == "the fit works but"
        cap = rewrite_capture()
        assert cap["validity_fires"] == 0
        assert cap["stages"][-1]["inherited_malformation"] == "dangling_clause"


class TestIsMalformed:
    @pytest.mark.parametrize(
        "bad",
        [
            "",
            "   ",
            "Bomber, graphic tee, cargos — you're.",
            "White sneakers — you're and it shows.",
            "That's the base with",
            "Clean but",
        ],
    )
    def test_rejects_fragments(self, bad):
        assert _is_malformed(bad) is not None

    @pytest.mark.parametrize(
        "good",
        [
            "Done.",
            "Yeah. Way better. Go.",
            "Navy blazer, white oxford, dark denim.",
            "That reads right for a wedding.",
            "Roll the sleeves once — it opens the whole thing up.",
            "I'd go with that.",
        ],
    )
    def test_accepts_real_responses(self, good):
        assert _is_malformed(good) is None


class TestValidityCheckPrecision:
    """A gate that cries wolf on correct English is a gate that gets ignored.

    Both of these failed the output gate on a live pack run: an earlier draft listed
    "with" unconditionally as a dangling token, and English strands prepositions at
    the end of a question constantly — Eura asks exactly these on every cold run.
    """

    @pytest.mark.parametrize(
        "line",
        [
            "Dark trousers, a fitted knit. What are you working with?",
            "What do you have to work with?",
            "What's it made of?",
            "Anything else you want me to look at?",
            "Throw it on.",
            "I don't want to.",
            "I think so.",
            "That's what it is.",
            "Done.",
        ],
    )
    def test_real_speech_is_not_flagged(self, line):
        assert _is_malformed(line) is None, line

    @pytest.mark.parametrize(
        "line",
        ["you're.", "Clean but", "That's the base with", "considered for the", "  "],
    )
    def test_real_fragments_still_are(self, line):
        assert _is_malformed(line) is not None, line

    def test_a_stranded_preposition_is_a_fragment_in_a_statement(self):
        assert _is_malformed("That's the base with") == "dangling_preposition"
        assert _is_malformed("What are you working with?") is None

    def test_the_past_tense_variant_of_the_ban_is_caught(self):
        """The live baseline run said "not like you TRIED too hard" — the pattern only
        had "trying"."""
        out = scrub_phrase_tics("You want sharp but not like you tried too hard.")
        assert "tried too hard" not in out.lower()
        assert _is_malformed(out) is None


class TestARationaleCannotOutliveItsQuestion:
    """Round-7 sweep, `multi_occasion`. The repeat-ask cut removed the question and
    left the sentence that justified it:

        generated  "For Thursday's dinner \u2014 what industry is the client in? That
                    changes how dressed up you actually need to be."
        shipped    "That changes how dressed up you actually need to be."

    The whole turn became a dangling demonstrative with no antecedent, and because the
    same sentence had shipped intact one turn earlier it also tripped `repeated_lines`.
    The gate caught the RESIDUE, not the cause.

    Same shape as blocker 2's `cut_camera_invite`: take the sentence and the clause
    that depends on it, or take neither.
    """

    _PRIOR = [
        "Two different occasions, so let's split them. For Thursday's dinner \u2014 what "
        "industry is the client in? That changes how dressed up you actually need to be. "
        "And for the wedding, indoor or outdoor?"
    ]

    def test_the_orphan_goes_with_the_question(self):
        """Here the pair IS the whole turn, so the never-empty guard restores it — the
        right outcome twice over: he never answered the question, so re-asking it after
        he picked the dinner is the conversation resuming, not a repeat."""
        from controller.response_rewriter import suppress_repeat_question

        out = suppress_repeat_question(
            "What industry is the client in? That changes how dressed up you actually need to be.",
            self._PRIOR,
        )
        assert "That changes" not in out or "what industry" in out.lower()

    def test_an_orphan_never_ships_alone(self):
        """The defect exactly as the transcript shows it: a turn that is nothing but
        the rationale for a question that was removed."""
        from controller.response_rewriter import suppress_repeat_question

        out = suppress_repeat_question(
            "Navy blazer's a strong call. What industry is the client in? "
            "That changes how dressed up you actually need to be.",
            self._PRIOR,
        )
        assert out.strip() == "Navy blazer's a strong call."

    # DELIBERATE FALSE-POSITIVE SET (design rule, board #16). A demonstrative after a
    # cut question usually refers FORWARD to the answer — but not always, and eating a
    # sentence that refers backwards deletes real coaching.
    @pytest.mark.parametrize(
        "tail",
        [
            "That navy blazer is fine either way.",
            "That said, the boots still work.",
            "It's the shoes that matter here.",
            "This one's a keeper.",
            "Either way you're covered.",
        ],
    )
    def test_a_backward_referring_demonstrative_survives(self, tail):
        from controller.response_rewriter import suppress_repeat_question

        out = suppress_repeat_question(f"Navy blazer works. What industry is the client in? {tail}", self._PRIOR)
        assert tail in out

    def test_only_the_sentence_immediately_after_a_cut_is_eligible(self):
        """The rule is positional. A rationale two sentences downstream of the cut has
        an antecedent in what survived."""
        from controller.response_rewriter import suppress_repeat_question

        out = suppress_repeat_question(
            "What industry is the client in? Go with the navy blazer. That decides the shoes.",
            self._PRIOR,
        )
        assert "That decides the shoes." in out


class TestClosureRotation:
    """V1 — THE DEFUSER WAS MANUFACTURING THE REPETITION IT WAS BLAMED FOR.

    All seven `_CLOSURE_SWAP_PATTERNS` entries replaced with the identical string
    "that's the base", so "you're all set", "that's done", "you're good", "that's
    sorted" and "you're good to go" all came out byte-identical. The model varies;
    the rewriter un-varied it. A live `occasion_switch` run then failed
    `repeated_lines` for "That's the base." on T1 and T3 — and the gate was right,
    because the model had said two different things.

    This is why three prose attempts failed (`rating_handlers.py:290-307`). The prose
    was never the problem. DO NOT TRY PROSE A FOURTH TIME.
    """

    _DIFFERENT_INPUTS = [
        "You're all set.",
        "That's done.",
        "You're good.",
        "That's sorted.",
    ]

    def test_the_defuser_does_not_emit_one_string_twice_from_different_inputs(self):
        """CD's assertion, and the one that would have caught this."""
        from controller.response_rewriter import defuse_premature_closure

        prior, outputs = [], []
        for phrase in self._DIFFERENT_INPUTS:
            out = defuse_premature_closure(phrase, prior, camera_active=False, user_closed=False)
            outputs.append(out)
            prior.append(out)
        assert len(set(outputs)) == len(outputs), outputs

    def test_the_pool_is_exhaustible_and_repeats_rather_than_inventing(self):
        """Stated rather than hidden. The pool is four deep; a fifth premature close
        in one session falls back to the first entry, which is `_next_ack`'s own rule
        — repeating beats inventing. Five premature closes in one conversation is
        itself a finding, and not one this pass should paper over."""
        from controller.response_rewriter import _BASE_ROTATION, _next_base

        assert _next_base(list(_BASE_ROTATION)) == _BASE_ROTATION[0]

    def test_the_prompt_endorsed_phrase_is_still_first(self):
        """`eura_persona`'s suppression tail names "that's the base" explicitly. The
        alternates are only reached once it is spent."""
        from controller.response_rewriter import _BASE_ROTATION, _next_base

        assert _BASE_ROTATION[0] == "that's the base"
        assert _next_base([]) == "that's the base"

    def test_every_rotation_entry_means_the_same_thing(self):
        """MEANING PRESERVED is the constraint that shapes the pool. All seven inputs
        share one defect — claiming completion too early — so every replacement has
        to mean "the foundation is set and we are not finished". A rotation that
        swapped in a neighbouring speech act would be the original sin again."""
        from controller.response_rewriter import _BASE_ROTATION

        for phrase in _BASE_ROTATION:
            assert any(w in phrase for w in ("base", "foundation", "core", "bones")), phrase
            # None of them may claim the outfit is FINISHED.
            assert not any(w in phrase for w in ("done", "set", "sorted", "good to go", "locked"))

    def test_no_ALTERNATE_collides_with_the_suppression_tail(self):
        """The primary IS in the tail — as the phrase the prompt PRESCRIBES ("say
        'that's the base' instead"), not as a banned one. My first version of this
        test read presence as prohibition and failed on the one entry that is
        supposed to be there. The alternates are what need checking: none of them may
        appear in the tail at all, in either role."""
        from controller.eura_persona import _PHRASE_SUPPRESSION_TAIL
        from controller.response_rewriter import _BASE_ROTATION

        tail = _PHRASE_SUPPRESSION_TAIL.casefold()
        assert _BASE_ROTATION[0] in tail, "the prescribed phrase should still be prescribed"
        for phrase in _BASE_ROTATION[1:]:
            assert phrase not in tail, phrase

    def test_one_base_phrase_per_turn_even_with_two_swaps(self):
        """Two different phrasings in a single reply becoming two different base
        phrases would be its own kind of noise."""
        from controller.response_rewriter import defuse_premature_closure

        out = defuse_premature_closure("You're all set. That's sorted.", [], camera_active=False, user_closed=False)
        assert out.casefold().count("that's the base") == 2

    def test_the_swap_still_defuses(self):
        """The rotation must not weaken what the defuser is FOR."""
        from controller.response_rewriter import defuse_premature_closure

        for phrase in self._DIFFERENT_INPUTS:
            out = defuse_premature_closure(phrase, [], camera_active=False, user_closed=False)
            assert out.casefold() != phrase.casefold()


class TestHedgeReadsConfidenceNotSource:
    """CD probe 6, P1, and the false positive named in T2's own acceptance note.

    `rewrite_assertive_conversational` split on the SOURCE tag alone, so a persisted
    closet row anchored `heard` was hedged however sure we were of it: "your black
    merino tee" became "that black merino tee you mentioned" on a 0.9 row whose
    speech_tier is `natural`.

    Hedging a known fact is its own defect, and this one is DETERMINISTIC rather than
    model-driven — it fires every time on that shape. Third distinct source of
    tier-versus-speech disagreement this round, and the same mistake P1-2 fixed one
    layer up: the heard ANCHOR (0.6) is where a mention starts, not what a persisted
    row is worth.
    """

    _LINE = "Your black merino tee works here."

    def test_a_high_confidence_heard_row_is_not_hedged(self):
        from controller.response_rewriter import rewrite_assertive_conversational

        out = rewrite_assertive_conversational(
            self._LINE, [{"text": "black merino tee", "source": "heard", "confidence": 0.9}]
        )
        assert out == self._LINE

    def test_a_genuinely_low_confidence_row_STILL_hedges(self):
        """The behaviour this must not remove. The stage is right for eura-proposed
        and low-confidence heard items."""
        from controller.response_rewriter import rewrite_assertive_conversational

        out = rewrite_assertive_conversational(
            self._LINE, [{"text": "black merino tee", "source": "heard", "confidence": 0.6}]
        )
        assert "you mentioned" in out

    @pytest.mark.parametrize("source,hedged", [("heard", True), ("seen", False), ("bought", False)])
    def test_entries_without_a_confidence_keep_the_old_behaviour(self, source, hedged):
        from controller.response_rewriter import rewrite_assertive_conversational

        out = rewrite_assertive_conversational("Your navy blazer works.", [{"text": "navy blazer", "source": source}])
        assert ("you mentioned" in out) is hedged

    def test_the_threshold_is_imported_not_restated(self):
        """Three defects this round came from one question answered in two places."""
        from controller.item_state import HEDGE_ABOVE
        from controller.response_rewriter import _HEDGE_ABOVE

        assert _HEDGE_ABOVE == HEDGE_ABOVE


@pytest.fixture
def _cutting(monkeypatch):
    """W5 — opt back into the DELETION.

    `suppress_restatement` is detect-only by default now: it records the cut and ships the text
    unchanged, because five accreted exemptions and two measured content-losses say it is not
    ready to run unsupervised. These tests are about the CUT itself, so they arm it explicitly
    rather than being re-pinned to the new behaviour — the deletion logic still has to be correct
    for the day the flag goes back on.
    """
    monkeypatch.setenv("EURA_SUPPRESS_RESTATEMENT", "1")


class TestTheRestatementPassKeepsTheAdvice:
    """A3 — the pass deleted the decisive clause out of a mixed turn.

    `photo_long_session` T2 and T4, verbatim from the round report:

        RAW      Perfect - that's a daytime garden wedding. Brown boots over anything
                 black, and skip the crewneck...
        SHIPPED  Perfect. That's a daytime garden wedding.

    On voice the shipped line is a non-answer, and it explains the lowest-directness run of the
    round.

    CORRECTING THE HANDOFF'S MECHANISM. It says the detector deletes the non-restated clause
    from a mixed SENTENCE. The unit is a sentence, not a clause, and the sentence it deleted was
    the one carrying the ADVICE. `_outfit_key` scored it as a restatement because it shares two
    or more garment nouns with a prior turn -- and OVERLAP OF GARMENT NOUNS IS NOT RESTATEMENT
    OF CONTENT. A prescription about garments she has already named is new content: it is the
    answer.

    The standing rule is detectors detect, never repair. Detection is preserved -- the sentence
    still lands in the capture, under `restatements_spared` -- and only the deletion narrows.
    """

    RAW = "Perfect. That's a daytime garden wedding. Brown boots over anything black, and skip the crewneck."
    PRIOR = ["The brown boots work over anything black, and the crewneck is the thing to skip."]

    def _run(self, raw=None, prior=None):
        _rw.LAST_REWRITE_CAPTURE = _rw._blank_capture()
        out = _rw.suppress_restatement(
            raw if raw is not None else self.RAW,
            prior if prior is not None else self.PRIOR,
            recap_requested=False,
            occasion_changed=False,
            direct_answer=False,
        )
        return out, _rw.rewrite_capture()

    def test_the_decisive_clause_survives_the_pass(self):
        out, _ = self._run()
        assert "skip the crewneck" in out, out
        assert "Brown boots over anything black" in out, out

    def test_the_detection_is_preserved_not_removed(self):
        """The fix must narrow the DELETION, not switch the detector off. A pass that stops
        recording is a pass nobody can measure, and the round already has fourteen of those."""
        _, cap = self._run()
        assert cap["restatements_spared"], (
            "the sentence was kept and not recorded, so the detector has been retired rather than narrowed"
        )
        assert "skip the crewneck" in cap["restatements_spared"][0]

    def test_a_pure_restatement_is_still_cut(self, _cutting):
        """THE RULE THE FIX MUST NOT RETIRE. A sentence that only repeats an outfit already
        given carries no prescription, so it is still deleted -- otherwise A3 has quietly turned
        the whole pass off, which is the failure family this round is named for."""
        raw = (
            "Navy blazer, charcoal crewneck underneath, dark trousers, brown loafers. "
            "Client dinner wants polish without stiffness."
        )
        prior = ["Navy blazer, charcoal crewneck underneath, dark trousers, brown loafers."]
        out, cap = self._run(raw, prior)
        assert "Navy blazer, charcoal crewneck" not in out, out
        assert cap["restatements"], "the pass stopped cutting anything at all"
        assert "Client dinner wants polish" in out

    def test_the_old_behaviour_is_what_the_report_recorded(self, _cutting):
        """Pins the defect, so a regression is legible against the transcript rather than
        against a synthetic frame. Neutering the predicate must reproduce the SHIPPED line."""
        import controller.coaching_keywords as _ck

        original = _rw.prescribes_a_change
        try:
            _rw.prescribes_a_change = lambda _s: False
            out, _ = self._run()
        finally:
            _rw.prescribes_a_change = original
        assert out == "Perfect. That's a daytime garden wedding.", out
        assert _ck is not None
