#!/usr/bin/env python3
"""Run the full-loop sim harness (board #283 / SIM_HARNESS_PLAN.md) — FOUNDER-RUN live smoke.

Sources garment images for each persona (Mode A local folder OR Mode B SerpAPI), captures them
through the REAL internal-closet pipeline, role-plays a graded coaching conversation, builds a
blended feed on demand, and grades every stage. Writes a JSONL log + a Markdown digest to
evals/simloop/.

Needs, on your machine (the capture + feed legs are live): CV weights (FASHN/FashionCLIP) +
OPENAI_API_KEY + ANTHROPIC_API_KEY + (Mode B) SERPAPI_KEY, and a Postgres with migration 042. The
`test_sim_*` slug guardrail + episode teardown keep the DB clean (prod-is-dev for now, CD #289).

Usage (from backend/):
    python -m scripts.run_sim_harness --mode web --personas marcus,theo
    python -m scripts.run_sim_harness --mode local --folder ../evals/simloop/frames --no-judge
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

BACKEND = Path(__file__).resolve().parent.parent
DEFAULT_CACHE = BACKEND / "services" / "sim" / "harness" / "fixtures" / "images"
DEFAULT_OUT = BACKEND.parent / "evals" / "simloop"


def _source_images(persona, args, sourcer):
    from services.sim.harness.sourcer import source_local_folder

    if args.mode == "local":
        folder = Path(args.folder)
        sub = folder / persona.persona_id
        target = sub if sub.is_dir() else folder
        images = source_local_folder(target, persona_id=persona.persona_id)
    else:
        images = sourcer.source_persona_web(persona)
    if args.limit_images:
        images = images[: args.limit_images]
    return images


async def _amain(args) -> int:
    from services.sim.harness.live import build_live_episode, load_looks
    from services.sim.harness.personas import build_sim_persona, list_sim_personas
    from services.sim.harness.runner import digest, render_report, run_batch, write_episode_log, write_report
    from services.sim.harness.sourcer import Sourcer, default_fetch_fn, default_search_fn

    persona_ids = list_sim_personas() if args.personas == "all" else [p.strip() for p in args.personas.split(",")]
    variants = [v.strip() for v in args.variants.split(",")]

    sourcer = None
    if args.mode == "web":
        sourcer = Sourcer(cache_dir=args.cache_dir, search_fn=default_search_fn(), fetch_fn=default_fetch_fn)

    looks = load_looks()
    episodes = []
    for pid in persona_ids:
        base = build_sim_persona(pid, tier=args.tier)
        images = _source_images(base, args, sourcer)  # same manifest -> same images for both variants
        if not images:
            print(f"  [warn] no images sourced for {pid} — skipping")
            continue
        for variant in variants:
            persona = base if variant == "onboarded" else base.as_blank()
            episodes.append(build_live_episode(persona, images, with_judge=not args.no_judge, looks=looks))

    if not episodes:
        print("No episodes to run (no images sourced).")
        return 1

    print(f"Running {len(episodes)} episode(s)...")
    results = await run_batch(episodes)
    dig = digest(results)

    out = Path(args.out)
    stamp = args.label or "round"
    log_path = write_episode_log(results, out / f"sim_{stamp}.jsonl")
    report_path = write_report(results, dig, out / f"sim_{stamp}.md", title=f"Sim harness — {stamp}")
    print(render_report(results, dig, title=f"Sim harness — {stamp}"))
    print(f"\nLog:    {log_path}\nReport: {report_path}")
    return 0


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--mode", choices=["web", "local"], default="web", help="image source mode")
    ap.add_argument("--folder", help="Mode A: directory of images (optionally per-persona subfolders)")
    ap.add_argument("--cache-dir", default=str(DEFAULT_CACHE), help="Mode B image cache (frozen-for-images)")
    ap.add_argument("--personas", default="all", help="comma list or 'all'")
    ap.add_argument("--tier", choices=["cold", "warm"], default="cold")
    ap.add_argument("--variants", default="onboarded,blank", help="comma list: onboarded,blank")
    ap.add_argument("--no-judge", action="store_true", help="skip the LLM coaching judge (deterministic axes only)")
    ap.add_argument("--limit-images", type=int, default=0, help="cap images per persona (0 = no cap)")
    ap.add_argument("--out", default=str(DEFAULT_OUT), help="output dir for the JSONL log + report")
    ap.add_argument("--label", default="round", help="filename label for this round")
    args = ap.parse_args()
    if args.mode == "local" and not args.folder:
        ap.error("--mode local requires --folder")
    raise SystemExit(asyncio.run(_amain(args)))


if __name__ == "__main__":
    main()
