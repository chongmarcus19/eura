"""Stage-by-stage inspection of the reasoner (board #517).

Turns the pipeline from a black box into a debugger: seed a profile, show an outfit, and see what
EACH LAYER actually produced. When the coaching is wrong, this says WHICH LAYER to tune.

TWO DESIGN RULES, both about not lying to the person reading the output:

1. IT SHOWS WHAT THE REAL PIPELINE PRODUCED. Stages are read off ONE run of the real run_ab/run_c,
   never re-implemented here. A debugger that re-derives the stages can drift from prod and then
   confidently show you something production never did — which is worse than no debugger.

2. ONE RUN SERVES EVERY STAGE. run_ab produces OBSERVATION, THE READ and THE ROOM together (THE
   ROOM runs parallel to THE READ), so inspecting all three costs one ~35s run, not three. The
   cache is keyed on (image, occasion, weather, conversation) — everything that can change what the
   layers see. Change any of them and it re-runs, because a stale answer to a changed question is
   the one thing a debugger must never do.

THE TASTE is keyed additionally on user_id: it is the only layer that knows who he is, so the same
photo genuinely produces different output per person. That is the diet property, visible here.
"""

from __future__ import annotations

import sys
import time
from pathlib import Path
from typing import Any

_BACKEND = Path(__file__).resolve().parent.parent
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

_CACHE_TTL = 1800  # a calibration sitting; long enough to inspect all five stages unhurried
_ab_cache: dict[tuple, tuple[float, Any]] = {}
_art_cache: dict[tuple, tuple[float, Any]] = {}


def _resolve_inspect_user_id(user_id: str) -> str:
    """H6 (audit): refuse a raw production UUID by default so a typo cannot silently
    inspect a real user's taste + coaching pipeline.

    `resolve_user_id` accepts EITHER a slug OR a raw UUID (see its docstring). That is
    the right shape for the seed/write tools that must reach the DB row a slug was
    already stored under. On the READ side, though, the shape that is dangerous is
    exactly ONE of the two — a raw UUID: pasting a real user's id returns another
    person's private state with no signal. A slug — `test_*` or anything else —
    resolves via uuid5 into a derived id that only exists if someone deliberately
    seeded that slug, so it cannot address a real user by accident.
    Refuse UUIDs by default; slugs pass through unchanged. `EURA_MCP_INSPECT_REAL_USER=1`
    is the intentional escape hatch and logs a warning so the access is auditable.
    """
    import logging
    import os
    import uuid as _uuid

    from eura_mcp.profiles import resolve_user_id

    def _looks_like_uuid(value: str) -> bool:
        try:
            _uuid.UUID(value)
        except (ValueError, AttributeError, TypeError):
            return False
        return True

    if isinstance(user_id, str) and _looks_like_uuid(user_id):
        if os.getenv("EURA_MCP_INSPECT_REAL_USER", "").strip() == "1":
            logging.getLogger(__name__).warning(
                "[H6] board_mcp inspect used on a raw UUID %r (EURA_MCP_INSPECT_REAL_USER=1). "
                "This can read a real person's taste + coaching pipeline. Only run this intentionally.",
                user_id,
            )
            return resolve_user_id(user_id)
        raise ValueError(
            f"board_mcp inspect refuses a raw UUID {user_id!r} by default: pasting a production "
            f"user's UUID would read their private state. Address a test user by SLUG "
            f"(e.g. 'test_audit_jordan'), or set EURA_MCP_INSPECT_REAL_USER=1 in the MCP env to "
            f"intentionally inspect a real user (this will log a warning)."
        )

    return resolve_user_id(user_id)


class AmbiguousImageName(RuntimeError):
    """One name, two different files. Resolution stops rather than picking one.

    Drive does not enforce unique filenames inside a folder, and the `Eura celebrity` folder
    held two DIFFERENT photos under one name on 2026-08-26. Since every caller here addresses a
    photo BY NAME — the audit's manifest, `verdict_photo`, a pack's pinned image — silently
    taking the first hit makes the result unattributable: the report says which name ran and
    there is no way to know which picture it was, and a rerun can legitimately disagree with
    itself because `list_images` orders by modifiedTime.

    Raised rather than warned because a warning in a 40-minute detached batch is a line nobody
    reads until after the cells are already scored.
    """


