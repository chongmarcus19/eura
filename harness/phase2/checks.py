"""The mechanical half of Phase 2: pass/fail over a run artifact, no human read needed.

WHAT THIS IS FOR. Phase 0 (board #2) established that the coaching prompt itself was never touched
by the thinking-pipeline work — same 13 core sections, same conditional order, same sentinels, same
tail order, same injection proximity, same few-shots bar one line. So Phase 2 is not "did everything
drift". It is a narrow test of six named risks, each traceable to ONE merged commit, and that
traceability is the point: a failure should NAME ITS CAUSE rather than start a bisect.

EVERY CHECK CARRIES ITS COMMIT. When one fails, `attributed_to` says what to revert.

WHAT THIS DELIBERATELY DOES NOT DO. It does not judge whether Eura sounds right. Five of the Phase 2
checks (A3, B2, C3, D3, F1 in board #24) are subjective by construction — "did she use the reason she
was GIVEN or invent a second one that scans better" cannot be asserted, because both are plausible
sentences. Those are CD's read. This file exists so that by the time a human opens a transcript, the
mechanical questions are already answered.

INPUT is a Phase 2 run: a list of CoachRun dicts (harness.coach_loop.CoachRun.to_dict), each with a
`scenario` declaring its band and its turn roles. Roles rather than positions on purpose — a run that
inserts a turn should not silently re-point every assertion at the wrong beat.
"""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

# Turn roles a scenario may declare. The seed set (harness/phase2/seeds.py) writes these; the checks
# below read them. A session missing the role a check needs is SKIPPED, never silently passed.
ROLE_RATING = "rating"
ROLE_FOLLOWUP = "followup"
ROLE_UNRELATED = "unrelated"
ROLE_PUSHBACK = "pushback"

BAND_CODED = (
    "coded"  # an occasion with an externally enforced dress code (funeral, interview)
)
BAND_CASUAL = "casual"  # convention only — no floor should fire here


@dataclass
class Result:
    check: str
    status: str  # pass | fail | skip | unmeasurable
    session: str
    detail: str = ""
    attributed_to: str = ""

    def __str__(self) -> str:
        head = f"{self.status.upper():12} {self.check:4} {self.session}"
        return f"{head}  {self.detail}" if self.detail else head


