#!/usr/bin/env python3
"""Scan local worn-outfit photos for break count — to find a MULTI-break photo (board #428).

grey_fit is unstable and single-break; the artifact-2 re-run and C-differentiation-via-fix-ranking
need a deliberately multi-break outfit. A+B only, per photo.
"""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

for _line in (Path(__file__).resolve().parents[1] / ".env").read_text().splitlines():
    _line = _line.strip()
    if _line and not _line.startswith("#") and "=" in _line:
        _k, _v = _line.split("=", 1)
        os.environ.setdefault(_k, _v.strip().strip('"').strip("'"))


async def scan() -> None:
    from services.reasoner import run_ab
    from services.reasoner.schema import RawRef, SubjectBlock

    for p in ["80s_fit", "grey_fit", "gym_fit", "kango_fit", "orange_fit"]:
        path = f"data/clothing_images/{p}.jpg"
        img = Path(path).read_bytes()
        subj = SubjectBlock(
            subject_type="worn_outfit",
            provenance="camera",
            garments=[],
            occasion="date night",
            utterance="how does this look for date night",
            raw_ref=RawRef(image_url=path),
        )
        try:
            ab = await run_ab(img, subj)
            b = ab.verdict.breaks
            print(
                f"{p:12s} breaks={len(b)} -> {[(x.mechanic, x.severity) for x in b]}",
                flush=True,
            )
        except Exception as e:  # pragma: no cover — diagnostic
            print(f"{p:12s} ERROR {e}", flush=True)
    print("SCAN DONE", flush=True)


if __name__ == "__main__":
    asyncio.run(scan())