def _one_image(matches: list, name: str, where: str, describe) -> Any:
    """The single match, or a loud failure naming the collision."""
    if len(matches) > 1:
        listed = ", ".join(describe(m) for m in matches[:6])
        raise AmbiguousImageName(
            f"{len(matches)} different files resolve from {name!r} in {where}: {listed}. "
            "Rename or remove the duplicate — resolution is by name, so picking one here "
            "would make every result that cites this photo unattributable."
        )
    return matches[0] if matches else None


def load_image(name: str, folder: str | None = None) -> bytes:
    """Drive first, local fallback. Drive is the shared library (#516) so CD and Marcus inspect the
    SAME photo; local keeps this working with no credentials.

    An AMBIGUOUS name raises (see AmbiguousImageName). Note the collision check sits outside the
    credential try/except on purpose: that block swallows everything so a missing token falls
    through to local disk, and an ambiguity raised inside it would be swallowed by the same line.
    """
    stem = name.lower().rsplit(".", 1)[0]
    hits: list | None = None
    fetch = None
    try:
        from board_mcp.drive_images import fetch_image, list_images

        fetch = fetch_image
        hits = [img for img in list_images(folder) if img["name"].lower().rsplit(".", 1)[0] == stem]
    except Exception:
        hits = None  # fall through to local — a missing credential should not block inspection

    if hits:
        img = _one_image(
            hits,
            name,
            f"Drive folder {folder or 'default'!r}",
            lambda m: f"{m['name']} (id {m['id']})",
        )
        return fetch(img["id"])

    base = _BACKEND / (folder or "data/clothing_images")
    local = [f for f in (base.iterdir() if base.is_dir() else []) if f.stem.lower() == stem]
    hit = _one_image(local, name, str(base), lambda f: f.name)
    if hit is not None:
        return hit.read_bytes()
    raise FileNotFoundError(f"no image named {name!r} in Drive or {base}")


async def _run_ab(
    image: bytes,
    occasion: str | None,
    weather: str | None,
    said: list[str] | None,
    verdict_model: str | None = None,
):
    """OBSERVATION + THE READ + THE ROOM, from ONE real pipeline run. Cached.

    verdict_model is IN THE CACHE KEY (board #545): two models on the same photo are two different
    reads, and serving one from the other's cache would silently compare a model against itself —
    which is exactly the class of mistake that produced the false break discrepancy at #536.
    """
    from services.reasoner import run_ab
    from services.reasoner.schema import RawRef, SubjectBlock

    key = (hash(image), occasion, weather, tuple(said or ()), verdict_model)
    hit = _ab_cache.get(key)
    if hit and time.time() - hit[0] < _CACHE_TTL:
        return hit[1]
    subject = SubjectBlock(
        subject_type="worn_outfit",
        provenance="camera",
        occasion=occasion,
        weather=weather,
        # THE CURRENT TURN (board #700 ruling 1). Inspect used to leave this unset while prod and
        # scripts/coach_one both fill it, so every stage below was reading a subject PRODUCTION NEVER
        # USES — and a report that certifies a pipeline which is not the shipping one is not a
        # cheaper report, it is a report about something else. `said` is one turn per line, so the
        # LAST line is the utterance and the whole list stays as the conversation behind it.
        utterance=(said[-1] if said else None),
        raw_ref=RawRef(),
        situational_context=list(said or ()),
    )
    ab = await run_ab(image, subject, verdict_model)
    _ab_cache[key] = (time.time(), (ab, subject))
    return ab, subject


