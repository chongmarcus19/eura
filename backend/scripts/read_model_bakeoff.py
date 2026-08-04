#!/usr/bin/env python3
"""Bake off models on THE READ — BLINDED, because we already have a favourite (board #547/#548).

Marcus: "we know they will be faster but we dont know if we lose quality." So this is built to
answer QUALITY, with latency as a side column rather than the headline.

WHY BLINDED. The team already likes Terra. Grading verdicts with the model names attached measures
the prior, not the read. So the markdown labels each verdict A/B/C/D with the mapping SHUFFLED
INDEPENDENTLY PER PHOTO — you cannot learn "A is always Terra" from photo 1 and coast. The key lands
in a separate file you open after grading. Same protocol as the Kimi blind comparison.

WHAT IT CHECKS WITHOUT A HUMAN. Prose quality needs eyes, but a lot of "did we lose quality" is
mechanical and a model either does it or does not:
  - holds the JSON emit contract at all
  - all four mechanics present, each with an assessment AND a status
  - aesthetic values drawn from the CONTROLLED VOCAB (a model inventing vocab breaks the schema)
  - mechanical_why present, and NOT a restatement of whats_carrying_it (Cluster R's whole point)
  - TASTE-BLIND: no second-person or wearer-preference language. THE READ must never see the wearer,
    and a model that leaks him is disqualified regardless of how well it writes
  - output tokens, as a thinness proxy — Terra is faster partly because it says less, and terse vs
    thin is exactly what a latency table cannot tell you

Usage (from backend/):
  python -m scripts.read_model_bakeoff --env /path/to/.env
  python -m scripts.read_model_bakeoff --models gpt-5.6-luna,claude-haiku-4-5 --photos biz_casul
"""

from __future__ import annotations

import argparse
import asyncio
import json
import random
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

DEFAULT_MODELS = ["claude-sonnet-4-6", "gpt-5.6-terra", "gpt-5.6-luna", "claude-haiku-4-5"]
DEFAULT_PHOTOS = [
    ("biz_casul", "a work dinner"),
    ("80s_fit", "a night out"),
    ("black_tank", "the gym"),
    ("kango_fit", "drinks with friends"),
]

# THE READ is taste-blind: it judges garments and has never been told who is wearing them. These are
# the tells that it thinks it knows. Deliberately narrow — "you" inside a quoted garment name would
# false-positive, so we match wearer-directed phrasing rather than the bare pronoun.
_WEARER_LEAK = re.compile(
    r"\b(your |you\'re |you are |his taste|her taste|their taste|his lane|suits him|suits her"
    r"|he (?:likes|prefers|usually|tends)|she (?:likes|prefers|usually|tends))",
    re.I,
)


def _mechanical_checks(block: dict) -> dict:
    """Schema-level quality that needs no human. Each is a real disqualifier, not a nicety."""
    from services.reasoner.config import AESTHETIC_VOCAB

    mech = block.get("mechanics") or {}
    four = ("proportion", "color", "fit", "layering")
    mech_ok = all(
        isinstance(mech.get(m), dict) and str(mech[m].get("assessment") or "").strip() and mech[m].get("status")
        for m in four
    )
    aesthetic = block.get("aesthetic") or []
    vocab_ok = isinstance(aesthetic, list) and all(a in AESTHETIC_VOCAB for a in aesthetic)

    why = str(block.get("mechanical_why") or "").strip()
    carrying = str(block.get("whats_carrying_it") or "").strip()
    # "distinct" = not a near-copy. Cheap containment check either way round catches the real failure
    # mode, which is a model restating the strongest element instead of naming the CAUSE.
    why_distinct = bool(why) and why.lower() not in carrying.lower() and carrying.lower() not in why.lower()

    prose = " ".join(
        [str(block.get("whats_carrying_it") or ""), why, str((block.get("verdict") or {}).get("judgment") or "")]
    )
    leak = _WEARER_LEAK.search(prose)

    return {
        "all_four_mechanics": mech_ok,
        "aesthetic_in_vocab": vocab_ok,
        "mechanical_why_present": bool(why),
        "mechanical_why_distinct": why_distinct,
        "taste_blind": leak is None,
        "wearer_leak": leak.group(0) if leak else "",
    }


async def _read_once(photo: str, occasion: str, model: str) -> dict:
    from board_mcp.pipeline_inspect import load_image
    from services.reasoner import phases
    from services.reasoner.prompts import build_verdict_prompt
    from services.reasoner.schema import SubjectBlock

    img = load_image(photo)
    subject = SubjectBlock(subject_type="worn_outfit", provenance="camera", occasion=occasion)
    system, user = build_verdict_prompt(subject, {"garments": [], "palette": [], "framing": {}}, "")

    t0 = time.time()
    try:
        block, run = await phases.call_verdict_llm(system, user, img, model=model)
    except Exception as e:
        return {
            "photo": photo,
            "model": model,
            "secs": round(time.time() - t0, 1),
            "ok": False,
            "error": f"{type(e).__name__}: {str(e)[:200]}",
        }
    row = {
        "photo": photo,
        "occasion": occasion,
        "model": model,
        "secs": round(time.time() - t0, 1),
        "ok": True,
        "tokens_out": run.tokens_out,
        "breaks": block.get("breaks") or [],
        "judgment": (block.get("verdict") or {}).get("judgment", ""),
        "whats_carrying_it": block.get("whats_carrying_it", ""),
        "mechanical_why": block.get("mechanical_why", ""),
        "mechanics": block.get("mechanics") or {},
        "aesthetic": block.get("aesthetic") or [],
    }
    row.update(_mechanical_checks(block))
    return row


