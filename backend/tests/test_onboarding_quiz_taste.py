"""Onboarding taste ingestion (eura-board #42->#43).

Covers the three coordinated changes that make a fully-onboarded-but-not-yet-
coached user non-blank:

  HALF 1 — the quiz normalizer maps quiz answers into the canonical coaching
           lanes, and the deep-merge allowlist now carries aesthetic_references
           so a quiz re-submit APPENDS rather than clobbers.
  HALF 2 — the deterministic taste_identity seed writes at 0.50 (the coaching
           inclusion threshold), self-heals under the confidence-monotonic
           upsert, and a re-submit does not clobber a real coaching identity.

The merge-semantics tests drive the REAL `ClosetDatabase` methods against a fake
connection (same discipline as tests/test_taste_identity.py) — CI's Postgres runs
no migrations, so this exercises the actual merge code without a live DB.
"""

from __future__ import annotations

import sys
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import MagicMock

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.onboarding.quiz_taste import (
    ONBOARDING_SEED_CONFIDENCE,
    normalize_quiz_preferences,
    synthesize_onboarding_anchor,
)

# --------------------------------------------------------------------------- #
# HALF 1 — quiz normalizer (pure)                                             #
# --------------------------------------------------------------------------- #


def test_normalize_maps_each_lane():
    out = normalize_quiz_preferences(
        preferred_styles=["old money", "streetwear"],
        favorite_colors=["navy", "olive"],
        avoid_colors=["neon"],
    )
    assert out["aesthetic_references"] == ["old money", "streetwear"]
    assert out["color_preferences"]["gravitates_toward"] == ["navy", "olive"]
    # avoidColors land in BOTH homes (two distinct readers).
    assert out["color_preferences"]["avoids"] == ["neon"]
    assert out["dislikes_constraints"]["attributes"] == ["neon"]


def test_normalize_dedups_case_insensitively():
    out = normalize_quiz_preferences(preferred_styles=["Old Money", "old money", "OLD MONEY"])
    assert out["aesthetic_references"] == ["Old Money"]  # first-seen casing wins


def test_normalize_empty_and_blank_inputs_yield_nothing():
    assert normalize_quiz_preferences() == {}
    assert normalize_quiz_preferences(preferred_styles=[], favorite_colors=None, avoid_colors=["", "  "]) == {}


def test_normalize_partial_inputs():
    # Only styles -> only aesthetic_references; no color/dislikes keys.
    out = normalize_quiz_preferences(preferred_styles=["minimalist"])
    assert out == {"aesthetic_references": ["minimalist"]}
    # Only favorite colors -> only gravitates_toward.
    out2 = normalize_quiz_preferences(favorite_colors=["camel"])
    assert out2 == {"color_preferences": {"gravitates_toward": ["camel"]}}


def test_more_than_three_styles_are_preserved_for_profile_consumers():
    styles = ["minimalist", "classic", "streetwear", "bohemian", "preppy", "edgy"]

    out = normalize_quiz_preferences(preferred_styles=styles)

    # Coaching and Mart receive every explicit selection. Only the compact
    # synthesized anchor below is capped, independently, to keep it readable.
    assert out["aesthetic_references"] == styles
    seed = synthesize_onboarding_anchor(preferred_styles=styles)
    assert "edgy" not in seed["synthesized_anchor"]
    assert all(style in seed["synthesized_anchor"] for style in styles[:5])


def test_bodytype_lifestyle_are_not_plumbed():
    # The normalizer takes no bodyType/lifestyle args at all — they're deferred by design.
    import inspect

    params = set(inspect.signature(normalize_quiz_preferences).parameters)
    assert params == {"preferred_styles", "favorite_colors", "avoid_colors"}


# --------------------------------------------------------------------------- #
# HALF 2 — deterministic anchor (pure)                                        #
# --------------------------------------------------------------------------- #


def test_anchor_from_both_signals():
    seed = synthesize_onboarding_anchor(
        overall_style="Japanese minimal with relaxed tailoring",
        preferred_styles=["old money", "streetwear"],
    )
    assert seed["synthesized_anchor"] == "Japanese minimal with relaxed tailoring — leans old money and streetwear"
    assert seed["confidence"] == ONBOARDING_SEED_CONFIDENCE == 0.50
    assert seed["set_at_session"] == 0
    assert seed["user_phrasing"] == []


def test_anchor_from_styles_only_uses_oxford_join():
    seed = synthesize_onboarding_anchor(preferred_styles=["minimalist", "grunge", "prep"])
    assert seed["synthesized_anchor"] == "Leans minimalist, grunge, and prep"


def test_anchor_from_overall_only():
    seed = synthesize_onboarding_anchor(overall_style="quiet luxury")
    assert seed["synthesized_anchor"] == "quiet luxury"


def test_anchor_absent_both_writes_nothing():
    assert synthesize_onboarding_anchor() is None
    assert synthesize_onboarding_anchor(overall_style="   ", preferred_styles=[]) is None


