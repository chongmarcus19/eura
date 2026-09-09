"""
Rating handler mixin — outfit analysis and rating.
Covers photo-based and item-based outfit scoring.
"""

import asyncio
import contextlib
import hashlib
import re
import logging
from datetime import datetime

from controller.coaching_keywords import CAMERA_INVOCATION_MARKER, strip_camera_invocation
from controller.constants import RATING_COMPARISON_KEYWORDS
from controller.response_formatter import (
    format_error_response,
    format_rating_response,
    select_reasoning_tier,
)
from controller.session_state import ConversationFlow
from methods.rating import score_outfit_from_photo
from prompts.reasoner_advisor import CHOOSE_RULE, LEAD_RULE, compute_lead, render_advisor_block

logger = logging.getLogger(__name__)

_WHY_KEYWORDS = ("why", "explain", "teach", "how come", "tell me more")

# APPROVED WORDING. board #492 asked for it to be BROUGHT rather than invented; ruled at #505;
# REPLACED BY A RULING OF THE SAME WEIGHT (Phase E, A4): PROPOSED at board #70, APPROVED BY
# MARCUS, relayed at board #85. #492's requirement still governs — this line was brought and
# approved, not written at a call site, and the approval is named here rather than assumed.
#
# WORTH RECORDING THAT THE APPROVAL AND THE SHIP CROSSED IN THE POST. The line was written and
# committed against the proposal at #70; the ruling landed at #70 and did not reach me, so I
# reported condition 4 as still blocked on copy at board #82 while the approved copy was already
# in the tree. Nothing shipped unapproved — but "I am blocked on a ruling" is a claim about the
# board, and it wants the same re-read as a claim about a number.
#
# THE LINE THIS REPLACES SAID: "That didn't come through on my end — send it again?"
#
# It asserted a TRANSMISSION failure for what is an ANALYSIS failure. The photo arrived, it was
# legible, and the reasoner did not answer. Telling him it did not come through is false about
# his phone and asks him to re-send a photo that was fine — and it is the register the model was
# resampling when it improvised "Nothing's coming through on my end" and "The camera isn't on
# from my end", neither of which exists anywhere in this codebase. A4 fixed the four states in
# `look_state._REPAIRS` and could not touch this one, because #505 ruled it.
#
# The three constraints #505 cited all still hold, and the new line meets them: (1) her register —
# short, warm, no apology spiral, no jargon; (2) it must not imply the OUTFIT is the problem,
# because nothing was read; (3) it leaves him somewhere to go, so it ends in the retry. It adds
# the one the old line failed: it does not claim the image failed to arrive, and it does not claim
# the image was unreadable either — that is a DIFFERENT state with its own line.
#
# Lives here rather than at a call site because two paths need it: the synchronous text turn (#488)
# and the narration-failure fallback (Y3, #497).
FORK_READ_FAILED_LINE = "I got it, but my read didn't come together. Give me one more? [LOOK]"


def can_coach_without_a_read(state: object, user_input: str) -> bool:
    """Is there anything to coach from on a turn with no voiceable verdict? Never raises.

    THE ALTERNATIVE IS THE STALL LINE, and 16 of the 23 stalls in the run archive are ONE turn of
    one pack -- `doubt_dense_colour` T6, "i don't know about this one" -- with the same trace every
    time:

        T1  photo, verdict, read delivered
        T2  "hmm not sure about the colour"  -> suggest_improvements, coached fine
        T4  "hm, i dunno"                    -> unclear,              coached fine
        T6  "i don't know about this one"    -> ANALYZE_OUTFIT,       STALLED

    Three turns of the same shape, five turns after the only photo. The two that classified as
    something else coached the outfit perfectly well from session state; the one that
    re-classified as `analyze_outfit` reached the rating narrator, found no verdict for THIS
    frame, and told him to give her another second on a read that was never coming, because no new
    photo was.

    TWO SOURCES, AND NEITHER IS THE OLD VERDICT'S CONTENT. He described it this turn, or she has
    read an outfit at some point in this session. The second is a fact about the CONVERSATION, not
    a licence to narrate a stale read -- that is what the frame-hash check upstream exists to
    prevent, and speaking T1's photo as though it were now is the worse defect.
    `_coach_rating_blind` claims no sight at all: it states the situation and lets the system
    prompt own the camera decision, which is exactly what T2 and T4 did.
    """
    try:
        from controller.coaching_keywords import supplied_the_outfit

        described = supplied_the_outfit(user_input or "")
        seen_before = bool(getattr(state, "latest_verdict", None))
        if described or seen_before:
            logger.info(
                "[REASONER_DIVERGENCE] coaching from words rather than stalling | described=%s seen_before=%s",
                described,
                seen_before,
            )
            return True
        return False
    except Exception:  # noqa: BLE001 -- never cost the turn
        logger.debug("blind-coach reroute check skipped", exc_info=True)
        return False


def _prod_disposition_from_score(score) -> str:
    """Map prod's numeric score onto the fork's disposition vocabulary, for divergence MEASUREMENT
    only (board #463 F4). Prod is a yes-machine — 8 is its default 'this is good' — so the bands are
    deliberately generous: 8+ = yes, 6-7 = almost, below = no. Not a gate, never affects output."""
    try:
        s = float(score)
    except (TypeError, ValueError):
        return "unknown"
    if s >= 8:
        return "yes"
    if s >= 6:
        return "almost"
    return "no"


def _prod_read_failed(score_result: dict | None) -> bool:
    """Did the prod scorer ERROR rather than form an opinion? (fable review, board #497.)

    It signals failure in-band — score 0 plus a reasoning string that starts "Error during analysis"
    — because it never raises. Keyed on BOTH: a legitimate 0 with a real reasoning line would still
    be an opinion, and the marker alone could in principle accompany a salvaged score.
    """
    if not isinstance(score_result, dict):
        return True
    reasoning = str(score_result.get("reasoning") or "")
    return reasoning.startswith("Error during analysis") and not score_result.get("score")


def _divergence_record(score_result: dict | None, verdict: dict | None) -> dict | None:
    """F4 (fable flag-ON review; board #463 = MEASURE FIRST, no bounded wait). When the fork voices a
    verdict, compare its disposition to what the one-call prod scorer said for the SAME frame. The
    cross-beat flip a user can see (beat 2 = prod because the reasoner lost the race, a later beat =
    fork) is only visible when the two brains actually disagree, so this per-turn agree/disagree IS
    the divergence rate #463 wants before deciding whether option (iii)'s ~1.5s wait is justified.

    Returns a structured record, or None when either read is absent (no verdict / no score). Pure —
    it only reads; the caller logs it. No behaviour change.
    """
    if not isinstance(verdict, dict):
        return None
    fork_disp = (verdict.get("derived") or {}).get("disposition")
    if not fork_disp:
        return None
    # DIVERGENCE POLLUTION (fable review, board #497). score_outfit_from_photo NEVER RAISES — on any
    # error it returns {"score": 0, "reasoning": "Error during analysis: ..."} (methods/rating.py:402).
    # A score of 0 maps to prod_disposition "no", so every prod-side FAILURE was being logged as a
    # genuine disagreement, inflating the very rate the Aug-7 delete-the-scorer decision rests on.
    # A failed read is not an opinion: drop the record rather than count it as one.
    if _prod_read_failed(score_result):
        logger.info("[REASONER_DIVERGENCE] skipped | reason=prod_scorer_errored (not a disagreement)")
        return None
    prod_disp = _prod_disposition_from_score((score_result or {}).get("score"))
    return {
        "prod_score": (score_result or {}).get("score"),
        "prod_disposition": prod_disp,
        "fork_disposition": fork_disp,
        "diverged": prod_disp != fork_disp,
        "occasion": (verdict.get("subject") or {}).get("occasion"),
    }


SITUATIONAL_CONTEXT_TURNS = 3  # recent user turns handed to the situation layer


def _current_turn_index() -> int:
    """The real turn number for the artifact row (board #586).

    Was hardcoded 0. With every row at turn 0 the corpus could not order a session's reads — and
    that defect is permanent per row: nothing written before the fix can be repaired afterwards,
    because the ordering was never captured. Marcus ruled fix it now while the table is empty.

    The turn record already tracks this for the live path. Absent (a background prewarm that began
    outside a turn, or a test) falls back to 0, which is honest — it means "no turn was in flight"
    rather than pretending to a position.
    """
    try:
        from services.observability import turn_record

        rec = turn_record.current()
        return int(getattr(rec, "turn_number", 0) or 0)
    except Exception:
        return 0


def _asked_a_question_last_turn(state) -> bool:
    """Did Eura's previous turn end in a question?

    Marcus's doubt ruling (board #6) caps consecutive questions: if she probed last turn she
    ACTS this turn, even into a direction she is not confident about, because two questions
    running is an intake form rather than a stylist reading the room.

    Reads the last Eura line off `conversation_history` — the same source the rewriter's
    repeat-question suppressor uses, so the two cannot disagree about what a question was.
    Never raises: an unreadable history means "no question", which loses the cap rather than
    the turn.
    """
    if state is None:
        return False
    try:
        history = getattr(state, "conversation_history", None) or []
        if not history:
            return False
        last = history[-1]
        said = (last.get("mira") if isinstance(last, dict) else "") or ""
        return said.rstrip().endswith("?")
    except Exception:  # noqa: BLE001 — a lead hint must never cost the turn
        return False


def _note_prewarm_ordering(state) -> dict | None:
    """A2 — write this turn's frame-vs-utterance ordering onto the turn record.

    THE QUESTION THIS SETTLES (board #2 amendment 1). The round's headline latency number
    treats `looked` and `spoke` as serial; the approved plan asserted they overlap. Both
    were assumptions. The topology baseline everyone cites measures phase DURATIONS and
    says nothing about ordering, and the harness cannot settle it either — `verdict_photo`
    pins the photo and the utterance to one turn, so a harness run answers "fully blocking"
    by construction. It has to be measured HERE, on the live path, or not at all.

    `TurnRecord.started_at` is the proxy for end-of-utterance and is named as one in
    `prewarm_ordering`: the CLM turn opens when Hume delivers a transcript, and Hume
    delivers a transcript when the user stops talking.

    MODULE-LEVEL and never raises, for the same two reasons `_persist_verdict_artifact`
    below is: it needs nothing from the instance, and a measurement added to answer a
    question must never cost a user their coaching turn.
    """
    try:
        from services.observability import turn_record

        rec = turn_record.current()
        ordering = state.prewarm_ordering(getattr(rec, "started_at", None) if rec else None)
        if ordering is not None:
            turn_record.note(prewarm_ordering=ordering)
        return ordering
    except Exception:  # noqa: BLE001 — detect-only; never costs the turn
        logger.debug("[A2_ORDERING] skipped", exc_info=True)
        return None


def _persist_verdict_artifact(art, pending: list | None = None) -> None:
    """Write the finished read to verdict_artifacts. Fire-and-forget, isolated (board #586).

    THE GAP THIS CLOSES. store_artifact had exactly two callers, both offline harnesses, so every
    production coaching turn since the reasoned path went primary computed a full structured read —
    breaks, occasion fit, ranked fixes, register — and dropped it when the session ended. Four rows
    in the table, all from a script run. That is not only an observability hole: the artifact IS the
    labeled outfit corpus the product is supposed to be accumulating, and it was accumulating
    nowhere.

    MODULE-LEVEL, NOT A METHOD, because it genuinely needs nothing from the instance except the
    background-task list. That also keeps it callable from the partial mixin doubles the fork tests
    build, rather than pushing a getattr guard into production code to satisfy a test double.

    THREE THINGS IT DELIBERATELY DOES NOT DO:

    1. It does not run inline. store_artifact is SYNCHRONOUS psycopg2 through the shared pool and
       this is the async voice path, so an inline insert would block the event loop on the thread
       serving the conversation. to_thread keeps the socket wait off the loop.
    2. It does not raise. A write added for observability must never cost a user their coaching
       turn — if the DB is unreachable the turn proceeds exactly as it does today. Same posture as
       _setting_facts_for_reasoner ("memory must never take down a reasoner run").
    3. It does not log at debug. The board asked for debug and this deviates by one level: a
       persistent failure here drops 100% of the corpus while every turn still looks healthy, which
       is the exact shape of the bug that hid this gap for weeks. A greppable WARNING costs nothing
       and is visible when it matters.
    """

    async def _write() -> None:
        try:
            from services.reasoner import store_artifact

            await asyncio.to_thread(store_artifact, art)
        except Exception as e:
            logger.warning("[REASONER_PERSIST] artifact not written: %s: %s", type(e).__name__, e)

    try:
        task = asyncio.create_task(_write())
    except RuntimeError:  # no running loop (sync harness) — never fatal
        logger.debug("[REASONER_PERSIST] no event loop; artifact not written")
        return
    if pending is not None:
        pending.append(task)


def _mark_read_narrated(verdict: dict | None, narrated: bool, pending: list | None = None) -> None:
    """Record on the artifact whether this read was SPOKEN as the rating (board #616/#618).

    Fire-and-forget, isolated, never raises — the same posture as _persist_verdict_artifact and for
    the same reason: a column added for observability must never cost a user their coaching turn.

    NO ARTIFACT ID, NO MARK. A turn with no held verdict (prod narration with the fork off, or a
    verdict that never landed) has nothing to record against, and NULL is the honest state for it:
    "nobody asked" is a real third value here, not a missing one (#618).
    """
    artifact_id = (verdict or {}).get("artifact_id") if isinstance(verdict, dict) else None
    if not artifact_id:
        return

    async def _write() -> None:
        try:
            from services.reasoner import mark_read_narrated

            await asyncio.to_thread(mark_read_narrated, artifact_id, narrated)
        except Exception as e:
            logger.warning("[REASONER_PERSIST] read_narrated not recorded: %s: %s", type(e).__name__, e)

    try:
        task = asyncio.create_task(_write())
    except RuntimeError:  # no running loop (sync harness) — never fatal
        logger.debug("[REASONER_PERSIST] no event loop; read_narrated not recorded")
        return
    if pending is not None:
        pending.append(task)


def _situational_context(history: list | None, utterance: str = "") -> list[str]:
    """(e) board #476 item 4 — the recent USER turns for the SITUATION layer, oldest first.

    His own words only: Eura's replies are excluded, because her own guesses about the venue coming
    back as evidence for the venue is a feedback loop, not context. Verbatim and unfiltered by design
    (see evals/reasoner/SITUATION_CONTEXT_PREDICTION.md) — a keyword filter for venue words would
    drop "the roof at 230 Fifth", and the prompt's rule 9 plus the context_used emit are what keep
    preferences out of a layer that can move the disposition.

    Pure. Empty list when there is nothing to hand over, which is exactly today's behaviour.
    """
    lines: list[str] = []
    for entry in (history or [])[-SITUATIONAL_CONTEXT_TURNS:]:
        if not isinstance(entry, dict):
            continue
        said = str(entry.get("user") or "").strip()
        if said:
            lines.append(said)
    said_now = (utterance or "").strip()
    if said_now:
        lines.append(said_now)
    # De-dupe while KEEPING ORDER: the live turn is often already the last history entry, and the same
    # sentence twice reads to the model as emphasis.
    seen: set[str] = set()
    out: list[str] = []
    for line in lines:
        key = line.lower()
        if key not in seen:
            seen.add(key)
            out.append(line)
    return out[-SITUATIONAL_CONTEXT_TURNS:]


# Board #530 item 3 — the known_facts keys THE ROOM is allowed to see. An ALLOWLIST, never the blob.
#
# known_facts also holds name, pronouns, relationship_status and body_notes. None of those bear on
# whether an outfit suits a ROOM: body_notes is about his body (which the reasoner may never judge),
# and the rest is identity. Passing the whole dict would widen the diet silently every time
# distillation learns a new key — the failure would be a leak nobody chose.
#
# occupation -> what his workplace expects. location -> local climate and dress norms. Both are
# facts about the ROOM, not about his taste, which is the line the situation layer sits on.
_SETTING_FACT_KEYS = ("occupation", "location")


def _setting_facts(known_facts: dict | None) -> dict[str, str]:
    """The allowlisted setting facts, non-empty values only. Pure."""
    out: dict[str, str] = {}
    for key in _SETTING_FACT_KEYS:
        value = (known_facts or {}).get(key)
        if value and str(value).strip():
            out[key] = str(value).strip()
    return out


def _verdict_matches_frame(verdict_frame_hash: str | None, current_frame_hash: str | None) -> bool:
    """Is the held verdict's photo the photo she is looking at right now? (board #484 Q1.)

    The occasion-keyed staleness guard in _build_fork_rating_user_msg catches a verdict computed for
    a DIFFERENT OCCASION. It cannot catch one computed for a different PHOTO at the same occasion —
    which is exactly what the text door produced by setting a frame without superseding. Superseding
    at every door fixes the reachable instances; this fixes the class, so a future path that lands a
    frame without clearing the verdict degrades to prod rather than voicing the wrong outfit's read.

    FAIL-OPEN WHEN EITHER SIDE IS UNKNOWN, deliberately. The eura_mcp harness seam and the
    inject_verdict tool write verdicts with no frame at all, and the Visual-QA MMS reroute will too;
    treating "no fingerprint" as "wrong photo" would silently switch those paths to prod and the
    harness would go on looking green while measuring the wrong arm. Every real prewarm stamps a
    hash, so the reachable class is closed; an unstamped verdict is a KNOWN gap, not a hidden one.
    """
    if not verdict_frame_hash or not current_frame_hash:
        return True
    return verdict_frame_hash == current_frame_hash


