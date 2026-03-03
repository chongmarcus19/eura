"""
Unit tests for response_formatter unratable detection and confidence_note handling.

No LLM calls — pure deterministic logic tests.

Usage:
    cd /home/ubuntu/Mira/backend
    python3 -m pytest tests/test_response_formatter_unratable.py -v
    # or without pytest:
    python3 tests/test_response_formatter_unratable.py
"""

import sys
from pathlib import Path

# Add backend to path
backend_path = Path(__file__).parent.parent
sys.path.insert(0, str(backend_path))

from controller.response_formatter import _is_unratable, format_rating_response

REUPLOAD_FRAGMENT = "try again"


def _make_score_result(score=7, confidence_note=None):
    """Build a minimal valid score_result dict."""
    return {
        "score": score,
        "verdict": "The navy blazer reads sharp against the white tee.",
        "reasons": [
            {"factor": "color_harmony", "direction": "positive",
             "detail": "Navy and white create a clean contrast."},
            {"factor": "formality_alignment", "direction": "negative",
             "detail": "Sneakers drag the formality down."},
        ],
        "teaching_moment": {"principle": "tonal dressing", "category": "color"},
        "fix": {"action": "swap", "target_item": "sneakers",
                "suggestion": "Try a clean leather shoe."},
        "reasoning": "Good bones, footwear lets it down.",
        "strengths": ["Color contrast", "Fit"],
        "improvements": ["Upgrade footwear", "Add a belt"],
        "confidence_note": confidence_note,
    }


# ---------------------------------------------------------------------------
# _is_unratable — phrase-level matching
# ---------------------------------------------------------------------------

class TestIsUnratable:
    """Verify that only genuine inability signals trigger unratable."""

    # Should return True (model genuinely can't assess)
    def test_too_blurry(self):
        assert _is_unratable("The image is too blurry to make out any details.")

    def test_cannot_analyze(self):
        assert _is_unratable("Cannot analyze — the photo is completely black.")

    def test_nothing_visible(self):
        assert _is_unratable("Nothing is visible in this image.")

    def test_too_dark(self):
        assert _is_unratable("The image is too dark to assess any clothing.")

    def test_too_distorted(self):
        assert _is_unratable("The image is too distorted to read.")

    def test_cant_make_out(self):
        assert _is_unratable("I can't make out any clothing in this photo.")

    def test_impossible_to_assess(self):
        assert _is_unratable("It's impossible to assess the outfit from this angle.")

    def test_no_visible_clothing(self):
        assert _is_unratable("There is no visible clothing in this image.")

    def test_unrecognizable(self):
        assert _is_unratable("The garments are unrecognizable due to compression.")

    # Should return False (model CAN still rate — these previously false-positived)
    def test_static_photo_but_clear(self):
        assert not _is_unratable("Static photo, but the outfit is clear enough to assess.")

    def test_entirely_visible(self):
        assert not _is_unratable("The outfit is entirely visible.")

    def test_completely_clear(self):
        assert not _is_unratable("Colors are completely clear in this photo.")

    def test_lighting_hard_to_read(self):
        assert not _is_unratable("The lighting makes colors hard to read, but I can see the silhouette.")

    def test_only_top_half(self):
        assert not _is_unratable("I can only see the top half, so I'll focus there.")

    def test_subjective_both_work(self):
        assert not _is_unratable("This is subjective — both work, but I'd lean toward the fitted one.")

    def test_slightly_overexposed(self):
        assert not _is_unratable("The photo is slightly overexposed but the outfit details are readable.")

    def test_cropped_but_enough(self):
        assert not _is_unratable("The image is cropped at the knees but there's enough to work with.")


# ---------------------------------------------------------------------------
# format_rating_response — confidence_note handling
# ---------------------------------------------------------------------------

class TestFormatRatingConfidenceNote:
    """Verify confidence_note flows correctly through the formatter."""

    def test_unratable_note_returns_reupload(self):
        result = _make_score_result(score=5, confidence_note="The image is too blurry to assess details.")
        formatted = format_rating_response(result, tier=2)
        assert REUPLOAD_FRAGMENT in formatted.lower()
        assert "out of 10" not in formatted  # no numeric score

    def test_ratable_note_preserves_score(self):
        result = _make_score_result(score=7, confidence_note="Static photo, but outfit is clear.")
        formatted = format_rating_response(result, tier=2)
        assert REUPLOAD_FRAGMENT not in formatted.lower()
        assert "7" in formatted  # score preserved

    def test_string_null_normalized(self):
        result = _make_score_result(score=7, confidence_note="null")
        formatted = format_rating_response(result, tier=2)
        assert REUPLOAD_FRAGMENT not in formatted.lower()
        assert "null" not in formatted.lower()  # string "null" not printed
        assert "7" in formatted

    def test_actual_none_rates_normally(self):
        result = _make_score_result(score=7, confidence_note=None)
        formatted = format_rating_response(result, tier=2)
        assert REUPLOAD_FRAGMENT not in formatted.lower()
        assert "7" in formatted

    def test_score_zero_returns_reupload(self):
        result = _make_score_result(score=0, confidence_note=None)
        formatted = format_rating_response(result, tier=2)
        assert REUPLOAD_FRAGMENT in formatted.lower()

    def test_mild_note_prepended_to_output(self):
        note = "The lighting makes colors hard to read."
        result = _make_score_result(score=6, confidence_note=note)
        formatted = format_rating_response(result, tier=2)
        assert formatted.startswith(note)
        assert "6" in formatted


# ---------------------------------------------------------------------------
# Run with plain python3 (no pytest required)
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    passed = 0
    failed = 0
    for cls in [TestIsUnratable, TestFormatRatingConfidenceNote]:
        instance = cls()
        for name in sorted(dir(instance)):
            if not name.startswith("test_"):
                continue
            try:
                getattr(instance, name)()
                print(f"  PASS: {cls.__name__}.{name}")
                passed += 1
            except AssertionError as e:
                print(f"  FAIL: {cls.__name__}.{name} — {e}")
                failed += 1
            except Exception as e:
                print(f"  FAIL: {cls.__name__}.{name} — {type(e).__name__}: {e}")
                failed += 1
    print(f"\n{'='*60}")
    print(f"  {passed + failed} tests: {passed} passed, {failed} failed")
    if failed == 0:
        print("  ALL TESTS PASSED")
    print(f"{'='*60}")
    exit(0 if failed == 0 else 1)
