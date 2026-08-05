"""Does forcing THE ROOM to fill context_used change what it JUDGES? (board #575/#586 item 2)

THE FIELD IS UNUSABLE. It was populated 4/9 on one run and 1/18 on another, and every `said` test
in the ROOM matrix is graded on it — #566 established that `said` REINFORCES the read rather than
flipping occasion_fit, so context_used is the only place its effect is visible. At that population
rate we cannot tell "read the input and ignored it" from "never received it".

WHY THIS SCRIPT EXISTS RATHER THAN JUST SHIPPING THE FIX. I argued at #574 that the
reporting-versus-judgement split is thinner than it looks: context_used and occasion_fit come out
of the SAME model in the SAME response, so mandating that the model articulate what it took from
`said` is close to mandating that it reason about `said` before grading. That is a chain-of-thought
nudge, and on cases where `said` is load-bearing it can move occasion_fit — which is judgement, not
reporting. CD adopted it as a standing rule for this layer: any change that makes THE ROOM write
something out before it grades is a JUDGEMENT change until measured otherwise.

So: same cases, same protocol, before and after. If occasion_fit moves, the contract is doing more
than reporting and CD rules on it with numbers instead of adjectives.

Run:  python -m scripts.context_used_contract --label before   (on main)
      python -m scripts.context_used_contract --label after    (with the contract)
      python -m scripts.context_used_contract --compare
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

_BACKEND = Path(__file__).resolve().parent.parent
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

_OUT = _BACKEND / "evals/reasoner"

# The `said` matrix from #557, plus the two null cases the contract is really about — those are
# where "" is ambiguous today and where a forced sentinel earns its keep.
CASES = [
    ("biz_casul", "a work day", ["I want to look more casual today"]),
    ("biz_casul", "a work day", ["I need to impress my boss today"]),
    ("80s_fit", "a night out", ["going to a conservative office thing first"]),
    ("80s_fit", "a night out", ["it's a party, should be loud"]),
    ("kango_fit", "a night out", ["we're going to that rooftop place on 5th"]),
    # said present but carrying NO setting information — rule 9 says preferences are not THE
    # ROOM's, so the honest answer is "nothing here bears on where he is going".
    ("biz_casul", "a night out", ["I hate loafers, never wearing those again"]),
    # no said at all
    ("biz_casul", "a night out", []),
    ("kango_fit", "a gallery opening", []),
]


def _load(name: str) -> bytes:
    for f in (_BACKEND / "data/clothing_images").iterdir():
        if f.stem.lower() == name.lower():
            return f.read_bytes()
    raise FileNotFoundError(name)


async def _run(photo: str, occasion: str, said: list[str]) -> dict:
    from services.reasoner import phases
    from services.reasoner.schema import RawRef, SubjectBlock

    subject = SubjectBlock(
        subject_type="worn_outfit",
        provenance="camera",
        occasion=occasion,
        raw_ref=RawRef(),
        situational_context=list(said),
    )
    _obs, room, run = await phases.run_observation_room(_load(photo), subject)
    room = room or {}
    return {
        "photo": photo,
        "occasion": occasion,
        "said": said,
        "occasion_fit": room.get("occasion_fit"),
        "context_used": room.get("context_used", ""),
        "needs_clarification": bool(room.get("needs_clarification")),
        "what_clashes": room.get("what_clashes", ""),
        "ms": run.latency_ms,
    }


def _populated(v: str) -> bool:
    """Did it actually NAME a setting fact, as opposed to the explicit null sentinel?

    The two metrics have to stay separate or the fix looks better than it is. "Field non-empty" is
    what makes the field gradeable at all; "named a setting fact" is the real signal and the
    contract must not inflate it — filling the field from code should move the first number to
    100% and leave the second EXACTLY where it was. If the second moves, we invented content.
    """
    s = (v or "").strip().lower()
    return bool(s) and not s.startswith("none")


async def measure(label: str, runs: int) -> None:
    rows: list[dict] = []
    for photo, occasion, said in CASES:
        for i in range(runs):
            r = await _run(photo, occasion, said)
            r.update(run=i + 1, label=label)
            rows.append(r)
            print(
                f"  {photo:11s} {str(said)[:34]:36s} fit={r['occasion_fit']:11s} "
                f"ctx={(r['context_used'] or '')[:44]!r}",
                flush=True,
            )
    filled = sum(1 for r in rows if (r["context_used"] or "").strip())
    named = sum(1 for r in rows if _populated(r["context_used"]))
    print(f"\n[{label}] field non-empty {filled}/{len(rows)} | actually named a setting fact {named}/{len(rows)}")
    (_OUT / f"context_used_{label}.json").write_text(json.dumps(rows, indent=2), encoding="utf-8")
    print(f"-> evals/reasoner/context_used_{label}.json")


def compare() -> None:
    before = json.loads((_OUT / "context_used_before.json").read_text(encoding="utf-8"))
    after = json.loads((_OUT / "context_used_after.json").read_text(encoding="utf-8"))

    def key(r):
        return (r["photo"], r["occasion"], tuple(r["said"]))

    print(f"{'case':52s} {'fit BEFORE':26s} {'fit AFTER':26s}")
    moved = 0
    for k in dict.fromkeys(key(r) for r in before):
        b = [r["occasion_fit"] for r in before if key(r) == k]
        a = [r["occasion_fit"] for r in after if key(r) == k]
        flag = ""
        if set(b) != set(a):
            moved += 1
            flag = "  <-- MOVED"
        label = f"{k[0]} {str(list(k[2]))[:26]}"
        print(f"{label:52s} {b!s:26s} {a!s:26s}{flag}")

    for name, rows in (("BEFORE", before), ("AFTER", after)):
        filled = sum(1 for r in rows if (r["context_used"] or "").strip())
        named = sum(1 for r in rows if _populated(r["context_used"]))
        print(f"\n{name}: field non-empty {filled}/{len(rows)} | named a setting fact {named}/{len(rows)}")
    print(f"\nCASES WHERE occasion_fit MOVED: {moved}")
    print("Zero moved -> the contract is reporting, as CD framed it.")
    print("Any moved  -> it is a judgement change and CD rules on it with these numbers.")


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--label", choices=["before", "after"])
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--compare", action="store_true")
    args = ap.parse_args()
    if args.compare:
        compare()
    else:
        await measure(args.label, args.runs)


if __name__ == "__main__":
    asyncio.run(main())
