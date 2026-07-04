"""Frozen fixtures — make the segment+embed layer deterministic and offline.

Real segmentation + FashionCLIP are GPU / nondeterministic, so — as with the mart harness's
frozen search — we record ONCE and replay. But we do NOT store raw numpy masks or cutouts
(huge / lossy in JSON). We freeze at EXTRACT-OUTPUT granularity: per photo, the small list of
`{category, embedding, semantics, is_jewelry, bbox}` that the segment+embed step produced.
Replay serves those back through the SAME `extract_seen_items` path via a fake segmenter whose
`cutout_png` IS the recorded embedding and an identity `embed_fn`, so mapping/confidence/dedup
run identically offline.

  store = record_fixtures(real_frames, segmenter=local_seg, embed_fn=fashionclip_embed)
  save_fixture(store, path)                      # capture once, through the live router

  seg = FrozenSegmenter(load_fixture(path))      # replay, offline + deterministic
  state = init_sim(segmenter=seg, embed_fn=frozen_embed, provisional=False)
  run_ingest_batch(state, [ClosetPhoto(photo_id=k) for k in store])

CAVEAT: the cutout/whiten step is NOT replay-covered — embeddings are pre-baked, so changing
crop logic won't show up in a frozen run (it's covered by the unit tests instead). A recorded
item with `embedding: null` replays as a missing cutout, so the fire-and-forget failure path
round-trips. `provisional=False` on replay only means "not synthetic vectors"; real dedup
tuning still depends on the fixtures carrying honest item_key labels.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from services.closet.harness.specs import ClosetPhoto


def _photo_key(photo: Any) -> str:
    key = getattr(photo, "photo_id", None)
    if key is None:
        raise ValueError("frozen fixtures require a photo with a photo_id")
    return str(key)


class _FrozenExtractedItem:
    """Replay ExtractedItem: the recorded embedding doubles as the cutout sentinel."""

    def __init__(self, d: dict):
        self.category = d["category"]
        self.cutout_png = d.get("embedding")  # None -> replays as a missing cutout (failure)
        self.semantics = dict(d.get("semantics") or {})
        self.is_jewelry = bool(d.get("is_jewelry", False))
        self.bbox = tuple(d.get("bbox") or ())


class FrozenSegmenter:
    """Serve recorded segment+embed output, keyed by photo_id — offline, deterministic."""

    def __init__(self, store: dict[str, Any], *, on_miss: str = "raise"):
        if on_miss not in ("empty", "raise"):
            raise ValueError(f"on_miss must be 'empty' or 'raise', got {on_miss!r}")
        self.store = store
        self.on_miss = on_miss
        self.misses: list[str] = []

    def segment(self, photo: Any) -> tuple[list[_FrozenExtractedItem], dict]:
        key = _photo_key(photo)
        entry = self.store.get(key)
        if entry is None:
            if self.on_miss == "raise":
                raise KeyError(f"FrozenSegmenter: no recorded output for photo {key!r} — fixture incomplete")
            self.misses.append(key)
            return [], {"image_type": None}
        items = [_FrozenExtractedItem(d) for d in entry.get("items", [])]
        return items, {"image_type": entry.get("image_type")}


def frozen_embed(cutout: Any) -> list[float]:
    """Identity embedder for replay: the recorded embedding IS the cutout sentinel."""
    return list(cutout)


def record_fixtures(frames: list[Any], *, segmenter, embed_fn) -> dict[str, Any]:
    """Run REAL segment+embed on each frame once and capture extract-output-granularity JSON.

    `frames` are whatever the real segmenter accepts, each with a `photo_id`. The result is a
    plain dict (JSON-serializable — no numpy) mapping photo_id -> {image_type, items:[...]}.
    A recorded `embedding: null` marks a missing cutout so the failure path round-trips.
    """
    store: dict[str, Any] = {}
    for frame in frames:
        items, meta = segmenter.segment(frame)
        recorded = []
        for ext in items:
            cutout = getattr(ext, "cutout_png", None)
            embedding = None
            if cutout is not None:
                e = embed_fn(cutout)
                embedding = e.tolist() if hasattr(e, "tolist") else list(e)
            recorded.append(
                {
                    "category": ext.category,
                    "embedding": embedding,
                    "semantics": dict(getattr(ext, "semantics", None) or {}),
                    "is_jewelry": bool(getattr(ext, "is_jewelry", False)),
                    "bbox": list(getattr(ext, "bbox", []) or []),
                }
            )
        store[_photo_key(frame)] = {"image_type": (meta or {}).get("image_type"), "items": recorded}
    return store


def replay_photos(store: dict[str, Any]) -> list[ClosetPhoto]:
    """Lightweight photo stubs (photo_id only) to drive a FrozenSegmenter over a whole store."""
    return [ClosetPhoto(photo_id=k) for k in store]


def save_fixture(store: dict[str, Any], path: str | Path) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(store, ensure_ascii=False, indent=2), encoding="utf-8")
    return p


def load_fixture(path: str | Path) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))
