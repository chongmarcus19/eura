"""The camera decisions that were living in the transport.

Prod's post-turn "did her ask for the camera actually reach a phone?" logic, and the writes that
happen when the handset reports back, were both implemented *inside* `api/routes/hume.py` — which
is BELOW the layer every simulator enters at. A sim calls `process_user_request()` and returns, so
none of it ran. Two consequences, both of which shipped:

  - `last_invoke_landed()` read False after every *simulated* invoke, because nothing ever wrote
    the event that answers it. A green loop, a red sim.
  - Bug #385 — she invokes, the message goes to a Session with no websocket, the screen stays
    black — was STRUCTURALLY UNREACHABLE in the sim. The routing that broke had no sim coverage
    at all, which is exactly why a device found it and we didn't.

And because the logic was unreachable, three sims each grew their own copy of parts of it, which
disagreed: `eura_mcp` wrote none of the invoke events, `evals/camera_loop.py` hand-wrote all of
them, and `eura_mcp.set_camera` could *un*-set `camera_declined` — something prod cannot do. That
is the same two-fork disease that produced the original camera-invite-regex bug, just spread wider.

So it lives here, and both doors call it. Prod hands `settle_camera_invoke` a sender that talks to
a real sidecar; a sim hands it one that reports whether a pretend phone was listening. Same flags,
same event trail, same verdict. Sim and prod cannot drift, because there is only one of them.

Capability is code's business; judgement is hers. Nothing here decides whether Eura *should* look —
she already decided that, and the controller recorded it on `state.camera_invoked`. This only
resolves her decision into what physically happened to it.
"""

import logging
from collections.abc import Awaitable, Callable

logger = logging.getLogger(__name__)

# An async "did a phone take this?" — returns True when a live handset received the invoke.
DeliverFn = Callable[[], Awaitable[bool]]


# Strong references to in-flight milestone writes. asyncio holds only a WEAK reference
# to a running task, so without this the write can be garbage-collected mid-flight and
# the milestone silently never lands — the same reason `turn_record_store._INFLIGHT` and
# `MiraController._pending_bg_tasks` exist.
_MILESTONE_TASKS: set = set()


def _note_first_camera_use(state) -> None:
    """Record `first_camera_use` off the voice path. Never raises, never blocks.

    Fire-and-forget on a thread: this runs inside the invoke settle, which is on the
    turn's critical path, and a funnel row must never add a DB round-trip to it.
    """
    try:
        import asyncio

        from services.observability import session_activity
        from services.storage.closet_db import ClosetDatabase

        user_id = getattr(state, "user_id", None)
        if not user_id:
            return
        task = asyncio.create_task(
            asyncio.to_thread(session_activity.record_milestone, ClosetDatabase(), user_id, "first_camera_use")
        )
        _MILESTONE_TASKS.add(task)
        task.add_done_callback(_MILESTONE_TASKS.discard)
    except Exception:  # pragma: no cover — telemetry never gates the camera
        pass


async def settle_camera_invoke(controller, deliver: DeliverFn, *, log_tag: str = "") -> str | None:
    """Turn HER decision to look into the record of what actually happened to it.

    Returns the event kind recorded, or None when she didn't ask this turn:

      "invoke_skipped"     — a camera is already on screen. She asked twice (Hume splits one
                             utterance into two turns and she can invoke on both), and a second
                             camera cannot open on top of the first. Don't push.
      "invoke_pushed"      — a live phone took it.
      "invoke_undelivered" — she asked and nobody was listening. THE #385 SIGNATURE. Not fatal
                             (she still said the words) but the camera will not open, so it is
                             recorded loudly rather than lost.

    Note that "invoke_pushed" alone does NOT satisfy `last_invoke_landed()` — pushed is not the
    same as appeared. Only the phone reporting back ("opened"/"declined"/"unavailable"/"shown")
    closes that loop. That asymmetry is the whole point of the trail.
    """
    state = controller.state
    if not getattr(state, "camera_invoked", False):
        return None

    prefix = f"[{log_tag}] " if log_tag else ""

    if getattr(state, "camera_open", False):
        logger.info(f"{prefix}Eura invoked the camera but it's ALREADY OPEN — skipping")
        state.record_camera_event("invoke_skipped")
        return "invoke_skipped"

    delivered = await deliver()
    if delivered:
        logger.info(f"{prefix}Eura invoked the camera -> pushed to the phone")
        state.record_camera_event("invoke_pushed")
        # THE FIRST DURABLE CAMERA SIGNAL. Until now camera invokes existed only as
        # in-memory `camera_events` and log lines, which is why "camera invocation is
        # tracked" and "camera invocation reads zero" were both true.
        #
        # ON `invoke_pushed` ONLY — the one outcome that means a live phone took it and
        # the camera actually opened. `invoke_skipped` is already-open and
        # `invoke_undelivered` is the #385 shape, nobody listening; counting either would
        # credit the user with a camera use they never saw.
        _note_first_camera_use(state)
        return "invoke_pushed"

    logger.warning(f"{prefix}Eura invoked the camera but NO live phone was listening (#385 shape)")
    state.record_camera_event("invoke_undelivered")
    return "invoke_undelivered"


