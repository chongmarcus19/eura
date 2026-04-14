"""
User style anchor embedding.

The anchor is a 512-dim FashionCLIP vector that represents "what this user's
taste looks like." Candidate items (from closet, Mart, product_library) are
ranked by their similarity to this anchor.

Signal weighting (product decision — see memory + conversation with Wahab):
  Aesthetic picks are ALWAYS the dominant signal (aspirational — what they
  stated they want). Closet is meaningful but secondary (historical — what
  they already own). Pinterest pins are aspirational too.

Weighting by closet richness:
    closet_items    aesthetic   pinterest   closet
    0               75%         25%         —
    1-4             60%         25%         15%
    5-19            50%         25%         25%
    20+             45%         25%         30%

If Pinterest isn't connected, that 25% redistributes mostly to aesthetics
(~20%) and a little to closet (~5%). Aesthetic picks never zero out.

All signals are FashionCLIP vectors:
  - Aesthetic picks → generate_text_embedding(joined string)
  - Closet centroid → mean of closet_items.image_embedding
  - Pinterest centroid → mean of pinterest pin embeddings (when table exists;
    graceful fallback to no-op if not available)

The resulting anchor is normalized (unit length) so cosine similarity ==
inner product — matches the HNSW index op on both closet_items and
product_library.
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path

import numpy as np

backend_path = Path(__file__).parent.parent.parent
if str(backend_path) not in sys.path:
    sys.path.insert(0, str(backend_path))

from services.storage.closet_db import ClosetDatabase

logger = logging.getLogger(__name__)

EMBEDDING_DIM = 512


# Weighting table — keyed by closet item count, resolved by bucket lookup.
# Always sums to 1.0. Pinterest weight is redistributed when absent.
_WEIGHTS_WITH_PINTEREST = [
    # (min_items, max_items, aesthetic_w, pinterest_w, closet_w)
    (0, 0, 0.75, 0.25, 0.00),
    (1, 4, 0.60, 0.25, 0.15),
    (5, 19, 0.50, 0.25, 0.25),
    (20, 10_000, 0.45, 0.25, 0.30),
]
_WEIGHTS_NO_PINTEREST = [
    (0, 0, 1.00, 0.00, 0.00),
    (1, 4, 0.80, 0.00, 0.20),
    (5, 19, 0.70, 0.00, 0.30),
    (20, 10_000, 0.60, 0.00, 0.40),
]


def _resolve_weights(closet_count: int, has_pinterest: bool) -> tuple[float, float, float]:
    """Pick (aesthetic_w, pinterest_w, closet_w) from the bucket tables above."""
    table = _WEIGHTS_WITH_PINTEREST if has_pinterest else _WEIGHTS_NO_PINTEREST
    for lo, hi, aw, pw, cw in table:
        if lo <= closet_count <= hi:
            return aw, pw, cw
    return table[-1][2:5]  # fall through to max bucket


def _aesthetic_signal_text(aesthetics: list[str], palette: dict | None) -> str:
    """Build the text query that represents user's stated style direction."""
    parts: list[str] = []

    if aesthetics:
        parts.append(", ".join(aesthetics))

    if palette:
        best_colors = palette.get("best_colors") or []
        if best_colors:
            parts.append(", ".join(best_colors[:4]))
        if palette.get("season"):
            parts.append(palette["season"].lower())

    # Fallback so FashionCLIP gets something useful even if signals are thin.
    return ", ".join(parts) if parts else "versatile fashion style"


def _aesthetic_embedding(aesthetics: list[str], palette: dict | None) -> np.ndarray:
    """Text embedding of the user's stated aesthetic + palette."""
    from services.computer_vision.fashion_clip import generate_text_embedding

    text = _aesthetic_signal_text(aesthetics, palette)
    return generate_text_embedding(text)


