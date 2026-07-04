"""SeenItem -> closet_items persistence orchestration (the dedup-on-add decision).

Pure and injectable, like the rest of services/closet: the DB read/write are INJECTED as
`insert_fn` / `touch_fn`, so this module never imports closet_db and stays unit-testable
offline. The founder wires the seams to `closet_db.add_seen_item` (+ a last_referenced_at bump).

Per the two-band dedup (dedup.py):
    Merge   (sim >= 0.94)      -> do NOT insert a duplicate; bump the existing item's recency.
    Ambiguous (0.85 <= sim<.94)-> insert, but FLAG it (a near-match is kept for later review,
                                  never silently merged away nor silently dropped).
    New     (sim < 0.85 / no image vector) -> insert.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from services.closet.dedup import Ambiguous, Merge, dedup
from services.closet.seen_item import SeenItem

# SeenItem fields that map 1:1 to closet_db.add_seen_item(**kwargs). This is the single place
# the field->column correspondence lives; test_closet_persist guards it against both SeenItem
# and add_seen_item's real signature so the two can't drift apart.
ROW_FIELDS = (
    "item_id",
    "user_id",
    "name",
    "category",
    "subcategory",
    "color",
    "brand",
    "layer_position",
    "source",
    "confidence",
    "image_embedding",
    "text_embedding",
    "image_url",
    "display_image_url",
    "lifecycle_state",
    "last_referenced_at",
    "semantic_data",
)


def to_add_seen_item_kwargs(item: SeenItem) -> dict:
    """Map a SeenItem to the kwargs closet_db.add_seen_item expects."""
    return {name: getattr(item, name) for name in ROW_FIELDS}


@dataclass
class PersistResult:
    """What persist_seen_item did. `action` is the source of truth; the rest is context."""

    action: str  # "inserted" | "inserted_ambiguous" | "merged"
    item_id: str | None = None  # the new row id, when inserted
    target: SeenItem | None = None  # the existing item matched, when merged
    similarity: float | None = None  # top cosine, when merged
    candidates: list = field(default_factory=list)  # (item, sim) pairs, when ambiguous

    @property
    def inserted(self) -> bool:
        return self.action in ("inserted", "inserted_ambiguous")


def persist_seen_item(
    item: SeenItem,
    existing: list[SeenItem],
    *,
    insert_fn,
    touch_fn=None,
    now: datetime | None = None,
    merge_at: float = 0.94,
    ambiguous_at: float = 0.85,
) -> PersistResult:
    """Dedup `item` against `existing`, then insert-or-skip through the injected seams.

    Args:
        item: the newly extracted SeenItem.
        existing: the user's current closet items (with image_embedding for image dedup).
        insert_fn: insert_fn(item) -> item_id. Persists a new row (e.g. closet_db.add_seen_item).
        touch_fn: touch_fn(target, now) -> None. Bumps an existing item's last_referenced_at on
            merge. Optional — when None, a merge simply skips the insert.
        now: timestamp handed to touch_fn (kept as a param so callers stay deterministic/testable).
        merge_at / ambiguous_at: dedup band cut-points (provisional until real D6 fixtures).

    Returns:
        PersistResult describing the action taken.
    """
    decision = dedup(item, existing, merge_at=merge_at, ambiguous_at=ambiguous_at)

    if isinstance(decision, Merge):
        if touch_fn is not None:
            touch_fn(decision.target, now)
        return PersistResult(action="merged", target=decision.target, similarity=decision.similarity)

    if isinstance(decision, Ambiguous):
        new_id = insert_fn(item)
        return PersistResult(action="inserted_ambiguous", item_id=new_id, candidates=decision.candidates)

    new_id = insert_fn(item)
    return PersistResult(action="inserted", item_id=new_id)
