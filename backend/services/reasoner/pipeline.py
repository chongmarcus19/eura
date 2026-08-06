"""Reasoning Multiplexer orchestration — the two endpoints (§10), the join, the artifact.

outfit_photo : A perception (gpt-4o) -> B verdict (Sonnet 4.6, multimodal) -> C fit (Sonnet 4.6).
               Three physical calls per board #350.
taste_fit    : "does this fit my style" -> ADAPTER straight into C (no A/B).

This module owns THE JOIN (§5b): disposition is DERIVED here from the SITUATION signal (occasion-fit,
a separate below-B read, board #435 §5) and the max break severity — never emitted by an LLM, never
from a score (execution_score deleted, board R3). It builds the DietAudit (§2) and maps the phase JSON.
"""

from __future__ import annotations

import asyncio
import logging
import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from . import phases
from .config import (
    AESTHETIC_VOCAB,
    SITUATION_MODEL,
    SITUATION_PROMPT_VERSION,
    derive_disposition,
    phrasing_tier_for,
)
from .diet import build_diet_audit
from .floors import worst_check
from .knowledge import fire_knowledge
from .prompts import render_taste_identity
from .retriever import retrieve_closet_matches
from .schema import (
    Break,
    ClosetMatch,
    DerivedBlock,
    DirectionAlignment,
    FitBlock,
    Fix,
    FixClosetItem,
    FollowUpHint,
    Framing,
    GarmentRef,
    KnowledgeFired,
    MechanicNote,
    Mechanics,
    OccasionFloor,
    PerceptionBlock,
    PerceptionGarment,
    PhaseRun,
    SituationBlock,
    SubjectBlock,
    VerdictArtifact,
    VerdictBlock,
    VerdictInner,
)
from .taste import resolve_taste_identity

# Diet inputs (§2) — the EXACT inputs each phase receives in v1, named at module scope so the
# build-failing test can assert taste_identity (and any taste-bearing signal) never appears in the
# verdict room. If someone widens B's inputs to include taste, that test fails the build.
# WIDENED BY MERGE 1 (board #571), and widened HONESTLY. OBSERVATION now shares a physical call with
# THE ROOM, so the same request carries the occasion, the weather, the setting facts and the recent
# user turns. None of those are taste — the wall #568 cares about is that Thread B never receives
# taste_identity, the lane or the closet, and it does not. But the DietAudit is the artifact's own
# record of what each phase was FED, so it has to say what actually went in the envelope. Claiming
# the narrow old list would be a lie told by the structure built to prevent one.
PERCEPTION_INPUTS_V1 = ["subject", "image", "occasion", "weather", "conversation", "setting_facts"]
# B (verdict) is multimodal post-#350: it also receives the image. The image is NOT taste, so the
# diet still holds — B never receives taste_identity or brand-graph taste edges.
# NO "perception": THE READ runs BESIDE OBSERVATION, not after it, so the perception block does not
# exist yet when THE READ is built. It sees the image instead — which is where the read came from
# anyway (see run_ab). The DietAudit is the artifact's own record of what each phase was fed, so
# this list has to stay honest; listing an input THE READ never receives would be a lie told by the
# exact structure built to prevent one.
VERDICT_INPUTS_V1 = ["subject", "image", "mechanics_knowledge"]
# "utterance" was MISSING, and build_fit_prompt has rendered it into "What he said: ..." since C
# started receiving it. Corrected on the same principle merge 1 widened the perception list under:
# the DietAudit is the artifact's own record of what each phase was FED, so a list that omits a real
# input is a lie told by the exact structure built to prevent one. Found while reading this layer
# for merge 2 (board #568); it is not a merge-2 change and does not depend on one.
FIT_INPUTS_V1 = ["verdict_block", "taste_identity", "closet_matches", "taste_brand_knowledge", "utterance"]

_ROLES = {"top", "bottom", "outerwear", "footwear", "headwear", "accessory", "full_body"}
_MECHANIC_STATUS = {"working", "minor", "broken"}
_MECHANICS = {"proportion", "color", "fit", "layering", "occasion"}
_SEVERITY = {"minor", "major"}
_READ_CONF = {"high", "medium", "low"}
_ALIGNED = {"on_lane", "adjacent", "off_lane"}
_FIX_SOURCE = {"substitute_from_closet", "gap"}
_REGISTER = {"direct", "steer", "agree"}  # Cluster R (#377 §2) — reject / steer / agree


# ---------------------------------------------------------------------------
# small coercion helpers — the LLM output is JSON; we normalize to the enums.
# ---------------------------------------------------------------------------
def _one_of(value: Any, allowed: set[str], default: str) -> str:
    v = str(value).strip().lower() if value is not None else ""
    return v if v in allowed else default


def _str(value: Any, default: str = "") -> str:
    return str(value).strip() if value is not None else default


