"""Fire-and-forget internal-closet ingest — the bridge from a camera frame to closet_items.

hume.py:handle_binary delegates here so the voice path never blocks on CV. Two layers:

  - `ingest_frame(...)` — PURE glue: extract_seen_items -> per item persist_seen_item -> insert,
    over injected seams. Unit-tested; no models, no DB, no event loop.
  - `spawn_closet_ingest(session, frame)` — schedules ingest as a tracked background task that
    runs `ingest_frame` in a worker thread (CV is CPU-bound, must stay off the event loop).
    Builds the real deps (LocalSegmenter + FashionCLIP + ClosetDatabase).

SHIP-SAFE: `spawn_closet_ingest` is a no-op unless `CLOSET_INGEST_ENABLED` is set, so merging
this to the production hume.py endpoint changes nothing until the founder wires the deps in
`_build_ingest_deps` and flips the flag. `_build_ingest_deps` is the founder-lane seam (needs
live models/DB/weights); everything above it is tested.
"""

from __future__ import annotations

import asyncio
import logging
import os

from services.closet import (
    extract_seen_items,
    persist_seen_item,
    to_add_seen_item_kwargs,
)

logger = logging.getLogger(__name__)

# Strong refs to in-flight ingest tasks so the GC can't cancel a bare create_task() result
# (mirrors hume.py's _session_end_tasks pattern).
_ingest_tasks: set = set()


def ingest_frame(
    frame,
    *,
    user_id,
    segmenter,
    embed_fn,
    existing_fetch,
    insert_fn,
    touch_fn=None,
    vision_fn=None,
    now=None,
    max_items: int = 5,
) -> dict:
    """Extract seen items from one frame and persist each with dedup-on-add. Pure glue.

    Seams (all injected so this stays offline/testable):
        existing_fetch(user_id) -> list[SeenItem] : the user's closet (with image_embedding).
        insert_fn(item) -> item_id                : persist a new row (closet_db.add_seen_item).
        touch_fn(target, now) -> None             : bump recency on a merge (optional).

    Returns a summary dict. A segmenter that raises propagates to the caller (spawn_closet_ingest
    catches it); per-item extract/persist failures are absorbed by extract_seen_items.
    """
    items, meta = extract_seen_items(
        frame, segmenter=segmenter, embed_fn=embed_fn, vision_fn=vision_fn, user_id=user_id, max_items=max_items
    )
    existing = list(existing_fetch(user_id) or [])
    inserted = merged = 0
    for item in items:
        result = persist_seen_item(item, existing, insert_fn=insert_fn, touch_fn=touch_fn, now=now)
        if result.inserted:
            inserted += 1
            # In-frame dedup: a second near-identical crop in the SAME frame now sees the first.
            existing.append(item)
        elif result.action == "merged":
            merged += 1
    logger.info("closet ingest: user=%s extracted=%d inserted=%d merged=%d", user_id, len(items), inserted, merged)
    return {"user_id": user_id, "extracted": len(items), "inserted": inserted, "merged": merged, "meta": meta}


def spawn_closet_ingest(session, frame_bytes: bytes) -> None:
    """Fire-and-forget: schedule ingest of one camera frame. Never blocks the voice path and
    never raises into the caller. No-op unless CLOSET_INGEST_ENABLED is set (ship-safe) and a
    user_id is resolved on the session."""
    if not os.getenv("CLOSET_INGEST_ENABLED"):
        return
    user_id = getattr(session, "user_id", None)
    if not user_id:
        logger.debug("closet ingest skipped — no user_id on session")
        return
    task = asyncio.create_task(_run_ingest(user_id, frame_bytes))
    _ingest_tasks.add(task)
    task.add_done_callback(_ingest_tasks.discard)


async def _run_ingest(user_id: str, frame_bytes: bytes) -> None:
    """Build deps and run ingest_frame off the event loop. Swallows all errors (fire-and-forget)."""
    try:
        deps = _build_ingest_deps(user_id)
        summary = await asyncio.to_thread(ingest_frame, frame_bytes, user_id=user_id, **deps)
        logger.info("closet ingest done: %s", summary)
    except Exception:
        logger.exception("closet ingest failed for user=%s (frame dropped)", user_id)


def _build_ingest_deps(user_id: str) -> dict:
    """FOUNDER-WIRE: construct the real segmenter / embed / fetch / insert seams.

    Needs live models + DB, so it's validated on the founder side. `insert_fn` is already wired
    (closet_db.add_seen_item is merged); `segmenter`, `embed_fn`, and `existing_fetch` are the
    remaining founder work — see the NotImplementedErrors below.
    """
    from services.storage.closet_db import ClosetDatabase

    db = ClosetDatabase()

    # FOUNDER: process-cached LocalSegmenter with classify_fn wired (GPT-4V). See local_segmenter.py.
    def _make_segmenter():
        raise NotImplementedError("wire LocalSegmenter(classify_fn=...) — see controller/local_segmenter.py")

    # FOUNDER: embed_fn(cutout) -> 512-vec. image_processing calls
    # generate_image_embedding(fashionclip_model, fashionclip_processor, pil_rgb) — supply the
    # loaded model/processor and PIL-convert the cutout here (see image_processing.py:674).
    def embed_fn(cutout):
        raise NotImplementedError("wire FashionCLIP embed_fn — see image_processing.py:674")

    # FOUNDER: load the user's closet items WITH image_embedding as SeenItems for dedup, e.g.
    # db.get_user_items(uid, include_embeddings=True) mapped to SeenItem.
    def existing_fetch(uid):
        raise NotImplementedError("wire existing_fetch -> list[SeenItem] (db.get_user_items)")

    def insert_fn(item):
        return db.add_seen_item(**to_add_seen_item_kwargs(item))

    return {
        "segmenter": _make_segmenter(),
        "embed_fn": embed_fn,
        "existing_fetch": existing_fetch,
        "insert_fn": insert_fn,
    }
