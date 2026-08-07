"""R4 Pass B — is the zero-result gated call caused by the QUERY or by the BRANDS?

THE QUESTION
    B6 validation: 49 of 49 needs requeried on every post-pivot Marcus drop, meaning the
    brand-gated SerpAPI call returned zero rows every time. Board id 49 ruled the cause was a
    self-contradicting search — brands steered to tailoring houses while the generator still wrote
    rugged queries. Reading the recorded `fired_queries` falsified that: the queries had ALSO
    pivoted (board id 50). Both halves were on-lane and it still returned nothing.

    That leaves one variable. This settles it.

THE DESIGN — a 2x2 FACTORIAL, per category, with everything else pinned
    Query and brand-set are varied INDEPENDENTLY against the same ceiling, so the interaction is
    separable rather than inferred:

                        pre-brands              post-brands
        pre-query       BASELINE (expect ~10)   query fine, brands bad?
        post-query      brands fine, query bad? REPRODUCE (expect 0)

    Read the diagonal to confirm the recorded behaviour reproduces; read the off-diagonal to
    attribute it. If post-query x pre-brands is healthy, it is the brands. If pre-query x
    post-brands is empty, it is the brands, twice over.

    Every value below is taken VERBATIM from `evals/run_state/` — the queries Eura actually fired,
    the brand slugs the gate actually selected, the ceilings actually resolved. Nothing is
    reconstructed, because a reconstructed query would make the result unattributable.

COST
    8 live SerpAPI calls. `--dry-run` prints the matrix without spending.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import utils.config  # noqa: F401  -- load_dotenv side effect: SERPAPI_KEY

# Recorded from run_94d61778bce53a37.json (Marcus, r4_passb). wk indices are REPORT indices; the
# typed pivot is not a week in that document (M2), so "pre" is wk1 and "post" is wk4.
CELLS: list[dict[str, Any]] = [
    {
        "category": "shirts",
        "ceiling": 130.0,
        "pre_query": "mens olive cotton twill overshirt button-up",
        "post_query": "mens linen shirt muted olive relaxed tailored fit",
        "pre_brands": ["taylor_stitch", "wrangler", "flint_and_tinder", "levis", "buck_mason", "dickies"],
        "post_brands": ["sunspel", "alex_mill", "cos", "asket", "calvin_klein", "theory"],
        "recorded_pre_n": 10,
        "recorded_post_n": 4,  # post-REQUERY, i.e. off the open web — the gated call returned 0
    },
    {
        "category": "chinos",
        "ceiling": 110.0,
        "pre_query": "mens straight fit chinos stone beige cotton",
        "post_query": "mens straight cut chinos stone cotton twill straight fit",
        "pre_brands": ["taylor_stitch", "dickies", "jcrew", "bonobos", "alex_mill", "banana_republic"],
        "post_brands": ["alex_mill", "asket", "jcrew", "bonobos", "banana_republic", "gap"],
        "recorded_pre_n": 11,
        "recorded_post_n": 3,
    },
]

MAX_RESULTS = 10


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    calls = [
        (c["category"], qk, bk)
        for c in CELLS
        for qk in ("pre_query", "post_query")
        for bk in ("pre_brands", "post_brands")
    ]
    print(f"2x2 retrieval probe — {len(calls)} SerpAPI calls" + (" (DRY RUN)" if args.dry_run else ""))
    if args.dry_run:
        for cat, qk, bk in calls:
            c = next(x for x in CELLS if x["category"] == cat)
            print(f"  {cat:8s} {qk:11s} x {bk:12s} cap={c['ceiling']}  q={c[qk]!r}  brands={c[bk]}")
        return

    from services.mart.harness.engine import default_search_fn

    search = default_search_fn()
    for c in CELLS:
        print(
            f"\n=== {c['category']}  (ceiling {c['ceiling']}) "
            f"— recorded: pre n={c['recorded_pre_n']}, post n={c['recorded_post_n']} (post-requery)"
        )
        grid: dict[tuple[str, str], int] = {}
        for qk in ("pre_query", "post_query"):
            for bk in ("pre_brands", "post_brands"):
                rows = search(c[qk], c[bk], MAX_RESULTS, 0, c["ceiling"]) or []
                grid[(qk, bk)] = len(rows)
                brands_seen = sorted({(r.get("brand") or r.get("source") or "?") for r in rows})[:6]
                print(f"  {qk:11s} x {bk:12s} -> {len(rows):2d} rows   {brands_seen}")
        print(f"  --- {c['category']} matrix ---")
        print("                 pre-brands  post-brands")
        for qk in ("pre_query", "post_query"):
            print(f"    {qk:11s}  {grid[(qk, 'pre_brands')]:9d}  {grid[(qk, 'post_brands')]:11d}")


if __name__ == "__main__":
    main()