def test_anchor_always_has_synthesized_anchor_so_upsert_accepts_it():
    # upsert_taste_identity REFUSES a new identity without a synthesized_anchor
    # (closet_db.py storage invariant). Every non-None seed must carry one.
    for seed in (
        synthesize_onboarding_anchor(overall_style="x"),
        synthesize_onboarding_anchor(preferred_styles=["y"]),
        synthesize_onboarding_anchor(overall_style="x", preferred_styles=["y"]),
    ):
        assert seed and seed["synthesized_anchor"].strip()


# --------------------------------------------------------------------------- #
# HALF 1 — aesthetic_references survives the REAL deep-merge (no clobber)      #
# HALF 2 — the 0.50 seed self-heals via the REAL confidence-monotonic upsert   #
# --------------------------------------------------------------------------- #


def _mk_db(existing_row):
    """Real ClosetDatabase over a fake connection (mirrors test_taste_identity).

    `existing_row` is the dict returned by SELECT ... FOR UPDATE (or None). All
    INSERT/UPDATE param tuples are captured so the merged payload can be asserted.
    """
    from services.storage.closet_db import ClosetDatabase

    captured = {}
    cursor = MagicMock()
    cursor.fetchone.return_value = existing_row
    cursor.rowcount = 1

    def _execute(sql, params):
        head = sql.strip().split()[0].upper()
        captured.setdefault(head, []).append(params)

    cursor.execute.side_effect = _execute
    conn = MagicMock()
    conn.cursor.return_value = cursor

    @contextmanager
    def _fake_ctx():
        yield conn

    db = ClosetDatabase.__new__(ClosetDatabase)
    db.get_connection = _fake_ctx
    return db, captured


def _unwrap(v):
    """psycopg2.extras.Json wraps the dict in .adapted — unwrap for asserts."""
    return v.adapted if hasattr(v, "adapted") else v


def test_aesthetic_references_survives_deep_merge_and_appends():
    # Existing style_preferences already has a Pinterest aesthetic_reference. A quiz submit
    # that adds another must APPEND (deep-merge), never clobber — proving the allowlist fix.
    existing = {
        "style_preferences": {"aesthetic_references": ["90s hip-hop"], "overall_style": "streetwear"},
        "color_preferences": {},
        "dislikes_constraints": {},
    }
    db, captured = _mk_db(existing)
    quiz = normalize_quiz_preferences(preferred_styles=["old money"])
    db.upsert_taste_extraction("u1", quiz)

    insert_params = captured["INSERT"][0]
    merged_style = _unwrap(insert_params[1])  # style_preferences is the 2nd INSERT param
    assert merged_style["aesthetic_references"] == ["90s hip-hop", "old money"]  # appended
    assert merged_style["overall_style"] == "streetwear"  # untouched — NO clobber


def test_quiz_resubmit_does_not_clobber_pinterest_color_or_style():
    # Full onboarded state: Pinterest already wrote gravitates_toward + aesthetic_references.
    existing = {
        "style_preferences": {"aesthetic_references": ["ivy"], "silhouette_preferences": ["relaxed"]},
        "color_preferences": {"gravitates_toward": ["navy"]},
        "dislikes_constraints": {},
    }
    db, captured = _mk_db(existing)
    quiz = normalize_quiz_preferences(preferred_styles=["prep"], favorite_colors=["olive"], avoid_colors=["neon"])
    db.upsert_taste_extraction("u1", quiz)

    p = captured["INSERT"][0]
    merged_style = _unwrap(p[1])
    merged_color = _unwrap(p[2])
    merged_dislikes = _unwrap(p[3])
    assert merged_style["aesthetic_references"] == ["ivy", "prep"]  # appended, ivy kept
    assert merged_style["silhouette_preferences"] == ["relaxed"]  # unrelated lane intact
    assert merged_color["gravitates_toward"] == ["navy", "olive"]  # appended, navy kept
    assert merged_dislikes["attributes"] == ["neon"]


def test_seed_writes_when_no_existing_identity():
    db, captured = _mk_db(None)  # no users.taste_identity yet
    seed = synthesize_onboarding_anchor(overall_style="quiet luxury")
    wrote = db.upsert_taste_identity("u1", seed)
    assert wrote is True
    payload = _unwrap(captured["UPDATE"][0][0])
    assert payload["synthesized_anchor"] == "quiet luxury"
    assert payload["confidence"] == 0.50


def test_seed_does_not_downgrade_a_real_coaching_identity():
    # A real coaching session already landed a 0.65 identity. Re-running onboarding (0.50 seed)
    # must NOT overwrite it — the confidence-monotonic upsert keeps the stronger anchor.
    existing = {
        "taste_identity": {
            "synthesized_anchor": "coaching-derived direction",
            "confidence": 0.65,
            "set_at_session": 2,
        }
    }
    db, captured = _mk_db(existing)
    seed = synthesize_onboarding_anchor(overall_style="onboarding phrase")
    db.upsert_taste_identity("u1", seed)
    payload = _unwrap(captured["UPDATE"][0][0])
    assert payload["synthesized_anchor"] == "coaching-derived direction"  # kept
    assert payload["confidence"] == 0.65