def _str_list(value: Any) -> list[str]:
    if isinstance(value, list):
        return [str(v).strip() for v in value if str(v).strip()]
    if value:
        return [str(value).strip()]
    return []


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ---------------------------------------------------------------------------
# dict -> dataclass mappers
# ---------------------------------------------------------------------------
def _map_perception(d: dict[str, Any]) -> PerceptionBlock:
    garments = [
        PerceptionGarment(
            role=_one_of(g.get("role"), _ROLES, "full_body"),
            description=_str(g.get("description")),
            colors=_str_list(g.get("colors")),
            fit_descriptors=_str_list(g.get("fit_descriptors")),
            material=_str(g.get("material")) or None,
        )
        for g in (d.get("garments") or [])
        if isinstance(g, dict)
    ]
    fr = d.get("framing") or {}
    framing = Framing(
        read_confidence=_one_of(fr.get("read_confidence"), _READ_CONF, "low"),
        occluded=_str_list(fr.get("occluded")),
        full_body_visible=bool(fr.get("full_body_visible", False)),
    )
    return PerceptionBlock(garments=garments, palette=_str_list(d.get("palette")), framing=framing)


def _map_mechanic(d: Any) -> MechanicNote:
    d = d if isinstance(d, dict) else {}
    return MechanicNote(
        assessment=_str(d.get("assessment")),
        status=_one_of(d.get("status"), _MECHANIC_STATUS, "working"),
        evidence=_str(d.get("evidence")),
    )


def _split_aesthetic(raw: Any, existing_note: str | None) -> tuple[list[str], str | None]:
    """Keep only controlled-vocab values in aesthetic; anything else spills to aesthetic_note so
    the persisted column stays exact-match scorable (§5, REDLINE 1)."""
    vals = _str_list(raw)
    in_vocab = [v for v in vals if v in AESTHETIC_VOCAB]
    off_vocab = [v for v in vals if v not in AESTHETIC_VOCAB]
    note = _str(existing_note) or None
    if off_vocab:
        spill = "off-vocab: " + ", ".join(off_vocab)
        note = f"{note} | {spill}" if note else spill
    return in_vocab, note


def _map_occasion_floor(d: Any) -> OccasionFloor:
    d = d if isinstance(d, dict) else {}
    resolved = d.get("resolved")
    resolved = resolved if resolved in ("pass", "fail") else None
    # §8: occasion KNOWN -> resolved set, conditional null. UNKNOWN -> resolved null, conditional map.
    conditional = d.get("conditional")
    if resolved is not None:
        conditional = None
    elif isinstance(conditional, dict):
        conditional = {str(k): _one_of(v, {"pass", "fail"}, "fail") for k, v in conditional.items()}
    else:
        conditional = None
    return OccasionFloor(
        resolved=resolved,
        for_occasion=_str(d.get("for_occasion")) or None,
        conditional=conditional,
    )


def apply_floor(situation: SituationBlock, floor: Any, checks: list[Any]) -> SituationBlock:
    """Fold the floor check into THE ROOM's read (board #581 §2, #591 §2/§4).

    THE FLOOR CAN ONLY TIGHTEN, NEVER LOOSEN. THE ROOM judges more than formality — weather,
    register, whether a graphic tee reads wrong at a wine bar — and none of that is in the floor.
    So a floor that passes leaves THE ROOM's verdict exactly as it was, and a floor that fails can
    raise the grade's severity but never lower it. Anything else would let a narrow formality check
    overwrite the broader read that has been calibrated since #435.

    THE ORDER OF THE TWO DERIVATIONS MATTERS. Asking is checked FIRST: when the answer genuinely
    depends on an unresolved question, committing to a grade is the wrong move even if the strict
    reading fails. That is the defer-and-ask path, and it is the one #467c exists for.
    """
    from .floors import is_replacement, should_ask, worst_check

    if floor is None or not checks:
        return situation

    if should_ask(floor, checks):
        # An unmet requirement is a CONCRETE thing to ask about, which is what the vague-uncertainty
        # version never had (#591 §2). hinges_on comes from the floor rather than the model, so the
        # question names the actual unknown.
        situation.occasion_fit = "conditional"
        situation.needs_clarification = True
        situation.hinges_on = floor.hinges_on or situation.hinges_on or "how formal the setting is"
        if not situation.clarifying_question:
            situation.clarifying_question = f"what's the {situation.hinges_on} like?"
        return situation

    worst = worst_check(checks)
    if worst is None or worst.passes:
        return situation

    # FAILS THE FLOOR. Which KIND of failure decides whether the veto survives (#579 §4 / #582):
    # a disqualifier must be REMOVED so the outfit does not survive the fix -> off, veto intact;
    # a missing requirement can be ADDED so it does -> borderline, bridgeable.
    severity = "off" if is_replacement(worst) else "borderline"
    order = {"on": 0, "conditional": 1, "borderline": 1, "off": 2}
    if order.get(severity, 0) > order.get(situation.occasion_fit, 0):
        situation.occasion_fit = severity
    if not situation.what_clashes:
        missing = "; ".join(worst.missing) or "; ".join(worst.disqualifiers_present)
        situation.what_clashes = f"a {worst.bucket.replace('_', ' ')} setting expects {missing}"
    return situation


