"""DOES THE TASTE LAYER STILL TELL TWO PEOPLE APART? — the P5 gate (2026-08-12).

WHY THIS EXISTS BEFORE THE CHANGE IT GUARDS. The 2026-08-12 action plan proposes narrowing THE
TASTE by deleting `fixes` and `enhancement` from its schema. In this codebase fixes are bound 1:1 to
break ids, carry `taste_direction`, and drive closet substitution — and they are the CARRIER for
every persona-relative cell the founders praised:

    photo 1 / H1   Miles "tailored or technical trousers"  vs  Cal "canvas work pants... or are we
                   shopping?"
    photo 1 / L3   "oversized black tee"                   vs  "lightweight tee you can sweat in"
    photo 8 / L2   silhouette framing                      vs  durability framing, same break

All three differences live IN THE FIX TEXT. Delete the field and the differentiation has to be
re-expressed through taste_why and recognition alone — which may work, and must be measured rather
than assumed. Hence: narrow by RULE, keep the field, and gate the change on this scorer.

WHY room_matrix CANNOT DO THIS JOB. It calls run_observation_room only — no run_c, no user_id, no
fit_block. It is persona-BLIND by construction, so it cannot see the exact failure P5 risks. The
review that flagged this concluded the persona fixture did not exist; it does — voice_baseline.py
crosses old_money and street over all 8 cases (#636 item 3, built precisely to kill the confound
where no photo ever appeared under both profiles). What was missing is a SCORER, not a capture.

THE THREE NUMBERS, and all three are reported or none of them are:

  ALIGNMENT SPREAD   on how many cells do the two profiles land on DIFFERENT direction_alignment
                     values. This is the coarsest signal and the easiest to keep by accident.
  FIX DIVERGENCE     where both profiles emitted a fix for the same cell, how different is the
                     TEXT. Two identical fixes with different labels is the failure that looks like
                     success — the alignment spread stays green while every user hears the same
                     sentence.
  WHY DIVERGENCE     the same measure over taste_why. This is the field P5 would fall back ON, so
                     if fixes ever do go, this number is what has to rise to replace them.

A FALL IN ANY OF THE THREE IS THE REGRESSION. There is no composite score on purpose: averaging
them would let a collapse in fix text hide behind a healthy alignment spread, which is precisely
the shape of the risk.

Run:  python -m scripts.score_taste_spread                             (scores voice_matrix_r3.json)
      python -m scripts.score_taste_spread --file voice_matrix_pre_p5.json
      python -m scripts.score_taste_spread --compare voice_matrix_pre_p5.json voice_matrix_post_p5.json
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

# Words shared by any two fashion sentences. Left in the comparison they inflate every similarity
# score toward "identical" and the metric stops discriminating — which would make a real collapse
# look like a small dip rather than a cliff.
_STOP = {
    "a",
    "an",
    "the",
    "and",
    "or",
    "but",
    "with",
    "for",
    "to",
    "of",
    "in",
    "on",
    "at",
    "is",
    "are",
    "it",
    "its",
    "this",
    "that",
    "his",
    "he",
    "him",
    "you",
    "your",
    "swap",
    "replace",
    "keep",
    "wear",
    "add",
    "more",
    "less",
    "than",
    "into",
    "out",
    "up",
    "down",
    "one",
    "same",
}
_WORD = re.compile(r"[a-z][a-z'-]+")


def _tokens(text: str) -> set[str]:
    return {w for w in _WORD.findall((text or "").lower()) if w not in _STOP and len(w) > 2}


def _divergence(a: str, b: str) -> float | None:
    """1.0 = nothing in common, 0.0 = same content words. None when either side is empty.

    Jaccard DISTANCE rather than a similarity, so the number moves the same direction as the thing
    being protected: higher is more differentiated, and a drop is a regression. A metric that has to
    be mentally inverted gets misread eventually.
    """
    ta, tb = _tokens(a), _tokens(b)
    if not ta or not tb:
        return None
    return 1.0 - len(ta & tb) / len(ta | tb)


# THE HEM FAMILY (M4 / P8). Three sessions running, the founders have said the trouser-length fix
# dominates: "it needs to stop suggesting that because it suggests that with every single thing."
# Counted here rather than in its own script because P5 and P8 both act on the fixes array and are
# measured on the same captures — a second script reading the same file is a second thing to
# remember to run.
_HEM = re.compile(r"\b(hem|hemmed|hemming|shorten|shortened|shortening|stack|stacking|pool|pooling)\b", re.I)


def _cell(row: dict) -> tuple:
    return (row.get("photo"), row.get("occasion"), row.get("run"))


def _fit(row: dict) -> dict:
    fb = row.get("fit_block")
    return fb if isinstance(fb, dict) else {}


def _aligned(row: dict) -> str:
    al = _fit(row).get("direction_alignment")
    return (al or {}).get("aligned", "") if isinstance(al, dict) else ""


def _all_fixes(row: dict) -> list[str]:
    fixes = _fit(row).get("fixes")
    if not isinstance(fixes, list):
        return []
    return [(f.get("fix") or "").strip() for f in fixes if isinstance(f, dict) and (f.get("fix") or "").strip()]


def _top_fix(row: dict) -> str:
    fixes = _fit(row).get("fixes")
    if not isinstance(fixes, list) or not fixes:
        return ""
    top = fixes[0] if isinstance(fixes[0], dict) else {}
    return (top.get("fix") or "").strip()


def _pairs(rows: list[dict]) -> list[tuple[dict, dict]]:
    """One (old_money, street) pair per (photo, occasion, run). The capture crosses the profiles
    over every case, so a cell with only one profile present means that run failed — dropped rather
    than compared against nothing."""
    by_cell: dict[tuple, dict[str, dict]] = {}
    for r in rows:
        by_cell.setdefault(_cell(r), {})[r.get("profile", "?")] = r
    out = []
    for cell, profiles in sorted(by_cell.items(), key=lambda kv: str(kv[0])):
        if "old_money" in profiles and "street" in profiles:
            out.append((profiles["old_money"], profiles["street"]))
    return out


def _load_rows(path: Path) -> list[dict]:
    """voice_baseline writes {"static": {...}, "rows": [...]} — the static half holds the shared
    CHOOSE_RULE tail once rather than on every row. Older captures are a bare list. Both are read
    here so a scorer written today can still be pointed at r1."""
    payload = json.loads(path.read_text(encoding="utf-8"))
    rows = payload.get("rows") if isinstance(payload, dict) else payload
    if not isinstance(rows, list):
        raise SystemExit(f"{path.name}: expected a row list or a payload with .rows")
    return [r for r in rows if isinstance(r, dict)]


def score(path: Path, quiet: bool = False) -> dict:
    rows = _load_rows(path)
    pairs = _pairs(rows)
    if not pairs:
        raise SystemExit(f"{path.name}: no crossed profile pairs — was this captured with voice_baseline?")

    align_diff = [(a, b) for a, b in pairs if _aligned(a) != _aligned(b)]
    fix_div = [(a, b, d) for a, b in pairs if (d := _divergence(_top_fix(a), _top_fix(b))) is not None]
    why_div = [
        (a, b, d)
        for a, b in pairs
        if (d := _divergence(_fit(a).get("taste_why", ""), _fit(b).get("taste_why", ""))) is not None
    ]

    all_fixes = [f for r in rows for f in _all_fixes(r)]
    hem = [f for f in all_fixes if _HEM.search(f)]

    res = {
        "file": path.name,
        "pairs": len(pairs),
        "alignment_spread": len(align_diff),
        "alignment_spread_pct": round(100 * len(align_diff) / len(pairs), 1),
        "fix_pairs": len(fix_div),
        "fix_divergence": round(sum(d for *_, d in fix_div) / len(fix_div), 3) if fix_div else None,
        "why_pairs": len(why_div),
        "why_divergence": round(sum(d for *_, d in why_div) / len(why_div), 3) if why_div else None,
        "fixes_total": len(all_fixes),
        "hem_fixes": len(hem),
        "hem_pct": round(100 * len(hem) / len(all_fixes), 1) if all_fixes else None,
    }
    if quiet:
        return res

    print(f"\nTASTE SPREAD — {path.name}   ({len(pairs)} crossed profile pairs)\n")
    print(f"  ALIGNMENT SPREAD   {res['alignment_spread']}/{res['pairs']} cells ({res['alignment_spread_pct']}%)")
    print(f"  FIX DIVERGENCE     {res['fix_divergence']}   over {res['fix_pairs']} pairs where both emitted a fix")
    print(f"  WHY DIVERGENCE     {res['why_divergence']}   over {res['why_pairs']} pairs")
    print("\n  (divergence: 1.0 = no shared content words, 0.0 = same words. Higher is differentiated.)")
    # M4 / P8. Reported here because it is the one number where LOWER is better, and mixing it into
    # the three above without saying so is how a metric gets read backwards.
    print(f"\n  HEM-FAMILY FIXES   {res['hem_fixes']}/{res['fixes_total']} ({res['hem_pct']}%)   — P8: LOWER is better")

    worst = sorted(fix_div, key=lambda t: t[2])[:3]
    if worst:
        print("\n  CLOSEST FIX PAIRS — where the two users are hearing most nearly the same sentence:")
        for a, b, d in worst:
            print(f"    [{d:.2f}] {a.get('photo')} + {a.get('occasion')}")
            print(f"           old_money: {_top_fix(a)[:96]}")
            print(f"           street:    {_top_fix(b)[:96]}")
    return res


def compare(before: Path, after: Path) -> None:
    b, a = score(before, quiet=True), score(after, quiet=True)
    print(f"\nTASTE SPREAD — {before.name} -> {after.name}\n")
    # (name, before, after, higher_is_better)
    rows = [
        ("alignment spread %", b["alignment_spread_pct"], a["alignment_spread_pct"], True),
        ("fix divergence", b["fix_divergence"], a["fix_divergence"], True),
        ("why divergence", b["why_divergence"], a["why_divergence"], True),
        ("hem-family %", b["hem_pct"], a["hem_pct"], False),
    ]
    regressed = False
    for name, x, y, higher_better in rows:
        if x is None or y is None:
            print(f"  {name:22s} {x!s:>8} -> {y!s:>8}   (not comparable)")
            continue
        delta = y - x
        # A FALL IN ANY ONE OF THE PROTECTED THREE IS THE REGRESSION. No composite: averaging would
        # let a collapse in fix text hide behind a healthy alignment spread, which is the exact risk.
        # hem-family is the one where a RISE is the regression, hence the direction flag.
        bad = (delta < -0.02) if higher_better else (delta > 2.0)
        flag = "  <-- WRONG WAY" if bad else ""
        regressed = regressed or bad
        print(f"  {name:22s} {x:>8} -> {y:>8}   {delta:+.3f}{flag}")
    print("\n  REGRESSED — do not ship this change" if regressed else "\n  held")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--file", default="voice_matrix_r3.json")
    ap.add_argument("--compare", nargs=2, metavar=("BEFORE", "AFTER"))
    args = ap.parse_args()
    if args.compare:
        compare(_OUT / args.compare[0], _OUT / args.compare[1])
    else:
        score(_OUT / args.file)


if __name__ == "__main__":
    main()
