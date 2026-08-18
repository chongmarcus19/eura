"""Did she actually coach, or did she just talk?

A six-turn transcript is a stack nobody reads — the same thing the onboarding and
mart scorecards say of their runs. The narrower, answerable question after a
coaching run is the build loop's own definition: did Eura **propose** a direction,
**name** specific pieces, **ask** about the gap, and stay inside what she can do?

WHERE THE NUMBERS COME FROM. Not from this module re-reading her prose. The MCP
already grades every turn server-side and returns a `build_loop` block, so the
scorecard aggregates the SAME signal the build-loop spec defines rather than a
second, slightly-different opinion of it. When those two disagree the disagreement
is the bug, and having only one of them means never seeing it.

WHAT THIS IS NOT: a judgement of taste. It cannot tell you whether the outfit she
proposed was any GOOD — only whether the coaching SHAPE was there. A run can score
perfectly and still be bad advice, which is why the transcript ships next to it.

THE COLD RUN IS THE ONE THAT MATTERS. On a WARM run Eura was handed the wardrobe,
so `asked_gap` is cheap and `substituted` is nearly free. On a COLD run she has to
find out what he owns before she can substitute from it, and that is the condition
the product actually ships in — so the render labels which one it was rather than
letting a warm 100% pass for evidence.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

__all__ = ["CoachScorecard", "score_coach_run"]

_STOP = {"the", "a", "an", "and", "or", "of", "in", "with", "for", "your", "you"}


def _tokens(text: str) -> set[str]:
    words = re.findall(r"[a-z0-9]+", (text or "").casefold())
    return {w for w in words if len(w) > 2 and w not in _STOP}


def _mentions(text: str, item: str) -> bool:
    """Did she reference this wardrobe item?

    Deliberately loose on words but strict on count: "navy wool unstructured
    blazer" should match "that navy blazer", so two content words overlapping is
    enough. One is not — "wool" alone would match any wool anything, and a
    substitution credited on a coincidence is worse than an uncredited one.
    """
    item_words = _tokens(item)
    if not item_words:
        return False
    overlap = item_words & _tokens(text)
    return len(overlap) >= min(2, len(item_words))


@dataclass
class CoachScorecard:
    persona_id: str = ""
    cold: bool = False
    turns: int = 0
    answered: int = 0
    proposed: int = 0
    named_specific: int = 0
    asked_gap: int = 0
    capability_leaks: int = 0
    camera_invites: int = 0
    substituted: list[str] = field(default_factory=list)
    disclosed: list[str] = field(default_factory=list)
    dropped: list[str] = field(default_factory=list)
    owns: list[str] = field(default_factory=list)
    graded_turns: int = 0
    notes: list[str] = field(default_factory=list)

    @property
    def substitution_rate(self) -> float:
        return (len(self.substituted) / len(self.owns)) if self.owns else 0.0

    @property
    def uptake_rate(self) -> float:
        """Of what he TOLD her he owns, how much did she then use?

        This is the number `asked_gap` cannot give you. A cold run where she asks
        "what do you have up top?", hears "a white oxford", and then sends him out
        to buy a burgundy shirt scores a perfect asked_gap and is the exact failure
        the harness exists to catch. Asking is not listening.
        """
        return (len(self.disclosed) - len(self.dropped)) / len(self.disclosed) if self.disclosed else 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "persona_id": self.persona_id,
            "closet": "cold" if self.cold else "warm",
            "turns": self.turns,
            "answered": self.answered,
            "graded_turns": self.graded_turns,
            "proposed": self.proposed,
            "named_specific": self.named_specific,
            "asked_gap": self.asked_gap,
            "capability_leaks": self.capability_leaks,
            "camera_invites": self.camera_invites,
            "substituted": self.substituted,
            "disclosed": self.disclosed,
            "dropped": self.dropped,
            "owned_items": len(self.owns),
            "substitution_rate": round(self.substitution_rate, 3),
            "uptake_rate": round(self.uptake_rate, 3),
            "notes": self.notes,
        }

    def render(self) -> str:
        mode = "COLD (closet unknown to her)" if self.cold else "WARM (closet seeded)"
        lines = [
            f"COACH SCORECARD — {self.persona_id}   [{mode}]",
            f"  turns              {self.answered}/{self.turns} answered",
        ]
        if not self.graded_turns:
            lines.append("  (no build_loop block on any turn — nothing server-graded to report)")
        else:
            n = self.graded_turns
            lines += [
                f"  proposed a look    {self.proposed}/{n} turns",
                f"  named a piece      {self.named_specific}/{n} turns",
                f"  asked the gap      {self.asked_gap}/{n} turns",
                f"  camera invites     {self.camera_invites}",
                f"  capability leaks   {self.capability_leaks}"
                + ("   <-- she claimed something she cannot do" if self.capability_leaks else ""),
            ]
        if self.owns:
            lines.append(f"  substituted        {len(self.substituted)}/{len(self.owns)} of his wardrobe "
                         f"({self.substitution_rate:.0%})")
            for item in self.substituted:
                lines.append(f"                       + {item}")
        elif self.cold:
            lines.append("  substituted        n/a — nothing was seeded, which is the point of a cold run")
        if self.disclosed:
            lines.append(f"  he told her about   {len(self.disclosed)} piece(s); she used "
                         f"{len(self.disclosed) - len(self.dropped)} ({self.uptake_rate:.0%})")
            for item in self.dropped:
                lines.append(f"                       - DROPPED: {item}")
        for note in self.notes:
            lines.append(f"  ! {note}")
        return "\n".join(lines)


def score_coach_run(run: Any, owns: list[str] | None = None) -> CoachScorecard:
    """Aggregate a CoachRun into the build loop's four questions.

    `owns` is the persona's real wardrobe — passed in rather than read off the run
    because on a COLD run it was deliberately never seeded, and the whole point is
    to check whether she reached the pieces she was never handed.
    """
    owns = list(owns or [])
    card = CoachScorecard(
        persona_id=getattr(run, "persona_id", ""),
        cold=bool(getattr(run, "cold", False)),
        turns=len(getattr(run, "turns", []) or []),
        owns=owns,
    )

    said_all: list[str] = []
    for turn in getattr(run, "turns", []) or []:
        spoken = getattr(turn, "eura", "") or ""
        if spoken:
            card.answered += 1
            said_all.append(spoken)
        bl = getattr(turn, "build_loop", None) or {}
        if not bl:
            continue
        card.graded_turns += 1
        if bl.get("proposed_items"):
            card.proposed += 1
        if bl.get("named_specific"):
            card.named_specific += 1
        if bl.get("asked_gap"):
            card.asked_gap += 1
        if bl.get("capability_leak"):
            card.capability_leaks += 1
        invite = bl.get("camera_invite")
        if isinstance(invite, dict) and invite.get("invited"):
            card.camera_invites += 1
        elif invite is True:
            card.camera_invites += 1

    transcript = "\n".join(said_all)
    card.substituted = [item for item in owns if _mentions(transcript, item)]

    # Disclosure -> uptake. She replies AFTER he speaks, so her reply on the same
    # turn already counts as uptake; anything from that turn onward does.
    turns = list(getattr(run, "turns", []) or [])
    for item in owns:
        first_told = next((i for i, t in enumerate(turns)
                           if _mentions(getattr(t, "said", "") or "", item)), None)
        if first_told is None:
            continue  # he never mentioned it; she cannot ignore what she never heard
        card.disclosed.append(item)
        if not any(_mentions(getattr(t, "eura", "") or "", item) for t in turns[first_told:]):
            card.dropped.append(item)

    if card.answered < card.turns:
        card.notes.append(f"{card.turns - card.answered} turn(s) produced no spoken reply")
    if card.graded_turns and not card.asked_gap and card.cold:
        card.notes.append("cold run and she never asked about the closet — she cannot substitute what she never learned")
    if card.dropped:
        card.notes.append(
            "he named " + ", ".join(card.dropped)
            + " and she never used it - asking is not listening"
        )
    for note in getattr(run, "notes", []) or []:
        card.notes.append(str(note))
    return card