def resolve_situation(situation: SituationBlock, floor: Any, checks: list[Any], weather: str | None) -> SituationBlock:
    """THE WHOLE OCCASION-FIT JOIN, in ONE callable — the floor fold, then the weather cap.

    IT EXISTS BECAUSE THE CALIBRATION HARNESS WAS NOT MEASURING THE JOIN IT CLAIMED TO. room_matrix
    calls run_observation_room directly (deliberately: it skips THE READ, which is 60-65% of the
    wall clock and out of scope), and it then RECONSTRUCTED the join by calling apply_floor itself.
    So the first run of the weather cap showed the cap not firing — not because the cap was wrong,
    but because the instrument grading it ran a different code path than production.

    That is the same lesson as running tests with real keys: THE ENVIRONMENT YOU MEASURE IN IS PART
    OF THE MEASUREMENT. Adding one more call to the harness would have fixed the instance and left
    the class — the next join change would desync it again, silently, and the harness would keep
    reporting confidently. So the join is one function and both callers use it.
    """
    situation = apply_floor(situation, floor, checks)
    # AFTER the floor, never before: a failed floor is a real veto and weather must not soften it.
    #
    # floor_failed IS COMPUTED FROM THE CHECKS, NOT FROM THE RESULT. Reading `occasion_fit == "off"`
    # here would be a tautology — THE ROOM's own weather-driven `off` is indistinguishable from a
    # floor veto once both have landed in the same field, so the cap would see every off as a floor
    # failure and never fire at all. Telling those two apart is the entire job.
    worst = worst_check(checks) if (floor is not None and checks) else None
    return cap_weather_veto(situation, weather, floor_failed=worst is not None and not worst.passes)


def cap_weather_veto(situation: SituationBlock, weather: str | None, floor_failed: bool) -> SituationBlock:
    """WEATHER CAN WARN, IT CANNOT VETO (board #625 finding, ruled #626 item 2).

    THE DEFECT, measured on the matrix at n=3. `off` is the only veto in derive_disposition, so it
    becomes disposition `no` — a flat rejection. Three `off` rows had NO floor, which is the branch
    is_replacement (#581 §4) cannot reach, because that rule reads the STRUCTURED FloorCheck and
    weather has none:

        black_tank + errands @30F   bridge "add a warm jacket and suitable footwear"   -> was off
        kango + gallery @95F        bridge "remove the jacket"                         -> was off
        tuxedo + a casual beach hangout (weather=None) "swap tuxedo for a casual shirt"-> off, RIGHT

    So on a cold errands turn Eura returned a flat no for an outfit a coat fixes. That is exactly
    the harm #575 named — "a bridgeable outfit gets a flat no" — surviving in the one branch the
    #581 §4 fix was structurally unable to see.

    MARCUS'S RULING, and the product logic is the whole justification: weather is almost always ADD
    A COAT. A stylist who says start over when the answer is grab a jacket is a bad stylist. "You
    will be cold" is a WARNING, not a rejection. So the cap is by construction rather than by asking
    the model nicely — a prompt rule would be ignored the way the bridge rule was ignored 8 times
    out of 8.

    THE DISCRIMINATOR IS `weather is stated`, AND ITS EDGE IS NAMED RATHER THAN HIDDEN. CD ruled
    against giving weather its own structured signal (#626), so there is nothing in the artifact
    that says "this off is about temperature". The honest consequence: an outfit that is wrong for
    the OCCASION as well, on a turn where weather happens to be known and no floor fired, is
    softened from off to borderline. tuxedo + beach keeps its veto today only because that turn
    carries no weather. If that edge ever bites, the fix is to separate THE ROOM's occasion verdict
    from its weather verdict — a real change, and a different ruling than this one.

    A FAILED FLOOR IS NEVER CAPPED. The floor is the mechanism that is allowed to reject (#581 §6),
    it is computed without the photo, and weather has no business softening it: a tank top at a
    black tie gala in July is still off.
    """
    # .strip(): a whitespace-only weather string is NOT a stated weather, and treating it as one
    # would soften a veto on a turn where nobody said anything about the temperature.
    if not (weather or "").strip() or floor_failed:
        return situation
    if situation.occasion_fit == "off":
        situation.occasion_fit = "borderline"
    return situation


def _map_breaks(raw: Any) -> list[Break]:
    out: list[Break] = []
    for i, b in enumerate(raw or []):
        if not isinstance(b, dict):
            continue
        out.append(
            Break(
                id=_str(b.get("id")) or f"b{i + 1}",
                mechanic=_one_of(b.get("mechanic"), _MECHANICS, "fit"),
                what=_str(b.get("what")),
                severity=_one_of(b.get("severity"), _SEVERITY, "minor"),
            )
        )
    return out


_OCCASION_FIT = {"on", "borderline", "off", "conditional"}


def _map_situation_block(d: Any) -> SituationBlock:
    """Map the situation phase JSON -> SituationBlock. A bad occasion_fit defaults to 'on' so a
    malformed situation read never wrongly vetoes a good outfit (board #435 §5)."""
    d = d if isinstance(d, dict) else {}
    occasion_fit = _one_of(d.get("occasion_fit"), _OCCASION_FIT, "on")
    # needs_clarification only means something for a conditional read; force-false otherwise so a
    # model that sets the flag without a conditional fit can't trigger a spurious ask (board #467b).
    needs_clarification = bool(d.get("needs_clarification")) and occasion_fit == "conditional"
    return SituationBlock(
        occasion_fit=occasion_fit,
        what_clashes=_str(d.get("what_clashes")),
        bridge=_str(d.get("bridge")),
        needs_clarification=needs_clarification,
        hinges_on=_str(d.get("hinges_on")) if needs_clarification else "",
        clarifying_question=_str(d.get("clarifying_question")) if needs_clarification else "",
        # (e) auditability: what the layer took from conversation, on every persisted row.
        context_used=_str(d.get("context_used")),
    )


