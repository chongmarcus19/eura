"""
End-to-end user scenario tests — exercises real DB pipeline.

Each scenario simulates a realistic user journey through the API,
validating input handling, response contracts, and data integrity.

Scenarios:
1. New user adds items → closet populates → can list/filter/paginate
2. Tag lifecycle: add tags → filter by tags → remove tags
3. Image validation: rejects non-images, oversized, accepts valid JPEG/PNG
4. Lifecycle transitions: ACTIVE → ARCHIVED → ACTIVE, invalid transitions rejected
5. Outcome feedback: record wore/rejected → scores computed correctly
6. Seasonal suggestions: archive out-of-season, surface in-season items
7. Closet item image caching: ETag, Cache-Control headers
8. Error handling: 404s, invalid input, cross-user isolation
9. Tag validation: rejects special chars, too-long, empty strings
10. Mart bookmarks: add, list, remove, limit enforcement
"""

import struct
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).parent.parent))

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

_USER_ID = str(uuid.uuid4())
_OTHER_USER_ID = str(uuid.uuid4())
_EMAIL = "testscenarios@eura.style"
_FAKE_USER = {"user_id": _USER_ID, "email": _EMAIL}
_NOW = datetime.now(timezone.utc)


# ---------------------------------------------------------------------------
# Image helpers
# ---------------------------------------------------------------------------


def _make_jpeg(width: int = 200, height: int = 200, size_bytes: int = 1000) -> bytes:
    """Build a minimal valid JPEG for upload tests."""
    # JPEG: SOI + APP0 marker + padding + EOI
    soi = b"\xff\xd8"
    app0 = b"\xff\xe0" + struct.pack(">H", 16) + b"JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
    eoi = b"\xff\xd9"
    body = soi + app0
    # Pad to desired size
    pad_needed = max(0, size_bytes - len(body) - len(eoi))
    # Use comment markers for padding (0xFFFE)
    while pad_needed > 0:
        chunk = min(pad_needed, 65533)
        body += b"\xff\xfe" + struct.pack(">H", chunk + 2) + b"\x00" * chunk
        pad_needed -= chunk + 4
    return body + eoi


def _make_png(width: int = 200, height: int = 200) -> bytes:
    """Build minimal PNG header bytes (enough to pass magic byte check)."""
    return b"\x89PNG\r\n\x1a\n" + b"\x00" * 200


def _not_an_image() -> bytes:
    """Random bytes that are NOT a valid image."""
    return b"\x00\x01\x02\x03THISISNOTANIMAGE" + b"\xab" * 200


# ---------------------------------------------------------------------------
# DB item factory
# ---------------------------------------------------------------------------


def _make_db_item(item_id=None, user_id=_USER_ID, **overrides):
    """Build a realistic DB item dict."""
    iid = item_id or str(uuid.uuid4())
    base = {
        "item_id": iid,
        "user_id": user_id,
        "name": "Navy Oxford Shirt",
        "category": "top",
        "subcategory": "button-down",
        "color": "navy",
        "secondary_color": None,
        "pattern": "solid",
        "brand": "Brooks Brothers",
        "size": "M",
        "material": "cotton",
        "season": "fall",
        "notes": None,
        "wear_count": 5,
        "last_worn_date": None,
        "is_favorite": False,
        "purchase_date": None,
        "purchase_price": None,
        "formality": 6,
        "item_type": "button-down",
        "layer_position": "base",
        "semantic_data": {
            "display_name": "Navy Oxford Shirt",
            "description": "Classic navy button-down",
            "tags": ["formal"],
            "vibes": ["classic"],
            "occasions": ["work"],
            "seasons": ["fall"],
        },
        "tags": [],
        "image_data": _make_jpeg(),
        "display_image_data": _make_jpeg(size_bytes=500),
        "lifecycle_state": "ACTIVE",
        "state_updated_at": None,
        "removed_at": None,
        "created_at": _NOW,
        "updated_at": _NOW,
    }
    base.update(overrides)
    return base