# C6 (2026-08-14) — REVERTED AFTER THREE ATTEMPTS. The finding is kept because it is worth more
# than the item, and because the next attempt should not start from zero.
#
# THE COMPLAINT IS REAL. On the 08-14 review the founders counted stock closers by hand, and the
# fixture agrees: "How's it feeling on you?" closed 10 of 120 measured draws and "Does that feel
# right?" another 6. Wahab on "What are you reaching for?": "I don't like that. What does that mean
# exactly? Do you have any coats in mind?" He is describing concreteness.
#
# THREE ATTEMPTS, EACH FAILING DIFFERENTLY:
#   1. Added "END WITHOUT A QUESTION" alongside the concreteness rule. Broke
#      test_reaction_question_instructed_on_every_path, which encodes board #438 — a Marcus ruling
#      that the fork coaches like PROD, itself a REVERT of an earlier no-question change. Removed.
#   2. "Name something specific — a garment in front of you" took
#      visible_question_violations from 1.33 to 7.33: a rule instructing the exact defect C4 forbids.
#   3. Rewritten to "something you CANNOT already see", with three examples in quotes. Measured at
#      n=3 over 120 draws: visible_question_violations 1.33 -> 9.33 and repeated_closer_max
#      4.33 -> 5.67. The rule's own example, "what shoes are you in?", came back VERBATIM 17 times.
#
# So the mechanism this file already documented on the `almost` line — "a short stock phrase sitting
# at the front of the instruction is the easiest thing in the block to copy" — applies to a
# CONSTRAINT with examples exactly as it did to an instruction with examples. Attempt 3 wrote "an
# example is what gets copied" in its own comment and then supplied three.
#
# WHAT A FOURTH ATTEMPT SHOULD KNOW: prose cannot carry this. Every constraint that held this run
# was moved into code (P1's visibility contract at the join, C1's computed lead). The closer's
# equivalent is a deterministic pass that REJECTS a question naming a garment in
# OBSERVATION.garments and re-asks, or a rotation that makes repetition structurally impossible —
# not a better-worded rule. Recommended for an attended session with a live voice listen, since
# question DENSITY in a voice product is a turn-handoff cue and should not be tuned off transcripts.
# THE ONE THING NOT RESTORED: the parenthetical "(how's that feel, does that sit right)". Those two
# closed 16 of 120 measured draws verbatim, and deleting them adds no prose for the model to copy —
# which is the only kind of edit this rule has survived. Everything else is the pre-C6 wording.
_CLOSER_RULE = ""


def _build_fork_rating_user_msg(
    verdict: dict | None,
    user_input: str,
    occasion: str,
    analysis_mode: bool,
    occasion_known: bool,
    asked_last_turn: bool = False,
) -> str | None:
    """Slice 3A + amendments (board #383/#384/#388; amended #394 §6 / #405; (d) at #476/#477/#478):
    the FORK rating narrator's user message. She VOICES the reasoner's read — a LEVEL IN WORDS (from
    the disposition) plus the structured reasoning behind it — and NEVER speaks a numeric score.

    (d) REASONER-AS-ADVISOR: this used to project FIVE scalars out of the artifact (disposition,
    judgment, whats_carrying_it, fixes[0].fix, situation.bridge) and hand coaching one pre-chosen
    sentence — so a user who asked about something else got the pre-chosen sentence anyway. Now
    render_advisor_block carries B's mechanical read, the situation occasion read and C's taste read
    with its RANKED fixes, and CHOOSE_RULE hands coaching the choice: coaching is the only layer
    holding conversation history, taste identity and his actual words. The BOUNDARY is CD-ratified at
    #478 Q2 — the reasoner owns the substance (level, break existence/severity, occasion read, fix
    content, no fabrication), coaching owns the delivery (what leads, how much, wording, whether to
    name an alternative). This EVOLVES #438 rather than undoing it: the voice, density and persona
    still coach exactly like prod. The GUARDS below are unchanged — a malformed or occasion-stale
    verdict still returns None and the caller keeps the prod message.

    Amendment: the score is dropped from speech. It is not merely unstylist-like (#394 §6) — it is
    unreliable, ~3 points of run-to-run noise on a 10-point scale (#404), so a spoken number is a
    correctness bug, not only a register one. The LEVEL comes from the DISPOSITION (floor+severity),
    not the score.

    Reads DISPOSITION (derived), NOT execution_score — so R3 deleting the score cannot break this, and
    the None-guard keys on the disposition: a WELL-FORMED verdict always engages the fork; only a
    malformed one (no disposition) falls back to the prod (score_result) message. That distinction is
    load-bearing (#405 §3) — the graceful fallback must catch malformed verdicts, not schema drift.

    Behaviours: LEVEL-NOT-NUMBER; AUTHORITY SWAP (level/why/fix from the verdict); NO B-REGISTER BLEED;
    "yes" (clean or minor-only) AGREES, leading with what's carrying it, never fabricating a fix. Ends
    with a short reaction question about the outfit, matching PROD (board #438 — only the brain changes;
    coaching behaviour stays as prod).
    """
    from services.reasoner.config import EURA_ELEVATION_ALWAYS

    if not isinstance(verdict, dict):
        return None
    disposition = ((verdict.get("derived") or {}).get("disposition") or "").strip().lower()
    # "probe" (V2 / board #467c) is a USABLE verdict, not a malformed one. Leaving it out of this
    # tuple would send every unresolved-occasion turn to the honest-failure line — she would say
    # nothing at all on precisely the turns where the right answer is one short question.
    if disposition not in ("yes", "almost", "no", "probe"):
        return None  # not a usable verdict -> prod fallback (malformed, NOT schema drift)
    # F2 (fable flag-ON review): only voice a verdict computed for THIS occasion. The prewarm stamps
    # subject.occasion (the user-provided occasion, or None). If it differs from this turn's occasion,
    # the held verdict is stale for the occasion -> prod fallback while the gate's re-warm is in flight.
    _cur_occasion = occasion if occasion_known else None
    if ((verdict.get("subject") or {}).get("occasion")) != _cur_occasion:
        return None
    fb = verdict.get("fit_block") or {}
    fixes = fb.get("fixes") or []

    # (d): the READ itself — B's judgment, whats_carrying_it, the mechanics, the breaks — is no longer
    # hand-picked into scalars here. render_advisor_block carries all of it and coaching chooses; what
    # stays local is only what the GUARDS below key on (the top fix, the situation signal).
    handed_fix = ""
    if fixes:
        top = fixes[0] if isinstance(fixes[0], dict) else {}
        handed_fix = (top.get("fix") or "").strip()

    # SITUATION signal (board #435 §5): occasion-fit is separate from the garment verdict. When the
    # disposition is driven by the OCCASION (a good outfit that's off for where he's headed), the thing
    # to hand him is the situation BRIDGE, not a garment fix. A garment fix wins if one exists; else the
    # bridge is voiced, so an occasion-only 'almost'/'no' still engages the fork instead of falling back.
    sit = verdict.get("situation_block") or {}
    occasion_fit = (sit.get("occasion_fit") or "on").strip().lower()
    bridge = (sit.get("bridge") or "").strip()
    what_clashes = (sit.get("what_clashes") or "").strip()
    occasion_driven = occasion_fit in ("borderline", "off", "conditional")
    if occasion_driven and bridge and not handed_fix:
        handed_fix = bridge

    # ROUND 3 (board #628 review pattern 1 -> #651 -> #654 ruling 3): THE CANDIDATE MOVES, ONE LIST.
    #
    # WHAT WAS WRONG. The line above promotes the bridge ONLY when there is no garment fix, so
    # whenever the reasoner produced a fix the occasion bridge could never be the thing voiced. Both
    # still reached coaching — the fix as an IMPERATIVE above the read ("the one to voice is the
    # top-ranked: ..."), the bridge as a BULLET inside the OCCASION READ section — so they were never
    # ranked against each other because they were never on the same list. One wore an instruction.
    #
    # MEASURED HARM, 48 rows across both taste profiles: on kango_fit + a corporate office the blazer
    # bridge reached the spoken line in 0 OF 6 RUNS, deterministic on disposition. He asks "is this ok
    # for work"; at `almost` he hears a trouser-hem note and at `no` he hears a verdict with no path
    # forward. That is the case the bridge exists for and it is exactly where it failed.
    #
    # WHY A DELETION AND NOT A RULE (#654). CHOOSE_RULE already tells coaching to pick; today we
    # pre-empt that choice and then hand it a list of one. This removes the pre-selection and lets the
    # rule that already exists do the job it already claims to do. It is also the option with no new
    # concept in it — and this session's evidence is that added concepts get reasoned around: the
    # severity criterion absorbed the defect because the model followed a concept correctly to a bad
    # place. A deletion has no such failure mode.
    #
    # WHAT IS NOT CHANGED: `handed_fix` above still drives the ENGAGEMENT GUARDS below (an
    # almost/no with nothing to hand still falls back to prod). Only the RENDERING changes — the
    # guards keep their old input so the fork's engagement rate cannot move as a side effect.
    # C2 (2026-08-12): ON A HARD OCCASION MISMATCH THE GARMENT MOVES COME OFF THE LIST ENTIRELY.
    #
    # THE DEFECT, in the founders' words. Photo 8, a funeral, jacket and cargos. She said: "This is
    # almost there — tuck the shirt into the trousers before the jacket goes back on." Marcus: "it
    # should just say this is not appropriate for a funeral service, period."
    #
    # Round 3 made the garment move and the occasion move PEERS, which is right when both are
    # plausible answers. On a `no` they are not peers. A micro-fix offered beside "this is wrong for
    # where you're going" tells him the outfit is nearly there, which is the opposite of the message,
    # and CHOOSE_RULE will happily pick the concrete tuck over the uncomfortable truth.
    #
    # NARROW ON PURPOSE: disposition `no` only, and `no` requires occasion_fit `off` — a hard,
    # non-bridgeable mismatch, which after the floor work means a room with a CODE. An `almost`
    # keeps both moves, because there the fix genuinely is the answer.
    floor_dispositive = disposition == "no" and occasion_driven

    candidate_moves: list[str] = []
    if fixes and not floor_dispositive:
        for f in fixes[:2]:
            if isinstance(f, dict) and (f.get("fix") or "").strip():
                candidate_moves.append(f"the garment move: {(f.get('fix') or '').strip()[:200]}")
    if occasion_driven and bridge and bridge != handed_fix:
        candidate_moves.append(f"the occasion move (what makes it work for where he is going): {bridge[:200]}")

    # LEVEL IN WORDS from the three ruled branches (#394 §6). No number, ever.
    #
    # THE `almost` LINE HANDED HER A CATCHPHRASE (2026-08-12). Measured on the voice matrix: "Almost
    # there" opened 7 of 32 spoken lines — by far the most common opener, and a direct violation of
    # voice spec 1C.1 ("never start two consecutive responses the same way"). "CLOSE — it works, but
    # one thing needs fixing" reads as a script even though the line above it says to use her own
    # words, because a short stock phrase sitting at the front of the instruction is the easiest
    # thing in the block to copy.
    #
    # So the level is stated as a JUDGEMENT to convey rather than as a phrase to open with, and the
    # opener rule is named where the temptation is.
    level_map = {
        "no": "NOT RIGHT for where he's headed — the occasion floor fails. Be direct, not harsh.",
        "almost": "it works and ONE thing needs fixing. Convey that however it lands naturally — do "
        "NOT open with a stock phrase like 'almost there', which is the tic this instruction keeps "
        "producing. Start with the garment, the fix, or the room.",
        "yes": "THIS WORKS — agree, and lead by naming what's carrying it.",
        # V2. NOT a verdict. The room is unresolved and a confident read here is a guess wearing a
        # judgement — 8 of 40 baseline cells gave a clean `yes` underneath an unanswered question.
        "probe": (
            "DO NOT GIVE A VERDICT THIS TURN. Something about where he is going is genuinely "
            "unresolved, and the outfit is right for one reading of it and wrong for another. Say "
            "what you can see in one clause if it helps, then ASK THE ONE QUESTION that settles it. "
            "Do not hedge with 'it depends' and stop there — name the thing you need to know."
        ),
    }
    level_line = f"- The level to convey (say it in YOUR words, NEVER a number): {level_map[disposition]}"

    # REACTION QUESTION restored to match PROD (board #438, Marcus ruling). The earlier #415 §2
    # agree-and-STOP / no-question behaviour was a coaching-behaviour change the board made, not a
    # move-to-brain; Marcus's rule is the fork changes ONLY the brain and coaches exactly like prod.
    # Prod ends a rating turn with one short reaction question about the OUTFIT; the fork does too now.
    # (If no-question later proves better, that is the separate post-prod "refine how she acts" phase.)
    caps = "under 35 words total" if analysis_mode else "under 30 words total"
    if disposition == "yes":
        length_hint = (
            f"1-2 short sentences, {caps}. Lead with the LEVEL IN WORDS (never a digit, never a numeric "
            "rating), name what is carrying the outfit as your one reason, and end with ONE short "
            "reaction question about the outfit." + _CLOSER_RULE
        )
    elif disposition == "probe":
        # The one shape that does NOT end on a reaction question about the outfit, because the
        # question IS the turn. "how's that feel" after "where are you headed?" is two questions in
        # thirty words and he answers neither.
        _asking = ((verdict.get("situation_block") or {}).get("clarifying_question") or "").strip()
        _hinges = ((verdict.get("situation_block") or {}).get("hinges_on") or "").strip()
        length_hint = (
            f"ONE short sentence, {caps}, ending in the question. No verdict, no fix, no second "
            "question."
            + (f" THE THING YOU NEED TO KNOW: {_hinges}." if _hinges else "")
            + (f' A question that would settle it: "{_asking}" — ask it in your own words.' if _asking else "")
        )
    else:  # almost / no
        length_hint = (
            f"1-2 short sentences, {caps}. Lead with the LEVEL IN WORDS (never a digit, never a numeric "
            "rating), then the handed fix, and end with ONE short reaction question about the "
            "outfit." + _CLOSER_RULE
        )

    if disposition == "yes":
        enhancement = (fb.get("enhancement") or fb.get("recognition") or "").strip()
        if handed_fix:  # a minor break: she may name it without withholding approval (board #402 §2)
            extra = f"\n- One SMALL optional thing she may name WITHOUT withholding approval: {handed_fix[:200]}"
        elif enhancement:
            # T4, SECOND HALF. Removing the TASTE-side gate got `enhancement` emitted on 22 of 40
            # cells, and elevation_rate_on_yes stayed at 0.0 across 120 draws. It reached the prompt
            # every time and lost every time: offered as "optional, only if it fits the budget"
            # inside a 30-word cap, it is the first thing cut. Same shape as C1 — a candidate handed
            # over as optional is not a candidate.
            #
            # This branch only fires on a `yes` with NO fix, so the outfit is clean and the lift is
            # the only thing left to say. D7 is that a `yes` owes him something, and Wahab's example
            # of what taste is for — "an enhancement that fits your taste is a simple watch" — is
            # exactly this line. So it is the content, not a garnish on it.
            extra = (
                f"\n- THE OUTFIT WORKS, so the one thing you owe him is the lift. Say it: {enhancement[:200]}"
                if EURA_ELEVATION_ALWAYS
                else f"\n- Optional light touch, only if it fits the budget: {enhancement[:200]}"
            )
        else:
            extra = ""
        body = (
            f"{level_line}\n"
            "- LEAD with what's carrying it (this is the top of the scale)."
            f"{extra}\n"
            "- Do NOT invent a problem. Agreement is the correct answer here."
        )
    elif disposition == "probe":
        # V2. The engagement guards below exist because an almost/no with nothing to hand over is a
        # MALFORMED verdict — she would be told to be direct with no content to be direct about. A
        # probe is the opposite case: having nothing to hand over is the POINT, and the content it
        # needs is the question, which the length hint already carries. Routing it through those
        # guards would return None and put her back on the failure line.
        body = (
            f"{level_line}\n"
            "- Do NOT rate the outfit, do NOT hand him a fix, and do NOT pretend the room is "
            "settled. One question, asked like a person."
        )
    else:  # "almost" / "no" -> voice the handed fix (garment) or the occasion read
        if not handed_fix and not occasion_driven:
            return None  # a GARMENT almost/no needs a fix to hand -> prod fallback (malformed verdict)
        if occasion_driven and not handed_fix and not what_clashes:
            return None  # F5 (fable): occasion-driven no/almost with NOTHING to voice (blank bridge AND
            # blank clashes) is malformed -> prod fallback, not "be direct" with zero content to fabricate from
        if floor_dispositive and not (bridge or what_clashes):
            # SAME POSTURE AS THE F5 GUARD ABOVE, which cannot reach this case: that one requires
            # `not handed_fix`, and here a garment fix exists but has just been suppressed. Without
            # this, a `no` with an empty bridge AND an empty clash would produce "be direct about
            # the occasion" with no occasion content to be direct about — an instruction to
            # fabricate. Prod fallback instead.
            return None
        if floor_dispositive:
            # C2. The occasion is the whole answer here, so it is the only thing on offer. `bridge`
            # when there is one (what would actually make it work), the clash when there is not.
            # NOT handed_fix — that is the tuck-your-shirt-in line, and offering it beside a `no`
            # is what told him a funeral outfit was "almost there".
            move = bridge or what_clashes
            fix_line = (
                f"- The OCCASION is the issue and it is not close: {move[:200]}. Say THAT, first and "
                "plainly. Do NOT offer a small adjustment — no tuck, no swap, no accessory. A "
                "micro-fix here tells him the outfit is nearly right when it is not, and that is the "
                "opposite of what he needs to hear. Be direct and kind; he still has to get dressed."
            )
        elif handed_fix:
            # DEFAULT, not instruction. Behaviour sim (ADVISOR_PREDICTION axis 1): phrased as the fix
            # to voice, this line sits above the read and outranks it — asked "am I warm enough", she
            # voiced the hem fix and never touched the layering read that answered the question. The
            # fixes are still the reasoner's; which one, and whether the answer is a fix at all when
            # he asked something else, is coaching's (#478 Q2).
            # ROUND 3: the moves are LISTED, not pre-chosen. When only one exists this reads almost
            # exactly as it did before; when a garment move and an occasion move both exist they now
            # arrive as peers, and WHICH ONE ANSWERS HIS QUESTION is coaching's call — which is what
            # #478 Q2 already says and what CHOOSE_RULE already instructs.
            if len(candidate_moves) > 1:
                listed = "\n".join(f"    {i}. {m}" for i, m in enumerate(candidate_moves, start=1))
                fix_line = (
                    "- The moves below are ALREADY WORKED OUT by the brain: do not invent a different "
                    "one and never stack two. VOICE EXACTLY ONE. They are peers, not a ranking — "
                    "choose the one that answers what he actually asked. If he asked whether this "
                    "works for WHERE HE IS GOING, that is the occasion move; if he asked how it "
                    f"looks, that is usually the garment move.\n{listed}"
                )
            else:
                fix_line = (
                    "- The fixes below are ALREADY CHOSEN and RANKED by the brain: do not invent a different "
                    "one and never stack two. If his question does not point somewhere else in the read, the "
                    f"one to voice is the top-ranked: {handed_fix[:200]}"
                )
        else:  # occasion 'off' with nothing that bridges it — voice the mismatch, invent no garment fix
            fix_line = (
                f"- The OCCASION is the issue, not the clothes: {what_clashes[:200]}. Be direct and kind; "
                "do NOT invent a garment fix — the outfit itself is fine."
            )
        body = f"{level_line}\n{fix_line}"

    # (d) REASONER-AS-ADVISOR (board #476/#477/#478): the full structured reasoning — B's mechanical
    # read, the situation occasion read, C's taste read with its RANKED fixes — instead of the five
    # scalars this narrator used to project. Coaching holds the conversation history, the taste
    # identity and his actual words, so coaching chooses what to lead with; the reasoner still owns
    # the substance (#478 Q2 boundary, rendered as CHOOSE_RULE). Empty block (a verdict carrying
    # nothing renderable) keeps the branch body alone rather than emitting a hollow header.
    advisor = render_advisor_block(verdict)
    if not advisor:
        # Nothing renderable at all — a 'yes' whose verdict_block and fit_block are both empty passes
        # every guard above and would instruct her to "lead with what's carrying it" without ever
        # naming it, i.e. invent one. Prod fallback instead; the fork never degrades below prod.
        # (Unreachable for almost/no: those guards already require a fix or a clash, both of which
        # render.)
        return None
    body = f"{body}\n\n{advisor}\n\n{CHOOSE_RULE}"
    # C1. The ranking goes AFTER the read and after CHOOSE_RULE, in last position, because that is
    # the one place this codebase has found instructions reliably survive — the same reasoning that
    # put _PHRASE_SUPPRESSION_TAIL at the tail. CHOOSE_RULE stays: it still governs the words, the
    # omissions and whether a question fits. What it no longer governs is WHICH thing leads.
    from services.reasoner.config import EURA_COACHING_LEAD

    if EURA_COACHING_LEAD:
        # W2 — THE SPEECH ACT IS NOW AN INPUT. `user_input` was in scope at this call site the
        # whole time and was never passed; the lead was computed from the artifact alone, which
        # is why "and the shoes?" and "how does this look" produced the same lead on the same
        # photo. Six symptoms of the governing defect are that one missing argument.
        from controller.coaching_keywords import classify_act, focal_surface, occasion_scope

        _lead = compute_lead(
            verdict,
            act=classify_act(user_input),
            focal=focal_surface(user_input),
            occasion=occasion_scope(user_input),
            asked_last_turn=asked_last_turn,
        )
        if _lead:
            body = f"{body}\n\n{LEAD_RULE.format(lead=_lead)}"

    occasion_rule = ""
    if occasion_known:
        occasion_rule = (
            "- The user ALREADY told you the occasion — do NOT ask a qualifying question about venue "
            # C6, SECOND SITE. The parenthetical here handed her the same two stock closers the
            # length hint did, and it was easy to miss precisely because it reads as a clarifying
            # aside rather than as an instruction. Grepping for the phrases rather than trusting the
            # first fix is what found it.
            "details. Commit to the read; if you close with a question it is about the OUTFIT, not "
            "the venue.\n"
        )

    return (
        f'User said: "{user_input[:400]}"\n'
        f"Occasion context: {occasion}\n\n"
        "THE REASONER'S READ — the thinking is already done. You are the voice, not the judge:\n"
        f"{body}\n\n"
        f"{length_hint}\n"
        "STRICT RULES:\n"
        "- NEVER speak a numeric score, a digit, or a rating number. Convey the level in words only.\n"
        "- The read above is ANALYTICAL prose. Do NOT parrot its wording and do NOT use clinical or "
        "schema vocabulary ('execution', 'silhouette_balance', 'formality_alignment', 'occasion fit', "
        "'mechanical read', 'minor'/'major', 'on-lane'). Naming a mechanic in plain English is fine — "
        "'the proportions are off', 'the layering is thin' — but never as a label with a status "
        "attached. Say it the way Eura would to a friend.\n"
        # W4 — ONE JUDGMENT, NOT ONE THING. Ruled by Marcus, board #2/#3 (2026-08-27).
        #
        # The old rule read "Say ONE thing about the outfit ... a spoken list is a failure even
        # when every item on it is true", and it collided head-on with W4's floor: >=2
        # image-sourced attributes across >=2 categories per photo turn. Both could not hold.
        #
        # THE DISCARD AUDIT SAYS THIS IS THE RIGHT LAYER. Across 28 outfit cells of the
        # 2026-08-27 audit, OBSERVATION plus THE READ make a median of 14 concrete terms
        # available and she speaks TWO, of which one is traceable upstream — a median 7.1% of
        # what was worked out reaches speech, and 12 of 28 turns say one concrete thing or
        # none. Perception is not thin. The coaching stage is throwing away 93% of it, and
        # this sentence is a large part of why.
        #
        # WHAT SURVIVES IS THE BAN ON ENUMERATING. One verdict and one fix, however many
        # garments it takes to make them concrete — which is what the approved reference line
        # does in 19 words: "The bomber is cropped at the waist and the chinos are wide — that
        # is fighting. Switch to straight leg." Two garments, two categories, one judgment.
        "- ONE JUDGMENT, not one detail. Name what you are actually seeing — the garments, how they "
        "sit together, the colours — and land ONE verdict and at most one fix. Two garments in a "
        "sentence is not a list if they are there for the same reason. What IS a list: reciting the "
        "read back, or stacking verdicts.\n"
        "- Never say 'what's working here' or 'the weak spot' — template leakage.\n"
        f"{occasion_rule}"
        "- Respond as Eura, plain text, no preamble, no quotes."
    )


