"""What does the SHIPPED distillation prompt extract? Measured, per field, per fixture.

Imports `_DISTILLATION_SYSTEM_MSG` from the service rather than copying it, so this can never
measure a prompt that is not the one running in production. Pass `--prompt-module` to measure a
candidate instead.

    backend/.venv311/bin/python -m probes.distillation.measure --reps 3

Costs about a cent a rep across six fixtures (gpt-4o-mini). Writes JSON to
`probes/distillation/out/` so a before/after is a diff rather than a memory.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import time
from importlib import import_module
from pathlib import Path

from probes.distillation.fixtures import FIXTURES

_FIELDS = ("items_worn", "taste_signals", "preference_facts", "life_facts")
_OUT = Path(__file__).parent / "out"


def _identity_facts(summary: dict) -> dict:
    ident = summary.get("identity_facts") or {}
    return ident if isinstance(ident, dict) else {}


def _non_null_identity(summary: dict) -> int:
    """THE NUMBER PRODUCTION SHOULD HAVE LOGGED. `identity_keys=6` in the 18:58 line is
    `len(identity_facts)`, and the prompt's identity block has exactly six keys -- so a model
    returning the whole skeleton with every value null logs as six extracted facts. This counts
    the values that would actually survive `_merge_identity_facts`."""
    return sum(1 for v in _identity_facts(summary).values() if v not in (None, "", [], {}))


async def _run_one(llm, model, system_msg, transcript: str) -> dict:
    """Runs the shipped path, INCLUDING the grounding backstop. Measuring the raw model output
    would report a fabrication the service drops before it writes."""
    from services.memory.distillation_service import _ground_user_claims

    summary = await llm.analyze_with_text_async(
        prompt=transcript,
        system_message=system_msg,
        model=model,
        response_format={"type": "json_object"},
    )
    return _ground_user_claims(summary, transcript) if isinstance(summary, dict) else summary


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--reps", type=int, default=3)
    ap.add_argument(
        "--prompt-module",
        default="services.memory.distillation_service",
        help="module exporting _DISTILLATION_SYSTEM_MSG",
    )
    ap.add_argument("--label", default="baseline")
    ap.add_argument("--only", default="", help="comma-separated fixture names")
    args = ap.parse_args()

    system_msg = import_module(args.prompt_module)._DISTILLATION_SYSTEM_MSG
    from services.llm import OpenAIClient
    from services.llm.model_router import get_model_for_task

    llm = OpenAIClient()
    model = get_model_for_task("memory_distillation")
    wanted = [f.strip() for f in args.only.split(",") if f.strip()] or list(FIXTURES)

    rows, t0 = [], time.monotonic()
    for name in wanted:
        transcript, expected, note = FIXTURES[name]
        for rep in range(args.reps):
            summary = await _run_one(llm, model, system_msg, transcript)
            if not isinstance(summary, dict):
                rows.append({"fixture": name, "rep": rep, "error": f"non-dict {type(summary)}"})
                continue
            got = {f: len(summary.get(f) or []) for f in _FIELDS}
            rows.append(
                {
                    "fixture": name,
                    "rep": rep,
                    "note": note,
                    "expected": expected,
                    "got": got,
                    "identity_keys_as_logged": len(_identity_facts(summary)),
                    "identity_facts_non_null": _non_null_identity(summary),
                    "finish_reason": summary.get("_finish_reason"),
                    "items_worn": summary.get("items_worn"),
                    "preference_facts": summary.get("preference_facts"),
                    "taste_signals": summary.get("taste_signals"),
                    "life_facts": summary.get("life_facts"),
                    "decisions_made": summary.get("decisions_made"),
                    "occasion": summary.get("occasion"),
                }
            )

    _OUT.mkdir(exist_ok=True)
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    path = _OUT / f"{args.label}_{stamp}.json"
    path.write_text(json.dumps({"model": model, "prompt_module": args.prompt_module, "rows": rows}, indent=1))

    print(f"\n{args.label} | {model} | reps={args.reps} | {time.monotonic() - t0:.0f}s | {path.name}\n")
    hdr = f"{'fixture':<20}" + "".join(f"{f[:12]:>14}" for f in _FIELDS) + f"{'ident(log/real)':>18}"
    print(hdr)
    print("-" * len(hdr))
    for name in wanted:
        got = [r for r in rows if r["fixture"] == name and "got" in r]
        if not got:
            print(f"{name:<20} ALL REPS ERRORED")
            continue
        exp = got[0]["expected"]
        cells = ""
        for f in _FIELDS:
            vals = [r["got"][f] for r in got]
            lo, hi = min(vals), max(vals)
            span = f"{lo}" if lo == hi else f"{lo}-{hi}"
            cells += f"{span + '/' + str(exp[f]):>14}"
        ilog = max(r["identity_keys_as_logged"] for r in got)
        ireal = max(r["identity_facts_non_null"] for r in got)
        print(f"{name:<20}{cells}{f'{ilog}/{ireal}':>18}")
    print("\ncells are got/expected across reps. ident is len(identity_facts)/non-null values.")


if __name__ == "__main__":
    asyncio.run(main())