def _map_verdict_block(
    d: dict[str, Any],
    knowledge_fired: list[KnowledgeFired],
    knowledge_considered: int,
    min_score_applied: float,
) -> VerdictBlock:
    aesthetic, note = _split_aesthetic(d.get("aesthetic"), d.get("aesthetic_note"))
    mech = d.get("mechanics") or {}
    v = d.get("verdict") or {}
    return VerdictBlock(
        direction_read=_str(d.get("direction_read")),
        aesthetic=aesthetic,
        aesthetic_note=note,
        intent=_str(d.get("intent")),
        whats_carrying_it=_str(d.get("whats_carrying_it")),
        mechanics=Mechanics(
            proportion=_map_mechanic(mech.get("proportion")),
            color=_map_mechanic(mech.get("color")),
            fit=_map_mechanic(mech.get("fit")),
            layering=_map_mechanic(mech.get("layering")),
        ),
        occasion_read=_str(d.get("occasion_read")),
        occasion_floor=_map_occasion_floor(d.get("occasion_floor")),
        verdict=VerdictInner(
            judgment=_str(v.get("judgment")),
        ),
        breaks=_map_breaks(d.get("breaks")),
        mechanical_why=_str(d.get("mechanical_why")),
        counterfactual_delta=None,
        knowledge_fired=knowledge_fired,
        knowledge_considered=knowledge_considered,
        min_score_applied=min_score_applied,
    )


def _map_fit_block(
    d: dict[str, Any],
    match_by_id: dict[str, ClosetMatch],
    has_breaks: bool,
    knowledge_fired: list[KnowledgeFired],
    knowledge_considered: int,
    min_score_applied: float,
) -> FitBlock:
    da = d.get("direction_alignment") or {}
    fixes: list[Fix] = []
    for i, f in enumerate(d.get("fixes") or []):
        if not isinstance(f, dict):
            continue
        source = _one_of(f.get("source"), _FIX_SOURCE, "gap")
        closet_item = None
        ci = f.get("closet_item")
        if source == "substitute_from_closet" and isinstance(ci, dict):
            item_id = _str(ci.get("item_id"))
            match = match_by_id.get(item_id)
            if match is not None:
                # confidence + phrasing_tier are re-attached from the retriever, never trusted
                # from the model, so the phrasing discipline is deterministic.
                closet_item = FixClosetItem(
                    item_id=item_id,
                    confidence=match.confidence,
                    phrasing_tier=phrasing_tier_for(match.confidence),
                )
        if closet_item is None:
            source = "gap"
        fixes.append(
            Fix(
                rank=int(f.get("rank", i + 1)) if str(f.get("rank", "")).lstrip("-").isdigit() else i + 1,
                addresses_break_id=_str(f.get("addresses_break_id")),
                fix=_str(f.get("fix")),
                taste_direction=_str(f.get("taste_direction")),
                source=source,
                closet_item=closet_item,
                consequence=_str(f.get("consequence")) or None,
            )
        )
    fixes.sort(key=lambda x: x.rank)

    follow_up = None
    fu = d.get("follow_up")
    if isinstance(fu, dict) and fu.get("kind") in ("ownership", "occasion"):
        follow_up = FollowUpHint(kind=fu["kind"], prompt_intent=_str(fu.get("prompt_intent")))

    # enhancement fires ONLY when there are no breaks (§6); drop it otherwise.
    enhancement = _str(d.get("enhancement")) or None
    if has_breaks:
        enhancement = None

    return FitBlock(
        direction_alignment=DirectionAlignment(
            aligned=_one_of(da.get("aligned"), _ALIGNED, "adjacent"),
            note=_str(da.get("note")),
        ),
        fixes=fixes if has_breaks else [],  # no fixes without breaks (enhancement fires instead)
        enhancement=enhancement,
        recognition=_str(d.get("recognition")) or None,
        follow_up=follow_up,
        knowledge_fired=knowledge_fired,
        knowledge_considered=knowledge_considered,
        min_score_applied=min_score_applied,
        taste_why=_str(d.get("taste_why")),
        register=_one_of(d.get("register"), _REGISTER, "agree"),
    )


logger = logging.getLogger(__name__)


def _log_stage_latency(ab: ABResult, fit_run: PhaseRun) -> None:
    """One line per pipeline run: where the wall clock actually went.

    phase_runs already carries latency_ms and is persisted inside the artifact JSONB, so the data
    existed — but only in the database, which meant answering "which layer is the tallest pole?"
    took a throwaway script instead of a log search.

    THE FORMULA WAS WRONG AND IS FIXED HERE (board #571). It read `p + max(v, s) + f`, which was
    the PRE-#508 shape: OBSERVATION first, then THE READ beside THE ROOM. Since #508 the threads are
    THE READ beside (OBSERVATION -> ROOM), i.e. `max(v, p + s) + f`, so the old line overstated
    every run by the whole length of OBSERVATION whenever THE READ was the pole — which is almost
    always. The corrected form is right in BOTH regimes: after merge 1, s is 0 and it reads
    max(v, thread_b) + f on its own.

    AND IT IS THE PREWARM, NOT THE TOTAL. It was labelled `total=`, which reads as the whole wall
    clock the user waits through — but COACHING is a separate call on the user's beat and is not in
    this sum at all, so the label named a number the line does not contain. #571 asked for prewarm
    and user-perceived reported SEPARATELY; this half is the prewarm, and it now says so. (Merge 2
    would have moved THE TASTE onto the user's clock and made the distinction load-bearing rather
    than merely honest. Its seam was ruled out at #610 — the label was wrong either way.)
    """
    p, v, s, f = (
        ab.perception_run.latency_ms,
        ab.verdict_run.latency_ms,
        ab.situation_run.latency_ms,
        fit_run.latency_ms,
    )
    thread_b = p + s  # one call since merge 1; s is 0 and p carries the pair
    prewarm = max(v, thread_b) + f
    merged = ab.perception_run.merged_into
    logger.info(
        f"[REASONER_LATENCY] prewarm={prewarm / 1000:.1f}s | read={v}ms taste={f}ms "
        f"(coaching is a second call, on the user's beat, NOT counted here) | "
        f"thread_b={thread_b}ms ({merged or f'observation={p}ms room={s}ms'})"
        f"{', THE POLE' if thread_b > v else ' — inside the shadow'} | "
        f"read_model={ab.verdict_run.model}"
    )


