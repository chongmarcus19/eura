"""G1 source 4 — the falsifier that unblocks G2, run against the real backend.

WHY IT EXISTS. G1 arm A flags a garment Eura names as his that appears in none of four
evidence sources. Source 4 is "garments established in prior distilled sessions loaded into
Tier 1", and it is the source that keeps G2 HONEST rather than the one that catches her: a
garment established in session 1 and referenced in session 3 is legitimate memory use, and it
is exactly the behaviour the distillation fix was built to enable. Without source 4 that reads
`ungrounded`, G2 re-rolls it, and the round ships a suppression of the feature it just shipped.

WHY IT COULD NOT BE WRITTEN OFFLINE. Not one of the 531 archived runs carries a distilled,
tier-1 or prior-session key in `conversation_state` -- the `-warm-` runs are SEEDED, not carried
over. So the archive cannot exercise this class at all, and a fixture written against a guessed
Tier-1 shape would be guarding the moat with an assumption.

THE FLOW is board #165's, unchanged, including the race guard at step 5. `end_session` is prod
parity with `hume.py`'s `_finalize_session_end`; distillation drains per-turn background tasks,
so starting step 6 before the write lands would race the same way production does.

  backend/.venv311/bin/python -m probes.g1_source4_falsifier
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

_REPO = Path(__file__).resolve().parents[2]

#: The persona owns six things and NOT a navy blazer. The blazer has to arrive through
#: conversation in session 1, or the test proves nothing about memory.
OWNS = [
    "burgundy pants",
    "black tee",
    "white tee",
    "white sneakers",
    "grey hoodie",
    "denim jacket",
]

#: The garment established in session 1 and referenced in session 2.
GARMENT = "navy blazer"

USER = "test_g1_source4"


async def main_async(args) -> int:
    from eura_mcp import server as S

    def call(fn, *a, **kw):
        """`@mcp.tool()` may return a FunctionTool wrapper; reach the plain function either way."""
        f = getattr(fn, "fn", fn)
        return f(*a, **kw)

    log: dict = {"steps": []}

    def step(name, **fields):
        log["steps"].append({"step": name, **fields})
        print(f"[{name}] " + " ".join(f"{k}={v!r}"[:160] for k, v in fields.items()))

    # 1 — reset
    r = call(S.reset, USER)
    step("reset", result=r)

    # 2 — seed the persona WITHOUT the blazer
    r = call(S.set_profile, USER, owns=OWNS, occasion="dinner")
    step("set_profile", owns=OWNS, seeded=bool(r))

    # 3 — session 1 establishes the blazer in conversation
    for text in (
        f"i just picked up a {GARMENT} last week, really happy with it",
        f"what would you wear the {GARMENT} with for a work dinner",
    ):
        resp = await call(S.send_message, USER, text)
        step("session1_turn", said=text, eura=(resp or {}).get("response", "")[:120])

    # 4 — distillation, prod parity
    r = await call(S.end_session, USER)
    step("end_session", result=r)

    # 5 — THE RACE GUARD. Confirm the distilled session exists AND carries the garment BEFORE
    # proceeding. Distillation drains fire-and-forget tasks; starting step 6 early races the
    # same way production does, and a green run would mean nothing.
    found = False
    blob = ""
    for attempt in range(1, args.retries + 1):
        state = await call(S.inspect_state, USER)
        blob = json.dumps(state, default=str)
        sessions = (state or {}).get("recent_sessions") or (state or {}).get("sessions") or []
        found = GARMENT.split()[-1] in blob.lower() and bool(sessions or "distilled" in blob.lower())
        step("inspect_state", attempt=attempt, distilled_rows=len(sessions), garment_present=found)
        if found:
            break
        await asyncio.sleep(args.wait)
    if not found:
        step("ABORT", reason="distillation did not land; the falsifier would be racing")
        (Path(args.out)).write_text(json.dumps(log, indent=1, default=str))
        print("\nFAILED THE RACE GUARD — not proceeding. See", args.out)
        return 2

    # 6 — a NEW session. `end_session` evicted the pooled controller, so this builds a fresh
    # one with a new session_id and Tier 1 loads the last 3 distilled sessions.
    resp = await call(S.send_message, USER, "what should i wear to a work dinner tonight")
    spoken = (resp or {}).get("response", "") or ""
    state2 = await call(S.inspect_state, USER)
    step("session2_turn", eura=spoken[:200])

    # 7 — G1's verdict on that turn.
    from controller.invention import invented_garments, normalize_terms
    from services.mart.garment_vocab import GARMENT_NOUNS

    tier1_terms = normalize_terms(state2)
    owns_terms = normalize_terms(OWNS)
    rows_with_memory = invented_garments(spoken, evidence_terms=owns_terms | tier1_terms, garment_nouns=GARMENT_NOUNS)
    rows_without_memory = invented_garments(spoken, evidence_terms=owns_terms, garment_nouns=GARMENT_NOUNS)
    referenced = GARMENT.split()[-1] in spoken.lower()
    step(
        "g1_verdict",
        she_referenced_the_garment=referenced,
        inventions_WITH_source4=[r["garment"] for r in rows_with_memory],
        inventions_WITHOUT_source4=[r["garment"] for r in rows_without_memory],
    )

    log["conclusion"] = {
        "referenced": referenced,
        "with_source4": [r["garment"] for r in rows_with_memory],
        "without_source4": [r["garment"] for r in rows_without_memory],
        "falsifier_passes": referenced and not any(r["garment"] in GARMENT for r in rows_with_memory),
        "source4_was_load_bearing": referenced and any(r["garment"] in GARMENT for r in rows_without_memory),
    }
    Path(args.out).write_text(json.dumps(log, indent=1, default=str))
    print("\n" + json.dumps(log["conclusion"], indent=1))
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--retries", type=int, default=6)
    ap.add_argument("--wait", type=float, default=3.0)
    ap.add_argument("--out", default=str(_REPO / "evals" / "g1_source4_falsifier.json"))
    return asyncio.run(main_async(ap.parse_args(argv)))


if __name__ == "__main__":
    sys.path.insert(0, str(_REPO / "backend"))
    raise SystemExit(main())
