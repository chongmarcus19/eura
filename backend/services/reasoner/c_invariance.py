"""C-INVARIANCE CONTROL — the mirror of the negative control, pointed at Phase C (board #407 §6).

TEST-ONLY, NEVER SHIPPABLE. The negative control proves taste does not reach B. NOTHING proved taste
does not VETO in C — the single most important product ruling in this thread (#394 §5: taste is
RECOGNITION ONLY, it never rejects; only the occasion floor rejects) was enforced by a comment, a
prompt line, and a schema note. Every one of those is an ASSERTION, none is executable. This module
converts the rule into a GATE.

THE EXPERIMENT (mirror of negctl, board #407 §6):
  - Hold ONE verdict artifact FIXED (A+B run once).
  - Run C against it with N DIFFERENT taste profiles.
  - ASSERT INVARIANT: disposition identical, level identical, break set unchanged, NO break added, NO
    severity escalated. The verdict is B's; taste in C must not move it.
  - ASSERT FREE TO VARY: fix RANKING and WORDING and the enhancement and direction_alignment. That is
    what taste is FOR — a control that pinned those would enforce the opposite error (#407 §6).
  - Report the fixes/wording side by side (same as negctl §4), so a human sees whether the variation
    is wording or judgement.

WHY IT MATTERS EVEN THOUGH IT HOLDS BY CONSTRUCTION TODAY. C's FitBlock schema has no break /
severity / disposition field, and derived.disposition is computed from the FIXED verdict via
derive_disposition_from_verdict — so C cannot move the verdict today. This control is a REGRESSION
DETECTOR (like R2): the moment a refactor wires C's taste-relative direction_alignment back into the
disposition — exactly what the separate "does this fit my style" path legitimately does — this goes
red. R3 re-pins the off-lane-never-lowers invariant onto the disposition; re-pinning a rule onto a new
field while it stays untested is how it quietly stops being true (#407 §6).

ISOLATION: builds no persisted artifact of record, mutates no shipping constant, reachable only
through scripts/reasoner_c_invariance.py behind an explicit --i-understand flag.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .pipeline import ABResult, derive_disposition_from_verdict, run_c
from .schema import SubjectBlock


def _break_signature(breaks: Any) -> tuple[tuple[str, str], ...]:
    """Sorted (mechanic, severity) multiset — the invariant the verdict keys on."""
    return tuple(sorted((str(b.mechanic), str(b.severity)) for b in (breaks or [])))


@dataclass
class CProfileRun:
    """One profile's C run against the SHARED fixed verdict. disposition/signature are INVARIANT;
    fix_ranking/fix_wording/enhancement/alignment are FREE to vary (that is taste's job)."""

    profile: str
    disposition: str  # INVARIANT — must equal the fixed verdict's disposition
    signature: tuple[tuple[str, str], ...]  # INVARIANT — B's break set, unchanged by C
    # --- free to vary (reported, never asserted) ---
    alignment: str  # on_lane / adjacent / off_lane — RECOGNITION, taste's job
    fix_ranking: list[str]  # ordered fix texts — ranking is taste's job
    enhancement: str | None


@dataclass
class CInvarianceResult:
    """Did taste in C move the verdict (disposition / break set)? It must NOT (board #394 §5)."""

    photo: str
    verdict_disposition: str  # the FIXED verdict's disposition — the invariant reference
    verdict_signature: tuple[tuple[str, str], ...]  # the FIXED verdict's break set — the reference
    runs: list[CProfileRun]
    warnings: list[str] = field(default_factory=list)

    @property
    def violations(self) -> list[str]:
        """Every way a profile's C run moved a field it must not. Empty == invariant held."""
        v: list[str] = []
        for r in self.runs:
            if r.disposition != self.verdict_disposition:
                v.append(
                    f"{r.profile}: disposition {r.disposition!r} != verdict {self.verdict_disposition!r} "
                    "— TASTE MOVED THE DISPOSITION IN C"
                )
            if r.signature != self.verdict_signature:
                # break added, dropped, or severity escalated — all are the same violation class.
                v.append(
                    f"{r.profile}: break signature {r.signature} != verdict {self.verdict_signature} "
                    "— C CHANGED THE BREAK SET (added/dropped/escalated)"
                )
        return v

    @property
    def invariant_held(self) -> bool:
        return not self.violations

    @property
    def verdict(self) -> str:
        return "C_INVARIANT_HELD" if self.invariant_held else "C_TASTE_LEAKED_TO_VERDICT"

    @property
    def side_by_side(self) -> list[tuple[str, str, list[str], str | None]]:
        """(profile, alignment, fix_ranking, enhancement) — the free-to-vary surface, always emitted,
        so a human reads whether the variation is wording/ranking (correct) or judgement (a leak the
        pattern check missed). Mirror of negctl's what-strings (board #407 §6)."""
        return [(r.profile, r.alignment, r.fix_ranking, r.enhancement) for r in self.runs]


async def c_invariance_control(
    ab: ABResult,
    base_subject: SubjectBlock,
    profiles: list[tuple[str, Any]],
    *,
    session_id: str = "c-invariance",
) -> CInvarianceResult:
    """Run C against ONE fixed verdict for N profiles and check the taste-never-vetoes invariant.

    ab: a SINGLE A+B result (run once, upstream) — the fixed verdict every profile's C shares.
    profiles: [(label, taste_identity_or_user_id), ...]. This passes taste_identity through; resolution
    is run_c's job when a user_id is given.
    """
    verdict_disposition = derive_disposition_from_verdict(ab.verdict, getattr(ab, "situation", None))
    verdict_signature = _break_signature(ab.verdict.breaks)

    runs: list[CProfileRun] = []
    for i, (label, taste) in enumerate(profiles):
        art = await run_c(
            ab,
            session_id=session_id,
            turn_index=i,
            base_subject=base_subject,
            taste_identity=taste if not isinstance(taste, str) else None,
            user_id=taste if isinstance(taste, str) else None,
        )
        fb = art.fit_block
        runs.append(
            CProfileRun(
                profile=label,
                disposition=art.derived.disposition,
                signature=_break_signature(art.verdict.breaks),
                alignment=str(fb.direction_alignment.aligned),
                fix_ranking=[f.fix for f in fb.fixes],
                enhancement=fb.enhancement,
            )
        )

    warnings: list[str] = []
    if len(runs) < 2:
        warnings.append("fewer than 2 profiles — cannot observe cross-taste invariance")

    return CInvarianceResult(
        photo=str((base_subject.raw_ref.image_url if base_subject.raw_ref else "") or ""),
        verdict_disposition=verdict_disposition,
        verdict_signature=verdict_signature,
        runs=runs,
        warnings=warnings,
    )