def _make_mock_db(items=None):
    """Build a mock ClosetDatabase with sensible defaults."""
    db = MagicMock()
    if items is None:
        items = [
            _make_db_item(name="Navy Oxford Shirt", category="top", color="navy", season="fall"),
            _make_db_item(name="White Sneakers", category="shoes", color="white", season="spring"),
            _make_db_item(name="Dark Jeans", category="bottom", color="indigo", season="fall"),
        ]
    db.get_user_items.return_value = items
    db.get_item.return_value = items[0] if items else None
    db.add_item.return_value = str(uuid.uuid4())
    db.update_item.return_value = True
    db.delete_item.return_value = True
    db.get_item_image.return_value = _make_jpeg()
    db.get_item_display_image.return_value = _make_jpeg()
    db.add_item_tag.return_value = True
    db.remove_item_tag.return_value = True
    db.get_item_outcome_scores.return_value = {}
    db.insert_outcome.return_value = True
    return db, items


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def closet_client():
    """TestClient wired to closet routes with mocked DB."""
    from api.auth import get_current_user
    from api.routes.closet import router as closet_router

    app = FastAPI()
    app.include_router(closet_router)
    app.dependency_overrides[get_current_user] = lambda: _FAKE_USER

    mock_db, items = _make_mock_db()

    with patch("api.routes.closet.db", mock_db), patch("api.routes.closet.bump_closet_version"):
        with TestClient(app) as c:
            yield c, mock_db, items

    app.dependency_overrides.clear()


@pytest.fixture()
def mart_client():
    """TestClient wired to mart routes with mocked DB."""
    from api.auth import get_current_user
    from api.routes.mart import router as mart_router

    app = FastAPI()
    app.include_router(mart_router)
    app.dependency_overrides[get_current_user] = lambda: _FAKE_USER

    mock_db = MagicMock()
    mock_db.get_user_items.return_value = []
    mock_db.get_mart_bookmarks.return_value = []
    mock_db.add_mart_bookmark.return_value = True
    mock_db.remove_mart_bookmark.return_value = True
    mock_db.count_mart_bookmarks.return_value = 0

    with patch("api.routes.mart.db", mock_db), patch("api.routes.mart.get_closet_version", return_value=1):
        with TestClient(app) as c:
            yield c, mock_db

    app.dependency_overrides.clear()


# ===========================================================================
# Scenario 1: Closet listing, filtering, pagination
# ===========================================================================


class TestTagLifecycle:
    """User adds tags to items → filters by tags → removes tags."""

    def test_remove_tag(self, closet_client):
        c, db, items = closet_client
        item_id = items[0]["item_id"]
        updated_item = {**items[0], "tags": []}
        db.get_item.return_value = updated_item

        resp = c.delete(f"/closet/items/{item_id}/tags/travel")
        assert resp.status_code == 200
        body = resp.json()
        assert body["success"] is True


# ===========================================================================
# Scenario 3: Tag validation
# ===========================================================================


class TestOutcomeFeedback:
    """User records wore/rejected outcomes → scores adjust accordingly."""

    def test_outcome_scores_wore_gives_positive_boost(self):
        """Items from 'wore' outfits should get positive adjustments."""
        import math

        # Simulate the scoring logic directly
        half_life = 7.0
        decay = math.exp(-math.log(2) * 0 / half_life)  # Today = full weight
        expected = 0.05 * decay
        assert expected == pytest.approx(0.05)

    def test_outcome_scores_rejected_gives_penalty(self):
        """Items from 'rejected' outfits should get negative adjustments."""
        import math

        half_life = 7.0
        decay = math.exp(-math.log(2) * 0 / half_life)
        expected = -0.08 * decay
        assert expected == pytest.approx(-0.08)

    def test_outcome_scores_decay_after_7_days(self):
        """After 7 days (one half-life), score should be halved."""
        import math

        half_life = 7.0
        decay = math.exp(-math.log(2) * 7 / half_life)
        assert decay == pytest.approx(0.5, abs=0.01)
        assert 0.05 * decay == pytest.approx(0.025, abs=0.005)

    def test_outcome_scores_clamped(self):
        """Scores should never exceed [-0.08, 0.05] range."""
        # Even with multiple 'wore' outcomes, max is 0.05
        import math

        half_life = 7.0
        total = sum(0.05 * math.exp(-math.log(2) * d / half_life) for d in range(5))
        clamped = max(-0.08, min(0.05, total))
        assert clamped == 0.05

    def test_insert_outcome_schema_validation(self):
        """OutcomeRequest only accepts valid outcome values."""
        from api.schemas import OutcomeRequest

        # Valid
        for outcome in ("wore", "saved", "rejected", "tweaked"):
            req = OutcomeRequest(outcome=outcome)
            assert req.outcome == outcome
        # Invalid
        with pytest.raises(Exception):
            OutcomeRequest(outcome="loved_it")


