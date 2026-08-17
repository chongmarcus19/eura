"""The voice-onboarding door: one endpoint per turn, and the state behind it.

    GET  /onboarding/state      what to play next, and everything learned so far
    POST /onboarding/turn       here's an answer; what's next?
    POST /onboarding/finalize   write it into her memory (idempotent, usually automatic)
    GET  /onboarding/manifest   every clip, for prefetch
    GET  /onboarding/audio/{key} the clip itself (committed to the repo, served from disk)

THE LATENCY SHAPE (board #137 §5 Q2, ruled in #138). The turn round-trip is the
heartbeat of this experience and dead air is the enemy, so exactly one expensive
thing happens while the user waits: transcription. It has to be inline — it's the
only signal that decides whether to re-ask. Extraction is dispatched AFTER the
response is on the wire, and its results ride the NEXT turn's response in the
cumulative `learned` array. The user spends ~20 seconds answering while the
extractor takes ~1, so by the next turn it has always landed. On screen that reads
as Eura processing what you just said rather than as lag.

WHAT THE CLIENT DOESN'T DECIDE: which prompt comes next, whether to re-ask,
whether the run is finished, or what any of the audio is called. It records what
it's told to and sends it back. Every one of those decisions moving to the client
would mean changing the flow requires an app release.

The whole router is behind EURA_VOICE_ONBOARDING_ENABLED, off by default.
"""

from __future__ import annotations

import asyncio
import logging
import os
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, UploadFile, status
from fastapi.responses import FileResponse

from api.auth import get_current_user, rate_limiter
from api.schemas import ApiResponse
from services.onboarding.voice import manifest as manifest_mod
from services.onboarding.voice import sequencing, store
from services.onboarding.voice.extractors import extract_for_turn
from services.onboarding.voice.finalize import finalize_run
from services.onboarding.voice.prompts import PROMPT_SET_VERSION
from services.onboarding.voice.transcribe import classify_typed_answer, transcribe_answer

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/onboarding", tags=["Onboarding"])

# 10 MB. A 60-second m4a at speech bitrates is ~1 MB, so this is ten times the
# largest honest upload — generous enough that no real answer is refused, small
# enough that a bad client can't post a film.
MAX_AUDIO_BYTES = 10 * 1024 * 1024

_ALLOWED_AUDIO_SUFFIXES = (".m4a", ".mp4", ".aac", ".wav", ".webm", ".mp3", ".ogg")

# A typed answer past this length isn't an answer. Matches the prompt guard's own
# cap, so nothing gets truncated silently between here and the extractor.
MAX_TRANSCRIPT_CHARS = 2000

_ACTION_ANSWER = "answer"
_ACTION_SKIP = "skip"


def _enabled() -> bool:
    """Read at call time, not import time, so the flag is flippable in tests and
    so a stale import can't keep a disabled feature alive."""
    return os.getenv("EURA_VOICE_ONBOARDING_ENABLED", "").lower() in ("1", "true", "yes")


def _require_enabled() -> None:
    if not _enabled():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Voice onboarding is not enabled",
            headers={"X-Error-Code": "ONBOARDING_DISABLED"},
        )


def _error(code: str, message: str, http_status: int, extra: dict | None = None) -> HTTPException:
    """Every failure carries an X-Error-Code — the frontend branches on those, not
    on prose. `extra` rides in the detail for the one case where the client needs
    data to recover (a sequence mismatch needs to know the real next prompt)."""
    detail: Any = message if extra is None else {"message": message, **extra}
    return HTTPException(status_code=http_status, detail=detail, headers={"X-Error-Code": code})


# --------------------------------------------------------------------------- #
# Response shape
# --------------------------------------------------------------------------- #


