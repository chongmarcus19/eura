"""Harness orchestrator — drives one scenario end to end.

    python -m harness.orchestrator harness/scenarios/smoke_first_date.yaml

Sequencing rules encoded here, from the MCP's own source/docstrings:
  - reset() before AND after: sticky per-user state (shop gate, phone attach,
    pending CV read) survives between runs and is only cleared by reset.
  - end_session() before the final reset: the pooled controller holds ONE fixed
    session_id and distill uses ON CONFLICT DO NOTHING, so without eviction only
    the first session of a multi-session arc ever distils.
  - Persona text is LLM-generated per turn, so no two turns repeat a literal
    string. The controller caches responses by transcript, and a repeat would
    null out the knowledge diagnostics as a cache artifact.
"""
from __future__ import annotations

import argparse
import asyncio
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from .mcp_client import MCPClient, MCPToolError
from .persona_prompt import build_persona_prompt, build_turn_instruction
from .scenario import Scenario, ScenarioError, load_scenario
from .transcript import create_run_dir, write_raw_turns, write_transcript
from .vllm_client import VLLMClient, VLLMError


def _log(msg: str) -> None:
    print(msg, flush=True)


def _mark_active() -> None:
    """Reset the auto-shutdown idle countdown. Never fatal."""
    try:
        from .auto_shutdown import mark_active

        mark_active()
    except Exception:  # noqa: BLE001 — a watchdog touch must not break a run
        pass


def _publish_to_drive(run_dir: Path, scenario_id: str) -> tuple[str | None, str | None]:
    """Upload artifacts and append the run index.

    Returns (drive_url, note). Never raises: the artifacts are already on disk,
    and losing a completed run to a Drive outage would be the worse failure.
    """
    from .drive_uploader import DriveNotConfigured, DriveUploadError, append_run_index, upload_run

    drive_url: str | None = None
    note: str | None = None
    try:
        result = upload_run(run_dir=run_dir, scenario_id=scenario_id)
        drive_url = result.folder_url
        _log(f"uploaded to Drive : {drive_url} ({', '.join(result.uploaded)})")
    except DriveNotConfigured as e:
        note = f"drive skipped: {e}"
        _log(f"drive upload      : SKIPPED — {e}")
    except DriveUploadError as e:
        note = f"drive failed: {e}"
        _log(f"drive upload      : FAILED — {e}")
        _log(f"                    artifacts remain on disk at {run_dir}")
    except Exception as e:  # noqa: BLE001
        note = f"drive error: {type(e).__name__}: {e}"
        _log(f"drive upload      : ERROR — {note}")

    try:
        idx = append_run_index(run_dir, scenario_id, drive_url, extra={"note": note} if note else None)
        _log(f"run index         : {idx}")
    except Exception as e:  # noqa: BLE001
        _log(f"run index         : FAILED — {e}")

    return drive_url, note