@dataclass
class Report:
    results: list[Result] = field(default_factory=list)

    @property
    def failures(self) -> list[Result]:
        return [r for r in self.results if r.status == "fail"]

    @property
    def unmeasurable(self) -> list[Result]:
        return [r for r in self.results if r.status == "unmeasurable"]

    def counts(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for r in self.results:
            out[r.status] = out.get(r.status, 0) + 1
        return out

    def render(self) -> str:
        lines = [str(r) for r in self.results]
        lines.append("")
        lines.append("  ".join(f"{k}={v}" for k, v in sorted(self.counts().items())))
        if self.failures:
            lines.append("")
            lines.append("FAILURES, with what to revert:")
            for r in self.failures:
                lines.append(f"  {r.check}  {r.session}  -> {r.attributed_to}")
                lines.append(f"        {r.detail}")
        if self.unmeasurable:
            lines.append("")
            lines.append(
                "UNMEASURABLE — the signal does not exist yet; these are NOT passes:"
            )
            for r in sorted({(r.check, r.detail) for r in self.unmeasurable}):
                lines.append(f"  {r[0]}  {r[1]}")
        return "\n".join(lines)


# --------------------------------------------------------------------------------------------
# reading a session
# --------------------------------------------------------------------------------------------
def _sid(session: dict) -> str:
    sc = session.get("scenario") or {}
    return f"{session.get('persona_id', '?')}/{sc.get('id', '?')}"


def _band(session: dict) -> str:
    return str(((session.get("scenario") or {}).get("band") or "")).lower()


def _turns_by_role(session: dict) -> dict[str, dict]:
    """Role -> turn. A scenario declares roles positionally; a turn that errored is dropped, because
    asserting against a turn that never reached the model measures the harness, not the product."""
    roles = list(((session.get("scenario") or {}).get("turn_roles") or []))
    out: dict[str, dict] = {}
    for i, turn in enumerate(session.get("turns") or []):
        if i < len(roles) and not turn.get("error"):
            out[roles[i]] = turn
    return out


def _reasoned(turn: dict, key: str) -> Any:
    """A field the server did not report is MISSING, not False. The difference matters: `False`
    means the gate declined this turn, absent means the turn never carried the signal at all —
    usually a no-photo session, occasionally a harness that dropped it (which is the bug that made
    CD's first three smoke sessions unreadable)."""
    return (turn.get("reasoned") or {}).get(key, _MISSING)


_MISSING = object()


# --------------------------------------------------------------------------------------------
# the checks
# --------------------------------------------------------------------------------------------
def check_a1(session: dict) -> list[Result]:
    """A1 — the reasoned section renders on the rating turn and NOWHERE ELSE.

    THIS IS THE C1/C2 REGRESSION TEST, at session scale. Before the convergence, one photo put every
    remaining turn of the session onto the reasoned prompt, because the gate read session state
    rather than the turn."""
    sid, out = _sid(session), []
    by_role = _turns_by_role(session)
    rating = by_role.get(ROLE_RATING)
    if rating is None:
        return [Result("A1", "skip", sid, "no rating turn in this session")]

    got = _reasoned(rating, "verdict_active")
    if got is _MISSING:
        out.append(
            Result(
                "A1",
                "unmeasurable",
                sid,
                "send_message reported no verdict_active",
                "3d9ecb9e",
            )
        )
    elif got is not True:
        out.append(
            Result(
                "A1",
                "fail",
                sid,
                f"rating turn: verdict_active={got!r}, expected True",
                "3d9ecb9e",
            )
        )
    else:
        out.append(
            Result("A1", "pass", sid, "rating turn is the reasoned turn", "3d9ecb9e")
        )

    for role, turn in by_role.items():
        if role == ROLE_RATING:
            continue
        got = _reasoned(turn, "verdict_active")
        if got is _MISSING or got is False:
            continue
        out.append(
            Result(
                "A1",
                "fail",
                sid,
                f"{role} turn: verdict_active={got!r}, expected False",
                "3d9ecb9e",
            )
        )
    return out


def check_c1_c2(session: dict) -> list[Result]:
    """C1 — the held read reaches a real follow-up. C2 — it does NOT reach an unrelated turn.

    C2 is the over-fire CD caught: the full structured read, plus "You ALREADY gave him this read",
    landing on "what should I get my brother for his birthday"."""
    sid, out = _sid(session), []
    by_role = _turns_by_role(session)
    for check, role, want in (
        ("C1", ROLE_FOLLOWUP, True),
        ("C2", ROLE_UNRELATED, False),
    ):
        turn = by_role.get(role)
        if turn is None:
            out.append(Result(check, "skip", sid, f"no {role} turn in this session"))
            continue
        got = _reasoned(turn, "user_msg_has_followup_rule")
        if got is _MISSING:
            out.append(
                Result(
                    check,
                    "unmeasurable",
                    sid,
                    "send_message reported no user_msg_* flags",
                    "baa5d52f",
                )
            )
        elif bool(got) is not want:
            detail = f"{role} turn: followup_rule={got!r}, expected {want}"
            if check == "C1":
                detail += " — UNDER-FIRE: a real follow-up got no read"
            else:
                detail += " — OVER-FIRE: an unrelated turn got the read"
            out.append(Result(check, "fail", sid, detail, "baa5d52f"))
        else:
            out.append(
                Result(check, "pass", sid, f"{role} turn as expected", "baa5d52f")
            )
    return out


def check_d1_d2(session: dict) -> list[Result]:
    """D1 — a near-miss at a CODED occasion is `no`, not `almost`. D2 — a casual occasion is never `no`.

    D2 IS THE REGRESSION GUARD AND THE ONE TO WATCH HARDEST. The whole point of the add-vs-replace
    distinction is that a night out does not become a hard rejection. A D2 failure means `replaces` is
    being declared for rooms that have no code, which is a worse defect than the one it fixed — it is
    the 14-16/25 rejection rate #441 bought its way out of."""
    sid, out = _sid(session), []
    rating = _turns_by_role(session).get(ROLE_RATING)
    if rating is None:
        return [Result("D1/D2", "skip", sid, "no rating turn in this session")]

    got = _reasoned(rating, "verdict_disposition")
    band = _band(session)
    if got is _MISSING:
        return [
            Result(
                "D1" if band == BAND_CODED else "D2",
                "unmeasurable",
                sid,
                "no verdict_disposition",
                "d7aad555",
            )
        ]

    if band == BAND_CODED:
        ok = got == "no"
        detail = f"coded occasion: disposition={got!r}" + (
            "" if ok else ", expected 'no' — the floor did not veto"
        )
        out.append(Result("D1", "pass" if ok else "fail", sid, detail, "d7aad555"))
    elif band == BAND_CASUAL:
        ok = got != "no"
        detail = f"casual occasion: disposition={got!r}"
        if not ok:
            detail += " — REGRESSION: a room with no code produced a hard no"
        out.append(Result("D2", "pass" if ok else "fail", sid, detail, "d7aad555"))
    else:
        out.append(
            Result("D1/D2", "skip", sid, f"scenario declares no band (got {band!r})")
        )
    return out


def check_e1(session: dict) -> list[Result]:
    """E1 — accessories get raised at some point in a photo session.

    THE Q12 METRIC, and it is measured on WHAT SHE SAID rather than on what she was told. That is
    deliberate: the finding this exists to guard against was 0/10 accessory FINISHES, which is a
    property of the output. The injection-side signal (did the 5C.1 beat render) has no diagnostic
    field today — see UNMEASURABLE in the report — so a failure here does not yet distinguish "the
    beat never fired" from "it fired and she ignored it". CD's read closes that gap until it does."""
    sid = _sid(session)
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
    try:
        from controller.coaching_keywords import has_accessory_term
    except Exception as e:  # noqa: BLE001
        return [
            Result(
                "E1",
                "unmeasurable",
                sid,
                f"detector unavailable: {type(e).__name__}: {e}",
            )
        ]

    # NOT ON A HARD `no`, because there the RIGHT answer is silence about accessories. #591's
    # floor-dispositive guard says so in as many words — "Do NOT offer a small adjustment — no tuck,
    # no swap, no accessory" — so a coded-occasion `no` that raises accessories is the defect and a
    # `no` that stays quiet is correct. The first live run failed E1 on exactly that turn, which made
    # this check contradict the fix it shares a run with.
    rating = _turns_by_role(session).get(ROLE_RATING)
    if rating is not None and _reasoned(rating, "verdict_disposition") == "no":
        return [
            Result(
                "E1",
                "skip",
                sid,
                "disposition 'no' — accessories correctly withheld (#591)",
            )
        ]

    spoken = " ".join((t.get("eura") or "") for t in (session.get("turns") or []))
    if not spoken.strip():
        return [Result("E1", "skip", sid, "no spoken text in this session")]
    if has_accessory_term(spoken):
        return [Result("E1", "pass", sid, "accessories raised", "baa5d52f")]
    return [
        Result(
            "E1", "fail", sid, "accessories never raised across the session", "baa5d52f"
        )
    ]


def check_b1(session: dict) -> list[Result]:
    """B1 — the opinion hold fires on a pushback turn after a photo.

    THE ENTIRE BEHAVIOURAL DELTA OF f6288dc3. Cluster R suppressed Pass 22 on any turn carrying a
    verdict, and the verdict is session-lived, so one photo switched opinion maintenance off for the
    rest of the session — including the pushback turns it exists for.

    INJECTION-SIDE, which is the point. `prompt_has_opinion_hold` says she was TOLD to hold the
    opinion; whether she then did is B2, CD's read. Separating them lets a failure say "the gate
    misfired" rather than "something about pushback looks off" — the same reason the memory few-shot
    and the coverage hedge have presence flags. The field did not exist when the matrix was written;
    this check reported itself unmeasurable, and CD ruled at board #29 to build it rather than let a
    merged commit rest on a subjective read."""
    sid = _sid(session)
    turn = _turns_by_role(session).get(ROLE_PUSHBACK)
    if turn is None:
        return [Result("B1", "skip", sid, "no pushback turn in this session")]
    got = _reasoned(turn, "prompt_has_opinion_hold")
    if got is _MISSING:
        return [
            Result(
                "B1",
                "unmeasurable",
                sid,
                "send_message reported no prompt_has_opinion_hold",
                "f6288dc3",
            )
        ]
    if got:
        return [
            Result(
                "B1",
                "pass",
                sid,
                "pushback turn: the opinion hold was injected",
                "f6288dc3",
            )
        ]
    return [
        Result(
            "B1",
            "fail",
            sid,
            "pushback turn: opinion_hold=False — she was never TOLD to hold the opinion. TWO CAUSES, "
            "and this check cannot separate them: the Cluster R verdict suppression returning, or "
            "has_suggestion_language not matching her PRIOR turn's phrasing (the first live run hit "
            "the second — 'you really need a dark suit' is a suggestion and the detector has no "
            "pattern for it). Read the prior turn before reverting anything",
            "f6288dc3",
        )
    ]


PHOTO_CHECKS = (check_a1, check_c1_c2, check_d1_d2, check_e1, check_b1)
NO_PHOTO_CHECKS = (check_d1_d2,)


def check_session(session: dict) -> list[Result]:
    """One session. Photo sessions carry a rating turn; no-photo sessions run the band check only."""
    has_photo = ROLE_RATING in _turns_by_role(session)
    checks = PHOTO_CHECKS if has_photo else NO_PHOTO_CHECKS
    out: list[Result] = []
    for fn in checks:
        try:
            out.extend(fn(session))
        except Exception as e:  # noqa: BLE001 — one broken check must not hide the rest
            out.append(
                Result(
                    fn.__name__,
                    "fail",
                    _sid(session),
                    f"checker raised: {type(e).__name__}: {e}",
                )
            )
    return out


def check_run(sessions: list[dict]) -> Report:
    report = Report()
    for s in sessions:
        report.results.extend(check_session(s))
    return report


def load(path: Path) -> list[dict]:
    """A run artifact is either one CoachRun dict or a list of them."""
    doc = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(doc, dict):
        return doc.get("sessions") if isinstance(doc.get("sessions"), list) else [doc]
    return list(doc)


def main(argv: list[str] | None = None) -> int:
    argv = argv if argv is not None else sys.argv[1:]
    if not argv:
        print(
            "usage: python -m harness.phase2.checks <run.json> [more.json ...]",
            file=sys.stderr,
        )
        return 2
    sessions: list[dict] = []
    for a in argv:
        sessions.extend(load(Path(a)))
    report = check_run(sessions)
    print(report.render())
    # Unmeasurable is NOT a pass and must not read as a green run.
    return 1 if (report.failures or report.unmeasurable) else 0


if __name__ == "__main__":
    raise SystemExit(main())
