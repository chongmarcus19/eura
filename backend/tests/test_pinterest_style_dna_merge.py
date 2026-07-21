"""BUG 1 (data-loss) regression tests for PinterestSyncService._store_style_dna.

A `POST /pinterest/sync` used to FULL-REPLACE `user_style_dna.style_preferences`
and overwrite `color_preferences` with `{}`, destroying every coaching-learned
term the mart feed reads. The fix routes Pinterest through a NON-DESTRUCTIVE
deep-merge (`upsert_taste_extraction`) + a dual-write of the original Pinterest
keys (`update_style_preferences`), with the embedding/metadata write kept from
touching the JSONB.

These tests run entirely on in-memory fakes that mirror the REAL merge semantics
of `closet_db` / `api.models` (CI's Postgres runs no migrations, so DB
integration tests can't pass there — same discipline as tests/test_sim_profile.py).

The retention test is MUTATION-PROVEN: `test_replace_semantics_would_lose_terms`
exercises the OLD full-replace path on the same fakes and asserts the coaching
terms are destroyed — so the retention assertions genuinely discriminate.
"""

from __future__ import annotations

import numpy as np
import pytest

from services.pinterest import sync as sync_module
from services.pinterest.sync import PinterestSyncService
from services.storage.closet_db import ClosetDatabase

# --------------------------------------------------------------------------- #
# In-memory fakes mirroring the real merge semantics                          #
# --------------------------------------------------------------------------- #


def _blank_row(source: str | None = None) -> dict:
    return {
        "embedding": None,
        "style_preferences": {},
        "color_preferences": {},
        "dislikes_constraints": {},
        "source": source,
        "item_count": 0,
        "confidence": 0.0,
    }


class FakeDB:
    """Fakes the two non-destructive writers PinterestSyncService now calls on
    `self.db`, with the SAME deep/shallow merge semantics as `closet_db`."""

    def __init__(self):
        self.rows: dict[str, dict] = {}

    # Mirrors ClosetDatabase.upsert_taste_extraction (deep-merge, append to lists).
    # `source` is the taste-lifecycle provenance tier (services/taste/confidence.py).
    # Accepted and ignored here: these tests assert TERM merging, and the term_meta
    # sidecar it drives has its own coverage in test_taste_term_meta.py.
    def upsert_taste_extraction(
        self, user_id: str, extraction: dict, source: str | None = None, session: str | None = None
    ) -> bool:
        existed = user_id in self.rows
        row = self.rows.setdefault(user_id, _blank_row(source="conversation"))
        existing_style = dict(row["style_preferences"] or {})
        existing_color = dict(row["color_preferences"] or {})
        existing_dislikes = dict(row["dislikes_constraints"] or {})

        has_changes = False
        if "color_preferences" in extraction:
            merged_color = ClosetDatabase._deep_merge_taste(existing_color, extraction["color_preferences"])
            has_changes = True
        else:
            merged_color = existing_color
        if "dislikes_constraints" in extraction:
            merged_dislikes = ClosetDatabase._deep_merge_taste(existing_dislikes, extraction["dislikes_constraints"])
            has_changes = True
        else:
            merged_dislikes = existing_dislikes

        style_updates = {
            k: extraction[k]
            for k in (
                "silhouette_preferences",
                "formality_range",
                "style_notes",
                "fit_preference",
                "pattern_preferences",
                "material_preferences",
            )
            if k in extraction
        }
        if style_updates:
            merged_style = ClosetDatabase._deep_merge_taste(existing_style, style_updates)
            has_changes = True
        else:
            merged_style = existing_style

        if not has_changes:
            if not existed:
                self.rows.pop(user_id, None)  # don't leave an accidental blank row
            return False

        row["style_preferences"] = merged_style
        row["color_preferences"] = merged_color
        row["dislikes_constraints"] = merged_dislikes
        row["item_count"] = ClosetDatabase._count_taste_signals(merged_style, merged_color, merged_dislikes)
        row["confidence"] = min(1.0, (row["confidence"] or 0.0) + 0.1)
        return True

    # Mirrors ClosetDatabase.update_style_preferences (shallow `||` top-level merge).
    def update_style_preferences(self, user_id: str, updates: dict) -> bool:
        existed = user_id in self.rows
        row = self.rows.setdefault(user_id, _blank_row(source="manual"))
        row["style_preferences"] = {**(row["style_preferences"] or {}), **updates}
        return True


