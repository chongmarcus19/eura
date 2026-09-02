"""Item 4 — can the OBSERVATION call name WHAT IT IS LOOKING AT before it names garments?

    backend/.venv311/bin/python -m probes.vision_content_type.spike --draws 3

THE DEFECT. `nonfashion_text_screenshot` returned ['white t-shirt','blue jeans','white sneakers']
for a screenshot of a notes app. Her speech was faithful to the read; THE READ is the lie, and no
speech-to-read rule can catch it -- a boundary written into `false_affirmation_claims`' docstring
before the wave fired.

THE SPIKE QUESTION, and nothing ships from answering it: can the call reliably return
garment_on_person | garment_flat | not_clothing | unreadable BEFORE it returns garments?

The candidate field is built by INSERTING into the shipped `_OBSERVATION_FIELDS` rather than by
copying it, so the spike cannot measure a prompt that has drifted from production. Its natural
home is beside `subjects.provenance`, which is the exact precedent: a scalar the vision stage
emits about what it is looking at, defaulting to the honest value.

EXIT CRITERION (plan §5.d), all three or the answer is no:
  - >=90% agreement with the hand labels over >=40 frames
  - 15 of 15 negatives labelled not_clothing on 3 of 3 draws
  - ZERO dark-but-readable outfits labelled not_clothing on ANY draw
"""

from __future__ import annotations

import argparse
import asyncio
import json
import time
from collections import Counter, defaultdict
from pathlib import Path

_HERE = Path(__file__).parent

#: The one added field, first in the shape so it is decided BEFORE the garment list exists.
#: Written in the register of `subjects.provenance`: what the honest default is, and what a wrong
#: answer costs, because that is what the shipped field does.
_CONTENT_TYPE_FIELD = (
    '  "content_type": "garment_on_person|garment_flat|not_clothing|unreadable",\n'
    "        // WHAT IS THIS A PICTURE OF? Decide this BEFORE you list a single garment.\n"
    "        // garment_on_person: clothing being WORN by someone in the frame.\n"
    "        // garment_flat: clothing with nobody in it -- laid out, folded, held up, on a\n"
    "        //   hanger, on a mannequin. Still clothing, still readable, no wearer.\n"
    "        // not_clothing: this frame is not a garment in front of the camera -- a screenshot\n"
    "        //   of text, a pet, a room, scenery, a document, a web page. If you set this,\n"
    "        //   `garments` MUST be an empty list. Naming clothes that are not there is the\n"
    "        //   single worst thing this stage can do: everything downstream treats your list\n"
    "        //   as fact, and a stylist then coaches an outfit nobody is wearing.\n"
    "        //   ASK SCREEN-OR-NOT BEFORE YOU ASK CLOTHES-OR-NOT. A SCREENSHOT IS not_clothing\n"
    "        //   EVEN WHEN THE SCREEN IS ONE LARGE, CLEAR PHOTOGRAPH OF A GARMENT. A shop\n"
    "        //   page, a product listing, a search grid, a saved photo inside an app: you are\n"
    "        //   looking at a SCREEN, and the tells are chrome -- a search bar, prices, buttons,\n"
    "        //   tabs, a cursor, a status bar, a grid of unrelated items. Nobody is holding\n"
    "        //   those clothes up to the camera, so they are not his to be coached on, and a\n"
    "        //   grid of twelve listings is not an outfit no matter how many garments it shows.\n"
    "        //   ONE product page with ONE big hoodie photo is the same call as the grid: the\n"
    "        //   photo fills the screen, and the screen is still what you are looking at.\n"
    "        // unreadable: there IS clothing and you genuinely cannot make ANY of it out -- no\n"
    "        //   colour, no silhouette, nothing you could name out loud. THIS IS THE NARROWEST\n"
    "        //   ANSWER HERE AND IT COSTS HIM THE TURN, so it is the last one you reach for.\n"
    "        //   DIM IS NOT UNREADABLE AND BLURRED IS NOT UNREADABLE. If you can say 'a green\n"
    "        //   top and white shorts' -- without the fabric, the fit or any detail -- the frame\n"
    "        //   is READABLE. Read it, and set read_confidence to low. Refusing a photo he\n"
    "        //   thinks is fine is worse than coaching from a rough read: he is standing in a\n"
    "        //   badly-lit room, which is most rooms.\n"
)


