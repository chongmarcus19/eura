"""Unit tests for _format_wardrobe_for_prompt (Phase A P3 §1.2).

The formatter is the bridge between the source-tagged list[dict] shape
produced by the Tier 1 loader and the prompt's three-tier wardrobe_awareness
section. Changing the loader shape without a matched formatter either raises
TypeError or dumps raw dict reprs into the prompt — hence the belt-and-
suspenders legacy tolerance path tested here.
"""

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).parent.parent))

from prompts.eura_coaching_system import _format_wardrobe_for_prompt


class TestEmptyInputs:
    def test_none_returns_empty_message(self):
        assert _format_wardrobe_for_prompt(None).startswith("No wardrobe data")

    def test_empty_list_returns_empty_message(self):
        assert _format_wardrobe_for_prompt([]).startswith("No wardrobe data")

    def test_all_empty_text_returns_empty_message(self):
        result = _format_wardrobe_for_prompt([{"text": "", "source": "closet"}])
        assert result.startswith("No wardrobe data")


class TestLegacyListOfStrings:
    """Guards against silent regression if a caller still passes list[str]."""

    def test_bare_strings_bucketed_as_uncategorized(self):
        result = _format_wardrobe_for_prompt(["navy blazer", "chinos"])
        assert "Uncategorized: navy blazer, chinos" in result
        assert "Closet" not in result
        assert "Conversational" not in result

    def test_single_bare_string(self):
        result = _format_wardrobe_for_prompt(["navy blazer"])
        assert "Uncategorized: navy blazer" in result


class TestNewListOfDicts:
    def test_closet_only(self):
        wardrobe = [
            {"text": "white button-down", "source": "closet"},
            {"text": "black Chelsea boots", "source": "closet"},
        ]
        result = _format_wardrobe_for_prompt(wardrobe)
        assert "Closet (confirmed): white button-down, black Chelsea boots" in result
        assert "Conversational" not in result

    def test_conversational_only(self):
        wardrobe = [
            {"text": "cream sneakers", "source": "conversational"},
        ]
        result = _format_wardrobe_for_prompt(wardrobe)
        assert "Conversational (past mentions): cream sneakers" in result
        assert "Closet" not in result

    def test_mixed_sources_grouped_separately(self):
        wardrobe = [
            {"text": "white button-down", "source": "closet"},
            {"text": "cream sneakers", "source": "conversational"},
            {"text": "navy chinos", "source": "closet"},
        ]
        result = _format_wardrobe_for_prompt(wardrobe)
        # Grouping: closet items in one line, conversational in another.
        assert "Closet (confirmed): white button-down, navy chinos" in result
        assert "Conversational (past mentions): cream sneakers" in result

    def test_unknown_source_bucketed_as_uncategorized(self):
        wardrobe = [
            {"text": "vintage tee", "source": "weird_source"},
            {"text": "some item", "source": None},
        ]
        result = _format_wardrobe_for_prompt(wardrobe)
        assert "Uncategorized: vintage tee, some item" in result


class TestTruncation:
    def test_closet_truncates_at_20(self):
        wardrobe = [
            {"text": f"item{i}", "source": "closet"} for i in range(25)
        ]
        result = _format_wardrobe_for_prompt(wardrobe)
        assert "item0" in result and "item19" in result
        assert "item20" not in result
        assert "(and 5 more)" in result

    def test_conversational_truncates_at_10(self):
        wardrobe = [
            {"text": f"mention{i}", "source": "conversational"} for i in range(15)
        ]
        result = _format_wardrobe_for_prompt(wardrobe)
        assert "mention0" in result and "mention9" in result
        assert "mention10" not in result
        assert "(and 5 more)" in result

    def test_no_truncation_when_under_cap(self):
        wardrobe = [
            {"text": f"item{i}", "source": "closet"} for i in range(5)
        ]
        result = _format_wardrobe_for_prompt(wardrobe)
        assert "(and" not in result


class TestMalformedInput:
    def test_non_dict_non_string_skipped(self):
        wardrobe = [
            {"text": "good item", "source": "closet"},
            42,  # junk
            None,  # junk
            {"text": "other item", "source": "conversational"},
        ]
        result = _format_wardrobe_for_prompt(wardrobe)
        assert "good item" in result
        assert "other item" in result
        # Junk is silently dropped, not rendered
        assert "42" not in result
        assert "None" not in result

    def test_dict_missing_text_skipped(self):
        wardrobe = [
            {"source": "closet"},  # no text
            {"text": "real item", "source": "closet"},
        ]
        result = _format_wardrobe_for_prompt(wardrobe)
        assert "real item" in result
        # One entry rendered, nothing about the missing one
        assert result.count(",") == 0  # only one closet item → no comma separator
