"""
Round 7 diagnostic probe — run the 4 verification inputs from the task spec
and print the stage=enrichment line that would appear in Railway logs.

Approach: install a captured-handler on the `web_enrichment` logger, fire
fire_web_enrichment() with a fake TAVILY_API_KEY so the enabled gate passes
but the Tavily call errors out cleanly inside the existing try/except. The
trigger detection + candidate collection still run and populate the metrics
dict, and the `finally` emits the line — that's what we capture and print.

Usage:
    cd backend && python tests/round7_enrichment_probe.py
"""

from __future__ import annotations

import asyncio
import logging
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# Flip the enrichment flags BEFORE importing the module so the module-level
# constants pick up our values. We pin a placeholder Tavily key so the
# enabled gate passes; the actual search call will fail-fast inside the
# existing try/except (no real network round-trip), and the diagnostic
# `finally` still emits.
os.environ["TAVILY_API_KEY"] = "tvly-test-placeholder"
os.environ["EURA_WEB_ENRICHMENT_ENABLED"] = "true"

# Late imports — utils.config reads env at import time.
from services.fashion.web_enrichment import fire_web_enrichment  # noqa: E402

INPUTS = [
    # ----- Round 9 section A: trends WITH curated entries → should defer -----
    "what is gorpcore",
    "what is quiet luxury",
    # ----- Round 9 section B: unknown brand still fires (re-break canary) -----
    "what is samuel zelig i heard its a cool brand",
    "who is rick owens",
    # ----- Round 9 section C: known brand still curated -----
    "so what's aimé leon dore",
    # ----- Round 9 section D: unknown trend term still fires -----
    "is barbiecore over",  # in TREND_KEYWORDS, check if corpus has entry
    "what is opium",  # in TREND_KEYWORDS, check coverage
]


class _CaptureHandler(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.records: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        msg = record.getMessage()
        if "stage=enrichment |" in msg:
            self.records.append(msg)


async def main() -> int:
    handler = _CaptureHandler()
    handler.setLevel(logging.INFO)
    log = logging.getLogger("web_enrichment")
    log.setLevel(logging.INFO)
    log.addHandler(handler)
    # Silence noisy loggers we don't care about for this output.
    logging.getLogger("urllib3").setLevel(logging.WARNING)
    logging.getLogger("httpx").setLevel(logging.WARNING)

    for transcript in INPUTS:
        handler.records.clear()
        # The Tavily call inside fire_web_enrichment will raise (test key,
        # no real auth). The exception is caught by the existing try/except;
        # the diagnostic emit still fires in the finally block. We never
        # actually hit the real Tavily API.
        await fire_web_enrichment(transcript)
        print(f"\n=== INPUT: {transcript!r}")
        if not handler.records:
            print("  (no stage=enrichment line emitted — bug in instrumentation)")
            continue
        for rec in handler.records:
            # Pretty-print the structured fields, one per line, for readability.
            head, _, body = rec.partition("stage=enrichment | ")
            print("  stage=enrichment")
            for field in body.split(" | "):
                print(f"    {field}")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
