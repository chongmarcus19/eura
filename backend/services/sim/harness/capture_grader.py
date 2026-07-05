"""Capture grader — scores the seen-capture stage on deterministic axes (plan §5.1).

House rule (inherited from grader.py / closet harness): only judgment uses an LLM; everything a
regex/lookup can grade, it grades. Every axis here is pure + offline. Axes:

  1. capture_coverage      — expected sourcer tags matched by a captured row (precision on the
                             tagged item; extras aren't penalized — tags are a LOWER bound).
                             Untagged (Mode A no-sidecar) frames read N/A, other axes still grade.
  2. attribute_completeness— % captured rows with non-null color / subcategory / name, per-route.
                             (This axis IS parked-decision (ii); it also sizes the feed's owns-
                             fallback rate.)
  3. dedup_correctness      — inserts vs merges across the batch (PROVISIONAL on synthetic vectors).
  4. tier_integrity         — every seen row landed at confidence >=0.85 with source='seen'.
  5. ingest_loss            — extract_item_failures + photo failures (the fire-and-forget loss).

The optional LLM-vision spot-check (flag-triggered) is INJECTED + off by default (offline).
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Any

from services.closet.confidence import SEEN_BASE, SEEN_MAX

# Two axes whose numbers are only meaningful on REAL fixtures (band cut-points unproven on
# synthetic vectors) — flagged provisional, matching the closet harness discipline.
PROVISIONAL_AXES = ("dedup_correctness",)

_STOPWORDS = frozenset({"a", "an", "the", "of", "pair", "some", "his", "my"})
# Light garment synonyms so "sneakers"/"trainers" and "tee"/"t-shirt" match a captured subcategory.
_SYNONYMS = {
    "sneakers": {"sneaker", "trainers", "trainer", "kicks"},
    "tee": {"tshirt", "tshirts", "tees", "t-shirt"},
    "hoodie": {"hoodies", "sweatshirt"},
    "jacket": {"jackets", "overshirt", "chore"},
    "boots": {"boot"},
    "pants": {"trousers", "chinos", "cargos"},
}


@dataclass
class AxisResult:
    name: str
    applicable: bool
    score: float | None
    detail: dict[str, Any] = field(default_factory=dict)


def _tokens(text: Any) -> set[str]:
    toks = {t for t in re.split(r"[^a-z0-9]+", str(text or "").lower()) if t and t not in _STOPWORDS}
    expanded = set(toks)
    for t in toks:
        expanded |= _SYNONYMS.get(t, set())
    return expanded


def _item_tokens(item: Any) -> set[str]:
    """Union of a captured row's structured fields (never name-only — structured match, §5.3)."""
    toks: set[str] = set()
    for field_name in ("category", "subcategory", "color", "name"):
        toks |= _tokens(getattr(item, field_name, None))
    return toks


def _matches(expected_garment: str, item_tokens: set[str]) -> bool:
    """A tag matches an item if their non-color content tokens overlap (lower-bound precision)."""
    want = _tokens(expected_garment)
    return bool(want & item_tokens)


def grade_capture_coverage(records: list[Any]) -> AxisResult:
    """Precision on the tagged garments: did each expected tag land as a captured row?"""
    all_items = [it for r in records for it in r.items]
    item_token_sets = [_item_tokens(it) for it in all_items]
    expected = [(r, g) for r in records for g in r.expected_garments]
    if not expected:
        return AxisResult("capture_coverage", False, None, {"tagged": 0, "note": "no tags (Mode A untagged)"})
    matched = 0
    misses: list[str] = []
    for _r, garment in expected:
        if any(_matches(garment, toks) for toks in item_token_sets):
            matched += 1
        else:
            misses.append(garment)
    return AxisResult(
        "capture_coverage",
        True,
        matched / len(expected),
        {"tagged": len(expected), "matched": matched, "misses": misses},
    )


def grade_attribute_completeness(records: list[Any]) -> AxisResult:
    """% of captured rows with non-null color / subcategory / name, split by route (worn/nonworn)."""
    items = [(r.route_hint, it) for r in records for it in r.items]
    if not items:
        return AxisResult("attribute_completeness", False, None, {"items": 0})

    def _rate(subset):
        if not subset:
            return None
        complete = sum(1 for it in subset if it.color and it.subcategory and it.name)
        return round(complete / len(subset), 4)

    worn = [it for hint, it in items if hint == "worn"]
    nonworn = [it for hint, it in items if hint == "nonworn"]
    null_color = sum(1 for _h, it in items if not it.color)
    null_sub = sum(1 for _h, it in items if not it.subcategory)
    null_name = sum(1 for _h, it in items if not it.name)
    overall = _rate([it for _h, it in items])
    return AxisResult(
        "attribute_completeness",
        True,
        overall,
        {
            "items": len(items),
            "worn_rate": _rate(worn),
            "nonworn_rate": _rate(nonworn),
            "null_color": null_color,
            "null_subcategory": null_sub,
            "null_name": null_name,
        },
    )


