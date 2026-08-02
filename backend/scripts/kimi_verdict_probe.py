#!/usr/bin/env python3
"""Kimi-vs-Sonnet probe on the REAL verdict node (board #476 item 5, findings at #502).

Runs the ACTUAL B prompt (build_verdict_prompt) — not a toy question — because the thing being
tested is whether Kimi can be THE VERDICT NODE, and B's contract is a large strict-JSON emission.
A model that reads a photo nicely but cannot hold the contract is not a candidate.

EACH MODEL AT ITS SHIPPABLE SETTING (the #502 (d) recommendation, pending CD): Sonnet at
temperature 0.2, Kimi at its forced 1.0 — because kimi-k3 rejects any other temperature, so 1.0 IS
what shipping Kimi means. Comparing each arm's own flicker answers the question we actually have
("would verdicts flip more than today?") rather than one that cannot be run.

Reports, per model: JSON-parse success rate, disposition stability across passes, break-count
stability, latency, tokens. Usage:
    python -m scripts.kimi_verdict_probe --env <path-to-.env> [--outfits 3] [--passes 3]
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import os
import statistics
import sys
import time
import urllib.error
import urllib.request
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

KIMI_MODEL = "kimi-k3"
KIMI_URL = "https://api.moonshot.ai/v1/chat/completions"
# Generous on purpose (#502 finding 2): kimi-k3 spends completion tokens on reasoning BEFORE it
# writes content, and a tight cap returns an empty string with finish_reason="length" — which reads
# as "the model produced nothing" when it is really "the harness did not let it finish thinking".
KIMI_MAX_TOKENS = 8000


def _load_env(path: str) -> None:
    for line in Path(path).read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k, v.strip().strip('"').strip("'"))


def _parse_json(text: str) -> dict | None:
    t = (text or "").strip()
    if t.startswith("```"):
        t = t.split("```")[1] if "```" in t[3:] else t.strip("`")
        t = t[4:] if t.startswith("json") else t
    try:
        return json.loads(t.strip())
    except Exception:
        # A reasoning model often wraps the object in prose. Salvage the outermost object so a
        # "did it hold the contract" verdict is about the CONTENT, not about stray commentary.
        i, j = t.find("{"), t.rfind("}")
        if i >= 0 and j > i:
            try:
                return json.loads(t[i : j + 1])
            except Exception:
                return None
        return None


def _shape_ok(block: dict | None) -> tuple[bool, list[str]]:
    """Does it carry what everything downstream reads off B?"""
    if not isinstance(block, dict):
        return False, ["not-an-object"]
    missing = [k for k in ("mechanics", "breaks", "verdict", "occasion_floor", "aesthetic") if k not in block]
    mech = block.get("mechanics")
    if isinstance(mech, dict):
        missing += [f"mechanics.{m}" for m in ("proportion", "color", "fit", "layering") if m not in mech]
    return (not missing), missing


def kimi_verdict(system: str, user: str, image_b64: str) -> tuple[float, str, dict]:
    body = {
        "model": KIMI_MODEL,
        "max_tokens": KIMI_MAX_TOKENS,
        "messages": [
            {"role": "system", "content": system},
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": user},
                    {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{image_b64}"}},
                ],
            },
        ],
    }
    req = urllib.request.Request(
        KIMI_URL,
        data=json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {os.environ['MOONSHOT_API_KEY']}", "Content-Type": "application/json"},
    )
    t0 = time.time()
    try:
        d = json.load(urllib.request.urlopen(req, timeout=300))
    except urllib.error.HTTPError as e:
        return time.time() - t0, "", {"error": e.read().decode()[:200]}
    el = time.time() - t0
    ch = d["choices"][0]
    u = d.get("usage", {}) or {}
    return (
        el,
        (ch["message"].get("content") or ""),
        {
            "finish": ch.get("finish_reason"),
            "out": u.get("completion_tokens"),
            "reasoning": (u.get("completion_tokens_details") or {}).get("reasoning_tokens"),
        },
    )


async def sonnet_verdict(system: str, user: str, image_bytes: bytes) -> tuple[float, str, dict]:
    from anthropic import AsyncAnthropic

    c = AsyncAnthropic(api_key=os.environ["ANTHROPIC_API_KEY"], timeout=180.0)
    t0 = time.time()
    r = await c.messages.create(
        model="claude-sonnet-4-6",
        max_tokens=2000,
        temperature=0.2,  # B's shippable setting
        system=system,
        messages=[
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": user},
                    {
                        "type": "image",
                        "source": {
                            "type": "base64",
                            "media_type": "image/jpeg",
                            "data": base64.b64encode(image_bytes).decode(),
                        },
                    },
                ],
            }
        ],
    )
    await c.close()
    return time.time() - t0, "".join(b.text for b in r.content if b.type == "text"), {"out": r.usage.output_tokens}


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--env", required=True)
    ap.add_argument("--outfits", type=int, default=3)
    ap.add_argument("--passes", type=int, default=3)
    args = ap.parse_args()
    _load_env(args.env)

    from services.reasoner import phases
    from services.reasoner.prompts import build_verdict_prompt
    from services.reasoner.schema import RawRef, SubjectBlock

    photos = sorted(Path("data/clothing_images").glob("*_fit.jpg"))[: args.outfits]
    print(f"outfits={[p.name for p in photos]} passes={args.passes}\n")

    results: dict[str, list] = {"kimi": [], "sonnet": []}
    for photo in photos:
        img = photo.read_bytes()
        subject = SubjectBlock(
            subject_type="worn_outfit", provenance="camera", occasion="a night out", raw_ref=RawRef()
        )
        perception_d, _ = await phases.run_perception(img, subject)  # A runs ONCE per outfit
        system, user = build_verdict_prompt(subject, perception_d, "")
        b64 = base64.b64encode(img).decode()

        for p in range(args.passes):
            el, txt, meta = kimi_verdict(system, user, b64)
            block = _parse_json(txt)
            ok, missing = _shape_ok(block)
            results["kimi"].append(
                {
                    "photo": photo.name,
                    "latency": el,
                    "parsed": block is not None,
                    "shape_ok": ok,
                    "missing": missing,
                    "disposition_inputs": {
                        "breaks": len(block.get("breaks") or []) if block else None,
                        "floor": ((block.get("occasion_floor") or {}).get("resolved") if block else None),
                    },
                    **meta,
                }
            )
            print(f"  kimi   {photo.name} p{p + 1}: {el:5.1f}s parsed={block is not None} shape={ok} {meta}")

            el, txt, meta = await sonnet_verdict(system, user, img)
            block = _parse_json(txt)
            ok, missing = _shape_ok(block)
            results["sonnet"].append(
                {
                    "photo": photo.name,
                    "latency": el,
                    "parsed": block is not None,
                    "shape_ok": ok,
                    "missing": missing,
                    "disposition_inputs": {
                        "breaks": len(block.get("breaks") or []) if block else None,
                        "floor": ((block.get("occasion_floor") or {}).get("resolved") if block else None),
                    },
                    **meta,
                }
            )
            print(f"  sonnet {photo.name} p{p + 1}: {el:5.1f}s parsed={block is not None} shape={ok} {meta}")

    print("\n" + "=" * 78)
    for arm, rows in results.items():
        lat = [r["latency"] for r in rows]
        parsed = sum(r["parsed"] for r in rows)
        shaped = sum(r["shape_ok"] for r in rows)
        print(f"\n{arm.upper()}  n={len(rows)}")
        print(f"  JSON parsed : {parsed}/{len(rows)}   contract shape ok: {shaped}/{len(rows)}")
        if any(r["missing"] for r in rows):
            print(f"  missing keys: {Counter(k for r in rows for k in r['missing']).most_common(6)}")
        print(f"  latency     : min {min(lat):.1f}s / mean {statistics.mean(lat):.1f}s / max {max(lat):.1f}s")
        for photo in {r["photo"] for r in rows}:
            per = [r["disposition_inputs"] for r in rows if r["photo"] == photo]
            breaks = [d["breaks"] for d in per]
            floors = [d["floor"] for d in per]
            flick = len(set(breaks)) > 1 or len(set(floors)) > 1
            print(f"  {photo:16s} breaks={breaks} floor={floors} {'FLICKER' if flick else 'stable'}")

    out = Path("../evals/reasoner/kimi_probe.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(results, indent=2), encoding="utf-8")
    print(f"\nwrote {out}")


if __name__ == "__main__":
    asyncio.run(main())
