"""Unit tests for _format_wardrobe_for_prompt.

Step 6 replaced the Phase-0 two-tier model (conversational/uncategorized) with the four
confidence tiers driven by the internal closet's `source` + recency-decayed `confidence`
(root CLAUDE.md "Phrasing discipline by confidence tier"):
  - source='bought'          -> "Owns, purchased"  (full confidence)
  - source='seen' (or legacy) -> "Seen on camera"   (natural reference)
  - source='heard', recent    -> "Mentioned in conversation" (hedged)
  - source='heard', stale (<0.5 decayed confidence) -> dropped (matching-only, not surfaced)
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from prompts.eura_coaching_system import _HEARD_PROACTIVE_MIN, _format_wardrobe_for_prompt

_EMPTY_MSG = "No wardrobe knowledge yet — first session"
_BOUGHT = "Owns, purchased"
_SEEN = "Seen on camera"
_HEARD = "Mentioned in conversation"


class TestEmptyInputs:
    def test_none_returns_empty_message(self):
        assert _format_wardrobe_for_prompt(None) == _EMPTY_MSG

    def test_empty_list_returns_empty_message(self):
        assert _format_wardrobe_for_prompt([]) == _EMPTY_MSG

    def test_all_empty_text_returns_empty_message(self):
        assert _format_wardrobe_for_prompt([{"text": "", "source": "seen"}]) == _EMPTY_MSG

    def test_only_stale_heard_returns_empty_message(self):
        # A wardrobe of nothing-but-stale-heard has no proactively-surfaceable items.
        wardrobe = [{"text": "old tee", "source": "heard", "confidence": 0.35}]
        assert _format_wardrobe_for_prompt(wardrobe) == _EMPTY_MSG


class TestLegacyListOfStrings:
    """Guards against silent regression if a caller still passes list[str]."""

    def test_bare_strings_bucketed_as_seen(self):
        result = _format_wardrobe_for_prompt(["navy blazer", "chinos"])
        assert f"{_SEEN}" in result and "navy blazer, chinos" in result
        assert _HEARD not in result and _BOUGHT not in result


class TestFourTierContract:
    def test_bought_bucket(self):
        wardrobe = [{"text": "Taylor Stitch blazer", "source": "bought", "confidence": 0.95}]
        result = _format_wardrobe_for_prompt(wardrobe)
        assert f"{_BOUGHT}" in result and "Taylor Stitch blazer" in result
        assert _SEEN not in result and _HEARD not in result

    def test_seen_bucket(self):
        wardrobe = [{"text": "navy overshirt", "source": "seen", "confidence": 0.85}]
        result = _format_wardrobe_for_prompt(wardrobe)
        assert f"{_SEEN}" in result and "navy overshirt" in result

    def test_heard_recent_is_surfaced(self):
        """SURFACED, and no longer in the HEDGE bucket (2026-08-26).

        This asserted the disagreement. A row at the heard anchor rendered "I think you have
        a grey hoodie" here, while `seed_from_wardrobe` floored the same row to CLOSET_FLOOR
        and `speech_tier` read that as assert-plainly — one garment, one prompt, two
        instructions. Both readers now floor first (`closet_confidence`), so a row the closet
        PERSISTED asserts in both, which is P1-2's arbitration applied consistently.

        What still hedges is a row whose confidence has genuinely decayed — see
        `test_a_decayed_row_still_hedges`."""
        wardrobe = [{"text": "grey hoodie", "source": "heard", "confidence": 0.6}]
        result = _format_wardrobe_for_prompt(wardrobe)
        assert "grey hoodie" in result
        assert _HEARD not in result

    def test_heard_at_threshold_is_surfaced(self):
        # Exactly at the floor counts as recent (>= is inclusive).
        wardrobe = [{"text": "boundary tee", "source": "heard", "confidence": _HEARD_PROACTIVE_MIN}]
        assert "boundary tee" in _format_wardrobe_for_prompt(wardrobe)

    def test_heard_stale_is_dropped(self):
        wardrobe = [
            {"text": "fresh chinos", "source": "heard", "confidence": 0.6},
            {"text": "ancient parka", "source": "heard", "confidence": 0.32},
        ]
        result = _format_wardrobe_for_prompt(wardrobe)
        assert "fresh chinos" in result
        assert "ancient parka" not in result  # stale -> matching-only, never surfaced

    def test_heard_missing_confidence_is_surfaced(self):
        # Legacy/untiered heard (no confidence) defaults to surfaced, not dropped.
        wardrobe = [{"text": "mystery scarf", "source": "heard"}]
        assert "mystery scarf" in _format_wardrobe_for_prompt(wardrobe)

    def test_none_and_unknown_source_default_to_seen(self):
        wardrobe = [
            {"text": "tagless item", "source": None},
            {"text": "weird item", "source": "some_future_source"},
        ]
        result = _format_wardrobe_for_prompt(wardrobe)
        assert f"{_SEEN}" in result
        assert "tagless item" in result and "weird item" in result

    def test_all_three_buckets_render_together(self):
        wardrobe = [
            {"text": "purchased boots", "source": "bought", "confidence": 0.95},
            {"text": "seen jacket", "source": "seen", "confidence": 0.88},
            {"text": "mentioned belt", "source": "heard", "confidence": 0.6},
        ]
        result = _format_wardrobe_for_prompt(wardrobe)
        assert "purchased boots" in result
        assert "seen jacket" in result
        assert "mentioned belt" in result


class TestTruncation:
    def test_seen_truncates_at_10(self):
        wardrobe = [{"text": f"item{i}", "source": "seen", "confidence": 0.85} for i in range(15)]
        result = _format_wardrobe_for_prompt(wardrobe)
        assert "item0" in result and "item9" in result
        assert "item10" not in result
        assert "(and 5 more)" in result

    def test_heard_truncates_at_10(self):
        wardrobe = [{"text": f"m{i}", "source": "heard", "confidence": 0.6} for i in range(15)]
        result = _format_wardrobe_for_prompt(wardrobe)
        assert "m0" in result and "m9" in result
        assert "m10" not in result
        assert "(and 5 more)" in result

    def test_no_truncation_when_under_cap(self):
        wardrobe = [{"text": f"item{i}", "source": "seen", "confidence": 0.85} for i in range(5)]
        assert "(and" not in _format_wardrobe_for_prompt(wardrobe)


class TestMalformedInput:
    def test_non_dict_non_string_skipped(self):
        wardrobe = [
            {"text": "good item", "source": "seen", "confidence": 0.85},
            42,
            None,
            {"text": "other item", "source": "heard", "confidence": 0.6},
        ]
        result = _format_wardrobe_for_prompt(wardrobe)
        assert "good item" in result and "other item" in result
        assert "42" not in result and "None" not in result

    def test_dict_missing_text_skipped(self):
        wardrobe = [
            {"source": "seen"},
            {"text": "real item", "source": "seen", "confidence": 0.85},
        ]
        result = _format_wardrobe_for_prompt(wardrobe)
        assert "real item" in result
        assert "real item, " not in result

    def test_empty_text_strings_filtered(self):
        wardrobe = [
            {"text": "", "source": "seen"},
            {"text": "real item", "source": "seen", "confidence": 0.85},
        ]
        result = _format_wardrobe_for_prompt(wardrobe)
        assert "real item" in result
        assert ", , " not in result


def test_bought_items_are_named_with_a_definite_article_not_your():
    """BOARD 10 ITEM 1, and the prerequisite for C7's tail ban being correct.

    CLAUDE.md's ratified phrasing discipline writes the bought tier as "the Taylor Stitch blazer".
    This function's docstring wrote it as "your Taylor Stitch blazer" — the two specs disagreed, and
    the prompt-facing label said only "reference with full confidence", which does not tell the
    model WHICH determiner. C7 bans "your X" for anything not seen and not in memory; that ban can
    only be absolute once the confirmed tier stops modelling the banned form."""
    out = _format_wardrobe_for_prompt([{"text": "Taylor Stitch blazer", "source": "bought", "confidence": 0.95}])
    assert "the Taylor Stitch blazer" in out
    assert "your Taylor Stitch blazer" not in out


def test_the_seen_and_heard_tiers_are_untouched_by_that_change():
    """Only the bought tier moved — an over-broad edit there would regress the ratified tiers
    it is meant to align with.

    THE HEARD HALF OF THIS ASSERTION IS GONE (2026-08-26) and its removal is the finding, not
    a concession. It asserted that a heard row renders under the hedge label; under the
    one-rule fix no closet row can, because `CLOSET_FLOOR`'s lift range [0.5, 0.9) strictly
    CONTAINS the hedge band [0.55, 0.85). Anything at or above the stale line asserts and
    anything below it is silent. See `test_the_hedge_bucket_is_unreachable_and_that_needs_a_ruling`.
    """
    out = _format_wardrobe_for_prompt(
        [
            {"text": "navy blazer", "source": "seen", "confidence": 0.9},
            {"text": "grey overcoat", "source": "heard", "confidence": 0.7},
        ]
    )
    assert _SEEN in out
    assert "navy blazer" in out and "grey overcoat" in out


# ---------------------------------------------------------------------------
# ONE RULE, TWO READERS (2026-08-26, board Goal 2).
#
# `_format_wardrobe_for_prompt` and `ItemState.speech_tier` both answer "how assertively may
# she speak this garment", about the same garment, on the same turn, in the same prompt — and
# they answered it differently. This file bucketed on RAW SOURCE, so a `heard` row rendered
# under "Mentioned in conversation (hedge)". `seed_from_wardrobe` floored the same row's
# confidence to CLOSET_FLOOR, which `speech_tier` reads as `natural` — assert plainly.
#
# It is not a tuning disagreement, it is two contradictory instructions in one prompt, and the
# model resolves it by picking one. In this round's own directness re-baseline it picked
# assert, and said "You've got the white oxford, the navy polo, brown loafers."
#
# The resolution keeps P1-2's arbitration — a row that persisted into `closet_items` ACTIVE
# survived a session and asserts — and moves this file to agree with it, because keying the
# tier on provenance alone hedges every seeded row and produces the hedge cascade P1-2 exists
# to prevent. Board 13: Goal 2 must not become a softening pass.
# ---------------------------------------------------------------------------


class TestTheTwoRenderersAgree:
    @pytest.mark.parametrize(
        "source,confidence",
        [
            ("heard", 0.6),
            ("heard", 0.95),
            ("heard", 0.4),
            ("seen", 0.85),
            ("bought", 0.95),
            ("seen", None),
        ],
    )
    def test_the_prompt_bucket_matches_the_speech_tier(self, source, confidence):
        """Whatever bucket a row renders in, `speech_tier` must agree it can be spoken that
        loudly. A row in the assertive buckets may not be `hedged` or `silent`."""
        import sys as _sys
        from pathlib import Path as _P

        _sys.path.insert(0, str(_P(__file__).parent.parent))
        from controller.item_state import wardrobe_speech_tier

        from controller.item_state import closet_confidence

        rendered = _format_wardrobe_for_prompt([{"text": "navy blazer", "source": source, "confidence": confidence}])
        # `closet_confidence` is the INPUT half of the one-rule fix, and this line had the same
        # bug the code did: comparing against the RAW confidence made the test agree with a
        # prompt that was disagreeing with the projection.
        tier = wardrobe_speech_tier(source, closet_confidence(confidence))
        if tier == "silent":
            assert "navy blazer" not in rendered, "a silent row must not be surfaced at all"
        elif tier == "hedged":
            assert _HEARD in rendered, "a hedged row must render in the hedge bucket"
        else:
            assert _HEARD not in rendered, "an assertable row must not be told to hedge"
            assert "navy blazer" in rendered

    def test_a_fresh_heard_row_is_asserted_rather_than_hedged(self):
        """The one behaviour this change moves, stated outright. A declared closet row at the
        heard anchor used to render "I think you have..." while the projection beside it said
        assert. It now asserts in both."""
        rendered = _format_wardrobe_for_prompt([{"text": "navy polo", "source": "heard", "confidence": 0.9}])
        assert _HEARD not in rendered
        assert "navy polo" in rendered

    def test_a_decayed_row_is_dropped_rather_than_hedged(self):
        """A row whose confidence has genuinely decayed below the stale line is NOT surfaced —
        CLAUDE.md's "not proactively referenced, but available for matching" tier.

        It used to render under the hedge label. It cannot now: see the test below."""
        rendered = _format_wardrobe_for_prompt([{"text": "old parka", "source": "heard", "confidence": 0.35}])
        assert "old parka" not in rendered

    def test_the_hedge_bucket_is_unreachable_and_that_needs_a_ruling(self):
        """THE OPEN FINDING, asserted so it cannot be lost, and escalated rather than buried.

        `CLOSET_FLOOR`'s lift range [0.5, 0.9) strictly CONTAINS the hedge band
        [SILENT_ABOVE 0.55, HEDGE_ABOVE 0.85). So once both readers floor — which is what makes
        them agree, and agreeing is the defect fix — NO closet row can land `hedged`. The
        prompt's "Mentioned in conversation (hedge — 'I think you have...')" bucket is dead
        code, and CLAUDE.md's third phrasing tier cannot fire for a closet row.

        This was already true for `ItemState.speech_tier` before this round and is now true for
        the prompt too, which is a real widening. It is a PRODUCT decision — assert (P1-2, and
        what board 13 protects) versus hedge (CLAUDE.md's four tiers, and it would move
        directness) — so the code takes the arbitrated option and the consequence is stated
        here rather than left to be discovered.
        """
        from controller.item_state import closet_confidence, wardrobe_speech_tier

        reachable = {wardrobe_speech_tier("heard", closet_confidence(c / 100)) for c in range(0, 101)}
        assert "hedged" not in reachable, "if this starts passing, the floor or the band moved and the ruling landed"
        assert reachable == {"natural", "silent"}

    def test_the_stale_threshold_is_one_number_not_two(self):
        """It was 0.5 here and `SILENT_ABOVE` 0.55 in item_state — one concept, five hundredths
        apart, and a row in the gap was surfaced by this file and marked silent by the
        projection the same prompt carries."""
        import sys as _sys
        from pathlib import Path as _P

        _sys.path.insert(0, str(_P(__file__).parent.parent))
        from controller.item_state import SILENT_ABOVE

        assert _HEARD_PROACTIVE_MIN == SILENT_ABOVE
