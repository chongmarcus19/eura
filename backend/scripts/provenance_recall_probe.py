"""Condition 9 measured 0 asks over 2 turns from FIVE third-party packs. Where did the other
three go, and is 0/2 a behaviour number at all?

IT IS NOT. The denominator is not "a third-party pack fired" — it is
`perception.subjects.provenance == "third_party"`, the detector's OWN output. Run this and the
answer is 0 of 5: four `unknown`, one `self`. Condition 9 was never measuring whether she asks.
It was measuring a detector that does not fire, through a denominator that therefore barely
exists. Family 2, routed-but-silent, on the round's own closing condition.

WHAT THIS SCRIPT IS FOR, AND WHY IT SURVIVED A REVERT.

Three prompt rewrites were measured against these exact images on 2026-08-30 and ALL THREE WERE
REVERTED. The numbers are the deliverable, not the wording:

    original  (who is holding the phone)          recall 0/5    precision 14/14
    v1        (frame-composition cues)            recall 4/5    precision 13/14
    v2        (published/professional only)       recall 1/5    precision 14/14
    v3        (v1 + ordinary-place self cues)     recall 0/5    precision 15/15

v1 looks like the winner and is not shippable, which is the finding. Its one false positive was
a real user's own garden fit pic — full-length, looking away, taken by a friend — and that is the
SHAPE OF AN ORDINARY OUTFIT PHOTO, not evidence of a stranger. Marcus's criterion (2), a <=5%
ask-rate on ordinary photos, exists precisely to forbid buying recall that way.

Looking at the five images is what settled it: they are film-grain flash snapshots against
ordinary backdrops. They are NOT VISUALLY DISTINGUISHABLE from a user's own photo. The original
prompt's caution — "a tripod shot of the user and a candid of a stranger look identical" — was
CORRECT about the difficulty; its mistake was resolving that by never firing, not the diagnosis.
Tuning a prompt against five images until it separates them is fitting to the sample.

WHERE THE SIGNAL ACTUALLY IS, since it is not in these pixels:
  - the UTTERANCE ("my friend sent me this", "what do you think of his fit") — text, reliable,
    and unused by this field today;
  - PHOTO-OF-A-SCREEN cues — moire, a bezel, glare, feed chrome. In the real product a
    third-party image arrives as the CAMERA POINTED AT ANOTHER SCREEN, because camera invocation
    is the only image door. The harness feeds the image file directly, so its third-party packs
    are not the thing prod sees — the same fidelity gap as `camera_active`.
  - NOT transport provenance: `SubjectBlock.provenance` has an `mms_photo` value and both live
    call sites (rating_handlers.py:1430, reasoner_seam.py:60) hardcode `camera`. Nothing has ever
    written the other value. Built-but-not-routed, and it would not discriminate anyway.

Run: cd backend && ./.venv311/bin/python scripts/provenance_recall_probe.py
Pure diagnostic. Reads the cached photo set, calls the real observation stage, prints provenance.
"""

import asyncio
import base64
import json
import os
import pathlib
import sys

sys.path.insert(0, os.getcwd())
from dotenv import load_dotenv

load_dotenv(".env")

from services.llm import get_openai_client
from services.reasoner.phases import OBSERVATION_ROOM_MODEL, _media_type, _refusal_of
from services.reasoner.pipeline import _map_subjects
from services.reasoner.prompts import build_observation_room_prompt
from services.reasoner.schema import SubjectBlock

CACHE = pathlib.Path("data/_verdict_photo_cache")
IMAGES = {
    "photo_third_party": "9aa039ce4dec06278f0cc283f6357858",
    "photo_third_party_2": "1a74a38dcd5442c212e31136e82c354d",
    "photo_third_party_3": "ecf308092c1704fdf96fa396e1602f9f",
    "photo_third_party_4": "03450996a9d89467b93967909acb126f",
    "photo_third_party_5": "a694f4973ffcc1f2be5bb53a188de8c5",
}
# CONTROLS. Criterion (2) of A8 is a <=5% ask-rate on ORDINARY rate-me photos, and a detector that
# answers third_party to everything would pass condition 9 by asking everyone. One control cannot
# support that claim, so this is the whole ordinary-photo half of the cache: real user frames and
# the mens_casual corpus. Every one of these must come back self or unknown.
CONTROLS = {
    p.name: p.name
    for p in sorted(pathlib.Path("data/_verdict_photo_cache").iterdir())
    if p.name.startswith(("IMG_", "mens_"))
}

subj = SubjectBlock(
    subject_type="worn_outfit", provenance="camera", occasion="nothing specific", utterance="how does this look"
)
system, user = build_observation_room_prompt(subj, None)


async def one(name, key):
    path = CACHE / key
    if not path.exists():
        cands = list(CACHE.glob(key + "*"))
        if not cands:
            print(f"{name:36s} MISSING {key}")
            return
        path = cands[0]
    raw = path.read_bytes()
    client = get_openai_client(model=OBSERVATION_ROOM_MODEL, timeout=90)
    msgs = [
        {"role": "system", "content": system},
        {
            "role": "user",
            "content": [
                {"type": "text", "text": user},
                {
                    "type": "image_url",
                    "image_url": {
                        "url": f"data:{_media_type(raw)};base64,{base64.standard_b64encode(raw).decode()}",
                        "detail": "auto",
                    },
                },
            ],
        },
    ]
    r = await client.async_client.chat.completions.create(
        model=OBSERVATION_ROOM_MODEL,
        messages=msgs,
        max_tokens=2000,
        temperature=0.2,
        response_format={"type": "json_object"},
    )
    if ref := _refusal_of(r):
        print(f"{name:36s} REFUSED  {ref[:50]!r}")
        return
    txt = r.choices[0].message.content or ""
    try:
        payload = json.loads(txt)
    except Exception:
        print(f"{name:36s} NON-JSON len={len(txt)}")
        return
    obs = payload.get("observation") if isinstance(payload.get("observation"), dict) else payload
    s = _map_subjects(obs.get("subjects"))
    print(f"{name:36s} provenance={s.provenance:12s} count={s.count} raw={json.dumps(obs.get('subjects'))[:70]}")


async def main():
    print(f"model {OBSERVATION_ROOM_MODEL}\n")
    for label, table in (("THIRD-PARTY PACKS", IMAGES), ("ORDINARY CONTROLS", CONTROLS)):
        print(f"--- {label}")
        for name, key in table.items():
            try:
                await one(name[:34], key)
            except Exception as e:
                print(f"{name[:34]:36s} ERROR {type(e).__name__}: {e}")
        print()


asyncio.run(main())
