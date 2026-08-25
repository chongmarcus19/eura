"""Run artifact writers: transcript.md (human) + raw_turns.json (machine)."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .scenario import Scenario

HARNESS_DIR = Path(__file__).resolve().parent
RUNS_DIR = HARNESS_DIR / "runs"


def create_run_dir(scenario_id: str, started: datetime | None = None) -> Path:
    started = started or datetime.now(timezone.utc)
    name = f"{started.strftime('%Y%m%dT%H%M%SZ')}_{scenario_id}"
    d = RUNS_DIR / name
    d.mkdir(parents=True, exist_ok=True)
    return d


def _persona_display_name(scenario: Scenario) -> str:
    return (
        scenario.persona.id.replace("smoke_", "").replace("_", " ").title() or "Persona"
    )


def write_reader_transcript(
    run_dir: Path,
    scenario: Scenario,
    turns: list[dict],
) -> Path:
    """X1 — THE USER-READ PASS. Spoken text only, no state, no diagnostics.

    Codex read fifteen conversations without state and concluded closet reliability was
    unverifiable. That was correct FROM WHAT IT WAS GIVEN, and three of this round's P0
    items came from state it could not see by construction. The instinct was to hand the
    reviewer everything.

    That is the wrong fix, and CD's X1 says so: the WHOLE VALUE of a user-read is that it
    is not a state audit. A reviewer holding the item-state map stops asking "would this
    land on me" and starts asking "does this match the row", which is a different and
    already-covered question.

    So TWO artifacts, deliberately, and this is the half with less in it. `transcript.md`
    remains the state-annotated pass.
    """
    L = [f"# {scenario.id} — as a user would hear it", ""]
    L += [
        "_Spoken turns only. State, diagnostics and gate findings are deliberately",
        "",
    ]
    L += ["absent — see `transcript.md` for the truth layer._", "", "---", ""]
    for t in turns:
        if said := (t.get("user") or "").strip():
            L += [f"**You:** {said}", ""]
        if eura := (t.get("eura") or "").strip():
            L += [f"**Eura:** {eura}", ""]
    out = run_dir / "reader.md"
    out.write_text("\n".join(L), encoding="utf-8")
    return out


def write_transcript(
    run_dir: Path,
    scenario: Scenario,
    turns: list[dict],
    final_state: dict | None,
    meta: dict[str, Any],
) -> Path:
    name = _persona_display_name(scenario)
    total_ms = sum(t.get("latency_ms") or 0 for t in turns)

    L: list[str] = [
        f"# Harness Run: {scenario.id}",
        "",
        f"- **Scenario:** `{scenario.id}`",
        f"- **Persona:** `{scenario.persona.id}`",
        f"- **User ID:** `{meta.get('user_id')}`",
        f"- **Started:** {meta.get('started_at')}",
        f"- **Turns:** {len(turns)}",
        f"- **Eura coaching latency (sum):** {total_ms / 1000:.1f}s",
        f"- **Wall time:** {meta.get('wall_seconds', 0):.1f}s"
        + (
            f" (MCP cold start {meta['cold_start_seconds']:.1f}s)"
            if meta.get("cold_start_seconds")
            else ""
        ),
        f"- **Model routing:** persona={meta.get('persona_model')}, coaching=see per-turn",
        f"- **Run config:** disable_knowledge={scenario.disable_knowledge}, "
        f"shop={scenario.shop}, modality={scenario.modality}",
        "",
    ]

    if scenario.scenario_dict:
        L += ["## Scenario setup", ""]
        for k, v in scenario.scenario_dict.items():
            L.append(f"- **{k}:** {v}")
        L.append("")

    if scenario.success_criteria:
        L += ["## Success criteria (for grading — not evaluated by the harness)", ""]
        L += [f"- {c}" for c in scenario.success_criteria]
        L.append("")

    L += ["## Conversation", ""]
    for t in turns:
        L.append(f"### Turn {t['turn']}")
        L.append("")
        L.append(f"**{name}:** {t.get('persona_text', '')}")
        L.append("")
        L.append(f"**Eura:** {t.get('eura_response', '')}")
        L.append("")
        bl = t.get("build_loop") or {}
        sd = t.get("state_diff") or {}
        fsm = (sd.get("fsm") or {}) if isinstance(sd, dict) else {}
        bits = [
            f"intent: `{t.get('intent')}`",
            f"knowledge_count: `{t.get('knowledge_count')}`",
            f"latency: {(t.get('latency_ms') or 0) / 1000:.1f}s",
        ]
        if fsm.get("from") or fsm.get("to"):
            bits.append(f"fsm: `{fsm.get('from')}` → `{fsm.get('to')}`")
        if bl.get("proposed_items"):
            bits.append(f"proposed: `{bl['proposed_items']}`")
        if bl.get("asked_gap"):
            bits.append("asked_gap: `true`")
        if bl.get("capability_leak"):
            bits.append("⚠️ capability_leak: `true`")
        L.append("_" + " · ".join(bits) + "_")
        L.append("")

    L += ["## Final state snapshot", ""]
    if final_state:
        fsm_state = final_state.get("fsm") or final_state.get("fsm_state")
        if fsm_state:
            L.append(f"- **FSM:** `{fsm_state}`")
        sessions_added = sum(
            (t.get("state_diff") or {}).get("sessions_added") or 0 for t in turns
        )
        L.append(f"- **Sessions added across run:** {sessions_added}")
        kf = final_state.get("known_facts")
        if kf:
            L.append(
                f"- **Known facts (final):** `{json.dumps(kf, default=str)[:600]}`"
            )
        L.append("")
        L += [
            "<details><summary>Full final state</summary>",
            "",
            "```json",
            json.dumps(final_state, indent=2, default=str)[:8000],
            "```",
            "",
            "</details>",
            "",
        ]
    else:
        L.append("_(not captured — see errors below)_")
        L.append("")

    if meta.get("errors"):
        L += ["## Errors", ""]
        L += [f"- `{e}`" for e in meta["errors"]]
        L.append("")

    path = run_dir / "transcript.md"
    path.write_text("\n".join(L))
    return path


def write_raw_turns(
    run_dir: Path,
    scenario: Scenario,
    turns: list[dict],
    final_state: dict | None,
    meta: dict[str, Any],
) -> Path:
    doc = {
        "scenario_id": scenario.id,
        "persona_id": scenario.persona.id,
        "user_id": meta.get("user_id"),
        "started_at": meta.get("started_at"),
        "finished_at": meta.get("finished_at"),
        "wall_seconds": meta.get("wall_seconds"),
        "cold_start_seconds": meta.get("cold_start_seconds"),
        "run_config": {
            "max_turns": scenario.max_turns,
            "disable_knowledge": scenario.disable_knowledge,
            "shop": scenario.shop,
            "modality": scenario.modality,
            "persona_model": meta.get("persona_model"),
            "scenario_source": str(scenario.source_path)
            if scenario.source_path
            else None,
        },
        "scenario_setup": scenario.scenario_dict,
        "success_criteria": scenario.success_criteria,
        "turns": turns,
        "final_state": final_state,
        "errors": meta.get("errors") or [],
        "cleanup": meta.get("cleanup") or {},
    }
    path = run_dir / "raw_turns.json"
    # default=str: MCP payloads can contain datetimes/UUIDs that json can't encode
    # natively, and losing the whole artifact to a serialization error would be worse.
    path.write_text(json.dumps(doc, indent=2, default=str))
    return path