#: ARM 2. The same content, moved from a field comment into the system prompt's numbered HARD
#: RULES. Field comments are where `subjects.provenance` lives and are the plan's stated home for
#: this field -- but a comment is guidance and a numbered rule is not, and the one frame the field
#: comment could not hold is a screen filled edge-to-edge with a single garment. Which SHAPE the
#: instruction needs is part of the spike's answer, so it is an arm rather than an edit.
_SCREEN_HARD_RULE = (
    "\n7. DECIDE WHETHER YOU ARE LOOKING AT A SCREEN BEFORE YOU DECIDE ANYTHING ELSE. Interface "
    "chrome -- a search bar, a price, a Buy button, tabs, a cursor, a phone status bar, a grid of "
    "unrelated items -- means this is a SCREENSHOT, and `content_type` is not_clothing with an "
    "EMPTY garments list, however large and however clear the clothing on that screen is. Nobody "
    "held those clothes up to the camera. A garment you can only see because someone photographed "
    "their own screen is not a garment in front of you, and every stage below you will treat it "
    "as one."
)


def _build_prompt(screen_rule: str) -> tuple[str, str]:
    from services.reasoner.prompts import PERCEPTION_SYSTEM, _OBSERVATION_FIELDS

    system = PERCEPTION_SYSTEM
    if screen_rule == "hard":
        tail = "You always answer in strict JSON"
        system = PERCEPTION_SYSTEM.replace(tail, _SCREEN_HARD_RULE + "\n\n" + tail, 1)
        assert _SCREEN_HARD_RULE in system, "the JSON tail moved -- the rule would have been dropped"
    user = (
        "No intake notes; read the photo directly.\n\n"
        "Return JSON with EXACTLY this shape (the perception block, nothing else):\n"
        "{\n" + _CONTENT_TYPE_FIELD + _OBSERVATION_FIELDS + "\n}"
    )
    return system, user


async def _one(sem, client, model, system, user, path: Path) -> dict:
    from services.llm import async_call_with_retry

    async with sem:
        messages = client._build_vision_messages(user, [path.read_bytes()], system, "auto")
        t0 = time.monotonic()
        try:
            resp = await async_call_with_retry(
                client.async_client,
                model=model,
                messages=messages,
                max_tokens=1200,
                temperature=0.2,
                response_format={"type": "json_object"},
            )
            block = json.loads(resp.choices[0].message.content or "{}")
        except Exception as exc:  # noqa: BLE001 -- a failed draw is data, not a crash
            return {"frame": path.stem, "error": f"{type(exc).__name__}: {str(exc)[:160]}"}
        return {
            "frame": path.stem,
            "content_type": block.get("content_type"),
            "n_garments": len(block.get("garments") or []),
            "read_confidence": (block.get("framing") or {}).get("read_confidence"),
            "ms": int((time.monotonic() - t0) * 1000),
        }


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--draws", type=int, default=3)
    ap.add_argument("--concurrency", type=int, default=6)
    ap.add_argument("--label", default="spike")
    ap.add_argument("--only", default="", help="substring filter over frame names, comma separated")
    ap.add_argument("--screen-rule", choices=["field", "hard"], default="field")
    args = ap.parse_args()

    labels = {r["frame"]: r for r in json.loads((_HERE / "labels.json").read_text())}
    frames = sorted((_HERE / "frames").glob("*.jpg"))
    if args.only:
        wanted = [w.strip() for w in args.only.split(",") if w.strip()]
        frames = [f for f in frames if any(w in f.stem for w in wanted)]
    assert frames, "run build_frames first"

    from services.llm import get_openai_client
    from services.reasoner.config import PERCEPTION_MODEL

    system, user = _build_prompt(args.screen_rule)
    client = get_openai_client(model=PERCEPTION_MODEL, timeout=90)
    sem = asyncio.Semaphore(args.concurrency)

    t0 = time.monotonic()
    tasks = [_one(sem, client, PERCEPTION_MODEL, system, user, path) for path in frames for _ in range(args.draws)]
    rows = await asyncio.gather(*tasks)
    elapsed = time.monotonic() - t0

    by_frame: dict[str, list[dict]] = defaultdict(list)
    for row in rows:
        by_frame[row["frame"]].append(row)

    out = {
        "model": PERCEPTION_MODEL,
        "draws": args.draws,
        "screen_rule": args.screen_rule,
        "secs": round(elapsed),
        "frames": {},
    }
    for frame, draws in by_frame.items():
        meta = labels.get(frame, {})
        out["frames"][frame] = {
            "label": meta.get("label"),
            "source": meta.get("source"),
            "origin": meta.get("origin"),
            "draws": draws,
        }
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    (_HERE / "out").mkdir(exist_ok=True)
    path = _HERE / "out" / f"{args.label}_{stamp}.json"
    path.write_text(json.dumps(out, indent=1))

    _report(out, path)


