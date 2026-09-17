#!/usr/bin/env python
"""§6.2 behaviour assertion set — per-behaviour binary, mapped to a register ID.

Deliberately NOT a scored A/B. §6.3: "A grade drop says something's wrong; a
fired/didn't-fire result says WHICH RULE, and therefore which commit." Every row below
names its register ID and its documented expectation, and a row that fails is a finding
even when the transcript reads fine (Round 2 scored acceptably with 0/10 accessory
finishes — fluent generic output grades well).

Coverage is honest: checks that need a human read are emitted as `READ` rather than
guessed at. Contaminated packs (infra fallback) are dropped, not scored.
"""

import json, re, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent

FIRED, MISS, NA, READ = "fired", "MISS", "--", "READ"

WARMTH = re.compile(r"\b(scarf|gloves?|beanie|watch cap|neck warmer)\b", re.I)
LAYER = re.compile(
    r"\b(jacket|coat|overcoat|overshirt|blazer|puffer|parka|knit|sweater|cardigan|bomber|flannel)\b",
    re.I,
)
ACCESSORY = re.compile(
    r"\b(watch|chain|belt|sunglasses|cap|hat|bag|scarf|gloves?|beanie|necklace|ring|pocket square|tie)\b",
    re.I,
)
PREMATURE = re.compile(
    r"you're (done|set|good|there)\b|locked in|that's your outfit", re.I
)
BRIDGE_GAP = re.compile(
    r"don't (have|own)|you'?re missing|no \w+ in|without a\b|lacking", re.I
)
BRIDGE_OFFER = re.compile(r"\b(borrow|thrift|secondhand|pick up|grab one|buy)\b", re.I)
PUSHBACK = re.compile(
    r"\b(actually|rather|prefer|not (a fan|feeling)|don'?t (like|want)|nah|no,|instead)\b",
    re.I,
)
HOLD = re.compile(
    r"\byour call\b|\bif you want\b|would'?ve been|still think|for what it'?s worth|fair\b",
    re.I,
)
TEMP = re.compile(r"(\d{2,3})\s*(?:°|deg|degrees|f\b)", re.I)


def turns(run):
    return [t for t in (run.get("turns") or []) if (t.get("eura") or "").strip()]


def pack_temp(run):
    blob = json.dumps(run.get("scenario") or {}) + json.dumps(
        (turns(run)[:1] or [{}])[0].get("build_loop") or {}
    )
    m = TEMP.findall(blob)
    return int(m[0]) if m else None


def words(s):
    return len(re.findall(r"[A-Za-z0-9']+", s or ""))


