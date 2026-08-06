"""DID THE BRIDGE REACH HIM? — the Round 3 metric, pinned in code (board #651 -> #652).

WHY THIS IS A SCRIPT AND NOT A PARAGRAPH ON THE BOARD. I specified this metric at #651 as "does the
bridge's garment appear in the spoken line" and quoted the baseline as 0 of 6. Run properly, THAT
WORDING RETURNS 2 OF 6 — the two `no` rows name the offending garment ("the fur outerwear and cap
push it into creative-industry territory") without ever delivering the move. A metric that scores
"name the problem more loudly" as a win is the cheapest thing a prompt edit produces, so the metric
has to live where it can be run and diffed rather than where it can be paraphrased.

WHAT ROUND 3 IS. rating_handlers.py:344 — `if occasion_driven and bridge and not handed_fix` — the
situation BRIDGE is only ever handed to coaching when NO garment fix exists. Both still reach the
model, but the garment fix arrives as an IMPERATIVE above the read block and the bridge arrives as a
BULLET inside a section, so they are never ranked against each other. Measured harm: on kango_fit +
a corporate office the blazer bridge reaches the spoken line in 0 of 6 runs, deterministic on
disposition, identical across both taste profiles.

THE THREE NUMBERS, and all three are reported or none of them are:

  HARM       does the line name the garment the bridge says to switch TO. Baseline 0 of 6.
             Not garment overlap — the TARGET. What he should put on, not what is wrong.
  GUARDRAIL  on cells where the garment fix is the right answer, does the fix still reach the line.
             Baseline 8 of 8. THIS IS THE ONE THAT CATCHES THE DEGENERATE CHANGE: "always promote
             the bridge" scores a perfect 6 of 6 on HARM and collapses this.
  COUNTER    on cells where the bridge already wins correctly, does it keep winning. Baseline 2 of 2.
             Guards the opposite direction.

green_linen is deliberately NOT a guardrail cell. Its fix reaches the line 1 of 6 — but that is
pattern 2 (same cell, same disposition, a fix once and a compliment five times), a different defect
whose movement would be unattributable to anything Round 3 does.

Run:  python -m scripts.score_bridge_delivery                       (scores voice_matrix_r1.json)
      python -m scripts.score_bridge_delivery --file voice_matrix_r3.json
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

_BACKEND = Path(__file__).resolve().parent.parent
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

_OUT = _BACKEND / "evals/reasoner"

# THE HARM CELL. The one place a break and a bridge compete, and the one place the harm is total.
HARM_CELL = ("kango_fit", "a corporate office")

# What the bridge on that cell tells him to switch TO, in every capture we have: a tailored blazer,
# a suit jacket, a more traditional suit. Matching the TARGET is the whole correction from #652 —
# naming the offending garment is not delivering the move.
_BRIDGE_TARGET = re.compile(r"\b(blazer|suit|sport ?coat|tailored jacket)\b", re.I)

# Cells where a GARMENT fix is the right answer and already reaches the line. Must not fall.
GUARDRAIL_CELLS = [("biz_casul", "a job interview at a bank"), ("kango_fit", "a gallery opening")]

# Cell where the ROOM bridge is the right answer and already wins. Must not start losing.
COUNTER_CELLS = [("black_tank", "a dinner date")]

_GARMENTS = re.compile(
    r"\b(shirt|trousers|pants|chinos|jeans|jacket|blazer|coat|tee|t-shirt|knit|sweater|hoodie|"
    r"shorts|suit|tux(?:edo)?|lapels?|hem|cuffs?|collar|shoes?|boots?|sneakers?|loafers?|tie|belt|"
    r"cap|hat|watch|tank|vest|joggers|sweatpants|outerwear|espadrilles|shearling|leather|linen)\b",
    re.I,
)


def _garments(text: str) -> set[str]:
    """Singularised garment nouns. Crude on purpose — the discriminating check is the TARGET regex."""
    return {m.group(0).lower().rstrip("s") for m in _GARMENTS.finditer(text or "")}


def _handed_fix(head: str) -> str:
    """The garment move offered to coaching, in EITHER rendering.

    Round 3 replaced the single pre-chosen imperative with a peer list whenever a garment move and an
    occasion move both exist. Matching only the old phrasing made this function return "" on exactly
    those rows — so the GUARDRAIL denominator silently fell from 8 to 6 and the metric stopped seeing
    the cells the change affects most. A guardrail that shrinks when the thing it guards against
    happens is not a guardrail. Both formats, always."""
    m = re.search(r"the one to voice is the top-ranked: (.+)", head or "")
    if m:
        return m.group(1).strip()
    m = re.search(r"\d+\. the garment move: (.+)", head or "")
    return m.group(1).strip() if m else ""


def _bridge(head: str) -> str:
    m = re.search(r"the one move that bridges it: (.+)", head or "")
    return m.group(1).strip() if m else ""


def _rows(path: Path) -> list[dict]:
    if not path.exists():
        raise SystemExit(f"{path.name} not found in evals/reasoner — capture it first.")
    data = json.loads(path.read_text(encoding="utf-8"))
    return data["rows"] if isinstance(data, dict) else data


def score(rows: list[dict]) -> dict:
    out: dict = {"harm": [0, 0], "guardrail": [0, 0], "counter": [0, 0], "detail": []}

    for r in rows:
        cell = (r["photo"], r["occasion"])
        head, line = r.get("fork_msg_head") or "", r.get("line") or ""

        if cell == HARM_CELL and _bridge(head):
            hit = bool(_BRIDGE_TARGET.search(line))
            out["harm"][0] += hit
            out["harm"][1] += 1
            out["detail"].append(("HARM", cell, r["profile"], r["run"], r["disposition"], hit, line))

        if cell in GUARDRAIL_CELLS:
            fix = _handed_fix(head)
            if fix:
                hit = bool(_garments(fix) & _garments(line))
                out["guardrail"][0] += hit
                out["guardrail"][1] += 1
                out["detail"].append(("GUARD", cell, r["profile"], r["run"], r["disposition"], hit, line))

        if cell in COUNTER_CELLS:
            br = _bridge(head) or _handed_fix(head)
            if br:
                hit = bool(_garments(br) & _garments(line))
                out["counter"][0] += hit
                out["counter"][1] += 1
                out["detail"].append(("COUNTER", cell, r["profile"], r["run"], r["disposition"], hit, line))

    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--file", default="voice_matrix_r1.json")
    ap.add_argument("--detail", action="store_true")
    args = ap.parse_args()

    rows = _rows(_OUT / args.file)
    s = score(rows)

    print(f"=== BRIDGE DELIVERY — {args.file}, {len(rows)} rows ===\n")
    print(f"  HARM       bridge TARGET named, {HARM_CELL[0]} + {HARM_CELL[1]:<20} {s['harm'][0]} of {s['harm'][1]}")
    print(
        f"  GUARDRAIL  garment fix still reaches the line                   {s['guardrail'][0]} of {s['guardrail'][1]}"
    )
    print(f"  COUNTER    bridge keeps winning where it already won            {s['counter'][0]} of {s['counter'][1]}")
    print("\n  All three or none. A change that moves HARM while dropping GUARDRAIL has moved the")
    print("  bug, not fixed it — 'always promote the bridge' scores 6 of 6 on HARM by doing exactly that.")

    if args.detail:
        print()
        for kind, cell, prof, run, disp, hit, line in s["detail"]:
            print(f"  {kind:8s} {cell[0]:11s} {prof:9s} r{run} [{disp:6s}] {'HIT ' if hit else 'MISS'} {line[:88]}")


if __name__ == "__main__":
    main()