class FakeStyleDNAModel:
    """Mirrors api.models.StyleDNAModel over FakeDB.rows."""

    def __init__(self, db: FakeDB):
        self.db = db

    def get_style_dna(self, user_id: str):
        row = self.db.rows.get(user_id)
        if not row:
            return None
        return {
            "embedding": row["embedding"],
            "stylePreferences": row["style_preferences"] or {},
            "colorPreferences": row["color_preferences"] or {},
            "source": row["source"],
            "itemCount": row["item_count"] or 0,
        }

    def update_style_dna(
        self,
        user_id: str,
        embedding=None,
        style_preferences=None,
        color_preferences=None,
        source=None,
        item_count=None,
        cluster_count=None,
        confidence=None,
    ):
        existed = user_id in self.db.rows
        row = self.db.rows.setdefault(user_id, _blank_row())
        if embedding is not None:
            row["embedding"] = embedding
        if style_preferences is not None:
            row["style_preferences"] = style_preferences
        if color_preferences is not None:
            row["color_preferences"] = color_preferences
        if source is not None:
            row["source"] = source
        elif not existed:
            row["source"] = "manual"
        if item_count is not None:
            row["item_count"] = item_count
        if confidence is not None:
            row["confidence"] = confidence
        return {
            "userId": user_id,
            "embedding": row["embedding"],
            "stylePreferences": row["style_preferences"],
            "colorPreferences": row["color_preferences"],
            "source": row["source"],
            "itemCount": row["item_count"],
        }

    def merge_style_dna(self, user_id, new_embedding, new_preferences, new_item_count, source="pinterest"):
        current = self.get_style_dna(user_id)
        if not current or not current["embedding"]:
            return self.update_style_dna(
                user_id=user_id,
                embedding=new_embedding,
                style_preferences=new_preferences.get("style_preferences", {}),
                color_preferences=new_preferences.get("color_preferences", {}),
                source=source,
                item_count=new_item_count,
                confidence=min(1.0, new_item_count / 50.0),
            )
        cur_count = current["itemCount"] or 0
        total = cur_count + new_item_count
        cw = cur_count / total if total else 0
        nw = new_item_count / total if total else 1
        cur_emb = np.array(current["embedding"], dtype=float)
        new_emb = np.array(new_embedding, dtype=float)
        merged_emb = (cur_emb * cw + new_emb * nw).tolist()
        merged_style = {**current["stylePreferences"], **new_preferences.get("style_preferences", {})}
        merged_colors = {**current["colorPreferences"], **new_preferences.get("color_preferences", {})}
        return self.update_style_dna(
            user_id=user_id,
            embedding=merged_emb,
            style_preferences=merged_style,
            color_preferences=merged_colors,
            source="merged",
            item_count=total,
            confidence=min(1.0, total / 50.0),
        )


class _StubDialInitializer:
    @staticmethod
    def initialize_from_pinterest(preferences):
        return {}


class _StubUserModel:
    def __init__(self, db=None):
        pass

    def update_style_dials(self, user_id, dials, source=None):
        return True


# --------------------------------------------------------------------------- #
# Fixtures                                                                     #
# --------------------------------------------------------------------------- #

# A user who has COACHED: style/color/dislikes terms the mart feed reads.
COACHING_STYLE = {"silhouette_preferences": ["structured"], "material_preferences": ["wool"]}
COACHING_COLOR = {"gravitates_toward": ["charcoal", "forest green"]}
COACHING_DISLIKES = {"attributes": ["distressed"]}

