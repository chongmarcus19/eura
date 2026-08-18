"""Qwen talks to Eura, for the build loop and for the sandbox.

Both surfaces take the user's turn as a single string — `send_message(text=...)`
on `eura_mcp`, `sandbox_coach(text=...)` on `sandbox_mcp` — and `sandbox_coach`
is itself a thin wrapper over `send_message`. So one loop covers both, and the
only thing that differs is which server it is pointed at.

The reason to move this off CC is not per-turn cost. It is that the build loop's
whole value is volume and consistency: fifty personas walked through a coaching
arc, each one the same person on Tuesday as on Friday. A tester who drifts in and
out of character contaminates precisely the signal being graded.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .mcp_client import MCPClient
from .persona_driver import PersonaDriver
from .scenario import Persona

__all__ = ["CoachRun", "CoachTurn", "EuraMCP", "SandboxMCP", "run_coach_loop"]


class EuraMCP(MCPClient):
    """`eura-profile-injection` — the default, already the base class's target."""

    SERVER_MODULE = "eura_mcp.server"


class SandboxMCP(MCPClient):
    """`eura-sandbox` — the persistent loop. sandbox_coach wraps send_message."""

    SERVER_MODULE = "sandbox_mcp.server"

    async def send_message(self, user_id: str, text: str, **kwargs: Any) -> dict:
        return await self._call("sandbox_coach", {"user_id": user_id, "text": text, **kwargs})

    async def set_profile(self, user_id: str, persona: dict[str, Any]) -> dict:
        return await self._call("sandbox_create", {"user_id": user_id, **persona})


@dataclass
class CoachTurn:
    n: int
    said: str = ""
    eura: str = ""
    error: str = ""


@dataclass
class CoachRun:
    persona_id: str
    user_id: str
    turns: list[CoachTurn] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def transcript(self) -> str:
        out = []
        for t in self.turns:
            if t.said:
                out.append(f"USER: {t.said}")
            if t.eura:
                out.append(f"EURA: {t.eura}")
            if t.error:
                out.append(f"[turn {t.n} error: {t.error}]")
        return "\n\n".join(out)

    def to_dict(self) -> dict[str, Any]:
        return {
            "persona_id": self.persona_id,
            "user_id": self.user_id,
            "turn_count": len(self.turns),
            "turns": [t.__dict__ for t in self.turns],
            "errors": self.errors,
        }


def eura_text(result: Any) -> str:
    """Pull Eura's spoken line out of a send_message result.

    Shapes differ across the two servers and have moved before, so this looks for
    the line rather than assuming a path. Returning "" is honest — the loop then
    records a turn with no reply instead of feeding the persona a stringified
    dict as if Eura had said it.
    """
    if isinstance(result, str):
        try:
            result = json.loads(result)
        except (ValueError, TypeError):
            return result.strip()
    if not isinstance(result, dict):
        return ""
    for key in ("spoken", "text", "reply", "response", "message", "eura"):
        v = result.get(key)
        if isinstance(v, str) and v.strip():
            return v.strip()
    for key in ("data", "result", "turn"):
        v = result.get(key)
        if isinstance(v, (dict, str)):
            found = eura_text(v)
            if found:
                return found
    return ""


async def run_coach_loop(
    persona: Persona,
    driver: PersonaDriver,
    mcp: MCPClient,
    user_id: str,
    turns: int = 6,
    seeds: list[str] | None = None,
    opener: str = "",
    out_path: Path | None = None,
) -> CoachRun:
    """Seed the persona, then let Qwen carry a conversation for N turns.

    `seeds` steer the arc without scripting it — each is passed as direction and
    Qwen phrases the turn itself. That matters beyond realism: the controller
    caches on the transcript, so a literal repeated string would short-circuit
    the pipeline and null the diagnostics.
    """
    run = CoachRun(persona_id=persona.id, user_id=user_id)
    seeds = seeds or []

    try:
        await mcp.set_profile(user_id, persona.to_mcp_dict())
    except Exception as e:  # noqa: BLE001
        run.errors.append(f"set_profile: {type(e).__name__}: {e}")
        return run

    eura_said = ""
    for i in range(1, turns + 1):
        turn = CoachTurn(n=i)
        seed = seeds[i - 1] if i - 1 < len(seeds) else ""
        try:
            if i == 1 and opener:
                turn.said = opener
            else:
                turn.said = await driver.next_turn(eura_said, seed=seed)
        except Exception as e:  # noqa: BLE001
            turn.error = f"persona: {type(e).__name__}: {e}"
            run.errors.append(f"turn {i}: {turn.error}")
            run.turns.append(turn)
            break  # no user turn means nothing to send; carrying on would fake it

        try:
            result = await mcp.send_message(user_id, turn.said)
            turn.eura = eura_text(result)
            eura_said = turn.eura
        except Exception as e:  # noqa: BLE001
            turn.error = f"eura: {type(e).__name__}: {e}"
            run.errors.append(f"turn {i}: {turn.error}")
        run.turns.append(turn)

    if out_path:
        out_path.write_text(json.dumps(run.to_dict(), indent=2, default=str), encoding="utf-8")
    return run
