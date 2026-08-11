"""ONE PHOTO, ONE TURN, THE WHOLE STACK — the evaluation tool for CD and Marcus.

WHY THIS EXISTS. Every instrument built this round measures a BATCH and reports rates. That is the
right shape for finding systematic defects and the wrong shape for judging whether Eura is any good,
which is a thing you do one photo at a time by reading what she says. #688/#689 were done through the
inspect tools, which stop at the room and never show the spoken line — so the review that mattered
most was conducted without the output that matters most.

This runs the FULL production path for a single image and prints every layer beside the line:

    OBSERVATION   what she saw — garments, palette, framing, what was occluded
    THE READ      mechanics and breaks, taste-blind
    THE ROOM      occasion fit, what clashes, the bridge
    THE CALL      the disposition, arithmetic only
    THE TASTE     register, recognition, ranked fixes — the only taste-bearing layer
    SPOKEN        what the user actually hears

The layers are printed in that order ON PURPOSE: it is the order the pipeline runs, so when the line
is wrong you can see WHICH LAYER it went wrong at rather than guessing. A bad line with a good room
read is a coaching problem; a bad line with a bad observation is a perception problem. Those have
nothing to do with each other and the spoken line alone cannot tell them apart.

used_fork is printed because a false value means the narrator fell back to the pre-reasoner prod path
and the line you are reading did NOT come from any of the layers above it.

Run:  python -m scripts.coach_one --photo kango_fit --occasion "a corporate office" --said "is this ok for work"
      python -m scripts.coach_one --photo business_office_corset_and_lace_lt_3_40 --runs 3
      python -m scripts.coach_one --photo <name> --profile street --occasion "a night out"

Photo resolution order: data/clothing_images, data/reddit_source, then the Drive folder. Occasion
defaults to whatever CD's blind assignment gave that photo, so a Round 4 photo needs only --photo.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

_BACKEND = Path(__file__).resolve().parent.parent
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

_OUT = _BACKEND / "evals/reasoner"
ASSIGNMENTS = _OUT / "nominate_assignments.json"
PROFILES = {
    "old_money": "5106dc43-4216-57e4-a3cb-68843862a89e",
    "street": "506ca943-1263-5114-8093-6d1dab3fca63",
}
_MECHANICS = ("proportion", "color", "fit", "layering")


def load_photo(name: str) -> bytes:
    """Local first, Drive as the fallback — so a Round 4 photo works without downloading it by hand."""
    stem = Path(name).stem
    for d in (_BACKEND / "data/clothing_images", _BACKEND / "data/reddit_source"):
        for ext in (".jpg", ".jpeg", ".png"):
            p = d / f"{stem}{ext}"
            if p.exists():
                return p.read_bytes()
    from dotenv import load_dotenv

    load_dotenv(_BACKEND / ".env")
    from board_mcp import drive_images

    for img in drive_images.list_images("Eura Visual QA (pipeline)"):
        if Path(img["name"]).stem == stem:
            return drive_images.fetch_image(img["id"])
    raise SystemExit(f"photo {stem!r} not found locally or in the Drive folder")


def assigned_occasion(stem: str) -> tuple[str | None, str | None]:
    if not ASSIGNMENTS.exists():
        return None, None
    a = json.loads(ASSIGNMENTS.read_text(encoding="utf-8")).get(stem) or {}
    return a.get("occasion"), a.get("weather")


async def run_turn(image: bytes, occasion: str | None, weather: str | None, said: str, uid: str) -> dict:
    from controller.mira_controller import MiraController
    from services.reasoner import artifact_to_dict, run_ab, run_c
    from services.reasoner.schema import RawRef, SubjectBlock

    subject = SubjectBlock(
        subject_type="worn_outfit",
        provenance="camera",
        occasion=occasion,
        weather=weather,
        utterance=said,
        raw_ref=RawRef(),
        situational_context=[said],
    )
    ab = await run_ab(image, subject)
    art = await run_c(ab, session_id="coach-one", turn_index=0, base_subject=subject, user_id=uid)
    verdict = artifact_to_dict(art)

    controller = MiraController(user_id=uid, modality="voice")
    controller.state.set_verdict(verdict)
    line = await controller._narrate_rating_coaching(
        base_response="(template)",
        score_result={},
        user_input=said,
        analysis_mode=False,
        occasion=occasion or "casual",
        occasion_known=bool(occasion),
    )
    obs = ab.perception_d or {}
    vb = ab.verdict_d or {}
    sit = verdict.get("situation_block") or {}
    fb = verdict.get("fit_block") or {}
    return {
        "observation": {
            "garments": [
                f"{g.get('role')}: {g.get('description')}" for g in (obs.get("garments") or []) if isinstance(g, dict)
            ],
            "palette": obs.get("palette"),
            "framing": obs.get("framing"),
        },
        "read": {
            "direction_read": vb.get("direction_read"),
            "mechanics": {m: (vb.get("mechanics") or {}).get(m, {}).get("status") for m in _MECHANICS},
            "breaks": [
                f"[{b.get('severity')}] ({b.get('mechanic')}) {b.get('what')}" for b in (vb.get("breaks") or [])
            ],
        },
        "room": {
            "occasion_fit": sit.get("occasion_fit"),
            "what_clashes": sit.get("what_clashes"),
            "bridge": sit.get("bridge"),
            "needs_clarification": sit.get("needs_clarification"),
        },
        "call": {"disposition": art.derived.disposition},
        "taste": {
            "register": fb.get("register"),
            "recognition": fb.get("recognition"),
            "fixes": [f.get("fix") for f in (fb.get("fixes") or []) if isinstance(f, dict)],
        },
        "spoken": (line or "").strip(),
        "used_fork": bool(getattr(controller, "_last_narration_used_fork", False)),
    }


def show(r: dict, run: int) -> None:
    o, rd, rm, ta = r["observation"], r["read"], r["room"], r["taste"]
    print(f"\n{'-' * 96}\nRUN {run}    disposition={r['call']['disposition']}    used_fork={r['used_fork']}")
    print("\n  OBSERVATION — what she saw")
    for g in o["garments"]:
        print(f"      {g}")
    print(f"      palette: {o['palette']}")
    fr = o["framing"] or {}
    print(
        f"      framing: confidence={fr.get('read_confidence')} full_body={fr.get('full_body_visible')} occluded={fr.get('occluded')}"
    )
    print("\n  THE READ — garments as garments, taste-blind")
    print(f"      direction: {rd['direction_read']}")
    print(f"      mechanics: {rd['mechanics']}")
    for b in rd["breaks"] or ["(no breaks)"]:
        print(f"      {b}")
    print("\n  THE ROOM — is it right for where he is going")
    print(f"      occasion_fit: {rm['occasion_fit']}   needs_clarification={rm['needs_clarification']}")
    print(f"      what clashes: {rm['what_clashes'] or '(nothing)'}")
    print(f"      BRIDGE      : {rm['bridge'] or '(none)'}")
    print("\n  THE TASTE — the only layer that knows whose taste this is")
    print(f"      register: {ta['register']}")
    print(f"      recognition: {ta['recognition'] or '(none)'}")
    for f in ta["fixes"] or ["(no fixes)"]:
        print(f"      fix: {f}")
    print(f"\n  >>> SPOKEN: {r['spoken']}")


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--photo", required=True)
    ap.add_argument("--occasion", default=None, help="defaults to CD's blind assignment for this photo")
    ap.add_argument("--weather", default=None)
    ap.add_argument("--said", default=None, help="defaults to a neutral ask")
    ap.add_argument("--profile", choices=sorted(PROFILES), default="old_money")
    ap.add_argument("--runs", type=int, default=1)
    args = ap.parse_args()

    stem = Path(args.photo).stem
    image = load_photo(stem)
    occ, wx = assigned_occasion(stem)
    occasion = args.occasion if args.occasion is not None else occ
    weather = args.weather if args.weather is not None else wx
    said = args.said or ("how do I look" if not occasion else "is this ok")

    print(f"PHOTO    {stem}")
    print(f"OCCASION {occasion or '(none stated)'}{'  weather=' + weather if weather else ''}")
    print(f"HE SAYS  {said!r}")
    print(f"PROFILE  {args.profile}")

    rows = []
    for i in range(args.runs):
        r = await run_turn(image, occasion, weather, said, PROFILES[args.profile])
        r.update(run=i + 1, photo=stem, occasion=occasion, said=said, profile=args.profile)
        rows.append(r)
        show(r, i + 1)

    if args.runs > 1:
        print(f"\n{'=' * 96}\nALL {args.runs} SPOKEN LINES, for comparison:")
        for r in rows:
            print(f"  run{r['run']} [{r['call']['disposition']}] {r['spoken']}")

    out = _OUT / "coach_one_log.jsonl"
    with out.open("a", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(f"\n-> appended {len(rows)} turn(s) to {out.name}")


if __name__ == "__main__":
    asyncio.run(main())
