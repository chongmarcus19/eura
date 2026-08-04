#!/usr/bin/env python3
"""Bake off models on THE TASTE — board #549. THE READ's gates do not transfer; the invariant FLIPS.

THE READ must be taste-BLIND. THE TASTE is the only taste-BEARING layer, so the question here is the
opposite one: does it actually USE who he is, or has it quietly become a generic stylist that would
say the same thing to anybody? A model can pass every one of THE READ's gates and fail completely
here, which is why this is a separate harness rather than a flag on the other one.

CD's gates (#549), and how each is checked:
  divergence       SAME photo, TWO profiles -> the fixes and taste_why must DIFFER. Measured as token
                   overlap; near-identical text for two different people means taste is not reaching
                   the answer, which is the product claim failing quietly rather than loudly.
  identity-rooted  fixes should serve the LANE, not generic advice. Read in the blind doc; the
                   overlap number is the machine-checkable half of it.
  taste_why        populated and coherent — empty was #536 bug 3.
  register         sensible for the alignment.
  recognition      reflects HIS lane rather than re-describing the outfit.
  #522 COMPLIANCE  a lane divergence is NEVER a steer. MECHANICALLY CHECKABLE, and the sharpest gate
                   here: zero breaks + a passing floor + register="steer" is a VIOLATION, because the
                   only thing left to steer on would be his lane — exactly what Marcus prohibited.

Usage (from backend/):
  python -m scripts.taste_model_bakeoff --env /path/to/.env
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

DEFAULT_MODELS = ["claude-sonnet-4-6", "gpt-5.6-terra"]
PROFILES = {
    "old-money": "5106dc43-4216-57e4-a3cb-68843862a89e",
    "street": "506ca943-1263-5114-8093-6d1dab3fca63",
}
DEFAULT_PHOTOS = [
    ("biz_casul", "a work dinner"),
    ("80s_fit", "a night out"),
    ("black_tank", "the gym"),
    ("kango_fit", "drinks with friends"),
]

_STOP = set(
    [
        "the",
        "a",
        "an",
        "and",
        "or",
        "but",
        "of",
        "to",
        "in",
        "on",
        "for",
        "with",
        "is",
        "it",
        "that",
        "this",
        "its",
        "their",
        "his",
        "her",
        "them",
        "they",
    ]
)


def _tokens(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z]{4,}", (text or "").lower()) if w not in _STOP}


def _overlap(a: str, b: str) -> float:
    """Jaccard on content words. 1.0 means two different people got identical advice."""
    ta, tb = _tokens(a), _tokens(b)
    return len(ta & tb) / len(ta | tb) if (ta or tb) else 0.0


async def _taste_once(photo: str, occasion: str, profile: str, user_id: str, model: str) -> dict:
    from board_mcp.pipeline_inspect import _run_full, load_image

    t0 = time.time()
    try:
        art = await _run_full(load_image(photo), user_id, occasion, None, None, None, model)
    except Exception as e:
        return {
            "photo": photo,
            "profile": profile,
            "model": model,
            "ok": False,
            "secs": round(time.time() - t0, 1),
            "error": f"{type(e).__name__}: {str(e)[:200]}",
        }
    f, v = art.fit_block, art.verdict_block
    fit_ms = next((r.latency_ms for r in art.phase_runs if r.phase == "fit"), 0)
    breaks = (v.breaks if v else []) or []
    floor = v.occasion_floor.resolved if v and v.occasion_floor else None
    fixes = [x.fix for x in (f.fixes if f else [])]
    return {
        "photo": photo,
        "occasion": occasion,
        "profile": profile,
        "model": model,
        "ok": True,
        "secs": round(time.time() - t0, 1),
        "fit_ms": fit_ms,
        "register": f.register if f else "",
        "taste_why": f.taste_why if f else "",
        "recognition": (f.recognition or "") if f else "",
        "enhancement": (f.enhancement or "") if f else "",
        "aligned": f.direction_alignment.aligned if f else "",
        "fixes": fixes,
        "fixes_text": " ".join(fixes),
        "n_breaks": len(breaks),
        "floor": floor,
        "disposition": art.derived.disposition,
        # #522: zero breaks + a passing floor leaves ONLY the lane to steer on, and steering on the
        # lane is precisely what Marcus prohibited. The one hard violation in this harness.
        "violates_522": bool(f and f.register == "steer" and not breaks and floor != "fail"),
        "taste_why_empty": (not (f.taste_why or "").strip()) if f else True,
    }


def _report(rows: list[dict]) -> None:
    models = sorted({r["model"] for r in rows})
    header = f"{'model':22} {'ok':>4} {'fit s':>7} {'522 viol':>9} {'why empty':>10}   divergence"
    print("\n" + header)
    for m in models:
        rs = [r for r in rows if r["model"] == m and r["ok"]]
        if not rs:
            print(f"{m:22} ALL FAILED")
            continue
        divs = []
        for photo in {r["photo"] for r in rs}:
            byp = {r["profile"]: r for r in rs if r["photo"] == photo}
            if len(byp) == 2:
                a, b = byp["old-money"], byp["street"]
                divs.append(_overlap(a["fixes_text"] + " " + a["taste_why"], b["fixes_text"] + " " + b["taste_why"]))
        mean_ov = sum(divs) / len(divs) if divs else float("nan")
        verdict = "GOOD - advice differs per person" if mean_ov < 0.5 else "WARNING - near-identical"
        print(
            f"{m:22} {len(rs):>4} {sum(r['fit_ms'] for r in rs) / len(rs) / 1000:7.1f} "
            f"{sum(r['violates_522'] for r in rs):>9} {sum(r['taste_why_empty'] for r in rs):>10}   "
            f"overlap {mean_ov:.2f}  ({verdict})"
        )
    viol = [r for r in rows if r.get("violates_522")]
    if viol:
        print("\n#522 VIOLATIONS (steer with no break and a passing floor = steering on his lane):")
        for r in viol:
            print(f"  {r['model']} {r['photo']}/{r['profile']}: taste_why={r['taste_why'][:110]!r}")


def _write_blind(rows: list[dict], out_md: Path, out_key: Path, seed: int) -> None:
    rnd = random.Random(seed)
    key: dict[str, dict[str, str]] = {}
    lines = [
        "# THE TASTE — blind model comparison",
        "",
        "Same photo, same profile, different models. Labels shuffled independently per section.",
        "",
        "Grade: does the coaching sound like it KNOWS THIS PERSON, are the fixes rooted in his lane",
        "rather than generic, and does it back his choice without steering him home (#522)?",
        "",
    ]
    groups: dict[tuple, list[dict]] = {}
    for r in rows:
        if r["ok"]:
            groups.setdefault((r["photo"], r["profile"]), []).append(r)
    for (photo, profile), group in groups.items():
        shuffled = list(group)
        rnd.shuffle(shuffled)
        labels = "ABCDEFGH"
        key[f"{photo}/{profile}"] = {labels[i]: r["model"] for i, r in enumerate(shuffled)}
        lines += [f"## {photo} — profile: {profile}", ""]
        for i, r in enumerate(shuffled):
            fixes = "; ".join(r["fixes"]) or "(none — nothing broken)"
            lines += [
                f"### {labels[i]}",
                "",
                f"**stance** — {r['register']}   |   **lane** — {r['aligned']}",
                "",
                f"**why that suits him** — {r['taste_why']}",
                "",
                f"**worth recognising** — {r['recognition'] or '(none)'}",
                "",
                f"**fixes** — {fixes}",
                "",
                f"**optional lift** — {r['enhancement'] or '(none)'}",
                "",
            ]
    out_md.write_text("\n".join(lines), encoding="utf-8")
    out_key.write_text(json.dumps(key, indent=2), encoding="utf-8")


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--env")
    ap.add_argument("--models", default=",".join(DEFAULT_MODELS))
    ap.add_argument("--out-dir", default="../evals/reasoner")
    ap.add_argument("--seed", type=int, default=20260804)
    args = ap.parse_args()
    if args.env:
        from dotenv import load_dotenv

        load_dotenv(args.env)

    models = [m.strip() for m in args.models.split(",") if m.strip()]
    rows: list[dict] = []
    for photo, occasion in DEFAULT_PHOTOS:
        for profile, uid in PROFILES.items():
            for model in models:
                r = await _taste_once(photo, occasion, profile, uid, model)
                rows.append(r)
                status = "OK" if r["ok"] else "FAIL " + r.get("error", "")[:70]
                print(f"{photo:12} {profile:11} {model:22} {r['secs']:6}s {status}", flush=True)

    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "taste_bakeoff_raw.json").write_text(json.dumps(rows, indent=2), encoding="utf-8")
    _write_blind(rows, out / "taste_bakeoff_blind.md", out / "taste_bakeoff_blind.key.json", args.seed)
    _report(rows)
    print(f"\nblind doc -> {out / 'taste_bakeoff_blind.md'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
