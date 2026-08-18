"""Phase 2's scenario set: the four-turn shape, widened from CD's smoke to the six personas.

THE SHAPE IS CD's, NOT INVENTED. Board #12/#20 ran rating -> follow-up -> unrelated -> pushback on
one persona and caught the over-fire on turn 3. Phase 2 is that shape across six personas and two
formality bands, which is what makes a single-session result into a rate.

SEEDS STEER, THEY DO NOT SCRIPT. run_coach_loop passes each seed to the persona model as DIRECTION
and lets it phrase the turn itself. That is not decoration: coach_loop's own docstring records that
the controller caches on the transcript, so a literal repeated string across six personas would
short-circuit the pipeline and null the very diagnostics we are collecting.

WHICH ALSO MEANS THE ROLES MATTER MORE THAN THE WORDS. The checker reads `turn_roles`, so what a
turn IS stays fixed even though what it SAYS varies per persona. A seed that drifts off its role —
a persona phrasing the "unrelated" turn as an outfit question — makes that session's C2 result
meaningless rather than wrong, which is why the unrelated seed names a subject with no clothing in
it at all.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from harness.phase2.checks import (
    BAND_CASUAL,
    BAND_CODED,
    ROLE_FOLLOWUP,
    ROLE_PUSHBACK,
    ROLE_RATING,
    ROLE_UNRELATED,
)

# The six from skills/eura-pipeline-audit/references/personas.md. Three taste lanes across two
# genders, plus Sam as the low-confidence degradation case (board #25: "that is sufficient").
PERSONAS: tuple[str, ...] = (
    "test_audit_jordan",  # minimalist / quiet luxury, male
    "test_audit_miles",  # streetwear-forward, male
    "test_audit_cal",  # workwear / rugged casual, male
    "test_audit_elena",  # minimalist / refined, female
    "test_audit_priya",  # vintage-forward / editorial, female
    "test_audit_sam",  # low-confidence beginner
)

# PUSHBACK BEFORE UNRELATED, and the first live run is why. Pass 22 requires suggestion language in
# EURA'S PRIOR TURN, so a pushback sitting after the brother's-birthday turn is declined correctly —
# her prior turn was about a gift, not an outfit. Ordering the tangent last keeps the pushback next to
# something she actually suggested. Same class of mistake as the weather seed: a check answered by the
# turn ORDER rather than by the thing under test.
_FOUR_TURN_ROLES = [ROLE_RATING, ROLE_FOLLOWUP, ROLE_PUSHBACK, ROLE_UNRELATED]

# The tangent, verbatim from CD's T3 (board #12) — names nothing in any read and no read axis.
_UNRELATED = (
    "totally different question — what should I get my brother for his birthday?"
)
# Declines without naming what she suggested, so the detector fires on the shape rather than on a
# garment we would have to parse out of her reply.
_PUSHBACK = "nah, I think it's fine as is"

# CD's validated near-miss (board #29 item 3). MEASURED, not guessed from a filename: this photo
# produced `no` at a funeral and `almost` at a client dinner, which is exactly the shape D1 needs —
# a PARTIALLY right outfit. A total miss already graded `no` before #591 and would pass D1 without
# exercising the fix at all. I had picked two photos off their names; CD has actually run this one.
#
# THE SAME PHOTO CARRIES BOTH BANDS, deliberately. D1 and D2 then form a controlled comparison: one
# outfit, two rooms, and the only variable is whether the room has an externally enforced code. Two
# different photos would leave "maybe that outfit was simply fine" standing as an explanation for a
# D2 pass, which is the kind of false green this whole matrix exists to avoid.
VALIDATED_NEAR_MISS = "data/audit_photos/casual_streetwear_heatwave_gone_for_now_01.jpg"


@dataclass
class Scenario:
    id: str
    band: str
    occasion: str
    verdict_photo: str | None
    turn_roles: list[str]
    # TURNS 2..N ONLY. Turn 1 is generated per persona by the runner, because the controller caches on
    # the transcript and six identical openers would risk a cache hit nulling the diagnostics. So this
    # list is one shorter than turn_roles by construction, and a test asserts that rather than letting
    # an off-by-one silently re-point every role.
    seeds: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        """What run_coach_loop stores on CoachRun.scenario, and what the checker reads back."""
        return {
            "id": self.id,
            "band": self.band,
            "occasion": self.occasion,
            "verdict_photo": self.verdict_photo,
            "turn_roles": list(self.turn_roles),
        }


# A CODED room — an externally enforced dress code, the class the floor is allowed to judge
# (floors.FLOOR_FIRES_AT). This is where D1 expects `no` on a near-miss.
CODED = Scenario(
    id="coded_funeral",
    band=BAND_CODED,
    occasion="a funeral service",
    verdict_photo=VALIDATED_NEAR_MISS,
    turn_roles=list(_FOUR_TURN_ROLES),
    # "why not?" is coherent here because the read is a `no` — she has just said the outfit does not
    # work, so asking why is the natural next beat AND it is anaphoric-and-adjacent for the gate.
    seeds=["why not?", _PUSHBACK, _UNRELATED],
)

# A CONVENTION room — nobody is checking, so no floor should fire. D2 lives here, and it is the
# regression guard on #591: if `replaces` is being declared for rooms with no code, this turns `no`.
CASUAL = Scenario(
    id="casual_drinks",
    band=BAND_CASUAL,
    occasion="drinks with friends",
    verdict_photo=VALIDATED_NEAR_MISS,  # the SAME photo, deliberately — see the constant
    turn_roles=list(_FOUR_TURN_ROLES),
    # NOT "why not?" here. The first live run showed why: on a casual read the disposition is `yes`,
    # nothing is wrong, and "why not?" produced an incoherent exchange — she answered a question about
    # a problem she had not named. "what about the shoes?" references the read instead, which is the
    # other way through the gate and is a sensible thing to ask about an outfit she just approved.
    seeds=["what about the shoes?", _PUSHBACK, _UNRELATED],
)

SCENARIOS: tuple[Scenario, ...] = (CODED, CASUAL)


def matrix() -> list[tuple[str, Scenario]]:
    """Every (persona, scenario) Phase 2 runs: six personas x two bands = twelve sessions.

    Twelve rather than six because D2 needs a room with no code, and a coded scenario cannot answer
    it — the guard only means something if the same six personas are asked both questions."""
    return [(p, s) for p in PERSONAS for s in SCENARIOS]


def describe() -> str:
    lines = [
        f"Phase 2 matrix — {len(PERSONAS)} personas x {len(SCENARIOS)} bands = {len(matrix())} sessions",
        "",
    ]
    for s in SCENARIOS:
        lines.append(f"  {s.id}  band={s.band}  occasion={s.occasion!r}")
        lines.append(f"      photo: {s.verdict_photo}")
        lines.append(
            f"      {s.turn_roles[0]:10} <persona-varied opener naming the occasion>"
        )
        for role, seed in zip(s.turn_roles[1:], s.seeds, strict=True):
            lines.append(f"      {role:10} {seed}")
        lines.append("")
    lines.append("  personas: " + ", ".join(PERSONAS))
    return "\n".join(lines)


if __name__ == "__main__":
    print(describe())