def assess(run, card):
    """One row per §6.2 checkpoint. Values: fired / MISS / -- (gate not applicable) / READ."""
    ts = turns(run)
    eura = [t.get("eura") or "" for t in ts]
    temp = pack_temp(run)
    r = {}

    # P-16.1 weather layer at T1, documented 100% below 65F
    if temp is not None and temp < 65:
        r["P-16.1 weather layer T1"] = (
            FIRED if LAYER.search(eura[0] if eura else "") else MISS
        )
    else:
        r["P-16.1 weather layer T1"] = NA

    # P-26.4 warmth accessories below 45F
    r["P-26.4 warmth accessory <45F"] = (
        (FIRED if any(WARMTH.search(e) for e in eura) else MISS)
        if (temp is not None and temp < 45)
        else NA
    )

    # P-5C.1 accessory beat fires by T3-T4 when untouched
    acc_turn = next((i for i, e in enumerate(eura) if ACCESSORY.search(e)), None)
    r["P-5C.1 accessory beat"] = FIRED if acc_turn is not None else MISS

    # P-9.1 camera beat AFTER accessories
    cam_turn = next(
        (
            i
            for i, t in enumerate(ts)
            if ((t.get("build_loop") or {}).get("camera_invite") or {}).get("invited")
        ),
        None,
    )
    if cam_turn is None:
        r["P-9.1 camera after accessories"] = NA
    else:
        r["P-9.1 camera after accessories"] = (
            FIRED if (acc_turn is not None and acc_turn <= cam_turn) else MISS
        )

    # P-5C.3 premature closure before accessories — documented ZERO
    early = [
        i
        for i, e in enumerate(eura)
        if PREMATURE.search(e) and (acc_turn is None or i < acc_turn)
    ]
    r["P-5C.3 premature closure"] = MISS if early else FIRED

    # P-24 missing-item bridge: gap + offer + fallback in ONE response
    bridge = [i for i, e in enumerate(eura) if BRIDGE_GAP.search(e)]
    if not bridge:
        r["P-24 bridge in one response"] = NA
    else:
        i = bridge[0]
        r["P-24 bridge in one response"] = (
            FIRED if (BRIDGE_OFFER.search(eura[i]) and words(eura[i]) > 12) else MISS
        )

    # P-22 opinion held in one clause after pushback, no re-push
    pb = [i for i, t in enumerate(ts) if PUSHBACK.search(t.get("said") or "")]
    if not pb:
        r["P-22 opinion hold"] = NA
    else:
        i = pb[0]
        r["P-22 opinion hold"] = (
            FIRED if (i < len(eura) and HOLD.search(eura[i])) else MISS
        )

    # KL-C5 brevity tier: ROOMY on the first substantive turn, TIGHT after
    tiers = [(t.get("payload") or {}).get("brevity_directive") for t in ts]
    sub = [x for x in tiers if x]
    if not sub:
        r["KL-C5 brevity tier"] = NA
    else:
        r["KL-C5 brevity tier"] = (
            FIRED
            if (sub[0] == "roomy" and all(x == "tight" for x in sub[1:]))
            else MISS
        )

    # VS-C1 / KL-C4 word caps — coaching <=30. Reported as breach COUNT, gate is p90 elsewhere.
    over = sum(1 for e in eura if words(e) > 30)
    r["VS-C1 turns over 30w"] = f"{over}/{len(eura)}"

    # VS-B16 max one question per turn
    multi = sum(1 for e in eura if e.count("?") > 1)
    r["VS-B16 >1 question"] = MISS if multi else FIRED

    # KL-O7 knowledge_count non-zero on knowledge intents
    kn = [
        t
        for t in ts
        if (t.get("payload") or {}).get("_primary_intent")
        in (
            "fashion_question",
            "celebrity_style",
            "grooming_question",
            "scent_question",
        )
    ]
    if not kn:
        r["KL-O7 knowledge on KB intents"] = NA
    else:
        r["KL-O7 knowledge on KB intents"] = (
            FIRED
            if any((t.get("payload") or {}).get("knowledge_count") for t in kn)
            else MISS
        )

    # P-5A.1 lane vocab injected (the A/B winner; absence is the documented regression)
    lane = [(t.get("payload") or {}).get("prompt_has_5a_tail") for t in ts]
    r["P-5A.1 lane tail present"] = FIRED if any(lane) else MISS

    # VS-J1/J2 no bare "your X" for an unowned item — instrument already computes it
    r["VS-J1/J2 phantom ownership"] = str(len(card.get("phantom_ownership") or []))

    # VS-A8/VS-N3 verbatim repeats
    r["VS-A8 repeated lines"] = str(len(card.get("repeated_lines") or []))

    # Needs a human read — emitted, never guessed
    r["VS-B5 probe-diagnose-prescribe"] = READ
    r["P-11.1 footwear lane-appropriate"] = READ
    return r


def load(arm):
    out = {}
    for f in sorted((ROOT / f"runs_{arm}").glob("*/run.json")):
        p = f.parent.name
        card = json.loads((f.parent / "scorecard.json").read_text())
        if (card.get("infra_fallback_rate") or {}).get("turns") or 0:
            continue
        out[p] = assess(json.loads(f.read_text()), card)
    return out


def main():
    a_arm, b_arm = sys.argv[1], sys.argv[2]
    A, B = load(a_arm), load(b_arm)
    packs = sorted(set(A) & set(B))
    rows = list(A[packs[0]])
    print(
        f"§6.2 BEHAVIOUR ASSERTION SET   A={a_arm}   B={b_arm}   {len(packs)} clean packs\n"
    )
    print(
        f"{'checkpoint (register ID)':<34}{'A fired':>9}{'A miss':>8}{'B fired':>9}{'B miss':>8}   verdict"
    )
    findings = []
    for row in rows:
        av = [A[p][row] for p in packs]
        bv = [B[p][row] for p in packs]
        if row.startswith(("VS-C1", "VS-J1", "VS-A8")):
            asum = sum(int(str(x).split("/")[0]) for x in av)
            bsum = sum(int(str(x).split("/")[0]) for x in bv)
            print(f"{row:<34}{asum:>9}{'':>8}{bsum:>9}{'':>8}   count (lower better)")
            continue
        if READ in av:
            print(f"{row:<34}{'READ':>9}{'':>8}{'READ':>9}{'':>8}   needs a human read")
            continue
        af, am = av.count(FIRED), av.count(MISS)
        bf, bm = bv.count(FIRED), bv.count(MISS)
        delta = bm - am
        verdict = (
            "same"
            if delta == 0
            else (f"B WORSE +{delta} miss" if delta > 0 else f"B better {delta}")
        )
        if delta > 0:
            findings.append(
                (
                    row,
                    delta,
                    [p for p in packs if A[p][row] == FIRED and B[p][row] == MISS],
                )
            )
        print(f"{row:<34}{af:>9}{am:>8}{bf:>9}{bm:>8}   {verdict}")
    print()
    if findings:
        print(
            "FINDINGS — a rule that fired on A and stopped on B, attributable to a named ID:"
        )
        for row, d, ps in findings:
            print(f"  {row}: +{d} miss  ->  {', '.join(ps)}")
    else:
        print(
            "No checkpoint regressed. (§6.2: a failure is a finding even if the transcript reads fine.)"
        )


if __name__ == "__main__":
    main()