def _closet_centroid(user_id: str, db: ClosetDatabase) -> tuple[np.ndarray | None, int]:
    """
    Average embedding across user's ACTIVE closet items.
    Returns (centroid or None, item_count).
    """
    with db.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT image_embedding
            FROM closet_items
            WHERE user_id = %s
              AND lifecycle_state = 'ACTIVE'
              AND image_embedding IS NOT NULL
            """,
            (user_id,),
        )
        rows = cursor.fetchall()

    if not rows:
        return None, 0

    vecs: list[np.ndarray] = []
    for row in rows:
        emb = row["image_embedding"]
        if emb is None:
            continue
        # psycopg2 + pgvector returns as string "[0.1, 0.2, ...]" or list depending on adapter.
        # Be defensive.
        if isinstance(emb, str):
            import json

            try:
                emb = json.loads(emb)
            except (json.JSONDecodeError, ValueError):
                continue
        vecs.append(np.asarray(emb, dtype=np.float32))

    if not vecs:
        return None, 0

    centroid = np.mean(vecs, axis=0)
    centroid = centroid / (np.linalg.norm(centroid) + 1e-9)
    return centroid, len(vecs)


def _pinterest_centroid(user_id: str, db: ClosetDatabase) -> np.ndarray | None:
    """
    Mean embedding across user's Pinterest pins — if the pinterest pins
    table exists AND has rows for this user AND they have embeddings.

    The existing pinterest_taste_profile migration (003_pinterest_taste_profile.sql)
    may or may not include pin-level embeddings in the current schema. This
    function probes defensively and returns None if anything is missing.
    The anchor weighting table handles None gracefully.
    """
    try:
        with db.get_connection() as conn:
            cursor = conn.cursor()
            # Probe: does a pinterest embeddings table/column exist?
            cursor.execute(
                """
                SELECT table_name, column_name
                FROM information_schema.columns
                WHERE column_name LIKE '%embedding%'
                  AND table_name LIKE '%pinterest%'
                LIMIT 5
                """
            )
            candidates = cursor.fetchall()
            if not candidates:
                return None

            # Use the first match heuristically. If the schema evolves, this
            # function should be updated to hit the right table.
            table = candidates[0]["table_name"]
            col = candidates[0]["column_name"]

            cursor.execute(
                f"SELECT {col} FROM {table} WHERE user_id = %s AND {col} IS NOT NULL LIMIT 200",
                (user_id,),
            )
            rows = cursor.fetchall()
    except Exception as e:
        logger.debug(f"pinterest centroid probe failed: {e}")
        return None

    if not rows:
        return None

    vecs: list[np.ndarray] = []
    for row in rows:
        emb = row[col]
        if emb is None:
            continue
        if isinstance(emb, str):
            import json

            try:
                emb = json.loads(emb)
            except (json.JSONDecodeError, ValueError):
                continue
        vecs.append(np.asarray(emb, dtype=np.float32))

    if not vecs:
        return None

    centroid = np.mean(vecs, axis=0)
    centroid = centroid / (np.linalg.norm(centroid) + 1e-9)
    return centroid


def build_user_style_anchor(
    db: ClosetDatabase,
    user_id: str,
    aesthetics: list[str] | None = None,
    palette: dict | None = None,
) -> np.ndarray:
    """
    Produce a single 512-dim unit vector representing the user's style.

    Args:
        user_id: UUID string
        aesthetics: optional override (e.g., from bridge flow where frontend
            passes aesthetic picks directly). If None, tries to load from
            user_style_dna.style_preferences.
        palette: optional override. If None, tries to load from users.color_palette.

    Returns:
        np.ndarray of shape (512,), unit-normalized for cosine similarity.
    """
    # Load from DB if not passed explicitly
    if aesthetics is None or palette is None:
        with db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT color_palette FROM users WHERE user_id = %s",
                (user_id,),
            )
            u = cursor.fetchone()
            if u and palette is None:
                palette = u.get("color_palette") or {}

        # Aesthetics: check user_style_dna
        if aesthetics is None:
            prefs = db.get_user_style_preferences(user_id)
            if prefs:
                style_prefs = prefs.get("style_preferences") or {}
                aesthetics = style_prefs.get("aesthetic_references") or style_prefs.get("aesthetics") or []
            else:
                aesthetics = []

    aesthetics = aesthetics or []
    palette = palette or {}

    # Gather signals
    aesthetic_vec = _aesthetic_embedding(aesthetics, palette)
    aesthetic_vec = aesthetic_vec / (np.linalg.norm(aesthetic_vec) + 1e-9)

    closet_vec, closet_count = _closet_centroid(user_id, db)
    pinterest_vec = _pinterest_centroid(user_id, db)

    aw, pw, cw = _resolve_weights(closet_count, pinterest_vec is not None)

    # Combine — only include signals that are actually present
    parts: list[tuple[float, np.ndarray]] = [(aw, aesthetic_vec)]
    if pinterest_vec is not None:
        parts.append((pw, pinterest_vec))
    if closet_vec is not None and cw > 0:
        parts.append((cw, closet_vec))

    # Renormalize weights in case some signals are absent (shouldn't happen with
    # the lookup tables, but be safe)
    total_w = sum(w for w, _ in parts)
    if total_w <= 0:
        # Pure fallback — aesthetic-only, already normalized
        return aesthetic_vec

    anchor = np.zeros(EMBEDDING_DIM, dtype=np.float32)
    for w, v in parts:
        anchor += (w / total_w) * v

    # Unit-normalize so cosine == inner product
    anchor = anchor / (np.linalg.norm(anchor) + 1e-9)
    return anchor
