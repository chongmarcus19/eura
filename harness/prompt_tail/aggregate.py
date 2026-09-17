#!/usr/bin/env python
"""Pool the two arms' scorecards into the plan's §5 instrument table.

The verdict is a DELTA, not a level. Per-pack numbers move run to run (the
replication here is 31 different scenarios, not repeats of one), so only the
pooled rows are read as signal — and the question they answer is narrow: did any
rule change weight? A row that moves outside run-to-run noise means it did.
"""

import json, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DENSITY_CLASSES = ("coaching", "knowledge", "greeting", "commerce")


def load(arm: str) -> dict[str, dict]:
    out = {}
    for d in sorted((ROOT / f"runs_{arm}").glob("*/scorecard.json")):
        out[d.parent.name] = json.loads(d.read_text())
    return out


def pool(cards: dict[str, dict]) -> dict:
    n = len(cards)
    breaches = measured = 0
    for c in cards.values():
        for cls in DENSITY_CLASSES:
            v = (c.get("hard_cap") or {}).get(cls) or {}
            if v.get("verdict") in ("PASS", "BREACH"):
                measured += 1
                breaches += v["verdict"] == "BREACH"

    def s(path, default=0):
        tot = 0
        for c in cards.values():
            cur = c
            for k in path.split("/"):
                cur = (cur or {}).get(k) if isinstance(cur, dict) else None
            if isinstance(cur, list):
                cur = len(cur)
            tot += cur or default
        return tot

    spoken = s("spoken_turns_measured")
    return {
        "packs": n,
        "gate passes": sum(c.get("gate") == "PASS" for c in cards.values()),
        "density breaches": breaches,
        "density (class,pack) measured": measured,
        "over-cap turns": s("over_cap_turns"),
        "spoken turns": spoken,
        "phantom ownership": s("phantom_ownership"),
        "repeated lines": s("repeated_lines"),
        "camera invites": s("camera_invites"),
        "accessory beat: required": s("accessory_registers/required_correction"),
        "accessory beat: optional": s("accessory_registers/optional_add"),
        "accessory no-change contradictions": s(
            "accessory_registers/no_change_contradictions"
        ),
        "closing turns": s("closings/closing_turns"),
        "addressee leaks": s("addressing/leaked_turns"),
        "ungrounded phrases": s("ungrounded_phrases"),
        "invented garments (arm A)": s("invention/arm_a_invented_garments"),
        "garments named": s("invention/arm_a_denominator_named_garments"),
        "false sensory": s("image_consumption/false_sensory_claims"),
        "false affirmation": s("image_consumption/false_affirmation_claims"),
        "infra fallbacks": s("infra_fallback_rate/turns"),
        "schema failures": s("schema_failure_count"),
    }


def contaminated(card: dict) -> int:
    """Turns the model never wrote.

    `_execute_handler` timed out and shipped "that's taking longer than expected", or
    another canned infra line reached the user. The handoff's own trap note: grep a wave
    for this before trusting it, because a contaminated turn looks exactly like a model
    defect in the scorecard. Excluding the PACK, not the turn, because a timeout early in
    a pack changes every turn after it — the user's next scripted line answers something
    Eura never said.
    """
    return ((card.get("infra_fallback_rate") or {}).get("turns")) or 0


def main() -> int:
    import os

    A = os.environ.get("ARM_A", "before")
    B = os.environ.get("ARM_B", "after")
    before, after = load(A), load(B)
    print(f"comparing  A={A}  ->  B={B}\n")
    common = sorted(set(before) & set(after))
    if not common:
        print("no overlapping packs yet")
        return 1
    dirty = sorted(
        p for p in common if contaminated(before[p]) or contaminated(after[p])
    )
    common = [p for p in common if p not in dirty]
    if dirty:
        print(
            f"EXCLUDED {len(dirty)} contaminated pack(s) — infra fallback, not model output:"
        )
        for p in dirty:
            print(
                f"  {p:<22} before={contaminated(before[p])} after={contaminated(after[p])} turn(s)"
            )
        print()
    b, a = pool({k: before[k] for k in common}), pool({k: after[k] for k in common})

    print(f"Sonnet-only, {len(common)} packs run on both arms")
    if set(before) ^ set(after):
        print(f"  (arm-only packs excluded: {sorted(set(before) ^ set(after))})")
    print(f"\n{'instrument':<38}{'before':>9}{'after':>9}{'delta':>9}")
    for k in b:
        if k == "packs":
            continue
        d = a[k] - b[k]
        flag = "" if d == 0 else ("  <-- moved" if abs(d) > 0 else "")
        print(f"{k:<38}{b[k]:>9}{a[k]:>9}{d:>+9}{flag}")

    moved = [
        p
        for p in common
        if (before[p].get("gate") == "PASS") != (after[p].get("gate") == "PASS")
    ]
    print(f"\npacks whose GATE verdict flipped: {moved or 'none'}")
    for p in moved:
        print(
            f"  {p}: {before[p].get('gate')} ({before[p].get('gate_reason')})"
            f" -> {after[p].get('gate')} ({after[p].get('gate_reason')})"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
