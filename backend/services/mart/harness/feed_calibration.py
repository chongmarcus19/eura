"""Calibration log for the CD-in-the-loop feed evaluation (board #66).

Every feed run records what the system produced (profile, generated needs, assembled
feed, judge verdict) PLUS blank fields for the human evaluators (Wahab + CD) to fill
in. The split lets us calibrate the GENERATOR and the JUDGE separately:
- generated_needs vs the feed -> was a bad result a bad NEED or bad fulfillment?
- items_to_remove / items_to_add -> more actionable than a holistic 1-10, and they
  surface need-generator gaps the judge alone can't.

One JSONL, appended to; the human fields stay null until an evaluator edits the row.
"""

from __future__ import annotations

import datetime
import json
from pathlib import Path
from typing import Any

# backend/services/mart/harness/feed_calibration.py -> repo root is parents[4]
_DEFAULT_PATH = Path(__file__).resolve().parents[4] / "evals" / "feed_calibration.jsonl"


def build_record(
    profile: dict[str, Any], needs: list[Any], feed_result: dict[str, Any], judge: dict[str, Any] | None
) -> dict[str, Any]:
    """Assemble one calibration row (the system half + blank human half)."""
    return {
        "profile": profile,
        "generated_needs": [
            {
                "category": n.category,
                "query": n.query,
                "intent": n.intent,
                "origin": n.origin or None,
                "rationale": n.rationale or None,
                "budget_max": (n.constraints or {}).get("budget_max"),
            }
            for n in needs
        ],
        "feed_summary": {
            k: feed_result.get(k)
            for k in (
                "size",
                "coverage_thin",
                "categories",
                "origins",
                "mean_item_score",
                "needs_covered",
                "needs_total",
                "serp_calls",
            )
        },
        "serp_calls": feed_result.get("serp_calls"),  # cost tracking over time
        "queries": feed_result.get("queries"),  # the actual searches Eura fired
        "feed": feed_result.get("feed"),
        "judge": judge,
        # --- human evaluators fill these (Wahab + CD) ---
        "human_verdict": None,  # holistic call / 1-10 / free notes
        "items_to_remove": [],  # [{"title": ..., "why": ...}]  (more actionable than a score)
        "items_to_add": [],  # [{"what": ..., "why": ...}]  (surfaces need-generator gaps)
    }


def log_feed_eval(record: dict[str, Any], *, path: str | Path | None = None) -> str:
    """Append one record (timestamped) to the calibration JSONL. Returns the path."""
    p = Path(path) if path else _DEFAULT_PATH
    p.parent.mkdir(parents=True, exist_ok=True)
    stamped = {"ts": datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat(), **record}
    with open(p, "a", encoding="utf-8") as f:
        f.write(json.dumps(stamped, ensure_ascii=False, default=str) + "\n")
    return str(p)
