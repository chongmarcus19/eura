"""Does the transcript ORDER change what distillation extracts? Measured on a real session.

    backend/.venv311/bin/python -m probes.distillation.ordering --session <uuid> --reps 3

`raw_session_logs.turn_number` is `len(conversation_history)`, and that list is capped at 5
(`session_state.py:890`), so every turn from the fifth on writes the same number. Distillation
reads `ORDER BY turn_number`, which makes the tail of every session longer than five turns come
back in whatever order Postgres feels like. This runs the SHIPPED prompt over both orderings of
the same rows and prints what each one yields.

Reads production rows and prints them. Nothing is written to the repo.
"""

from __future__ import annotations

import argparse
import asyncio
import os

import psycopg2
from psycopg2.extras import RealDictCursor

_FIELDS = ("items_worn", "taste_signals", "preference_facts", "life_facts", "decisions_made")


def _fetch(session_id: str, order: str) -> list[dict]:
    conn = psycopg2.connect(os.environ["DATABASE_URL"], cursor_factory=RealDictCursor)
    try:
        cur = conn.cursor()
        cur.execute(
            f"SELECT user_turn, eura_response FROM raw_session_logs WHERE session_id = %s ORDER BY {order}",  # noqa: S608 -- order is from a fixed map
            (session_id,),
        )
        return cur.fetchall()
    finally:
        conn.close()


def _transcript(rows) -> str:
    return "\n".join(f"User: {r['user_turn']}\nEura: {r['eura_response']}" for r in rows)


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--session", required=True)
    ap.add_argument("--reps", type=int, default=3)
    args = ap.parse_args()

    from services.llm import OpenAIClient
    from services.llm.model_router import get_model_for_task
    from services.memory.distillation_service import _DISTILLATION_SYSTEM_MSG

    llm, model = OpenAIClient(), get_model_for_task("memory_distillation")
    orders = {"shipped (turn_number)": "turn_number", "chronological": "timestamp, turn_number"}

    print(f"\nsession={args.session} model={model} reps={args.reps}\n")
    for label, order in orders.items():
        rows = _fetch(args.session, order)
        transcript = _transcript(rows)
        totals = {f: [] for f in _FIELDS}
        for _ in range(args.reps):
            summary = await llm.analyze_with_text_async(
                prompt=transcript,
                system_message=_DISTILLATION_SYSTEM_MSG,
                model=model,
                response_format={"type": "json_object"},
            )
            if not isinstance(summary, dict):
                continue
            for f in _FIELDS:
                totals[f].append(len(summary.get(f) or []))
            if not totals["items_worn"][:-1]:
                print(f"  {label}: first rep items_worn={summary.get('items_worn')}")
                print(f"  {label}: first rep occasion={summary.get('occasion')!r}")
        cells = "  ".join(f"{f}={min(v)}-{max(v)}" if v else f"{f}=ERR" for f, v in totals.items())
        print(f"{label:<24} turns={len(rows)}  {cells}\n")


if __name__ == "__main__":
    asyncio.run(main())
