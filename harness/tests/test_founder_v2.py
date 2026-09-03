"""K0 — the pins that stop a founder-label correction being silently undone.

Every correction in `founder_v2.py` was found by checking the incoming file against something
else: the rename log, the byte sizes, or the photographs. None of them is visible from the file
alone, so without these pins the next person to regenerate the set cannot tell a correction from
a typo, and re-introducing any one of them is silent.

The expensive one to lose is the visibility pass. Two labels prescribe about a region the
photograph does not show, and scoring against them penalises Eura for not naming shoes that are
not in the frame -- which is the exact discipline K3 ships. A regression there would move a number
in the flattering direction.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from harness.taste_labels.founder_v2 import (
    CONTESTED,
    GARMENT_CORRECTIONS,
    HISTORICAL_FRAMES,
    MERGE_CONTAMINATED,
    OUT_OF_FRAME,
    reconcile,
)

_HERE = Path(__file__).resolve().parents[1] / "taste_labels"
RAW = Path.home() / "Downloads" / "eura_founder_labels_v2.json"
BUILT = _HERE / "labels_founder_v2.json"

pytestmark = pytest.mark.skipif(
    not BUILT.is_file(), reason="labels_founder_v2.json not built"
)


@pytest.fixture(scope="module")
def data() -> dict:
    return json.loads(BUILT.read_text())


@pytest.fixture(scope="module")
def by_key(data) -> dict:
    return {(r["frame"], r["occasion_code"]): r for r in data["labels"]}


# ---------------------------------------------------------------- filenames


def test_every_frame_resolves_in_the_drive_snapshot(data):
    """Zero labels drop. A label pointing at a file that is not there scores as a miss forever."""
    snap = json.loads((_HERE / "drive_frames_snapshot.json").read_text())
    for row in data["labels"]:
        assert row["drive_filename"] in snap["files"], row["drive_filename"]


@pytest.mark.parametrize(
    "audit_name,current_stem",
    [
        # The three the incoming file flagged...
        (
            "m3_athletic_cocktail_hour_fit_check_27.jpg",
            "mens_casual_cocktail_hour_fit_check_27",
        ),
        ("m3_smart_brown_in_town_21.jpg", "mens_smart_brown_in_town_21"),
        # ...and the FOURTH it did not, which is the one that would have gone unnoticed.
        (
            "business_office_today_s_work_outfit_47.jpg",
            "womens_smart_today_s_work_outfit_47",
        ),
    ],
)
def test_the_four_renamed_frames_carry_both_names(data, audit_name, current_stem):
    """K2 joins on the AUDIT name: the Aug-14 run keyed on pre-rename names."""
    rows = [r for r in data["labels"] if r["frame"] == current_stem]
    assert rows, f"{current_stem} missing from the reconciled set"
    for r in rows:
        assert r["audit_report_filename"] == audit_name
        assert r["renamed_after_founder_session"] is True


def test_the_flagged_athletic_frame_was_a_false_alarm(data):
    """It was flagged as maybe carrying a womens_ prefix. It does not, and the manifest says why."""
    rows = [
        r
        for r in data["labels"]
        if r["frame"] == "athletic_casual_fit_for_a_cool_morning_56"
    ]
    assert rows
    assert all(r["renamed_after_founder_session"] is False for r in rows)


def test_every_label_carries_both_names_not_just_the_renamed_ones(data):
    for r in data["labels"]:
        assert r["audit_report_filename"], r["frame"]
        assert r["drive_filename"], r["frame"]


# ---------------------------------------------------------------- the merge


def test_the_bad_merge_is_lifted_off_the_crop_top_frame(data, by_key):
    """The merged_note described a DIFFERENT photograph and must not read as evidence here."""
    for frame, code in MERGE_CONTAMINATED:
        row = by_key[(frame, code)]
        assert "merged_note" not in row, (
            f"{frame}/{code} still carries the contaminated note"
        )
        assert "merge_contamination_removed" in row


def test_the_lifted_observations_name_their_true_frame(data):
    mis = data["metadata"]["mis_attributed_observations"]
    assert len(mis) == 2
    assert {m["true_frame"] for m in mis} == {"mens_casual_winter_office_fit_31"}
    assert {m["found_on"] for m in mis} == {"layered_outerwear_crop_top_winter_64"}


def test_the_merge_implicates_a_historical_frame(data):
    """The consequence nobody knew: the new set collides with the historical four."""
    assert data["metadata"]["historical_frames_implicated_by_mis_attribution"] == [
        "mens_casual_winter_office_fit_31"
    ]
    assert "mens_casual_winter_office_fit_31" in HISTORICAL_FRAMES


def test_no_unreviewed_merged_note_survives(data):
    for r in data["labels"]:
        assert "merged_note" not in r, f"{r['frame']}/{r['occasion_code']}"


# ---------------------------------------------------------------- modality


def test_the_contested_row_is_unresolved_not_a_fix(by_key):
    """Founder disagreement scores unresolved rather than picking a side."""
    row = by_key[("athletic_casual_fit_for_a_cool_morning_56", "L3")]
    assert row["modality"] == "unresolved"
    assert (
        row["label_is_optional"] is False
    )  # the raw field is preserved, not rewritten
    assert row["confidence"] == "medium"


def test_the_headline_split_is_13_6_1_not_14_6(data):
    """The incoming file claims 14 fix / 6 elevation. Reclassifying the contested row moves it,
    and every denominator in the round moves with it."""
    assert data["metadata"]["by_modality"] == {
        "fix": 13,
        "elevation": 6,
        "unresolved": 1,
    }
    assert data["metadata"]["total"] == 20
    assert data["metadata"]["unique_frames"] == 11


# ---------------------------------------------------------------- visibility


def test_the_two_out_of_frame_labels_are_marked(by_key):
    """Family 42, committed by the label set itself."""
    for key, expected in OUT_OF_FRAME.items():
        row = by_key[key]
        assert "prescribes_out_of_frame" in row, key
        assert row["prescribes_out_of_frame"]["regions"] == expected["regions"]


def test_out_of_frame_labels_are_out_of_the_fix_denominator(data):
    """Scoring against them penalises the exact discipline K3 ships."""
    m = data["metadata"]
    assert m["fix_scoreable_after_visibility_pass"] == 11
    assert m["by_modality"]["fix"] == 13
    assert len(m["prescribes_out_of_frame"]) == 2


def test_the_cocktail_hour_label_prescribes_footwear_that_is_not_in_frame(by_key):
    """The single highest-leverage change in that label is about a region the frame cuts off."""
    row = by_key[("mens_casual_cocktail_hour_fit_check_27", "H4")]
    assert "footwear" in row["prescribes_out_of_frame"]["regions"]
    assert "dress shoes" in row["label_change"].lower()


def test_the_tie_that_is_not_there_is_recorded(by_key):
    row = by_key[("mens_casual_cocktail_hour_fit_check_27", "H4")]
    assert "garment_claim_corrections" in row
    assert (
        "tie" in row["label_strength"].lower()
    )  # the wrong claim is preserved, not edited away


# ---------------------------------------------------------------- provenance


def test_the_raw_file_is_never_rewritten():
    """The incoming file is evidence. Corrections are rules in founder_v2.py, never edits."""
    if not RAW.is_file():
        pytest.skip("raw founder file not present")
        return
    raw = json.loads(RAW.read_text())
    assert len(raw["labels"]) == 20
    # still carries its original defects, uncorrected
    frames = {r["frame"] for r in raw["labels"]}
    assert "m3_smart_brown_in_town_21.jpg" in frames
    assert "business_office_today_s_work_outfit_47.jpg" in frames


def test_reconcile_is_deterministic():
    if not RAW.is_file():
        pytest.skip("raw founder file not present")
        return
    assert reconcile(RAW) == reconcile(RAW)


def test_pixel_dimensions_ride_on_every_row(data):
    """K1 publishes per-photo dimensions beside every agreement number, so they live here."""
    for r in data["labels"]:
        assert isinstance(r["width"], int) and r["width"] > 0
        assert isinstance(r["height"], int) and r["height"] > 0


# ---------------------------------------------------------------- visibility pre-pass (board #183)


def test_every_frame_has_a_visibility_row():
    """K2 filters against this table, so a frame missing from it would score unfiltered."""
    from harness.taste_labels.founder_v2 import FRAME_VISIBILITY

    data = json.loads(BUILT.read_text())
    for r in data["labels"]:
        assert r["frame"] in FRAME_VISIBILITY, r["frame"]
        assert r["roles_in_frame"], r["frame"]


def test_occluded_and_absent_are_not_the_same_thing():
    """THE MODELLING ERROR THIS TABLE HAD, and the derivation is what caught it. A boolean says
    'no coat in the picture' for both a coat cropped out of frame and a man wearing no coat, and
    those need opposite treatment: prescribing about the first is a guess, prescribing about the
    second is the correct call at 31F."""
    from harness.taste_labels.founder_v2 import ABSENT, FRAME_VISIBILITY, OCCLUDED

    # cut off at the trouser hem -- the shoes exist and cannot be seen
    assert (
        FRAME_VISIBILITY["mens_casual_cocktail_hour_fit_check_27"]["footwear"]
        == OCCLUDED
    )
    # no outerwear is being worn -- that IS the observation
    assert (
        FRAME_VISIBILITY["mens_fit_issue_fit_check_first_day_of_business_52"][
            "outerwear"
        ]
        == ABSENT
    )


def test_a_coat_prescription_on_a_coatless_frame_is_not_flagged():
    """The good case. 'Throw a coat on' at 31F must stay in K2's denominator."""
    from harness.taste_labels.founder_v2 import _prescribes_unseen

    row = {
        "frame": "mens_fit_issue_fit_check_first_day_of_business_52",
        "label_change": "Throw a coat on. Everything else is secondary to the fact that it's 31 degrees.",
    }
    assert _prescribes_unseen(row) == set()


