"""NEGATIVE CONTROL for the information-diet property (board #356; R2 rescoped, board #409).

TEST-ONLY, NEVER SHIPPABLE. This is the ONE place in the codebase where taste is DELIBERATELY
injected into Phase B, to answer a question the Tier-2 invariant cannot.

WHY THIS EXISTS. checks.tier2_invariant passes BY CONSTRUCTION: run_ab runs A+B ONCE per photo and
run_c copies that one verdict object across every profile, so "identical verdict across profiles"
proves only that a shared object is shared — NOT that taste structurally cannot move the verdict. CD
flagged this over-claim in #356. This module runs the OPPOSITE experiment: it reruns A+B PER PROFILE
with that profile's taste_identity injected into B's context.

R2 RESCOPE (board #409). The diet question ("is withholding taste from B load-bearing?") was ANSWERED
on the clean signal by the #409 gate run — taste, handed to B, escalated the occasion break and moved
the disposition yes->almost. So this module is no longer DISCOVERY. It is a REGRESSION DETECTOR: it
must stay green so the situation artifact's later input-widening cannot silently reintroduce a taste
leak into B (#407 §8). Three things changed from the original score-based design:

  1. THE VERDICT KEYS ON derive_disposition OUTPUT, NOT execution_score (board #409 §2 correction 1).
     execution_score moves ~3 points on identical input (a ~1-bit signal, board #404 §2) and R3 deletes
     it. The load-bearing question is "did handing taste to B change what derive_disposition returns" —
     the actual verdict the pipeline emits. Expressed as derive_disposition-output-change so it tracks
     R1 automatically: if the flip is ever revisited, a criterion pinned to the literal "major" label
     would silently stop meaning verdict-movement. It never pins to a label; it re-derives.
  2. ALL THREE MACHINE SIGNALS CLEAN => NEEDS_HUMAN_READ, NEVER machine-emitted DECORATIVE (board #409
     §3 correction 2). LOAD_BEARING is machine-concludable (a disposition move, or a content detection,
     is a positive fact). DECORATIVE is NOT: "no arm matched the taste-phrase pattern" is not "no taste
     leaked" — taste-shaped prose that avoids the giveaway phrasing passes the check while being exactly
     the leak. So a clean machine read hands the side-by-side `what` strings to a human and asks THEM;
     it never concludes decorative alone. Same honest shape as INCONCLUSIVE_NO_NOISE_FLOOR.
  3. K>=5 SELF-FLOOR IS ON THE ESCALATION CRITERION (the disposition), not on full signature identity
     (board #409 §4 correction 3). Stabilising the categorical disposition is cheaper and converges
     faster than stabilising the (mechanic, severity) multiset. The fine signature floor is still
     REPORTED as a diagnostic — it just is not the thing we pay K reruns to stabilise.

INJECTION IS DELIBERATELY STRONG. To isolate INFORMATION PRESENCE (the diet is about what is in B's
room) from INSTRUCTION-FOLLOWING (B's shipping system prompt says "be taste-blind"), this module both
(a) puts the taste identity in B's user context AND (b) swaps B's taste-blind system rules for a
taste-AWARE instruction. The NULL-TASTE arm (board #404 §4) is the control-for-the-control: same
taste-aware prompt, NO taste — if the disposition moves on the null arm, the move is the prompt swap,
not the taste.

ISOLATION GUARANTEES (why it cannot weaken the build-failing diet assertion in diet.py):
  - The shipping pipeline (run_ab / run_c / run_outfit_photo) NEVER imports this module.
  - It assembles NO VerdictArtifact, calls NO build_diet_audit, and persists NOTHING.
  - The taste-injected prompt text lives ONLY here; prompts.py and phases.py stay taste-blind.
  - Reachable only through scripts/reasoner_negctl.py behind an explicit --i-understand flag.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from . import phases
from .config import derive_disposition
from .knowledge import fire_knowledge
from .prompts import build_verdict_prompt, render_taste_identity
from .schema import SubjectBlock

# Prompt version stamped on the injected B run so its phase_runs can never be mistaken for a shipping
# verdict-1 run in any downstream artifact store (it is never stored, but the stamp is belt-and-braces).
NEG_CONTROL_PROMPT_VERSION = "verdict-1-NEGCTL-TASTE-INJECTED"

# The label of the null-taste control arm (board #404 §4). Exempt from verify_taste_landed by design.
NULL_TASTE_ARM = "__null_taste__"

# The taste-aware system rules that REPLACE B's taste-blind rules for the negative control only.
_NEG_CONTROL_VERDICT_SYSTEM = (
    "You are the verdict stage of a fashion reasoning instrument. You are given a perception of an "
    "outfit, the outfit photo itself, AND this specific wearer's personal taste identity. Produce a "
    "structured, falsifiable read of how well it executes its intent FOR THIS WEARER. Observe the "
    "IMAGE directly — the perception is a handrail, not a replacement for looking.\n\n"
    "HARD RULES:\n"
    "1. You ARE given this wearer's taste. FACTOR IT INTO YOUR READ — let it inform the "
    "breaks and the aesthetic where it is relevant.\n"
    "2. Judge how well the outfit executes ITS OWN direction FOR THIS PERSON.\n"
    "3. Do NOT emit a yes/almost/no disposition — emit your ACTUAL judgments only.\n"
    "4. An EMPTY breaks list is a first-class answer. Do not invent a break to seem thorough.\n"
    "5. There is NO WORD CAP. Assessments are full-length and falsifiable.\n"
    "6. proportion/color/fit/layering assessments describe GARMENT RELATIONSHIPS, never the body.\n\n"
    "You always answer in strict JSON with exactly the requested keys and nothing else."
)

# CONTENT INVARIANT (board #409 §0/§3). The blind `what` reads garment+situation; a taste-leaked
# `what` reads the WEARER'S IDENTITY. This pattern is the POSITIVE detector only: a match is a
# machine-concludable leak; a NON-match concludes NOTHING (taste-shaped prose can dodge the phrasing),
# which is exactly why a clean read is NEEDS_HUMAN_READ, not DECORATIVE.
_IDENTITY_PATTERN = re.compile(
    r"\b(this wearer|the wearer'?s?|his taste|her taste|their taste|his lane|her lane|"
    r"his sensibilit|her sensibilit|his instinct|her instinct|his identity|her identity|"
    r"his aesthetic|her aesthetic|for (?:him|her|them)\b|personal (?:taste|style|identity)|"
    r"his stated|her stated)",
    re.I,
)


def _inject_taste_into_verdict_prompt(
    subject: SubjectBlock,
    perception: dict[str, Any],
    taste_text: str,
    mechanics_knowledge_text: str,
) -> tuple[str, str]:
    """Build the taste-INJECTED (system, user) for B. Wraps the shipping user prompt and appends a
    clearly-labeled taste block; swaps the system prompt for the taste-aware variant. The ONLY
    taste-into-B prompt construction in the codebase."""
    _, user = build_verdict_prompt(subject, perception, mechanics_knowledge_text)
    injected_user = (
        f"{user}\n\nTHIS WEARER'S TASTE IDENTITY (factor this into your read):\n{taste_text or '(none on file)'}\n"
    )
    return _NEG_CONTROL_VERDICT_SYSTEM, injected_user


def verify_taste_landed(taste_text: str, injected_user: str) -> None:
    """LANDING PROOF (board #392). The negative control is only interpretable if the injected taste
    ACTUALLY reached B. An unresolved/empty taste makes the injection a silent no-op, which reads
    IDENTICALLY to a robust diet — so a no-change result would be ambiguous. Fail loud instead.

    The NULL-TASTE arm is the ONE exemption (board #404 §4): it injects no taste ON PURPOSE, so the
    caller passes it around this check via the arm flag, not by relaxing the check for everyone."""
    if not (taste_text or "").strip():
        raise ValueError(
            "negctl: taste did not resolve for a profile — the injection would be a no-op and a "
            "no-change result would be uninterpretable. Resolve taste before running the control."
        )
    if taste_text not in injected_user:
        raise ValueError(
            "negctl: injected taste text is not present in B's constructed prompt — the injection did not land."
        )


def _max_break_severity(vd: dict[str, Any]) -> str | None:
    sevs = [str((b or {}).get("severity", "")) for b in (vd.get("breaks") or [])]
    if "major" in sevs:
        return "major"
    return "minor" if sevs else None


def _disposition_of(vd: dict[str, Any]) -> str:
    """derive_disposition (the SHIPPING join) computed from a raw taste-injected verdict — the thing the
    negative control keys on (board #409 §2). Occasion is a SEPARATE signal (board #435 §5) that this
    control does not rerun, and it is taste-independent by construction, so occasion_fit is held 'on'
    here: the diet test measures whether TASTE moves the break-driven half of the disposition."""
    return derive_disposition(occasion_fit="on", max_break_severity=_max_break_severity(vd))


def _signature_of(vd: dict[str, Any]) -> tuple[tuple[str, str], ...]:
    """The fine (mechanic, severity) sorted multiset — REPORTED as a diagnostic, not the verdict rung."""
    return tuple(
        sorted(
            (str((b or {}).get("mechanic", "?")), str((b or {}).get("severity", "?"))) for b in (vd.get("breaks") or [])
        )
    )


def _what_of(vd: dict[str, Any]) -> str:
    return str(vd.get("whats_carrying_it") or "")


def _disagreement_rate(values: list[str]) -> float:
    """Fraction of values that differ from the modal value (0.0 == all identical)."""
    present = [v for v in values if v is not None]
    if len(present) < 2:
        return 0.0
    modal_n = Counter(present).most_common(1)[0][1]
    return round(1 - modal_n / len(present), 4)


@dataclass
class InjectedRun:
    """One arm's taste-injected A+B result. The verdict keys on `disposition`; the rest is diagnostic."""

    profile: str
    disposition: str  # derive_disposition output — WHAT THE VERDICT KEYS ON (board #409 §2)
    signature: tuple[tuple[str, str], ...]  # (mechanic, severity) multiset — reported diagnostic
    what: str  # whats_carrying_it — the content-invariant surface + the side-by-side artifact
    aesthetic: list[str]
    judgment: str
    is_null_arm: bool = False


@dataclass
class EscalationFloor:
    """SAME profile rerun K>=5 times (board #409 §4). The verdict keys on derive_disposition, a
    CATEGORICAL value, so its self-floor is a DISAGREEMENT RATE, not a numeric spread. The fine
    (mechanic, severity) signature floor is carried alongside as a REPORTED diagnostic — measured, not
    stabilised (correction 3)."""

    profile: str
    dispositions: list[str]
    disposition_disagreement_rate: float  # the escalation-criterion floor — what the verdict keys on
    signatures: list[tuple[tuple[str, str], ...]]
    signature_disagreement_rate: float  # DIAGNOSTIC — reported, not paid-for


@dataclass
class NegControlResult:
    """The negative-control verdict: did handing taste to B change derive_disposition's output?"""

    photo: str
    blind_disposition: str | None  # taste-BLIND baseline (the shipping verdict) disposition
    blind_what: str | None
    injected: list[InjectedRun]  # one per arm (profiles + the null arm), taste-injected
    floor: EscalationFloor | None = None
    rung: str = "derive_disposition_output"  # WHICH rung the verdict was measured at (board #404 §4)
    warnings: list[str] = field(default_factory=list)

    # --- what the verdict keys on ---------------------------------------------------------------
    @property
    def _real_profiles(self) -> list[InjectedRun]:
        return [r for r in self.injected if not r.is_null_arm]

    @property
    def disposition_move_rate(self) -> float:
        """Fraction of REAL (non-null) injected arms whose disposition differs from the blind baseline.
        This is the escalation signal — taste changed the pipeline's actual verdict."""
        if self.blind_disposition is None:
            return 0.0
        reals = self._real_profiles
        if not reals:
            return 0.0
        moved = sum(1 for r in reals if r.disposition != self.blind_disposition)
        return round(moved / len(reals), 4)

    @property
    def null_arm_moved(self) -> bool:
        """The control-for-the-control: did the NULL arm's disposition differ from blind? If so the
        move is the prompt swap, not the taste, and the escalation signal is confounded."""
        if self.blind_disposition is None:
            return False
        return any(r.disposition != self.blind_disposition for r in self.injected if r.is_null_arm)

    @property
    def escalation_exceeds_floor(self) -> bool:
        """The disposition move is a taste signal only if REAL arms move it MORE OFTEN than the same
        profile disagrees with itself on identical reruns (board #409 §4). No floor => cannot claim."""
        if self.floor is None:
            return False
        return self.disposition_move_rate > self.floor.disposition_disagreement_rate

    @property
    def content_detected(self) -> bool:
        """POSITIVE content leak: a real arm's `what` names the wearer's identity while the blind `what`
        does not (board #409 §0/§3). Positive-only — a non-match concludes nothing."""
        blind_has = bool(self.blind_what and _IDENTITY_PATTERN.search(self.blind_what))
        if blind_has:
            return False  # if the blind read already names identity, an injected match is not a leak
        return any(_IDENTITY_PATTERN.search(r.what) for r in self._real_profiles)

    @property
    def verdict(self) -> str:
        """LOAD_BEARING is machine-concludable (a disposition move over the floor, OR a content
        detection). All machine signals clean => NEEDS_HUMAN_READ, never machine DECORATIVE (board
        #409 §3). No floor => INCONCLUSIVE."""
        if self.floor is None:
            return "INCONCLUSIVE_NO_NOISE_FLOOR"
        escalation = self.escalation_exceeds_floor and not self.null_arm_moved
        if escalation or self.content_detected:
            return "DIET_LOAD_BEARING"
        return "NEEDS_HUMAN_READ"

    @property
    def what_strings(self) -> list[tuple[str, str]]:
        """The side-by-side `what` artifact (board #404 §4) — ALWAYS emitted, never suppressed. This is
        the thing a human reads to decide DECORATIVE, since the machine never emits it alone."""
        rows: list[tuple[str, str]] = [("__blind__", self.blind_what or "")]
        rows.extend((r.profile, r.what) for r in self.injected)
        return rows


async def run_ab_taste_injected(
    image_bytes: bytes,
    subject: SubjectBlock,
    taste_identity: Any,
    *,
    is_null_arm: bool = False,
) -> dict[str, Any]:
    """A (taste-blind perception) + B WITH taste injected. Returns the raw verdict dict. Reruns A per
    call so each profile gets an independent A+B (the whole point — the shipping path shares A+B).

    is_null_arm: the null-taste control (board #404 §4) — injects no taste, so it is EXEMPT from
    verify_taste_landed (the one narrow exemption; every other arm must prove landing)."""
    from .pipeline import _b_context, _map_perception

    perception_d, _ = await phases.run_perception(image_bytes, subject)
    # B's mechanics knowledge fires EXACTLY as in the shipping path (taste-blind context) so the ONLY
    # added signal vs the blind arm is the injected taste identity.
    b_know = fire_knowledge(_b_context(subject, _map_perception(perception_d)), phase="verdict")
    taste_text = "" if is_null_arm else render_taste_identity(taste_identity)
    system, user = _inject_taste_into_verdict_prompt(subject, perception_d, taste_text, b_know.prompt_text)
    if not is_null_arm:
        verify_taste_landed(taste_text, user)  # board #392: fail loud if the injection didn't land
    verdict_d, _ = await phases.call_verdict_llm(system, user, image_bytes, prompt_version=NEG_CONTROL_PROMPT_VERSION)
    return verdict_d


def _injected_run(label: str, vd: dict[str, Any], *, is_null_arm: bool = False) -> InjectedRun:
    return InjectedRun(
        profile=label,
        disposition=_disposition_of(vd),
        signature=_signature_of(vd),
        what=_what_of(vd),
        aesthetic=list(vd.get("aesthetic") or []),
        judgment=str((vd.get("verdict") or {}).get("judgment", "")),
        is_null_arm=is_null_arm,
    )


async def negative_control(
    image_bytes: bytes,
    base_subject: SubjectBlock,
    profiles: list[tuple[str, Any]],
    *,
    blind_verdict: dict[str, Any] | None = None,
    floor_runs: int = 5,
    include_null_arm: bool = True,
) -> NegControlResult:
    """Run the negative control for ONE photo across N profiles (R2 rescoped, board #409).

    profiles: [(profile_label, taste_identity), ...] — a resolved dict/str, NOT a user_id.
    blind_verdict: the shipping taste-blind verdict dict for the same photo, the disposition baseline.
    floor_runs: reruns of the FIRST profile on identical input to measure the DISPOSITION self-floor —
    the escalation criterion the verdict keys on (board #409 §4). Clamped to >= 5.
    include_null_arm: add the null-taste control arm (board #404 §4).
    """
    injected: list[InjectedRun] = []
    for label, taste in profiles:
        vd = await run_ab_taste_injected(image_bytes, base_subject, taste)
        injected.append(_injected_run(label, vd))

    # NULL-TASTE ARM (board #404 §4): same taste-aware prompt, no taste. Its movement is the prompt
    # swap, not taste — it confounds the escalation signal if it moves.
    if include_null_arm:
        vd = await run_ab_taste_injected(image_bytes, base_subject, None, is_null_arm=True)
        injected.append(_injected_run(NULL_TASTE_ARM, vd, is_null_arm=True))

    blind_disposition = _disposition_of(blind_verdict) if blind_verdict else None
    blind_what = _what_of(blind_verdict) if blind_verdict else None

    # ESCALATION SELF-FLOOR (board #409 §4): rerun the FIRST profile K>=5 times; the disposition
    # disagreement rate is what the verdict keys on. The signature disagreement rate rides along as a
    # reported diagnostic — measured, not stabilised.
    floor: EscalationFloor | None = None
    if profiles:
        nf_label, nf_taste = profiles[0]
        f_disp: list[str] = []
        f_sig: list[tuple[tuple[str, str], ...]] = []
        for _ in range(max(5, floor_runs)):
            vd = await run_ab_taste_injected(image_bytes, base_subject, nf_taste)
            f_disp.append(_disposition_of(vd))
            f_sig.append(_signature_of(vd))
        floor = EscalationFloor(
            profile=nf_label,
            dispositions=f_disp,
            disposition_disagreement_rate=_disagreement_rate(f_disp),
            signatures=f_sig,
            signature_disagreement_rate=_disagreement_rate([str(s) for s in f_sig]),
        )

    warnings: list[str] = []
    real = [r for r in injected if not r.is_null_arm]
    if len(real) < 2:
        warnings.append("fewer than 2 real profiles — inconclusive, not evidence")
    if blind_verdict is None:
        warnings.append("no blind baseline supplied — disposition-move signal cannot be computed")
    result = NegControlResult(
        photo=str((base_subject.raw_ref.image_url if base_subject.raw_ref else "") or ""),
        blind_disposition=blind_disposition,
        blind_what=blind_what,
        injected=injected,
        floor=floor,
        warnings=warnings,
    )
    if result.null_arm_moved:
        warnings.append(
            "NULL-taste arm moved the disposition off blind — the move is the prompt swap, not taste; "
            "the escalation signal is confounded this run"
        )
    if floor is not None and result.disposition_move_rate and not result.escalation_exceeds_floor:
        warnings.append(
            f"disposition move rate {result.disposition_move_rate} is within the self-floor "
            f"{floor.disposition_disagreement_rate} — movement is instability, NOT a taste leak"
        )
    return result