def _apply_floor_override(fit: FitBlock | None, verdict: VerdictBlock | None) -> None:
    """Cluster R (#377 §2): branch 1 belongs to THE READ, not THE TASTE.

    "direct" fires when the occasion FLOOR resolves fail — a formality violation, taste-blind, and
    THE READ owns it "regardless of taste". C emits the register per #377, but C is the taste layer
    and must not be able to soften a floor violation into a steer because the outfit happens to suit
    him. A great outfit below the floor is still below the floor. Enforced here, at the join, so the
    ownership is structural rather than a rule C is asked to remember.
    """
    if fit is None or verdict is None:
        return
    if (verdict.occasion_floor.resolved if verdict.occasion_floor else None) == "fail":
        fit.register = "direct"


# ---------------------------------------------------------------------------
# the join
# ---------------------------------------------------------------------------
def _max_break_severity(breaks: list[Break]) -> str | None:
    # Occasion/formality fit is graded by the SITUATION layer, never by garment breaks (board #435,
    # #467a). B no longer emits mechanic=='occasion' breaks, but exclude any stray one here too so a
    # single code path enforces the invariant — occasion can NEVER double-count into the disposition
    # cap (that double-count was capping green_linen at 'almost' regardless of the situation read).
    garment = [b for b in breaks if b.mechanic != "occasion"]
    if any(b.severity == "major" for b in garment):
        return "major"
    if garment:
        return "minor"
    return None


def derive_disposition_from_verdict(verdict: VerdictBlock, situation: SituationBlock | None = None) -> str:
    """Compute derived.disposition at the join from the SITUATION signal + break severity (board #435 §5).
    occasion_fit "off" forces 'no' (the only veto — a hard non-bridgeable mismatch); "borderline" or any
    MAJOR break caps at 'almost'; else 'yes'. situation=None (no occasion / no situation run) never vetoes.
    No execution_score — disposition cannot contradict its breaks."""
    return derive_disposition(
        occasion_fit=(situation.occasion_fit if situation else None),
        max_break_severity=_max_break_severity(verdict.breaks),
    )


# ---------------------------------------------------------------------------
# knowledge context builders (taste-blind for B; taste-bearing for C)
# ---------------------------------------------------------------------------
def strip_occasion_tokens(utterance: str | None, occasion: str | None) -> str:
    """Remove the structured occasion's own words from `utterance` (ANCHORING STEP 1, board #444 §2).

    The selector takes `occasion` as a structured field and applies it as a hard gate in
    `_score_entry`. It ALSO tokenizes `transcript` into scoring keywords. So an utterance that names
    its own occasion ("how does this look for date night", occasion="date night") feeds those words
    in TWICE — once as the gate, once as free retrieval score. The second one is not a signal, it is
    a duplicate, and it is expensive: with `max_entries=3` the reasoner's B knowledge is a top-3, so
    an entry pulled in by the calendar EVICTS a garment mechanic (board #437 §4). `texture_invites_touch`
    fired on all three probe photos on `date` + `night` alone, with zero fabric evidence anywhere in
    the perception.

    Word-boundary, case-insensitive, token-by-token — so a partial overlap ("date" alone when the
    occasion is "date night") is handled, and non-occasion content is untouched: "do these chinos
    look too slim for date night" keeps `chinos` and `slim`.

    Public (not `_`-prefixed) so `scripts/reasoner_selector_probe.py` measures the SHIPPED helper
    rather than a replica of it.
    """
    text = utterance or ""
    if not text or not occasion:
        return text
    for token in re.findall(r"\w+", occasion):
        text = re.sub(rf"\b{re.escape(token)}\b", " ", text, flags=re.IGNORECASE)
    return " ".join(text.split())


def _b_context(subject: SubjectBlock, perception: PerceptionBlock | None = None) -> dict[str, Any]:
    # Post-split, mechanics knowledge can fire on the ACTUALLY-perceived garments (A ran first).
    seen = " ".join(f"{g.role} {g.description}" for g in perception.garments) if perception else ""
    intake = " ".join(f"{g.role} {g.description}" for g in subject.garments)
    # ANCHORING STEP 1: the occasion is passed structurally below, so its words are subtracted from
    # the KEYWORD transcript. Retrieval-only — `run_verdict` gets `subject` and the perception block
    # directly, so B still READS the full utterance.
    utterance = strip_occasion_tokens(subject.utterance, subject.occasion)
    transcript = " ".join(p for p in (utterance, seen, intake) if p)
    return {"transcript": transcript, "occasion": subject.occasion}  # NO taste_identity — the diet


