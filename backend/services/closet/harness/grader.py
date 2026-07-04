"""Grader — scores a closet-sim run on deterministic axes.

    1. segmentation_recall     did we extract every garment we should have?
    2. dedup_true_dups         did re-seen items merge onto their prior row?      (PROVISIONAL)
    3. colorway_over_merge     did distinct-but-similar items stay separate?      (PROVISIONAL)
    4. category_role_mapping   did seg_class_to_role produce the expected slot?
    5. confidence_sanity       did seen items get seen-tier confidence?
    6. ingest_failure_rate     what fraction of items were lost (fire-and-forget loss)?

Every axis is pure and offline — no LLM, no network. The dedup axes (2, 3) are marked
PROVISIONAL on synthetic fixtures (`state["provisional"]`): hand-authored vectors only prove
the band ARITHMETIC, never that 0.94/0.85 are the right cut-points for real FashionCLIP
colorway pairs. A green synthetic run is therefore never "dedup-validated" — only real D6
fixtures through the live router clear the flag (see build plan §2.5 / principle 21).

`AxisResult.score` is 0..1, higher is better, or None when not applicable.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import asdict, dataclass, field
from typing import Any

from services.closet.harness.specs import ClosetScenario

# The two axes whose numeric values are only meaningful once REAL fixtures exist.
PROVISIONAL_AXES = ("dedup_true_dups", "colorway_over_merge")


@dataclass
class AxisResult:
    name: str
    applicable: bool
    score: float | None
    detail: dict[str, Any] = field(default_factory=dict)


def grade_segmentation_recall(scenario: ClosetScenario, state: dict) -> AxisResult:
    total = sum(len(p.items) for p in scenario.photos)
    designed_failures = sum(1 for p in scenario.photos for it in p.items if it.get("cutout_missing"))
    expected = total - designed_failures
    extracted = len(state["decisions"])
    if expected <= 0:
        return AxisResult("segmentation_recall", False, None, {"expected_extractable": 0})
    return AxisResult(
        "segmentation_recall",
        True,
        min(1.0, extracted / expected),
        {"extracted": extracted, "expected_extractable": expected, "designed_failures": designed_failures},
    )


def grade_dedup_true_dups(state: dict) -> AxisResult:
    decisions = state["decisions"]
    seen: set = set()
    dup_total = 0
    dup_correct = 0
    for d in decisions:
        if d.item_key is None:
            continue  # unlabeled (raw real fixture) — not gradeable for dup identity
        if d.item_key in seen:
            dup_total += 1
            if d.kind == "merge" and d.target_key == d.item_key:
                dup_correct += 1
        seen.add(d.item_key)
    if dup_total == 0:
        return AxisResult("dedup_true_dups", False, None, {"dup_occurrences": 0})
    return AxisResult(
        "dedup_true_dups",
        True,
        dup_correct / dup_total,
        {"dup_occurrences": dup_total, "correct_merges": dup_correct, "provisional": state["provisional"]},
    )


def grade_colorway_over_merge(scenario: ClosetScenario, state: dict) -> AxisResult:
    # At-risk = distinct item_keys that share a colorway_group with another distinct key
    # (authored near-but-different pairs — the over-merge trap).
    groups: dict[str, set] = defaultdict(set)
    for p in scenario.photos:
        for it in p.items:
            cg = it.get("colorway_group")
            if cg and it.get("item_key"):
                groups[cg].add(it["item_key"])
    at_risk = sum(len(keys) for keys in groups.values() if len(keys) >= 2)
    over_merges = [
        {"item_key": d.item_key, "merged_onto": d.target_key, "similarity": d.similarity}
        for d in state["decisions"]
        if d.kind == "merge" and d.target_key != d.item_key
    ]
    if at_risk == 0:
        return AxisResult("colorway_over_merge", False, None, {"at_risk": 0})
    score = max(0.0, 1.0 - len(over_merges) / at_risk)
    return AxisResult(
        "colorway_over_merge",
        True,
        score,
        {"at_risk": at_risk, "over_merges": over_merges, "provisional": state["provisional"]},
    )


def grade_category_role_mapping(state: dict) -> AxisResult:
    checked = [d for d in state["decisions"] if d.expected_category or d.expected_layer]
    if not checked:
        return AxisResult("category_role_mapping", False, None, {"checked": 0})
    correct = sum(1 for d in checked if d.category == d.expected_category and d.layer_position == d.expected_layer)
    mismatches = [
        {"got": (d.category, d.layer_position), "expected": (d.expected_category, d.expected_layer)}
        for d in checked
        if not (d.category == d.expected_category and d.layer_position == d.expected_layer)
    ]
    return AxisResult(
        "category_role_mapping", True, correct / len(checked), {"checked": len(checked), "mismatches": mismatches}
    )


def grade_confidence_sanity(state: dict) -> AxisResult:
    confs = [d.confidence for d in state["decisions"] if d.confidence is not None]
    if not confs:
        return AxisResult("confidence_sanity", False, None, {"items": 0})
    in_range = sum(1 for c in confs if 0.85 <= c <= 0.95)
    return AxisResult(
        "confidence_sanity",
        True,
        in_range / len(confs),
        {"items": len(confs), "min": min(confs), "max": max(confs)},
    )


def grade_ingest_failure_rate(scenario: ClosetScenario, state: dict) -> AxisResult:
    total = sum(len(p.items) for p in scenario.photos)
    if total <= 0:
        return AxisResult("ingest_failure_rate", False, None, {"total_items": 0})
    # Loss = every scripted item that produced no decision: per-item failures (missing cutout /
    # embed error) AND items lost with a crashed photo (segmenter raised before extract).
    extracted = len(state["decisions"])
    lost = max(0, total - extracted)
    rate = lost / total
    return AxisResult(
        "ingest_failure_rate",
        True,
        max(0.0, 1.0 - rate),
        {
            "item_failures": state["item_failures"],
            "photo_failures": state["photo_failures"],
            "extracted": extracted,
            "total_items": total,
            "lost": lost,
            "rate": round(rate, 4),
        },
    )


def aggregate(axes: list[AxisResult], *, provisional: bool) -> dict:
    scored = [a for a in axes if a.applicable and a.score is not None]
    overall = round(sum(a.score for a in scored) / len(scored), 4) if scored else None
    provisional_axes = [a.name for a in scored if provisional and a.name in PROVISIONAL_AXES]
    return {
        "overall": overall,
        "applicable_axes": len(scored),
        "provisional": provisional,
        "provisional_axes": provisional_axes,
    }


def grade_scenario(scenario: ClosetScenario, state: dict) -> dict:
    axes = [
        grade_segmentation_recall(scenario, state),
        grade_dedup_true_dups(state),
        grade_colorway_over_merge(scenario, state),
        grade_category_role_mapping(state),
        grade_confidence_sanity(state),
        grade_ingest_failure_rate(scenario, state),
    ]
    flags: list[str] = []
    if any(d.is_jewelry for d in state["decisions"]):
        # FashionCLIP is garment-trained; jewelry similarity is known-weak — low dedup scores
        # on jewelry read as expected, not as a regression.
        flags.append("jewelry_similarity_known_weak")

    return {
        "scenario_id": scenario.scenario_id,
        "axes": [asdict(a) for a in axes],
        "aggregate": aggregate(axes, provisional=state["provisional"]),
        "flags": flags,
        "counts": {
            "photos": state["photos"],
            "closet_items": len(state["items"]),
            "decisions": len(state["decisions"]),
            "item_failures": state["item_failures"],
            "photo_failures": state["photo_failures"],
        },
    }