def _unwrap_quotes(text: str) -> str:
    """Unwrap a reply the model wrapped in quotes — WITHOUT mangling quotes that belong to it.

    The old `.strip('"')` was wrong in both directions, and the camera marker made one of them
    user-visible:

      1. The model writes  "Show me what you've got on." [LOOK]  — quotes around the reply, marker
         AFTER the closing quote. `.strip('"')` runs before the marker is removed, so it takes the
         LEADING quote, the trailing one is now interior, and it survives the marker strip. She ends
         up saying:  Show me what you've got on."

      2. The model writes  "Baggy" is a fit question — show me.  — a legitimately quoted first word.
         `.strip('"')` eats the opening quote and leaves:  Baggy" is a fit question…

    So: only unwrap when the text (ignoring a trailing [LOOK]) is quoted at BOTH ends. The marker is
    put back untouched — the controller's choke point is the only thing allowed to consume it, or
    the camera would never open.
    """
    if not text:
        return text
    core, invoked = strip_camera_invocation(text.strip())
    core = core.strip()
    if len(core) >= 2 and core[0] == '"' and core[-1] == '"':
        core = core[1:-1].strip()
    return f"{core} {CAMERA_INVOCATION_MARKER}" if invoked else core


def _camera_stance(can_look: bool, declined: bool, modality: str = "voice") -> str:
    """What she may do about the camera on THIS turn — stated where it will actually be heard.

    This belongs in the user message, not just the system prompt. The system prompt carries the
    rules (WHERE WORDS RUN OUT, the decline section), but it's ~69k characters and the user message
    wins on recency — so a bare "you CAN open the camera" here overrode the decline section entirely
    and she nagged every turn ("Show me." / "I still can't see you — show me." / "I need to see it").
    The decisive fact has to sit where the recency is.

    NOTE the asymmetry, and it's deliberate:
      - UNAVAILABLE is a CAPABILITY block. There is no camera. She must never offer one.
      - DECLINED is a JUDGEMENT input. She keeps the capability; she just knows better than to push.
        A no about THAT fit is not a no forever — a genuinely new outfit reopens the door, or she'd
        refuse to look at a suit they'd just changed into, which is sulking, not respect.

    TEXT MODE has no camera at all. [LOOK] rides the voice transport (hume.py -> sidecar ->
    LiveScreen's camera sheet); the text door never reads camera_invoked, and there is no sheet to
    open. She was cheerfully saying "Show me what you've got on" into a chat window where nothing
    would happen — the same ask-into-a-void this feature exists to kill. But text isn't blind: they
    CAN attach a photo. So she asks for one, and never emits the marker.
    """
    if modality != "voice":
        return (
            "You are in TEXT chat, not voice — you CANNOT open their camera here, so never emit "
            "[LOOK]. But they CAN attach a photo to a message. If seeing it would genuinely help "
            "(fit, proportion, finish, tone-match), ask them to send one. Otherwise just coach.\n\n"
        )
    if not can_look:
        return (
            "You CANNOT see it this session — never offer to look, never emit [LOOK]. Coach on "
            "whatever they've told you, and if you need more, ask ONE short question.\n\n"
        )
    if declined:
        return (
            "You CAN open the camera, BUT they already turned down a look this session. Do NOT ask "
            "again about the same outfit — no means no. Coach from what they tell you, and if you "
            "need more, ask a question. The ONE exception: if THIS turn is about a genuinely "
            "different outfit — they've changed clothes, or they raise another fit — you may ask "
            "once, normally, as if it were the first time. Otherwise do not emit [LOOK].\n\n"
            # She was SPEAKING this rule aloud — 6/6 on the changed-into-a-suit turn:
            #   "This is a genuinely different outfit — so I can ask. Let me see it."
            #   "This IS a different outfit — they've changed into a suit. One ask is fair."
            # She narrates the decision because the rule above asks her to evaluate a condition, and
            # she reports the evaluation. She even copied its third person ("they've") and referred
            # to the user as "they", to their face. camera_loop passed the whole time — it only
            # checks whether she invoked, not what she said. So: state the criterion, then take her
            # speech back off it.
            "That rule is YOURS, not theirs. Never say any of it out loud — not that the outfit is "
            "'different', not that you 'can ask now', not that it's 'fair'. They cannot hear your "
            "rules and it is bizarre to narrate them. Just react to what they're wearing and ask to "
            "see it, in your own voice, exactly as you would have the first time.\n\n"
        )
    # Keep this SPECIFIC. Trimming it to "apply your own rules" halved her recall (6/6 -> 3/6 on
    # camera_judgement): the criteria are what she actually reasons from, and a vague pointer at the
    # system prompt doesn't survive a 69k-char context. Say the deciding properties out loud.
    return (
        "You CAN see it — asking to look opens the camera on their phone. Judge whether their words "
        "are actually enough (WHERE WORDS RUN OUT). If the answer turns on fit, proportion, "
        "finish/texture, tone-match or styling detail, you are guessing — ask to see it and end your "
        "reply with the marker [LOOK]. You can do BOTH: give the read their words support, then ask "
        "to look. If they've told you enough to coach, just coach — don't ask for a photo you don't "
        "need.\n\n"
    )


def _phantom_recapture_repair(state, user_input: str) -> str:
    """F7 — he says the view changed and no new frame ever arrived.

    RUN 2. "here, better light" was answered with "Yeah, that's a good look..." — a new visual
    claim, on language implying a new capture, with nothing pinned or captured. She read the
    HELD verdict and voiced it as a verdict on a photo that does not exist. That is the
    substitution the round is chasing, in the one shape D3 cannot see: the coverage was fine,
    because it was the coverage of the PREVIOUS frame.

    A new visual claim requires a frame hash NEWER than the last claim's. Language is not a
    capture, and treating it as one is exactly the error.

    Requires BOTH signals. Language alone would fire on any turn phrased as a presentation; an
    unchanged hash alone is the ordinary follow-up case, where answering from the held read is
    correct and is the whole point of holding it. Never raises.
    """
    try:
        from controller.coaching_keywords import implies_a_new_frame

        if not implies_a_new_frame(user_input):
            return ""
        claimed = getattr(state, "last_claimed_frame_hash", None)
        if not claimed:
            return ""  # she has not voiced a read yet; there is nothing to be stale against
        current = getattr(state, "current_frame", None)
        import hashlib

        now = hashlib.md5(current).hexdigest() if current else None
        if now and now != claimed:
            # A2 (Phase G, wave 1) — A DIFFERENT HASH IS NOT PROOF OF A NEWER FRAME. md5 gives
            # IDENTITY, NOT SEQUENCE, so inequality alone cannot tell a new photo from an OLDER
            # one arriving again, and a comparison turn is exactly where an older one comes back.
            # `camera_frames_seen` is monotonic and `last_claimed_frame_seq` stamps it onto the
            # claim, so the two together answer the question the hash cannot be asked.
            #
            # BOTH FIELDS MUST BE PRESENT TO OVERRULE THE HASH. On a session that predates the
            # stamp `last_claimed_frame_seq` is None, and treating that as zero would call every
            # follow-up stale. Absent counters fall back to the hash's answer, which is the
            # behaviour this check has always had.
            seq_now = getattr(state, "camera_frames_seen", None)
            seq_claimed = getattr(state, "last_claimed_frame_seq", None)
            if isinstance(seq_now, int) and isinstance(seq_claimed, int) and seq_now <= seq_claimed:
                logger.info(
                    "[LOOK_STATE] phantom_recapture | frame differs but no new frame arrived (seen=%s, claimed_at=%s)",
                    seq_now,
                    seq_claimed,
                )
                return "I'm still on the last shot — send me the new one? [LOOK]"
            return ""  # a genuinely new frame did arrive
        logger.info("[LOOK_STATE] phantom_recapture | he implied a new frame and none arrived")
        return "I'm still on the last shot — send me the new one? [LOOK]"
    except Exception:  # noqa: BLE001 — a capture check must never cost the turn
        logger.debug("[LOOK_STATE] phantom recapture check skipped", exc_info=True)
        return ""


def _one_of_two_repair(state, user_input: str) -> str:
    """A1 (Phase G, wave 1) — he asked her to compare two looks and she has read one.

    THE SHAPE FOUR TURNS GOT WRONG IN PHASE F, in the most damaging possible way. `73729169` T1 and
    `aaa049e8` T1 answered "I don't have a photo or description to compare" and "you didn't send
    photos or describe them yet" OVER A PINNED PHOTO CARRYING FIVE NAMED GARMENTS AT HIGH
    CONFIDENCE. The comparison was genuinely unanswerable and she reported it as a total absence of
    evidence -- which is false, blames the user, and makes him re-send a photo that arrived.

    `efcf831f` T1, same pack and same frame, said "I can't see two looks here. The camera's only
    showing me one outfit right now." SAME INPUT, RIGHT ANSWER. Determinism, not copy.

    REQUIRES BOTH SIGNALS. The question alone fires on the comparison packs' LAST turn, where two
    photos have landed and the comparison is exactly what she should answer. The frame count alone
    fires on every single-photo turn in the product. Only a comparison request over fewer than two
    frames is this state.

    Counts FRAMES SEEN rather than photos pinned: `camera_frames_seen` is what the session actually
    received, and a pack's intent to send two is not evidence that two arrived. Never raises.
    """
    try:
        from controller.coaching_keywords import asks_to_compare_two_looks
        from controller.look_state import LookState, repair_line

        if not asks_to_compare_two_looks(user_input):
            return ""
        seen = getattr(state, "camera_frames_seen", None)
        if not isinstance(seen, int) or seen >= 2:
            # UNKNOWN COUNTS DO NOT REPAIR. A missing counter is not evidence that she has one
            # look, and refusing a comparison she could answer is the worse of the two errors --
            # the direction `scope_covers` chose, for the same reason.
            return ""
        if seen < 1:
            # No frame at all is NO_IMAGE's case and `_look_repair` already owns it. Saying "I've
            # got one look" when she has none would be this defect inverted.
            return ""
        logger.info("[LOOK_STATE] one_of_two | comparison asked over %s frame(s)", seen)
        return repair_line(LookState.ONE_OF_TWO)
    except Exception:  # noqa: BLE001 — a repair check must never cost the turn
        logger.debug("[LOOK_STATE] one-of-two check skipped", exc_info=True)
        return ""


def camera_state_repair(state, user_input: str) -> str:
    """THE CAMERA-STATE LINE FOR THIS TURN, or "" when none is owed. A1/A3, Phase G wave 1.

    THE THREE CHECKS BELOW ALREADY EXISTED AND HAD ONE CALLER BETWEEN THEM: the expression inside
    `_narrate_rating_coaching`, reachable only from `_rate_or_analyze_outfit`. This is that same
    expression, named, so a second caller does not become a second copy.

    WHICH TURNS ACTUALLY REACH IT, READ FROM THE ARTIFACTS RATHER THAN INFERRED FROM THE INTENT
    NAMES -- and this corrected my own plan, which had guessed `general_chat` for all of them:

        does this go with the jeans i wore yesterday   check_compatibility
        here, better light                            fashion_question
        still nothing?                                fashion_question
        my friend sent me this                        fashion_question
        which has the better fit                      fashion_question
        can you not see it                            unclear
        let me try the other one                      suggest_improvements

    NOT ONE of them is `general_chat`. Routing this to `_handle_general_chat`, which is what I
    planned, would have fixed nothing and passed its own tests -- the exact placement error family
    that produced four instances in Phase F, caught this time by reading which turns arrive rather
    than by firing.

    `_phantom_recapture_repair` is the sharpest case. Phase E shipped the correct line for it,
    `test_phantom_recapture` asserts it fires on the literal string "here, better light", and that
    test passes by calling the function directly. The function has ONE caller, and the turn it was
    written for classifies as `fashion_question` and never reaches it. A green unit test on a
    function the target turn never calls: register entry 20.

    Order is most-certain-first and is the order the original expression used. Never raises.
    """
    # HE ANSWERED THE QUESTION THE REPAIR ASKED. Checked HERE rather than at the call sites, and
    # that placement is the point: gating the dispatch seam alone left TWO other callers stalling.
    # `photo_single_item` answers "I'm in black jeans and a grey tee" with "I can see this, but not
    # the tee" -- via `_scope_repair` on the rating path, which the dispatch seam exempts by design.
    # One implementation, every caller. Board #49: user_supplied outranks.
    try:
        from controller.coaching_keywords import supplied_the_outfit

        if supplied_the_outfit(user_input):
            logger.info("[LOOK_STATE] repair suppressed — he described the outfit in words")
            return ""
    except Exception:  # noqa: BLE001 — a repair check must never cost the turn
        pass

    return (
        _look_repair(state)
        or _phantom_recapture_repair(state, user_input)
        # ORDERED ABOVE `_scope_repair` AND BELOW THE TWO FAILURE CHECKS. A read that failed
        # outright is a stronger fact than a comparison she is one look short of; and a missing
        # SECOND LOOK is more specific than a missing region, so it must be offered before
        # `_scope_repair` can generalise it into "show me the whole fit".
        or _one_of_two_repair(state, user_input)
        or _scope_repair(state, user_input)
    )


