"""K2 — the round's first accuracy number against founder ground truth.

Runs each usable founder label through the FULL pipeline to the coaching output and scores what she
SAYS. Board #187 ruled that surface: the user never sees THE READ, and the founders produced these
labels by listening to her.

WHAT IT REPORTS, and none of it is blended: the founder-change hit rate split fix / elevation, per
frame, with n; and the three buckets separately -- observation errors, judgment disagreement, signal
loss. Gender tags ride as a column rather than a filter (Wahab's ruling: taste alignment on
womenswear-in-a-menswear-persona is void, occasion fit and garment judgement are not).

USAGE
  backend/.venv311/bin/python -m probes.k2_coaching --reps 3 --weighting baseline \
      --out backend/evals/reasoner/k2_baseline.json
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import statistics
import sys
import time
from pathlib import Path

_REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_REPO / "backend"))
sys.path.insert(0, str(_REPO))

CACHE = _REPO / "backend" / "data" / "_verdict_photo_cache"

#: Wahab's ruling, carried as a column. From backend/data/audit_photos/audit_manifest.json.
WOMENSWEAR = {
    "athletic_casual_fit_for_a_cool_morning_56",
    "womens_smart_today_s_work_outfit_47",
    "layered_outerwear_crop_top_winter_64",
    "womens_casual_pastel_pink_over_black_lt_3_67",
    "womens_formal_did_i_just_hit_the_5_49",
}


async def coach_once(image: bytes, occasion: str, said: str, weather: str) -> tuple[str, str, str, str]:
    """(spoken, advisor_block, artifact_text, lead).

    BOARD #195 NEEDS ALL FOUR TO SEPARATE THE THREE CAUSES OF SIGNAL LOSS, and the first version of
    this probe could not: it scored signal loss as topic-in-BLOCK-but-not-in-SPOKEN, which excludes
    cause 1 (the artifact has it and the block drops it) BY CONSTRUCTION. Capturing the artifact
    text as well is what makes cause 1 countable at all."""
    from prompts.reasoner_advisor import CHOOSE_RULE, render_advisor_block
    from services.llm.persona_client import PersonaClient
    from services.reasoner import artifact_to_dict, pipeline
    from services.reasoner.schema import SubjectBlock

    import controller.eura_persona as persona

    subject = SubjectBlock(
        subject_type="single", provenance="unknown", occasion=occasion, weather=weather, utterance=said
    )
    ab = await pipeline.run_ab(image, subject)
    art = await pipeline.run_c(
        ab,
        session_id="k2",
        turn_index=0,
        base_subject=subject,
        taste_identity={"synthesized_anchor": "clean classic, quiet professional"},
        user_id=None,
        canonical=False,
    )
    d = artifact_to_dict(art)
    block = render_advisor_block(d)
    artifact_text = json.dumps(d)
    from prompts.reasoner_advisor import compute_lead

    lead = compute_lead(d) or ""
    if not block:
        return "", "", artifact_text, lead
    user = f"He sent a photo and said: {said!r}\nOccasion: {occasion}\nWeather: {weather}\n\n{block}\n\n{CHOOSE_RULE}"
    system = persona.get_system_prompt(
        "rating", "voice", user_context_block="", coaching_context={"_primary_intent": "rate_outfit"}
    )
    c = PersonaClient("persona_response")
    try:
        r = await c.analyze_with_text_async(prompt=user, system_message=system, max_tokens=140, temperature=0.7)
    finally:
        await c.close()
    return (r.get("response", "") if isinstance(r, dict) else str(r)).strip().strip('"'), block, artifact_text, lead


async def run(reps: int) -> dict:
    from harness.taste_labels.k2_scorer import load_labels, score_turn

    cells = {}
    for row in load_labels():
        frame, code = row["frame"], row["occasion_code"]
        image = (CACHE / frame).read_bytes()
        rows, fails = [], 0
        for i in range(reps):
            try:
                spoken, block, artifact_text, lead = await coach_once(
                    image, row["occasion"], "does this work?", "60F and clear"
                )
                s = score_turn(spoken, frame, (frame, code), artifact_text=block)
                # CAUSE SEPARATION (board #195). The first version of this probe could not do it:
                # signal loss was scored as topic-in-BLOCK-but-not-in-SPOKEN, which excludes cause 1
                # -- the artifact has it and the block drops it -- BY CONSTRUCTION.
                from harness.taste_labels.k2_scorer import LABEL_TOPICS, topics_named

                wanted = set(LABEL_TOPICS.get((frame, code), ()))
                in_art = topics_named(artifact_text) & wanted
                in_blk = topics_named(block) & wanted
                in_spk = topics_named(spoken) & wanted
                s["cause_1_artifact_to_block"] = sorted(in_art - in_blk)
                s["cause_2or3_block_to_spoken"] = sorted(in_blk - in_spk)
                s["lead"] = lead
                rows.append({"spoken": spoken, "block": block, **s})
                mark = "HIT " if s["hit_primary"] else ("~   " if s["hit_any"] else "    ")
                extra = ""
                if s["observation_errors"]:
                    extra += f" !obs={s['observation_errors']}"
                if s["signal_loss"]:
                    extra += f" !lost={s['signal_loss']}"
                if s["judgment_disagreement"]:
                    extra += " !disagree"
                print(
                    f"  {frame[:34]:34} {code} {row['modality'][:4]} r{i + 1} {mark}{extra} {spoken[:66]}", flush=True
                )
            except Exception as e:  # noqa: BLE001
                fails += 1
                print(f"  {frame[:34]:34} {code} r{i + 1} FAILED {type(e).__name__}: {e}", flush=True)
        n = len(rows)
        cells[f"{frame}::{code}"] = {
            "frame": frame,
            "occasion_code": code,
            "modality": row["modality"],
            "womenswear_in_menswear_persona": frame in WOMENSWEAR,
            "label_change": row["label_change"],
            "n": n,
            "stage_failures": fails,
            "hit_primary": sum(r["hit_primary"] for r in rows),
            "hit_any": sum(r["hit_any"] for r in rows),
            "observation_errors": sum(1 for r in rows if r["observation_errors"]),
            "judgment_disagreement": sum(r["judgment_disagreement"] for r in rows),
            "signal_loss": sum(1 for r in rows if r["signal_loss"]),
            "cause_1_turns": sum(1 for r in rows if r.get("cause_1_artifact_to_block")),
            "cause_2or3_turns": sum(1 for r in rows if r.get("cause_2or3_block_to_spoken")),
            "turns": rows,
        }
    return cells


def report(cells: dict, weighting: str) -> dict:
    def agg(sel):
        cs = [c for c in cells.values() if sel(c)]
        n = sum(c["n"] for c in cs)
        if not n:
            return None
        return {
            "labels": len(cs),
            "n": n,
            "hit_primary": sum(c["hit_primary"] for c in cs),
            "hit_any": sum(c["hit_any"] for c in cs),
            "observation_errors": sum(c["observation_errors"] for c in cs),
            "judgment_disagreement": sum(c["judgment_disagreement"] for c in cs),
            "signal_loss": sum(c["signal_loss"] for c in cs),
            "hit_rate": round(sum(c["hit_primary"] for c in cs) / n, 3),
        }

    return {
        "weighting": weighting,
        "fix": agg(lambda c: c["modality"] == "fix"),
        "elevation": agg(lambda c: c["modality"] == "elevation"),
        "menswear_only": agg(lambda c: not c["womenswear_in_menswear_persona"]),
        "read_this_before_quoting_a_number": (
            "NEVER BLEND fix and elevation -- Phase J's 57.1% was 32 matches from praise frames. "
            "Gender is a COLUMN not a filter: taste alignment on womenswear-in-menswear-persona "
            "cells is void, occasion fit and garment judgement are not. Two labels are excluded by "
            "the visibility pre-pass and one for unresolved modality; 17 of 20 are scored."
        ),
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--reps", type=int, default=3)
    ap.add_argument("--weighting", default="baseline", choices=["baseline", "moderate", "aggressive"])
    ap.add_argument("--out", required=True)
    a = ap.parse_args()

    os.environ["EURA_K2_WEIGHTING"] = a.weighting
    os.environ["EURA_J05_MINOR_RUNG"] = "1"
    os.environ["EURA_K1_FOCUSED_FIT"] = "1"
    from dotenv import load_dotenv

    load_dotenv(_REPO / "backend" / ".env")
    for k, v in (("EURA_K2_WEIGHTING", a.weighting), ("EURA_J05_MINOR_RUNG", "1"), ("EURA_K1_FOCUSED_FIT", "1")):
        os.environ[k] = v

    print(f"K2 · weighting={a.weighting} reps={a.reps}")
    t0 = time.time()
    cells = asyncio.run(run(a.reps))
    rep = report(cells, a.weighting)
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps({"summary": rep, "cells": cells}, indent=2) + "\n")

    print(f"\nwrote {a.out}  ({time.time() - t0:.0f}s)\n")
    print(f"  {'bucket':16} {'labels':>7} {'n':>4} {'hit':>7} {'rate':>6} {'obs_err':>8} {'disagree':>9} {'lost':>5}")
    for k in ("fix", "elevation", "menswear_only"):
        v = rep[k]
        if not v:
            continue
        print(
            f"  {k:16} {v['labels']:>7} {v['n']:>4} {v['hit_primary']:>3}/{v['n']:<3} {v['hit_rate']:>6.2f} "
            f"{v['observation_errors']:>8} {v['judgment_disagreement']:>9} {v['signal_loss']:>5}"
        )


if __name__ == "__main__":
    main()
