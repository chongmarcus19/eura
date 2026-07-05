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
from datetime import datetime, timezone

from services.closet import (
    SeenItem,
    extract_seen_items,
    persist_seen_item,
    to_add_seen_item_kwargs,
)

logger = logging.getLogger(__name__)

# CLOSET_INGEST_ENABLED is a real on/off switch, not a mere presence check: a value of
# "0"/"false"/"no"/"off" (or empty) means DISABLED. Otherwise the obvious `CLOSET_INGEST_ENABLED=0`
# would still turn ingest ON, which is a foot-gun for the founder flipping this in prod.
_DISABLED_FLAG_VALUES = frozenset({"", "0", "false", "no", "off"})


def _ingest_enabled() -> bool:
    return os.getenv("CLOSET_INGEST_ENABLED", "").strip().lower() not in _DISABLED_FLAG_VALUES


# Strong refs to in-flight ingest tasks so the GC can't cancel a bare create_task() result
# (mirrors hume.py's _session_end_tasks pattern).
_ingest_tasks: set = set()

# Process-cached heavy handles (built once on the first frame, reused after).
_segmenter = None
_fashionclip = None  # (model, processor)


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
        touch_fn(target, now) -> None             : bump recency (and resurrect ARCHIVED) on a
                                                    merge (optional).

    Returns a summary dict. A segmenter that raises propagates to the caller (spawn_closet_ingest
    catches it); per-item extract/persist failures are absorbed by extract_seen_items.
    """
    now = now or datetime.now(timezone.utc)
    items, meta = extract_seen_items(
        frame, segmenter=segmenter, embed_fn=embed_fn, vision_fn=vision_fn, user_id=user_id, max_items=max_items
    )
    existing = list(existing_fetch(user_id) or [])
    inserted = merged = 0
    for item in items:
        # These were just seen right now — stamp recency so the row isn't written with
        # last_referenced_at NULL (which would make decay / recency-ordering inert for it).
        if item.last_referenced_at is None:
            item.last_referenced_at = now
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
    never raises into the caller. No-op unless CLOSET_INGEST_ENABLED is enabled (ship-safe) and a
    user_id is resolved on the session."""
    if not _ingest_enabled():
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


def _get_segmenter():
    """Process-cached LocalSegmenter with the GPT-4V classify wired (the same call
    image_processing._analyze_frame_batched makes). Built lazily on the first frame."""
    global _segmenter
    if _segmenter is None:
        from controller.local_segmenter import LocalSegmenter

        def classify_fn(frame_bytes):
            # Runs inside the ingest worker thread (asyncio.to_thread), so asyncio.run() spins up a
            # FRESH event loop per frame. The AsyncOpenAI httpx pool binds to the loop it's created
            # on, so it MUST be built and used inside this same asyncio.run() call — a client cached
            # across calls would bind to the first (now-closed) loop and every frame after the first
            # would fail (silently, since analyze_frame_comprehensive_async returns a safe fallback),
            # degrading every subsequent garment to a generic "clothing item".
            from services.llm.openai_client import OpenAIClient

            async def _classify():
                client = OpenAIClient()
                try:
                    return await client.analyze_frame_comprehensive_async(
                        image_data=frame_bytes, include_clipseg_prompt=True
                    )
                finally:
                    await client.close()

            return asyncio.run(_classify())

        _segmenter = LocalSegmenter(classify_fn=classify_fn)
    return _segmenter


def _embed_fn(cutout):
    """FashionCLIP-embed one RGBA cutout, flattened onto white. Mirrors image_processing.py:654-674.
    The FashionCLIP model is process-cached (load_fashionclip_model is itself a singleton)."""
    global _fashionclip
    from PIL import Image

    from services.computer_vision.fashion_clip import generate_image_embedding, load_fashionclip_model

    if _fashionclip is None:
        _fashionclip = load_fashionclip_model()
    model, processor = _fashionclip
    rgba = Image.fromarray(cutout, mode="RGBA")
    rgb = Image.new("RGB", rgba.size, (255, 255, 255))
    rgb.paste(rgba, mask=rgba.split()[3])
    return generate_image_embedding(model, processor, rgb)


def _row_to_seen_item(row: dict) -> SeenItem:
    """Map a closet_items row (from get_user_items) to a SeenItem for image dedup."""
    emb = row.get("image_embedding")
    if isinstance(emb, str):  # pgvector may return a "[..]" string depending on registration
        emb = [float(x) for x in emb.strip("[]").split(",") if x.strip()]
    return SeenItem(
        item_id=str(row["item_id"]) if row.get("item_id") else None,
        user_id=str(row["user_id"]) if row.get("user_id") else None,
        name=row.get("name"),
        category=row.get("category"),
        subcategory=row.get("subcategory"),
        color=row.get("color"),
        brand=row.get("brand"),
        layer_position=row.get("layer_position"),
        source=row.get("source"),
        confidence=row.get("confidence"),
        image_embedding=emb,
        lifecycle_state=row.get("lifecycle_state") or "ACTIVE",
        last_referenced_at=row.get("last_referenced_at"),
    )


def _build_ingest_deps(user_id: str) -> dict:
    """Assemble the real segmenter / embed / fetch / insert / touch seams for the ingest.

    Heavy handles (LocalSegmenter + FashionCLIP) are process-cached; the DB seams are per-call.
    Validated end-to-end via scripts/simulate_closet_ingest (dry-run). LocalSegmenter wires all
    three routes — worn/FASHN, non-worn rembg, and jewelry CLIPSeg (ported in #307).
    """
    from services.storage.closet_db import ClosetDatabase

    db = ClosetDatabase()

    def existing_fetch(uid):
        # Dedup only against items the user still has: ACTIVE (in rotation) or ARCHIVED (benched
        # but still owned). Exclude OFFBOARDING/REMOVED — those are mid-deletion / terminal and a
        # fresh sighting must not merge into (nor resurrect) a row being thrown out.
        rows = db.get_user_items(uid, lifecycle_states=["ACTIVE", "ARCHIVED"], include_embeddings=True)
        return [_row_to_seen_item(r) for r in rows]

    def insert_fn(item):
        return db.add_seen_item(**to_add_seen_item_kwargs(item))

    def touch_fn(target, now):
        # A re-sighting refreshes recency. If the matched row was benched (ARCHIVED), seeing the
        # item on camera is evidence it's back in rotation, so resurrect it to ACTIVE first
        # (ARCHIVED -> ACTIVE is a valid lifecycle transition).
        if not target.item_id:
            return
        if (target.lifecycle_state or "ACTIVE") == "ARCHIVED":
            db.update_lifecycle_state(target.item_id, "ACTIVE")
        db.update_item(target.item_id, user_id=target.user_id, last_referenced_at=now)

    return {
        "segmenter": _get_segmenter(),
        "embed_fn": _embed_fn,
        "existing_fetch": existing_fetch,
        "insert_fn": insert_fn,
        "touch_fn": touch_fn,
    }
