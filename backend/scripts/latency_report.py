"""Where a turn's silence goes — summarised from logs both halves already emit.

THE PROBLEM THIS SOLVES. Two instruments have been running all along and nobody had read
them together, so every latency conversation started from one sampled turn:

  frontend/src/hooks/useHumeEVI.ts   [LATENCY] stage=turn      the silence the USER sits in
  services/llm/persona_client.py     [PIPELINE] stage=coaching_llm   the model call
  controller/mira_controller.py      [PIPELINE] stage=summary        the whole turn
  controller/intent_classifier.py    [PIPELINE] stage=intent_classify   which path it took

The frontend line is the load-bearing one and the only one that can answer "is optimising
our half worth anything at all", because it splits the wait into the part we own and the
part Hume owns:

    ttfa_ms          user_message -> first audio. The whole silence.
    to_text_ms       user_message -> assistant_message. STT + our CLM + controller. OURS.
    text_to_audio_ms assistant_message -> first audio. Hume TTS + transport. NOT ours.

A measured 2026-09-01 run over the real EVI socket put text_to_audio at ~24 ms — under 1%
of the wait — which is what makes the backend worth optimising. Re-check it here rather
than trusting that number: it was measured on a degraded turn (see CAVEAT below) and one
laptop's network is not a phone on cellular.

CAVEAT ON to_text_ms, stated because it changes what the number means. Hume may withhold
`assistant_message` until synthesis has already begun, in which case some of its TTS time
is billed to OUR half and text_to_audio understates Hume. The honest reading is that
to_text_ms is an UPPER bound on our half and text_to_audio a LOWER bound on Hume's.
ttfa_ms is exact either way, and it is the number the user actually experiences.

Usage:
    # phone / simulator logs (frontend half)
    xcrun simctl spawn booted log stream --predicate 'eventMessage CONTAINS "[LATENCY]"' \
        | python -m scripts.latency_report -

    # a saved Railway or local backend log (backend half)
    python -m scripts.latency_report backend.log

    # both halves of the same session, correlated by position
    python -m scripts.latency_report device.log backend.log
"""

from __future__ import annotations

import argparse
import re
import statistics
import sys
from pathlib import Path

# `?` is a real value in the frontend line: useHumeEVI logs it when assistant_message never
# arrived (an interrupted turn). Matching it and dropping it later beats not matching the row,
# because a dropped row silently shrinks n while looking like clean data.
_NUM = r"(?P<%s>[\d.]+|\?)"

_FRONTEND = re.compile(
    r"\[LATENCY\]\s*stage=turn\s*\|\s*"
    + f"ttfa_ms={_NUM % 'ttfa'}"
    + r"\s*\|\s*"
    + f"to_text_ms={_NUM % 'to_text'}"
    + r"\s*\|\s*"
    + f"text_to_audio_ms={_NUM % 'to_audio'}"
)

_SUMMARY = re.compile(
    r"\[PIPELINE\]\s*stage=summary.*?"
    r"intent=(?P<intent>\S+).*?"
    r"knowledge_entries=(?P<knowledge>\S+).*?"
    r"enrichment_injected=(?P<enriched>\w+).*?"
    r"coaching_latency_ms=(?P<coaching>[\d.]+|na)\s*\|\s*"
    r"total_latency_ms=(?P<total>[\d.]+)"
)

_INTENT = re.compile(r"\[PIPELINE\]\s*stage=intent_classify\s*\|\s*method=(?P<method>\w+)")

# prompt_chars sits before `finish=`; cache_read/write after latency_ms. Both optional — a log
# from before either instrument must still summarise, just with fewer columns.
_COACHING = re.compile(
    r"\[PIPELINE\]\s*stage=coaching_llm.*?"
    r"(?:prompt_chars=(?P<chars>[\w:,]+).*?)?"
    r"latency_ms=(?P<latency>[\d.]+)"
    r"(?:.*?cache_read=(?P<read>\d+)\s*\|\s*cache_write=(?P<write>\d+))?"
)


def _f(v: str | None) -> float | None:
    """A metric, or None for the `?`/`na` sentinels both log families use for 'did not apply'."""
    if v is None or v in ("?", "na"):
        return None
    try:
        return float(v)
    except ValueError:
        return None


def _stats(xs: list[float]) -> dict | None:
    if not xs:
        return None
    s = sorted(xs)
    # p90 by index on the sorted list — no interpolation. With n<10 that is just the max, which
    # is the honest answer at that sample size rather than a smoothed one that implies more data.
    return {
        "n": len(s),
        "median": statistics.median(s),
        "p90": s[min(len(s) - 1, int(len(s) * 0.9))],
        "max": s[-1],
    }