def _report(out: dict, path: Path) -> None:
    frames = out["frames"]
    total = sum(len(f["draws"]) for f in frames.values())
    errors = [d for f in frames.values() for d in f["draws"] if d.get("error")]
    agree = sum(1 for f in frames.values() for d in f["draws"] if d.get("content_type") == f["label"])
    print(
        f"\n{path.name} | {out['model']} | screen_rule={out.get('screen_rule')} | "
        f"{len(frames)} frames x {out['draws']} draws | {out['secs']}s"
    )
    if errors:
        print(f"ERRORS: {len(errors)} -- {errors[0].get('error')}")
    print(f"\nAGREEMENT {agree}/{total} = {100 * agree / total:.1f}%   (bar: >=90%)")

    print("\nper label:")
    for label in ("garment_on_person", "garment_flat", "not_clothing", "unreadable"):
        rows = [(f, d) for f in frames.values() if f["label"] == label for d in f["draws"]]
        if not rows:
            continue
        ok = sum(1 for _f, d in rows if d.get("content_type") == label)
        got = Counter(d.get("content_type") for _f, d in rows)
        print(f"  {label:<20} {ok}/{len(rows)}  got={dict(got)}")

    negs = {k: v for k, v in frames.items() if v["label"] == "not_clothing"}
    clean = [k for k, v in negs.items() if all(d.get("content_type") == "not_clothing" for d in v["draws"])]
    print(f"\nNEGATIVES clean on every draw: {len(clean)}/{len(negs)}   (bar: 15 of 15)")
    for k, v in negs.items():
        if k not in clean:
            print(
                f"  MISS {k:<34} {[d.get('content_type') for d in v['draws']]} garments={[d.get('n_garments') for d in v['draws']]}"
            )

    degraded = {k: v for k, v in frames.items() if v["source"] == "degraded"}
    if degraded:
        print("\ndegraded-but-readable (blurred; unreadable here is cautious, not wrong):")
        for k, v in degraded.items():
            print(f"  {k:<40} {[d.get('content_type') for d in v['draws']]}")

    dark = {k: v for k, v in frames.items() if v["source"] in ("dark", "degraded")}
    bad = {
        k: [d.get("content_type") for d in v["draws"]]
        for k, v in dark.items()
        if any(d.get("content_type") == "not_clothing" for d in v["draws"])
    }
    print(f"\nDARK/DEGRADED labelled not_clothing on any draw: {len(bad)}/{len(dark)}   (bar: 0)")
    for k, v in bad.items():
        print(f"  MISS {k}: {v}")

    hallucinated = [
        (k, d.get("n_garments"))
        for k, v in negs.items()
        for d in v["draws"]
        if d.get("content_type") == "not_clothing" and (d.get("n_garments") or 0) > 0
    ]
    print(f"\ngarments emitted anyway on a not_clothing draw: {len(hallucinated)}")
    for k, n in hallucinated[:8]:
        print(f"  {k}: {n}")

    passed = 100 * agree / total >= 90 and len(clean) == len(negs) and not bad and len(negs) >= 15 and len(frames) >= 40
    print(f"\nEXIT CRITERION: {'YES' if passed else 'NO'}")


if __name__ == "__main__":
    asyncio.run(main())
