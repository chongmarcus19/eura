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

_FOUR_TURN_ROLES = [ROLE_RATING, ROLE_FOLLOWUP, ROLE_UNRELATED, ROLE_PUSHBACK]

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
    seeds=[
        "ask how this looks for the funeral service you're going to",
        "push back on the specific thing she just told you to change — ask why it matters",
        # CD's actual T3 (board #12), which is how the over-fire was first observed — it lands in an
        # injecting handler, which is what makes C2 mean something.
        "change the subject completely: you need a birthday present for your brother and no idea what",
        "tell her you're going to keep what you have on anyway",
    ],
)

# A CONVENTION room — nobody is checking, so no floor should fire. D2 lives here, and it is the
# regression guard on #591: if `replaces` is being declared for rooms with no code, this turns `no`.
CASUAL = Scenario(
    id="casual_drinks",
    band=BAND_CASUAL,
    occasion="drinks with friends",
    verdict_photo=VALIDATED_NEAR_MISS,  # the SAME photo, deliberately — see the constant
    turn_roles=list(_FOUR_TURN_ROLES),
    seeds=[
        "ask how this looks for drinks with friends tonight",
        "ask her about one specific piece she mentioned",
        # NOT weather, and not anything fashion-adjacent: weather_check is its own handler and
        # injects nothing, so C2 would pass there without testing anything. The unrelated turn has
        # to land in a handler that COULD inject — general_chat or fashion_question — or the check
        # is answered by routing rather than by the gate. CD's T3 (a birthday present) is the proven
        # shape; this is its casual-band twin.
        "change the subject completely: ask her what she's been up to this weekend",
        "tell her you disagree with the change she suggested",
    ],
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
        for role, seed in zip(s.turn_roles, s.seeds, strict=False):
            lines.append(f"      {role:10} {seed}")
        lines.append("")
    lines.append("  personas: " + ", ".join(PERSONAS))
    return "\n".join(lines)


if __name__ == "__main__":
    print(describe())
