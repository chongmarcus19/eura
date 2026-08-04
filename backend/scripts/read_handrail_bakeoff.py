"""Does THE READ need OBSERVATION's handrail? Blinded, same model, same photos, two arms.

THE READ runs BESIDE OBSERVATION (~3-5s saved), which costs it the perception handrail. Latency cannot answer whether the read gets worse. This does the
controlled comparison the four-model bake-off never ran: it varied the MODEL with the handrail held
(empty) constant; this varies the HANDRAIL with the model held constant.

BLINDED on purpose, same as read_model_bakeoff: arms are labelled A/B and shuffled independently per
photo, key written separately. We already believe handrail-free is fine because Terra found the kango_fit
hem without one — which is exactly the prior that grading with labels attached would measure
instead of the reads.

  python -m scripts.read_handrail_bakeoff --env ../../Mira/backend/.env
"""

from __future__ import annotations

import argparse
import asyncio
import json
import random
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

PHOTOS = [
    ("kango_fit", "a night out"),
    ("biz_casul", "dinner with friends"),
]
ARMS = {
    "handrail": "THE READ receives OBSERVATION's perception (the OLD serial shape)",
    "no_handrail": "THE READ sees only the photo (the SHIPPING shape)",
}


async def _read_once(photo: str, occasion: str, arm: str, model: str) -> dict:
    from board_mcp.pipeline_inspect import load_image
    from services.reasoner import phases
    from services.reasoner.prompts import build_verdict_prompt
    from services.reasoner.schema import SubjectBlock

    img = load_image(photo)
    subject = SubjectBlock(subject_type="worn_outfit", provenance="camera", occasion=occasion)

    perception = None
    if arm == "handrail":
        # a REAL handrail, not the empty skeleton read_model_bakeoff used — the whole question is
        # whether genuine perception changes the read, so the control has to actually be the control.
        perception, _run = await phases.run_perception(img, subject)

    system, user = build_verdict_prompt(subject, perception, "")
    t0 = time.time()
    try:
        block, run = await phases.call_verdict_llm(system, user, img, model=model)
    except Exception as e:
        return {"photo": photo, "arm": arm, "ok": False, "error": f"{type(e).__name__}: {str(e)[:200]}"}
    breaks = block.get("breaks") or []
    return {
        "photo": photo,
        "occasion": occasion,
        "arm": arm,
        "ok": True,
        "secs": round(time.time() - t0, 1),
        "tokens_out": run.tokens_out,
        "n_breaks": len(breaks),
        "breaks": [f"{b.get('mechanic')}/{b.get('severity')}: {b.get('what')}" for b in breaks if isinstance(b, dict)],
        "direction_read": block.get("direction_read", ""),
        "whats_carrying_it": block.get("whats_carrying_it", ""),
        "mechanics": {k: (v or {}).get("assessment", "") for k, v in (block.get("mechanics") or {}).items()},
        "floor": (block.get("occasion_floor") or {}).get("resolved"),
    }


def _write_blind(rows: list[dict], md: Path, key_path: Path, seed: int) -> None:
    rnd = random.Random(seed)
    key: dict[str, dict[str, str]] = {}
    out = [
        "# THE READ — handrail vs no handrail (BLINDED)",
        "",
        "Same model, same photos, same prompt contract. One arm receives OBSERVATION's perception,",
        "the other sees only the photo. **Labels are shuffled independently per photo** — A in one",
        "section is not A in the next. Grade every section before opening the key.",
        "",
        "Grade on: does it name what is actually there; does it find a real fault (not an invented",
        "one); is `whats_carrying_it` specific to THIS outfit; would you voice this read?",
        "",
    ]
    for photo, occasion in PHOTOS:
        group = [r for r in rows if r["photo"] == photo and r["ok"]]
        if not group:
            continue
        shuffled = list(group)
        rnd.shuffle(shuffled)
        labels = ["A", "B"][: len(shuffled)]
        key[photo] = {labels[i]: r["arm"] for i, r in enumerate(shuffled)}
        out.append(f"## {photo} — occasion: {occasion!r}\n")
        for i, r in enumerate(shuffled):
            out.append(f"### {labels[i]}")
            out.append(f"- **direction_read**: {r['direction_read']}")
            out.append(f"- **whats_carrying_it**: {r['whats_carrying_it']}")
            out.append(f"- **breaks ({r['n_breaks']})**: " + ("; ".join(r["breaks"]) if r["breaks"] else "_none_"))
            for k, v in r["mechanics"].items():
                out.append(f"  - {k}: {v}")
            out.append(f"- floor: {r['floor']}\n")
    md.write_text("\n".join(out), encoding="utf-8")
    key_path.write_text(json.dumps(key, indent=2), encoding="utf-8")


def _signals(rows: list[dict]) -> None:
    print("\n--- MECHANICAL SIGNALS (not a quality verdict) ---")
    for arm in ARMS:
        got = [r for r in rows if r["arm"] == arm and r["ok"]]
        if not got:
            print(f"{arm:14} NO SUCCESSFUL RUNS")
            continue
        breaks = sum(r["n_breaks"] for r in got)
        toks = sum(r["tokens_out"] for r in got) / len(got)
        secs = sum(r["secs"] for r in got) / len(got)
        print(f"{arm:14} runs={len(got)}  breaks_found={breaks}  avg_tokens_out={toks:.0f}  avg_read={secs:.1f}s")
    print("\nBreaks found is a SIGNAL, not a score: more is better only if the breaks are real.")
    print("That judgement is in the blind doc and it is a human's to make.")


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--env")
    ap.add_argument("--model", default=None, help="default: the shipping VERDICT_MODEL")
    ap.add_argument("--out-dir", default="../evals/reasoner")
    ap.add_argument("--seed", type=int, default=20260803)
    args = ap.parse_args()

    if args.env:
        from dotenv import load_dotenv

        load_dotenv(args.env)

    from services.reasoner.config import VERDICT_MODEL

    model = args.model or VERDICT_MODEL

    rows: list[dict] = []
    for photo, occasion in PHOTOS:
        for arm in ARMS:
            r = await _read_once(photo, occasion, arm, model)
            rows.append(r)
            if r["ok"]:
                print(f"{photo:12} {arm:14} {r['secs']:6}s  breaks={r['n_breaks']}", flush=True)
            else:
                print(f"{photo:12} {arm:14} FAILED  {r['error'][:90]}", flush=True)

    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "read_handrail_raw.json").write_text(json.dumps(rows, indent=2), encoding="utf-8")
    _write_blind(rows, out / "read_handrail_blind.md", out / "read_handrail_blind.key.json", args.seed)
    _signals(rows)
    print(f"\nblind doc -> {out / 'read_handrail_blind.md'}   (grade BEFORE opening the key)")
    print(f"model     -> {model}")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
