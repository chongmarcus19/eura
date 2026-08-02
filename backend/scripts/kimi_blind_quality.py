#!/usr/bin/env python3
"""BLINDED read-quality comparison, Kimi vs Sonnet, on the real B prompt (board #503 follow-up).

The speed decision is already made (#503: Kimi is 2.2x slower, do not swap). This answers the
separate question — is the READ any good — and it is a FOUNDER question. CODE does not self-grade
taste (standing rule, #354/#356), so this script produces a BLINDED ARTIFACT and no opinion:

  - both arms score the SAME perception per outfit, so any difference is B and not a different
    starting read;
  - the two reads are labelled ARM 1 / ARM 2 with the order SHUFFLED PER OUTFIT, so a grader cannot
    learn "the first one is always X" halfway down the page;
  - the key is written to a SEPARATE file, so the artifact can be read without spoiling it.

Usage:  python -m scripts.kimi_blind_quality --env <path-to-.env>
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import os
import random
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts.kimi_verdict_probe import _load_env, _parse_json, kimi_verdict, sonnet_verdict  # noqa: E402


def _render(block: dict | None) -> str:
    if not isinstance(block, dict):
        return "  (no usable read)\n"
    mech = block.get("mechanics") or {}
    lines = [
        f"  READ: {block.get('verdict', {}).get('judgment', '')}",
        f"  CARRYING IT: {block.get('whats_carrying_it', '')}",
        f"  AESTHETIC: {block.get('aesthetic')}   INTENT: {block.get('intent', '')}",
        f"  WHERE IT BELONGS: {block.get('occasion_read', '')}",
        "  MECHANICS:",
    ]
    for m in ("proportion", "color", "fit", "layering"):
        n = mech.get(m) or {}
        lines.append(f"    - {m} [{n.get('status', '?')}]: {n.get('assessment', '')}")
    breaks = block.get("breaks") or []
    lines.append(f"  BREAKS ({len(breaks)}):" if breaks else "  BREAKS: none")
    for b in breaks:
        lines.append(f"    - [{b.get('severity')}] ({b.get('mechanic')}) {b.get('what')}")
    floor = block.get("occasion_floor") or {}
    lines.append(f"  OCCASION FLOOR: {floor.get('resolved')} (for {floor.get('for_occasion')})")
    return "\n".join(lines) + "\n"


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--env", required=True)
    ap.add_argument("--occasion", default="a night out")
    ap.add_argument("--seed", type=int, default=7)
    args = ap.parse_args()
    _load_env(args.env)
    rng = random.Random(args.seed)

    from services.reasoner import phases
    from services.reasoner.prompts import build_verdict_prompt
    from services.reasoner.schema import RawRef, SubjectBlock

    photos = sorted(Path("data/clothing_images").glob("*_fit.jpg"))
    out_md, key = [], {}
    out_md.append("# BLINDED READ-QUALITY COMPARISON — the verdict node\n")
    out_md.append(
        "Two models, the SAME perception per outfit, the real B prompt. Arm order is shuffled per\n"
        "outfit; the key is in kimi_blind_quality.key.json. The speed question is settled (#503 —\n"
        "one arm is 2.2x slower); this is only about whether the READ is any good.\n\n"
        "For each outfit: which read would you rather Eura spoke from, and why?\n"
    )

    for photo in photos:
        img = photo.read_bytes()
        subject = SubjectBlock(
            subject_type="worn_outfit", provenance="camera", occasion=args.occasion, raw_ref=RawRef()
        )
        perception_d, _ = await phases.run_perception(img, subject)
        system, user = build_verdict_prompt(subject, perception_d, "")
        b64 = base64.b64encode(img).decode()

        t0 = time.time()
        _, ktxt, _ = kimi_verdict(system, user, b64)
        _, stxt, _ = await sonnet_verdict(system, user, img)
        reads = {"kimi": _parse_json(ktxt), "sonnet": _parse_json(stxt)}

        order = ["kimi", "sonnet"]
        rng.shuffle(order)
        key[photo.name] = {"ARM 1": order[0], "ARM 2": order[1]}
        garments = "; ".join(f"{g.get('role')}: {g.get('description')}" for g in (perception_d.get("garments") or []))
        out_md.append(f"\n---\n\n## {photo.name}\n\nOccasion asked about: **{args.occasion}**\n")
        out_md.append(f"Perception (shared by both arms): {garments}\n")
        for i, arm in enumerate(order, start=1):
            out_md.append(f"\n### ARM {i}\n```\n{_render(reads[arm])}```\n")
        print(f"{photo.name}: done ({time.time() - t0:.0f}s)")

    md = Path("../evals/reasoner/kimi_blind_quality.md")
    md.parent.mkdir(parents=True, exist_ok=True)
    md.write_text("\n".join(out_md), encoding="utf-8")
    Path("../evals/reasoner/kimi_blind_quality.key.json").write_text(json.dumps(key, indent=2), encoding="utf-8")
    print(f"\nwrote {md} (+ .key.json — do not open until graded)")


if __name__ == "__main__":
    asyncio.run(main())