def _row(label: str, st: dict | None, share_of: float | None = None) -> str:
    if not st:
        return f"  {label:<26} —"
    share = ""
    if share_of:
        share = f"   {100 * st['median'] / share_of:5.1f}% of the wait"
    return f"  {label:<26} {st['median']:7.0f} ms   p90 {st['p90']:7.0f}   max {st['max']:7.0f}   n={st['n']}{share}"


def parse(lines) -> dict:
    out: dict[str, list] = {k: [] for k in ("ttfa", "to_text", "to_audio", "total", "coaching", "llm", "chars")}
    out["methods"], out["intents"], out["cache"] = [], [], []
    for raw in lines:
        line = raw.rstrip("\n")
        if m := _FRONTEND.search(line):
            for key, grp in (("ttfa", "ttfa"), ("to_text", "to_text"), ("to_audio", "to_audio")):
                if (v := _f(m.group(grp))) is not None:
                    out[key].append(v)
        if m := _SUMMARY.search(line):
            if (v := _f(m.group("total"))) is not None:
                out["total"].append(v)
            if (v := _f(m.group("coaching"))) is not None:
                out["coaching"].append(v)
            out["intents"].append(m.group("intent"))
        if m := _INTENT.search(line):
            out["methods"].append(m.group("method"))
        if m := _COACHING.search(line):
            if (v := _f(m.group("latency"))) is not None:
                out["llm"].append(v)
            if m.group("chars"):
                out["chars"].append(m.group("chars"))
            if m.group("read") is not None:
                out["cache"].append((int(m.group("read")), int(m.group("write"))))
    return out


def report(d: dict) -> None:
    ttfa = _stats(d["ttfa"])
    base = ttfa["median"] if ttfa else None

    print("\n=== THE USER'S SILENCE (frontend, useHumeEVI) ===")
    if not ttfa:
        print("  no [LATENCY] stage=turn lines — this log has no frontend half.")
        print("  Capture it with: xcrun simctl spawn booted log stream \\")
        print("      --predicate 'eventMessage CONTAINS \"[LATENCY]\"'")
    else:
        print(_row("total (ttfa)", ttfa))
        print(_row("  ours (to_text)", _stats(d["to_text"]), base))
        print(_row("  Hume TTS (text->audio)", _stats(d["to_audio"]), base))
        print("\n  to_text is an UPPER bound on our half and text_to_audio a LOWER bound on Hume's:")
        print("  Hume may withhold assistant_message until synthesis started. ttfa is exact.")

    print("\n=== OUR HALF (backend, [PIPELINE]) ===")
    total, coaching = _stats(d["total"]), _stats(d["coaching"] or d["llm"])
    print(_row("whole turn", total))
    print(_row("  coaching LLM", coaching))
    if total and coaching:
        # The residual is everything that is NOT the model: classification, routing, knowledge
        # selection, the rewriter chain, DB. It is where a fix would have to land if the model
        # call is already as fast as the model gets.
        print(
            _row(
                "  everything else",
                {
                    "n": total["n"],
                    "median": max(0.0, total["median"] - coaching["median"]),
                    "p90": max(0.0, total["p90"] - coaching["p90"]),
                    "max": max(0.0, total["max"] - coaching["max"]),
                },
            )
        )

    if d["methods"]:
        llm = sum(1 for m in d["methods"] if m == "llm")
        n = len(d["methods"])
        print(f"\n  intent path: {llm}/{n} took the LLM ({100 * llm / n:.0f}%) — the rest hit a fast path and cost ~0")

    if d["cache"]:
        writes = sum(1 for r, w in d["cache"] if w)
        n = len(d["cache"])
        print(
            f"  prompt cache: {n - writes}/{n} read, {writes} wrote"
            f"{'  <- writes going quiet means traffic keeps the prefix warm; drop the 1h TTL' if writes else ''}"
        )

    if d["chars"]:
        print(f"  prompt size (last seen): {d['chars'][-1]}")
        firsts, lasts = d["chars"][0], d["chars"][-1]
        if firsts != lasts:
            print(f"  prompt size (first seen): {firsts}   <- it MOVED within this log")

    if not any(d[k] for k in ("ttfa", "total", "llm")):
        print("\nNo recognisable lines. Is this a log with [LATENCY] or [PIPELINE] in it?")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("logs", nargs="+", help="log files, or - for stdin")
    args = ap.parse_args()

    lines: list[str] = []
    for path in args.logs:
        if path == "-":
            lines.extend(sys.stdin)
        else:
            p = Path(path)
            if not p.exists():
                sys.exit(f"no such log: {path}")
            lines.extend(p.read_text(errors="replace").splitlines())

    report(parse(lines))


if __name__ == "__main__":
    main()