def _learned(turns: list[store.OnboardingTurn]) -> list[dict[str, Any]]:
    """Everything extracted so far, in ask order — CUMULATIVE, not just this turn.

    Cumulative because the array is the animation's source of truth: a client that
    dropped a response, backgrounded the app, or re-entered from `/state` gets the
    whole picture back rather than having to have kept every previous delta. It's
    also why a still-running extraction appears here as `pending` instead of being
    omitted — the app can hold a slot for it.
    """
    out: list[dict[str, Any]] = []
    for turn in turns:
        extracted = turn.extracted or {}
        out.append(
            {
                "prompt_id": turn.prompt_id,
                "sequence_num": turn.sequence_num,
                "status": turn.extraction_status,
                "chips": extracted.get("chips") or [],
                "fields": extracted.get("fields") or {},
            }
        )
    return out


def _next_prompt_payload(step: sequencing.NextStep | None) -> dict[str, Any] | None:
    if step is None:
        return None
    return {
        "prompt_id": step.prompt.prompt_id,
        "version": step.prompt.version,
        "sequence_num": step.sequence_num,
        "is_reask": step.is_reask,
        "text": step.text,
        "audio_key": step.audio_id,
        "audio_url": manifest_mod.audio_url(step.audio_id),
        "max_answer_ms": step.max_answer_ms,
    }


def _state_payload(
    run: store.OnboardingRun,
    turns: list[store.OnboardingTurn],
    resumed: bool = False,
    transcript: str | None = None,
    transcript_status: str | None = None,
    input_mode: str | None = None,
) -> dict[str, Any]:
    step = sequencing.next_step(turns, run.reask_count)
    settled, total = sequencing.progress(turns)
    payload = {
        "run_id": run.run_id,
        "status": run.status,
        "resumed": resumed,
        "prompt_set_version": run.prompt_set_version,
        "audio_manifest_version": run.audio_manifest_version,
        "progress": {"settled": settled, "total": total},
        "next_prompt": _next_prompt_payload(step),
        "done": step is None,
        "learned": _learned(turns),
    }
    if transcript_status is not None:
        payload["transcript"] = transcript
        payload["transcript_status"] = transcript_status
        payload["input_mode"] = input_mode
    return payload


# --------------------------------------------------------------------------- #
# Extraction — dispatched after the response, never awaited by a turn
# --------------------------------------------------------------------------- #


async def _extract_and_store(turn: store.OnboardingTurn) -> None:
    """Run this turn's extractor and attach the result. Never raises.

    Runs as a FastAPI background task, i.e. after the response has been sent. A
    failure here leaves the row `pending` -> `failed` and costs exactly one field;
    the conversation has already moved on.
    """
    try:
        result = await extract_for_turn(
            prompt_id=turn.prompt_id,
            prompt_version=turn.prompt_version,
            user_id=turn.user_id,
            transcript=turn.transcript,
        )
        await asyncio.to_thread(
            store.set_extraction,
            turn.id,
            result.to_json(),
            result.status,
            result.confidence,
        )
    except Exception as e:
        logger.warning(f"[ONB] extraction dispatch failed for turn {turn.id[:8]} (non-fatal): {e}")


async def _finalize_quietly(run_id: str, user_id: str) -> None:
    """Kick finalize without letting its failure reach the client.

    A crash here leaves the run `awaiting_finalize`, which the next `/state` picks
    up and re-kicks — the writers are all idempotent, so at-least-once is the safe
    direction. What must NOT happen is the user seeing an error on the screen that
    says onboarding is finished.
    """
    try:
        await finalize_run(run_id, user_id)
    except Exception as e:
        logger.warning(f"[ONB] finalize failed for run {run_id[:8]} — will retry on next /state: {e}")


# --------------------------------------------------------------------------- #
# Endpoints
# --------------------------------------------------------------------------- #


@router.get("/manifest", response_model=ApiResponse)
async def get_manifest(current_user: dict = Depends(get_current_user)) -> dict[str, Any]:
    """Every clip in the flow, so the client can prefetch the whole conversation
    before it starts. Nothing here is per-user; it's authenticated only because
    every other route is and an unauthenticated hole is how one gets forgotten."""
    _require_enabled()
    return {"success": True, "data": manifest_mod.build_manifest()}