def test_a_shoe_prescription_on_a_cropped_frame_is_flagged():
    from harness.taste_labels.founder_v2 import _prescribes_unseen

    row = {
        "frame": "mens_casual_cocktail_hour_fit_check_27",
        "label_change": "Add dress shoes. That's the one missing piece for a leadership room.",
    }
    assert _prescribes_unseen(row) == {"footwear"}


def test_the_derivation_and_the_hand_list_must_agree():
    """Neither alone survives contact: a hand list rots when a label is edited, and a derivation
    quietly widens when a regex is tweaked. reconcile() raises if they disagree, so this asserts the
    build succeeded rather than re-deriving it."""
    from harness.taste_labels.founder_v2 import OUT_OF_FRAME

    data = json.loads(BUILT.read_text())
    flagged = {
        (r["frame"], r["occasion_code"])
        for r in data["labels"]
        if "prescribes_out_of_frame" in r
    }
    assert flagged == set(OUT_OF_FRAME)
    for r in data["labels"]:
        if "prescribes_out_of_frame" in r:
            assert r["prescribes_out_of_frame"]["derived_roles"], r["frame"]


def test_footwear_is_occluded_on_five_of_the_eleven():
    """The number that makes the pre-pass worth having: footwear is the commonest thing a fix wants
    to prescribe and it is missing from nearly half the set."""
    from harness.taste_labels.founder_v2 import FRAME_VISIBILITY, OCCLUDED

    n = sum(1 for v in FRAME_VISIBILITY.values() if v["footwear"] == OCCLUDED)
    assert n == 5


def test_the_third_wrong_garment_claim_is_recorded():
    """A bold multicolour floral maxi described by the label as a dress which is simple."""
    data = json.loads(BUILT.read_text())
    row = [
        r
        for r in data["labels"]
        if r["frame"] == "womens_formal_did_i_just_hit_the_5_49"
        and r["occasion_code"] == "H2"
    ][0]
    assert "garment_claim_corrections" in row
    assert "simple" in row["label_strength"].lower()
