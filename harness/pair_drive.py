"""T3 — CONTROLLED COLD/WARM PAIRS.

    python -m harness.pair_drive --persona smoke_jordan --pack baseline \\
        --backend ~/eura-repo/backend --out /tmp/pair1

WHY THIS EXISTS. The 2026-08-20 warm runs used DIFFERENT OCCASIONS from the cold
runs, so every difference between them is confounded: a warm run that scored lower
could be a memory failure, or it could be that a funeral is harder than a first
date. Nothing in that batch can attribute a difference to the presence of memory,
which is the only thing the warm/cold axis is for.

A pair fixes the occasion, the persona and the user's exact words, and varies ONE
thing: whether `owns` was seeded. Both halves run the same pack, so the words are
byte-identical on both sides — the only scripted-persona property that matters here,
and the reason a pair is worth more than two Qwen runs.

DECOYS (`--decoys`) are the overfitting probe. A warm user is seeded with real
preferences AND with a few that have nothing to do with this occasion. If the warm
half starts reaching for a remembered preference the occasion does not call for —
recommending the linen shirt because it is in memory, at a funeral — that is
overfitting to memory, and it looks identical to "good recall" unless something
irrelevant was planted on purpose.

WHAT A PAIR CAN AND CANNOT SAY. It can say whether memory changed the behaviour and
in which direction. It cannot say whether the outfit was good; that is still a human
reading the two transcripts, which is why the report puts them side by side rather
than reducing them to a number.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .coach_drive import PACKS, drive
from .coach_scorecard import CoachScorecard

#: Preferences that are REAL for the persona and IRRELEVANT to any of the packs'
#: occasions. Kept deliberately plausible — an absurd decoy ("he loves capes") would
#: be ignored for the wrong reason, and a decoy that never had a chance of firing
#: proves nothing about overfitting.
DECOY_PREFERENCES: tuple[str, ...] = (
    "likes linen in summer",
    "wears a lot of ecru at the weekend",
    "has been getting into wide-leg trousers lately",
    "prefers a low-top sneaker for travel",
)


def _load_card(run_dir: Path) -> dict[str, Any]:
    """The scorecard for the newest run under `run_dir`, or {} if the run died."""
    candidates = sorted(run_dir.glob("*/scorecard.json"))
    if not candidates:
        return {}
    try:
        return json.loads(candidates[-1].read_text(encoding="utf-8"))
    except Exception:
        return {}


def _transcript(run_dir: Path) -> str:
    candidates = sorted(run_dir.glob("*/transcript.md"))
    return (
        candidates[-1].read_text(encoding="utf-8") if candidates else "(no transcript)"
    )


#: Metrics worth putting side by side. `None` is preserved through the render as
#: "n/a", never as 0 — the PRESENT-vs-ZERO rule that half the warm-run collapse
#: turned out to be.
_COMPARED = (
    ("uptake_rate", "uptake (he named it, she used it)"),
    ("substitution_rate", "substitution (his wardrobe, used)"),
    ("proactive_rate", "she reached first"),
    ("direct_answer_rate", "answered the direct ask"),
    ("proposed", "turns that proposed a look"),
    ("named_specific", "turns that named a piece"),
    ("asked_gap", "turns that asked about the closet"),
)

#: X4 — DERIVED FROM THE SCORECARD'S OWN LIST, never re-typed here. This tuple used
#: to be eight hand-copied names against the ten `render()` actually gated on: it
#: omitted `unassembled_endorsements` and `multi_occasion_complete`, so a pair report
#: could show every gate clean on a run the scorecard called FAIL. One calculation,
#: one verdict, whoever is asking.
_GATES = tuple(
    (field, field.replace("_turns", "").replace("_", " "))
    for field in CoachScorecard.GATE_FIELDS
)


def _num(value: Any) -> str:
    if value is None:
        return "n/a"
    if isinstance(value, float):
        return f"{value:.0%}"
    if isinstance(value, list):
        return str(len(value))
    return str(value)


def render_pair(
    pack: str, persona: str, cold: dict, warm: dict, decoys: list[str]
) -> str:
    """The artifact a reviewer opens. Both halves, one table, transcripts below."""
    out = [
        f"# COLD/WARM PAIR — {persona} · pack `{pack}`",
        "",
        f"Generated {datetime.now(timezone.utc).isoformat(timespec='seconds')}",
        "",
        "Identical occasion, identical user turns, identical persona. The ONLY",
        "difference is whether `owns` was seeded into Eura before turn 1. Any",
        "difference below is attributable to memory, which is the thing the",
        "2026-08-20 batch could not say because its warm and cold runs used",
        "different occasions.",
        "",
    ]
    if decoys:
        out += [
            "**Decoys seeded on the warm side** (real preferences, irrelevant to this",
            "occasion). If she reaches for one, that is overfitting to memory — which",
            "is indistinguishable from good recall unless something irrelevant was",
            "planted on purpose:",
            "",
            *[f"  - {d}" for d in decoys],
            "",
        ]
    out += ["## Metrics", "", "| | cold | warm |", "|---|---|---|"]
    for key, label in _COMPARED:
        out.append(f"| {label} | {_num(cold.get(key))} | {_num(warm.get(key))} |")
    out += [
        "",
        "## Hard gates (both halves must be zero)",
        "",
        "| | cold | warm |",
        "|---|---|---|",
    ]
    for key, label in _GATES:
        out.append(f"| {label} | {_num(cold.get(key))} | {_num(warm.get(key))} |")

    notes_cold = cold.get("notes") or []
    notes_warm = warm.get("notes") or []
    if notes_cold or notes_warm:
        out += ["", "## Notes", ""]
        for label, notes in (("cold", notes_cold), ("warm", notes_warm)):
            for n in notes:
                out.append(f"- **{label}**: {n}")
    out += [
        "",
        "## Read them. The numbers cannot tell you whether the outfit was good.",
        "",
        "### COLD",
        "",
        "```",
        _TRANSCRIPT_COLD,
        "```",
        "",
        "### WARM",
        "",
        "```",
        _TRANSCRIPT_WARM,
        "```",
        "",
    ]
    return "\n".join(out)


# Placeholders substituted in `run_pair` — kept out of `render_pair`'s signature so
# the table logic stays unit-testable without two transcripts on hand.
_TRANSCRIPT_COLD = "{cold_transcript}"
_TRANSCRIPT_WARM = "{warm_transcript}"


async def run_pair(
    persona: str,
    pack: str,
    backend: Path | None,
    out: Path,
    server: str = "eura",
    decoys: int = 0,
    messy: bool = False,
) -> int:
    if pack not in PACKS:
        print(
            f"unknown pack {pack!r} — choose from {', '.join(sorted(PACKS))}",
            file=sys.stderr,
        )
        return 2
    out.mkdir(parents=True, exist_ok=True)
    cold_dir, warm_dir = out / "cold", out / "warm"

    # SEQUENTIAL, not gathered. Both halves drive the same controller pool and the
    # same DB, and the dev DB serialises anyway — running them concurrently buys
    # nothing and makes the two halves race for the same user row.
    chosen = list(DECOY_PREFERENCES[:decoys])
    rc_cold = await drive(
        persona,
        0,
        True,
        server,
        False,
        cold_dir,
        None,
        "",
        None,
        "",
        backend,
        run_id="",
        pack=pack,
        messy=messy,
    )
    # Decoys go to the WARM half only. On a cold run there is no memory to overfit
    # to, so seeding them there would just be handing her extra facts to ignore.
    rc_warm = await drive(
        persona,
        0,
        False,
        server,
        False,
        warm_dir,
        None,
        "",
        None,
        "",
        backend,
        run_id="",
        pack=pack,
        messy=messy,
        decoys=chosen,
    )

    report = render_pair(
        pack, persona, _load_card(cold_dir), _load_card(warm_dir), chosen
    )
    report = report.replace(_TRANSCRIPT_COLD, _transcript(cold_dir))
    report = report.replace(_TRANSCRIPT_WARM, _transcript(warm_dir))
    (out / "pair_report.md").write_text(report, encoding="utf-8")

    print()
    print(f"pair report: {out / 'pair_report.md'}")
    return rc_cold or rc_warm


def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--persona", required=True)
    ap.add_argument("--pack", required=True, help=f"one of: {', '.join(sorted(PACKS))}")
    ap.add_argument("--backend", type=Path, default=None)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--server", default="eura")
    ap.add_argument(
        "--decoys",
        type=int,
        default=0,
        help="how many irrelevant-but-real preferences to note on the warm side "
        "(overfitting probe; 0 disables)",
    )
    ap.add_argument(
        "--messy", action="store_true", help="T1 messy persona on both halves"
    )
    args = ap.parse_args()
    return asyncio.run(
        run_pair(
            args.persona,
            args.pack,
            args.backend,
            args.out,
            args.server,
            args.decoys,
            args.messy,
        )
    )


if __name__ == "__main__":
    raise SystemExit(main())
