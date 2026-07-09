"""BUG 3 tests: color_preferences.avoids -> rejections lane, and the
aesthetic_references style allowlist entry (PR B).

`color_preferences.avoids` is a NEGATIVE color signal that must reach the feed's
rejections lane but NEVER `best_colors` / `preferences`. `aesthetic_references`
is a new STYLE_TERM_LANES member so cultural/era anchors reach the feed.
"""

from __future__ import annotations

from services.closet.profile import (
    STYLE_TERM_LANES,
    DbProfileReader,
    collect_color_preferences,
    collect_style_preferences,
)


class _FakeDB:
    """Minimal stand-in exposing only get_user_style_preferences (the single read
    DbProfileReader.read_rejections makes)."""

    def __init__(self, style_pref_row):
        self._row = style_pref_row

    def get_user_style_preferences(self, user_id: str):
        return self._row


def test_read_rejections_includes_color_avoids():
    reader = DbProfileReader(
        db=_FakeDB(
            {
                "dislikes_constraints": {"items": ["cargo pants"], "attributes": ["distressed"]},
                "color_preferences": {"gravitates_toward": ["navy"], "avoids": ["neon yellow", "hot pink"]},
                "style_preferences": {},
            }
        )
    )
    rejections = reader.read_rejections("u1")
    # dislikes items + attributes AND color avoids all land in rejections.
    assert set(rejections) == {"cargo pants", "distressed", "neon yellow", "hot pink"}


def test_read_rejections_without_avoids_unchanged():
    reader = DbProfileReader(
        db=_FakeDB(
            {
                "dislikes_constraints": {"attributes": ["distressed"]},
                "color_preferences": {"gravitates_toward": ["navy"]},
                "style_preferences": {},
            }
        )
    )
    assert reader.read_rejections("u1") == ["distressed"]


def test_read_rejections_handles_missing_and_null():
    # No row / None columns must not raise.
    assert DbProfileReader(db=_FakeDB(None)).read_rejections("u1") == []
    assert (
        DbProfileReader(
            db=_FakeDB({"dislikes_constraints": None, "color_preferences": None, "style_preferences": None})
        ).read_rejections("u1")
        == []
    )


def test_avoids_never_reaches_best_colors():
    # COLOR_TERM_LANES excludes `avoids` by construction — a negative color must
    # never be asserted as a best color.
    colors = {"gravitates_toward": ["navy", "olive"], "avoids": ["neon yellow"]}
    positives = collect_color_preferences(colors)
    assert "navy" in positives and "olive" in positives
    assert "neon yellow" not in positives


def test_avoids_never_reaches_style_preferences():
    # Color lanes must not leak into the STYLE preference lane either.
    colors = {"avoids": ["neon yellow"]}
    assert collect_style_preferences(colors) == []


def test_aesthetic_references_in_style_allowlist():
    assert "aesthetic_references" in STYLE_TERM_LANES


def test_aesthetic_references_flows_into_preferences():
    style = {
        "silhouette_preferences": ["relaxed"],
        "aesthetic_references": ["90s hip-hop", "Japanese workwear"],
        "formality_range": {"low": "casual", "high": "smart_casual"},  # excluded (a range)
        "style_notes": "wants more polished looks",  # excluded (prose)
    }
    terms = collect_style_preferences(style)
    assert "relaxed" in terms
    assert "90s hip-hop" in terms and "Japanese workwear" in terms
    # Ranges and prose stay out.
    assert "casual" not in terms and "smart_casual" not in terms
    assert "wants more polished looks" not in terms