def _c_context(subject: SubjectBlock, verdict: VerdictBlock | None, taste_identity: Any) -> dict[str, Any]:
    bits = [subject.utterance or ""]
    if verdict is not None:
        bits += [verdict.direction_read, " ".join(verdict.aesthetic)]
    return {
        "transcript": " ".join(b for b in bits if b),
        "occasion": subject.occasion,
        "taste_identity": taste_identity,
    }


# ---------------------------------------------------------------------------
# ENDPOINT: outfit_photo — split so A+B run ONCE per photo and C runs per profile.
#
# #352 Tier-2 invariant + §11 (artifact-as-cache): A perception and B verdict are TASTE-BLIND and
# profile-INDEPENDENT, so they must run exactly once per photo; only C (taste-bearing) reruns per
# profile. Running the whole pipeline per profile would re-invoke B and produce nondeterministic
# breaks/mechanics across profiles — the exact failure Tier 2 is designed to catch — and burn 4x
# the vision/verdict tokens. run_ab() is the shared half; run_c() is the per-profile half.
# ---------------------------------------------------------------------------
@dataclass
class ABResult:
    """The shared, profile-independent A+B result. Reused across every profile for one photo."""

    perception_d: dict[str, Any]
    perception: PerceptionBlock
    verdict_d: dict[str, Any]
    verdict: VerdictBlock
    situation: SituationBlock
    perception_run: PhaseRun
    verdict_run: PhaseRun
    situation_run: PhaseRun
    # The resolved floor, carried so the artifact and the x-ray can show WHAT THE OCCASION DEMANDED
    # alongside what was worn. Defaulted: the taste_fit path and every offline harness build an
    # ABResult without one.
    floor: Any = None


def _garments_from(subject: SubjectBlock, perception: PerceptionBlock) -> list[GarmentRef]:
    """Fresh GarmentRefs per profile (closet_match is per-user, must not bleed across profiles)."""
    src = subject.garments or None
    if src:
        return [GarmentRef(role=g.role, description=g.description, colors=list(g.colors)) for g in src]
    return [GarmentRef(role=g.role, description=g.description, colors=list(g.colors)) for g in perception.garments]


async def run_ab(image_bytes: bytes, subject: SubjectBlock, verdict_model: str | None = None) -> ABResult:
    """THREE physical calls became TWO here (board #568 merge 1, ruled #571): THE READ (Terra,
    multimodal) beside the merged OBSERVATION+ROOM (Sonnet, multimodal). Taste-blind. Once per photo.

    THE READ STARTS ON THE PHOTO IMMEDIATELY, WITH THREAD B BESIDE IT. Critical path is
    max(READ, OBSERVATION+ROOM) + TASTE. Measured 17.7-21.4s against 22.8-31.4s for the old
    OBSERVATION -> READ -> TASTE chain, n=3 each, every parallel run beating every serial one.

    MERGE 1 MERGED THE PAIR THAT WAS SERIAL, NOT THE PAIR THAT WAS PARALLEL. THE ROOM is text-only
    and has never seen a photo, so it chained behind OBSERVATION for its garment list; merging them
    removes a real round trip and hands THE ROOM the photo through its own observation. Merging
    OBSERVATION into THE READ instead — the shape #568 originally proposed — would have deleted a
    round trip that was already free (Thread B hides in THE READ's shadow) while adding observation
    output tokens to the longest pole in the pipeline; THE READ is generation-bound (#511).

    Baseline before the merge, n=9, evals/reasoner/topology_baseline.json: READ median 8.4s,
    Thread B median 5.7s (OBSERVATION 3.9s + ROOM 1.8s), TASTE 3.2s, prewarm wall median 12.3s.
    If a future model ever makes THE READ fast enough, Thread B becomes the pole: _log_stage_latency
    says so out loud rather than leaving it to be rediscovered.

    THE READ PAYS BY LOSING BOTH OF ITS OBSERVATION DEPENDENCIES — the perception handrail, and the
    perception-keyed mechanics retrieval, which falls back to the utterance and intake garments.
    It still SEES THE PHOTO, which is where its read came from anyway: the four-model bake-off that
    chose Terra (read_model_bakeoff.py) passed an EMPTY perception, so the hem Terra caught that
    three other models missed was already found handrail-free. Handrail-on was never the measured
    configuration. The controlled A/B (scripts/read_handrail_bakeoff.py) has both arms finding the
    same break in near-identical words.

    verdict_model (board #545): override THE READ's model for an A/B probe. THE ROOM and OBSERVATION
    are deliberately NOT overridable — a probe that changes two layers at once cannot attribute the
    difference to either.
    """
    b_know = fire_knowledge(_b_context(subject, None), phase="verdict")

    async def _thread_b():
        """OBSERVATION + THE ROOM, ONE call (board #571 merge 1). Was a serial chain: THE ROOM is
        text-only and its only knowledge of the outfit was OBSERVATION's garment list.

        phase_runs KEEPS ITS FOUR-ENTRY SHAPE ([perception, verdict, situation, fit]). Every
        consumer keys on those names — the five inspect tools, checks.py, visual_qa_service, the
        persisted rows — so the merge is invisible to all of them. The merged call's cost is
        recorded ONCE, on `perception` (the phase that owns the thread), and the situation twin
        carries 0ms with merged_into naming where its time went. Splitting one measurement into two
        invented halves would put a number in the cost graph that was never taken.
        """
        # STEP 1 RUNS IN FRONT OF THREAD B, NOT BESIDE IT — and that is a correction to my own
        # amendment at #582. I argued step 1 could sit in the gather because it needs only the
        # occasion string. True, but step 3 (the checklist) lives INSIDE Thread B's prompt, so
        # Thread B cannot start until the floor exists. Putting it in the gather would have meant
        # Thread B ran without the floor it is supposed to check against.
        #
        # THE MERGE-1 WIN SURVIVES ANYWAY, because the floor is CACHED ON THE OCCASION STRING.
        # Warm (every repeat of an occasion, across turns and users): free, Thread B is 4.1s.
        # Cold: ~1-2s of text-only call in front of a 4.1s Thread B, so ~6s against THE READ's
        # 8.9s — still inside the shadow, still not the pole. What would NOT survive is putting a
        # second VISION call back in front of Thread B, which is exactly what merge 1 removed.
        floor, floor_run = await phases.run_floor(subject.occasion, subject.setting_facts)
        perception_d, situation_d, floor_checks, run = await phases.run_observation_room(
            image_bytes, subject, floor=floor
        )
        if situation_d is None:
            # NO occasion stated -> nothing for the outfit to be wrong FOR, so no room half was
            # asked for. occasion_fit is 'on' STRUCTURALLY: "never wrongly veto an unconstrained
            # turn" does not rest on the model obeying a prompt rule.
            zero = PhaseRun("situation", SITUATION_MODEL, SITUATION_PROMPT_VERSION, 0, 0, 0)
            return perception_d, run, None, zero, floor, floor_checks
        merged = PhaseRun("situation", run.model, run.prompt_version, 0, 0, 0, merged_into="observation+room")
        return perception_d, run, situation_d, merged, floor, floor_checks

    (
        (verdict_d, verdict_run),
        (perception_d, perception_run, situation_d, situation_run, floor, floor_checks),
    ) = await asyncio.gather(
        phases.run_verdict(image_bytes, subject, None, b_know.prompt_text, verdict_model),
        _thread_b(),
    )
    situation = (
        _map_situation_block(situation_d)
        if situation_d is not None
        else SituationBlock(occasion_fit="on", what_clashes="", bridge="")
    )
    perception = _map_perception(perception_d)
    verdict = _map_verdict_block(verdict_d, b_know.fired, b_know.considered, b_know.min_score_applied)
    situation = resolve_situation(situation, floor, floor_checks, subject.weather)
    return ABResult(
        perception_d, perception, verdict_d, verdict, situation, perception_run, verdict_run, situation_run, floor
    )