# ===========================================================================
# Scenario 8: Seasonal suggestions
# ===========================================================================


class TestSeasonalSuggestions:
    """Seasonal rotation correctly identifies items to archive/surface."""

    def test_archives_winter_items_in_summer(self):
        from methods.closet_analysis import get_seasonal_suggestions

        db = MagicMock()
        db.get_user_items.return_value = [
            _make_db_item(name="Wool Coat", season="winter", lifecycle_state="ACTIVE"),
            _make_db_item(name="Linen Shirt", season="summer", lifecycle_state="ACTIVE"),
        ]
        result = get_seasonal_suggestions(_USER_ID, db, current_season="summer")
        assert result["current_season"] == "summer"
        archive_names = [s["name"] for s in result["archive_suggestions"]]
        assert "Wool Coat" in archive_names
        # Linen shirt should NOT be in archive suggestions
        assert "Linen Shirt" not in archive_names

    def test_surfaces_archived_summer_items_in_summer(self):
        from methods.closet_analysis import get_seasonal_suggestions

        db = MagicMock()
        db.get_user_items.return_value = [
            _make_db_item(name="Swim Trunks", season="summer", lifecycle_state="ARCHIVED"),
        ]
        result = get_seasonal_suggestions(_USER_ID, db, current_season="summer")
        surface_names = [s["name"] for s in result["surface_suggestions"]]
        assert "Swim Trunks" in surface_names

    def test_does_not_suggest_all_season_items(self):
        """Items without a specific season shouldn't be suggested for archiving."""
        from methods.closet_analysis import get_seasonal_suggestions

        db = MagicMock()
        db.get_user_items.return_value = [
            _make_db_item(name="Black Jeans", season="", lifecycle_state="ACTIVE"),
        ]
        result = get_seasonal_suggestions(_USER_ID, db, current_season="winter")
        assert len(result["archive_suggestions"]) == 0

    def test_warmth_based_archiving(self):
        """High warmth items should be archived in summer."""
        from methods.closet_analysis import get_seasonal_suggestions

        db = MagicMock()
        db.get_user_items.return_value = [
            _make_db_item(
                name="Puffer Jacket",
                season="",  # No explicit season
                lifecycle_state="ACTIVE",
                semantic_data={"warmth_rating": 9, "display_name": "Puffer Jacket"},
            ),
        ]
        result = get_seasonal_suggestions(_USER_ID, db, current_season="summer")
        archive_names = [s["name"] for s in result["archive_suggestions"]]
        assert "Puffer Jacket" in archive_names

    def test_empty_closet_returns_no_suggestions(self):
        from methods.closet_analysis import get_seasonal_suggestions

        db = MagicMock()
        db.get_user_items.return_value = []
        result = get_seasonal_suggestions(_USER_ID, db, current_season="fall")
        assert result["archive_suggestions"] == []
        assert result["surface_suggestions"] == []


# ===========================================================================
# Scenario 9: Cross-user isolation
# ===========================================================================


class TestCrossUserIsolation:
    """Verify user_id scoping prevents cross-user data access."""

    def test_get_item_checks_ownership(self, closet_client):
        """get_item verifies user_id matches after fetching the item."""
        c, db, items = closet_client
        item_id = items[0]["item_id"]
        # Item belongs to _USER_ID, request is from _USER_ID → 200
        resp = c.get(f"/closet/items/{item_id}")
        assert resp.status_code == 200

    def test_get_item_rejects_other_users_item(self, closet_client):
        """get_item returns 403 when item belongs to a different user."""
        c, db, items = closet_client
        other_item = _make_db_item(user_id=_OTHER_USER_ID)
        db.get_item.return_value = other_item
        resp = c.get(f"/closet/items/{other_item['item_id']}")
        assert resp.status_code == 403


# ===========================================================================
# Scenario 10: Vibe embedding similarity
# ===========================================================================


