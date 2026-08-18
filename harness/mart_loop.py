"""Qwen shapes a mart feed, drop after drop.

The mart's own contract is that a soft signal REPEATED becomes a hard avoid. That
makes it a surface you cannot evaluate from one drop — the thing worth measuring
is whether the feed actually moves when the same person reacts the same way five
times running. CC can play that, but not identically twice, and an inconsistent
tester is indistinguishable from a feed that fails to converge.

WHAT THIS DRIVES. `mart_surface` is one stateful tool and the user's turn enters
it through exactly two shapes: `feedback=` (typed) or `signal=`+`card=` (a tap).
Nothing in backend/ changes — this drives the existing MCP over stdio, the same
way harness/pipeline_audit/mcp_pipeline.py drives the board MCP.

WHAT IT DOES NOT DO. Judge the feed. It records what arrived and what the persona
did about it; whether the result is GOOD is a separate question with a separate
model, and answering both here would be the same model marking its own homework.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .mcp_client import MCPClient
from .persona_driver import PersonaDriver, Reaction
from .scenario import Persona

__all__ = ["MartMCP", "MartRun", "MartTurn", "mart_profile", "run_mart_loop"]


def mart_profile(persona: Persona, tier: str = "cold") -> dict[str, Any]:
    """Translate a harness Persona into the struct mart_surface expects.

    The two are NOT the same shape and assuming they were is what made the first
    live run fail three turns with `'dict' object has no attribute 'lower'`:
    `Persona.to_mcp_dict()` is built for eura_mcp's set_profile, where
    taste_identity is a DICT of practical/aspirational/emotional. The mart's
    persona (services/mart/harness/personas.py) declares it as a STRING, because
    the need generator reads it as prose.

    So this flattens the identity to a sentence, lifts preferences and rejections
    out of known_facts where the mart expects them top-level, and supplies the
    gender the mart needs and the harness Persona has nowhere to put.

    A translation, not a change to either side: both shapes are load-bearing for
    their own surface, and making one imitate the other would break the surface
    that already works.
    """
    ti = persona.taste_identity or {}
    kf = persona.known_facts or {}
    identity = " / ".join(
        str(ti[k]) for k in ("practical", "aspirational", "emotional") if ti.get(k)
    ) or str(ti.get("synthesized_anchor") or "")
    return {
        "gender": (kf.get("identity") or {}).get("gender") or persona.character_notes.get("gender") or "men",
        "taste_identity": identity,
        "preferences": list(kf.get("preferences") or []),
        "rejections": list(kf.get("rejections") or []),
        "owns": list(persona.owns or []),
    }


class MartMCP(MCPClient):
    """The `eura-mart-harness` server — mart_surface and friends."""

    SERVER_MODULE = "mart_mcp.server"

    async def surface(self, **kwargs: Any) -> Any:
        return await self._call("mart_surface", kwargs)


@dataclass
class MartTurn:
    n: int
    cards: list[dict[str, Any]] = field(default_factory=list)
    reaction: dict[str, str] = field(default_factory=dict)
    delta: dict[str, Any] = field(default_factory=dict)
    error: str = ""


@dataclass
class MartRun:
    persona_id: str
    turns: list[MartTurn] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "persona_id": self.persona_id,
            "turn_count": len(self.turns),
            "turns": [t.__dict__ for t in self.turns],
            "errors": self.errors,
        }


def extract_cards(result: Any) -> list[dict[str, Any]]:
    """Pull the product cards out of whatever mart_surface returned.

    The tool's shape has moved before (feed board, blend board, the surface) and
    will again, so this looks for cards rather than assuming a path. A drop that
    returns nothing readable is reported as an empty list — the loop then says so
    instead of inventing a reaction to products that were never shown.
    """
    if isinstance(result, str):
        try:
            result = json.loads(result)
        except (ValueError, TypeError):
            return []
    if isinstance(result, list):
        rows = [r for r in result if isinstance(r, dict)]
        if rows and any(_looks_like_card(r) for r in rows):
            return [r for r in rows if _looks_like_card(r)]
        for r in rows:
            found = extract_cards(r)
            if found:
                return found
        return []
    if not isinstance(result, dict):
        return []
    for key in ("cards", "items", "products", "feed", "standalones"):
        v = result.get(key)
        if isinstance(v, list):
            cards = [c for c in v if isinstance(c, dict) and _looks_like_card(c)]
            if cards:
                return cards
    for v in result.values():
        if isinstance(v, (dict, list)):
            found = extract_cards(v)
            if found:
                return found
    return []


def _looks_like_card(row: dict[str, Any]) -> bool:
    has_title = any(isinstance(row.get(k), str) and row[k].strip()
                    for k in ("title", "name", "display_title", "product_title"))
    has_commerce = any(k in row for k in ("price", "price_cents", "price_display", "brand", "url", "link"))
    return has_title and has_commerce


async def run_mart_loop(
    persona: Persona,
    driver: PersonaDriver,
    mcp: MartMCP,
    turns: int = 5,
    seeds: list[str] | None = None,
    tier: str = "cold",
    out_path: Path | None = None,
) -> MartRun:
    """Seed a mart, then let the persona shape it for N drops.

    Turn 1 resets so a run always starts from the same place — a loop that
    inherited the previous persona's avoids would report convergence that had
    already happened.
    """
    run = MartRun(persona_id=persona.id)
    seeds = seeds or []

    for i in range(1, turns + 1):
        turn = MartTurn(n=i)
        try:
            if i == 1:
                result = await mcp.surface(profile=mart_profile(persona, tier), tier=tier, reset=True)
            else:
                prev = run.turns[-1]
                reaction = Reaction(**prev.reaction) if prev.reaction else None
                kwargs = reaction.as_kwargs() if reaction else {"feedback": ""}
                result = await mcp.surface(profile=mart_profile(persona, tier), tier=tier, **kwargs)
        except Exception as e:  # noqa: BLE001 — one bad drop must not end the run
            turn.error = f"{type(e).__name__}: {e}"
            run.errors.append(f"turn {i}: {turn.error}")
            run.turns.append(turn)
            continue

        turn.cards = extract_cards(result)
        if isinstance(result, dict):
            turn.delta = result.get("delta") or {}

        if turn.cards:
            seed = seeds[(i - 1) % len(seeds)] if seeds else ""
            try:
                reaction = await driver.next_reaction(turn.cards, seed=seed)
                turn.reaction = {"signal": reaction.signal, "card": reaction.card,
                                 "feedback": reaction.feedback}
            except Exception as e:  # noqa: BLE001
                turn.error = f"persona: {type(e).__name__}: {e}"
                run.errors.append(f"turn {i}: {turn.error}")
        else:
            # No cards is a finding, not a prompt to improvise. Reacting to an
            # empty drop would put words in the persona's mouth about products
            # that were never shown.
            turn.error = "drop returned no readable cards"
            run.errors.append(f"turn {i}: {turn.error}")

        run.turns.append(turn)

    if out_path:
        out_path.write_text(json.dumps(run.to_dict(), indent=2, default=str), encoding="utf-8")
    return run
