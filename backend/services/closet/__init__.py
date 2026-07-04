"""services/closet — pure, injectable internal-closet ingestion logic.

Offline by construction: segmentation and embedding are INJECTED (see `extract_seen_items`),
so nothing here imports the CV leaf, touches the DB, or hits the network. The founder-lane
wires prod (`LocalSegmenter`/`ModalSegmenter` + FashionCLIP + `closet_db`) against these
units; the harness (`services/closet/harness`) exercises them on frozen fixtures. Full plan:
`planning/INTERNAL_CLOSET_BUILD_PLAN.md`.
"""

from services.closet.confidence import assign_confidence, decay
from services.closet.dedup import Ambiguous, DedupResult, Merge, New, dedup
from services.closet.extract import Segmenter, extract_seen_items
from services.closet.mapping import seg_class_to_role
from services.closet.persist import (
    PersistResult,
    persist_seen_item,
    to_add_seen_item_kwargs,
)
from services.closet.seen_item import (
    D1_ADDED_COLUMNS,
    EMBED_DIM,
    IMAGE_TYPES,
    SOURCES,
    SeenItem,
)

__all__ = [
    "D1_ADDED_COLUMNS",
    "EMBED_DIM",
    "IMAGE_TYPES",
    "SOURCES",
    "Ambiguous",
    "DedupResult",
    "Merge",
    "New",
    "PersistResult",
    "SeenItem",
    "Segmenter",
    "assign_confidence",
    "decay",
    "dedup",
    "extract_seen_items",
    "persist_seen_item",
    "seg_class_to_role",
    "to_add_seen_item_kwargs",
]