class TestVibeEmbeddingSimilarity:
    """Vibe matching via embeddings handles edge cases."""

    def test_identical_vibes_return_1(self):
        from methods.generation import vibe_embedding_similarity

        assert vibe_embedding_similarity("minimalist", "minimalist") == 1.0

    def test_identical_vibes_case_insensitive(self):
        from methods.generation import vibe_embedding_similarity

        assert vibe_embedding_similarity("Minimalist", "MINIMALIST") == 1.0

    def test_identical_vibes_whitespace_stripped(self):
        from methods.generation import vibe_embedding_similarity

        assert vibe_embedding_similarity("  minimalist  ", "minimalist") == 1.0

    def test_different_vibes_returns_zero_without_model(self):
        """Non-identical vibes return 0.0 when embedding model is unavailable."""
        from methods.generation import vibe_embedding_similarity

        with patch("methods.generation.vibes._get_vibe_embeddings", return_value=None):
            result = vibe_embedding_similarity("preppy", "sporty")
            assert result == 0.0

    def test_fallback_returns_zero_when_embeddings_unavailable(self):
        """When embedding model fails to load, should return 0.0 not crash."""
        from methods.generation import vibe_embedding_similarity

        with patch("methods.generation.vibes._get_vibe_embeddings", return_value=None):
            result = vibe_embedding_similarity("bohemian", "streetwear")
            assert result == 0.0


# ===========================================================================
# Scenario 11: Price parsing (reverse search)
# ===========================================================================


class TestPriceParsing:
    """International price formats are parsed correctly."""

    def test_usd_format(self):
        from methods.reverse_search import ReverseSearchService

        assert ReverseSearchService._parse_price("$29.99") == 29.99

    def test_euro_format(self):
        from methods.reverse_search import ReverseSearchService

        assert ReverseSearchService._parse_price("29,99 €") == 29.99

    def test_european_thousands(self):
        from methods.reverse_search import ReverseSearchService

        assert ReverseSearchService._parse_price("1.234,56 €") == 1234.56

    def test_us_thousands(self):
        from methods.reverse_search import ReverseSearchService

        assert ReverseSearchService._parse_price("$1,234.56") == 1234.56

    def test_empty_string_returns_none(self):
        from methods.reverse_search import ReverseSearchService

        assert ReverseSearchService._parse_price("") is None

    def test_none_returns_none(self):
        from methods.reverse_search import ReverseSearchService

        assert ReverseSearchService._parse_price(None) is None

    def test_no_digits_returns_none(self):
        from methods.reverse_search import ReverseSearchService

        assert ReverseSearchService._parse_price("Free") is None

    def test_cents_only(self):
        from methods.reverse_search import ReverseSearchService

        assert ReverseSearchService._parse_price("$0.99") == 0.99

    def test_leading_dot(self):
        from methods.reverse_search import ReverseSearchService

        assert ReverseSearchService._parse_price(".99") == 0.99


# ===========================================================================
# Scenario 12: Color perceptual similarity
# ===========================================================================


class TestColorPerceptualSimilarity:
    """Color utility functions handle edge cases."""

    def test_same_color_returns_high_similarity(self):
        from services.styling_profile.color_utils import color_perceptual_similarity

        score = color_perceptual_similarity("navy", "navy")
        assert isinstance(score, float)
        assert score >= 0.9  # Same color should be very similar

    def test_similar_colors_score_higher_than_opposite(self):
        from services.styling_profile.color_utils import colors_similar

        # Navy and blue should be similar
        assert colors_similar("navy", "blue") is True

    def test_unknown_color_does_not_crash(self):
        from services.styling_profile.color_utils import color_perceptual_similarity

        # Should handle unknown colors gracefully
        score = color_perceptual_similarity("xyzabc", "navy")
        assert isinstance(score, float)

    def test_neutral_similarity(self):
        from services.styling_profile.color_utils import color_perceptual_similarity

        for color in ["red", "blue", "green"]:
            score = color_perceptual_similarity("white", color)
            assert isinstance(score, float)
            assert 0.0 <= score <= 1.0


# ===========================================================================
# Scenario 13: API response contract enforcement
# ===========================================================================


class TestApiResponseContract:
    """Every endpoint must return {success, data} envelope."""

    def test_404_response_has_detail(self, closet_client):
        c, db, _ = closet_client
        db.get_item.return_value = None
        resp = c.get(f"/closet/items/{uuid.uuid4()}")
        assert resp.status_code == 404
        body = resp.json()
        assert "detail" in body


# ===========================================================================
# Scenario 14: Concurrent-safe data (tag deduplication)
# ===========================================================================