# A fresh Pinterest extraction landing on top of that coaching state.
PINTEREST_PREFS = {
    "overall_style": "casual minimalist",
    "color_palette": ["navy"],
    "style_keywords": ["clean", "understated"],
    "preferred_fits": ["relaxed"],
    "patterns": ["solid"],
    "formality_range": "casual to smart-casual",
    "aesthetic_references": ["Japanese workwear"],
    "avoid": ["neon"],
}


@pytest.fixture
def patched_sync(monkeypatch):
    monkeypatch.setattr(sync_module, "StyleDNAModel", FakeStyleDNAModel)
    monkeypatch.setattr(sync_module, "UserModel", _StubUserModel)
    monkeypatch.setattr(sync_module, "DialInitializer", _StubDialInitializer)
    db = FakeDB()
    svc = PinterestSyncService(db=db)
    return svc, db


def _seed_coached(db: FakeDB, user_id: str):
    db.rows[user_id] = {
        "embedding": None,  # coaching never writes an embedding
        "style_preferences": dict(COACHING_STYLE),
        "color_preferences": dict(COACHING_COLOR),
        "dislikes_constraints": dict(COACHING_DISLIKES),
        "source": "conversation",
        "item_count": 4,
        "confidence": 0.5,
    }


# --------------------------------------------------------------------------- #
# BUG 1: retention across a Pinterest sync                                     #
# --------------------------------------------------------------------------- #


async def test_pinterest_sync_retains_coaching_terms(patched_sync):
    svc, db = patched_sync
    uid = "coached-user"
    _seed_coached(db, uid)

    await svc._store_style_dna(
        uid, np.array([0.1, 0.2, 0.3]), source="pinterest", pin_count=80, preferences=PINTEREST_PREFS
    )

    row = db.rows[uid]
    style = row["style_preferences"]
    color = row["color_preferences"]
    dislikes = row["dislikes_constraints"]

    # RETENTION — the whole point of BUG 1: coaching terms survive the sync.
    assert "structured" in style["silhouette_preferences"]  # coaching term kept
    assert style["material_preferences"] == ["wool"]  # untouched coaching lane
    assert set(color["gravitates_toward"]) >= {"charcoal", "forest green"}  # coaching colors kept
    assert "distressed" in dislikes["attributes"]  # coaching dislike kept

    # ADDITION — Pinterest terms folded in alongside, not on top of.
    assert "relaxed" in style["silhouette_preferences"]  # preferred_fits -> silhouette
    assert style["pattern_preferences"] == ["solid"]  # patterns -> pattern_preferences
    assert "navy" in color["gravitates_toward"]  # color_palette -> gravitates_toward
    assert "neon" in dislikes["attributes"]  # avoid -> dislikes.attributes
    assert style["formality_range"] == {"low": "casual", "high": "smart_casual"}


async def test_pinterest_sync_dual_writes_original_keys(patched_sync):
    # DUAL-WRITE: the coaching prompt (eura_coaching_system.py:1382-1386) renders
    # these original Pinterest keys — they must survive so its block isn't blank.
    svc, db = patched_sync
    uid = "coached-user"
    _seed_coached(db, uid)

    await svc._store_style_dna(
        uid, np.array([0.1, 0.2, 0.3]), source="pinterest", pin_count=80, preferences=PINTEREST_PREFS
    )

    style = db.rows[uid]["style_preferences"]
    assert style["overall_style"] == "casual minimalist"
    assert style["style_keywords"] == ["clean", "understated"]
    assert style["preferred_fits"] == ["relaxed"]
    assert style["aesthetic_references"] == ["Japanese workwear"]
    assert style["color_palette"] == ["navy"]
    # The STRING formality_range must NOT clobber the parsed dict.
    assert style["formality_range"] == {"low": "casual", "high": "smart_casual"}


