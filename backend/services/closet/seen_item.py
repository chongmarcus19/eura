"""SeenItem — the DB-shaped carrier for one segmented wardrobe item.

`SeenItem` is the persistence-shaped struct that `extract_seen_items` produces and the
founder-lane adapter writes to `closet_items`. It is deliberately distinct from
`services.computer_vision.clothing_segmentor_fashn.ExtractedItem` (the in-flight CV struct
that carries numpy masks/cutouts): SeenItem holds only serializable, column-mapped values
(embeddings as `list[float]`, no numpy), so every top-level field maps 1:1 to a real (or
D1-added) `closet_items` column. The `test_seen_item_contract` test enforces that mapping so
the column-drift that broke `cv_gate.py` (and the live `handlers/__init__.py:31` select)
cannot recur silently.

Column mapping (post-D1, board #264/#266):
  item_id, user_id, name (reused as description), category, subcategory, color, brand,
  layer_position, lifecycle_state, image_embedding, text_embedding, semantic_data — EXISTING.
  source, confidence, last_referenced_at, image_url, display_image_url — D1 ADD-ONLY ALTERs.
Deferred (looks-integration): an outfit-role column (V1 reuses layer_position) and color[]
(V1 keeps scalar color). image_type / is_jewelry / capture provenance live INSIDE semantic_data
(JSONB), not as top-level columns.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

# FashionCLIP embedding dimension. The closet_items vector columns are vector(512);
# the contract test asserts SeenItem's embeddings match.
EMBED_DIM = 512

# closet_items.source discriminator (D1 CHECK). "seen" = this pipeline; "bought" =
# mart purchase; "heard" = conversational promotion (Marcus-lane, image_embedding NULL).
SOURCES = frozenset({"seen", "bought", "heard"})

# GPT-4V capture-type enum owned by the Segmenter's router (image_processing.py:180/194/198).
# Jewelry is an ORTHOGONAL content flag (routes to CLIPSeg), not a fourth image type — so it
# lives as semantic_data["is_jewelry"], not in IMAGE_TYPES.
IMAGE_TYPES = frozenset({"worn", "handheld", "laid_flat"})

# The columns the D1 migration adds (add-only ALTERs). The contract test scans
# schema.sql + migrations/*.sql and falls back to this list before the migration lands.
# Names are canonical per #266 (last_referenced_at, both url columns).
D1_ADDED_COLUMNS = ("source", "confidence", "last_referenced_at", "image_url", "display_image_url")


@dataclass
class SeenItem:
    """One wardrobe item extracted from a camera frame, shaped 1:1 to closet_items.

    Every field name equals its closet_items column name. Embeddings are plain
    `list[float]` (never numpy) so the struct is JSON/DB-serializable. `item_id` is None
    until the DB assigns it; `user_id` is threaded from the capture context.
    """

    # Identity (existing columns)
    item_id: str | None = None
    user_id: str | None = None

    # Descriptive (existing columns; `name` reused as description per D1)
    name: str | None = None
    category: str | None = None
    subcategory: str | None = None
    color: str | None = None
    brand: str | None = None
    layer_position: str | None = None

    # Source + confidence (D1 ADD-ONLY)
    source: str = "seen"
    confidence: float | None = None

    # Embeddings (existing vector(512) columns). Seen rows populate image_embedding;
    # heard rows (Marcus-lane) leave it None and populate text_embedding only.
    image_embedding: list[float] | None = None
    text_embedding: list[float] | None = None

    # Imagery (D1 ADD-ONLY, nullable — S3 write is founder-lane; None offline)
    image_url: str | None = None
    display_image_url: str | None = None

    # Lifecycle (existing) + last-reference (D1 ADD-ONLY, read-time decay input)
    lifecycle_state: str = "ACTIVE"
    last_referenced_at: datetime | None = None

    # Free-form provenance (existing JSONB column): image_type, is_jewelry, vision block, etc.
    semantic_data: dict = field(default_factory=dict)
