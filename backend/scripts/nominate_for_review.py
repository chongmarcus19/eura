"""WHICH PHOTOS NEED HUMAN EYES — the Round 4 nomination script (board #659 -> #661).

THE PROBLEM IT SOLVES. Marcus is sourcing ~100 photos. Him and CD reading 100 of them is not a use of
founder time, and most would tell us nothing. THE PIPELINE NOMINATES: run everything blind, then let
the DATA select the ~30 photos carrying information.

    DISAGREEMENT      the model contradicts ITSELF across 3 runs on status or disposition. A boundary
                      case by definition — it cannot tell, so a founder ruling is worth the most
                      there. Expect 10-15%.
    STRONG CLAIMS     every photo returning `broken`, or disposition `off`. Strong claims are where a
                      wrong call costs most, and `broken` is the label two rounds have gone into
                      making reachable without making it wrong.
    CONFIDENT SAMPLE  a SEEDED random draw from the unanimous-and-uneventful pile. Without it the
                      nomination only ever surfaces uncertainty and never catches a CONFIDENT error.

=== THE TWO ARTIFACTS, AND WHY THIS IS THE MOST IMPORTANT THING IN THE FILE (#661 ruling 1) ===

BLIND HAS TO MEAN BLIND AT THE HUMAN, NOT ONLY AT THE MODEL. If the labelling sheet shows "the model
said broken", the ruling is anchored to it and we have manufactured agreement — and the nominated set
is BY CONSTRUCTION where the model is least reliable, so it is exactly where anchoring does the most
damage. Every number downstream would then measure how persuasive the output is, not whether it was
right.

Not hypothetical: Marcus's kango ruling was worth what it was worth BECAUSE it came cold. The read
already on the board said "the hems reach the ground"; he said drape. That disagreement killed a
criterion that had passed two reviews. Seeing the model's answer first almost certainly loses it.

So this writes TWO files and they join on photo id AFTER the labels come back:
    nominate_blind.csv    photo, occasion, and EMPTY verdict/why/confidence columns. Nothing else.
    nominate_sealed.json  every run, every field, the nomination reason. NOT for pre-label reading.

=== WHY run_ab AND NOT run_verdict OR THE FULL VOICE PATH (#661 ruling 2) ===

    run_verdict   READ only     ~12s   status + breaks. NO disposition — it never runs THE ROOM.
    run_ab        READ + ROOM   ~15s   status, breaks AND disposition. No taste, no coaching.  <-- this
    full voice    everything    ~25s   adds the layers Round 4 is explicitly NOT testing.

Round 4 tunes PERCEPTION — does she see correctly and rank correctly. Conversation comes after, against
a pipeline whose eyes we already trust.

=== THE OCCASION COMES FROM CD, ASSIGNED BLIND (#663, superseding the MMS sidecar) ===

Sourcing, occasion and taste are three INDEPENDENT variables against a fixed photo set, so the photos
become reusable fixtures rather than single-use tests. CD authors the assignments; nothing here
depends on whether Twilio persists the MMS body. See ASSIGNMENTS below for why they are assigned
WITHOUT viewing the images — assigning after looking means choosing the difficulty.

A photo with NO occasion never runs the situation call: the pipeline writes a structural occasion_fit
"on" because there is nothing for the outfit to be wrong FOR. So `disposition off` is UNREACHABLE for
those rows, and counting them in the strong-claims arm would make it look like it works while
collecting nothing. They are excluded from that limb, still eligible on `broken` (a garment claim
needs no occasion), and reported separately — "how do I look" with no context is a real user turn and
the one where she has nothing to anchor on.

Run:  python -m scripts.nominate_for_review --folder "Eura Visual QA (pipeline)" --runs 3
      python -m scripts.nominate_for_review --local          (data/clothing_images instead of Drive)

Needs evals/reasoner/nominate_assignments.json to exist first; it refuses to capture without one.
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import json
import random
import sys
from collections import defaultdict
from pathlib import Path

_BACKEND = Path(__file__).resolve().parent.parent
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

_OUT = _BACKEND / "evals/reasoner"

# #661: the 100 land in the VISUAL-QA folder, not "Eura Test Images". Marcus confirmed the Twilio
# router uploads by the same route as the Drive integration, so they are app-created and visible
# under drive.file — no re-minting. resolve_folder() accepts a name or an id.
DEFAULT_FOLDER = "Eura Visual QA (pipeline)"

# THE ASSIGNMENT FILE (#663). CD authors it; it is not derived from the MMS text and does not depend
# on whether Twilio persists the message body.
#
# OCCASIONS ARE ASSIGNED BLIND, AND THAT IS THE POINT. If occasions were chosen AFTER seeing each
# photo, the assigner would be choosing the DIFFICULTY — see a tuxedo, assign black tie for an easy
# pass or errands for a guaranteed fail — and the answer would be decided before the pipeline runs,
# by the same party who reviews the results. That is the floor-invariant defect with a different
# actor, and worse, because it arrives looking like a neutral input. So: write the distribution
# first, assign occasions to photo IDS without viewing the images, and difficulty becomes a property
# of the DESIGN rather than of a judgement about each photo.
#
# THREE EXPLICIT STATES PER PHOTO, and the third exists so the second cannot be faked by an omission:
#   {"occasion": "a corporate office"}                        assigned from the distribution
#   {"occasion": null}                                        DELIBERATELY no occasion
#   {"occasion": "errands", "deliberate_hard": true}          a hard pairing chosen ON PURPOSE
#
# A PHOTO MISSING FROM THIS FILE IS AN ERROR, NOT A NO-OCCASION PHOTO. Absence used to mean "none",
# which made a typo in a photo name silently convert an assigned photo into a no-occasion one — the
# same silent-wrong-value class as `adopted` defaulting to False and turn_index hardcoded to 0, and
# it would not have surfaced until the labels came back wrong. Now it fails loudly, before any
# capture is spent.
ASSIGNMENTS = _OUT / "nominate_assignments.json"

_MECHANICS = ("proportion", "color", "fit", "layering")


def load_assignments(raw: dict, photo_names: list[str]) -> dict[str, dict]:
    """Validate CD's assignment file against the photos actually present. Pure, so the failure modes
    are testable without Drive.

    FAILS LOUDLY ON THREE THINGS, all of which would otherwise corrupt the run quietly:
      - a photo with NO entry. Previously this meant "no occasion"; now it is an error, because a
        mistyped name silently became a no-occasion photo and nothing surfaced until the labels did.
      - an entry with no `occasion` KEY. Deliberately-none must be written as an explicit null, so it
        cannot be produced by forgetting to type anything.
      - an entry naming a photo that is not in the set, which means the file and the folder have
        drifted apart and at least one assignment is not landing where its author thinks.
    """
    problems: list[str] = []
    present = set(photo_names)

    missing = sorted(present - set(raw))
    if missing:
        problems.append(f"{len(missing)} photo(s) have NO assignment: {', '.join(missing[:8])}")

    unknown = sorted(set(raw) - present)
    if unknown:
        problems.append(f"{len(unknown)} assignment(s) name no photo in the set: {', '.join(unknown[:8])}")

    out: dict[str, dict] = {}
    for name in sorted(present & set(raw)):
        entry = raw[name]
        if not isinstance(entry, dict) or "occasion" not in entry:
            problems.append(f"{name}: entry must be an object carrying an explicit 'occasion' (use null for none)")
            continue
        occ = entry["occasion"]
        hard = bool(entry.get("deliberate_hard"))
        if hard and not occ:
            problems.append(f"{name}: deliberate_hard needs the occasion it is hard AGAINST")
            continue
        out[name] = {"occasion": occ, "deliberate_hard": hard, "weather": entry.get("weather")}

    if problems:
        raise SystemExit("ASSIGNMENT FILE REJECTED — nothing captured:\n  - " + "\n  - ".join(problems))
    return out


def _photo_source(args) -> list[tuple[str, bytes]]:
    """(name, bytes) for every photo, from Drive or from local disk."""
    if args.local:
        d = _BACKEND / "data/clothing_images"
        return [(p.stem, p.read_bytes()) for p in sorted(d.iterdir()) if p.suffix.lower() in (".jpg", ".jpeg", ".png")]

    # LOAD .env FIRST. drive_images reads the GOOGLE_OAUTH_* vars via os.getenv and does NOT load
    # dotenv itself — board_mcp/server.py does that, so Drive works through the MCP and fails from
    # a plain script with a credentials error that looks like a scope problem and is not one.
    from dotenv import load_dotenv

    load_dotenv(_BACKEND / ".env")
    from board_mcp import drive_images

    imgs = drive_images.list_images(args.folder)
    if not imgs:
        raise SystemExit(
            f"no images visible in folder {args.folder!r}. If it exists in the browser but not here, "
            "the drive.file scope is the reason — run list_drive_folders to see what IS visible."
        )
    return [(Path(i["name"]).stem, drive_images.fetch_image(i["id"])) for i in imgs[: args.limit]]


async def _one(image: bytes, occasion: str | None, weather: str | None = None) -> dict:
    """ONE run of one photo through READ + ROOM. No taste, no coaching."""
    from services.reasoner.pipeline import derive_disposition_from_verdict, run_ab
    from services.reasoner.schema import RawRef, SubjectBlock

    subject = SubjectBlock(
        subject_type="worn_outfit",
        provenance="camera",
        occasion=occasion,
        # WEATHER IS ITS OWN FIELD AND MUST BE PASSED AS ONE. SubjectBlock.weather feeds the
        # situation layer's weather logic; if the weather arrived inside the occasion STRING, THE
        # ROOM would read it as the name of an occasion and the weather cap would never fire — the
        # 11 weather photos would have silently tested nothing at all.
        weather=weather,
        utterance="how do I look" if not occasion else None,
        raw_ref=RawRef(),
    )
    ab = await run_ab(image, subject)
    vb = ab.verdict_d or {}
    mech = vb.get("mechanics") if isinstance(vb.get("mechanics"), dict) else {}
    return {
        "disposition": derive_disposition_from_verdict(ab.verdict, ab.situation),
        "occasion_fit": ab.situation.occasion_fit if ab.situation else None,
        "mechanics": {m: str((mech.get(m) or {}).get("status") or "").lower() for m in _MECHANICS},
        "breaks": [
            {"mechanic": b.get("mechanic"), "severity": str(b.get("severity") or "").lower(), "what": b.get("what")}
            for b in (vb.get("breaks") or [])
            if isinstance(b, dict)
        ],
        "direction_read": vb.get("direction_read"),
    }


def nominate(by_photo: dict[str, list[dict]], seed: int, sample_n: int) -> dict:
    """Select what a human sees. Pure — no I/O, so the selection rule is testable without a capture."""
    disagreement, strong, quiet = [], [], []

    for photo, runs in sorted(by_photo.items()):
        if not runs:
            continue
        dispositions = {r["disposition"] for r in runs}
        statuses = {m: {r["mechanics"].get(m) for r in runs} for m in _MECHANICS}
        split_mechanics = [m for m, s in statuses.items() if len(s) > 1]
        any_broken = any(v == "broken" for r in runs for v in r["mechanics"].values())
        any_off = any(r["occasion_fit"] == "off" for r in runs)
        no_occasion = all(r["occasion_fit"] is None or r.get("_no_occasion") for r in runs)

        # DELIBERATE-HARD ROWS ARE FLAGGED, NEVER DROPPED (#663). They are genuinely informative —
        # tuxedo at errands is exactly where a wrong call is loud — but they are chosen ON PURPOSE and
        # are not drawn from the distribution, so a rate computed over them is not a rate over the
        # set. Flagged on the nomination so nobody reads them as representative.
        hard = any(r.get("_deliberate_hard") for r in runs)

        if len(dispositions) > 1 or split_mechanics:
            disagreement.append(
                {
                    "photo": photo,
                    "why": "model contradicts itself across runs",
                    "dispositions": sorted(dispositions),
                    "split_mechanics": split_mechanics,
                    "deliberate_hard": hard,
                }
            )
        # A no-occasion photo CANNOT produce `off`, so it never qualifies on that limb. It can still
        # qualify on `broken`, which is a garment claim and needs no occasion.
        elif any_broken or (any_off and not no_occasion):
            strong.append(
                {
                    "photo": photo,
                    "why": "strong claim: "
                    + ", ".join(filter(None, ["broken" if any_broken else "", "off" if any_off else ""])),
                    "dispositions": sorted(dispositions),
                    "deliberate_hard": hard,
                }
            )
        else:
            quiet.append(photo)

    # SEEDED (#661 ruling 4). Unseeded, a rerun quietly picks different photos and the nomination
    # stops being reproducible.
    rng = random.Random(seed)
    sample = sorted(rng.sample(quiet, min(sample_n, len(quiet))))

    return {
        "seed": seed,
        "disagreement": disagreement,
        "strong_claims": strong,
        "confident_sample": [
            {"photo": p, "why": "unanimous and uneventful — checking confident also means correct"} for p in sample
        ],
        "quiet_total": len(quiet),
    }


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--folder", default=DEFAULT_FOLDER)
    ap.add_argument("--local", action="store_true", help="read data/clothing_images instead of Drive")
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--limit", type=int, default=200)
    ap.add_argument("--seed", type=int, default=20260806)
    ap.add_argument("--sample", type=int, default=10)
    args = ap.parse_args()

    if not ASSIGNMENTS.exists():
        raise SystemExit(
            f"{ASSIGNMENTS.name} not found. CD authors it BEFORE any capture: write the distribution "
            "first, then assign occasions to photo IDs without viewing the images. Every photo needs "
            'an explicit entry — {"occasion": "a corporate office"}, {"occasion": null} for a '
            'deliberate no-occasion photo, or {"occasion": "errands", "deliberate_hard": true}.'
        )
    photos = _photo_source(args)
    assign = load_assignments(json.loads(ASSIGNMENTS.read_text(encoding="utf-8")), [n for n, _ in photos])

    hard_n = sum(1 for a in assign.values() if a["deliberate_hard"])
    none_n = sum(1 for a in assign.values() if a["occasion"] is None)
    print(f"{len(photos)} photos, {args.runs} runs each = {len(photos) * args.runs} captures")
    print(f"  assigned {len(assign) - none_n - hard_n} | no-occasion {none_n} | deliberate-hard {hard_n}\n")

    by_photo: dict[str, list[dict]] = defaultdict(list)
    for name, blob in photos:
        occ = assign[name]["occasion"]
        for i in range(args.runs):
            try:
                r = await _one(blob, occ, assign[name].get("weather"))
            except Exception as e:
                print(f"  {name:22s} run{i + 1} FAILED {type(e).__name__}: {e}", flush=True)
                continue
            r.update(
                run=i + 1,
                photo=name,
                occasion=occ,
                weather=assign[name].get("weather"),
                _no_occasion=occ is None,
                _deliberate_hard=assign[name]["deliberate_hard"],
            )
            by_photo[name].append(r)
            st = " ".join(f"{m[:4]}={r['mechanics'][m][:6]}" for m in _MECHANICS)
            print(f"  {name:22s} run{i + 1} [{r['disposition']:6s}] {st}", flush=True)

    rep = nominate(by_photo, args.seed, args.sample)
    nominated = rep["disagreement"] + rep["strong_claims"] + rep["confident_sample"]

    # ARTIFACT 1 — THE BLIND SHEET. Photo, occasion, three empty columns. NOTHING the model said.
    #
    # AND NOTHING ABOUT THE DESIGN EITHER. deliberate_hard is deliberately NOT written here: telling
    # the labeller "this pairing was chosen to be hard" is a hint that the answer is bad, which
    # anchors the ruling exactly as the model's own answer would. It travels in the sealed file and
    # rejoins on photo id afterwards. The rows are shuffled with the same seed for the same reason —
    # nominations arrive grouped by arm, and a run of consecutive strong-claim rows is itself a tell.
    blind = _OUT / "nominate_blind.csv"
    sheet = list(nominated)
    random.Random(args.seed).shuffle(sheet)
    with blind.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["photo", "occasion", "verdict (fine|minor|broken)", "why (one line)", "confidence (1-5)"])
        for n in sheet:
            w.writerow([n["photo"], assign[n["photo"]]["occasion"] or "(none stated)", "", "", ""])

    # ARTIFACT 2 — SEALED. Everything, including WHY each photo was nominated. Do not open before labelling.
    sealed = _OUT / "nominate_sealed.json"
    sealed.write_text(
        json.dumps({"summary": rep, "runs": {k: v for k, v in by_photo.items()}}, indent=2), encoding="utf-8"
    )

    print(f"\n=== NOMINATED {len(nominated)} of {len(by_photo)} photos ===")
    print(f"  disagreement      {len(rep['disagreement']):3d}   (model contradicts itself)")
    print(f"  strong claims     {len(rep['strong_claims']):3d}   (broken, or occasion off)")
    print(
        f"  confident sample  {len(rep['confident_sample']):3d}   (seed {rep['seed']}, from {rep['quiet_total']} quiet)"
    )
    print(
        f"  no-occasion       {sum(1 for k in by_photo if assign[k]['occasion'] is None):3d}   (own case; cannot reach `off`)"
    )
    print(
        f"  deliberate-hard   {sum(1 for n in nominated if n.get('deliberate_hard')):3d}   (flagged; NOT representative)"
    )
    print(f"\n-> {blind.name}   HAND THIS TO THE FOUNDER. Nothing the model said, nothing about the design.")
    print(f"-> {sealed.name}   SEALED. Join on photo id AFTER the labels come back.")


if __name__ == "__main__":
    asyncio.run(main())