def _scope_repair(state, user_input: str) -> str:
    """W1 / `insufficient_scope` (approved, board #8 ruling 2) — the look SUCCEEDED and does
    not contain the thing he asked about.

    THE AUDIT CASE. Asked "does this work with what I have on" over a photo of a held-up
    garment, she said "Yeah, this works — the graphic is doing exactly what it needs to. What
    are you wearing it with?" She answered WORKS and then asked what it is with. Two of six
    single-item cells. `partial_occluded_view` covers a CROPPED BODY and does not cover this:
    nothing is occluded, the frame is fine, and the region being asked about was never in it.

    Requires a focal garment in HIS words — with no target there is no scope to fall short
    of, and volunteering a limitation nobody asked about would turn a good read into an
    apology. Never raises.
    """
    try:
        from controller.coaching_keywords import focal_surface, focal_target
        from controller.look_state import LookState, may_claim_outfit, repair_line, scope_covers
        from services.mart.reference_card import slot_of_known

        st = getattr(state, "look_state", None)
        if st is None or not may_claim_outfit(st):
            return ""  # a failed look is already handled upstream by _look_repair
        target = focal_target(user_input)
        if not target:
            return ""
        # STRICT RESOLUTION, AND IT RESTORES THIS FUNCTION'S OWN DOCUMENTED FAILURE MODE.
        # `slot_of` answers "full" for any garment it does not recognise, so an unresolvable
        # focal target — "and the basketball jersey?" — resolved to `full`, found no full-body
        # garment in the read, and fired a repair: "I can see this, but not the jersey", about
        # a garment that may well have been in frame. `scope_covers` says under-firing is the
        # chosen failure mode because a false "not covered" makes her refuse a question she can
        # see the answer to — and the catch-all was producing exactly that false negative.
        # `slot_of_known` returns None, which its `if not focal_slot: return True` guard already
        # handles as "nothing to check".
        slot = slot_of_known(target)
        if scope_covers(state.get_verdict(), slot, slot_of_known):
            return ""
        # DOES NOT STAMP `look_state`, and that is the correction. Scope is a fact about THIS
        # QUESTION, not about the frame: the same photo is in-scope for "does the jacket work"
        # and out of scope for "and the shoes?". Writing it onto frame-scoped session state
        # left `look_state` reporting INSUFFICIENT_SCOPE for every later reader of that frame —
        # including A1's scorer — when it was only ever true of one turn. A field that
        # misreports is the failure mode this whole round has been chasing; logged instead.
        logger.info("[LOOK_STATE] insufficient_scope (turn-scoped) | asked_about=%s slot=%s", target, slot)
        # SAY IT THE WAY HE SAID IT — `focal_surface` is the one implementation of that,
        # shared with the lead call sites. It was written inline here first.
        return repair_line(LookState.INSUFFICIENT_SCOPE, region=focal_surface(user_input) or target)
    except Exception:  # noqa: BLE001 — a scope check must never cost the turn
        logger.debug("[LOOK_STATE] scope check skipped", exc_info=True)
        return ""


def _look_repair(state) -> str:
    """W1 — the line she says instead of a verdict, or "" when a verdict is allowed.

    THE AUDIT SAYS THIS IS A DETERMINISM PROBLEM, NOT A COPY PROBLEM. Two degraded photos,
    eight spoken lines: ONE repaired (8 words, already carrying [LOOK]), one claimed the
    camera was off when a photo had arrived, and six gave a confident aesthetic verdict on a
    capture too degraded to read. The model already knows the line and picks it a eighth of
    the time. So the choice moves into code, which is the only thing this codebase has found
    that holds — every constraint written as a prompt rule failed on the fixture.

    Never raises: an error here must not mute a turn that was going to work.
    """
    try:
        from controller.look_state import may_claim_outfit, repair_line

        st = getattr(state, "look_state", None)
        if st is None or may_claim_outfit(st):
            return ""
        return repair_line(st)
    except Exception:  # noqa: BLE001
        logger.debug("[LOOK_STATE] repair skipped", exc_info=True)
        return ""


def _is_refusal(exc: BaseException) -> bool:
    """Did the model DECLINE the frame, rather than fail on it? Never raises.

    `ReasonerRefusal` is a subclass of `ReasonerError`, so a caller that does not know about
    refusals keeps the old behaviour and only this predicate separates them. Matched on the type
    where it is importable and on the type NAME otherwise, because the reasoner package is
    optional on some paths and a missing import must read as "not a refusal" rather than raise.
    """
    try:
        from services.reasoner.phases import ReasonerRefusal

        return isinstance(exc, ReasonerRefusal)
    except Exception:  # noqa: BLE001
        return type(exc).__name__ == "ReasonerRefusal"


def _record_look_state(state, *, artifact=None, reasoner_failed: bool = False, refused: bool = False) -> str | None:
    """W1 — stamp what the last look gave us onto the session. Never raises.

    THE ONE WRITER. Both the prewarm (which swallows reasoner failures) and the synchronous
    text path (which reports them) land here, so "it failed" and "it has not finished" stop
    being the same absent verdict. That conflation is the whole defect: an absent verdict
    falls back to the prod scorer, which never raises and returns a confident negative.
    """
    try:
        from controller.look_state import classify_look

        st = classify_look(
            has_frame=bool(getattr(state, "current_frame", None)),
            artifact=artifact,
            reasoner_failed=reasoner_failed,
            refused=refused,
        )
        state.look_state = st.value
        logger.info("[LOOK_STATE] %s | reasoner_failed=%s | refused=%s", st.value, reasoner_failed, refused)
        # THE SESSION-LEVEL TALLY, taken here because this is already the one writer that
        # can tell "it failed" from "it has not finished" — the distinction the rest of
        # this file exists to preserve. A refusal is NOT a failure: the reasoner worked and
        # declined, so counting it as a failure would report a reliability problem where
        # there was a correctness decision. Flushed to session_activity by the turn upsert.
        if not refused:
            state.note_quality("reasoner_failures" if reasoner_failed else "reasoner_completions")
        return st.value
    except Exception:  # noqa: BLE001 — an observation about the look must not cost the turn
        logger.debug("[LOOK_STATE] not recorded", exc_info=True)
        return None


#: J7 — THE PRODUCTION-SIDE FORK-RACE COUNTER, and it ships BEFORE the fix.
#:
#: Board #163 diagnosed the race from ONE Railway session: FORK_READY is evaluated ~2s into an 8s
#: job and the not-ready branch is terminal, so the turn falls to the legacy methods.rating path
#: and runs a SECOND vision call on the same frame -- while the handler blocks the full 8s anyway.
#: A stale pending_clarification then hijacks the next turn at classify_ms=0.
#:
#: THE HARNESS CANNOT SEE ANY OF IT, and that is why a 629-run archive never reported it: the
#: harness PREWARMS, production races. EURA_PHASE_I_BOARD163_CHECK.md ran the check and found the
#: fork taken and the verdict fresh on 15 of 15 photo turns. So there is no offline number to fix
#: against, and "instrument before optimizing" is not a style preference here -- it is the only
#: way this fix can be known to have worked.
#:
#: Counts, never samples: a rate needs its denominator, and `evaluated` is it.
FORK_RACE_STATS: dict[str, int] = {
    "evaluated": 0,
    # The four decline reasons `_has_fresh_fork_read` already distinguishes. `not_ready` is the
    # board-#163 race; the others are separate defects that happen to share this branch, and
    # collapsing them would hide which one a later fix moved.
    "not_ready": 0,
    "malformed": 0,
    "frame_mismatch": 0,
    "occasion_mismatch": 0,
    "ready": 0,
    #: DEFECT 2's fingerprint, counted where it happens rather than inferred from a log grep.
    #: intent_classifier short-circuits on a pending_clarification before any model call, so the
    #: intent leg reads 0ms -- that is the signature, and mira_controller then severs the turn
    #: into _handle_unclear_request unconditionally.
    "clarification_hijack": 0,
    #: DEFECT 3. A ready, current, unrefused verdict refused because turn 1 never voiced it.
    "read_never_voiced_skip": 0,
}


def note_fork_race(key: str, n: int = 1) -> None:
    """Move a J7 counter. Never raises, and never creates a key: a typo must read as a flat zero
    on a counter that exists rather than as a new one nobody is watching."""
    try:
        if key in FORK_RACE_STATS:
            FORK_RACE_STATS[key] += int(n)
    except Exception:  # noqa: BLE001 — an instrument must never cost the turn
        pass


