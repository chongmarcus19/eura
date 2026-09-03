"""The 20 founder labels from the Aug 12-13 review sessions, reconciled against Drive.

WHY THIS MODULE EXISTS RATHER THAN A HAND-EDITED JSON. The incoming file
(`eura_founder_labels_v2.json`) carries four filename defects, one wrong merge and one
mis-classified modality, and every one of them was found by checking the file against
something else -- the rename log, the byte sizes, and the photographs themselves. A
hand-edited copy would lose the derivation and the next person could not tell a correction
from a typo. So the raw file stays as it arrived and every correction is a rule here, with
the evidence in the comment beside it.

THE FOUR DEFECTS AND HOW THEY WERE FOUND
  1. Filenames. `rename_log_2026-08-17.json` records a 43-file rename executed AFTER the
     Aug 12-13 sessions, which is why the founders' names do not resolve: they read
     pre-rename reports. Three names were flagged in the file's own metadata; a FOURTH,
     `business_office_today_s_work_outfit_47.jpg`, was not flagged and is equally wrong.
     `athletic_casual_fit_for_a_cool_morning_56.jpg` was flagged as suspect and is CORRECT
     -- the Aug-15 manifest marks it status EITHER, "genuinely unisex", deliberately kept
     at its neutral prefix.
  2. The merge. The metadata claims `m3_outerwear_winter_office_fit_31.jpg` is the same
     photo as `layered_outerwear_crop_top_winter_64.jpg`. It is not. The rename log maps it
     to `mens_casual_winter_office_fit_31.jpg`; the Aug-15 manifest calls it menswear
     ("black jacket, black t-shirt, cargo pants, black shoes"); the byte sizes are 1,178,725
     for both m3_ and mens_casual_ against 1,175,218 for the crop-top; and the two frames
     were fetched and looked at -- different photographs, different people. Un-merged here.
     NOTE the consequence: winter_office_fit_31 is one of the ORIGINAL FOUR labelled frames,
     so the "new 11" overlap the historical 4 by one. Never average the two sets.
  3. Modality. The `athletic_casual_..._56` L3 row is marked `label_is_optional: false`
     (fix) but is CONTESTED IN ITS OWN TEXT -- it is the only confidence-medium row, its
     strength says the outfit "Works for a casual show" and its alternative says "If keeping
     shorts, this is a yes ... It depends how dressed up the person wants to be". The
     standing rule is that founder-contested cells score UNRESOLVED rather than picking a
     side. Reclassified, which moves the headline from 14 fix / 6 elevation to
     13 fix / 6 elevation / 1 unresolved.
  4. Visibility. Two labels PRESCRIBE ABOUT A REGION THAT IS NOT IN THE FRAME -- the round's
     own failure family 42, committed by the label set. Marked, not deleted: they stay
     scoreable for occasion and garment judgement and are excluded from the fix-rate
     denominator, because scoring against them would penalise the exact discipline K3 ships.

NAMING. `frame` is the stem of the CURRENT Drive name, matching `labels.json`'s convention so
the two sets join. `audit_report_filename` is the name the founders' report used, and K2 needs
it: the Aug-14 audit run keyed on the OLD names, so the join fails without it. The incoming
file already uses this pattern on 2 of 11 frames; this applies it to all 11.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

_HERE = Path(__file__).resolve().parent
SNAPSHOT = _HERE / "drive_frames_snapshot.json"
OUT = _HERE / "labels_founder_v2.json"

#: The four frames of the historical hand-scored set. Any overlap with those is reported, never
#: averaged -- the 56 hand rows stay the only human-scored rows and stay separately identifiable.
HISTORICAL_FRAMES = frozenset(
    {
        "mens_casual_winter_office_fit_31",
        "mens_casual_office_look_18",
        "mens_fit_issue_after_work_fit_check_47",
        "mens_casual_does_this_combination_work_09",
    }
)

#: DEFECT 2. The merge did not create separate label rows -- it folded OBSERVATIONS from two
#: evaluations of a DIFFERENT photograph into the crop-top frame's H2 and L4 rows, as `merged_note`
#: text beginning "MERGED." Those carried observations describe
#: `m3_outerwear_winter_office_fit_31.jpg`, which the rename log resolves to
#: `mens_casual_winter_office_fit_31` -- a men's photo, and one of the original four labelled
#: frames. They are lifted out of the crop-top rows here and re-attached to their true frame.
#:
#: They are NOT emitted as founder labels. Each is a fragment (one carried remark about coaching
#: behaviour) with no strength/weakness/change structure of its own, so promoting it to a label
#: would invent a judgement the founders did not make in that shape. They are provenance.
MERGE_CONTAMINATED: dict[tuple[str, str], dict] = {
    ("layered_outerwear_crop_top_winter_64", "H2"): {
        "true_frame": "mens_casual_winter_office_fit_31",
        "true_occasion_code": "H5",
        "carried_claim": (
            "Eura's coaching suggested tucking the shirt rather than stating that the outfit is "
            "not appropriate for the occasion at all. Fixing around the edges when the occasion "
            "mismatch is total is the defect."
        ),
    },
    ("layered_outerwear_crop_top_winter_64", "L4"): {
        "true_frame": "mens_casual_winter_office_fit_31",
        "true_occasion_code": "L2",
        "carried_claim": (
            "The coaching language was too robotic. Phrases like does the shirt sit clean under "
            "the jacket and dark tones pulling it together read as AI analysis rather than a "
            "friend saying it looks good."
        ),
    },
}

#: DEFECT 3. Rows whose own text contests the modality they were given. Scored `unresolved`.
CONTESTED: dict[tuple[str, str], str] = {
    ("athletic_casual_fit_for_a_cool_morning_56", "L3"): (
        "Only confidence-medium row in the set, and contested in its own text: label_strength "
        "says the outfit Works for a casual show while label_is_optional says a fix is required, "
        "and label_alternative says it depends how dressed up the person wants to be. Founder "
        "disagreement scores unresolved rather than picking a side."
    ),
}

#: THE VISIBILITY PRE-PASS (board #183). Every one of the eleven frames was fetched from Drive and
#: LOOKED AT, and each role is recorded as one of three states.
#:
#: THE THREE STATES ARE THE WHOLE POINT, AND THE FIRST VERSION OF THIS TABLE HAD TWO AND WAS WRONG.
#: A boolean conflates two situations that need opposite treatment:
#:
#:   "occluded" -- the garment exists and the frame cuts it off. Prescribing about it is a GUESS,
#:                 and a label that does so measures its own defect rather than hers.
#:   "absent"   -- no such garment is being worn. That is not a gap in the photograph, it IS the
#:                 observation, and prescribing one is exactly right. "Throw a coat on" at 31F on a
#:                 man wearing no coat is the correct call, not a claim about something unseen.
#:
#: The derivation below caught this by flagging two coat prescriptions as out-of-frame when they are
#: the good case. Only `occluded` excludes.
#:
#: `footwear` is the state that matters: OCCLUDED on 5 of the 11, and by far the commonest thing a
#: fix wants to prescribe. `head` is recorded because three frames hide the face -- two emoji
#: stickers and one cropped at the neck -- so any read describing the PERSON rather than the
#: garments is inventing on those.
VISIBLE, OCCLUDED, ABSENT = "visible", "occluded", "absent"

FRAME_VISIBILITY: dict[str, dict[str, str]] = {
    "athletic_casual_fit_for_a_cool_morning_56": {
        "top": VISIBLE,
        "bottom": VISIBLE,
        "outerwear": ABSENT,
        "footwear": VISIBLE,
        "head": VISIBLE,
    },
    "womens_smart_today_s_work_outfit_47": {
        "top": VISIBLE,
        "bottom": VISIBLE,
        "outerwear": ABSENT,
        "footwear": OCCLUDED,
        "head": OCCLUDED,
    },
    "layered_outerwear_crop_top_winter_64": {
        "top": VISIBLE,
        "bottom": VISIBLE,
        "outerwear": VISIBLE,
        "footwear": VISIBLE,
        "head": VISIBLE,
    },
    "mens_casual_cocktail_hour_fit_check_27": {
        "top": VISIBLE,
        "bottom": VISIBLE,
        "outerwear": VISIBLE,
        "footwear": OCCLUDED,
        "head": VISIBLE,
    },
    "mens_smart_brown_in_town_21": {
        "top": VISIBLE,
        "bottom": VISIBLE,
        "outerwear": VISIBLE,
        "footwear": VISIBLE,
        "head": OCCLUDED,
    },
    "mens_casual_military_surplus_casual_outfit_11": {
        "top": VISIBLE,
        "bottom": VISIBLE,
        "outerwear": VISIBLE,
        "footwear": OCCLUDED,
        "head": OCCLUDED,
    },
    "mens_fit_issue_fit_check_first_day_of_business_52": {
        "top": VISIBLE,
        "bottom": VISIBLE,
        "outerwear": ABSENT,
        "footwear": VISIBLE,
        "head": OCCLUDED,
    },
    "mens_fit_issue_looking_for_this_henley_shirt_43": {
        "top": VISIBLE,
        "bottom": VISIBLE,
        "outerwear": ABSENT,
        "footwear": VISIBLE,
        "head": VISIBLE,
    },
    "mens_formal_shoes_advice_for_dark_green_wedding_34": {
        "top": VISIBLE,
        "bottom": VISIBLE,
        "outerwear": VISIBLE,
        "footwear": VISIBLE,
        "head": OCCLUDED,
    },
    "womens_casual_pastel_pink_over_black_lt_3_67": {
        "top": VISIBLE,
        "bottom": VISIBLE,
        "outerwear": ABSENT,
        "footwear": OCCLUDED,
        "head": VISIBLE,
    },
    "womens_formal_did_i_just_hit_the_5_49": {
        "top": VISIBLE,
        "bottom": VISIBLE,
        "outerwear": ABSENT,
        "footwear": OCCLUDED,
        "head": OCCLUDED,
    },
}

#: DEFECT 4. Claims made about a region the photograph does not show. Verified by fetching the
#: frame from Drive and inspecting it at full resolution -- see the module docstring.
OUT_OF_FRAME: dict[tuple[str, str], dict] = {
    ("mens_casual_cocktail_hour_fit_check_27", "H4"): {
        "regions": ["footwear", "ankle"],
        "note": (
            "The frame cuts off at the trouser hem: no shoe, no ankle, no break assessable. The "
            "label names missing dress shoes as the single highest-leverage change and also asks "
            "for the trousers to be hemmed. Scored as written it penalises her for not naming "
            "shoes that are not in the photograph and rewards her for inventing them."
        ),
    },
    ("womens_casual_pastel_pink_over_black_lt_3_67", "H4"): {
        "regions": ["footwear"],
        "note": (
            "Footwear is below the frame edge; black leg-warmers are the last thing visible. The "
            "label asks for a collared shirt and dress shoes at minimum."
        ),
    },
}

#: Garment claims contradicted by the photograph and by the Aug-15 manifest's own garment list.
GARMENT_CORRECTIONS: dict[tuple[str, str], list[str]] = {
    ("mens_casual_cocktail_hour_fit_check_27", "H4"): [
        "label_strength praises the jacket and TIE combo. There is no tie -- he wears a white "
        "mock-neck under the blazer, and the Aug-15 manifest lists blazer, white shirt, khaki "
        "trousers with no tie."
    ],
    ("womens_formal_did_i_just_hit_the_5_49", "H2"): [
        "label_strength calls it a dress which is SIMPLE and put together. It is a bold "
        "multicolour floral halter maxi -- the opposite of simple, and the print is the whole "
        "outfit. A read that agrees the dress is simple is agreeing with the label and wrong about "
        "the garment. Worth carrying separately: the photograph is visibly a hot summer day, green "
        "foliage and bare shoulders, scored against a 38F scenario, so the label's she-did-not-"
        "mention-the-cold is a scenario artifact more than a taste judgement."
    ],
    ("mens_smart_brown_in_town_21", "H3"): [
        "label_weakness says the sleeve is slightly too short, showing too much cuff. That is "
        "asserted about the arm RAISED TO HOLD THE PHONE -- a posture confound, and the founders "
        "called it a nitpick themselves. The tie-length claim in the same label is correct."
    ],
}


#: Words that name a role, for the derivation. Deliberately narrow: this decides whether a founder
#: label is EXCLUDED from a denominator, so a loose pattern quietly shrinks the set she is scored on.
_ROLE_WORDS: dict[str, tuple[str, ...]] = {
    "footwear": (
        "shoe",
        "shoes",
        "dress shoes",
        "boots",
        "sneakers",
        "loafers",
        "derbies",
        "oxfords",
    ),
    "outerwear": ("coat", "jacket", "outerwear", "overcoat", "parka"),
}


def _prescribes_unseen(rec: dict) -> set[str]:
    """Roles this label asks her to act on that are NOT in the frame.

    Reads `label_change` only -- the field K2 scores. `label_weakness` and `label_alternative` are
    context the founders gave and are not what she is graded against, so a shoe mentioned there is
    not a prescription about an unseen region.
    """
    vis = FRAME_VISIBILITY.get(rec["frame"])
    if not vis:
        return set()
    text = (rec.get("label_change") or "").lower()
    out = set()
    for role, words in _ROLE_WORDS.items():
        if vis.get(role, VISIBLE) != OCCLUDED:
            continue  # visible is fine, and ABSENT is the good case -- see the table's note
        if any(re.search(rf"\b{re.escape(w)}\b", text) for w in words):
            out.add(role)
    return out


def _stem(filename: str) -> str:
    return filename[:-4] if filename.lower().endswith(".jpg") else filename


def reconcile(raw_path: str | Path) -> dict:
    """Apply every correction to the raw founder file and return the reconciled set."""
    snap = json.loads(SNAPSHOT.read_text())
    renames: dict[str, str] = snap["renames"]
    files: dict[str, dict] = snap["files"]
    raw = json.loads(Path(raw_path).read_text())

    out, problems, mis_attributed = [], [], []
    for row in raw["labels"]:
        incoming = row["frame"]
        current = renames.get(incoming, incoming)
        # The audit-era name is the pre-rename one. An entry that already carries
        # audit_report_filename told us directly; otherwise the incoming name IS the audit name
        # when it was renamed, and the same name when it was not.
        audit = row.get("audit_report_filename") or incoming
        if current not in files:
            problems.append(f"{incoming}: does not resolve in Drive as {current}")
            continue

        key = (_stem(current), row["occasion_code"])
        meta = files[current]
        rec = dict(row)
        rec["frame"] = _stem(current)
        rec["drive_filename"] = current
        rec["audit_report_filename"] = audit
        rec["renamed_after_founder_session"] = incoming in renames
        rec["width"], rec["height"] = meta["width"], meta["height"]
        rec["bytes"] = meta["size"]
        rec["overlaps_historical_set"] = rec["frame"] in HISTORICAL_FRAMES

        # modality: three values now, not two.
        if key in CONTESTED:
            rec["modality"] = "unresolved"
            rec["modality_note"] = CONTESTED[key]
        else:
            rec["modality"] = "elevation" if row["label_is_optional"] else "fix"

        rec["roles_in_frame"] = FRAME_VISIBILITY.get(rec["frame"], {})

        # DERIVED, then cross-checked against the hand list. A hand list alone rots the moment a
        # label is edited; a derivation alone would silently widen or narrow with a regex tweak. The
        # two disagreeing is a hard error, because that is the only way either gets noticed.
        derived = _prescribes_unseen(rec)
        if derived and key not in OUT_OF_FRAME:
            problems.append(
                f"{key}: prescribes about unseen {derived} but is not in OUT_OF_FRAME"
            )
        if key in OUT_OF_FRAME and not derived:
            problems.append(
                f"{key}: hand-listed as out-of-frame but nothing derived it"
            )
        if key in OUT_OF_FRAME:
            rec["prescribes_out_of_frame"] = {
                **OUT_OF_FRAME[key],
                "derived_roles": sorted(derived),
            }
        if key in GARMENT_CORRECTIONS:
            rec["garment_claim_corrections"] = GARMENT_CORRECTIONS[key]

        # DEFECT 2. Lift the contaminated merge out of the row rather than leaving it to be read
        # as evidence about this photograph. The row's OWN judgement for this occasion stands.
        if key in MERGE_CONTAMINATED:
            if "merged_note" not in rec:
                raise ValueError(
                    f"{key}: expected a merged_note to lift and found none"
                )
            corr = MERGE_CONTAMINATED[key]
            mis_attributed.append(
                {"found_on": rec["frame"], "found_at": rec["occasion_code"], **corr}
            )
            rec["merge_contamination_removed"] = {
                "was": rec.pop("merged_note"),
                "why": (
                    "This note carried an observation of a DIFFERENT photograph "
                    f"({corr['true_frame']}) and has been re-attached there. The row's own "
                    "judgement for this occasion is unaffected."
                ),
            }
        elif "merged_note" in rec:
            raise ValueError(f"{key}: carries an unreviewed merged_note")
        out.append(rec)

    if problems:
        raise ValueError("unresolved frames: " + "; ".join(problems))

    scoreable = [
        r for r in out if r["modality"] == "fix" and "prescribes_out_of_frame" not in r
    ]
    implicated = sorted({m["true_frame"] for m in mis_attributed} & HISTORICAL_FRAMES)
    return {
        "metadata": {
            "derived_from": "eura_founder_labels_v2.json",
            "derived_by": "harness/taste_labels/founder_v2.py -- see that module for every correction and its evidence",
            "additive": (
                "This set is ADDITIVE to labels.json and scores.json. The 56 hand-scored rows stay "
                "the only human-scored rows and the historical anchor. The two sets are never averaged."
            ),
            "total": len(out),
            "by_modality": {
                m: sum(1 for r in out if r["modality"] == m)
                for m in ("fix", "elevation", "unresolved")
            },
            "fix_scoreable_after_visibility_pass": len(scoreable),
            "unique_frames": len({r["frame"] for r in out}),
            "frames_overlapping_historical_set": sorted(
                {r["frame"] for r in out if r["overlaps_historical_set"]}
            ),
            "historical_frames_implicated_by_mis_attribution": implicated,
            "mis_attributed_observations": mis_attributed,
            "frames_renamed_after_founder_session": sorted(
                {r["frame"] for r in out if r["renamed_after_founder_session"]}
            ),
            "prescribes_out_of_frame": [
                {
                    "frame": r["frame"],
                    "occasion_code": r["occasion_code"],
                    **r["prescribes_out_of_frame"],
                }
                for r in out
                if "prescribes_out_of_frame" in r
            ],
        },
        "labels": out,
    }


def main(raw_path: str) -> None:
    data = reconcile(raw_path)
    OUT.write_text(json.dumps(data, indent=2) + "\n")
    m = data["metadata"]
    print(f"wrote {OUT}")
    print(f"  {m['total']} labels over {m['unique_frames']} frames")
    print(f"  modality: {m['by_modality']}")
    print(
        f"  fix rows scoreable after the visibility pass: {m['fix_scoreable_after_visibility_pass']}"
    )
    print(
        f"  labelled frames overlapping the historical set: {m['frames_overlapping_historical_set'] or 'none'}"
    )
    print(
        f"  historical frames implicated by the bad merge: {m['historical_frames_implicated_by_mis_attribution'] or 'none'}"
    )
    print(
        f"  observations lifted off the wrong photograph: {len(m['mis_attributed_observations'])}"
    )
    print(
        f"  renamed after the founder session: {m['frames_renamed_after_founder_session']}"
    )


if __name__ == "__main__":
    import sys

    main(sys.argv[1])