async def rerun_situation_only(cached_ab: ABResult, subject: SubjectBlock) -> ABResult:
    """Partial re-run (c2, board #467c): the frame/outfit is UNCHANGED but the occasion was refined
    (defer-and-ask resolved 'a night out' -> 'a night out — a cocktail bar'). Perception (A) and the
    taste-blind verdict (B) are occasion-INDEPENDENT, so REUSE them — the ~35s A+B — and re-run ONLY
    the situation layer for the new occasion. The caller then run_c()'s for the resolved occasion.

    Returns a fresh ABResult carrying the cached perception + verdict and the NEW situation, so
    derive_disposition_from_verdict recomputes correctly at the join. Only situation is a live call
    (~3s); A+B are not recomputed. Reusing B for a new occasion is sound precisely because B is
    taste-blind AND occasion-blind (occasion left B's garment verdict at #467a)."""
    if subject.occasion:
        situation_d, situation_run = await phases.run_situation(
            cached_ab.perception_d,
            subject.occasion,
            subject.weather,
            subject.situational_context,
            subject.setting_facts,  # #530: the refine path must not drop what he already told her
        )
        situation = _map_situation_block(situation_d)
    else:
        situation = SituationBlock(occasion_fit="on", what_clashes="", bridge="")
        situation_run = PhaseRun("situation", SITUATION_MODEL, SITUATION_PROMPT_VERSION, 0, 0, 0)
    return ABResult(
        cached_ab.perception_d,
        cached_ab.perception,
        cached_ab.verdict_d,
        cached_ab.verdict,
        situation,
        cached_ab.perception_run,
        cached_ab.verdict_run,
        situation_run,
    )