@router.get("/audio/{audio_key}")
async def get_audio(audio_key: str) -> FileResponse:
    """Serve one of Eura's recorded questions.

    The clips are committed to the repo and served from disk, so onboarding works
    the moment main is deployed — no bucket, no upload step, no CDN to stand up
    first. `ONBOARDING_AUDIO_BASE_URL` overrides this when a CDN exists.

    DELIBERATELY UNAUTHENTICATED, unlike every other route here. These are eight
    identical files served to every user, containing nothing about anyone — and an
    <audio src> tag doesn't carry a bearer token, so requiring auth would mean the
    client fetching bytes into memory just to play a sound. Nothing is protected by
    guarding them.

    The key is matched against the known set rather than joined onto a directory.
    It arrives in a URL, and `../../.env` is also a filename.
    """
    _require_enabled()
    path = manifest_mod.audio_path(audio_key)
    if path is None:
        raise _error("AUDIO_NOT_FOUND", "No such clip", status.HTTP_404_NOT_FOUND)
    return FileResponse(
        path,
        media_type="audio/mpeg",
        # Content-addressed filename: the bytes behind this URL can never change,
        # so the client should never ask twice.
        headers={"Cache-Control": "public, max-age=31536000, immutable"},
    )


@router.get("/state", response_model=ApiResponse)
async def get_state(
    background_tasks: BackgroundTasks,
    current_user: dict = Depends(get_current_user),
) -> dict[str, Any]:
    """Start or resume, and say what to play next.

    Idempotent — this is the client's entry point on first open, on returning to
    the screen, and on cold resume, and all three must be the same call. Creating
    the run here rather than in a separate POST is what makes that true.
    """
    _require_enabled()
    user_id = current_user["user_id"]

    run, resumed = await asyncio.to_thread(
        store.start_or_resume_run,
        user_id,
        PROMPT_SET_VERSION,
        manifest_mod.audio_manifest_version(),
    )
    turns = await asyncio.to_thread(store.list_turns, run.run_id)

    # A run stuck at `awaiting_finalize` is one whose writers never ran — the app
    # was killed between the last answer and the background task, or finalize threw.
    # Re-kicking here is the retry: it's why finalize is at-least-once and why every
    # writer downstream is idempotent.
    if run.status == store.RUN_AWAITING_FINALIZE:
        logger.info(f"[ONB:{user_id[:8]}] resuming a run that never finalized — re-kicking")
        background_tasks.add_task(_finalize_quietly, run.run_id, user_id)

    return {"success": True, "data": _state_payload(run, turns, resumed=resumed)}


@router.post("/finalize", response_model=ApiResponse)
async def post_finalize(current_user: dict = Depends(get_current_user)) -> dict[str, Any]:
    """Write the conversation into Eura's memory. Idempotent.

    Normally nobody calls this — the last turn dispatches it and `/state` re-kicks a
    run that never finished. It's exposed because a client that wants to WAIT for
    the writers before opening session 1 should be able to, and because "run it
    again" is the first thing anyone debugging this will want.
    """
    _require_enabled()
    user_id = current_user["user_id"]

    run, _ = await asyncio.to_thread(
        store.start_or_resume_run,
        user_id,
        PROMPT_SET_VERSION,
        manifest_mod.audio_manifest_version(),
    )
    turns = await asyncio.to_thread(store.list_turns, run.run_id)
    if not sequencing.is_complete(turns):
        raise _error(
            "ONBOARDING_INCOMPLETE",
            "Not every prompt has been answered yet",
            status.HTTP_409_CONFLICT,
            {"next_prompt": _next_prompt_payload(sequencing.next_step(turns, run.reask_count))},
        )

    result = await finalize_run(run.run_id, user_id)
    return {"success": True, "data": result}