class RatingHandlersMixin:
    """Mixin providing rating/analysis handler methods for MiraController."""

    async def _handle_outfit_analysis(self, params: dict, user_input: str, context: dict) -> dict:
        """
        Handle: "How do I look?" / "What do you think?" — conversational feedback.
        Uses the structured rating pipeline but omits explicit numeric score in voice.
        """
        return await self._rate_or_analyze_outfit(params, user_input, analysis_mode=True)

    async def _handle_outfit_rating(self, params: dict, user_input: str, context: dict) -> dict:
        """
        Handle: "Rate my outfit" — explicit numerical rating request.
        """
        result = await self._rate_or_analyze_outfit(params, user_input, analysis_mode=False)
        return await self._render_score_if_asked(result, user_input)

    #: B1 (Phase F, W2.6) — the scoring call. Small, constrained, and deliberately NOT the
    #: coaching call: it returns a number and nothing else.
    #: D1 — SCORED OFF THE READ, NOT OFF HER PROSE, and this is the whole fix.
    #:
    #: The first version handed the scorer only "the coach's own assessment of it" and then
    #: defined 7-8 as "a good outfit that works". Her assessment is warm by design -- that is the
    #: product -- so the scorer was being asked to grade a compliment against a band labelled
    #: good. EIGHT OUT OF TEN WAS NOT A MODEL FAILURE; IT WAS THE ARITHMETIC OF THE DESIGN, and
    #: it is why the constant held even on third-party packs (416054b3 x3).
    #:
    #: So the garments come first and her prose comes last, explicitly labelled as encouraging
    #: rather than as evidence. The reason is asked for BEFORE the number: a number produced
    #: after naming the weakest element is a number about that element, and one produced first
    #: is a number the reason is then written to justify.
    #:
    #: MEASURED against the real model, both prompts, same three reads, temperature 0:
    #:
    #:   minimal   (overcoat / merino / wool trousers / derbies)        OLD 8   NEW 7
    #:   moderate  (blazer / graphic tee / joggers / running sneakers)  OLD 8   NEW 4
    #:   serious   (short-sleeved suit jacket / flannel / sweatpants /
    #:              slides with socks)                                  OLD 8   NEW 3
    #:
    #: The old prompt reproduced the constant exactly, on outfits three grades apart, because it
    #: never saw them. The new one orders them correctly and its reasons name things that are in
    #: the READ -- "joggers clash with blazer's formality" -- rather than in her prose.
    _SCORE_PROMPT = (
        "You are scoring an outfit out of ten. Score THE OUTFIT, from the visual read below.\n\n"
        "WHAT IS ACTUALLY IN THE PHOTO:\n{read}\n\n"
        "The coach's spoken note, for context only:\n{assessment}\n\n"
        "The coach is warm and encouraging by design. HER TONE IS NOT EVIDENCE OF QUALITY -- she "
        "says something positive about every outfit, including weak ones. Grade the clothes.\n\n"
        "Most real outfits are ordinary. 9-10 is exceptional and rare. 7-8 works and has nothing "
        "wrong with it. 5-6 has a real problem you could name. Below 5 is broken.\n\n"
        "Answer on ONE line in exactly this form, nothing else:\n"
        "REASON: <the single weakest thing about it, six words or fewer>\n"
        "SCORE: <one integer 1-10>"
    )

    #: What the scorer is shown when there is no read -- a text-only rating request. Naming the
    #: absence beats silently interpolating an empty string, which would leave the prompt asserting
    #: a photo section with nothing under it and hand the model back exactly the prose-only
    #: question this change exists to stop asking.
    _NO_READ = "(no photo — you are scoring from the coach's description alone)"

    #: The first integer 1-10 in the reply. NO `response_format`, and that is not a style
    #: choice: `PersonaClient` raises NotImplementedError for it on the anthropic provider,
    #: which is where the coaching tasks route. My first version passed
    #: `{"type": "json_object"}`, the call raised on every turn, my own except swallowed it at
    #: DEBUG level, and the wave came back 0/3 with nothing in the log -- a silent failure
    #: indistinguishable from the defect it was meant to fix. Constraining a one-token answer
    #: in the prompt and parsing leniently needs no provider feature at all.
    _SCORE_RE = re.compile(r"SCORE:\s*\b(10|[1-9])\b", re.I)
    #: Lenient fallback: a bare number is still a usable answer and refusing it would trade a
    #: shipped score for a format preference. Only consulted when the labelled form is absent.
    _SCORE_RE_LOOSE = re.compile(r"\b(10|[1-9])\b")
    _REASON_RE = re.compile(r"REASON:\s*(.+)", re.I)

    def _score_read_block(self) -> str:
        """The garments the read actually named, for the scorer. Never raises.

        Deliberately just the garments and the framing note: the scorer's job is to grade what is
        in the photo, and handing it the reasoner's own prose judgment would reintroduce the
        problem this replaced -- a score computed from someone else's opinion of the outfit.
        """
        try:
            verdict = getattr(self.state, "get_verdict", lambda: None)()
            perception = verdict.get("perception") if isinstance(verdict, dict) else None
            garments = (perception or {}).get("garments") or []
            named = [
                str(g.get("description") or "").strip()
                for g in garments
                if isinstance(g, dict) and str(g.get("description") or "").strip()
            ]
            if not named:
                return self._NO_READ
            framing = (perception or {}).get("framing") or {}
            occluded = framing.get("occluded") if isinstance(framing, dict) else None
            block = "\n".join(f"- {n}" for n in named[:8])
            if occluded:
                block += f"\n(not visible in the frame: {', '.join(str(o) for o in occluded[:4])})"
            return block
        except Exception:  # noqa: BLE001 — never cost the turn
            return self._NO_READ

    async def _render_score_if_asked(self, result: dict, user_input: str) -> dict:
        """B1 — HE ASKED FOR A NUMBER, SO GIVE HIM ONE. Never raises.

        `rate_out_of_ten` is 0 of 3 and has been for two rounds. It is not a capability gap --
        she returns "Solid eight" unprompted in the third-party runs -- it is a routing gap, so
        the fix is a route rather than a prompt exemplar or a rewriter.

        STRUCTURED OUTPUT, NOT A REWRITE. The coaching turn is left exactly as generated and the
        score is PREPENDED. A rewriter would have to find somewhere in her prose to insert a
        digit, which is the A3 trap in a new costume; a second constrained call answers the
        closed question he actually asked and the coaching still answers the open one.

        SILENT ON FAILURE. If the call fails, times out or returns something that is not a score,
        the coaching turn ships unchanged -- exactly what happens today. A format fix must never
        be able to cost the answer.
        """
        try:
            from controller.coaching_keywords import (
                asks_for_a_score,
                has_a_score,
                render_score,
            )

            text = str((result or {}).get("response") or "")
            if not text.strip() or not asks_for_a_score(user_input):
                return result
            if has_a_score(text):
                return result  # she already gave one
        except Exception:  # noqa: BLE001 — never cost the turn
            return result
        try:
            scored = await self.persona_llm.analyze_with_text_async(
                self._SCORE_PROMPT.format(
                    read=self._score_read_block(),
                    assessment=text[:1200],
                ),
                max_tokens=40,
                temperature=0.0,
            )
            raw = str((scored or {}).get("response") or "")
            match = self._SCORE_RE.search(raw) or self._SCORE_RE_LOOSE.search(raw)
            if not match:
                logger.warning("[B1] scoring call returned no usable number: %r", raw[:80])
                return result
            score = int(match.group(1))
            # THE REASON IS NOT SPOKEN, and that is a deliberate narrowing of what the plan asked
            # for. Her prose already reasons; prepending a second reason would ship the same
            # judgment twice in two voices, and the wording would be copy rather than a fix. What
            # the reason is FOR is grounding the number -- asked before the score so the score is
            # about the thing it names -- and logging it is what makes a suspicious score
            # auditable after the fact instead of a bare digit nobody can argue with.
            _reason = self._REASON_RE.search(raw)
            if _reason:
                logger.info("[B1] score %s because: %s", score, _reason.group(1).strip()[:80])
            line = render_score(score, following=text)
            if not line:
                logger.warning("[B1] score %s is out of range, shipping unchanged", score)
                return result
            logger.info("[B1] scored %s for an explicit rating request", score)
            return {**result, "response": f"{line} {text}".strip()}
        except Exception as e:  # noqa: BLE001 — the coaching turn ships unchanged
            # WARNING, NOT DEBUG. The first version logged this at debug, the call raised on
            # every single turn, and the wave came back 0/3 looking exactly like the original
            # defect. A gate that fails silently is indistinguishable from a gate that never
            # ran, which is the thing this round has booked twice.
            logger.warning("[B1] scoring call failed, coaching turn ships unchanged: %s", e)
            return result

    def _frame_hash(self, frame_data: bytes | None = None) -> str | None:
        """MD5 of frame bytes for cache keying."""
        data = frame_data or self.state.current_frame
        return hashlib.md5(data).hexdigest() if data else None

    def _resolve_occasion(self, params: dict | None = None, default: str = "casual") -> tuple[str, bool]:
        """Unified occasion resolution. Returns (occasion, is_user_provided).

        Three sources in priority order:
          1. params["occasion"] — extracted by intent classifier from user's request
          2. self.fsm.occasion — set earlier in session
          3. default fallback — "casual" (NOT a user signal)
        """
        params = params or {}
        params_occasion = params.get("occasion")
        fsm_occasion = self.fsm.occasion if self.fsm else None
        user_provided = params_occasion or fsm_occasion
        return (user_provided or default, bool(user_provided))

    def _current_occasion(self) -> str:
        """Shorthand for current occasion (for cache checks)."""
        return (self.fsm.occasion if self.fsm else None) or "casual"

    def _has_fresh_deep_read(self, require_occasion_match: bool = True, for_occasion: str | None = None) -> bool:
        """Check if a stashed deep-scoring result (from parallel architecture,
        pre-emptive scoring, or vision cache) matches the current frame AND
        occasion context.

        require_occasion_match (reviewer R5): when True, verifies that the
        stashed result's _scored_occasion matches the occasion being asked
        about. A casual-scored result won't serve an interview request even
        if the frame hash matches. Exact string match for now; post-TestFlight
        can upgrade to occasion-class matching.

        for_occasion (board #497 R3): THE OCCASION THIS TURN IS ASKING ABOUT.
        This used to compare against `self._current_occasion()`, which reads
        `fsm.occasion` — and the FSM mirror only writes when fsm.occasion is
        EMPTY, so it holds the FIRST occasion of the session forever. Turn 1
        "rate this for brunch" stashed brunch; turn 2 "how about for the
        wedding?" then matched brunch-against-brunch, hit the cache, and
        narrated the BRUNCH-scored read under "Occasion context: wedding".
        The fork correctly refused that verdict (occasion mismatch), so PROD
        voiced it — wrong-occasion advice on the exact beat where the user
        gave the clearest possible signal. Callers pass the resolved occasion;
        None falls back to the old behaviour for callers that have none.
        """
        import time

        fh = self._frame_hash()
        if not fh:
            return False

        current_occasion = for_occasion if for_occasion is not None else self._current_occasion()

        def _occasion_matches(result: dict) -> bool:
            if not require_occasion_match:
                return True
            scored = result.get("_scored_occasion")
            if not scored:
                return True  # legacy result without occasion tag — accept
            return scored == current_occasion

        # Primary path: state.last_rating populated by background scoring
        lr = self.state.last_rating
        if lr and lr.get("frame_data"):
            if self._frame_hash(lr["frame_data"]) == fh and _occasion_matches(lr):
                return True

        # Secondary path: vision_cache on MiraController
        vc = getattr(self, "_vision_cache", {})
        if fh in vc:
            ts, cached_result = vc[fh]
            if time.monotonic() - ts < 30 and _occasion_matches(cached_result):
                self.state.last_rating = {
                    **cached_result,
                    "frame_data": self.state.current_frame,
                    "_scored_occasion": cached_result.get("_scored_occasion"),
                }
                return True
            elif time.monotonic() - ts >= 30:
                del vc[fh]

        return False

    async def _narrate_from_stashed_rating(
        self, user_input: str, analysis_mode: bool, params: dict | None = None
    ) -> dict:
        """Consume a stashed deep-scoring result from state.last_rating —
        skip vision entirely, just narrate. This is the delivery path for the
        parallel architecture's background scoring result."""
        params = params or {}
        score_result = self.state.last_rating
        occasion = (
            params.get("occasion")
            or (self.fsm.occasion if self.fsm else None)
            or self.state.context.get("occasion", "casual")
        )
        user_provided_occasion = params.get("occasion") or (self.fsm.occasion if self.fsm else None)

        base_response = format_rating_response(score_result, tier=3, analysis_mode=analysis_mode)
        response_text = await self._narrate_rating_coaching(
            base_response=base_response,
            score_result=score_result,
            user_input=user_input,
            analysis_mode=analysis_mode,
            occasion=occasion,
            occasion_known=bool(user_provided_occasion),
        )
        self.state.set_flow(ConversationFlow.RATING)
        logger.info("Narrated from stashed deep-read (parallel hit)")

        # F6 (fable flag-ON review): the proactive hint is keyed off prod's numeric score, so on a
        # fork turn it can append "this is working!" under an "almost, swap the sneakers" fork line.
        # Skip it when the fork voiced this read; the fork line already carries its own reaction beat.
        if self.modality != "voice" and not getattr(self, "_last_narration_used_fork", False):
            response_text = self._add_proactive_hint(response_text, "rating", score_result)

        return {"response": response_text, "data": score_result}

    def _fork_ready(self, ready: bool, reason: str, detail: str = "") -> bool:
        """Log the fork-readiness outcome AND record it on the turn's metrics.

        Recorded, not just logged, because "was this Eura's reasoner or the old prod scorer?" is a
        question a GRADER has to answer per row, and _narrate_from_fork_verdict returns
        {"data": None} — indistinguishable downstream from a prod narration. Grading the old path
        believing it is the new one is the silent way a QA sheet stops measuring what it claims to.

        fork_off is recorded but NOT logged: it is the steady state when the fork is off, not an event.
        """
        if reason != "fork_off":
            logger.info(f"[FORK_READY] {'yes' if ready else 'no=' + reason}{' | ' + detail if detail else ''}")
        metrics = getattr(self, "_pipeline_metrics", None)
        if isinstance(metrics, dict):
            metrics["fork_ready"] = reason
        # J7 — the session-level counter, beside the per-turn metric. The per-turn field answers
        # "which path did THIS row take"; the counter answers "how often does the race fire", and
        # only the second one can say whether a fix worked.
        if reason != "fork_off":
            note_fork_race("evaluated")
            note_fork_race("ready" if ready else reason)
        return ready

    def _has_fresh_fork_read(self, occasion: str, occasion_known: bool) -> bool:
        """THE FORK'S OWN RATING-READY SIGNAL (board #497 R4, Option A).

        The prod equivalent (_has_fresh_deep_read) asks "is there a scored result for this frame and
        occasion?". This asks the same question of the fork's own artifact, so the delivery path
        stops depending on a scorer that is being deleted.

        Deliberately NOT a synthetic last_rating. Faking a score to satisfy a gate would put a number
        back into the pipeline one layer below the one Y3 just removed it from — and the fork does
        not produce a score, on purpose (#394 §6 / #404: it is ~3 points of run-to-run noise).

        Three conditions, the same three the narrator itself enforces, so a read that passes here is
        one the narrator can actually voice:
          - the fork is on and a verdict is held;
          - that verdict's photo is the photo in hand (#484 Q1);
          - it was computed for the occasion THIS turn is asking about (F2).
        """
        try:
            # Each decline says WHICH of the four it was. They are four different problems wearing
            # one return value: not_ready is the ~23s pipeline losing the race to the user's next
            # beat (a LATENCY cost), while frame/occasion mismatch is a LOGIC cost. Collapsed into a
            # bare False, "the read didn't narrate" was untriageable from logs and we could not
            # answer how often the considered read is actually reached — the same trap #497 called
            # out ten lines down, where one line covered three situations.
            #
            # `fork_off` was a FIFTH reason and is gone with the flag (board #711). Nothing else
            # collapses: the remaining four stay distinguishable for exactly the reason above.
            verdict = self.state.get_verdict()
            if not isinstance(verdict, dict):
                return self._fork_ready(False, "not_ready", "verdict still computing or absent")
            disposition = ((verdict.get("derived") or {}).get("disposition") or "").strip().lower()
            if disposition not in ("yes", "almost", "no", "probe"):
                # malformed — the narrator would refuse it too
                _mark_read_narrated(verdict, False, getattr(self, "_pending_bg_tasks", None))
                return self._fork_ready(False, "malformed", f"disposition={disposition!r}")
            if not _verdict_matches_frame(self.state.get_verdict_frame_hash(), self._frame_hash()):
                # A turn ASKED and this read could not serve it — an honest False, not a NULL.
                # not_ready and fork_off are deliberately NOT marked: not_ready has no stored
                # artifact to mark yet, and fork_off is a steady state rather than an event (#617).
                _mark_read_narrated(verdict, False, getattr(self, "_pending_bg_tasks", None))
                return self._fork_ready(False, "frame_mismatch", "verdict is for a superseded photo")
            want = occasion if occasion_known else None
            got = (verdict.get("subject") or {}).get("occasion")
            if got != want:
                _mark_read_narrated(verdict, False, getattr(self, "_pending_bg_tasks", None))
                return self._fork_ready(False, "occasion_mismatch", f"verdict_for={got!r} turn_wants={want!r}")
            return self._fork_ready(True, "yes", "fork narrates this turn")
        except Exception:
            logger.debug("fork readiness check skipped", exc_info=True)
            return False

    async def _narrate_from_fork_verdict(
        self, user_input: str, analysis_mode: bool, occasion: str, occasion_known: bool
    ) -> dict:
        """Voice the fork's held verdict WITHOUT going through the prod scorer's stash (R4).

        The prod delivery path (_narrate_from_stashed_rating) hands the narrator a score_result and a
        format_rating_response template. Neither is the fork's: on a fork turn the narrator sources
        level/why/fix from the verdict (the #384 authority swap), and the template it would fall back
        to leads with "X out of 10" — which Y3 already had to intercept.

        So this hands over the same two things in fork-shaped form: a SCORELESS base response (used
        only if narration fails, where a number would be a correctness bug) and whatever prod read
        happens to exist for THIS frame — passed solely so [REASONER_DIVERGENCE] keeps comparing the
        two brains during the comparison window (#492). When the scorer is gone that argument is
        simply empty, and nothing here changes.
        """
        score_result: dict = {}
        lr = self.state.last_rating
        if isinstance(lr, dict) and lr.get("frame_data") and self._frame_hash(lr["frame_data"]) == self._frame_hash():
            score_result = lr  # same photo — a real comparison, not a stale one

        response_text = await self._narrate_rating_coaching(
            base_response="Let me get another look at that one.",
            score_result=score_result,
            user_input=user_input,
            analysis_mode=analysis_mode,
            occasion=occasion,
            occasion_known=occasion_known,
        )
        self.state.set_flow(ConversationFlow.RATING)

        # The proactive hint is keyed off prod's numeric score (F6), so it can append "this is
        # working!" under an "almost, swap the sneakers" fork line. This path is fork-voiced by
        # definition, so it never applies here.
        return {"response": response_text, "data": None}

    def _compress_frame_for_vision(self, frame: bytes | None = None) -> bytes:
        """Compress the current frame to 1024px max for vision API calls.

        iPhone frames are 4032×3024. Resizing to 1024px preserves fashion
        detail while cutting upload bytes ~16×. Falls back to the original
        frame if compression fails (corrupt image, OOM, etc.).
        """
        # `frame` explicit (board #513): the reasoner CAPTURES the frame at the top of its run and
        # checks later whether it was superseded. Re-reading state.current_frame here would compress
        # whatever photo is current AT CALL TIME — so a photo landing mid-run would be sent to the
        # vision calls while the verdict was stored against the captured frame's hash. Different
        # photo, wrong fingerprint, and the #484 Q1 guard would have no way to see it. Callers that
        # hold a frame pass it; callers that do not get today's behaviour.
        frame = frame if frame is not None else self.state.current_frame
        if not frame:
            return frame
        try:
            from utils.image_utils import compress_image

            return compress_image(frame, quality=85, max_size=(1024, 1024))
        except Exception:
            return frame

    async def _fire_background_scoring(
        self,
        occasion: str,
        season: str,
        weather: str,
        user_profile: dict | None,
        references: list | None,
        should_compare: bool,
    ) -> None:
        """Fire the full score_outfit_from_photo in the background and stash
        the result on state.last_rating when it completes. This task outlives
        the handler return — the partial-read response has already been sent.
        """
        try:
            original_frame = self.state.current_frame
            if not original_frame:
                return
            compressed = self._compress_frame_for_vision()
            result = await score_outfit_from_photo(
                image_data=compressed,
                occasion=occasion,
                season=season,
                weather=weather,
                reference_images=references,
                comparison_mode=should_compare,
                user_profile=user_profile,
            )
            import time

            # Stash ORIGINAL frame data for MD5 comparison in _has_fresh_deep_read
            # (state.current_frame is the original, not compressed).
            self.state.last_rating = {**result, "frame_data": original_frame, "_scored_occasion": occasion}
            # Also write to the vision_cache for secondary cache path
            fh = self._frame_hash(original_frame)
            if fh and hasattr(self, "_vision_cache"):
                self._vision_cache[fh] = (time.monotonic(), result)
            logger.info(f"Background deep scoring complete: score={result.get('score')}")
        except Exception as e:
            logger.warning(f"Background deep scoring failed (next turn re-runs vision): {e}")

    def prewarm_reasoner_from_frame(self) -> None:
        """Fire-at-frame-arrival (board #470): start the background reasoner the MOMENT a photo lands
        (from camera_transport.receive_invocation_frame), not on the first rating beat — so its
        considered verdict is ready ~10-20s sooner, before the user has even asked for a rating.

        Fork-gated + fire-and-forget; never blocks (the head-start IS the point). Fires with the
        best-known occasion (fsm.occasion, or None if unstated); the rating turn's re-warm gate
        corrects it if the user names a different occasion later, so this is a strict improvement over
        firing only on the rating beat. Synchronous + no running loop (sim/test) -> no-op; the rating
        turn warms it the old way. Never raises: a prewarm miss must not cost the frame.
        """
        try:
            if not self.state.current_frame:
                return
            try:
                loop = asyncio.get_running_loop()
            except RuntimeError:
                return  # no event loop (sync caller) — the rating turn will warm it
            occasion = getattr(self.fsm, "occasion", None) if getattr(self, "fsm", None) else None
            task = loop.create_task(self._fire_background_reasoner(occasion, "", None))
            if hasattr(self, "_pending_bg_tasks"):
                self._pending_bg_tasks.append(task)
        except Exception:
            logger.debug("reasoner prewarm-on-frame skipped", exc_info=True)

    async def _fire_background_reasoner(self, occasion: str | None, utterance: str, weather: str | None = None) -> None:
        """P4.1 async (board #442/#450): run the REASONER (A+B+C+situation) in the BACKGROUND off the
        same frame, and stash its verdict via set_verdict when done. The live turn already returned a
        fast warm read; by the user's next beat the verdict is ready and the fork narrator voices the
        considered read. NEVER blocks the voice path — a reasoner failure just means the fork falls
        back to prod that turn. Fire-and-forget alongside _fire_background_scoring.

        This is the VOICE shape: two-beat, failure-tolerant, exceptions swallowed on purpose because
        the fork was optional here. TEXT takes the same core through _await_text_verdict and does NOT
        swallow — see board #488, where the fork became the product and a failed read is a failed turn.
        """
        try:
            await self._compute_and_store_verdict(occasion, utterance, weather, stage="prewarm")
        except Exception as e:
            # W1 — RECORD THE FAILURE AS A STATE, not only as a log line. The swallow below is
            # still right (a prewarm miss must not cost the voice path), but swallowing it
            # SILENTLY is what made a failed read indistinguishable from a slow one.
            # A10 — A REFUSAL IS NOT A FAILURE, and the difference decides the copy. The model
            # looked at a dog and correctly declined; "I couldn't read it, one more?" invites a
            # second photo of the dog, which is what 7 of 7 not-clothing runs produced.
            _record_look_state(self.state, reasoner_failed=True, refused=_is_refusal(e))
            logger.warning(f"[REASONER_PREWARM] stage=prewarm | FAILED; no claim may be made: {e}")

    async def _await_text_verdict(self, occasion: str | None, utterance: str, weather: str | None = None) -> bool:
        """SYNCHRONOUS fork run for the TEXT door (board #488/#492). Returns True when a verdict is
        stored and voiceable, False when it is not.

        Text is one-message-in-one-reply-out, so there is no later beat to voice a considered read on
        and no head-start to hide the wait behind — the turn waits for the real answer. Marcus's call
        (#485): people wait for AI tools; a placeholder they have to prompt past is worse than a wait.

        NO BOUND, NO FALLBACK (#488): the fork is the product. False here means the turn tells the
        user the read did not come through — it does NOT quietly become the prod scorer's read. That
        matters beyond principle: the prod scorer is deleted after the comparison window (#492 says
        before Aug 7), so a UX built on its presence would fall off a cliff the day it goes.
        """
        try:
            return await self._compute_and_store_verdict(occasion, utterance, weather, stage="text_sync")
        except Exception as e:
            _record_look_state(self.state, reasoner_failed=True, refused=_is_refusal(e))
            logger.warning(f"[REASONER_TEXT] stage=text_sync | FAILED; the turn reports the failure: {e}")
            return False

    async def _compute_and_store_verdict(
        self,
        occasion: str | None,
        utterance: str,
        weather: str | None = None,
        *,
        stage: str = "prewarm",
        _retry: bool = True,
    ) -> bool:
        """Run A+B+situation+C for the frame in hand and store the verdict, or JOIN a run already
        going for it. RAISES on reasoner failure — each caller decides what that means (voice
        swallows, text reports).

        Returns True when a verdict for THIS frame is stored — whether this call computed it or
        waited for someone else's run. False when there is no frame, when the frame was superseded
        mid-run, or when the run we joined served a different photo and the one bounded retry did not
        land either. Each of those logs its own reason: "no verdict" used to be one line for three
        very different situations, which made a FORK_READ_FAILED impossible to triage from logs.
        """
        frame = self.state.current_frame
        if not frame:
            logger.info(f"[REASONER_PREWARM] stage={stage} | no_verdict=no_frame")
            return False

        # R2 (fable review, board #497): JOIN THE RUN IN FLIGHT — do not bail out of it.
        #
        # This used to be a boolean (_reasoner_prewarm_inflight) that returned False, and False means
        # "no verdict", which on the text door means the retry line. A ~42s wait is exactly when a
        # user sends again, so the sequence was: m1 starts the run; m2 arrives mid-run, hits the
        # guard, gets "that didn't come through — send it again?"; the user does exactly that, which
        # supersedes the frame AND hits the guard again; and m1 then completes only to discard
        # itself. Three failure lines, zero reads, one perfectly good pipeline run thrown away.
        #
        # F3's original point stands — two concurrent runs would double the bill and race on
        # set_verdict — but the answer is to WAIT for the one already going, not to fail the turn.
        existing = getattr(self, "_reasoner_run_task", None)
        if existing is not None and not existing.done():
            logger.info(f"[REASONER_PREWARM] stage={stage} | joining=run_already_in_flight")
            # shield: if OUR turn is cancelled, the shared run must survive for whoever else is
            # waiting on it. Its exception belongs to whoever started it — we judge by what landed.
            with contextlib.suppress(Exception):
                await asyncio.shield(existing)
            if self.state.get_verdict() and self.state.get_verdict_frame_hash() == self._frame_hash(frame):
                logger.info(f"[REASONER_PREWARM] stage={stage} | joined=verdict_ready")
                return True
            if not _retry:
                logger.info(f"[REASONER_PREWARM] stage={stage} | no_verdict=joined_run_did_not_serve_this_frame")
                return False
            # The run we joined was for a different photo, or it failed. Take one turn of our own —
            # bounded, so a frame flip-flop cannot loop.
            return await self._compute_and_store_verdict(occasion, utterance, weather, stage=stage, _retry=False)

        task = asyncio.ensure_future(self._run_verdict_once(frame, occasion, utterance, weather, stage=stage))
        self._reasoner_run_task = task
        try:
            return await task
        finally:
            if getattr(self, "_reasoner_run_task", None) is task:
                self._reasoner_run_task = None

    async def _setting_facts_for_reasoner(self) -> dict[str, str]:
        """The allowlisted setting facts for THE ROOM (#530 item 3), from tier-1 memory.

        Loads tier-1 if it is not up yet rather than reading whatever happens to be cached: the
        prewarm can be the FIRST thing that runs in a session, and a verdict that asks about his job
        because memory had not loaded yet would be worse than the small read. Failure is non-fatal —
        no facts means THE ROOM asks, which is exactly today's behaviour.
        """
        try:
            await self._ensure_tier1_loaded()
        except Exception as e:  # memory must never take down a reasoner run
            logger.debug("[REASONER_SETTING_FACTS] tier1 load failed, proceeding without: %s", e)
        return _setting_facts((getattr(self, "_tier1_memory", None) or {}).get("known_facts"))

    async def _run_verdict_once(
        self, frame: bytes, occasion: str | None, utterance: str, weather: str | None = None, *, stage: str = "prewarm"
    ) -> bool:
        """ONE reasoner run for `frame`. Raises on reasoner failure; returns False when the frame was
        superseded mid-run. Callers coordinate; this just runs (R2, board #497)."""
        import time

        t0 = time.monotonic()
        try:
            from services.reasoner import artifact_to_dict, rerun_situation_only, run_ab, run_c
            from services.reasoner.schema import RawRef, SubjectBlock

            subject = SubjectBlock(
                subject_type="worn_outfit",
                provenance="camera",
                garments=[],
                occasion=occasion,
                weather=weather,
                utterance=utterance,
                raw_ref=RawRef(),
                # (e) board #476 item 4: what he already said, for the SITUATION layer only. On the
                # fire-at-frame prewarm the utterance is empty and history carries it instead; on a
                # rating beat both are present and the de-dupe collapses them.
                situational_context=_situational_context(getattr(self.state, "conversation_history", None), utterance),
                # #530 item 3: what he told her in EARLIER sessions, so THE ROOM stops asking about
                # his workplace once it knows. Tier-1 memory is session-cached, so this is one DB
                # read per session at worst — and it happens on the background prewarm, never on the
                # path that produces the spoken reply.
                setting_facts=await self._setting_facts_for_reasoner(),
            )
            # c2 (board #467c): PARTIAL RE-RUN. Perception (A) + the taste-blind verdict (B) are
            # occasion-INDEPENDENT — so when this re-warm is for the SAME frame as a cached A+B (e.g.
            # defer-and-ask refined the occasion, garments unchanged), reuse them and re-run ONLY the
            # situation layer for the new occasion (~12s: situation + C), instead of a fresh ~42s
            # pipeline. Keyed on frame hash; a new outfit (hash miss) forces a full run + re-cache.
            fh = self._frame_hash(frame)
            cached = getattr(self, "_reasoner_ab_cache", None)
            partial = bool(cached and fh and cached[0] == fh)
            if partial:
                ab = await rerun_situation_only(cached[1], subject)
            else:
                # COMPRESS BEFORE THE VISION CALLS (board #511/#513). The reasoner was sending the
                # RAW camera frame to both OBSERVATION and THE READ — a 4032x3024 iPhone capture,
                # ~1.5MB, uploaded twice — while prod's own vision path has always compressed to
                # 1024px for the SAME task. This is not a quality trade: _compress_frame_for_vision's
                # own docstring records the judgement ("resizing to 1024px preserves fashion detail"),
                # and prod has shipped it all along. The reasoner simply never inherited it.
                #
                # Measured (#511, n=2): ~2s, effectively all of it inside OBSERVATION. THE READ is
                # generation-bound, so the payload disappears inside it — the win is real but small,
                # and it is NOT the answer to latency (THE READ is ~65% of the wall clock).
                #
                # The FRAME HASH is taken on the RAW frame above, deliberately: it identifies the
                # PHOTO, and it is what the c2 partial-re-run cache and the narrator's photo-identity
                # guard (#484 Q1) key on. Hashing the compressed bytes would make identity depend on
                # compression settings, so a tweak here would silently invalidate every held verdict.
                ab = await run_ab(self._compress_frame_for_vision(frame), subject)
                if fh:
                    self._reasoner_ab_cache = (fh, ab)
            # c2 refine: this read REPLACES an earlier one for the same photo at a refined
            # occasion. parent_artifact_id links them so the corpus shows the defer-and-ask pair
            # as one exchange rather than two unrelated reads of the same outfit. The column was
            # designed for exactly this and has never been exercised, because nothing has ever
            # written a production row (board #584).
            parent_id = ((self.state.get_verdict() or {}).get("artifact_id")) if partial else None
            art = await run_c(
                ab,
                # The real session id. SessionState always has one (uuid default_factory), so the
                # old "prewarm" literal only ever fired for a test double — but a corpus row
                # attributed to a session named "prewarm" is a row that cannot be joined to
                # anything, so the fallback stays only as a last resort rather than a shrug.
                session_id=str(getattr(self.state, "session_id", None) or "prewarm"),
                turn_index=_current_turn_index(),
                base_subject=subject,
                user_id=self.user_id,
                frame_hash=fh,
                parent_artifact_id=parent_id,
            )
            # WRITE IT DOWN. Before the supersede check below on purpose: a read that lost the race
            # to a newer frame still HAPPENED, and "how often does the considered read arrive too
            # late" is one of the questions this table exists to answer. Skipping those rows would
            # make the corpus quietly flattering — only the reads that won would ever be recorded.
            _persist_verdict_artifact(art, getattr(self, "_pending_bg_tasks", None))
            # F1 (fable): a NEWER frame arrived while we ran (fire-and-forget race). Do NOT resurrect
            # this now-stale verdict — that would defeat the receive_invocation_frame clear and voice the
            # previous outfit's read for the new look.
            if self.state.current_frame is not frame:
                # Y4 (board #497) falls out of R2: the task clears itself on the way out, so the NEXT
                # caller starts a fresh run for the new frame instead of finding a stuck flag and
                # silently skipping the head-start on exactly the beat the outfit changed.
                logger.info(f"[REASONER_PREWARM] stage={stage} | no_verdict=frame_superseded_mid_run")
                # TERMINAL: a newer photo landed, so this read will never be voiced. That is one of
                # the honest False cases #618 named — the row was written on purpose (#588 keeps the
                # reads that LOST the race, so the corpus does not flatter the pipeline), and this
                # is what stops it sitting at NULL forever pretending nobody asked.
                _mark_read_narrated(artifact_to_dict(art), False, getattr(self, "_pending_bg_tasks", None))
                return False
            # Stamp the photo's fingerprint alongside the verdict (board #484 Q1) so the narrator can
            # refuse it for a different photo. `fh` is this frame's hash, computed above for the c2
            # partial-re-run cache — the same identity, reused rather than recomputed.
            _artifact_d = artifact_to_dict(art)
            self.state.set_verdict(_artifact_d, frame_hash=fh)
            # W1 — and classify what the look actually gave us. A verdict landing is not the
            # same as a readable photo: twice in 43 audit cells OBSERVATION returned zero
            # garments while THE READ, which is multimodal and sees the photo itself, returned
            # a confident judgment about a jacket. Both stages "succeeded" and they disagreed,
            # and nothing in `run_ab` asks whether they agree.
            _record_look_state(self.state, artifact=_artifact_d)
            # TIMING (P4.1): wall-clock to the READY verdict is the seamlessness metric — did the
            # background reasoner beat the user's next beat? Per-phase latency_ms is the diagnostic
            # (B/situation run in parallel, so the sum exceeds the wall-clock; verdict is the long pole).
            elapsed_ms = int((time.monotonic() - t0) * 1000)
            phase_ms = {r.phase: r.latency_ms for r in (getattr(art, "phase_runs", None) or [])}
            logger.info(
                f"[REASONER_PREWARM] stage={stage} | mode={'partial' if partial else 'full'} | "
                f"ready_ms={elapsed_ms} | disposition={art.derived.disposition} | phase_ms={phase_ms}"
            )
            return True
        except Exception:
            elapsed_ms = int((time.monotonic() - t0) * 1000)
            logger.info(f"[REASONER_PREWARM] stage={stage} | failed_after_ms={elapsed_ms}")
            raise

    async def _rate_or_analyze_outfit(
        self,
        params: dict,
        user_input: str,
        analysis_mode: bool,
    ) -> dict:
        """Shared core for outfit analysis and rating.

        analysis_mode=True  → omits explicit "X out of 10" from voice output
        analysis_mode=False → includes numeric score

        Architecture (camera-on path):
        - Deep-read consumption: if state.last_rating has a stashed result
          from a previous parallel call AND frame matches, skip vision
          entirely → narrate from cache (~1-2s).
        - Parallel partial-read: fire a fast vision ID + full scoring in
          parallel. Return the partial read in ~2-3s. Full scoring stashes
          on last_rating in the background for the next turn to consume.
        - Case A (occasion unknown): partial read asks occasion.
        - Case B (occasion known): partial read gives warm reaction, no
          question. Next turn consumes the deep read.
        """
        # A2 (board CAMERA-AND-IMAGE-TESTING, amendment 1) — THE ORDERING ANSWER, recorded
        # at the top of the one handler every photo turn goes through. Detect-only: it reads
        # two monotonic stamps and writes a payload key. Nothing branches on it.
        #
        # It goes BEFORE the frame check on purpose. A turn with no frame is exactly the case
        # where "the photo never arrived" and "the photo arrived after she was asked" have to
        # be distinguishable, and a note that only fires on the happy path would be blind to
        # the more interesting half.
        _note_prewarm_ordering(self.state)

        # Frame availability check
        if not self.state.current_frame:
            if not self.camera_active:
                return await self._coach_rating_blind(user_input, analysis_mode)
            return {"response": format_error_response("no_frame"), "data": None}

        if not self.camera_active and self.state.is_frame_stale():
            return await self._coach_rating_blind(user_input, analysis_mode)

        try:
            # === OCCASION RESOLUTION (must run BEFORE deep-read check) ===
            occasion, user_provided_occasion = self._resolve_occasion(params)

            # === DEFER-AND-ASK (c1, board #467c) ===
            # If the reasoner's held verdict is CONDITIONAL (situation.needs_clarification — the outfit
            # is right for one reading of the occasion and wrong for another; e.g. green_linen for "a
            # night out": fine at a beach bar, underdressed at a cocktail lounge), don't commit a
            # verdict — ASK the venue question and defer. The answer routes back
            # (pending_clarification='rating_venue') with a refined occasion, which the re-warm gate
            # re-runs the reasoner for, so C can give the venue-tailored fix. Checked here so it covers
            # BOTH the deep-read cache-hit path and the main path with one gate.
            _venue_gate = await self._venue_clarification_gate(
                user_input, occasion, user_provided_occasion, analysis_mode
            )
            if _venue_gate is not None:
                return _venue_gate

            # === FORK DELIVERY SEAM (board #497 R4, Option A) ===
            # THE FORK'S OWN READINESS SIGNAL. Everything below this block reaches
            # _narrate_rating_coaching — the only place a fork verdict is ever voiced — through the
            # deep-read cache-hit branch, which requires state.last_rating, which is written
            # EXCLUSIVELY by the prod scorer. So the fork has been riding prod's stash to reach its
            # own delivery path. Delete the scorer (board #488/#492, before Aug 7) with no rework and
            # _has_fresh_deep_read is False forever: every voice rating beat returns the Case-B
            # deferral template, with a completed verdict sitting in state and no beat that ever
            # voices it — and nothing fails loudly at the delete site.
            #
            # So the fork now gates on ITS OWN artifact and narrates from it. Checked BEFORE the prod
            # stash because the fork is the product: when both reads are ready for this frame, the
            # considered one wins.
            if self._has_fresh_fork_read(occasion, user_provided_occasion):
                logger.info("[REASONER_DELIVERY] fork read ready for this frame — narrating from the verdict")
                return await self._narrate_from_fork_verdict(
                    user_input, analysis_mode, occasion, user_provided_occasion
                )

            # === DEEP-READ CONSUMPTION PATH (reviewer C1 + R4) ===
            # If the parallel/pre-emptive architecture's background scoring
            # already completed and matches the current frame + occasion,
            # skip vision entirely. Makes follow-up turns instant (~1-2s).
            #
            # R4: ONLY consume when occasion is user-provided. Pre-scores
            # with occasion="casual" (the default) should NOT serve
            # occasion-unknown cases — those need the partial-read flow
            # to ask the user first. This prevents wrong-occasion advice.
            if user_provided_occasion and self._has_fresh_deep_read(for_occasion=occasion):
                logger.info("Deep-read cache hit (occasion known) — narrating from stashed last_rating")
                # F4 (fable flag-ON review; board #463): this cache-hit path returns BEFORE the
                # camera-active re-warm gate below, so if the first beat's prewarm FAILED (or never
                # ran) the fork would silently never engage for this outfit — every later beat just
                # replays the stashed prod read. Re-warm here too (fire-and-forget; a run already in
                # flight is JOINED rather than duplicated — board #497 R2) so the fork's considered
                # read can land on a later beat. Frame is present here; the run reads current_frame.
                _held = self.state.get_verdict()
                _held_occ = ((_held or {}).get("subject") or {}).get("occasion")
                if _held is None or _held_occ != occasion:
                    _weather = params.get("weather", self.state.context.get("weather", "mild"))
                    _rw = asyncio.create_task(self._fire_background_reasoner(occasion, user_input, _weather))
                    if hasattr(self, "_pending_bg_tasks"):
                        self._pending_bg_tasks.append(_rw)
                return await self._narrate_from_stashed_rating(user_input, analysis_mode, params)
            # Mirror onto FSM so subsequent reads this session skip the gate
            if self.fsm is not None and not self.fsm.occasion and user_provided_occasion:
                self.fsm.occasion = occasion

            season = params.get("season", self.state.context.get("calendar_season", "current"))
            weather = params.get("weather", self.state.context.get("weather", "mild"))

            # Profile + aesthetic fingerprint (cached)
            await self._ensure_user_profile_cached()
            user_profile = self._get_cached_user_profile()
            if hasattr(self, "_ensure_tier1_loaded"):
                await self._ensure_tier1_loaded()
                tier1 = getattr(self, "_tier1_memory", None) or {}
                aesthetic = tier1.get("aesthetic_fingerprint") or {}
                if aesthetic and user_profile is not None:
                    user_profile = {**user_profile, "style_dna": aesthetic}

            # Comparison intent
            should_compare = any(kw in user_input.lower() for kw in RATING_COMPARISON_KEYWORDS)
            references = None
            if should_compare and self.state.has_references():
                references = self.state.get_usable_references("outfit_comparison")
                if not references:
                    references = self.state.get_usable_references("vibe_matching")
                if not references and analysis_mode:
                    references = self.state.reference_images[:1]

            # === CAMERA-ACTIVE PARALLEL ARCHITECTURE ===
            if self.camera_active:
                # Fire the full scoring in the background NOW — it'll stash
                # on last_rating when done, even after we return the partial.
                scoring_task = asyncio.create_task(
                    self._fire_background_scoring(
                        occasion,
                        season,
                        weather,
                        user_profile,
                        references,
                        should_compare,
                    )
                )
                # Track the task so session-end drain catches it
                if hasattr(self, "_pending_bg_tasks"):
                    self._pending_bg_tasks.append(scoring_task)

                # P4.1 async (board #442/#450): pre-warm the REASONER off the same frame, fire-and-forget,
                # so the fork's considered read is ready by the user's next beat. Only when the fork is
                # enabled (no point running a 3-call reasoner if the fork narrator won't voice it), and
                # only once per frame (a fresh verdict already in hand means it ran on a prior beat).
                # F2 (fable flag-ON review): the reasoner must be computed for the ACTUAL occasion. Pass
                # the user-provided occasion, or None when it is unknown (run_ab then skips the situation
                # call -> structural 'on'). (RE-)warm when there is no verdict yet OR the stale verdict was
                # computed for a DIFFERENT occasion than this turn's, so a verdict is never voiced for the
                # wrong occasion (the Case-A "casual" default previously baked the wrong occasion in).
                _reasoner_occasion = occasion if user_provided_occasion else None
                _held_verdict = self.state.get_verdict()
                _held_occasion = ((_held_verdict or {}).get("subject") or {}).get("occasion")
                if _held_verdict is None or _held_occasion != _reasoner_occasion:
                    reasoner_task = asyncio.create_task(
                        self._fire_background_reasoner(_reasoner_occasion, user_input, weather)
                    )
                    if hasattr(self, "_pending_bg_tasks"):
                        self._pending_bg_tasks.append(reasoner_task)

                if (
                    not user_provided_occasion
                    and self.fsm is not None
                    and not self.fsm.in_session_state.get("rating_occasion_asked")
                ):
                    # === CASE A: OCCASION UNKNOWN — partial read + ask ===
                    self.fsm.in_session_state["rating_occasion_asked"] = True
                    logger.info("Parallel Case A: partial read + occasion ask (deep scoring in background)")
                    return await self._ask_rating_occasion_gate(user_input, params, analysis_mode)
                else:
                    # === CASE B: OCCASION KNOWN — warm reaction, no question ===
                    logger.info("Parallel Case B: warm partial read (deep scoring in background)")
                    return await self._camera_partial_read_warm(user_input, occasion, analysis_mode)

            # === A READ IS IN FLIGHT: BRIDGE, DO NOT GUESS (Phase F, W3.4) ===
            #
            # RULED BY MARCUS AT BOARD #94, and the causal chain was verified end to end before
            # this was written rather than reasoned from the branch names:
            #
            #   photo_flat_garment has no camera_mode  -> camera_active is False
            #   -> the parallel block above never runs -> no Case A, no Case B, no bridge
            #   -> falls to the sequential path        -> modality defaults to "voice"
            #   -> `_text_fork` is False               -> the turn does NOT wait for the read
            #   -> she answers with nothing, and the read lands ~10s later
            #
            # Three independent runs of that pack: verdict_active False at prompt build,
            # reasoner_ms ~10s, spoke ~7-10s. She is not ignoring the puffer jacket in the
            # artifact; she has not been shown it yet. No prompt can fix a turn whose
            # information is not in the prompt, which is what three prompt passes established.
            #
            # AND THIS IS PROD-SHAPED, NOT A HARNESS ARTIFACT. Voice is the product, and the
            # voice branch is the one that does not wait.
            #
            # THE FIX IS ROUTING, NOT WAITING. Ten seconds of dead air bought to clean up a
            # measurement would be a product regression. She already has the right move for
            # this exact case -- `_camera_partial_read_warm`, a template bridge with no LLM
            # call -- and it was simply unreachable without `camera_active`. So the bridge is
            # reached on the state that actually matters: a frame is in hand and no read for
            # THAT frame has come back. `_evidence_is_pending` is that predicate, written in
            # Phase E for this distinction, and it costs two hash comparisons.
            #
            # SAFE TO RETURN EARLY BECAUSE THE READ IS ALREADY RUNNING. `_evidence_is_pending`
            # is true only when a frame is in hand and unanswered; the reasoner that will
            # answer it was started upstream, which is why `reasoner_ms` is populated on these
            # very turns. The bridge hands the user a beat and the next turn delivers the read.
            #
            # THE TEXT DOOR IS UNTOUCHED. It waits by design (board #488) and reports the
            # failure when the fork does not come back; bridging there would replace a real
            # answer with a holding line.
            if self.modality != "text" and self._read_is_in_flight():
                logger.info("[A2] read in flight — bridging rather than answering blind")
                if (
                    not user_provided_occasion
                    and self.fsm is not None
                    and not self.fsm.in_session_state.get("rating_occasion_asked")
                ):
                    # Occasion unknown: ask about the OCCASION, which the photo cannot answer
                    # and which is a legitimate question on any turn. Never about the garment.
                    self.fsm.in_session_state["rating_occasion_asked"] = True
                    return await self._ask_rating_occasion_gate(user_input, params, analysis_mode)
                return await self._camera_partial_read_warm(user_input, occasion, analysis_mode)

            # === SEQUENTIAL FALLBACK (Voice Mode with frame, rare) + THE TEXT DOOR ===
            _prod_score = score_outfit_from_photo(
                image_data=self._compress_frame_for_vision(),
                occasion=occasion,
                season=season,
                weather=weather,
                reference_images=references,
                comparison_mode=should_compare,
                user_profile=user_profile,
            )

            # SYNCHRONOUS TEXT FORK (board #488/#492). Text has no second beat to voice a considered
            # read on and no head-start to hide the wait behind, so the turn WAITS for the real
            # answer. Voice keeps its two-beat flow and is untouched by this branch.
            #
            # The prod scorer stays ON (#492: the divergence comparison is worth more than the 3-6s
            # until it is deleted, before Aug 7) — but it runs CONCURRENTLY with the reasoner rather
            # than ahead of it, so keeping the comparison costs the user nothing. The reasoner is the
            # long pole either way; this just stops the two long-ish calls being serial.
            _text_fork = self.modality == "text"
            if _text_fork:
                _reasoner_occasion = occasion if user_provided_occasion else None
                score_result, _verdict_ready = await asyncio.gather(
                    _prod_score,
                    self._await_text_verdict(_reasoner_occasion, user_input, weather),
                )
                if not _verdict_ready:
                    # NO FALLBACK (#488): the fork is the product. Narrating the prod read here would
                    # build the UX on a scorer that is being deleted, and would hide fork failures
                    # behind a plausible answer — the exact thing that makes a bad brain survive.
                    logger.warning("[REASONER_TEXT] stage=text_sync | no verdict — reporting the failure to the user")
                    # A CANNED TURN, and it never said so. `_note_canned_turn` has recorded
                    # apologies since R1, but the three FORK_READ_FAILED_LINE sites never
                    # called it — so canned READS, the most common kind, were invisible to
                    # the one instrument built to count them, and the rate read near zero.
                    getattr(self, "_note_canned_turn", lambda *_a, **_k: None)("fork:text_sync", None)
                    return {"response": FORK_READ_FAILED_LINE, "data": None}

                # Y1 (fable review, board #497): ASK AFTER THE READ, NOT BEFORE IT.
                #
                # The venue gate above runs BEFORE the fork, which is right on voice — the verdict was
                # pre-warmed a beat earlier, so a conditional read is already in hand when the gate
                # looks. On TEXT the verdict is computed by THIS turn, so at gate time there was
                # nothing to be conditional about: the gate no-op'd and the turn then committed a full
                # read for an occasion the situation layer had just said it could not resolve. That is
                # c1 inverted — she guesses precisely where she was built to ask.
                _venue_gate_after = await self._venue_clarification_gate(
                    user_input, occasion, user_provided_occasion, analysis_mode
                )
                if _venue_gate_after is not None:
                    return _venue_gate_after
            else:
                score_result = await _prod_score

            # Compute reasoning tier
            user_asked_why = any(kw in user_input.lower() for kw in _WHY_KEYWORDS)
            now = datetime.now()
            rating_entries = [
                entry
                for entry in self.state.conversation_history
                if any(i in entry.get("intents", []) for i in ("rate_outfit", "analyze_outfit"))
            ]
            session_rating_count = len(rating_entries)
            recent_ratings = sum(
                1
                for entry in rating_entries
                if isinstance(entry.get("timestamp"), datetime) and (now - entry["timestamp"]).total_seconds() < 300
            )
            tier = select_reasoning_tier(
                score=score_result.get("score", 5),
                recent_rating_count=recent_ratings,
                user_asked_why=user_asked_why,
                session_rating_count=session_rating_count,
            )

            base_response = format_rating_response(score_result, tier=tier, analysis_mode=analysis_mode)
            occasion_known = bool(user_provided_occasion)
            response_text = await self._narrate_rating_coaching(
                base_response=base_response,
                score_result=score_result,
                user_input=user_input,
                analysis_mode=analysis_mode,
                occasion=occasion,
                occasion_known=occasion_known,
            )

            self.state.last_rating = {
                **score_result,
                "frame_data": self.state.current_frame,
                "_scored_occasion": occasion,
            }
            # Also populate vision cache for cross-handler coverage
            import time

            fh = self._frame_hash()
            if fh and hasattr(self, "_vision_cache"):
                self._vision_cache[fh] = (time.monotonic(), score_result)
            self.state.set_flow(ConversationFlow.RATING)
            logger.info(f"Set conversation flow to RATING{' (via analysis)' if analysis_mode else ''}")

            # F6 (fable flag-ON review): don't append the score-keyed proactive hint under a fork line
            # it can contradict (see _narrate_from_stashed_rating). Suppressed only when fork voiced.
            if self.modality != "voice" and not getattr(self, "_last_narration_used_fork", False):
                response_text = self._add_proactive_hint(response_text, "rating", score_result)

            return {"response": response_text, "data": score_result}

        except Exception as e:
            label = "analysis" if analysis_mode else "rating"
            logger.error(f"Outfit {label} failed: {e}", exc_info=True)
            # R1 — see selection_handlers: caught here, returned normally, invisible to the
            # controller. This is the camera path, so it is the arm a "rate me" turn fails on.
            # See selection_handlers: mixin, so the attribute is not guaranteed.
            getattr(self, "_note_canned_turn", lambda *_a, **_k: None)(f"handler:{label}", e)
            return {"response": format_error_response("api_error"), "data": None}

    def _read_is_in_flight(self) -> bool:
        """A frame is in hand and no read for THAT frame has come back yet. Never raises.

        Delegates to `MiraController._evidence_is_pending`, which was written in Phase E for
        exactly this distinction and is the one implementation of it. Falls back to the same two
        hash comparisons when the controller method is unavailable, so a mixin used outside the
        full controller still answers rather than raising.
        """
        try:
            pending = getattr(self, "_evidence_is_pending", None)
            if callable(pending):
                return bool(pending())
            state = getattr(self, "state", None)
            if state is None or not getattr(state, "current_frame", None):
                return False
            verdict_hash = getattr(state, "get_verdict_frame_hash", lambda: None)()
            frame_hash = self._frame_hash() if hasattr(self, "_frame_hash") else None
            return not (verdict_hash and frame_hash and verdict_hash == frame_hash)
        except Exception:  # noqa: BLE001 — a routing predicate must not cost the turn
            logger.debug("A2: read-in-flight check unavailable", exc_info=True)
            return False

    async def _camera_partial_read_warm(self, user_input: str, occasion: str, analysis_mode: bool) -> dict:
        """Case B: occasion is known. Return a warm transition phrase
        immediately (~0ms). NO LLM call — this is a bridge, not a coaching
        read. The deep scoring fires in the background and stashes on
        last_rating for the user's next turn to consume.

        Reviewer validated: this transitional phrase is formulaic enough to
        template. "Got it, brunch. Let me take a closer look." The real
        coaching personality shows up on the next turn when she delivers the
        deep read. Saving the ~1s Gemini call here makes Turn 2 feel instant.
        """
        # R2 — A BRIDGE PROMISES A READ THAT IS STILL COMING. Once the look has already FAILED,
        # that promise is false and a second bridge is how a turn never becomes an answer.
        #
        # FOUND BY THE CANARY, and it is the mechanism behind a wave finding nobody had explained:
        # `nonfashion_pet` and `photo_junk` "stall both turns, never terminal". Turn 1 emits a
        # bridge while the read runs; the read then REFUSES; turn 2 emits another bridge. The
        # state is correct the whole time -- `[CARD-GATE] not_clothing` fires -- and the line that
        # says so is never spoken, so the routing fix alone left the user with two shrugs.
        #
        # THE COMMENT ON THE GATE ABOVE STAYS TRUE AND THIS DOES NOT CONTRADICT IT. It says the
        # bridge "carries no claim to gate", and that holds while a read is PENDING. It stops
        # holding once the read has failed: "Let me take a closer look" then asserts she is
        # looking at something she has already given up on, which is the register R3 is about.
        #
        # `_look_repair` returns "" when `look_state` is unset, so this is silent on turn 1 while
        # the read is genuinely in flight -- which is the case the bridge exists for.
        _look_failed = _look_repair(self.state)
        if _look_failed:
            logger.info(
                "[LOOK_STATE] repair spoken instead of a bridge | state=%s",
                getattr(self.state, "look_state", None),
            )
            return {"response": _look_failed, "data": None}

        import random

        # NEUTRAL SET WHEN THE OCCASION IS NOT HIS. `_resolve_occasion` falls back to "casual",
        # which is NOT a user signal -- rendering it produces "Got it, casual." on a turn where
        # he never said that, which is the bridge telling him something about himself that he
        # did not say. The read-in-flight route reaches this on turns with no occasion at all.
        if not occasion or occasion in ("casual", "nothing specific"):
            templates = [
                "Let me take a closer look.",
                "One sec, looking at this now.",
                "Give me a second with this.",
                "Hang on — looking.",
            ]
        else:
            templates = [
                f"Got it, {occasion}. Let me take a closer look.",
                f"Okay, {occasion}. Give me a sec.",
                f"Alright, {occasion} — let me look at this.",
                f"{occasion.capitalize()}, nice. One sec.",
            ]
        response_text = random.choice(templates)

        self.state.set_flow(ConversationFlow.RATING)
        return {
            "response": response_text,
            "data": {"partial_read": True, "deep_scoring_pending": True},
        }

    async def _venue_clarification_gate(
        self, user_input: str, occasion: str, occasion_known: bool, analysis_mode: bool
    ) -> dict | None:
        """Defer-and-ask for a CONDITIONAL occasion read (c1, board #467c).

        When the reasoner's held verdict carries situation.needs_clarification — the outfit is right
        for one reading of the stated occasion and wrong for another (green_linen for "a night out":
        fine at a beach bar, underdressed at an upscale lounge) — she should NOT commit a verdict.
        She voices a brief positive + the situation's own clarifying_question, and defers: the answer
        routes back via pending_clarification='rating_venue' with a refined occasion, which the
        existing re-warm gate re-runs the reasoner for (so C gives the venue-tailored fix).

        Returns the clarification response dict, or None when defer-and-ask does not apply (fork off /
        no verdict / not conditional / verdict computed for a different occasion / already asked this
        frame / no question to ask). None -> the caller proceeds with the normal read.
        """
        verdict = self.state.get_verdict()
        if not isinstance(verdict, dict):
            return None
        sit = verdict.get("situation_block") or {}
        if not sit.get("needs_clarification"):
            return None
        # Only defer on a verdict computed for THIS occasion (F2-style identity), so a stale
        # conditional verdict from a prior occasion can't trigger the wrong question.
        _cur = occasion if occasion_known else None
        if ((verdict.get("subject") or {}).get("occasion")) != _cur:
            return None
        clarifying_q = (sit.get("clarifying_question") or "").strip()
        if not clarifying_q:
            return None  # nothing to ask -> fall through to the normal conditional read (voices the bridge)
        # Never ask twice for the same frame — a stubbornly-conditional read must not loop the ask.
        fh = self._frame_hash()
        if fh and self.fsm is not None and self.fsm.in_session_state.get("venue_asked_frame") == fh:
            return None

        from controller.eura_persona import get_system_prompt

        try:
            coaching_ctx = await self._build_coaching_context(user_input)
            system_msg = get_system_prompt(
                "rating",
                self.modality,
                user_context_block=self._get_taste_context_block(),
                coaching_context=coaching_ctx,
            )
            hinges = (sit.get("hinges_on") or "the setting").strip()
            # TWO SHAPES OF NOT-KNOWING, and they do not take the same sentence. A STATED but
            # ambiguous occasion depends on something — "a night out" is fine at a beach bar and
            # short at an upscale lounge. An UNSTATED one has no occasion to interpolate at all, and
            # the original phrasing would render "whether it fits '' DEPENDS on where he's going",
            # which is the template showing through. Photo 7 / P1 is the unstated case, and since
            # the reasoner now flags it (see _no_occasion_situation) it is also the common one.
            depends = (
                f"whether it fits '{occasion}' DEPENDS on {hinges}"
                if occasion_known and occasion
                else f"he has NOT said {hinges}, so there is no room to judge it against yet"
            )
            gate_prompt = (
                f'User said: "{user_input[:400]}"\n'
                f"The outfit is genuinely good, but {depends}. "
                "Give a SHORT warm positive about the outfit (under 12 words), then ask this ONE "
                f'clarifying question in your own voice: "{clarifying_q}". Do NOT give a verdict, a '
                "level, or a score yet — the real read comes after they answer. 2 sentences max, "
                "under 30 words total."
            )
            result = await self.persona_llm.analyze_with_text_async(
                prompt=gate_prompt, max_tokens=90, temperature=0.7, system_message=system_msg
            )
            response_text = (result.get("response", "") if isinstance(result, dict) else str(result)).strip().strip('"')
            if not response_text or len(response_text) < 8:
                response_text = f"Love the look — {clarifying_q}"
        except Exception as e:
            logger.warning(f"Venue clarification narration failed, using fallback question: {e}")
            response_text = f"Love the look — {clarifying_q}"

        # Route the answer back to rating with the ORIGINAL (conditional) occasion + resume flags.
        # clarification._handle_clarification_response('rating_venue') refines the occasion with the
        # answer, and _rate_or_analyze_outfit's re-warm gate re-runs the reasoner for it.
        self.state.pending_clarification = "rating_venue"
        self.state.original_request = user_input
        self.state.clarification_context = {
            "occasion": occasion,
            "resume_handler": "rating",
            "resume_analysis_mode": analysis_mode,
        }
        if fh and self.fsm is not None:
            self.fsm.in_session_state["venue_asked_frame"] = fh
        self.state.set_flow(ConversationFlow.RATING)
        return {"response": response_text, "data": {"awaiting": "rating_venue", "type": "clarification"}}

    async def _ask_rating_occasion_gate(self, user_input: str, params: dict, analysis_mode: bool) -> dict:
        """Camera-on rating gate: partial read + occasion question.

        Fires ONE lightweight vision identification to name the pieces (no
        scoring), then builds a coaching-voice partial read plus a single
        occasion question. Defers the full scoring until the user provides
        the occasion on the next turn (routed back via clarification).

        Cost: one gpt-4o vision call (~1s) + one persona_llm call (~1s). Full
        scoring is deferred, so total first-turn latency ends up roughly
        comparable to the old unconditional scoring path.
        """
        # F1 — THE W1 GATE, WHICH THIS ARM RETURNED IN FRONT OF.
        #
        # `_narrate_rating_coaching` checks `_look_repair` before it lets a verdict be voiced.
        # This arm does not go through it: on a camera-active turn control reaches here and
        # returns a PARTIAL READ built by a persona call — which is a claim about the outfit,
        # made on whatever the look yielded. If the reasoner had already failed, the seam W1
        # exists to hold was bypassed on the first beat, and F1 without this is F1 plus a way
        # around it.
        #
        # Case B (`_camera_partial_read_warm`) deliberately does NOT get this: its templates are
        # a bridge — "Got it, brunch. Let me take a closer look." — and carry no claim to gate.
        # Gating a line that asserts nothing would trade a bypass for a false repair.
        _look_gate = _look_repair(self.state)
        if _look_gate:
            logger.info(
                "[LOOK_STATE] repair spoken (occasion gate) | state=%s",
                getattr(self.state, "look_state", None),
            )
            return {"response": _look_gate, "data": None}

        # FAST partial read — text-only persona call (~1s), NO vision ID.
        # The gpt-4o vision call takes 3-5s even at detail="low" which defeats
        # the sub-2s partial-read goal. The deep scoring (running in background)
        # provides item-level detail when the user responds with the occasion.
        from controller.eura_persona import get_system_prompt

        try:
            coaching_ctx = await self._build_coaching_context(user_input)
            system_msg = get_system_prompt(
                "rating",
                self.modality,
                user_context_block=self._get_taste_context_block(),
                coaching_context=coaching_ctx,
            )
            gate_prompt = (
                f'User said: "{user_input[:400]}"\n'
                "Camera is on — you can see the user wearing an outfit. "
                "Give a SHORT warm acknowledgment (under 15 words — 'I see you', "
                "'okay let's see', etc.) then ask ONE question: where they're "
                "headed / what the occasion is. Do NOT name specific items — "
                "the detailed read comes after they answer. No score. "
                "2 sentences max, under 25 words total."
            )
            result = await self.persona_llm.analyze_with_text_async(
                prompt=gate_prompt,
                max_tokens=80,
                temperature=0.7,
                system_message=system_msg,
            )
            response_text = (result.get("response", "") if isinstance(result, dict) else str(result)).strip().strip('"')
            if not response_text or len(response_text) < 8:
                response_text = "Okay, I see you. Where's this for?"
        except Exception as e:
            logger.warning(f"Rating gate coaching narration failed: {e}")
            response_text = "Okay, I see you. Where's this for?"

        # Stash the gate state so the clarification response routes back to
        # rating (not generation) and preserves analysis_mode.
        self.state.pending_clarification = "rating_occasion"
        self.state.original_request = user_input
        self.state.clarification_context = {
            **params,
            "resume_handler": "rating",
            "resume_analysis_mode": analysis_mode,
        }
        self.state.set_flow(ConversationFlow.RATING)
        return {
            "response": response_text,
            "data": {"awaiting": "rating_occasion", "type": "clarification"},
        }

    async def _narrate_rating_coaching(
        self,
        base_response: str,
        score_result: dict,
        user_input: str,
        analysis_mode: bool,
        occasion: str,
        occasion_known: bool = False,
    ) -> str:
        """Rewrite a structured rating result in Eura's coaching voice.

        The scoring pipeline produces rich structured data (score, verdict,
        reasons, fix, improvements) that format_rating_response stitches into
        a 5-paragraph template. Voice users hear that as a mini-essay instead
        of a friend's read. This helper condenses the structured data into
        1-3 sentences in Eura's voice.

        analysis_mode=True  → no numeric score in the spoken response
        analysis_mode=False → leads with the score, then one-sentence reasoning

        Falls back to base_response (the template) on any error.
        """
        from controller.eura_persona import get_system_prompt

        # F6 (fable flag-ON review): reset per call. Set True only if the fork verdict is voiced this
        # turn, so the score-keyed proactive hint (which can contradict the fork line) is suppressed
        # for exactly that case and left intact when prod voiced the read.
        self._last_narration_used_fork = False

        try:
            coaching_ctx = await self._build_coaching_context(user_input)
            system_msg = get_system_prompt(
                "rating",
                self.modality,
                user_context_block=self._get_taste_context_block(),
                coaching_context=coaching_ctx,
            )

            # THE ONLY MESSAGE (board #711). There used to be a prod message built from score_result
            # here, with the reasoned message overwriting it when a verdict was present. The score
            # message is deleted, so there is nothing to fall back TO — a turn without a voiceable
            # verdict returns the honest failure line instead of a score-derived read.
            #
            # THIS IS WHAT THE TEXT DOOR ALREADY DID. See the no-verdict return ~250 lines up:
            # "NO FALLBACK (#488): the fork is the product... would hide fork failures behind a
            # plausible answer". #711 applies that existing decision to the voice door. Voice keeps
            # its own wording, because on voice there is a next beat to recover on.
            from prompts.eura_coaching_system import verdict_present

            # FRAME IDENTITY (board #484 Q1): a verdict computed for a different PHOTO must not be
            # voiced for this one. The occasion guard inside the builder cannot see photo identity —
            # same occasion, different outfit reads as fresh to it.
            _frame_ok = _verdict_matches_frame(coaching_ctx.get("verdict_frame_hash"), self._frame_hash())
            if not _frame_ok:
                logger.info("[REASONER_DIVERGENCE] read skipped | reason=verdict_is_for_another_frame")

            # W1 — THE GATE. A look that produced no valid observation may not produce a claim
            # about the current outfit, and the failure must not fall through to the prod
            # scorer: `score_outfit_from_photo` never raises and returns {"score": 0,
            # "reasoning": "Error during analysis: ..."} on any error, which maps to a
            # confident negative. That is how a failed read became an opinion.
            #
            # SHE STILL SPEAKS. A parse failure stops verdict-derived CLAIMS, not speech —
            # silence is a worse failure than a wrong answer, and on voice there is a next
            # beat to recover on only if she asks for one.
            # ONE IMPLEMENTATION, TWO CALLERS (Phase G, wave 1). This was the only place the
            # three checks ran, and the dispatch seam now runs them too for every intent that does
            # not arrive here. Extracted rather than duplicated: a second copy of a precedence
            # order is a second copy that drifts, and this file has already watched that happen.
            _repair = camera_state_repair(self.state, user_input)
            if _repair:
                logger.info("[LOOK_STATE] repair spoken | state=%s", getattr(self.state, "look_state", None))
                _mark_read_narrated(coaching_ctx.get("verdict"), False, getattr(self, "_pending_bg_tasks", None))
                return _repair

            _fork_msg = None
            if _frame_ok and verdict_present(coaching_ctx):
                _fork_msg = _build_fork_rating_user_msg(
                    coaching_ctx.get("verdict"),
                    user_input,
                    occasion,
                    analysis_mode,
                    occasion_known,
                    # Marcus's consecutive-question cap (board #6). Passed IN rather than read
                    # from `self` inside: this builder is module-level — deliberately, so the
                    # narrator fixtures can call it without constructing a controller — and
                    # reaching for an instance from inside it broke nine of them at once.
                    asked_last_turn=_asked_a_question_last_turn(self.state),
                )

            if not _fork_msg:
                # No verdict, wrong frame, or a verdict the builder refused as malformed. All three
                # mean the same thing to the user: there is no considered read to voice this turn.
                logger.info("[REASONER_DIVERGENCE] no voiceable verdict | frame_ok=%s", _frame_ok)
                _mark_read_narrated(coaching_ctx.get("verdict"), False, getattr(self, "_pending_bg_tasks", None))
                # HE DESCRIBED THE OUTFIT, SO THERE IS SOMETHING TO COACH FROM. `fork_read_failed`
                # T3 answered "it's navy chinos, a white oxford and brown loafers" with "my read
                # didn't come together" -- a template, on a turn carrying everything she needed.
                # Phase F's ea57a3c8 T3 coached a real read off exactly that narration and I cited
                # it as proof the machinery exists; it did not fire once in the closing wave.
                #
                # `_coach_rating_blind` is the path built for coaching from a description, and it
                # is what the repair was ASKING him to produce. Routing here rather than suppressing
                # downstream, because the fallback's return is terminal.
                # AND THE SESSION KNOWS THE OUTFIT EVEN WHEN THIS TURN'S WORDS DO NOT.
                #
                # MEASURED: 16 of the 23 stalls in the run archive are ONE turn of one pack --
                # `doubt_dense_colour` T6, "i don't know about this one" -- and the trace is the
                # same every time:
                #
                #   T1  photo, verdict, read delivered
                #   T2  "hmm not sure about the colour"   -> suggest_improvements, coached fine
                #   T4  "hm, i dunno"                     -> unclear,              coached fine
                #   T6  "i don't know about this one"     -> ANALYZE_OUTFIT,       STALLED
                #
                # Three turns of the same shape. The two that classified as something else coached
                # the outfit perfectly well from session state; the one that re-classified as
                # analyze_outfit five turns after the photo came here, found no verdict for THIS
                # frame, and told him to give her another second on a read she was never going to
                # produce -- because no new photo was coming.
                #
                # `supplied_the_outfit` was the whole condition, so a doubt turn that names no
                # garment fell straight through to the stall. But she HAS an outfit: she read one
                # at T1 and coached it four turns running.
                #
                # NOT BY NARRATING THE OLD VERDICT -- that is what the frame-hash check above
                # exists to prevent, and reading T1's photo as though it were now is the worse
                # defect. `_coach_rating_blind` claims no sight at all; it states the situation and
                # lets the system prompt own the camera decision. Coaching from the conversation
                # about an outfit she has actually seen is honest, and it is what T2 and T4 did.
                if can_coach_without_a_read(self.state, user_input):
                    return (await self._coach_rating_blind(user_input, analysis_mode))["response"]
                return self._rating_narration_fallback(base_response, user_input)

            user_msg = _fork_msg
            self._last_narration_used_fork = True
            # F7 — STAMP WHAT SHE IS ABOUT TO GIVE A READ ON. Written here rather than beside
            # `set_verdict` on purpose: the verdict may be recomputed, superseded, or never
            # spoken, and the question this answers is "has she already given a read on THESE
            # pixels". Only a turn that actually voices a verdict-derived claim gets here.
            try:
                self.state.last_claimed_frame_hash = self._frame_hash()
                # A2 (Phase G, wave 1) — AND WHICH FRAME IN ORDER. Stamped in the same breath as
                # the hash because the two answer different questions about the same moment: the
                # hash says WHICH pixels, the sequence says HOW MANY frames had arrived by then.
                # A comparison claim needs the second, and md5 cannot supply it.
                self.state.last_claimed_frame_seq = getattr(self.state, "camera_frames_seen", None)
            except Exception:  # noqa: BLE001 — a stamp must never cost the turn
                pass
            # SHE IS ABOUT TO SAY IT — record which photo's read, and where in the session (board #3
            # item 1). The follow-up injection on chat turns carries FOLLOW_UP_RULE, which opens
            # "You ALREADY gave him this read"; without this mark that instruction could reach a turn
            # where she had delivered nothing, and tell her to withhold a read she never gave.
            # Stamped BEFORE the model call for the same reason _last_narration_used_fork is: the
            # decision to voice it is what happened here, and a downstream failure is a failed turn,
            # not a turn where the read was never chosen.
            try:
                if self.fsm is not None:
                    self.fsm.in_session_state["read_voiced_frame"] = self._frame_hash()
                    self.fsm.in_session_state["read_voiced_turn"] = len(
                        getattr(self.state, "conversation_history", []) or []
                    )
            except Exception:
                logger.debug("could not mark the read as voiced", exc_info=True)

            # F4 (board #463): MEASURE-ONLY, and it OUTLIVES the routing deletion on purpose. The
            # scorer is still computed upstream until PR #2, so this keeps measuring how often the
            # reasoned read disagrees with the score-implied one — the diagnostic surface that has to
            # stay alive ACROSS this change, so a spoken-quality shift after it can be attributed to
            # routing rather than guessed at. It goes with the scorer, not with the flag.
            _div = _divergence_record(score_result, coaching_ctx.get("verdict"))
            if _div is not None:
                logger.info(
                    "[REASONER_DIVERGENCE] diverged=%s | prod=%s(score=%s) | fork=%s | occasion=%r",
                    _div["diverged"],
                    _div["prod_disposition"],
                    _div["prod_score"],
                    _div["fork_disposition"],
                    _div["occasion"],
                )

            result = await self.persona_llm.analyze_with_text_async(
                prompt=user_msg,
                max_tokens=140,
                temperature=0.7,
                system_message=system_msg,
            )
            narrated = (result.get("response", "") if isinstance(result, dict) else str(result)).strip().strip('"')
            if not narrated or len(narrated) < 10:
                # THE FORK MESSAGE WAS USED AND THE READ STILL WAS NOT SPOKEN (board #617 finding 2).
                # _last_narration_used_fork is set BEFORE the model call, so keying read_narrated on
                # it alone would mark True on exactly the turns where the user heard "give me
                # another second on that one". The fallback is an honest False.
                _mark_read_narrated(coaching_ctx.get("verdict"), False, getattr(self, "_pending_bg_tasks", None))
                return self._rating_narration_fallback(base_response, user_input)
            # SPOKEN. The ONE mark point, and it is here rather than in _narrate_from_fork_verdict
            # (#617 finding 1): the fork branch lives in THIS function, and THREE call sites reach
            # it — _narrate_from_stashed_rating, _narrate_from_fork_verdict and the main
            # rate/analyze path. Marking in the function named for the fork would have recorded
            # False-or-NULL for reads voiced through the other two, and the ratio would have read as
            # more pipeline waste than there is.
            _mark_read_narrated(
                coaching_ctx.get("verdict"), self._last_narration_used_fork, getattr(self, "_pending_bg_tasks", None)
            )
            return narrated
        except Exception as e:
            logger.warning(f"Rating coaching narration failed, using template fallback: {e}")
            return self._rating_narration_fallback(base_response, user_input)

    def _rating_narration_fallback(self, base_response: str, user_input: str = "") -> str:
        """Y3 (fable review, board #497): what she says when the narration call itself fails.

        `base_response` is format_rating_response over the PROD scorer's result, and on a rate_outfit
        turn it leads with "X out of 10". Returning it from a FORK turn broke two settled invariants
        on one shared failure path: the spoken line carried a number (#394 §6 / #404 — the score is
        ~3 points of run-to-run noise, so speaking it is a correctness bug), and on text the turn
        quietly became the prod read despite the no-fallback rule (#488). It also narrates `score: 0`
        once the prod scorer is deleted, because that is what it returns on error rather than raising.

        So: on a fork turn, never the scored template. Text gets the same failure line the rest of
        that path uses; voice gets a scoreless graceful line, because on voice a silent beat is worse
        than an honest one and there IS a next beat to recover on. Prod turns are untouched.
        """
        # BOARD #711: the `not used_fork -> base_response` branch is gone with the flag. base_response
        # is format_rating_response over the PROD scorer and leads with "X out of 10"; returning it
        # was only ever correct on a prod turn, and there are no prod turns now. Every failure —
        # no verdict, wrong frame, malformed verdict, a narration call that failed — lands here and
        # gets an honest line rather than a score-derived read of an outfit nothing actually read.
        #
        # base_response stays on the signature: it is still passed by three call sites and still
        # rendered upstream, and removing it belongs with the scorer in PR #2, not here.
        # NOTE FOR THE NEXT PERSON, BECAUSE I TRIED THE WRONG FIX FIRST. Suppressing here by
        # returning "" does NOT hand the turn back to a coaching path -- this is a TERMINAL return,
        # so the empty string reaches the rewrite chain's empty-turn floor and ships "I didn't
        # catch that, say it again?" That is worse than the line it replaced: he described his
        # outfit and she asked him to repeat himself.
        #
        # The suppression belongs UPSTREAM, where the turn can still be routed to
        # `_coach_rating_blind` -- the path built for exactly this, coaching from a description.
        # See the `supplied_the_outfit` branch at the no-voiceable-verdict return.
        # BOTH ARMS ARE CANNED TURNS. The voice line is gentler than the text one but it
        # is the same event — a read that did not come together — and counting only the
        # text arm would make voice look more reliable than it is.
        getattr(self, "_note_canned_turn", lambda *_a, **_k: None)("fork:narration", None)
        if getattr(self, "modality", "voice") == "text":
            return FORK_READ_FAILED_LINE
        return "Give me another second on that one — my read didn't come together."

    async def _coach_rating_blind(self, user_input: str, analysis_mode: bool) -> dict:
        """The user asked for a read and we have no photo yet.

        ONE path. This used to fork on a garment-noun regex over the user's sentence: name a
        garment and she was told "no camera — coach on what they said"; name none and she asked to
        see. That gate was a keyword scan standing in for judgement, and it was wrong in both
        directions. "Black boots, black shirt, black pants" tripped it, so she coached blind on a
        description that carries none of what decides an all-black fit (finish, texture, tone-match,
        proportion) — and she'd reach for exactly those words and guess at them. Worse, "does THIS
        jacket work with THESE jeans" also tripped it, so she'd say "show me" while the path she was
        on had just told her she had no camera: an ask into a void.

        So the handler no longer tells her what she can see. It states the situation — they want a
        read, there's no photo, here's what they said — and the SYSTEM PROMPT owns the camera
        decision (see eura_coaching_system: WHERE WORDS RUN OUT). One owner, no contradiction. She
        may coach from their words AND ask to look; those were never mutually exclusive.
        """
        from controller.eura_persona import get_system_prompt

        coaching_ctx = await self._build_coaching_context(user_input)
        system_msg = get_system_prompt(
            "rating",
            self.modality,
            user_context_block=self._get_taste_context_block(),
            coaching_context=coaching_ctx,
        )

        # CAPABILITY only — never judgement. `camera_available` is a physical fact: permission is
        # denied, the camera cannot open, offering a look would go nowhere.
        #
        # `camera_declined` deliberately does NOT gate this. A decline is a judgement input, not a
        # capability block, and hard-wiring it here made her refuse to look at a BRAND-NEW outfit
        # because they'd passed on the previous one — she'd say "can't see it yet" and ask them to
        # describe a suit they'd just changed into. The system prompt owns that nuance (don't push
        # on the same fit; a genuinely new one reopens the door), and it can't own it if the handler
        # has already told her she's blind. Same mistake as the garment-noun gate, one field over.
        can_look = bool(getattr(self.state, "camera_available", True))
        length = "1-2 sentences" if analysis_mode else "2 sentences"
        user_msg = (
            f'The user just said: "{user_input[:2000]}"\n\n'
            "They want a read on what they're wearing and you have no photo of it.\n\n"
            + _camera_stance(
                can_look,
                bool(getattr(self.state, "camera_declined", False)),
                getattr(self, "modality", "voice"),
            )
            + "Never echo their description back ('Okay, I heard you say you're in a…'). No fake "
            f"score — you have no visual. Keep it to {length}."
        )
        try:
            result = await self.persona_llm.analyze_with_text_async(
                prompt=user_msg,
                max_tokens=80,
                temperature=0.7,
                system_message=system_msg,
            )
            if isinstance(result, dict):
                response_text = result.get("response", str(result))
            else:
                response_text = str(result)
            response_text = _unwrap_quotes(response_text)
            # Set conversation flow so follow-ups route correctly
            self.state.set_flow(ConversationFlow.RATING)
            return {"response": response_text, "data": None}
        except Exception as e:
            logger.warning(f"Voice Mode rating coaching failed, using fallback: {e}")
            return {
                "response": "Tell me what you're working with — what have you got on right now?",
                "data": None,
            }
