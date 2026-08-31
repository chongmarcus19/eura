"""The harness-side rollup for the address rule. THE RULE ITSELF IS INJECTED.

`backend/controller/utterance_address.leaks_in` is the one implementation, shared with the prod
gate in `persona_client`, so the rate this reports and the behaviour that gate enforces cannot
disagree. Injected rather than imported at module scope for the reason R4 exists: `coach_drive`
runs from the repo root where `controller` is not importable, and an import that can fail must
fail somewhere that can say so.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class Addressing:
    """Per-run rows plus the counts condition 1 of Phase F is read off."""

    #: Every spoken turn measured. The denominator, stated (R5).
    turns_measured: int = 0
    #: Turns carrying at least one leak. THE GATE.
    leaked_turns: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        by_kind: dict[str, int] = {}
        for row in self.leaked_turns:
            for leak in row.get("leaks") or []:
                by_kind[leak["kind"]] = by_kind.get(leak["kind"], 0) + 1
        return {
            # INTEGERS, ALWAYS. Zero is a measurement.
            "turns_measured": self.turns_measured,
            "leaked_turns": len(self.leaked_turns),
            "by_kind": by_kind,
            "leaked_turns_detail": list(self.leaked_turns),
        }


def measure(turns: Any, leaks_in: Any = None) -> Addressing:
    """Roll the address rule over a run's spoken turns.

    EVERY spoken turn, not only photo turns. The false-ownership finding of the last round was on
    a text pack, and there is no reason to assume this one is not -- an instrument scoped to the
    surface the round happens to be hardening is how a defect class stays invisible.
    """
    if leaks_in is None:
        # NO RULE, NO MEASUREMENT. A partial environment reports nothing rather than a
        # confident zero -- the same contract `image_consumption.measure` keeps, and the reason
        # `coverage` reporting null for the life of two closing conditions was survivable.
        return None  # type: ignore[return-value]
    out = Addressing()
    said_window: list[str] = []
    for turn in turns or []:
        spoken = getattr(turn, "eura", "") or ""
        said = getattr(turn, "said", "") or ""
        said_window.append(said)
        if not spoken.strip():
            continue
        out.turns_measured += 1
        leaks = leaks_in(
            spoken,
            said_window=said_window,
            verdict=getattr(turn, "verdict", None),
            state=getattr(turn, "conversation_state", None),
        )
        if leaks:
            for leak in leaks:
                leak.n = getattr(turn, "n", None)
            out.leaked_turns.append(
                {
                    "n": getattr(turn, "n", None),
                    "spoken": spoken[:200],
                    "leaks": [x.to_dict() for x in leaks],
                }
            )
    return out