async def run_c(
    ab: ABResult,
    *,
    session_id: str,
    turn_index: int,
    base_subject: SubjectBlock,
    taste_identity: Any = None,
    user_id: str | None = None,
    canonical: bool = True,
    parent_artifact_id: str | None = None,
    fit_model: str | None = None,
    frame_hash: str | None = None,
) -> VerdictArtifact:
    """Phase C (taste-bearing) for one profile, reusing the shared A+B. Assembles the
    artifact. disposition derives from B (profile-independent) so it is identical across profiles."""
    taste_identity = resolve_taste_identity(taste_identity, user_id)

    # Fresh subject per profile — closet_match is per-user.
    subject = SubjectBlock(
        subject_type=base_subject.subject_type,
        provenance=base_subject.provenance,
        garments=_garments_from(base_subject, ab.perception),
        occasion=base_subject.occasion,
        weather=base_subject.weather,  # F8a (fable): keep weather so persisted artifacts show what situation saw
        utterance=base_subject.utterance,
        raw_ref=base_subject.raw_ref,
    )

    matches = retrieve_closet_matches(user_id, subject.garments)
    match_by_id: dict[str, ClosetMatch] = {}
    closet_for_c: list[dict[str, Any]] = []
    for garment, match in zip(subject.garments, matches):
        garment.closet_match = match
        if match and match.item_id:
            match_by_id[match.item_id] = match
            closet_for_c.append(
                {
                    "item_id": match.item_id,
                    "confidence": match.confidence,
                    "phrasing_tier": phrasing_tier_for(match.confidence),
                    "garment_role": garment.role,
                }
            )

    taste_text = render_taste_identity(taste_identity)
    c_know = fire_knowledge(_c_context(subject, ab.verdict, taste_identity), phase="fit")
    fit_d, fit_run = await phases.run_fit(
        ab.verdict_d, taste_text, closet_for_c, c_know.prompt_text, subject.utterance, fit_model
    )
    fit = _map_fit_block(
        fit_d, match_by_id, bool(ab.verdict.breaks), c_know.fired, c_know.considered, c_know.min_score_applied
    )

    derived = DerivedBlock(disposition=derive_disposition_from_verdict(ab.verdict, ab.situation))
    diet_audit = build_diet_audit(
        perception_inputs=PERCEPTION_INPUTS_V1,
        verdict_inputs=VERDICT_INPUTS_V1,
        fit_inputs=FIT_INPUTS_V1,
    )
    _apply_floor_override(fit, ab.verdict)
    _log_stage_latency(ab, fit_run)
    return VerdictArtifact(
        artifact_id=str(uuid.uuid4()),
        session_id=session_id,
        turn_index=turn_index,
        created_ts=_now_iso(),
        endpoint="outfit_photo",
        # WHO and WHICH PHOTO (#584/#586). user_id was already resolved above for the closet
        # retriever and the taste identity — it was reaching the fit_block and then being dropped
        # on the floor, which is precisely what made every persisted row an orphan.
        user_id=user_id,
        frame_hash=frame_hash,
        subject=subject,
        diet_audit=diet_audit,
        derived=derived,
        canonical=canonical,
        parent_artifact_id=parent_artifact_id,
        perception=ab.perception,
        verdict_block=ab.verdict,
        situation_block=ab.situation,
        fit_block=fit,
        phase_runs=[ab.perception_run, ab.verdict_run, ab.situation_run, fit_run],
    )


async def run_outfit_photo(
    *,
    session_id: str,
    turn_index: int,
    image_bytes: bytes,
    subject: SubjectBlock,
    taste_identity: Any = None,
    user_id: str | None = None,
    canonical: bool = True,
    parent_artifact_id: str | None = None,
) -> VerdictArtifact:
    """Single-profile convenience: A+B (once) -> C. For multi-profile, call run_ab once then run_c
    per profile so A+B are not recomputed (#352 Tier 2)."""
    ab = await run_ab(image_bytes, subject)
    return await run_c(
        ab,
        session_id=session_id,
        turn_index=turn_index,
        base_subject=subject,
        taste_identity=taste_identity,
        user_id=user_id,
        canonical=canonical,
        parent_artifact_id=parent_artifact_id,
    )


# ---------------------------------------------------------------------------
# ENDPOINT: taste_fit (adapter straight into C; perception/verdict_block null)
# ---------------------------------------------------------------------------
async def run_taste_fit(
    *,
    session_id: str,
    turn_index: int,
    subject: SubjectBlock,
    taste_identity: Any = None,
    user_id: str | None = None,
    canonical: bool = True,
    parent_artifact_id: str | None = None,
) -> VerdictArtifact:
    """ "does this fit my style" -> straight into C. No A/B, no mechanics. disposition is a pure
    lane read, not a pass/fail gate, so it resolves to 'yes' (in-lane) / 'almost' (adjacent) /
    'no' (off-lane) from direction_alignment alone."""
    taste_identity = resolve_taste_identity(taste_identity, user_id)
    taste_text = render_taste_identity(taste_identity)
    c_know = fire_knowledge(_c_context(subject, None, taste_identity), phase="fit")
    fit_d, fit_run = await phases.run_taste_fit(subject, taste_text, c_know.prompt_text)
    fit = _map_fit_block(
        fit_d,
        {},
        has_breaks=False,
        knowledge_fired=c_know.fired,
        knowledge_considered=c_know.considered,
        min_score_applied=c_know.min_score_applied,
    )

    aligned = fit.direction_alignment.aligned
    disposition = {"on_lane": "yes", "adjacent": "almost", "off_lane": "no"}[aligned]
    diet_audit = build_diet_audit(
        perception_inputs=[],
        verdict_inputs=[],  # no verdict phase on this path — trivially taste-clean
        fit_inputs=["subject", "taste_identity", "taste_brand_knowledge"],
    )
    return VerdictArtifact(
        artifact_id=str(uuid.uuid4()),
        session_id=session_id,
        turn_index=turn_index,
        created_ts=_now_iso(),
        endpoint="taste_fit",
        subject=subject,
        diet_audit=diet_audit,
        derived=DerivedBlock(disposition=disposition),
        canonical=canonical,
        parent_artifact_id=parent_artifact_id,
        perception=None,
        verdict_block=None,
        fit_block=fit,
        phase_runs=[fit_run],
    )