async def _run_full(
    image: bytes,
    user_id: str,
    occasion: str | None,
    weather: str | None,
    said: list[str] | None,
    verdict_model: str | None = None,
    fit_model: str | None = None,
):
    """...then THE TASTE and THE CALL, for THIS user. Cached per user, since that is the one input
    that legitimately changes the answer for the same photo.

    user_id may be a readable slug OR a UUID (board #698). Resolution happens HERE, above the cache
    key, for two reasons: it fixes inspect_taste and inspect_call in one place rather than two, and
    it means `test_audit_jordan` and its UUID address the SAME cache entry instead of paying for two
    identical ~35s runs and then inviting a comparison between them.
    """
    from services.reasoner import run_c

    user_id = _resolve_inspect_user_id(user_id)
    key = (hash(image), user_id, occasion, weather, tuple(said or ()), verdict_model, fit_model)
    hit = _art_cache.get(key)
    if hit and time.time() - hit[0] < _CACHE_TTL:
        return hit[1]
    ab, subject = await _run_ab(image, occasion, weather, said, verdict_model)
    art = await run_c(
        ab, session_id="inspect", turn_index=0, base_subject=subject, user_id=user_id, fit_model=fit_model
    )
    _art_cache[key] = (time.time(), art)
    return art


_coach_cache: dict[tuple, tuple[float, Any]] = {}


async def _run_coaching(
    image: bytes,
    user_id: str,
    occasion: str | None,
    weather: str | None,
    said: list[str] | None,
    analysis_mode: bool = False,
    verdict_model: str | None = None,
    fit_model: str | None = None,
) -> dict[str, Any]:
    """...and finally the SPOKEN LINE, off the same artifact the other five stages are read from.

    THE LINE IS CACHED, and that is a v1 requirement rather than an optimisation (board #700 ruling
    2). Unlike THE CALL, coaching is a SECOND LLM CALL — not arithmetic over the artifact — so two
    inspections of one cached run can return different words. A regenerated report would show the
    spoken line move while every layer above it stayed put: the same species of lie as showing a
    line built from a different run, one layer lower. Keyed on the _run_full key plus the utterance
    and analysis_mode, so CHANGED INPUTS ARE A NEW KEY AND A FRESH ANSWER — the cache pins only the
    case of an identical question in an identical run being given different words.

    narration_failed IS THE HONESTY BIT, and after board #711 it is the ONLY one. used_fork and the
    flag pre-flight are gone with the flag — there is one coaching path now, so there is nothing to
    have taken the wrong branch. What remains possible is that the narration itself failed and the
    narrator returned its fallback line, which reads like a real (bad) coaching line and would be
    graded as one. That is what this flags, and a true still voids the row.
    """
    uid = _resolve_inspect_user_id(user_id)
    utterance = (said[-1] if said else "") or ""
    key = (hash(image), uid, occasion, weather, tuple(said or ()), verdict_model, fit_model, utterance, analysis_mode)
    hit = _coach_cache.get(key)
    if hit and time.time() - hit[0] < _CACHE_TTL:
        return {**hit[1], "cache": "hit"}

    from controller.mira_controller import MiraController
    from services.reasoner import artifact_to_dict

    art = await _run_full(image, uid, occasion, weather, said, verdict_model, fit_model)

    # The coach_one path (scripts/coach_one.py), unchanged — a bare controller with the artifact
    # handed in through the one seam that exists for it. No FSM position, no session row, no
    # conversation history. rating_handlers.py is CRITICAL and is CALLED here, never edited.
    controller = MiraController(user_id=uid, modality="voice")
    controller.state.set_verdict(artifact_to_dict(art))
    # HOW LONG THE SPOKEN LINE TOOK. The four reasoner phases have always reported their own
    # latency (see _phase_ms / phase_cost, both attached to THE CALL), and this stage — the only
    # one downstream of it, and a second LLM call rather than arithmetic — reported none. So an
    # audit could say how long she took to LOOK and not how long she took to TALK, which is the
    # half `latency_ms` covers on the coaching door and the half a batch of 486 calls would
    # otherwise come back unable to answer.
    _t_coach = time.monotonic()
    spoken = await controller._narrate_rating_coaching(
        base_response="(template)",
        score_result={},
        user_input=utterance,
        analysis_mode=analysis_mode,
        occasion=occasion or "casual",
        occasion_known=bool(occasion),
    )
    coaching_ms = round((time.monotonic() - _t_coach) * 1000)
    spoken = (spoken or "").strip()

    # DID THE NARRATION ACTUALLY HAPPEN? A failed model call returns the narrator's fallback line,
    # which reads like a real (bad) coaching line and would be graded as one. Asked of the controller
    # rather than hardcoded, so it cannot drift from the real fallback.
    narration_failed = spoken == (controller._rating_narration_fallback("(template)") or "").strip()

    out = {
        "stage": "COACHING — what the user actually hears",
        "owns": "the spoken line; the only layer downstream of THE CALL that is persona-aware",
        "spoken": spoken,
        "narration_failed": narration_failed,
        # Carried through a cache HIT unchanged, deliberately: a hit is the same question against
        # the same run being shown the answer already obtained, and that answer really did take
        # this long. `cache` says which it is.
        "coaching_ms": coaching_ms,
        "model": getattr(getattr(controller, "persona_llm", None), "model", None) or "unknown",
        "occasion_known": bool(occasion),
        "analysis_mode": analysis_mode,
        "one_sample": True,
        "cache": "fresh",
    }
    _coach_cache[key] = (time.time(), out)
    return out


