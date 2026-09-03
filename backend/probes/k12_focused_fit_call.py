"""K12 — the focused fit call. One vision question, asked properly, measured against the bundle.

WHERE THIS COMES FROM. K1 established that the physical fit claim is the one layer of the read that
is not reproducible -- 0 of 12 cells, mean modal agreement 0.49 -- while every categorical field
sits at 0.93 to 1.00. Three causes were tested and all three died: resolution has no direction,
temperature 0.0 does not help, and the model is demonstrably CAPABLE -- the same model on the same
photo at the same temperature answers a STANDALONE closed question at 0.90, three of five frames
perfectly. Putting that same closed list into the shipping emit contract recovered none of it
(0.80 off, 0.75 on). So the variable is not the rubric and not the model. It is how much else the
call is being asked at the same time.

THE THING THIS PROBE IS ACTUALLY FOR, AND IT IS THE PUSHBACK BOARD 183 INVITED. The proposed design
is ONE focused call covering every visible garment across every applicable dimension. That is four
garments times three or four dimensions -- twelve to sixteen fields. The standalone result that
motivates the whole design was ONE field. If the degradation is a function of FIELD COUNT rather
than of topic mixing, a twelve-field fit call lands nearer 0.75 than 0.90 and the design does not
work as drawn. Nobody has measured which it is, so this probe runs both shapes against each other:

    SINGLE    one dimension, one garment, one question   -- the 0.90 shape, reproduced
    FOCUSED   every visible garment, every dimension     -- the shape board 183 proposes
    (and K1's in-situ 0.75/0.80 is the third point, already measured)

If FOCUSED holds near SINGLE, the design is right and the sweep decides the model. If FOCUSED sags
toward the bundle, the finding is that focus is about field count, and the design becomes one call
per garment, or a two-field call for the dimensions that actually carry the labels.

RUBRIC. Garment-type aware, closed rungs per dimension, every dimension carrying an UNSEEN rung so
the model is never forced to guess -- which is the same discipline the visibility contract enforces
downstream, and K1 found the model will use it when offered.

USAGE
  backend/.venv311/bin/python -m probes.k12_focused_fit_call --shape focused --model gpt-4o \
      --reps 10 --out backend/evals/reasoner/k12_focused_gpt4o.json
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import collections
import json
import statistics
import sys
import time
from pathlib import Path

_REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_REPO / "backend"))
sys.path.insert(0, str(_REPO))

CACHE = _REPO / "backend" / "data" / "_verdict_photo_cache"

#: The same six frames K1 measured, so every number here sits beside one already published.
DEFAULT_FRAMES = (
    "mens_casual_winter_office_fit_31",
    "mens_casual_military_surplus_casual_outfit_11",
    "mens_casual_does_this_combination_work_09",
    "mens_fit_issue_fit_check_first_day_of_business_52",
    "mens_smart_brown_in_town_21",
    "mens_smart_paris_fit_23",
)

#: DIMENSION -> its closed rungs. Every list ends in an UNSEEN rung on purpose: K1 showed the model
#: will take an explicit not-visible option when offered one, and forcing a guess is how a frame
#: that cuts off at the hem produces a confident hem claim.
#:
#: `hem` is carried over VERBATIM from the K1 probe that measured 0.90. The others are built in its
#: shape -- physical, mutually exclusive, and stated as what you would SEE rather than as a verdict.
DIMENSIONS: dict[str, list[tuple[str, str]]] = {
    "hem": [
        ("hem clear", "stops above the shoe, no contact, a visible gap"),
        ("hem touches", "just reaches the top of the shoe, no fold"),
        ("hem breaks", "rests on the shoe and forms ONE horizontal fold"),
        ("hem stacks", "rests on the shoe and forms TWO OR MORE folds"),
        ("hem unseen", "the hem is not visible in this frame"),
    ],
    "waist": [
        ("waist at natural", "the waistband sits at the narrowest part of the torso"),
        ("waist below natural", "the waistband sits on the hips, below the natural waist"),
        ("waist above natural", "the waistband sits above the natural waist"),
        ("waist gaping", "the waistband stands away from the body with a visible gap"),
        ("waist straining", "the waistband digs in, with pulling or bunching at the closure"),
        ("waist unseen", "the waistband is not visible in this frame"),
    ],
    "shoulder": [
        ("shoulder seam on", "the shoulder seam sits on the outer edge of the shoulder"),
        ("shoulder seam past", "the seam hangs past the shoulder, onto the upper arm"),
        ("shoulder seam inside", "the seam sits inboard of the shoulder edge, pulling"),
        ("shoulder dropped by design", "an intentionally dropped shoulder, seam well down the arm"),
        ("shoulder unseen", "the shoulder seam is not visible in this frame"),
    ],
    "sleeve": [
        ("sleeve at wrist", "the cuff ends at the wrist bone"),
        ("sleeve above wrist", "the cuff ends short of the wrist, showing forearm"),
        ("sleeve past wrist", "the cuff covers part of the hand"),
        ("sleeve rolled", "the sleeve is rolled or pushed up"),
        ("sleeve unseen", "the sleeve end is not visible in this frame"),
    ],
    "chest": [
        ("chest clean", "the fabric lies flat across the chest"),
        ("chest pulling", "visible strain, gaping between buttons or pulling at a closure"),
        ("chest loose", "noticeably more fabric than the body, hanging away"),
        ("chest unseen", "the chest is not visible in this frame"),
    ],
    "length": [
        ("length at hip", "the hem of the garment ends around the hip bone"),
        ("length above hip", "it ends above the hip"),
        ("length below hip", "it ends below the hip, onto the thigh"),
        ("length tucked", "it is tucked in, so its own length cannot be judged"),
        ("length unseen", "the garment hem is not visible in this frame"),
    ],
}

#: ROLE -> the dimensions that apply. Footwear is absent: fit is not assessable on a shoe from a
#: full-body frame, and inventing a rung for it would be exactly the guess this design removes.
ROLE_DIMENSIONS: dict[str, list[str]] = {
    "bottom": ["waist", "hem"],
    "top": ["shoulder", "chest", "sleeve", "length"],
    "outerwear": ["shoulder", "chest", "sleeve", "length"],
    "full_body": ["shoulder", "waist", "length"],
}

_SYSTEM = (
    "You report how clothing physically sits on a body. You are not judging whether it looks good, "
    "whether it suits the occasion, or what the style is. You report only what is visible about the "
    "way each garment is being worn. If you cannot see something, say so with the UNSEEN rung -- "
    "that is a correct answer and guessing is not."
)


def _rungs_text(dims: list[str]) -> str:
    out = []
    for d in dims:
        rows = "\n".join(f'      "{name}" - {gloss}' for name, gloss in DIMENSIONS[d])
        out.append(f"  {d}:\n{rows}")
    return "\n".join(out)


def build_prompt(shape: str, roles: list[str]) -> tuple[str, dict]:
    """(user prompt, expected json shape). SINGLE asks one field; FOCUSED asks every applicable one."""
    if shape == "single":
        return (
            "Look ONLY at where the trouser hem meets the shoe on the person in this photo.\n"
            "Answer with exactly one of these, spelled this way:\n"
            + "\n".join(f'  "{n}" - {g}' for n, g in DIMENSIONS["hem"])
            + '\n\nReply with JSON: {"bottom": {"hem": "<one rung>"}}',
            {"bottom": ["hem"]},
        )
    plan = {r: ROLE_DIMENSIONS[r] for r in roles if r in ROLE_DIMENSIONS}
    body = "\n".join(f"{role}:\n{_rungs_text(dims)}" for role, dims in plan.items())
    shape_json = json.dumps({r: {d: "<one rung>" for d in ds} for r, ds in plan.items()})
    return (
        "For each garment listed below, report how it physically sits on the person in this photo.\n"
        "Every answer must be EXACTLY one of the rungs given for that dimension, spelled that way.\n"
        "If the garment is not present in the photo, use the UNSEEN rung for all of its dimensions.\n\n"
        f"{body}\n\nReply with JSON in exactly this shape:\n{shape_json}",
        plan,
    )


async def one_call(model: str, system: str, user: str, image: bytes, temperature: float) -> tuple[dict, float]:
    from services.llm import async_call_with_retry, get_openai_client
    from services.llm.model_router import call_openai_adaptive, provider_for_model

    provider = provider_for_model(model)
    t0 = time.monotonic()
    if provider == "openai":
        b64 = base64.standard_b64encode(image).decode()
        client = get_openai_client(model)
        resp = await call_openai_adaptive(
            lambda **kw: async_call_with_retry(client.async_client, **kw),
            model=model,
            max_tokens=600,
            temperature=temperature,
            response_format={"type": "json_object"},
            messages=[
                {"role": "system", "content": system},
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": user},
                        {
                            "type": "image_url",
                            "image_url": {"url": f"data:image/jpeg;base64,{b64}", "detail": "auto"},
                        },
                    ],
                },
            ],
        )
        text = resp.choices[0].message.content
        usage = getattr(resp, "usage", None)
        tok = (getattr(usage, "prompt_tokens", 0), getattr(usage, "completion_tokens", 0))
    elif provider == "anthropic":
        import anthropic
        import os

        client = anthropic.AsyncAnthropic(api_key=os.environ["ANTHROPIC_API_KEY"])
        b64 = base64.standard_b64encode(image).decode()
        r = await client.messages.create(
            model=model,
            max_tokens=600,
            temperature=temperature,
            system=system,
            messages=[
                {
                    "role": "user",
                    "content": [
                        {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": b64}},
                        {"type": "text", "text": user + "\n\nReply with JSON only, no prose."},
                    ],
                }
            ],
        )
        text = r.content[0].text
        tok = (r.usage.input_tokens, r.usage.output_tokens)
        await client.close()
    else:
        raise SystemExit(f"provider {provider} not wired in this probe")
    dt = time.monotonic() - t0
    try:
        start, end = text.index("{"), text.rindex("}") + 1
        parsed = json.loads(text[start:end])
    except (ValueError, json.JSONDecodeError):
        parsed = {"PARSE_FAILED": text[:200]}
    parsed["_tokens"] = tok
    return parsed, dt


def flatten(answer: dict, plan: dict) -> dict[str, str]:
    """role.dimension -> rung, with a marker rather than a hole when the model omitted one."""
    out = {}
    for role, dims in plan.items():
        got = answer.get(role) if isinstance(answer.get(role), dict) else {}
        for d in dims:
            out[f"{role}.{d}"] = str(got.get(d, "(missing)")).strip().lower()
    return out


#: $ per 1M tokens (input, output), 2026-09. Used only for the cost column; a wrong constant here
#: changes a dollar figure and nothing else.
PRICES = {
    "gpt-4o": (2.50, 10.00),
    "gpt-4o-mini": (0.15, 0.60),
    "claude-sonnet-4-6": (3.00, 15.00),
}


async def run(frames, model, shape, reps, temperature) -> dict:
    cells = {}
    for stem in frames:
        p = CACHE / stem
        if not p.is_file():
            raise SystemExit(f"frame not cached: {p}")
        image = p.read_bytes()
        roles = ["bottom", "top", "outerwear"]
        user, plan = build_prompt(shape, roles)
        rows, lat, toks = [], [], []
        for i in range(reps):
            ans, dt = await one_call(model, _SYSTEM, user, image, temperature)
            toks.append(ans.pop("_tokens", (0, 0)))
            rows.append(flatten(ans, plan))
            lat.append(dt)
            print(f"    {stem[:36]:36} {model:18} {shape:7} rep {i + 1:2}/{reps} {dt:5.1f}s", flush=True)
        fields = sorted({k for r in rows for k in r})
        agree = {}
        for f in fields:
            c = collections.Counter(r.get(f, "(missing)") for r in rows)
            modal, hits = c.most_common(1)[0]
            agree[f] = {
                "distinct": len(c),
                "modal": modal,
                "agreement": round(hits / len(rows), 3),
                "answers": dict(c),
            }
        cells[stem] = {
            "frame": stem,
            "agreement": agree,
            "p50_seconds": round(statistics.median(lat), 2),
            "p90_seconds": round(sorted(lat)[max(0, int(len(lat) * 0.9) - 1)], 2),
            "mean_prompt_tokens": round(statistics.mean(t[0] for t in toks)),
            "mean_completion_tokens": round(statistics.mean(t[1] for t in toks)),
            "per_rep": rows,
        }
    return cells


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--frames", nargs="*", default=list(DEFAULT_FRAMES))
    ap.add_argument("--model", default="gpt-4o")
    ap.add_argument("--shape", default="focused", choices=["single", "focused"])
    ap.add_argument("--reps", type=int, default=10)
    ap.add_argument("--temperature", type=float, default=0.2)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    from dotenv import load_dotenv

    load_dotenv(_REPO / "backend" / ".env")

    print(f"K12 · model={a.model} shape={a.shape} frames={len(a.frames)} reps={a.reps} temp={a.temperature}")
    cells = asyncio.run(run(a.frames, a.model, a.shape, a.reps, a.temperature))

    ins, outs = PRICES.get(a.model, (0, 0))
    mp = statistics.mean(c["mean_prompt_tokens"] for c in cells.values())
    mc = statistics.mean(c["mean_completion_tokens"] for c in cells.values())
    cost_turn = (mp * ins + mc * outs) / 1_000_000
    summary = {
        "model": a.model,
        "shape": a.shape,
        "reps": a.reps,
        "temperature": a.temperature,
        "mean_agreement": round(
            statistics.mean(f["agreement"] for c in cells.values() for f in c["agreement"].values()), 3
        ),
        "fields_reproducible": sum(1 for c in cells.values() for f in c["agreement"].values() if f["distinct"] == 1),
        "fields_total": sum(len(c["agreement"]) for c in cells.values()),
        "p50_seconds": round(statistics.median([c["p50_seconds"] for c in cells.values()]), 2),
        "p90_seconds": round(max(c["p90_seconds"] for c in cells.values()), 2),
        "cost_per_photo_turn_usd": round(cost_turn, 6),
        "cost_per_1000_turns_usd": round(cost_turn * 1000, 3),
    }
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps({"summary": summary, "cells": cells}, indent=2) + "\n")

    print(f"\nwrote {a.out}\n")
    for k, v in summary.items():
        print(f"  {k:28} {v}")


if __name__ == "__main__":
    main()
