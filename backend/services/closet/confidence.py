"""Confidence assignment + read-time decay for internal-closet items.

Grounds the phrasing-tier confidences the coaching prompt keys on (root CLAUDE.md):
seen >= 0.85 (natural reference), bought 0.95 (full confidence), heard 0.6-0.8 (hedged).
`decay` is applied at READ time — there is no background job infrastructure, so an item's
effective confidence is recomputed from `last_referenced_at` when it's loaded, not mutated
on a schedule. Both functions are pure and deterministic.
"""

from __future__ import annotations

from datetime import datetime

# Phrasing-tier anchors (root CLAUDE.md "Phrasing discipline by confidence tier").
SEEN_BASE = 0.85
SEEN_MAX = 0.95
BOUGHT = 0.95
HEARD_DEFAULT = 0.6

# Read-time decay: linear loss per unreferenced day, floored so a stale-but-real item
# stays available for matching (never referenced proactively below ~0.5, per the tiers).
DECAY_PER_DAY = 0.01
DECAY_FLOOR = 0.3


def assign_confidence(*, source: str = "seen", clarity: float | None = None) -> float:
    """Initial confidence for a freshly ingested item.

    `clarity` (0..1, optional) nudges a SEEN item up from the base toward SEEN_MAX — e.g.
    a large, primary-segmentor (not fallback) crop reads more confidently than a small one.
    Bought/heard ignore clarity (their confidence is set by provenance, not image quality).
    """
    if source == "bought":
        return BOUGHT
    if source == "heard":
        return HEARD_DEFAULT
    base = SEEN_BASE
    if clarity is not None:
        c = max(0.0, min(1.0, clarity))
        base = SEEN_BASE + (SEEN_MAX - SEEN_BASE) * c
    return round(base, 4)


def decay(confidence: float, last_referenced_at: datetime | None, now: datetime) -> float:
    """Effective confidence at read time, decayed by days since last reference.

    Monotonic non-increasing in elapsed time, floored at DECAY_FLOOR. An item with no
    reference timestamp (never surfaced) is returned unchanged. A future `last_referenced_at`
    (clock skew) is clamped to zero elapsed.
    """
    if last_referenced_at is None:
        return confidence
    days = max(0.0, (now - last_referenced_at).total_seconds() / 86400.0)
    return round(max(DECAY_FLOOR, confidence - DECAY_PER_DAY * days), 4)