def _phase_ms(art, phase: str) -> str:
    """One stage's latency, as a string.

    MERGE-AWARE (board #571). Two phases can share one physical call, and the pair's cost is
    recorded once — on the phase that owns the call — with the passenger at 0ms. Printing that bare
    0 would read as "free" and printing an invented half would be a measurement nobody took, so the
    string says which call it rode in and what the pair actually cost.
    """
    runs = getattr(art, "phase_runs", None) or []
    for r in runs:
        if r.phase != phase:
            continue
        merged = getattr(r, "merged_into", None)
        if not merged:
            return f"{r.latency_ms}ms"
        if r.latency_ms:
            return f"{r.latency_ms}ms (ONE call: {merged})"
        owner = next((x for x in runs if getattr(x, "merged_into", None) == merged and x.latency_ms), None)
        return f"merged into {merged}" + (f" ({owner.latency_ms}ms for the pair)" if owner else "")
    return "?"


def render_observation(ab) -> dict[str, Any]:
    """What she SEES. Taste-blind, judgement-free — if there is an opinion in here, that is a bug."""
    p = ab.perception_d
    return {
        "stage": "OBSERVATION (was: A / perception)",
        "owns": "what is on the body — no opinion",
        "garments": p.get("garments"),
        "palette": p.get("palette"),
        "framing": p.get("framing"),
    }


def render_read(ab) -> dict[str, Any]:
    """What she THINKS about the clothes as clothes — GOOD AND BAD (board #517).

    Deliberately leads with the positive fields. Break count is ONE signal, not the measure of a
    read: a stylist saying "the proportions are carrying this, the palette is cohesive, the fit is a
    touch boxy but it works" has given a rich read with zero breaks.
    """
    v = ab.verdict_d
    return {
        "stage": "THE READ (was: B / verdict)",
        "owns": "the clothes as clothes — what works AND what does not",
        "judgment": (v.get("verdict") or {}).get("judgment"),
        "whats_carrying_it": v.get("whats_carrying_it"),
        "direction_read": v.get("direction_read"),
        "aesthetic": v.get("aesthetic"),
        "intent": v.get("intent"),
        "mechanical_why": v.get("mechanical_why"),  # Cluster R: the CAUSE, not the conclusion
        "mechanics": v.get("mechanics"),
        "breaks": v.get("breaks"),
        "occasion_read_descriptive": v.get("occasion_read"),
        "occasion_floor": v.get("occasion_floor"),
    }


def render_room(ab) -> dict[str, Any]:
    """Does it suit WHERE HE IS GOING. Never judges garment quality — a good outfit can be wrong
    for a room, and that is a context mismatch, not a flaw."""
    s = ab.situation
    return {
        "stage": "THE ROOM (was: situation)",
        "owns": "occasion / setting / weather fit",
        "occasion_fit": s.occasion_fit,
        "what_clashes": s.what_clashes,
        "bridge": s.bridge,
        "needs_clarification": s.needs_clarification,
        "hinges_on": s.hinges_on,
        "clarifying_question": s.clarifying_question,
        "context_used": s.context_used,
    }


