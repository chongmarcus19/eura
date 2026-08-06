"""WHAT THE READ PAYS FOR, FIELD BY FIELD — board #610 ruling 2, Step 0b.

WHY IT EXISTS. THE READ is 8.9s median and GENERATION-BOUND at ~1000 tokens (#511 cut the image
payload 12.6x and moved it not at all), and its model is CLOSED (#599). Output size is the only
lever left, so the question is whether there is free headroom in what it emits.

THE STATIC TRACE CAME FIRST (board #619) and it is what this script counts. It found four places
tokens are paid for and discarded, and one fence:
  1. aesthetic_note is read by NOTHING — not TASTE, not COACHING, not even inspect_read.
  2. the assessment of every WORKING mechanic is generated and dropped (reasoner_advisor
     _mechanics_lines names working mechanics and keeps only non-working assessments).
  3. breaks beyond the third never reach COACHING (_MAX_BREAKS = 3).
  4. three hard caps truncate mid-sentence: _LINE_CAP 250, _ASSESSMENT_CAP 200, _BREAK_CAP 180.
  FENCE: checks.check_density FAILS the artifact when the mean mechanics assessment drops below 15
  words — "short lines are a DEFECT (the verdict node has no word cap)", the #346/#348 standing note
  in code. Item 2 is fenced by item FENCE, which is the tension #619 handed back to CD.

MEASURED, NOT ESTIMATED. Field cost is the real tokenizer over the exact JSON serialisation of each
field, so "aesthetic_note is free" and "aesthetic_note is 40 tokens" stop being the same guess.

DELIBERATELY NOT CUTTING ANYTHING. Step 0. CD decides what, if anything, is trimmed.

n=1 PER PHOTO, five photos: this measures ACROSS-OUTFIT variation, not run-to-run variation, and
five is a small denominator for the cap-truncation counts. Reported as counts, never as rates.

Run:  python -m scripts.read_field_cost
"""

from __future__ import annotations

import asyncio
import json
import statistics
import sys
from pathlib import Path

_BACKEND = Path(__file__).resolve().parent.parent
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

_OUT = _BACKEND / "evals/reasoner"

# The same five CD named, with the occasions the voice baseline used — so this sample is comparable
# to evals/reasoner/voice_before.json rather than being a fresh set of conditions nobody can join to.
CASES = [
    ("biz_casul", "a business casual office"),
    ("kango_fit", "a gallery opening"),
    ("80s_fit", "a concert with friends"),
    ("tuxedo", "a black tie gala"),
    ("black_tank", "a dinner date"),
]

# The caps THE READ's output runs into downstream, from prompts/reasoner_advisor.py. Counting how
# often they BITE is the point: text past a cap is generated, paid for, and cut mid-sentence.
CAPS = {
    "verdict.judgment": 250,  # _LINE_CAP
    "whats_carrying_it": 250,
    "mechanical_why": 250,
    "occasion_read": 250,
    "mechanics.assessment": 200,  # _ASSESSMENT_CAP
    "breaks.what": 180,  # _BREAK_CAP
}

_MECHANICS = ("proportion", "color", "fit", "layering")
_ADVISOR_MAX_BREAKS = 3


def _load(name: str) -> bytes:
    for f in (_BACKEND / "data/clothing_images").iterdir():
        if f.stem.lower() == name.lower():
            return f.read_bytes()
    raise FileNotFoundError(name)


def _enc():
    import tiktoken

    # cl100k is not Terra's tokenizer, and saying so matters: these are COMPARABLE counts across
    # fields, not a billing figure. The question is which field is expensive relative to the others.
    return tiktoken.get_encoding("cl100k_base")


def _toks(enc, value) -> int:
    if value is None:
        return 0
    return len(enc.encode(json.dumps(value, ensure_ascii=False)))


def _field_costs(enc, vb: dict) -> dict[str, int]:
    """Tokens per top-level emitted field, over the exact JSON that came back."""
    return {k: _toks(enc, v) for k, v in vb.items() if not k.startswith("_")}


def _analyse(enc, photo: str, occasion: str, vb: dict, run) -> dict:
    costs = _field_costs(enc, vb)

    mechanics = vb.get("mechanics") if isinstance(vb.get("mechanics"), dict) else {}
    working, non_working, wasted_tokens, word_counts = [], [], 0, []
    for m in _MECHANICS:
        note = mechanics.get(m)
        if not isinstance(note, dict):
            continue
        status = str(note.get("status") or "").lower()
        assessment = str(note.get("assessment") or "")
        word_counts.append(len(assessment.split()))
        if status == "working":
            working.append(m)
            # ITEM 2: generated, then dropped by _mechanics_lines. This is the number that decides
            # whether item 2 is the big lever or a rounding error.
            wasted_tokens += _toks(enc, assessment)
        else:
            non_working.append(m)

    breaks = vb.get("breaks") if isinstance(vb.get("breaks"), list) else []
    dropped_breaks = breaks[_ADVISOR_MAX_BREAKS:]

    note = vb.get("aesthetic_note")
    note_tokens = _toks(enc, note) if note else 0

    truncations = []
    for field, cap in CAPS.items():
        if field == "mechanics.assessment":
            for m in _MECHANICS:
                n = mechanics.get(m)
                text = str((n or {}).get("assessment") or "") if isinstance(n, dict) else ""
                if len(text) > cap:
                    truncations.append({"field": f"mechanics.{m}.assessment", "chars": len(text), "cap": cap})
        elif field == "breaks.what":
            for b in breaks:
                text = str((b or {}).get("what") or "") if isinstance(b, dict) else ""
                if len(text) > cap:
                    truncations.append({"field": "breaks[].what", "chars": len(text), "cap": cap})
        else:
            text = (
                str(vb.get("verdict", {}).get("judgment") or "")
                if field == "verdict.judgment"
                else str(vb.get(field) or "")
            )
            if len(text) > cap:
                truncations.append({"field": field, "chars": len(text), "cap": cap})

    return {
        "photo": photo,
        "occasion": occasion,
        "latency_ms": run.latency_ms,
        "tokens_out_reported": run.tokens_out,
        "tokens_out_measured": _toks(enc, {k: v for k, v in vb.items() if not k.startswith("_")}),
        "field_tokens": costs,
        # item 1
        "aesthetic_note_present": bool(note),
        "aesthetic_note_tokens": note_tokens,
        # item 2
        "mechanics_working": working,
        "mechanics_non_working": non_working,
        "working_assessment_tokens_discarded": wasted_tokens,
        "mechanics_assessment_words": word_counts,
        "mechanics_mean_words": round(statistics.mean(word_counts), 1) if word_counts else 0,
        # item 3
        "breaks_emitted": len(breaks),
        "breaks_dropped_before_coaching": len(dropped_breaks),
        "dropped_break_tokens": sum(_toks(enc, b) for b in dropped_breaks),
        # item 4
        "cap_truncations": truncations,
        "raw": vb,
    }