@router.post("/turn", response_model=ApiResponse)
async def post_turn(
    background_tasks: BackgroundTasks,
    run_id: str = Form(...),
    prompt_id: str = Form(...),
    sequence_num: int = Form(...),
    action: str = Form(_ACTION_ANSWER),
    client_duration_ms: int | None = Form(None),
    audio: UploadFile | None = File(None),
    transcript_text: str | None = Form(None),
    current_user: dict = Depends(get_current_user),
) -> dict[str, Any]:
    """One answer in, the next question out.

    SHE ALWAYS SPEAKS; the user answers however they can. `audio` is the path the
    product is built around, and `transcript_text` is the same turn typed — a
    denied microphone, a train carriage, or a user who cannot speak into a phone
    must not dead-end onboarding. One endpoint and one extra field rather than a
    second code path: everything downstream of transcription is identical, so a
    typed run exercises the sequence guard, the re-ask budget, all seven
    extractors and every writer, and the only thing it skips is Whisper.

    That identity is also what makes the harness honest. A separate "text mode"
    would drift from the real turn loop within a month and we'd be grading
    something that isn't the product — the same reason the coaching sim drives the
    real controller.

    Multipart rather than JSON+base64: base64 costs 33% more upload on the one
    path where latency is the product.
    """
    _require_enabled()
    user_id = current_user["user_id"]

    is_limited, _, _ = rate_limiter.is_rate_limited(f"onboarding_turn:{user_id}", limit=30, window_seconds=60)
    if is_limited:
        raise _error("RATE_LIMITED", "Too many turns", status.HTTP_429_TOO_MANY_REQUESTS)

    try:
        run = await asyncio.to_thread(store.get_run, run_id, user_id)
    except store.RunNotFound as e:
        raise _error("ONBOARDING_RUN_NOT_FOUND", "No such onboarding run", status.HTTP_404_NOT_FOUND) from e

    turns = await asyncio.to_thread(store.list_turns, run.run_id)

    if not run.is_open:
        raise _error("ONBOARDING_RUN_COMPLETE", "This onboarding run is finished", status.HTTP_409_CONFLICT)

    expected = sequencing.expected_sequence_num(turns)

    # REPLAY. Checked BEFORE transcription, not after: a retransmitted turn that
    # got as far as the API would be transcribed a second time and billed for it,
    # and the answer is already stored anyway. Returning current state is what the
    # client would have received the first time.
    if sequence_num < expected and any(t.sequence_num == sequence_num for t in turns):
        logger.info(f"[ONB:{user_id[:8]}] replay of turn {sequence_num} — returning stored state")
        return {"success": True, "data": _state_payload(run, turns)}

    if sequence_num != expected:
        step = sequencing.next_step(turns, run.reask_count)
        raise _error(
            "ONBOARDING_SEQUENCE_MISMATCH",
            f"Expected turn {expected}, got {sequence_num}",
            status.HTTP_409_CONFLICT,
            {"expected_sequence_num": expected, "next_prompt": _next_prompt_payload(step)},
        )

    step = sequencing.next_step(turns, run.reask_count)
    if step is None:
        raise _error("ONBOARDING_RUN_COMPLETE", "Every prompt has been answered", status.HTTP_409_CONFLICT)
    if step.prompt.prompt_id != prompt_id:
        raise _error(
            "ONBOARDING_SEQUENCE_MISMATCH",
            f"Expected an answer to {step.prompt.prompt_id}, got {prompt_id}",
            status.HTTP_409_CONFLICT,
            {"expected_sequence_num": expected, "next_prompt": _next_prompt_payload(step)},
        )

    # --- get the answer (transcription is the one inline cost) --------------
    transcript: str | None = None
    input_mode: str | None = None
    if action == _ACTION_SKIP:
        raw_status = store.TRANSCRIPT_SKIPPED
        duration_ms = None
    elif transcript_text is not None and audio is None:
        # Typed. Two blank cases that look alike and are not:
        #
        #   audio + blank text  — a browser building one FormData per turn will
        #     `append("transcript_text", "")` on the SPOKEN turns too. That is not
        #     a typed answer, it is an unused field, and reading it as one would
        #     400 every voice turn with AMBIGUOUS_ANSWER — a client-integration
        #     failure that reads like a server bug. Handled by the branch order:
        #     with audio present we never get here.
        #
        #   no audio + blank text — the user submitted an empty answer. That IS a
        #     typed turn; it classifies `empty` below and earns a re-ask, exactly
        #     as silence does. Answering it with "no audio uploaded" would be a
        #     confusing lie to a text client.
        if len(transcript_text) > MAX_TRANSCRIPT_CHARS:
            raise _error("ANSWER_TOO_LONG", "Typed answer too long", status.HTTP_413_CONTENT_TOO_LARGE)
        transcript = transcript_text.strip()
        raw_status = classify_typed_answer(transcript)
        transcript = transcript if raw_status == store.TRANSCRIPT_OK else None
        input_mode = store.INPUT_TEXT
        duration_ms = None
    else:
        if audio is None:
            raise _error("AUDIO_UNSUPPORTED", "No audio uploaded", status.HTTP_400_BAD_REQUEST)
        # Audio AND a real typed answer is a client bug. Rejected rather than
        # silently preferring one, because picking for them hides it until someone
        # wonders why half their answers went missing. A BLANK text field alongside
        # audio is not this case — see the branch above.
        if (transcript_text or "").strip():
            raise _error(
                "AMBIGUOUS_ANSWER",
                "Send either audio or transcript_text, not both",
                status.HTTP_400_BAD_REQUEST,
            )
        filename = audio.filename or "answer.m4a"
        if not filename.lower().endswith(_ALLOWED_AUDIO_SUFFIXES):
            raise _error(
                "AUDIO_UNSUPPORTED",
                f"Unsupported audio format: {filename}",
                status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            )
        audio_bytes = await audio.read()
        if len(audio_bytes) > MAX_AUDIO_BYTES:
            raise _error("AUDIO_TOO_LARGE", "Audio file too large", status.HTTP_413_CONTENT_TOO_LARGE)

        result = await transcribe_answer(audio_bytes, filename=filename, duration_ms=client_duration_ms)
        transcript = result.text
        raw_status = result.status
        duration_ms = client_duration_ms
        input_mode = store.INPUT_VOICE

    # A skip is the user's decision and never spends the re-ask budget; a failure
    # spends it only if we're actually going to ask again.
    will_reask = raw_status not in (store.TRANSCRIPT_OK, store.TRANSCRIPT_SKIPPED) and sequencing.should_reask(
        prompt_id, turns, run.reask_count
    )
    stored_status = (
        raw_status
        if action == _ACTION_SKIP
        else sequencing.resolve_transcript_status(raw_status, prompt_id, turns, run.reask_count)
    )

    turn, created = await asyncio.to_thread(
        store.record_turn,
        run.run_id,
        user_id,
        sequence_num,
        prompt_id,
        step.prompt.version,
        transcript,
        stored_status,
        duration_ms,
        input_mode,
    )

    if created and will_reask:
        await asyncio.to_thread(store.bump_reask, run.run_id, user_id)
        run = await asyncio.to_thread(store.get_run, run.run_id, user_id)

    # Dispatched, not awaited. The response goes out first; the result rides the
    # next turn's `learned`.
    if created and stored_status == store.TRANSCRIPT_OK and transcript:
        background_tasks.add_task(_extract_and_store, turn)

    turns = await asyncio.to_thread(store.list_turns, run.run_id)

    if sequencing.is_complete(turns):
        moved = await asyncio.to_thread(store.mark_awaiting_finalize, run.run_id, user_id)
        if moved:
            run = await asyncio.to_thread(store.get_run, run.run_id, user_id)
            logger.info(f"[ONB:{user_id[:8]}] run {run.run_id[:8]} answered in full — finalizing")
            # Dispatched, not awaited, for the same reason extraction is: the last
            # turn's response should land as fast as every other one. The client
            # sees `done` immediately and the writers run behind it.
            background_tasks.add_task(_finalize_quietly, run.run_id, user_id)

    logger.info(
        f"[ONB:{user_id[:8]}] turn {sequence_num} ({prompt_id}) | via={input_mode or 'none'} "
        f"| stored={stored_status} | reasks={run.reask_count} | status={run.status}"
    )
    return {
        "success": True,
        "data": _state_payload(
            run, turns, transcript=transcript, transcript_status=stored_status, input_mode=input_mode
        ),
    }