async def run_scenario(scenario_path: Path, keep_user: bool = False) -> Path:
    scenario: Scenario = load_scenario(scenario_path)

    started = datetime.now(timezone.utc)
    t0 = time.monotonic()
    # uuid5-derived DB row is keyed off this slug, so it must be unique per run
    # or two runs collide on one row.
    user_id = f"test_harness_{scenario.id}_{int(started.timestamp())}"
    run_dir = create_run_dir(scenario.id, started)

    _log(f"scenario   : {scenario.id}  (persona={scenario.persona.id})")
    _log(f"user_id    : {user_id}")
    _log(f"run_dir    : {run_dir}")

    mcp = MCPClient()
    vllm = VLLMClient()
    turns: list[dict] = []
    final_state: dict | None = None
    errors: list[str] = []
    cleanup: dict = {}
    cold_start = None

    if not await vllm.health():
        raise VLLMError("vLLM is not healthy on 127.0.0.1:8001 — check `systemctl status vllm-qwen3`")

    _mark_active()

    try:
        _log("spawning MCP (cold start loads FASHN + FashionCLIP, ~30-60s)...")
        cs0 = time.monotonic()
        tool_names = await mcp.spawn()
        cold_start = time.monotonic() - cs0
        _log(f"  MCP ready in {cold_start:.1f}s — {len(tool_names)} tools")

        # Clean slate: clears DB rows AND sticky in-memory state.
        await mcp.reset(user_id)
        await mcp.set_profile(user_id, scenario.persona.to_mcp_dict())
        _log("  profile seeded")

        if scenario.scenario_dict:
            await mcp.set_scenario(user_id, scenario.scenario_dict)
            _log(f"  scenario set: {scenario.scenario_dict}")

        if scenario.camera:
            await mcp.set_camera(user_id, **scenario.camera)
            _log(f"  camera set: {scenario.camera}")

        persona_system = build_persona_prompt(scenario.persona, scenario.scenario_dict)
        (run_dir / "persona_system_prompt.txt").write_text(persona_system)

        conversation: list[dict] = []
        seeds = scenario.seed_turns[: scenario.max_turns]

        for turn_num, seed in enumerate(seeds, start=1):
            persona_msg = await vllm.generate(
                messages=[
                    {"role": "system", "content": persona_system},
                    *conversation,
                    {"role": "user", "content": build_turn_instruction(seed)},
                ],
                max_tokens=200,
                temperature=0.8,
            )
            conversation.append({"role": "assistant", "content": persona_msg})

            response = await mcp.send_message(
                user_id,
                persona_msg,
                modality=scenario.modality,
                disable_knowledge=scenario.disable_knowledge,
                shop=scenario.shop,
            )
            eura_reply = response.get("response") or ""
            # Eura's reply is the *user* role from the persona LLM's point of view.
            conversation.append({"role": "user", "content": eura_reply})

            turns.append(
                {
                    "turn": turn_num,
                    "seed": seed,
                    "persona_text": persona_msg,
                    "eura_response": eura_reply,
                    "intent": response.get("intent"),
                    "knowledge_count": response.get("knowledge_count"),
                    "knowledge_fired": response.get("knowledge_fired"),
                    "build_loop": response.get("build_loop"),
                    "state_diff": response.get("state_diff"),
                    "latency_ms": response.get("latency_ms"),
                    "raw": response,
                }
            )
            # Keep the idle watchdog from firing mid-run on a long scenario.
            _mark_active()
            _log(
                f"  turn {turn_num}: {persona_msg[:60]!r}... -> "
                f"{eura_reply[:60]!r}...  [{response.get('intent')}, "
                f"{(response.get('latency_ms') or 0)/1000:.1f}s]"
            )

        final_state = await mcp.inspect_state(user_id)
        _log("  final state captured")

    except (MCPToolError, VLLMError) as e:
        errors.append(f"{type(e).__name__}: {e}")
        _log(f"ERROR: {e}")
    except Exception as e:  # noqa: BLE001 - artifacts must still be written
        errors.append(f"{type(e).__name__}: {e}")
        _log(f"UNEXPECTED ERROR: {type(e).__name__}: {e}")
    finally:
        # end_session BEFORE reset: distils the session and evicts the pooled
        # controller so a subsequent session gets a fresh session_id.
        try:
            cleanup["end_session"] = await mcp.end_session(user_id)
        except Exception as e:  # noqa: BLE001
            cleanup["end_session_error"] = str(e)
        if keep_user:
            cleanup["reset"] = "skipped (--keep-user)"
        else:
            try:
                cleanup["reset"] = await mcp.reset(user_id)
            except Exception as e:  # noqa: BLE001
                cleanup["reset_error"] = str(e)
        try:
            await mcp.close()
        except Exception as e:  # noqa: BLE001
            cleanup["close_error"] = str(e)

    finished = datetime.now(timezone.utc)
    meta = {
        "user_id": user_id,
        "started_at": started.isoformat(),
        "finished_at": finished.isoformat(),
        "wall_seconds": time.monotonic() - t0,
        "cold_start_seconds": cold_start,
        "persona_model": vllm.model,
        "errors": errors,
        "cleanup": cleanup,
    }

    tp = write_transcript(run_dir, scenario, turns, final_state, meta)
    jp = write_raw_turns(run_dir, scenario, turns, final_state, meta)

    drive_url, drive_note = _publish_to_drive(run_dir, scenario.id)
    if drive_url or drive_note:
        meta["drive_url"] = drive_url
        meta["drive_note"] = drive_note
        # Rewrite raw_turns.json so the Drive pointer is inside the artifact too.
        write_raw_turns(run_dir, scenario, turns, final_state, meta)

    _mark_active()

    _log(f"\nturns completed : {len(turns)}")
    _log(f"wall time       : {meta['wall_seconds']:.1f}s")
    _log(f"cleanup         : {cleanup}")
    if errors:
        _log(f"errors          : {errors}")
    _log(f"transcript      : {tp}")
    _log(f"raw turns       : {jp}")
    return run_dir


def main() -> int:
    ap = argparse.ArgumentParser(description="Run one Eura harness scenario.")
    ap.add_argument("scenario", type=Path, help="path to a scenario YAML")
    ap.add_argument(
        "--keep-user",
        action="store_true",
        help="skip the final reset so the seeded test user can be inspected",
    )
    args = ap.parse_args()

    try:
        asyncio.run(run_scenario(args.scenario, keep_user=args.keep_user))
    except ScenarioError as e:
        print(f"Invalid scenario: {e}", file=sys.stderr)
        return 2
    except VLLMError as e:
        print(f"vLLM unavailable: {e}", file=sys.stderr)
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
