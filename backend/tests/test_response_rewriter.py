"""Unit tests for the post-processing response rewriter.

Phase A cycle 5 added this safety net after prompt-only iteration failed to
stop the coaching LLM from saying "your navy blazer" about conversational-
only items. These tests lock in the rewrite rules so a future prompt
adjustment or LLM swap can't silently reintroduce the leak.
"""

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).parent.parent))

from controller.response_rewriter import rewrite_assertive_conversational  # noqa: E402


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
        out = rewrite_assertive_conversational(
            text, _wardrobe([("navy blazer", "conversational")])
        )
        assert out == "Pair that navy blazer you mentioned with dark chinos."

    def test_those_keeps_those_adds_you_mentioned(self):
        text = "Try those brown oxford shoes."
        out = rewrite_assertive_conversational(
            text, _wardrobe([("brown oxford shoes", "conversational")])
        )
        assert out == "Try those brown oxford shoes you mentioned."

    def test_multi_word_item_matches_whole_phrase(self):
        text = "Those wide-leg cargos would work."
        out = rewrite_assertive_conversational(
            text, _wardrobe([("wide-leg cargos", "conversational")])
        )
        assert out == "Those wide-leg cargos you mentioned would work."

    def test_multiple_items_in_one_response_all_rewritten(self):
        text = "Your navy blazer with those brown oxford shoes and your white dress shirt."
        out = rewrite_assertive_conversational(
            text,
            _wardrobe([
                ("navy blazer", "conversational"),
                ("brown oxford shoes", "conversational"),
                ("white dress shirt", "conversational"),
            ]),
        )
        # Sentence-start "that" gets title-cased; subsequent ones stay lower.
        lower = out.lower()
        assert "that navy blazer you mentioned" in lower
        assert "those brown oxford shoes you mentioned" in lower
        assert "that white dress shirt you mentioned" in lower

    def test_case_insensitive_match_preserves_leading_caps_for_sentence_start(self):
        text = "Your navy blazer is the move."
        out = rewrite_assertive_conversational(
            text, _wardrobe([("navy blazer", "conversational")])
        )
        assert out.startswith("That navy blazer")


class TestClosetItemsLeftAlone:
    def test_your_closet_item_not_rewritten(self):
        text = "Throw on your navy blazer."
        out = rewrite_assertive_conversational(
            text, _wardrobe([("navy blazer", "closet")])
        )
        assert out == text  # closet = assertive phrasing is correct

    def test_mixed_sources_only_conversational_rewritten(self):
        text = "Pair your navy blazer with your white sneakers."
        out = rewrite_assertive_conversational(
            text,
            _wardrobe([
                ("navy blazer", "closet"),          # confirmed — keep assertive
                ("white sneakers", "conversational"),  # hedge this one
            ]),
        )
        assert "your navy blazer" in out  # unchanged
        assert "that white sneakers you mentioned" in out

    def test_item_in_both_sources_treated_as_closet(self):
        # If the item appears in both closet AND conversational (e.g., user
        # photographed AND mentioned it in voice), closet wins — assertive
        # is correct because we have visual confirmation.
        text = "Your navy blazer works here."
        out = rewrite_assertive_conversational(
            text,
            _wardrobe([
                ("navy blazer", "closet"),
                ("navy blazer", "conversational"),
            ]),
        )
        assert out == text  # unchanged


class TestAlreadyHedgedSkip:
    def test_i_think_you_mentioned_nearby_skips_rewrite(self):
        text = "I think you mentioned a navy blazer — pair your navy blazer with chinos."
        out = rewrite_assertive_conversational(
            text, _wardrobe([("navy blazer", "conversational")])
        )
        # The "I think you mentioned" near the first reference tells us the
        # LLM already hedged adjacently; don't double-hedge the second
        # mention in the same clause.
        assert out.count("you mentioned") == 1

    def test_if_you_have_nearby_skips_rewrite(self):
        text = "If you have your navy blazer, throw it on."
        out = rewrite_assertive_conversational(
            text, _wardrobe([("navy blazer", "conversational")])
        )
        # "if you have" within proximity — skip
        assert out == text

    def test_didnt_you_say_nearby_skips_rewrite(self):
        text = "Didn't you say you had those brown oxford shoes?"
        out = rewrite_assertive_conversational(
            text, _wardrobe([("brown oxford shoes", "conversational")])
        )
        assert out == text


class TestNoCollateral:
    def test_does_not_rewrite_unrelated_your_phrases(self):
        # "your closet", "your vibe", "your best" — none of these are in
        # the wardrobe, so none should be touched.
        text = "Based on your closet, I'd keep it your best vibe."
        out = rewrite_assertive_conversational(
            text, _wardrobe([("navy blazer", "conversational")])
        )
        assert out == text

    def test_does_not_rewrite_unrelated_substring_match(self):
        # "blazer" by itself shouldn't be confused with "navy blazer".
        text = "Your blazer is fine."
        out = rewrite_assertive_conversational(
            text, _wardrobe([("navy blazer", "conversational")])
        )
        # "navy blazer" as a phrase doesn't appear, so no rewrite.
        assert out == text

    def test_legacy_list_of_strings_skipped(self):
        # Legacy shape (no source tags) → nothing is conversational-only →
        # no rewrites.
        text = "Your navy blazer works."
        out = rewrite_assertive_conversational(text, ["navy blazer"])
        assert out == text