async def test_pinterest_sync_writes_embedding_and_source(patched_sync):
    svc, db = patched_sync
    uid = "coached-user"
    _seed_coached(db, uid)

    await svc._store_style_dna(
        uid, np.array([0.4, 0.5, 0.6]), source="pinterest", pin_count=80, preferences=PINTEREST_PREFS
    )

    row = db.rows[uid]
    assert row["embedding"] == [0.4, 0.5, 0.6]  # embedding column retained; write path still exercised
    assert row["source"] == "pinterest"
    assert row["item_count"] == 80  # pin-based bookkeeping wins over the transient signal count


async def test_fresh_user_sync_creates_row(patched_sync):
    # No prior coaching: sync must still populate both the coaching lanes and the
    # original passthrough keys.
    svc, db = patched_sync
    uid = "new-user"

    await svc._store_style_dna(
        uid, np.array([1.0, 0.0, 0.0]), source="pinterest", pin_count=20, preferences=PINTEREST_PREFS
    )

    row = db.rows[uid]
    assert row["style_preferences"]["silhouette_preferences"] == ["relaxed"]
    assert row["color_preferences"]["gravitates_toward"] == ["navy"]
    assert row["style_preferences"]["overall_style"] == "casual minimalist"
    assert row["embedding"] == [1.0, 0.0, 0.0]
    assert row["source"] == "pinterest"


async def test_closet_user_preserves_weighted_embedding(patched_sync):
    # A closet/merged user with an existing embedding keeps the weighted-embedding
    # merge (not a replace) AND retains coaching terms.
    svc, db = patched_sync
    uid = "closet-user"
    db.rows[uid] = {
        "embedding": [0.0, 0.0, 1.0],
        "style_preferences": dict(COACHING_STYLE),
        "color_preferences": dict(COACHING_COLOR),
        "dislikes_constraints": dict(COACHING_DISLIKES),
        "source": "closet",
        "item_count": 20,
        "confidence": 0.4,
    }

    await svc._store_style_dna(
        uid, np.array([1.0, 0.0, 0.0]), source="pinterest", pin_count=20, preferences=PINTEREST_PREFS
    )

    row = db.rows[uid]
    # Weighted, not replaced: neither endpoint survives verbatim.
    assert row["embedding"] != [0.0, 0.0, 1.0]
    assert row["embedding"] != [1.0, 0.0, 0.0]
    assert row["source"] == "merged"
    # Coaching terms still retained via the deep-merge step.
    assert "structured" in row["style_preferences"]["silhouette_preferences"]
    assert "relaxed" in row["style_preferences"]["silhouette_preferences"]


# --------------------------------------------------------------------------- #
# Mutation proof: the OLD replace semantics DO lose data                       #
# --------------------------------------------------------------------------- #


def test_replace_semantics_would_lose_terms(patched_sync):
    """Documents the BUG 1 failure mode and proves the retention assertions
    discriminate: the OLD code path (full-replace via update_style_dna) destroys
    coaching terms on the very same fakes."""
    _svc, db = patched_sync
    uid = "coached-user"
    _seed_coached(db, uid)

    model = FakeStyleDNAModel(db)
    # This is what the pre-fix `else` branch did: full-replace style_preferences
    # and overwrite color_preferences with {}.
    model.update_style_dna(
        user_id=uid,
        embedding=[0.1, 0.2, 0.3],
        style_preferences=PINTEREST_PREFS,
        color_preferences={},
        source="pinterest",
        item_count=80,
    )

    style = db.rows[uid]["style_preferences"]
    color = db.rows[uid]["color_preferences"]
    # Coaching terms are GONE under replace semantics — the regression the fix prevents.
    assert "structured" not in style.get("silhouette_preferences", [])
    assert style.get("material_preferences") is None
    assert color == {}  # every learned gravitates_toward color wiped