async def _one(enc, photo: str, occasion: str) -> dict:
    from services.reasoner import phases
    from services.reasoner.schema import RawRef, SubjectBlock

    subject = SubjectBlock(
        subject_type="worn_outfit",
        provenance="camera",
        occasion=occasion,
        raw_ref=RawRef(),
    )
    # THE SHIPPING SHAPE: perception=None. THE READ runs BESIDE OBSERVATION since #508, so there is
    # no handrail — passing one would measure a configuration production does not run.
    vb, run = await phases.run_verdict(_load(photo), subject, None, "")
    return _analyse(enc, photo, occasion, vb, run)


async def main() -> None:
    enc = _enc()
    rows = []
    for photo, occasion in CASES:
        try:
            r = await _one(enc, photo, occasion)
        except Exception as e:
            print(f"  {photo:11s} FAILED {type(e).__name__}: {e}", flush=True)
            continue
        rows.append(r)
        print(
            f"  {photo:11s} {r['latency_ms']:6d}ms  out={r['tokens_out_reported']:5d}tok  "
            f"working={len(r['mechanics_working'])}/4 discarded={r['working_assessment_tokens_discarded']:4d}tok  "
            f"note={'Y' if r['aesthetic_note_present'] else 'n'}({r['aesthetic_note_tokens']})  "
            f"breaks={r['breaks_emitted']}(-{r['breaks_dropped_before_coaching']})  "
            f"caps_hit={len(r['cap_truncations'])}",
            flush=True,
        )

    if not rows:
        print("no rows")
        return

    print(f"\n=== n={len(rows)} photos, ONE run each (across-outfit variation, not run-to-run) ===")
    tot = [r["tokens_out_reported"] for r in rows]
    print(f"  tokens_out            median {statistics.median(tot):.0f} | range {min(tot)}-{max(tot)}")

    # Per-field share, averaged across photos — which fields are actually expensive.
    keys = sorted({k for r in rows for k in r["field_tokens"]})
    print("\n  PER-FIELD TOKENS (mean across photos, and share of output):")
    for k in sorted(keys, key=lambda k: -statistics.mean([r["field_tokens"].get(k, 0) for r in rows])):
        vals = [r["field_tokens"].get(k, 0) for r in rows]
        mean = statistics.mean(vals)
        share = 100 * mean / statistics.mean([r["tokens_out_measured"] for r in rows])
        print(f"    {k:22s} {mean:6.1f} tok  {share:5.1f}%   range {min(vals)}-{max(vals)}")

    print("\n  THE FOUR DISCARD SITES (#619):")
    n_note = sum(1 for r in rows if r["aesthetic_note_present"])
    print(
        f"    1. aesthetic_note present   {n_note}/{len(rows)} photos, "
        f"mean {statistics.mean([r['aesthetic_note_tokens'] for r in rows]):.1f} tok"
    )
    disc = [r["working_assessment_tokens_discarded"] for r in rows]
    wk = [len(r["mechanics_working"]) for r in rows]
    print(
        f"    2. WORKING mechanics        {statistics.mean(wk):.1f}/4 per photo, "
        f"assessments discarded: mean {statistics.mean(disc):.0f} tok | range {min(disc)}-{max(disc)}"
    )
    drop = [r["dropped_break_tokens"] for r in rows]
    print(
        f"    3. breaks past the 3rd      {sum(r['breaks_dropped_before_coaching'] for r in rows)} dropped total, "
        f"{sum(drop)} tok"
    )
    hits = [t for r in rows for t in r["cap_truncations"]]
    print(f"    4. cap truncations          {len(hits)} across {len(rows)} photos")
    for h in hits:
        print(f"         {h['field']}: {h['chars']} chars vs cap {h['cap']}")

    mm = [r["mechanics_mean_words"] for r in rows]
    print(
        f"\n  FENCE (checks.check_density, min_mean_words=15): mechanics mean words per photo "
        f"{[f'{m:.0f}' for m in mm]} -> all pass"
        if min(mm) >= 15
        else f"\n  FENCE: mechanics mean words {mm} -- SOME BELOW 15, which the density check FAILS"
    )

    (_OUT / "read_field_cost.json").write_text(json.dumps(rows, indent=2), encoding="utf-8")
    print(f"\n-> evals/reasoner/read_field_cost.json  ({len(rows)} raw outputs, for the annotated post)")


if __name__ == "__main__":
    asyncio.run(main())
