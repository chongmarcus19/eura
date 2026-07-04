"""Closet photo-sim — ingest a sequence of photos through the real extract+dedup path.

Mirrors the mart sim's init/step/result split so a stateful MCP tool can drive it one photo
per call. `init_sim` builds session state around injected seams (segmenter + embedder, so the
whole run is offline); `ingest_photo` runs one photo through `extract_seen_items` then
`dedup`, accumulating the closet and recording a `Decision` per item; `sim_result` assembles
the (possibly partial) state. `run_scenario` is the synthetic convenience: it wires the
`ScenarioSegmenter` and grades in one call.

Failure accounting is first-class: a segmenter that raises is a PHOTO failure (the whole
frame is lost — the fire-and-forget crash case); a missing cutout / embed error inside a
frame is an ITEM failure (counted by `extract_seen_items`, folded in here). Both surface in
the result so prod can emit the real loss metric.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from services.closet.dedup import Ambiguous, Merge, dedup
from services.closet.extract import extract_seen_items
from services.closet.harness.specs import ClosetScenario, ScenarioSegmenter, scenario_embed


@dataclass
class Decision:
    """One ingest decision, with the ground-truth labels the grader needs."""

    item_key: str | None
    kind: str  # "merge" | "ambiguous" | "new"
    target_key: str | None
    similarity: float | None
    category: str | None
    layer_position: str | None
    expected_category: str | None
    expected_layer: str | None
    confidence: float | None
    is_jewelry: bool


def _record(new, result) -> Decision:
    sd = new.semantic_data or {}
    kind = "new"
    target_key = None
    similarity = None
    if isinstance(result, Merge):
        kind = "merge"
        target_key = (result.target.semantic_data or {}).get("item_key")
        similarity = result.similarity
    elif isinstance(result, Ambiguous):
        kind = "ambiguous"
        if result.candidates:
            top_item, top_sim = result.candidates[0]
            target_key = (top_item.semantic_data or {}).get("item_key")
            similarity = top_sim
    return Decision(
        item_key=sd.get("item_key"),
        kind=kind,
        target_key=target_key,
        similarity=similarity,
        category=new.category,
        layer_position=new.layer_position,
        expected_category=sd.get("expected_category"),
        expected_layer=sd.get("expected_layer"),
        confidence=new.confidence,
        is_jewelry=bool(sd.get("is_jewelry", False)),
    )


def init_sim(*, segmenter, embed_fn, vision_fn=None, provisional: bool = True) -> dict:
    """New sim state. `provisional=True` (default, synthetic fixtures) tells the grader to mark
    the dedup axes provisional — only real D6 fixtures through the live router clear it."""
    return {
        "segmenter": segmenter,
        "embed_fn": embed_fn,
        "vision_fn": vision_fn,
        "provisional": provisional,
        "items": [],
        "decisions": [],
        "photos": 0,
        "item_failures": 0,
        "photo_failures": 0,
        "photo_errors": [],
    }


def ingest_photo(state: dict, photo: Any, *, user_id: str | None = None) -> dict:
    """Run one photo through extract → dedup, mutating `state`. Returns a per-photo summary."""
    state["photos"] += 1
    photo_id = getattr(photo, "photo_id", None)
    try:
        seen, meta = extract_seen_items(
            photo,
            segmenter=state["segmenter"],
            embed_fn=state["embed_fn"],
            vision_fn=state["vision_fn"],
            user_id=user_id,
        )
    except Exception as exc:  # a segmenter/frame failure loses the whole photo (fire-and-forget)
        state["photo_failures"] += 1
        state["photo_errors"].append(f"{photo_id}: {exc}")
        return {"photo_id": photo_id, "extracted": 0, "item_failures": 0, "failed": True}

    state["item_failures"] += int(meta.get("extract_item_failures", 0))
    for item in seen:
        result = dedup(item, state["items"])
        state["decisions"].append(_record(item, result))
        # Merge is absorbed into the existing item; New/Ambiguous keep the row (Ambiguous
        # keeps BOTH, flagged for review — never silently collapsed).
        if not isinstance(result, Merge):
            state["items"].append(item)

    return {
        "photo_id": photo_id,
        "extracted": len(seen),
        "item_failures": int(meta.get("extract_item_failures", 0)),
        "failed": False,
    }


def run_ingest_batch(state: dict, photos: list[Any], *, user_id: str | None = None) -> list[dict]:
    return [ingest_photo(state, p, user_id=user_id) for p in photos]


def sim_result(state: dict) -> dict:
    """Assemble the (possibly partial) result — safe to call after any number of photos."""
    return {
        "items": state["items"],
        "decisions": state["decisions"],
        "photos": state["photos"],
        "item_failures": state["item_failures"],
        "photo_failures": state["photo_failures"],
        "photo_errors": list(state["photo_errors"]),
        "provisional": state["provisional"],
    }


def run_scenario(scenario: ClosetScenario, *, provisional: bool = True) -> dict:
    """Synthetic convenience: ingest a scenario through the ScenarioSegmenter and grade it."""
    from services.closet.harness.grader import grade_scenario

    state = init_sim(segmenter=ScenarioSegmenter(), embed_fn=scenario_embed, provisional=provisional)
    run_ingest_batch(state, scenario.photos)
    return grade_scenario(scenario, state)
