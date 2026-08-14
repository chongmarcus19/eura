"""Unit tests for the post-processing response rewriter.

Phase A cycle 5 added this safety net after prompt-only iteration failed to
stop the coaching LLM from saying "your navy blazer" about conversational-
only items. These tests lock in the rewrite rules so a future prompt
adjustment or LLM swap can't silently reintroduce the leak.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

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
        assert over["cap"] == 40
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

    def test_cuts_staccato_adjective_wrapup(self):
        # The two known Round-4 true positives + a same-shape variant.
        for text in ("Easy, put-together, done.", "Clean, simple, sharp.", "Cool, easy, relaxed."):
            assert scrub_phrase_tics(text) == "", text

    def test_cuts_wrapup_but_keeps_real_outfit_content(self):
        out = scrub_phrase_tics("Solid fit. Clean, simple, sharp.")
        assert out == "Solid fit.", out
        out = scrub_phrase_tics("Olive knit, dark jeans, boots. Sharp, clean, done.")
        assert out == "Olive knit, dark jeans, boots.", out

    def test_cuts_two_adjective_wrapup(self):
        # Lower bound of the {1,2} repeat — a 2-word wrap-up must also go.
        assert scrub_phrase_tics("Solid fit. Clean, sharp.") == "Solid fit."

    def test_cuts_wrapup_with_trailing_and(self):
        # The optional "and" before the last adjective (board-spec variant).
        assert scrub_phrase_tics("Easy, put-together, and done.") == ""

    def test_cuts_wrapup_followed_by_another_sentence(self):
        # The realistic production shape: wrap-up mid-response, more text after.
        # Exercises the `\s+[A-Z]` right-anchor branch (not just end-of-string).
        assert scrub_phrase_tics("Clean, simple, sharp. Now add a watch.") == "Now add a watch."

    def test_cuts_easy_next_family(self):
        assert scrub_phrase_tics("Easy. Next.") == "", "both staccato closers should go"
        assert scrub_phrase_tics("Throw it on. Easy. Next.") == "Throw it on."

    def test_cuts_standalone_done_closer(self):
        assert scrub_phrase_tics("Cargos, a graphic tee, chunky sneakers. Done.") == (
            "Cargos, a graphic tee, chunky sneakers."
        )
        assert scrub_phrase_tics("Done.") == ""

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
    """Pass 15.2 (Phase 1) — detect + log only, never mutate yet."""

    def test_under_two_unchanged_and_no_log(self, caplog):
        import logging

        with caplog.at_level(logging.WARNING):
            for text in ("One em dash — only.", "No dashes here.", ""):
                assert reduce_em_dash_density(text) == text
        assert "EM_DASH_DENSITY" not in caplog.text

    def test_two_or_more_logs_but_does_not_mutate(self, caplog):
        import logging

        for text in ("A — B — C", "list -- item -- another"):
            with caplog.at_level(logging.WARNING):
                caplog.clear()
                assert reduce_em_dash_density(text) == text  # Phase 1: no mutation
                assert "EM_DASH_DENSITY" in caplog.text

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
        # Still 2 em dashes after the wrap-up is gone → density fires on scrubbed text.
        assert out == scrubbed
        assert "EM_DASH_DENSITY" in caplog.text