def test_real_coaching_identity_supersedes_the_050_seed():
    # The self-heal direction: seed sits at 0.50, then a 0.65 coaching extraction overwrites it.
    existing = {"taste_identity": {"synthesized_anchor": "onboarding seed", "confidence": 0.50, "set_at_session": 0}}
    db, captured = _mk_db(existing)
    db.upsert_taste_identity(
        "u1",
        {
            "synthesized_anchor": "coaching direction",
            "practical": "p",
            "aspirational": "a",
            "emotional": "e",
            "confidence": 0.65,
            "set_at_session": 1,
            "user_phrasing": ["I like clean lines"],
        },
    )
    payload = _unwrap(captured["UPDATE"][0][0])
    assert payload["synthesized_anchor"] == "coaching direction"
    assert payload["confidence"] == 0.65


# --------------------------------------------------------------------------- #
# The route orchestration — PUT /user/style-profile drives BOTH writes         #
# --------------------------------------------------------------------------- #


class _FakeQuizDB:
    """Records the two writers the quiz route now calls, and serves the existing
    style_preferences the anchor derivation reads."""

    def __init__(self, existing_style_preferences=None):
        self.extraction_calls: list[tuple] = []
        self.extraction_sources: list[str | None] = []
        self.identity_calls: list[tuple] = []
        self.version_bumps: list[str] = []
        self._existing = {"style_preferences": existing_style_preferences or {}}

    def upsert_taste_extraction(self, user_id, extraction, source=None, session=None):
        # `source` = taste-lifecycle provenance tier; the quiz route declares
        # "onboarding_quiz". Recorded so the route's declaration stays assertable.
        self.extraction_calls.append((user_id, extraction))
        self.extraction_sources.append(source)
        return True

    def get_user_style_preferences(self, user_id):
        return self._existing

    def upsert_taste_identity(self, user_id, seed):
        self.identity_calls.append((user_id, seed))
        return True

    def bump_mart_profile_version(self, user_id):
        self.version_bumps.append(user_id)
        return True


def test_style_profile_route_writes_deep_merge_and_seed(monkeypatch):
    # Drive the ACTUAL endpoint function: it must (1) route the normalized quiz
    # through the deep-merge writer (NOT the old wholesale replace) and (2) seed a
    # 0.50 taste_identity from Pinterest overall_style + the quiz's preferredStyles.
    import asyncio

    from api.routes import user as user_route
    from api.schemas import UpdateStyleProfileRequest

    fake = _FakeQuizDB(existing_style_preferences={"overall_style": "quiet luxury"})
    monkeypatch.setattr(user_route, "db", fake)

    req = UpdateStyleProfileRequest(
        favoriteColors=["navy"], preferredStyles=["old money"], avoidColors=["neon"], bodyType="athletic"
    )
    resp = asyncio.run(user_route.update_style_profile(req, {"user_id": "u1", "email": "x@y.com"}))

    assert resp["success"] is True
    assert resp["data"]["preferredStyles"] == ["old money"]  # echo shape preserved for the client

    # (1) deep-merge write with the normalized coaching-lane payload
    assert len(fake.extraction_calls) == 1
    _, extraction = fake.extraction_calls[0]
    assert extraction["aesthetic_references"] == ["old money"]
    assert extraction["color_preferences"]["gravitates_toward"] == ["navy"]
    assert extraction["dislikes_constraints"]["attributes"] == ["neon"]

    # (2) taste_identity seed synthesized from overall_style + preferredStyles at 0.50
    assert len(fake.identity_calls) == 1
    _, seed = fake.identity_calls[0]
    assert seed["confidence"] == 0.50
    assert "quiet luxury" in seed["synthesized_anchor"] and "old money" in seed["synthesized_anchor"]
    assert fake.version_bumps == ["u1"]


def test_style_profile_route_empty_quiz_writes_nothing(monkeypatch):
    # No style/color signals and no prior overall_style -> neither writer fires.
    import asyncio

    from api.routes import user as user_route
    from api.schemas import UpdateStyleProfileRequest

    fake = _FakeQuizDB()
    monkeypatch.setattr(user_route, "db", fake)

    req = UpdateStyleProfileRequest(favoriteColors=[], preferredStyles=[], avoidColors=[])
    resp = asyncio.run(user_route.update_style_profile(req, {"user_id": "u1", "email": "x@y.com"}))

    assert resp["success"] is True
    assert fake.extraction_calls == []
    assert fake.identity_calls == []  # no overall_style + no preferredStyles -> None seed
    assert fake.version_bumps == ["u1"]  # an intentional zero-pick profile still settled


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-v"]))