def _write_blind(rows: list[dict], out_md: Path, out_key: Path, seed: int) -> None:
    """One section per photo, verdicts labelled A/B/C/D, shuffled INDEPENDENTLY per photo."""
    rnd = random.Random(seed)
    key: dict[str, dict[str, str]] = {}
    lines = [
        "# THE READ — blind model comparison",
        "",
        "Four models, same photos, same prompt. **Labels are shuffled independently per photo**, so A",
        "in one section is not A in the next — you cannot learn the mapping and coast.",
        "",
        "Grade each section on: is the read TRUE of the photo, is it USEFUL, and does it name a real",
        "cause rather than restate the obvious. Then open the key file.",
        "",
        "Per board #517: judge the read as a whole, not by break count. Zero breaks is a real answer.",
        "",
    ]
    by_photo: dict[str, list[dict]] = {}
    for r in rows:
        by_photo.setdefault(r["photo"], []).append(r)

    for photo, group in by_photo.items():
        shuffled = list(group)
        rnd.shuffle(shuffled)
        labels = "ABCDEFGH"
        key[photo] = {labels[i]: r["model"] for i, r in enumerate(shuffled)}
        lines += [f"## {photo}  (occasion: {group[0].get('occasion', '')})", ""]
        for i, r in enumerate(shuffled):
            lines.append(f"### {labels[i]}")
            if not r["ok"]:
                lines += ["", f"FAILED: {r['error']}", ""]
                continue
            brk = r["breaks"]
            lines += [
                "",
                f"**judgment** — {r['judgment']}",
                "",
                f"**what is carrying it** — {r['whats_carrying_it']}",
                "",
                f"**why, physically** — {r['mechanical_why']}",
                "",
                f"**breaks ({len(brk)})** — "
                + ("; ".join(f"[{b.get('severity')}] {b.get('mechanic')}: {b.get('what')}" for b in brk) or "none"),
                "",
            ]
            for m in ("proportion", "color", "fit", "layering"):
                note = (r["mechanics"] or {}).get(m) or {}
                lines.append(f"- *{m}* ({note.get('status', '?')}): {note.get('assessment', '')}")
            lines.append("")
    out_md.write_text("\n".join(lines), encoding="utf-8")
    out_key.write_text(json.dumps(key, indent=2), encoding="utf-8")


def _print_signals(rows: list[dict]) -> None:
    models = sorted({r["model"] for r in rows})
    print(f"\n{'model':22} {'ok':>5} {'mean s':>7} {'tok':>6} {'brk':>4}  mech  vocab  why  distinct  taste-blind")
    for m in models:
        rs = [r for r in rows if r["model"] == m]
        ok = [r for r in rs if r["ok"]]
        if not ok:
            print(f"{m:22} {0:>5} {'-':>7} {'-':>6} {'-':>4}   ALL FAILED")
            continue

        def f(k, _ok=ok):
            return sum(bool(r.get(k)) for r in _ok)

        print(
            f"{m:22} {len(ok)}/{len(rs):<3} {sum(r['secs'] for r in ok) / len(ok):7.1f} "
            f"{sum(r['tokens_out'] for r in ok) // len(ok):6} {sum(len(r['breaks']) for r in ok):4}  "
            f"{f('all_four_mechanics')}/{len(ok)}   {f('aesthetic_in_vocab')}/{len(ok)}  "
            f"{f('mechanical_why_present')}/{len(ok)}    {f('mechanical_why_distinct')}/{len(ok)}      "
            f"{f('taste_blind')}/{len(ok)}"
        )
    leaks = [r for r in rows if r.get("wearer_leak")]
    if leaks:
        print("\nTASTE-BLIND VIOLATIONS (disqualifying — THE READ must never see the wearer):")
        for r in leaks:
            print(f"  {r['model']} on {r['photo']}: {r['wearer_leak']!r}")


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--env")
    ap.add_argument("--models", default=",".join(DEFAULT_MODELS))
    ap.add_argument("--photos", default="")
    ap.add_argument("--out-dir", default="../evals/reasoner")
    ap.add_argument("--seed", type=int, default=20260803)
    args = ap.parse_args()

    if args.env:
        from dotenv import load_dotenv

        load_dotenv(args.env)

    models = [m.strip() for m in args.models.split(",") if m.strip()]
    photos = DEFAULT_PHOTOS
    if args.photos:
        wanted = {p.strip() for p in args.photos.split(",")}
        photos = [(p, o) for p, o in DEFAULT_PHOTOS if p in wanted] or [(p, "a night out") for p in wanted]

    rows: list[dict] = []
    for photo, occasion in photos:
        for model in models:
            r = await _read_once(photo, occasion, model)
            rows.append(r)
            status = "OK  " if r["ok"] else "FAIL"
            extra = "" if r["ok"] else f"  {r['error'][:80]}"
            print(f"{photo:12} {model:22} {r['secs']:6}s {status}{extra}", flush=True)

    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "read_bakeoff_raw.json").write_text(json.dumps(rows, indent=2), encoding="utf-8")
    _write_blind(rows, out / "read_bakeoff_blind.md", out / "read_bakeoff_blind.key.json", args.seed)
    _print_signals(rows)
    print(f"\nblind doc -> {out / 'read_bakeoff_blind.md'}")
    print(f"key       -> {out / 'read_bakeoff_blind.key.json'}   (open AFTER grading)")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
