"""Covering the silence while she thinks, without asking Hume to speak.

THE PROBLEM. Measured 2026-09-01 over 5 real turns: a coaching turn is 5,171ms median /
7,530ms p90, and ~94% of that is model time (coaching LLM 3,932ms, classifier ~950ms, our
code ~290ms). There is no engineering fix left — streaming is blocked in both directions
(the CLM stream becomes one TTS utterance; `assistant_input` at streaming cadence is
SILENTLY dropped, measured: 3 sentences 400ms apart produced 1 spoken), prompt size
measured SLOWER when shrunk, and the classifier is at its model's floor.

So this is a DESIGN fix for a problem engineering ran out of room on. A stylist does not
answer instantly either — they say "mm, okay" and think. Four seconds of SILENCE reads as
broken; four seconds with something at ~1s reads as considering.

WHAT THIS DELIVERS AND WHAT IT DOES NOT. A signal, not audio. The phone owns playback and
plays a PRE-RENDERED bundled clip through the native audio module — deliberately NOT
`sendAssistantInput`, which is how shop beats speak. Three reasons, in order of how much
they cost to learn:
  - `assistant_input` is dropped when it lands mid-utterance, silently and with no error
    (spokenBeat.ts documents this; I re-measured it).
  - It entangles us with Hume's turn state, where a badly-timed send is Eura talking over
    the user and a refused one is silence — indistinguishable from the phone.
  - It costs a TTS round-trip we do not need. The clip is already rendered and bundled.
Playing locally has none of those failure modes: Hume's audio hub runs `.playAndRecord`
with mode `.videoChat` (AudioHubConfiguration.swift), which engages iOS voice processing,
so the clip is echo-cancelled out of the mic and cannot be heard as a barge-in. That is
also why today's session-ready chime needs no mic mute.

WHY A MODULE AND NOT A LINE IN THE CONTROLLER. Same reason `shop_transport` and
`camera_transport` exist and say so: the controller must not import `api.routes.hume`
(hume imports the controller, and the cycle is real), and the decision needs a testable
seam rather than a mock-the-world integration test. Prod injects a sender that talks to a
real sidecar; a sim injects one that records. Sim and prod cannot drift because there is
only one of them.

CAPABILITY IS CODE, JUDGEMENT IS HERS. Nothing here decides what she says or whether the
turn is worth answering — the classifier already decided the intent, and this only reads
it. `should_ack` is the same class of call as the brevity tier, which eura_persona has
always derived from `_primary_intent`. No regex on the phone, no second opinion about what
the user meant.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from contextvars import ContextVar

logger = logging.getLogger(__name__)

# Set by the Hume door around one CLM request. Fire-and-forget ack tasks inherit ContextVars, so
# revised transcripts with the same Hume message count carry the same identity to the phone.
voice_logical_turn_id: ContextVar[str | None] = ContextVar("voice_logical_turn_id", default=None)

#: The turns worth covering. An ALLOWLIST, not a deny-list, and reused rather than authored.
#:
#: `_KNOWLEDGE_INTENTS` is already the codebase's answer to "is this a real styling turn" — it
#: is the gate `knowledge_selector` uses to decide whether the fashion knowledge layer runs at
#: all. That is the base signal: semantically it means "substantive", and operationally a turn
#: that fires the knowledge layer is usually doing enough work to be worth covering. Intentions
#: with their own spoken lifecycle are excluded below so two valid systems do not stack.
#:
#: Reaching for a private name across packages is a real smell, and the alternative is worse:
#: a second hand-maintained list of fashion intents that drifts from the first the week someone
#: adds an intent to one and not the other. `persona_client._core_section_body` makes the same
#: trade against the prompt module for the same reason. Falls back to empty — no acks, today's
#: silence — rather than to a guess, if the import ever breaks.
try:
    from services.fashion.knowledge_selector import _KNOWLEDGE_INTENTS as _SUBSTANTIVE_INTENTS
except Exception:  # pragma: no cover - import shape changed; degrade to no acks, never to noise
    _SUBSTANTIVE_INTENTS = frozenset()
    logger.warning("ack_transport: could not read the knowledge-intent set — thinking acks are OFF")

# Commerce already owns a spoken lifecycle: the handler returns a search bridge, an unusually
# long search can add one progress beat, and the finished cards carry Eura's narration. Layering
# this generic clip on top produced up to four variants of "I'm working on it" for one request.
# Keep this exception next to the shared allowlist rather than teaching the phone business logic.
_SELF_ACKNOWLEDGING_INTENTS = frozenset({"shop_for_item"})


def should_ack(primary_intent: str | None, *, prior_substantive_turn: bool = True) -> bool:
    """Does this turn deserve a thinking-ack?

    AN ALLOWLIST, so an unknown intent gets NOTHING. That is the opposite of how most gates
    here default, and the asymmetry follows the cost: a missing ack is the silence we have
    today — the status quo, and survivable. A spurious ack is Eura making a noise at someone
    who said "hi", which is a NEW defect this feature introduced. Silence degrades; noise
    offends. An intent invented next quarter therefore stays quiet until someone adds it to
    the knowledge set, which is the same edit that makes the knowledge layer fire for it.

    THE FIRST SUBSTANTIVE TURN GETS ONE TOO, and an earlier version of this did not — the
    mistake is worth recording because it was invisible in unit tests and obvious the moment a
    real session ran. The gate suppressed the session's opening question to avoid colliding
    with her greeting. But `_history_has_substantive_intent` is false after a greeting as well
    (a greeting is not substantive), so in practice the suppressed turn was ALWAYS the user's
    first real ask — measured at 9,641ms against a 5,171ms median, i.e. the single longest wait
    in the session, deliberately left uncovered.

    The collision it was guarding against is already handled where it belongs: `canPlayAck` on
    the phone refuses to play while `agentState === "speaking"`. A backend gate cannot know
    whether she is mid-greeting; the phone can, and does. So this is one guard, not two.

    `prior_substantive_turn` is still accepted so callers need not change and so the intent of
    the parameter survives in the signature, but it no longer gates.
    """
    del prior_substantive_turn  # see above — the collision guard lives on the phone
    if not primary_intent:
        return False
    if primary_intent in _SELF_ACKNOWLEDGING_INTENTS:
        return False
    return primary_intent in _SUBSTANTIVE_INTENTS


#: A sender: (frame_type, payload) -> was it delivered. Prod wires this to the sidecar;
#: a sim wires it to a list. Returns bool rather than raising for the same reason
#: `settle_camera_invoke`'s does — "no phone was listening" is an outcome, not an error.
AckSender = Callable[[str, dict], Awaitable[bool]]


async def deliver_ack(
    sender: AckSender | None,
    primary_intent: str | None,
    *,
    prior_substantive_turn: bool = True,
    log_tag: str = "",
) -> bool:
    """Push the thinking-ack signal, or decline to. Never raises, never blocks the turn.

    NEVER RAISES is load-bearing, not defensive habit. This is called from inside the
    coaching path with the user waiting; a transport that throws here would trade a
    slightly-long silence for a failed turn, which is the wrong direction on every axis
    this feature exists to improve.
    """
    if not should_ack(primary_intent, prior_substantive_turn=prior_substantive_turn):
        return False
    if sender is None:
        # A sim or the text door — no sidecar to speak into. Not a failure.
        return False
    try:
        payload = {"intent": primary_intent or ""}
        if turn_id := voice_logical_turn_id.get():
            payload["turn_id"] = turn_id
        delivered = await sender("thinking_ack", payload)
    except Exception as e:  # pragma: no cover - transport is injected and faked in tests
        logger.warning(f"[{log_tag}] thinking_ack push failed (non-fatal): {type(e).__name__}: {e}")
        return False
    logger.info(f"[PIPELINE] stage=thinking_ack | intent={primary_intent} | delivered={delivered}")
    return bool(delivered)


def fire_ack(
    sender: AckSender | None,
    primary_intent: str | None,
    *,
    prior_substantive_turn: bool = True,
    log_tag: str = "",
) -> asyncio.Task | None:
    """Fire-and-forget wrapper. Returns the task so a caller can hold a reference.

    THE TASK MUST BE HELD BY THE CALLER. asyncio keeps only a weak reference to a bare
    `create_task`, so an un-held task can be garbage collected mid-flight — the controller
    already learned this and keeps `_pending_bg_tasks` for exactly this reason. Returning
    the task instead of swallowing it is what lets the caller comply.

    Awaiting this would defeat the whole feature: the point is that the ack overlaps the
    coaching call, not that it precedes it.
    """
    if not should_ack(primary_intent, prior_substantive_turn=prior_substantive_turn):
        return None
    return asyncio.create_task(
        deliver_ack(
            sender,
            primary_intent,
            prior_substantive_turn=prior_substantive_turn,
            log_tag=log_tag,
        )
    )