def receive_invocation_frame(
    controller,
    frame_bytes: bytes,
    *,
    log_tag: str = "",
    camera_mode: bool = True,
    prewarm: bool = True,
    provenance: str = "camera",
) -> bool:
    """A photo from an invocation just landed. The frame-arrival half of the transport.

    `camera_mode=False` is THE TEXT DOOR (api/routes/conversation.py). An attached photo in text is
    the same product event — he showed her a fit — but it is NOT a camera invocation: no camera
    opened, and Camera Mode would send the rating path down the parallel/partial arm, whose reply is
    a DEFERRAL ("Got it, brunch. Let me take a closer look."). That works in voice, where she speaks
    again seconds later. In text, request/response, it leaves him holding a non-answer until he types
    again. So text takes the two halves that are transport-independent — SUPERSEDE the stale verdict
    and START the reasoner — and skips the two that are camera-specific (Camera Mode, and the
    "shown" camera-trail event, which records that she asked and a camera answered; neither happened).

    `prewarm=False` goes with it once the TEXT path runs the fork SYNCHRONOUSLY (board #488): the
    turn computes its own verdict, so starting a background one at attach time would duplicate a
    ~42s pipeline and put two writers on set_verdict for the same frame. The SUPERSEDE still runs —
    that is what keeps a stored verdict from outliving its photo, and text stores verdicts precisely
    so a follow-up about the same photo is instant (#488).

    The supersede is why this is a FIX and not just plumbing: the text door previously called a bare
    `set_frame`, so a verdict computed for a PREVIOUS photo stayed in session state. The fork
    narrator's staleness guard keys on the OCCASION, not the frame, so with the fork flag on, a new
    text-attached photo could be answered with the previous photo's read — and the text path never
    re-warms, so it would not self-correct.

    `settle_camera_invoke` extracted the "did her ask reach a phone?" half. This is its mirror —
    what happens when the phone answers with an actual photo — and it was still inlined in two
    places that had drifted apart: `closet_ingest.spawn_invocation_frame` called
    `MiraController.set_frame`, while `eura_mcp` called `SessionState.set_frame`. Those are NOT the
    same method. The controller's one additionally fires `_pre_score_frame()`; the state's does not.
    So the sim could never exercise speculative scoring, and nobody noticed, because the sim looked
    green.

    ENTERING CAMERA MODE IS THE POINT. `camera_active` is described in fsm_session as "the SINGLE
    SOURCE OF TRUTH for Voice Mode vs Camera Mode" — and until now NOTHING in production ever set it
    True. Not hume.py, not the sidecar, not the FSM. `MiraController.set_camera()` was called only by
    tests and two dev scripts. So every branch behind it had never run for a real user: the parallel
    scoring architecture, the Case-A occasion gate, and `_pre_score_frame` — speculative scoring that
    starts the moment the photo lands, before she is even asked, and whose whole reason to exist is
    to make the rate-me turn fast. Built, shipped, never fired. closet_ingest's own comment said "the
    FSM already flips camera_active from the transcript"; it does not, and never did.

    Order matters: Camera Mode must be on BEFORE set_frame, because set_frame is what fires the
    speculative read. Both are synchronous with no await between them, so no turn can slip into the
    window where the mode is on and the photo is not yet in hand (which would send the rating path
    down its `no_frame` error arm instead of coaching blind).

    Returns True when the frame was set. Never raises — a broken photo must not cost the turn.
    """
    if not frame_bytes:
        return False
    prefix = f"[{log_tag}] " if log_tag else ""

    # Camera Mode ON first — set_frame reads it to decide whether to pre-score. But it is a SEPARATE
    # try on purpose: entering Camera Mode is an optimisation, landing the photo is the product. If
    # this throws, we lose speculative scoring and nothing else. Folding the two together cost the
    # photo the first time I wrote it, and test_spawn_invocation_frame_sets_rate_me_photo_even_when_
    # ingest_disabled caught it — the frame must land no matter what else fails.
    if camera_mode:
        try:
            controller.set_camera(True)
        except Exception:
            logger.debug(f"{prefix}could not enter Camera Mode (no speculative scoring)", exc_info=True)

    try:
        controller.set_frame(frame_bytes, provenance=provenance)
    except Exception:
        logger.exception(f"{prefix}invocation frame: set_frame failed (rate-me photo not set)")
        # Back out of Camera Mode. Camera Mode with no photo is the one combination the rating path
        # cannot survive: `if not current_frame: if not camera_active -> coach blind, else -> return
        # the "no_frame" ERROR`. Leaving the flag on after the photo failed to land would turn a
        # graceful blind coach into an error message, which is a worse turn than the one we started
        # with. (No-op on the text door, which never entered it.)
        if camera_mode:
            try:
                controller.set_camera(False)
            except Exception:
                logger.debug(f"{prefix}could not leave Camera Mode after a failed set_frame", exc_info=True)
        return False

    # They actually showed her something — the event that closes the loop: she asked, a camera
    # opened, a photo came back. Recorded SEPARATELY from set_frame: folded into the try above, a
    # broken trail would log "set_frame failed" and send someone hunting a photo bug that isn't there.
    if camera_mode:
        try:
            controller.state.record_camera_event("shown")
        except Exception:
            logger.debug(f"{prefix}invocation frame: could not record 'shown' on the trail", exc_info=True)

    # SUPERSEDE the previous outfit's reasoner verdict (fork flag-ON gate; fable review of #470). A new
    # invocation frame is a NEW look — a stale fork verdict must never be voiced for it. Clearing it here
    # makes the next rating turn RE-WARM the reasoner for THIS frame (the pre-warm gates on
    # get_verdict() is None). This is the behaviour set_verdict / session_state docstrings already
    # claimed ("superseded by a new camera read") but prod code did not honour.
    try:
        controller.state.set_verdict(None)
    except Exception:
        logger.debug(f"{prefix}invocation frame: could not clear the stale verdict", exc_info=True)

    # FIRE-AT-FRAME-ARRIVAL (board #470): kick the background reasoner off THIS frame now, so its
    # considered verdict is ready a beat or two before the user's rating turn instead of only starting
    # then. Fork-gated + fire-and-forget inside the controller hook; a SEPARATE try because the
    # head-start is an optimisation and landing the photo is the product — a prewarm miss must not
    # cost the frame. Ordered AFTER the supersede so it warms for the NEW look, not the cleared one.
    if prewarm:
        try:
            controller.prewarm_reasoner_from_frame()
        except Exception:
            logger.debug(f"{prefix}invocation frame: reasoner prewarm-on-frame skipped", exc_info=True)
    return True


