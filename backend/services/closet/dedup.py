"""Two-band image dedup for seen items.

When a newly seen item is ingested, decide whether it is the SAME physical item as one
already in the closet (merge / boost confidence), an AMBIGUOUS near-match (keep both, flag
for review), or genuinely NEW. Three bands over FashionCLIP image-embedding cosine:

    sim >= 0.94         -> Merge      (same item, different lighting/angle)
    0.85 <= sim < 0.94  -> Ambiguous  (similar-but-maybe-different; e.g. a colorway pair)
    sim <  0.85         -> New

The bands mirror the existing precedent `methods/retrieval.check_duplicate_item` (0.94) and
its docstring ("<0.85 = too loose, flags similar-but-different"), plus the REST direct-add
~0.85 check (`api/routes/closet.py`). BAND VALUES ARE PROVISIONAL on synthetic fixtures —
hand-authored vectors only prove the band arithmetic; the honest cut-points for real
colorway pairs come from D6 fixtures recorded through the live segmentor (see the harness
grader's `provisional` marking). Similarity reuses `services.compatibility._cosine`
(L2-normalized, zero-vector-safe) so we don't drift from the rest of the codebase.

Dedup runs on `image_embedding` ONLY: heard rows (image_embedding None, per D1) are invisible
to it by construction, so text-only promotions never contaminate the image bands.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from services.closet.seen_item import SeenItem
from services.compatibility import _cosine

MERGE_AT = 0.94
AMBIGUOUS_AT = 0.85


@dataclass
class Merge:
    """`new` is the same physical item as `target` (similarity >= merge band)."""

    target: SeenItem
    similarity: float


@dataclass
class Ambiguous:
    """`new` is a near-match to one or more items — keep both, flag for review.

    `candidates` are (item, similarity) in the ambiguous band, most-similar first.
    """

    candidates: list[tuple[SeenItem, float]] = field(default_factory=list)


@dataclass
class New:
    """`new` matches nothing above the ambiguous band — a genuinely new item."""


DedupResult = Merge | Ambiguous | New


def dedup(
    new: SeenItem,
    existing: list[SeenItem],
    *,
    merge_at: float = MERGE_AT,
    ambiguous_at: float = AMBIGUOUS_AT,
    cosine_fn=_cosine,
) -> DedupResult:
    """Classify `new` against `existing` by image-embedding cosine into Merge/Ambiguous/New.

    `new` with no image_embedding (e.g. a heard promotion) is always New — there's nothing to
    match on. `existing` rows with no image_embedding are skipped (heard rows are invisible to
    image dedup). Ties resolve to the most-similar existing item.
    """
    if new.image_embedding is None:
        return New()

    scored: list[tuple[SeenItem, float]] = []
    for item in existing:
        if item.image_embedding is None:
            continue  # heard rows carry no image vector — invisible to image dedup (D1)
        sim = cosine_fn(new.image_embedding, item.image_embedding)
        scored.append((item, sim))

    if not scored:
        return New()

    scored.sort(key=lambda pair: pair[1], reverse=True)
    top_item, top_sim = scored[0]

    if top_sim >= merge_at:
        return Merge(target=top_item, similarity=top_sim)

    ambiguous = [(item, sim) for item, sim in scored if sim >= ambiguous_at]
    if ambiguous:
        return Ambiguous(candidates=ambiguous)

    return New()
