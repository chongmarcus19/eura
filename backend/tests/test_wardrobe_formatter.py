"""Unit tests for _format_wardrobe_for_prompt.

Phase 0 collapsed the three-tier wardrobe model (closet/conversational/unknown)
into two tiers (conversational/uncategorized) and changed the empty-state string
to "No wardrobe knowledge yet — first session". Legacy `source: "closet"`
entries are silently downgraded to the Uncategorized bucket — confirmed-evidence
phrasing in the coaching prompt no longer applies post-Phase-0.
"""

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).parent.parent))

from prompts.eura_coaching_system import _format_wardrobe_for_prompt


_EMPTY_MSG = "No wardrobe knowledge yet — first session"


class TestEmptyInputs:
    def test_none_returns_empty_message(self):
        assert _format_wardrobe_for_prompt(None) == _EMPTY_MSG

    def test_empty_list_returns_empty_message(self):
        assert _format_wardrobe_for_prompt([]) == _EMPTY_MSG

    def test_all_empty_text_returns_empty_message(self):
        # Entries with empty text strings are filtered out — equivalent to
        # an empty input list.
        result = _format_wardrobe_for_prompt([{"text": "", "source": "conversational"}])
        assert result == _EMPTY_MSG


class TestLegacyListOfStrings:
    """Guards against silent regression if a caller still passes list[str]."""

    def test_bare_strings_bucketed_as_uncategorized(self):
        result = _format_wardrobe_for_prompt(["navy blazer", "chinos"])
        assert "Uncategorized: navy blazer, chinos" in result
        assert "Conversational" not in result
        # Phase 0: no Closet bucket exists anymore.
        assert "Closet" not in result

    def test_single_bare_string(self):
        result = _format_wardrobe_for_prompt(["navy blazer"])
        assert "Uncategorized: navy blazer" in result


class TestTwoTierContract:
    """The canonical Phase 0 shape: source-tagged dicts, two buckets."""

    def test_conversational_only(self):
        wardrobe = [
            {"text": "cream sneakers", "source": "conversational"},
            {"text": "navy blazer", "source": "conversational"},
        ]
        result = _format_wardrobe_for_prompt(wardrobe)
        assert (
            "Conversational (mentioned in past sessions): cream sneakers, navy blazer"
            in result
        )
        assert "Uncategorized" not in result
        assert "Closet" not in result

    def test_unknown_source_bucketed_as_uncategorized(self):
        wardrobe = [
            {"text": "vintage tee", "source": "weird_source"},
            {"text": "some item", "source": None},
        ]
        result = _format_wardrobe_for_prompt(wardrobe)
        assert "Uncategorized: vintage tee, some item" in result
        assert "Conversational" not in result

    def test_legacy_closet_source_downgrades_to_uncategorized(self):
        """Phase 0 explicit behavior: any pre-existing data tagged source=closet
        is downgraded into the Uncategorized bucket — closet upload is no longer
        a confirmed-evidence tier in the coaching prompt."""
        wardrobe = [
            {"text": "white button-down", "source": "closet"},
            {"text": "black Chelsea boots", "source": "closet"},
        ]
        result = _format_wardrobe_for_prompt(wardrobe)
        assert "Uncategorized: white button-down, black Chelsea boots" in result
        # Critical: the Phase 0 prompt MUST NOT render any "Closet (confirmed)"
        # header — that would re-introduce the assertive-phrasing tier we
        # explicitly removed.
        assert "Closet (confirmed)" not in result
        assert "Conversational" not in result

    def test_mixed_conversational_and_uncategorized(self):
        wardrobe = [
            {"text": "cream sneakers", "source": "conversational"},
            {"text": "vintage tee", "source": "unknown"},
            {"text": "navy chinos", "source": "closet"},  # legacy → Uncategorized
        ]
        result = _format_wardrobe_for_prompt(wardrobe)
        assert (
            "Conversational (mentioned in past sessions): cream sneakers" in result
        )
        assert "Uncategorized: vintage tee, navy chinos" in result


class TestTruncation:
    def test_conversational_truncates_at_10(self):
        wardrobe = [
            {"text": f"mention{i}", "source": "conversational"} for i in range(15)
        ]
        result = _format_wardrobe_for_prompt(wardrobe)
        assert "mention0" in result and "mention9" in result
        assert "mention10" not in result
        assert "(and 5 more)" in result

    def test_uncategorized_truncates_at_10(self):
        wardrobe = [
            {"text": f"item{i}", "source": "unknown"} for i in range(15)
        ]
        result = _format_wardrobe_for_prompt(wardrobe)
        assert "item0" in result and "item9" in result
        assert "item10" not in result
        assert "(and 5 more)" in result

    def test_legacy_closet_source_uses_uncategorized_cap(self):
        # Closet entries flow into the Uncategorized bucket and respect the
        # 10-cap (not the old 20-cap).
        wardrobe = [
            {"text": f"item{i}", "source": "closet"} for i in range(15)
        ]
        result = _format_wardrobe_for_prompt(wardrobe)
        assert "item9" in result
        assert "item10" not in result
        assert "(and 5 more)" in result

    def test_no_truncation_when_under_cap(self):
        wardrobe = [
            {"text": f"item{i}", "source": "conversational"} for i in range(5)
        ]
        result = _format_wardrobe_for_prompt(wardrobe)
        assert "(and" not in result


class TestMalformedInput:
    def test_non_dict_non_string_skipped(self):
        wardrobe = [
            {"text": "good item", "source": "conversational"},
            42,  # junk
            None,  # junk
            {"text": "other item", "source": "unknown"},
        ]
        result = _format_wardrobe_for_prompt(wardrobe)
        assert "good item" in result
        assert "other item" in result
        # Junk is silently dropped, not rendered
        assert "42" not in result
        assert "None" not in result

    def test_dict_missing_text_skipped(self):
        wardrobe = [
            {"source": "conversational"},  # no text
            {"text": "real item", "source": "conversational"},
        ]
        result = _format_wardrobe_for_prompt(wardrobe)
        assert "real item" in result
        # Only one entry rendered → no comma separator inside the bucket
        assert "real item, " not in result

    def test_empty_text_strings_filtered(self):
        wardrobe = [
            {"text": "", "source": "conversational"},
            {"text": "real item", "source": "conversational"},
        ]
        result = _format_wardrobe_for_prompt(wardrobe)
        assert "real item" in result
        # Empty string entry should be filtered out before rendering
        # (prevents ", , real item" or similar artifacts)
        assert ", , " not in result