def apply_camera_feedback(
    controller,
    *,
    available: bool | None = None,
    open: bool | None = None,
    declined: bool | None = None,
    log_tag: str = "",
) -> list[str]:
    """What the phone knows and Eura can't. Writes the flags AND the trail.

    Only the arguments you pass are touched. Returns the event kinds recorded.

    `declined` is deliberately TRUTHY-ONLY: a phone can tell us the user turned a look down, and
    it has no way to tell us they un-turned-it-down. The sim used to be able to set it back to
    False, which let a scenario walk into a camera invite prod would never produce. Clearing a
    decline is what starting a new session is for.

    The SILENT no matters as much as the spoken one — a user who opens the camera and closes it
    without showing her has declined, and without this she'd never know and would happily ask again.
    """
    state = controller.state
    prefix = f"[{log_tag}] " if log_tag else ""
    recorded: list[str] = []

    if available is not None:
        state.camera_available = bool(available)
        kind = "available" if available else "unavailable"
        state.record_camera_event(kind)
        recorded.append(kind)
        # Granting permission later should un-silence her — a reversed no is not a no.
        logger.info(f"{prefix}Camera {'available' if available else 'UNAVAILABLE'}")

    if open is not None:
        # Only the phone knows whether a camera is actually on screen. Without this the backend is
        # blind to its own effect: it pushes an invoke, never learns whether one appeared, and
        # pushes another into an already-open camera.
        state.camera_open = bool(open)
        kind = "opened" if open else "closed"
        state.record_camera_event(kind)
        recorded.append(kind)
        logger.info(f"{prefix}Camera {'OPEN' if open else 'closed'}")

        if not open:
            # The sheet came down — back to Voice Mode. Camera Mode is entered by a photo ARRIVING
            # (receive_invocation_frame), not by the camera opening, so there is nothing to turn on
            # here; there is only something to turn off.
            #
            # It has to be turned off, and this is the only honest place to do it. Camera Mode
            # still selects the parallel/partial rating architecture, so a flag stuck on after the
            # camera is gone sends later turns down an arm built for a live camera.
            #
            # (This comment used to justify itself by the 30s stale-frame guard the rating path
            # skipped while camera_active. That guard is gone — board #497 R1: a captured frame is
            # that outfit until replaced or the session ends. The reason to turn the flag off is
            # now the architecture it selects, not a timer it bypassed.)
            try:
                controller.set_camera(False)
            except Exception:
                logger.debug(f"{prefix}could not leave Camera Mode on close", exc_info=True)

    if declined:
        state.camera_declined = True
        state.record_camera_event("declined")
        recorded.append("declined")
        logger.info(f"{prefix}User declined the camera — Eura will stop offering")

    return recorded
