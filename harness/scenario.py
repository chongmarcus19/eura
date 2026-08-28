"""Scenario + persona YAML loading and validation.

Fails fast and loudly: a malformed scenario should stop the run before any MCP
call, not surface later as a confusing coaching result.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

HARNESS_DIR = Path(__file__).resolve().parent
PERSONA_DIR = HARNESS_DIR / "personas"

# send_message coerces unknown values to "off" silently (see eura_mcp/server.py
# docstring), which would turn a typo'd arm into the control arm and produce a
# plausible-but-wrong A/B. Validate here instead.
VALID_DISABLE_KNOWLEDGE = {"off", "selector", "selector+brand"}
VALID_SHOP = {"default", "on", "off"}
VALID_MODALITY = {"voice", "text"}


class ScenarioError(ValueError):
    """Raised for malformed persona/scenario YAML."""


@dataclass
class Persona:
    id: str
    taste_identity: dict[str, Any] | None = None
    known_facts: dict[str, Any] | None = None
    colors: dict[str, Any] | None = None
    owns: list[str] = field(default_factory=list)
    sessions_summary: list[dict] | None = None
    character_notes: dict[str, Any] = field(default_factory=dict)

    def to_mcp_dict(self) -> dict[str, Any]:
        """Kwargs for set_profile. Omits None so the MCP applies its own defaults.

        `character_notes` is deliberately excluded — it drives the persona LLM
        prompt only and is not part of Eura's seeded state.
        """
        out: dict[str, Any] = {}
        if self.taste_identity:
            out["taste_identity"] = self.taste_identity
        if self.known_facts:
            out["known_facts"] = self.known_facts
        if self.colors:
            out["colors"] = self.colors
        if self.owns:
            out["owns"] = self.owns
        if self.sessions_summary:
            out["sessions_summary"] = self.sessions_summary
        return out


@dataclass
class Scenario:
    id: str
    persona: Persona
    persona_ref: str
    scenario_dict: dict[str, Any] = field(default_factory=dict)
    camera: dict[str, Any] | None = None
    seed_turns: list[str] = field(default_factory=list)
    max_turns: int = 8
    disable_knowledge: str = "off"
    shop: str = "default"
    modality: str = "voice"
    success_criteria: list[str] = field(default_factory=list)
    source_path: Path | None = None


def _read_yaml(path: Path) -> dict:
    if not path.exists():
        raise ScenarioError(f"YAML not found: {path}")
    try:
        data = yaml.safe_load(path.read_text())
    except yaml.YAMLError as e:
        raise ScenarioError(f"{path.name} is not valid YAML: {e}") from e
    if not isinstance(data, dict):
        raise ScenarioError(f"{path.name} must be a YAML mapping, got {type(data).__name__}")
    return data


def available_personas() -> list[str]:
    """Every persona id `run_coach` will accept, from the files on disk.

    Read from the directory rather than listed, because a hand-written roster is a second
    copy and this round has had two of those go stale. Sorted so the error message and the
    tool listing agree on order.
    """
    return sorted(p.stem for p in PERSONA_DIR.glob("*.yaml"))


def resolve_persona(persona_ref: str) -> str:
    """The persona id, or a refusal naming the roster.

    BOARD #30 — run_coach ACCEPTED A PERSONA THAT DOES NOT EXIST. A dry run with
    `not_a_real_persona_xyz` validated clean: no refusal, no roster, nothing. That is the
    same defect the trials carried when it burned 80 reps against an unseeded user, still
    open on the door every pack fires through.

    It is worse here than it was there. A wrong name does not fail loudly — it validates,
    fires, and produces a run that LOOKS like the other six in the wave, which is a
    contaminated wave nobody can see is contaminated.
    """
    ref = (persona_ref or "").strip()
    if ref and (PERSONA_DIR / f"{ref}.yaml").is_file():
        return ref
    raise ScenarioError(
        f"unknown persona {persona_ref!r} — the roster is {', '.join(available_personas())}. "
        "A persona that does not exist used to validate clean and fire anyway, producing a "
        "run indistinguishable from a real one."
    )


def load_persona(persona_ref: str) -> Persona:
    path = PERSONA_DIR / f"{persona_ref}.yaml"
    d = _read_yaml(path)

    if not d.get("id"):
        raise ScenarioError(f"{path.name}: missing required field 'id'")

    for key, typ in (("taste_identity", dict), ("known_facts", dict), ("colors", dict)):
        if d.get(key) is not None and not isinstance(d[key], typ):
            raise ScenarioError(f"{path.name}: '{key}' must be a mapping, got {type(d[key]).__name__}")
    if d.get("owns") is not None and not isinstance(d["owns"], list):
        raise ScenarioError(f"{path.name}: 'owns' must be a list of strings")

    return Persona(
        id=d["id"],
        taste_identity=d.get("taste_identity"),
        known_facts=d.get("known_facts"),
        colors=d.get("colors"),
        owns=d.get("owns") or [],
        sessions_summary=d.get("sessions_summary"),
        character_notes=d.get("character_notes") or {},
    )


def load_scenario(path: Path) -> Scenario:
    path = Path(path).resolve()
    d = _read_yaml(path)

    for req in ("id", "persona_ref"):
        if not d.get(req):
            raise ScenarioError(f"{path.name}: missing required field '{req}'")

    seed_turns = d.get("seed_turns") or []
    if not isinstance(seed_turns, list) or not seed_turns:
        raise ScenarioError(f"{path.name}: 'seed_turns' must be a non-empty list")
    if not all(isinstance(s, str) for s in seed_turns):
        raise ScenarioError(f"{path.name}: every entry in 'seed_turns' must be a string")

    rc = d.get("run_config") or {}
    if not isinstance(rc, dict):
        raise ScenarioError(f"{path.name}: 'run_config' must be a mapping")

    dk = rc.get("disable_knowledge", "off")
    if dk not in VALID_DISABLE_KNOWLEDGE:
        raise ScenarioError(
            f"{path.name}: disable_knowledge={dk!r} is invalid. "
            f"Must be one of {sorted(VALID_DISABLE_KNOWLEDGE)}. "
            "The MCP silently coerces unknown values to 'off', which would make "
            "this arm secretly the control arm."
        )
    shop = rc.get("shop", "default")
    if shop not in VALID_SHOP:
        raise ScenarioError(f"{path.name}: shop={shop!r} invalid; must be one of {sorted(VALID_SHOP)}")
    modality = rc.get("modality", "voice")
    if modality not in VALID_MODALITY:
        raise ScenarioError(f"{path.name}: modality={modality!r} invalid; must be one of {sorted(VALID_MODALITY)}")

    max_turns = rc.get("max_turns", 8)
    if not isinstance(max_turns, int) or max_turns < 1:
        raise ScenarioError(f"{path.name}: run_config.max_turns must be a positive int")

    sc = d.get("scenario") or {}
    if not isinstance(sc, dict):
        raise ScenarioError(f"{path.name}: 'scenario' must be a mapping")
    scenario_dict = {k: v for k, v in sc.items() if v is not None}

    camera = d.get("camera")
    if camera is not None and not isinstance(camera, dict):
        raise ScenarioError(f"{path.name}: 'camera' must be a mapping")

    return Scenario(
        id=d["id"],
        persona=load_persona(d["persona_ref"]),
        persona_ref=d["persona_ref"],
        scenario_dict=scenario_dict,
        camera=camera,
        seed_turns=seed_turns,
        max_turns=max_turns,
        disable_knowledge=dk,
        shop=shop,
        modality=modality,
        success_criteria=d.get("success_criteria") or [],
        source_path=path,
    )