def render_taste(art) -> dict[str, Any]:
    """Does it suit HIM. The only layer that knows who he is — run the same photo against two
    user_ids and this is the layer that should differ."""
    f = art.fit_block
    if f is None:
        return {"stage": "THE TASTE", "error": "no fit block produced"}
    return {
        "stage": "THE TASTE (was: C / fit)",
        "owns": "does it suit THIS person — ranked fixes, lane alignment",
        "direction_alignment": {"aligned": f.direction_alignment.aligned},
        "fixes": [
            {
                "rank": x.rank,
                "fix": x.fix,
                "addresses_break_id": x.addresses_break_id,
                "taste_direction": x.taste_direction,
                "source": x.source,
                # T2. Dropped here originally, which made the ladder unmeasurable: the stage emitted
                # a rung, the artifact carried it, and the renderer's explicit key list silently
                # left it behind — so the scoreboard read an empty distribution and attempt 2 looked
                # like it had done nothing. The x-ray's job is to show what the stage decided.
                "rung": x.rung,
            }
            for x in f.fixes
        ],
        # Cluster R. `register` is the one to watch on a calibration sweep: if it never reads
        # "agree", she has been taught to always have an objection (#377 §2).
        "register": f.register,
        "taste_why": f.taste_why,
        "enhancement": f.enhancement,
        "recognition": f.recognition,
        "follow_up": ({"kind": f.follow_up.kind, "prompt_intent": f.follow_up.prompt_intent} if f.follow_up else None),
    }


def phase_cost(art) -> dict[str, Any]:
    """What this pipeline run actually cost, per phase and in total.

    Every phase already returns tokens_in/tokens_out on its PhaseRun and nothing
    has ever read them — the numbers were computed and dropped on the floor, so
    "what does a run cost" could only be answered by counting call sites and
    multiplying, which is how it got answered wrong twice.

    MERGE-AWARE, for the same reason _phase_ms is: two phases can share one
    physical call, and the pair's cost is recorded ONCE on the phase that owns
    it. Summing every row would double-count; skipping the passenger loses
    nothing, because its tokens are already inside the owner's numbers. The
    passenger is still listed, marked with the call it rode in, so a reader can
    see it was not forgotten.

    Tokens are the honest unit here. Dollars would need a price table per model
    that goes stale silently, and the models in this pipeline change.
    """
    runs = getattr(art, "phase_runs", None) or []
    by_phase: dict[str, Any] = {}
    tin = tout = 0
    for r in runs:
        merged = getattr(r, "merged_into", None)
        row = {
            "model": getattr(r, "model", None),
            "tokens_in": getattr(r, "tokens_in", 0) or 0,
            "tokens_out": getattr(r, "tokens_out", 0) or 0,
            "latency_ms": getattr(r, "latency_ms", 0) or 0,
        }
        if merged:
            row["merged_into"] = merged
        else:
            tin += row["tokens_in"]
            tout += row["tokens_out"]
        by_phase[r.phase] = row
    return {
        "by_phase": by_phase,
        "total_tokens_in": tin,
        "total_tokens_out": tout,
        "total_tokens": tin + tout,
        "note": (
            "Merged phases carry their cost on the owning call; passengers are listed "
            "with merged_into and excluded from the totals to avoid double counting."
        ),
    }


def render_call(art) -> dict[str, Any]:
    """yes / almost / no. NOT a model — arithmetic at the join, from THE ROOM's occasion fit and the
    worst break severity in THE READ. Shown with its inputs so a surprising verdict is traceable to
    the layer that caused it rather than argued about."""
    room = art.situation_block
    breaks = (art.verdict_block.breaks if art.verdict_block else []) or []
    worst = "major" if any(b.severity == "major" for b in breaks) else ("minor" if breaks else "none")
    return {
        "stage": "THE CALL (was: derived disposition)",
        "owns": "the final verdict — derived, never emitted by a model",
        "call": art.derived.disposition,
        "derived_from": {
            "occasion_fit (THE ROOM)": room.occasion_fit if room else None,
            "worst_break_severity (THE READ)": worst,
            "break_count": len(breaks),
        },
        "timings": {
            "OBSERVATION": _phase_ms(art, "perception"),
            "THE READ": _phase_ms(art, "verdict"),
            "THE ROOM": _phase_ms(art, "situation"),
            "THE TASTE": _phase_ms(art, "fit"),
        },
        # Attached to THE CALL because it is the last shared stage, so one run's
        # cost is captured exactly once per photo x scenario rather than once per
        # persona. See phase_cost().
        "cost": phase_cost(art),
    }
