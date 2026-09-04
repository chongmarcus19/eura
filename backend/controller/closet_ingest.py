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

from controller.camera_transport import receive_invocation_frame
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
_ingest_tasks: set[asyncio.Task] = set()


async def drain_ingest_tasks() -> None:
    """Cancel and await all in-flight ingest tasks.

    Called from _finalize_session_end so lingering CV work does not survive
    disconnect and bill us for frames nobody will see the result of.
    """
    if not _ingest_tasks:
        return
    pending = list(_ingest_tasks)
    for t in pending:
        t.cancel()
    results = await asyncio.gather(*pending, return_exceptions=True)
    cancelled = sum(1 for r in results if isinstance(r, asyncio.CancelledError))
    logger.info("drain_ingest_tasks: %d tasks drained (%d cancelled)", len(pending), cancelled)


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
    should_persist=None,
) -> dict:
    """Extract seen items from one frame and persist each with dedup-on-add. Pure glue.

    Seams (all injected so this stays offline/testable):
        existing_fetch(user_id) -> list[SeenItem] : the user's closet (with image_embedding).
        insert_fn(item) -> item_id                : persist a new row (closet_db.add_seen_item).
        touch_fn(target, now) -> None             : bump recency (and resurrect ARCHIVED) on a
                                                    merge (optional).

    `should_persist()` is W1's write policy, checked ONCE after extraction and before any row is
    written. None means "always", which is every pre-existing caller's behaviour unchanged.

    WHY AFTER EXTRACTION RATHER THAN BEFORE. The policy depends on what the REASONER made of
    the frame, and the reasoner is a separate, faster pipeline — this CV read runs for tens of
    seconds against its ~12s. Checking up front would mean waiting on it, and this path must
    never block. Checking here costs one wasted extraction on a bad frame and keeps the bad
    rows out of the closet, which is the trade the write policy exists to make: seen items land
    at high confidence and decay slowly, so a bad frame's rows are silent, cumulative, and
    outlive the session.

    Returns a summary dict. A segmenter that raises propagates to the caller (spawn_closet_ingest
    catches it); per-item extract/persist failures are absorbed by extract_seen_items.
    """
    now = now or datetime.now(timezone.utc)
    items, meta = extract_seen_items(
        frame, segmenter=segmenter, embed_fn=embed_fn, vision_fn=vision_fn, user_id=user_id, max_items=max_items
    )
    # W1 — the write policy. Evaluated once, and its refusal is REPORTED rather than silent:
    # "nothing was extracted" and "we extracted and declined to keep it" are different facts,
    # and a summary that conflated them would make the policy impossible to audit.
    persist_ok = True
    if should_persist is not None:
        try:
            persist_ok = bool(should_persist())
        except Exception:  # noqa: BLE001 — an unreadable policy must not drop a good frame
            persist_ok = True
    if not persist_ok:
        logger.info(
            "closet ingest: user=%s extracted=%d WITHHELD — the look was not readable, so these "
            "rows would be high-confidence garbage that outlives the session",
            user_id,
            len(items),
        )
        return {
            "user_id": user_id,
            "extracted": len(items),
            "inserted": 0,
            "merged": 0,
            "withheld": True,
            "meta": meta,
            # cv_context is withheld TOO, and that is the half that reaches speech. On a
            # reasoner vision failure this is very plausibly where the "closet-sourced garments"
            # finding came from: _build_coaching_context feeds cv_context.items into the
            # coaching turn, so garments from an unreadable frame become garments she talks
            # about. Blocking the write and leaking the context would fix the quieter half.
            "cv_context": None,
        }
    existing = list(existing_fetch(user_id) or [])
    inserted = merged = 0
    worn: list[str] = []  # every garment seen on the body this frame -> cv_context.items
    matches: list[str] = []  # of those, the ones already in his closet (nameable) -> closet_matches
    for item in items:
        # These were just seen right now — stamp recency so the row isn't written with
        # last_referenced_at NULL (which would make decay / recency-ordering inert for it).
        if item.last_referenced_at is None:
            item.last_referenced_at = now
        if item.name:
            worn.append(item.name)
        result = persist_seen_item(item, existing, insert_fn=insert_fn, touch_fn=touch_fn, now=now)
        if result.inserted:
            inserted += 1
            # In-frame dedup: a second near-identical crop in the SAME frame now sees the first.
            existing.append(item)
        elif result.action == "merged":
            merged += 1
            # A merge means the sighting matched an item he already owns — a closet piece Eura
            # can name ("that navy blazer you showed me"), so it rides cv_context.closet_matches.
            if result.target is not None and result.target.name:
                matches.append(result.target.name)
    # cv_context: what the camera saw on the body, in the shape _build_coaching_context reads. Built
    # from the SAME extract the persist above ran on (one CV read feeds both the closet write and the
    # coaching turn's outfit awareness). `cold_identified` = something new (not previously owned).
    cv_context = {"items": worn, "closet_matches": matches, "cold_identified": inserted > 0}
    logger.info("closet ingest: user=%s extracted=%d inserted=%d merged=%d", user_id, len(items), inserted, merged)
    return {
        "user_id": user_id,
        "extracted": len(items),
        "inserted": inserted,
        "merged": merged,
        "meta": meta,
        "cv_context": cv_context,
    }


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


