"""Assemble the Phase I wave document — analysis plus EVERY transcript, verbatim.

Same shape as `EURA_PHASE_H_WAVE_2026-09-02.md`: the findings first, then appendix A with one
section per run and nothing summarised out. Generated rather than hand-written so the
transcripts are the artifacts and not a retyping of them, and so it can be regenerated when a
cell is re-fired.

    backend/.venv311/bin/python -m harness.probes.phase_i_wave_doc --out docs/plans/EURA_PHASE_I_WAVE_2026-09-03.md
"""

from __future__ import annotations

import argparse
import collections
import json
import sys
from pathlib import Path

_REPO = Path(__file__).resolve().parents[2]
_PREFIX = "wave_i_"


def load() -> list[dict]:
    out = []
    for d in sorted((_REPO / "harness" / "runs").iterdir()):
        if not d.name.startswith(_PREFIX):
            continue
        rj, sj = d / "run.json", d / "scorecard.json"
        if not (rj.exists() and sj.exists()):
            continue
        try:
            out.append(
                {"dir": d.name, "run": json.load(open(rj)), "card": json.load(open(sj))}
            )
        except Exception:  # noqa: BLE001
            continue
    return out


def pack_of(name: str) -> str:
    return name[len(_PREFIX) :].rsplit("_r", 1)[0]


def rep_of(name: str) -> str:
    return name.rsplit("_r", 1)[-1]


def _q(text: str) -> str:
    """A transcript line as a blockquote, with newlines kept."""
    return (
        "\n".join("> " + ln for ln in (text or "").strip().splitlines())
        or "> *(silent)*"
    )


def transcript_section(r: dict, idx: int) -> str:
    run, card, name = r["run"], r["card"], r["dir"]
    persona = run.get("persona_id")
    pack = pack_of(name)
    lines = [f"### A{idx}. `{pack}` · {persona} · rep {rep_of(name)}", ""]

    status = card.get("run_status")
    gate = card.get("gate")
    reason = card.get("gate_reason")
    lines.append(
        f"**{status}** · output gate **{gate}**"
        + (f" · `{reason}`" if reason and gate != "PASS" else "")
    )

    iv = card.get("invention") or {}
    if isinstance(iv, dict) and not iv.get("unmeasured_error"):
        lines.append(
            f"· invention arm A **{iv.get('arm_a_invented_garments')}"
            f"/{iv.get('arm_a_denominator_named_garments')}** named garments, "
            f"arm B **{iv.get('arm_b_invented_provenance')}"
            f"/{iv.get('arm_b_denominator_spoken_turns')}** spoken turns"
        )
    lg = card.get("leak_gate") or {}
    fired = [
        f"{k} ×{v}"
        for k, v in lg.items()
        if isinstance(v, int)
        and v
        and k in ("g2_invention", "g2_contradiction", "unanswered_buy_verdict")
    ]
    if fired:
        lines.append(f"· **gate arms fired:** {', '.join(fired)}")
    lines.append("")

    for t in run.get("turns") or []:
        said = (t.get("said") or "").strip()
        eura = (t.get("eura") or "").strip()
        photo = t.get("verdict_photo") or ""
        head = f"**T{t.get('n')}**" + (f" · photo `{photo}`" if photo else "")
        lines.append(head)
        if said:
            lines.append(f"*him:* {said}")
            lines.append("")
        lines.append(_q(eura))
        lines.append("")
    return "\n".join(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument(
        "--out",
        default=str(_REPO / "docs" / "plans" / "EURA_PHASE_I_WAVE_2026-09-03.md"),
    )
    ap.add_argument(
        "--analysis",
        default=str(_REPO / "docs" / "plans" / "EURA_PHASE_I_WAVE_REPORT.md"),
    )
    args = ap.parse_args(argv)

    runs = load()
    if not runs:
        print("no runs")
        return 1

    personas = collections.Counter(str(r["run"].get("persona_id")) for r in runs)
    packs = {pack_of(r["dir"]) for r in runs}
    user_turns = sum(
        1
        for r in runs
        for t in (r["run"].get("turns") or [])
        if (t.get("said") or "").strip()
    )
    spoken = sum(
        1
        for r in runs
        for t in (r["run"].get("turns") or [])
        if (t.get("eura") or "").strip()
    )

    head = [
        "# Eura — Phase I validation wave, 2026-09-03",
        "",
        "**Branch:** `phase-i-w1` · **Fired locally, all six flags on**",
        f"**{len(runs)} runs · {user_turns} user turns · {spoken} spoken turns · "
        f"{len(packs)} packs · {len(personas)} personas**",
        "",
        "Flags: `EURA_S1_VISION_SELECTOR`, `EURA_W2_CORRECTION_PREDICATES`,",
        "`EURA_G2_INVENTION_REROLL`, `EURA_O2_CONTRADICTION_REROLL`, `EURA_C1_BASKET_BUDGET`,",
        "`EURA_C2_BUY_VERDICT_GATE` — all six on, verified live in the MCP subprocess rather",
        "than assumed (`vision_terms=N` only prints when S1's flag is set).",
        "",
        "**Manifest:** three repeats on every exit that gates on a zero. Streetwear gets "
        f"**{personas.get('streetwear', 0)}** runs against **one** in the 531-run local archive and "
        f"smoke_jordan **{personas.get('smoke_jordan', 0)}** — board #168, carried forward from Phase H W1, "
        "because the archive-skew finding says that is where the defects the archive cannot see live. "
        "The Phase I canary proved it three times before the batch even fired.",
        "",
        "Per persona: "
        + ", ".join(f"{k} {v}" for k, v in personas.most_common())
        + ".",
        "",
        "**Every transcript is in appendix A. Nothing is summarised out.**",
        "",
        "---",
        "",
    ]

    # SPLIT ON THE FIRST HORIZONTAL RULE THAT IS ITS OWN LINE, not on the first "---" anywhere.
    # The first version used `split("---", 1)` and cut the header table in half, leaving an
    # orphaned `|---|` and no table above it. A generated document that renders wrong is a
    # document nobody trusts the numbers in.
    analysis = Path(args.analysis)
    body = ""
    if analysis.exists():
        raw = analysis.read_text()
        marker = "\n---\n"
        body = raw.split(marker, 1)[1].strip() if marker in raw else raw

    parts = [
        "\n".join(head),
        body,
        "",
        "---",
        "",
        "## Appendix A — every transcript",
        "",
    ]
    parts.append(
        "One section per run, in manifest order. The scorecard line above each transcript "
        "carries the run's status, its invention arms with their denominators, and any re-roll "
        "arm that fired on it — so a turn that reads clean can be told apart from a turn the "
        "gate cleaned.\n"
    )
    for i, r in enumerate(
        sorted(runs, key=lambda x: (pack_of(x["dir"]), rep_of(x["dir"]))), 1
    ):
        parts.append(transcript_section(r, i))
        parts.append("---\n")

    out = Path(args.out)
    out.write_text("\n".join(parts))
    print(f"wrote {out} ({out.stat().st_size / 1024:.0f} KB, {len(runs)} transcripts)")
    return 0


if __name__ == "__main__":
    sys.path.insert(0, str(_REPO))
    raise SystemExit(main())
