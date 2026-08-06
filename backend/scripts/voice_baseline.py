"""WHAT SHE ACTUALLY SAYS — the first voice baseline this project has had (board #599/#600).

WHY IT EXISTS. Merge 2 puts the taste block and the spoken line in ONE call. Every time today that a
model was made to write something out before judging, the judgement moved — merge 1's vividness
effect, the floor derived from the outfit, the context_used contract. THE SAME MECHANISM APPLIES TO
VOICE: emitting a structured taste block before the spoken line will change the spoken line. Unlike
the other three there is no occasion_fit to diff. The only detector is a founder reading transcripts.

AND TWO THINGS ARE DELIBERATELY BEING GIVEN UP, so this has to be able to see them:
  - the 140-token cap goes (#600). Density enforcement drops from PROMPT PLUS HARD CAP to PROMPT
    ONLY, and there is no word-count post-processor anywhere — response_rewriter does phrase
    suppression and SWAP patterns, not length. Word count is the instrument, and CD asked for
    MEDIAN AND MAX because a cap that was compelling a ceiling shows up in the TAIL first.
  - temperature moves to 0.7 for both halves, chosen because its failure mode is LOUD (schema drift
    fails validation and shows up) where 0.3's is SILENT (a slightly deader Eura that reads fine in
    isolation).

THE NUMBERS ARE NOT THE GATE. Word count, question-closes-the-line and schema-label leak are
screens; the lines themselves are the evidence, and #600 is explicit that Marcus reads them side by
side before the seam merges. Do not merge on green numbers alone.

ROUND 1 INSTRUMENTATION (board #628 Opus review -> #634 workstreams -> #635 plan -> #636 approval).
This script is now also the Round 1 capture, and Round 1 is INSTRUMENTATION, NOT A FIX — no
production code path changes. Five of the twelve patterns the review raised were stuck at HYPOTHESIS
for want of artifacts this script already had in hand and discarded:

  1. WHAT COACHING RECEIVED. The exact fork user message, split head/tail (see _fork_msg_fields).
     Not the advisor block alone — the block does not contain fix_line, which is where the
     bridge-vs-garment-fix pre-selection lives.
  2. THE TASTE ARTIFACT. verdict["fit_block"] — register, recognition, taste_why, ranked fixes,
     lane alignment. Computed on every turn since (d); recorded in no dataset until now.
  3. THE PROFILE CROSS. old_money and street over EVERY case, so the taste comparison is
     within-photo. Previously baked one profile per case, which confounded register with garments.

Run:  python -m scripts.voice_baseline --label before   (on main, BEFORE the seam changes)
      python -m scripts.voice_baseline --label after
      python -m scripts.voice_baseline --label matrix_r1   (Round 1: 8 cases x 2 profiles x 3 runs)
      python -m scripts.voice_baseline --compare
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import statistics
import sys
from pathlib import Path

_BACKEND = Path(__file__).resolve().parent.parent
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

_OUT = _BACKEND / "evals/reasoner"

OLD_MONEY = "5106dc43-4216-57e4-a3cb-68843862a89e"
STREET = "506ca943-1263-5114-8093-6d1dab3fca63"

# (photo, occasion, what he said). Chosen to span the register range she has to cover: a clean pass,
# a floor failure, a conditional, a weather miss — because a baseline that only samples turns where
# she agrees cannot detect her getting worse at disagreeing.
#
# ROUND 1 (board #628 -> #634 -> #636 item 3): THE PROFILE CAME OUT OF THE TUPLE.
# It used to be a fourth element, baked in per case — old_money on the four tailored photos, street
# on the four streetwear ones. That IS the confound: no photo ever appeared under both profiles, so
# there was no within-case A/B and every register difference the Opus review found was perfectly
# confounded with the garments. The profile is now CROSSED over every case below, which is the whole
# of the change: 8 cells become 16 and the taste comparison becomes same-photo, not same-vibe.
CASES = [
    ("biz_casul", "a business casual office", "how does this look"),
    ("biz_casul", "a job interview at a bank", "am I good for this"),
    ("kango_fit", "a gallery opening", "how does this look"),
    ("kango_fit", "a corporate office", "is this ok for work"),
    ("80s_fit", "a concert with friends", "does this work"),
    ("green_linen", "a night out", "how's this"),
    ("black_tank", "a dinner date", "how do I look"),
    ("tuxedo", "a black tie gala", "how do I look"),
]

# Crossed over every case above. Order is fixed so a diff between two captures lines up row for row.
PROFILES = (("old_money", OLD_MONEY), ("street", STREET))

# Template leakage the coaching prompt explicitly forbids. A schema label in the spoken line is the
# loudest possible failure and the cheapest to detect.
_LEAK = re.compile(
    r"\b(formality_alignment|silhouette_balance|occasion_fit|direction_alignment|taste_direction|"
    r"whats_carrying_it|mechanical_why|what's working here|the weak spot|on_lane|off_lane)\b",
    re.IGNORECASE,
)


def _load(name: str) -> bytes:
    for f in (_BACKEND / "data/clothing_images").iterdir():
        if f.stem.lower() == name.lower():
            return f.read_bytes()
    raise FileNotFoundError(name)


# SPECIFICITY — does the line name an ACTUAL GARMENT (board #602 item 4). This replaces
# ends-with-a-question, which sat at 15/16 and could therefore only move down: no headroom, no
# signal. Specificity moves in BOTH directions, it is countable, and it is much closer to what makes
# her sound like a stylist rather than a chatbot.
#
# CD'S PREDICTION, recorded before the after-arm so it can be killed rather than read in its light:
# if the merge degrades voice, SPECIFICITY DROPS BEFORE WORD COUNT MOVES, because vagueness is what
# a compromised voice call produces first.
_GARMENTS = re.compile(
    r"\b(shirt|trousers|pants|chinos|jeans|jacket|blazer|coat|tee|t-shirt|knit|sweater|jumper|"
    r"hoodie|shorts|suit|tux(?:edo)?|lapels?|hem|cuffs?|collar|shoes?|boots?|sneakers?|loafers?|"
    r"trainers?|tie|belt|cap|hat|watch|socks?|tank|vest|overshirt|cardigan|shearling|denim|"
    r"linen|wool|leather|oxfords?)\b",
    re.IGNORECASE,
)

# UNREQUESTED FIX ON A `yes` TURN (#602). The kango gallery line volunteers a hem fix nobody asked
# for on a turn where nothing is wrong — that is the one-idea-per-turn rule, not verbosity, and its
# 36 words may be the SYMPTOM rather than the defect. Tracked separately so a change in this rate
# shows up as its own thing instead of as noise inside a word count.
_FIX_LANGUAGE = re.compile(
    r"\b(swap|switch|change|get\s+(?:them|it|those)\s+\w+|take[nr]?\s+up|hem(?:med)?|"
    r"I'?d\s+(?:look at|lose|drop|change)|only thing|if it'?s\s+\w+ing|try\s+a)\b",
    re.IGNORECASE,
)


def _metrics(line: str, disposition: str = "") -> dict:
    words = len(line.split())
    named = sorted({m.group(0).lower() for m in _GARMENTS.finditer(line)})
    return {
        "words": words,
        "ends_with_question": line.rstrip().endswith("?"),
        "schema_leak": bool(_LEAK.search(line)),
        # the real signal: HOW specific, not merely whether
        "garments_named": named,
        "specific": bool(named),
        "unrequested_fix_on_yes": bool(disposition == "yes" and _FIX_LANGUAGE.search(line)),
        "chars": len(line),
    }


# --- ROUND 1 INSTRUMENTATION (board #628 review -> #634 -> #636 item 1) -------------------------
#
# WHY THE FULL FORK USER MESSAGE AND NOT render_advisor_block(verdict) ALONE.
# The advisor block is only the three READ sections. It does NOT contain level_line or fix_line, and
# fix_line is where the bridge-vs-garment-fix pre-selection happens — rating_handlers.py:344 reads
# `if occasion_driven and bridge and not handed_fix: handed_fix = bridge`, so the situation BRIDGE is
# only ever handed over when NO garment fix exists. Recording the block alone would have hidden the
# one mechanism this instrumentation exists to expose.
#
# THE SPLIT (#636 Q1 ruling). Everything from CHOOSE_RULE onward is static for a given disposition:
# CHOOSE_RULE, the length hint, the STRICT RULES block, the occasion rule. Identical on every row, so
# it is stored ONCE per disposition in the file header and the row keeps only the variable head — his
# words, the occasion, level_line, fix_line and the advisor block. The split is taken on the IMPORTED
# constant rather than a re-typed literal, so the day CHOOSE_RULE is edited this reports a miss
# instead of silently keeping a stale reconstruction.
_FORK_TAILS: dict[str, str] = {}


def _fork_msg_fields(verdict: dict, said: str, occasion: str) -> dict:
    """The coaching user message split into variable head + static tail, plus the two counters that
    make pattern 1 countable rather than merely readable."""
    from controller.handlers.rating_handlers import _build_fork_rating_user_msg
    from prompts.reasoner_advisor import CHOOSE_RULE

    # analysis_mode / occasion_known mirror the _narrate_rating_coaching call in _one exactly, so
    # this is the same string the narrator built, not an approximation of it.
    msg = _build_fork_rating_user_msg(verdict, said, occasion, False, True)

    fb = verdict.get("fit_block") or {}
    fixes = fb.get("fixes") or []
    top = fixes[0] if fixes and isinstance(fixes[0], dict) else {}
    handed_fix = (top.get("fix") or "").strip()
    sit = verdict.get("situation_block") or {}
    occasion_fit = (sit.get("occasion_fit") or "on").strip().lower()
    bridge = (sit.get("bridge") or "").strip()
    occasion_driven = occasion_fit in ("borderline", "off", "conditional")

    out: dict = {
        # The boolean #636 asked for: the bridge got handed over, because nothing else was there.
        "handed_fix_is_bridge": bool(occasion_driven and bridge and not handed_fix),
        # ITS COMPLEMENT, AND THE ONE THAT ACTUALLY COUNTS PATTERN 1: a bridge existed for this
        # occasion and a garment fix outranked it. kango_fit + a corporate office is this row.
        # Recorded alongside because either boolean alone is unreadable — a false on the first could
        # mean "the bridge won" or "there was no bridge to lose", and those are opposite findings.
        "bridge_suppressed_by_garment_fix": bool(occasion_driven and bridge and handed_fix),
        "fork_msg_head": None,
        "fork_msg_tail_key": None,
    }
    if not msg:
        # A guard-rejected verdict: the narrator fell back to prod and there IS no fork message.
        # Explicit None rather than "" — they mean different things and the rate of this matters.
        return out

    head, sep, tail = msg.partition(CHOOSE_RULE)
    if not sep:
        # CHOOSE_RULE drifted out from under the split. Keep the whole message rather than a wrong
        # one, and mark it so the miss is visible in the file instead of inferred from its size.
        out["fork_msg_head"] = msg
        out["fork_msg_tail_key"] = "UNSPLIT"
        return out
    # KEY ON EVERYTHING THE TAIL DEPENDS ON, not just the disposition. The tail is CHOOSE_RULE + the
    # length hint + STRICT RULES + the occasion rule, and of those the length hint varies with
    # disposition AND analysis_mode while the occasion rule varies with occasion_known. This script
    # pins the latter two, so a disposition-only key happens to be correct here — but a caller that
    # ever passes analysis_mode=True would land on an existing key and silently reconstruct the WRONG
    # tail. Keying on the full triple makes that impossible instead of merely unlikely.
    key = "|".join([(verdict.get("derived") or {}).get("disposition") or "unknown", "analysis=0", "occasion_known=1"])
    stored = _FORK_TAILS.setdefault(key, CHOOSE_RULE + tail)
    if stored != CHOOSE_RULE + tail:
        # Same key, two different tails — the key no longer identifies the tail. Fall back to storing
        # the whole message on the row: bigger, and correct. Silence here would corrupt every
        # reconstruction that shares the key.
        out["fork_msg_head"] = msg
        out["fork_msg_tail_key"] = "UNSPLIT"
        return out
    out["fork_msg_head"] = head
    out["fork_msg_tail_key"] = key
    return out


async def _one(photo: str, occasion: str, said: str, user_id: str) -> dict:
    from controller.mira_controller import MiraController
    from services.reasoner import artifact_to_dict, run_ab, run_c
    from services.reasoner.schema import RawRef, SubjectBlock

    subject = SubjectBlock(
        subject_type="worn_outfit",
        provenance="camera",
        occasion=occasion,
        utterance=said,
        raw_ref=RawRef(),
        situational_context=[said],
    )
    image = _load(photo)
    ab = await run_ab(image, subject)
    art = await run_c(ab, session_id="voice-baseline", turn_index=0, base_subject=subject, user_id=user_id)
    verdict = artifact_to_dict(art)

    controller = MiraController(user_id=user_id, modality="voice")
    controller.state.set_verdict(verdict)
    line = await controller._narrate_rating_coaching(
        base_response="(template)",
        score_result={},
        user_input=said,
        analysis_mode=False,
        occasion=occasion,
        occasion_known=True,
    )
    line = (line or "").strip()
    return {
        "photo": photo,
        "occasion": occasion,
        "said": said,
        "profile": "old_money" if user_id == OLD_MONEY else "street",
        "disposition": art.derived.disposition,
        "occasion_fit": art.situation_block.occasion_fit if art.situation_block else None,
        "line": line,
        # ROUND 1 (#636 item 1): WHAT COACHING ACTUALLY RECEIVED, not what we assume it received.
        # Same args the narrator passes above, so this is the same string — and used_fork says
        # whether the narrator actually took it or fell back to prod, because a recorded message
        # that did not produce the line is worse than no message at all.
        "used_fork": bool(getattr(controller, "_last_narration_used_fork", False)),
        **_fork_msg_fields(verdict, said, occasion),
        # ROUND 1 (#636 item 2): THE TASTE ARTIFACT. Already computed on every turn and thrown
        # away — no taste block, fix ranking, register or recognition value survives into any
        # dataset the project has. It is not missing from the system, it was missing from the record.
        "fit_block": verdict.get("fit_block"),
        # ROUND 2 (#640): THE FULL MECHANICS BLOCK AND THE RAW BREAKS, not what the advisor block
        # renders. Two reasons, and the first one is why "read it out of fork_msg_head" is not good
        # enough: the renderer NAMES a working mechanic and drops its assessment, so a capture taken
        # through the block cannot see a working -> non-working flip at all, and that flip is the
        # thing that decides whether a break exists in the first place. Second, #640 rules severity
        # is to be DERIVED from mechanics[m].status, which makes status the field the disposition
        # now hangs on — recording it beside the severity it produces is what makes the r1 -> r2
        # comparison a lookup instead of a regex over rendered prose.
        "mechanics": (verdict.get("verdict_block") or {}).get("mechanics"),
        "breaks": (verdict.get("verdict_block") or {}).get("breaks"),
        **_metrics(line, art.derived.disposition),
    }


async def measure(label: str, runs: int) -> None:
    # The reasoned path IS production (#575). Both names, because the old one is what Railway has.
    os.environ["EURA_REASONED_COACHING"] = "1"
    os.environ["EURA_COACHING_FORK_ENABLED"] = "1"

    rows: list[dict] = []
    for photo, occasion, said in CASES:
        for profile_name, uid in PROFILES:  # #636 item 3: CROSSED, so the taste A/B is within-photo
            for i in range(runs):
                try:
                    r = await _one(photo, occasion, said, uid)
                except Exception as e:
                    print(f"  {photo:11s} {profile_name:9s} FAILED {type(e).__name__}: {e}", flush=True)
                    continue
                r.update(run=i + 1, label=label)
                rows.append(r)
                flags = ("Q" if r["ends_with_question"] else " ") + ("!LEAK" if r["schema_leak"] else "")
                # B = a bridge existed and a garment fix outranked it (pattern 1). Printed live
                # because it is the finding this whole capture was commissioned to settle.
                flags += "B" if r.get("bridge_suppressed_by_garment_fix") else ""
                flags += "!NOFORK" if not r.get("used_fork") else ""
                print(
                    f"  {photo:11s} {profile_name:9s} {occasion[:20]:22s} {r['words']:3d}w {flags:9s} {r['line']}",
                    flush=True,
                )

    if rows:
        w = sorted(r["words"] for r in rows)
        print(f"\n[{label}] n={len(rows)}")
        print(f"  words          median {statistics.median(w):.0f} | max {w[-1]} | min {w[0]}")
        print(
            f"  SPECIFIC       {sum(1 for r in rows if r['specific'])}/{len(rows)}  "
            f"(mean garments named {statistics.mean(len(r['garments_named']) for r in rows):.1f})"
        )
        print(f"  unreq fix/yes  {sum(1 for r in rows if r['unrequested_fix_on_yes'])}/{len(rows)}")
        print(f"  schema leak    {sum(1 for r in rows if r['schema_leak'])}/{len(rows)}")
        print(f"  ends w/ ?      {sum(1 for r in rows if r['ends_with_question'])}/{len(rows)}  (floor check only)")
        # ROUND 1 COUNTERS. Not gates — the rates the review could only estimate from two runs.
        print(
            f"  BRIDGE LOST    {sum(1 for r in rows if r['bridge_suppressed_by_garment_fix'])}/{len(rows)}  <- pattern 1"
        )
        print(f"  bridge handed  {sum(1 for r in rows if r['handed_fix_is_bridge'])}/{len(rows)}")
        print(f"  fork not used  {sum(1 for r in rows if not r['used_fork'])}/{len(rows)}  (prod fallback)")
        print(f"  taste captured {sum(1 for r in rows if r['fit_block'])}/{len(rows)}")

    # THE STATIC TAIL LIVES IN THE HEADER, ONCE PER DISPOSITION (#636 Q1). Rows carry only what
    # varies; header + fork_msg_tail_key reconstructs the exact message coaching received. The file
    # is an object rather than the bare list the old arm wrote — readers below tolerate both.
    payload = {
        "static": {
            "note": (
                "fork_msg_head + fork_msg_tails[fork_msg_tail_key] = the verbatim coaching user "
                "message. Split on prompts.reasoner_advisor.CHOOSE_RULE."
            ),
            "fork_msg_tails": _FORK_TAILS,
        },
        "rows": rows,
    }
    (_OUT / f"voice_{label}.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(f"-> evals/reasoner/voice_{label}.json")


def _rows(path: Path) -> list[dict]:
    """Round 1 writes {"static": ..., "rows": [...]}; every capture before it wrote a bare list.
    Both are readable, so an old arm stays comparable instead of needing a migration.

    Missing file is a NAMED error, not a traceback: voice_before.json lives only on the unmerged
    reasoner-merge2-taste-coaching branch, so --compare on main hits this first and the stack trace
    tells you nothing about which arm you have not captured yet."""
    if not path.exists():
        raise SystemExit(
            f"{path.name} is not in this checkout — capture it first "
            f"(python -m scripts.voice_baseline --label {path.stem.replace('voice_', '')}), "
            "or extract it from the branch that has it."
        )
    data = json.loads(path.read_text(encoding="utf-8"))
    return data["rows"] if isinstance(data, dict) else data


def compare() -> None:
    before = _rows(_OUT / "voice_before.json")
    after = _rows(_OUT / "voice_after.json")

    for name, rows in (("BEFORE", before), ("AFTER", after)):
        w = sorted(r["words"] for r in rows)
        print(
            f"{name}: n={len(rows)} | words median {statistics.median(w):.0f} max {w[-1]} | "
            f"ends-with-? {sum(1 for r in rows if r['ends_with_question'])}/{len(rows)} | "
            f"schema leak {sum(1 for r in rows if r['schema_leak'])}/{len(rows)}"
        )

    print("\n=== THE LINES, SIDE BY SIDE. THIS IS THE GATE, NOT THE NUMBERS ABOVE. ===")
    for photo, occasion, _said in CASES:

        def pick(src, photo=photo, occasion=occasion):
            return [r for r in src if r["photo"] == photo and r["occasion"] == occasion]

        print(f"\n--- {photo} + {occasion} ---")
        for r in pick(before):
            print(f"  BEFORE ({r['words']:2d}w) [{r.get('profile', '?'):9s}] {r['line']}")
        for r in pick(after):
            print(f"  AFTER  ({r['words']:2d}w) [{r.get('profile', '?'):9s}] {r['line']}")


async def main() -> None:
    ap = argparse.ArgumentParser()
    # FREE-FORM. It was a fixed choice list and that blocked matrix_r3 the moment Round 3 needed
    # an arm — the label is only a filename suffix, so an enum here buys nothing and costs a run.
    ap.add_argument("--label", help="filename suffix, e.g. matrix_r1 / matrix_r3")
    # 3, not 2 (#636 Q2). Pattern 2 — same cell, same disposition, a fix in one run and a compliment
    # in the other — is a RATE, and two runs cannot estimate one.
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--compare", action="store_true")
    args = ap.parse_args()
    if args.compare:
        compare()
    else:
        await measure(args.label, args.runs)


if __name__ == "__main__":
    asyncio.run(main())