def spawn_invocation_frame(session, controller, frame_bytes: bytes) -> None:
    """Handle an EXPLICIT-INVOCATION camera frame (the ``0x03`` add-to-context wire type — the user
    said "rate me" / "look at this", so this frame is meant to be reacted to, not just archived).
    Fans the one frame out to the paths a passive frame doesn't reach:

      1. hands the frame to camera_transport.receive_invocation_frame, which sets it on the
         controller (so the rate-me scorer has a photo) AND enters Camera Mode. Cheap, synchronous,
         no CV — works regardless of the ingest flag. NOTE: this comment used to claim "the FSM
         already flips camera_active from the transcript." It does not, and never did — nothing in
         prod set camera_active True until this call. Entering Camera Mode on frame-arrival is what
         finally turns on the speculative-scoring path the flag was built to gate.
      2. runs the closet-ingest CV read ONCE and stashes the result as cv_context on the shared
         controller (``state.latest_cv_context``) so the NEXT coaching turn is aware of the outfit,
         plus the normal closet persist. This half rides ``CLOSET_INGEST_ENABLED`` + the CV deps and
         is a graceful no-op (cv_context stays None) when off — same ship-safety as passive ingest.
      3. acks the phone (``invocation_frame_ready``) once the read has landed. The frame arrives on
         the sidecar socket but the turn that makes Eura *speak* about it arrives on the Hume socket
         — two sockets, no ordering between them. Without this ack the phone would prompt her while
         the CV read is still in flight and she'd answer about a photo she hasn't finished looking
         at. Always acked, including when the CV half is off/skipped, so the phone is never left
         waiting on a message that will never come.

    Never blocks the voice path, never raises into the caller. `controller` may be None (no cached
    controller yet) — then only the flag-gated CV read is attempted (against the session's user_id).
    """
    if controller is not None and frame_bytes:
        # One function, both doors — the same reason settle_camera_invoke exists. This used to be
        # inlined here AND (differently) in eura_mcp, which is how the sim ended up calling
        # SessionState.set_frame instead of MiraController.set_frame and silently losing speculative
        # scoring. It also enters Camera Mode, which nothing in prod had ever actually done.
        receive_invocation_frame(controller, frame_bytes, log_tag=getattr(session, "user_id", "") or "")

    # Ack NOW, not after the CV read. The phone is holding Eura's turn until it hears this, and the
    # ONLY thing it's really waiting on is "the photo is on the controller" — which set_frame just
    # did, synchronously. Her reply doesn't need the ingest read: the analyze/rate path runs its own
    # vision call on this same frame. The ingest read is a much heavier pipeline (segment → classify
    # → embed → persist) that runs for tens of seconds; the first device test sat through 8s of dead
    # air waiting on it and then timed out anyway. It lands as cv_context for the NEXT turn (fresh
    # for 120s), which is what it was always actually for.
    _spawn_ack(session, frame_set=controller is not None and bool(frame_bytes))

    user_id = getattr(session, "user_id", None)
    if not _ingest_enabled() or not user_id:
        if not user_id:
            logger.debug("invocation frame skipped CV read — no user_id on session")
        return
    task = asyncio.create_task(_run_invocation_cv(session, user_id, controller, frame_bytes))
    _ingest_tasks.add(task)
    task.add_done_callback(_ingest_tasks.discard)


