"""Scenario specs for the offline closet photo-sim harness.

A `ClosetScenario` is a sequence of `ClosetPhoto`s to ingest plus the expected outcome the
grader checks. For SYNTHETIC scenarios (authored here, the default), each photo carries its
own scripted segmentation output — hand-authored embeddings + ground-truth labels — so the
sim runs fully offline and deterministically. `ScenarioSegmenter` turns a photo into the
`(items, meta)` shape `extract_seen_items` expects, and `scenario_embed` is the trivial
embedder (the scripted embedding IS the cutout sentinel).

Ground-truth labels live in each item dict and flow into `SeenItem.semantic_data`:
  item_key          identity — same key across photos == same physical item (a true dup)
  expected_category / expected_layer   what seg_class_to_role SHOULD produce
  colorway_group    style family — distinct item_keys in the same group are near-but-different
                    (authored in the 0.85-0.94 band) and MUST NOT merge (the over-merge stress)

IMPORTANT: synthetic embeddings only prove the band ARITHMETIC. The honest 0.94/0.85
cut-points require real D6 fixtures through the live router; the grader marks the dedup axes
`provisional` on synthetic runs.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

_SEMANTIC_KEYS = (
    "subcategory",
    "description",
    "color",
    "item_key",
    "expected_category",
    "expected_layer",
    "colorway_group",
)


@dataclass
class ExpectedItem:
    category: str
    layer_position: str
    colorway_group: str = ""


@dataclass
class ClosetPhoto:
    photo_id: str
    items: list[dict[str, Any]] = field(default_factory=list)
    image_type: str = "worn"
    is_jewelry: bool = False


@dataclass
class ClosetScenario:
    scenario_id: str
    photos: list[ClosetPhoto] = field(default_factory=list)
    expected: list[ExpectedItem] = field(default_factory=list)
    note: str = ""


# --- synthetic segmentation driver ----------------------------------------------


class _ScenarioExtractedItem:
    """A fake ExtractedItem: the scripted embedding doubles as the cutout sentinel."""

    def __init__(self, category, embedding, semantics=None, cutout_missing=False, is_jewelry=False):
        self.category = category
        self.cutout_png = None if cutout_missing else embedding
        self.semantics = semantics or {}
        self.is_jewelry = is_jewelry


class ScenarioSegmenter:
    """Fake `Segmenter`: a ClosetPhoto's scripted items ARE the segmentation output.

    Mirrors the real interface (`segment(frame) -> (items, meta)`) so the sim exercises the
    exact `extract_seen_items` path prod uses; only the item source differs.
    """

    def segment(self, photo: ClosetPhoto) -> tuple[list[_ScenarioExtractedItem], dict]:
        items = []
        for d in photo.items:
            semantics = {k: d[k] for k in _SEMANTIC_KEYS if k in d}
            items.append(
                _ScenarioExtractedItem(
                    category=d["category"],
                    embedding=d["embedding"],
                    semantics=semantics,
                    cutout_missing=d.get("cutout_missing", False),
                    is_jewelry=d.get("is_jewelry", photo.is_jewelry),
                )
            )
        return items, {"image_type": photo.image_type}


def scenario_embed(cutout: Any) -> list[float]:
    """Trivial embedder for synthetic runs: the cutout sentinel is already the vector."""
    return list(cutout)


# --- authored synthetic scenarios -----------------------------------------------
# Hand-authored 4-d vectors with controlled cosines against [1,0,0,0]:
#   cos ~0.99 -> merge band ; cos ~0.90 -> ambiguous band ; orthogonal -> new.

_NAVY_HOODIE = [1.0, 0.0, 0.0, 0.0]
_NAVY_HOODIE_DUP = [0.99, 0.141, 0.0, 0.0]  # ~0.99 vs navy -> true-dup merge
_BLACK_HOODIE = [0.90, 0.436, 0.0, 0.0]  # ~0.90 vs navy -> ambiguous; distinct item, must NOT merge
_BLUE_JEANS = [0.0, 1.0, 0.0, 0.0]
_WHITE_SNEAKERS = [0.0, 0.0, 1.0, 0.0]
_GREY_TEE = [0.0, 0.0, 0.0, 1.0]
_WATCH = [0.5, 0.5, 0.5, 0.5]
_RING = [0.5, -0.5, 0.5, -0.5]


_WORN_BASICS = ClosetScenario(
    scenario_id="worn_basics",
    note="Dup detection + colorway over-merge stress: a re-seen navy hoodie must merge, a "
    "black hoodie of the same cut must NOT merge into it.",
    photos=[
        ClosetPhoto(
            photo_id="p1",
            items=[
                {
                    "category": "top",
                    "subcategory": "hoodie",
                    "color": "navy",
                    "embedding": _NAVY_HOODIE,
                    "item_key": "hoodie_navy",
                    "expected_category": "top",
                    "expected_layer": "mid",
                    "colorway_group": "hoodie",
                    "description": "navy hoodie",
                },
                {
                    "category": "pants",
                    "subcategory": "jeans",
                    "color": "blue",
                    "embedding": _BLUE_JEANS,
                    "item_key": "jeans_blue",
                    "expected_category": "pants",
                    "expected_layer": "bottom",
                    "description": "blue jeans",
                },
                {
                    "category": "shoes",
                    "subcategory": "sneakers",
                    "color": "white",
                    "embedding": _WHITE_SNEAKERS,
                    "item_key": "sneakers_white",
                    "expected_category": "shoes",
                    "expected_layer": "feet",
                    "description": "white sneakers",
                },
            ],
        ),
        ClosetPhoto(
            photo_id="p2",
            items=[
                {
                    "category": "top",
                    "subcategory": "hoodie",
                    "color": "navy",
                    "embedding": _NAVY_HOODIE_DUP,
                    "item_key": "hoodie_navy",
                    "expected_category": "top",
                    "expected_layer": "mid",
                    "colorway_group": "hoodie",
                    "description": "navy hoodie",
                },
                {
                    "category": "top",
                    "subcategory": "t-shirt",
                    "color": "grey",
                    "embedding": _GREY_TEE,
                    "item_key": "tee_grey",
                    "expected_category": "top",
                    "expected_layer": "base",
                    "description": "grey tee",
                },
            ],
        ),
        ClosetPhoto(
            photo_id="p3",
            items=[
                {
                    "category": "top",
                    "subcategory": "hoodie",
                    "color": "black",
                    "embedding": _BLACK_HOODIE,
                    "item_key": "hoodie_black",
                    "expected_category": "top",
                    "expected_layer": "mid",
                    "colorway_group": "hoodie",
                    "description": "black hoodie",
                },
            ],
        ),
    ],
    expected=[
        ExpectedItem("top", "mid", "hoodie"),
        ExpectedItem("pants", "bottom"),
        ExpectedItem("shoes", "feet"),
        ExpectedItem("top", "base"),
        ExpectedItem("top", "mid", "hoodie"),
    ],
)


_ACCESSORIES = ClosetScenario(
    scenario_id="accessories",
    note="Jewelry path: is_jewelry provenance + accent mapping; grader flags jewelry similarity "
    "as known-weak (FashionCLIP is garment-trained).",
    photos=[
        ClosetPhoto(
            photo_id="j1",
            image_type="handheld",
            is_jewelry=True,
            items=[
                {
                    "category": "accessories",
                    "subcategory": "watch",
                    "embedding": _WATCH,
                    "item_key": "watch_1",
                    "expected_category": "accessories",
                    "expected_layer": "accent",
                    "description": "steel watch",
                },
                {
                    "category": "accessories",
                    "subcategory": "rings",
                    "embedding": _RING,
                    "item_key": "ring_1",
                    "expected_category": "accessories",
                    "expected_layer": "accent",
                    "description": "silver ring",
                },
            ],
        ),
    ],
    expected=[
        ExpectedItem("accessories", "accent"),
        ExpectedItem("accessories", "accent"),
    ],
)


_INGEST_FAILURE = ClosetScenario(
    scenario_id="ingest_failure",
    note="Fire-and-forget loss surface: a segmented item whose Stage-2 cutout never materialized "
    "must be counted as a failure, not silently dropped.",
    photos=[
        ClosetPhoto(
            photo_id="f1",
            items=[
                {
                    "category": "top",
                    "subcategory": "t-shirt",
                    "embedding": _GREY_TEE,
                    "item_key": "tee_ok",
                    "expected_category": "top",
                    "expected_layer": "base",
                    "description": "grey tee",
                },
                {
                    "category": "pants",
                    "subcategory": "jeans",
                    "embedding": _BLUE_JEANS,
                    "item_key": "jeans_fail",
                    "cutout_missing": True,
                    "description": "jeans (no cutout)",
                },
            ],
        ),
    ],
    expected=[ExpectedItem("top", "base")],
)


SCENARIO_SETS: dict[str, list[ClosetScenario]] = {
    "starter_v1": [_WORN_BASICS, _ACCESSORIES, _INGEST_FAILURE],
}


def list_scenario_sets() -> list[str]:
    return sorted(SCENARIO_SETS)


def get_scenario_set(set_id: str) -> list[ClosetScenario]:
    if set_id not in SCENARIO_SETS:
        raise KeyError(f"unknown scenario set {set_id!r}; have {list_scenario_sets()}")
    return SCENARIO_SETS[set_id]


def get_scenario(scenario_id: str) -> ClosetScenario:
    for scenarios in SCENARIO_SETS.values():
        for s in scenarios:
            if s.scenario_id == scenario_id:
                return s
    raise KeyError(f"unknown scenario {scenario_id!r}")
