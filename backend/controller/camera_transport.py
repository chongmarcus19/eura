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
        return "invoke_pushed"

    logger.warning(f"{prefix}Eura invoked the camera but NO live phone was listening (#385 shape)")
    state.record_camera_event("invoke_undelivered")
    return "invoke_undelivered"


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

    if declined:
        state.camera_declined = True
        state.record_camera_event("declined")
        recorded.append("declined")
        logger.info(f"{prefix}User declined the camera — Eura will stop offering")

    return recorded