async def _send(session, message: dict) -> None:
    """Push a message to the phone. Never raises — a dropped message costs Eura some detail, but an
    exception here would cost the user the whole interaction. A session that can't send (tests, a
    torn-down socket) is a silent skip.
    """
    send = getattr(session, "send", None)
    if send is None:
        return
    try:
        await send(message)
    except Exception:
        logger.debug("invocation message send failed: %s", message.get("type"), exc_info=True)


def _spawn_ack(session, *, frame_set: bool) -> None:
    """Release the phone: the photo is on the controller, so Eura's turn can go.

    Deliberately does NOT wait for the ingest CV read — see spawn_invocation_frame. No running loop
    (sync callers, tests) means there's nothing to schedule on and nobody waiting, so skip rather
    than raise into the frame path.
    """
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    task = loop.create_task(_send(session, {"type": "invocation_frame_ready", "frame_set": frame_set}))
    _ingest_tasks.add(task)
    task.add_done_callback(_ingest_tasks.discard)


async def _run_invocation_cv(session, user_id: str, controller, frame_bytes: bytes) -> None:
    """Run the ingest CV read off the event loop and stash its cv_context on the controller for the
    NEXT coaching turn (also persists to the closet — it's the same ingest).

    Nothing is waiting on this: the phone was released the moment the frame was set, and Eura has
    already spoken from her own vision read of the same photo. This is the slow enrichment pass —
    it tells the next turn what's on the body. Fire-and-forget; the phone is only notified so the
    latency is visible in the logs.
    """
    cv_items = 0
    try:
        deps = _build_ingest_deps(user_id)

        def _policy() -> bool:
            """W1 — may this frame write to the closet?

            Read at CHECK time, not at spawn time: the reasoner classifies the look while this
            CV read is still running, so by the time extraction finishes the answer usually
            exists. Absent (a look still in flight, or no reasoner on this path) it permits the
            write, because withholding on an unknown is how a working feature goes quiet.
            """
            from controller.look_state import may_write_closet

            # A8 (Phase E) — A THIRD PARTY'S CLOTHES ARE NOT HIS WARDROBE.
            #
            # F11: five of five third-party photos were accepted as the user. Everything he
            # shows her lands in the closet as a SEEN item at high confidence, so a celebrity
            # shot he was asking about becomes a garment she believes he owns and will
            # reference by name three sessions later. The refusal is cheap and the contamination
            # is not: a seen item outranks a heard one and decays slowly.
            #
            # UNKNOWN STILL WRITES, matching the permissive default below it and Marcus's
            # ruling: a tripod shot of the user reads the same as a candid, and refusing on an
            # unknown would quietly stop the closet learning from ordinary photos -- which is
            # how a working feature goes silent.
            # LIFTED TO `look_state.subject_is_third_party` (B3). It was inline here and a
            # SECOND guard on the same frame needed the same fact -- the body-claim licence in
            # `_has_body_facts` -- so a copy would have been the third-party question answered
            # in two places by two authors, which is failure family 3's exact shape.
            from controller.look_state import subject_is_third_party

            _v = getattr(getattr(controller, "state", None), "get_verdict", lambda: None)()
            if subject_is_third_party(_v):
                logger.info("[CLOSET_INGEST] refused | reason=subject_is_not_the_user")
                return False

            st = getattr(getattr(controller, "state", None), "look_state", None)
            return True if st is None else may_write_closet(st)

        summary = await asyncio.to_thread(ingest_frame, frame_bytes, user_id=user_id, should_persist=_policy, **deps)
        cv = summary.get("cv_context")
        if controller is not None and cv is not None:
            # Ingest is intentionally asynchronous. If another photo arrived while this read was
            # running, its result must not overwrite the newer frame's empty/fresh context.
            current_frame = getattr(controller.state, "current_frame", None)
            if current_frame == frame_bytes:
                controller.state.set_cv_context(cv)  # stamps the time so coaching can age it out
            else:
                logger.info("invocation cv read discarded: user=%s reason=frame_superseded", user_id)
        cv_items = len((cv or {}).get("items", []))
        logger.info("invocation cv read done: user=%s cv_items=%d", user_id, cv_items)
    except Exception:
        logger.exception("invocation cv read failed for user=%s (frame dropped)", user_id)
    finally:
        # Informational only — the phone is NOT holding her turn on this one.
        await _send(session, {"type": "invocation_cv_ready", "cv_items": cv_items})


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