def grade_dedup_correctness(records: list[Any], *, provisional: bool = True) -> AxisResult:
    """Batch insert/merge behavior. On synthetic fixtures this only proves the arithmetic (band
    cut-points need real D6 fixtures) -> PROVISIONAL. Distinct garments in one frame must not merge."""
    inserted = sum(r.inserted for r in records)
    merged = sum(r.merged for r in records)
    extracted = sum(r.extracted for r in records)
    if extracted == 0:
        return AxisResult("dedup_correctness", False, None, {"extracted": 0})
    # With no re-ingest in the batch we can only assert nothing over-merged on FIRST sight: a healthy
    # first pass inserts what it extracts (merges only on a genuine re-sight). Score = insert share.
    score = inserted / extracted if extracted else None
    return AxisResult(
        "dedup_correctness",
        True,
        score,
        {"extracted": extracted, "inserted": inserted, "merged": merged, "provisional": provisional},
    )


def grade_tier_integrity(records: list[Any]) -> AxisResult:
    """Every captured seen row must carry source='seen' and confidence in the seen band."""
    items = [it for r in records for it in r.items]
    if not items:
        return AxisResult("tier_integrity", False, None, {"items": 0})
    ok = 0
    offenders: list[dict[str, Any]] = []
    for it in items:
        conf = it.confidence
        in_band = it.source == "seen" and conf is not None and SEEN_BASE <= conf <= SEEN_MAX
        if in_band:
            ok += 1
        else:
            offenders.append({"source": it.source, "confidence": conf, "name": it.name})
    return AxisResult("tier_integrity", True, ok / len(items), {"items": len(items), "offenders": offenders})


def grade_ingest_loss(records: list[Any]) -> AxisResult:
    """Fire-and-forget loss: photo failures + per-item extract failures over all frames."""
    frames = len(records)
    if frames == 0:
        return AxisResult("ingest_loss", False, None, {"frames": 0})
    photo_failures = sum(1 for r in records if r.photo_failed)
    item_failures = sum(r.extract_item_failures for r in records)
    extracted = sum(r.extracted for r in records)
    denom = extracted + item_failures + photo_failures
    lost = item_failures + photo_failures
    rate = lost / denom if denom else 0.0
    return AxisResult(
        "ingest_loss",
        True,
        round(max(0.0, 1.0 - rate), 4),
        {
            "frames": frames,
            "photo_failures": photo_failures,
            "item_failures": item_failures,
            "loss_rate": round(rate, 4),
        },
    )


def _crop_delta_flags(records: list[Any]) -> list[str]:
    flags: list[str] = []
    over = [r for r in records if (d := r.crop_detected_delta) is not None and d > 0]
    if over:
        flags.append(f"crops_exceed_detected:{len(over)}")  # orphan crops -> null-attr risk (parked ii)
    return flags


def aggregate(axes: list[AxisResult], *, provisional: bool) -> dict[str, Any]:
    scored = [a for a in axes if a.applicable and a.score is not None]
    overall = round(sum(a.score for a in scored) / len(scored), 4) if scored else None
    return {
        "overall": overall,
        "applicable_axes": len(scored),
        "provisional": provisional,
        "provisional_axes": [a.name for a in scored if provisional and a.name in PROVISIONAL_AXES],
    }


def grade_capture(records: list[Any], *, provisional: bool = True) -> dict[str, Any]:
    """Grade a persona's capture batch. `provisional` marks the dedup axis unproven on synthetic
    vectors (only real D6 fixtures clear it)."""
    axes = [
        grade_capture_coverage(records),
        grade_attribute_completeness(records),
        grade_dedup_correctness(records, provisional=provisional),
        grade_tier_integrity(records),
        grade_ingest_loss(records),
    ]
    flags = _crop_delta_flags(records)
    # Name the failing axes (looks_grader discipline: name WHAT is wrong).
    for a in axes:
        if a.applicable and a.score is not None and a.score < 1.0:
            flags.append(f"{a.name}<1.0")
    return {
        "axes": [asdict(a) for a in axes],
        "aggregate": aggregate(axes, provisional=provisional),
        "flags": flags,
        "counts": {
            "frames": len(records),
            "captured_items": sum(len(r.items) for r in records),
            "photo_failures": sum(1 for r in records if r.photo_failed),
        },
    }
