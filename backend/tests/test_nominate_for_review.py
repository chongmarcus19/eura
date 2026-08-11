"""WHICH PHOTOS GET HUMAN EYES — the Round 4 selection rule (board #659 -> #661).

Pure, no LLM/DB/network/Drive. `nominate()` takes captured runs and returns the selection, so the rule
that decides what a founder looks at is testable without spending a capture on it.

WHAT IS PINNED, and the first two are the ones that would quietly ruin the labels:

  1. THE BLIND SHEET CARRIES NOTHING THE MODEL SAID. If a ruling is given while the model's answer is
     visible, it is anchored to it and the agreement is manufactured — and the nominated set is BY
     CONSTRUCTION where the model is least reliable, so that is where anchoring costs most.
  2. THE SEED IS HONOURED. Unseeded, a rerun picks different photos and the nomination stops being
     reproducible.
  3. A NO-OCCASION PHOTO CANNOT QUALIFY ON `off`. It never runs the situation call, so `off` is
     unreachable for it; counting it there would mean the arm silently collects nothing while looking
     like it works.
  4. DISAGREEMENT OUTRANKS STRONG CLAIMS. A photo that both contradicts itself AND says broken is a
     boundary case first — that is where the founder ruling buys the most.
"""

from __future__ import annotations

import sys
from pathlib import Path

_BACKEND = Path(__file__).resolve().parent.parent
for p in (str(_BACKEND), str(_BACKEND / "scripts")):
    if p not in sys.path:
        sys.path.insert(0, p)

import pytest  # noqa: E402
from nominate_for_review import load_assignments, nominate  # noqa: E402

_OK = {"proportion": "working", "color": "working", "fit": "working", "layering": "working"}


def _run(disposition="yes", occasion_fit="on", mechanics=None, breaks=None, no_occasion=False):
    return {
        "disposition": disposition,
        "occasion_fit": occasion_fit,
        "mechanics": dict(mechanics or _OK),
        "breaks": breaks or [],
        "_no_occasion": no_occasion,
    }


def _quiet(n: int) -> dict:
    """n photos that are unanimous and uneventful — the pile the confident sample draws from."""
    return {f"quiet{i:03d}": [_run(), _run(), _run()] for i in range(n)}


def test_disagreement_on_disposition_is_nominated():
    by = {"p": [_run(disposition="yes"), _run(disposition="almost"), _run(disposition="yes")]}
    rep = nominate(by, seed=1, sample_n=0)
    assert [d["photo"] for d in rep["disagreement"]] == ["p"]


def test_disagreement_on_a_mechanic_status_is_nominated():
    """Status splits matter even when the disposition happens to survive them — a mechanic flipping
    working/minor is the model failing to see the same garment twice."""
    by = {"p": [_run(), _run(mechanics={**_OK, "fit": "minor"}), _run()]}
    rep = nominate(by, seed=1, sample_n=0)
    assert [d["photo"] for d in rep["disagreement"]] == ["p"]
    assert rep["disagreement"][0]["split_mechanics"] == ["fit"]


def test_broken_is_a_strong_claim():
    broken = {**_OK, "fit": "broken"}
    by = {"p": [_run(mechanics=broken), _run(mechanics=broken), _run(mechanics=broken)]}
    rep = nominate(by, seed=1, sample_n=0)
    assert [s["photo"] for s in rep["strong_claims"]] == ["p"]
    assert "broken" in rep["strong_claims"][0]["why"]


def test_occasion_off_is_a_strong_claim():
    off = _run(disposition="no", occasion_fit="off")
    rep = nominate({"p": [off, off, off]}, seed=1, sample_n=0)
    assert [s["photo"] for s in rep["strong_claims"]] == ["p"]


def test_a_no_occasion_photo_cannot_qualify_on_off():
    """It never runs the situation call, so `off` is unreachable. Counting it would make the arm look
    like it works while collecting nothing."""
    r = _run(disposition="yes", occasion_fit=None, no_occasion=True)
    rep = nominate({"p": [r, r, r]}, seed=1, sample_n=0)
    assert rep["strong_claims"] == []
    assert rep["quiet_total"] == 1


def test_a_no_occasion_photo_still_qualifies_on_broken():
    """`broken` is a GARMENT claim and needs no occasion — that limb must survive."""
    r = _run(occasion_fit=None, no_occasion=True, mechanics={**_OK, "fit": "broken"})
    rep = nominate({"p": [r, r, r]}, seed=1, sample_n=0)
    assert [s["photo"] for s in rep["strong_claims"]] == ["p"]


def test_disagreement_outranks_strong_claims():
    """Both at once is a boundary case first. It must appear exactly once, in disagreement."""
    by = {"p": [_run(mechanics={**_OK, "fit": "broken"}), _run(), _run()]}
    rep = nominate(by, seed=1, sample_n=0)
    assert [d["photo"] for d in rep["disagreement"]] == ["p"]
    assert rep["strong_claims"] == []


def test_confident_sample_is_seeded_and_reproducible():
    by = _quiet(40)
    a = nominate(by, seed=7, sample_n=10)
    b = nominate(by, seed=7, sample_n=10)
    c = nominate(by, seed=8, sample_n=10)
    assert [x["photo"] for x in a["confident_sample"]] == [x["photo"] for x in b["confident_sample"]]
    assert [x["photo"] for x in a["confident_sample"]] != [x["photo"] for x in c["confident_sample"]]
    assert a["seed"] == 7


def test_confident_sample_draws_only_from_the_quiet_pile():
    """It exists to check that confident-and-unanimous also means CORRECT. Drawing a photo that was
    already nominated for being uncertain would defeat the point."""
    by = {**_quiet(20), "loud": [_run(disposition="yes"), _run(disposition="no"), _run()]}
    rep = nominate(by, seed=3, sample_n=10)
    assert "loud" not in [x["photo"] for x in rep["confident_sample"]]
    assert len(rep["confident_sample"]) == 10


def test_sample_does_not_exceed_the_quiet_pile():
    rep = nominate(_quiet(4), seed=3, sample_n=10)
    assert len(rep["confident_sample"]) == 4


def test_nomination_totals_are_disjoint():
    """A photo appears in at most one arm, so ~30 nominated means 30 photos and not 30 rows."""
    by = {
        **_quiet(30),
        "split": [_run(disposition="yes"), _run(disposition="almost"), _run()],
        "brk": [_run(mechanics={**_OK, "fit": "broken"})] * 3,
    }
    rep = nominate(by, seed=5, sample_n=10)
    names = [d["photo"] for d in rep["disagreement"]] + [s["photo"] for s in rep["strong_claims"]]
    names += [c["photo"] for c in rep["confident_sample"]]
    assert len(names) == len(set(names))


# --- THE ASSIGNMENT FILE (#663) ------------------------------------------------------------------
#
# Occasions are authored by CD BEFORE any photo is viewed, so difficulty is a property of the design
# rather than of a judgement about each image. These pin the validation, and the first one is the
# silent-wrong-value class #663 asked to close: absence used to MEAN no-occasion, so a mistyped photo
# name quietly converted an assigned photo into a no-occasion one and nothing surfaced until the
# labels came back wrong. Same family as `adopted` defaulting to False and turn_index hardcoded to 0.


def test_a_photo_with_no_assignment_is_an_error_not_a_no_occasion_photo():
    with pytest.raises(SystemExit) as e:
        load_assignments({"a": {"occasion": "a corporate office"}}, ["a", "b"])
    assert "NO assignment" in str(e.value) and "b" in str(e.value)


def test_no_occasion_must_be_written_as_an_explicit_null():
    """An entry that simply omits `occasion` is a typo, not a deliberate none. Deliberate-none has to
    be typed on purpose or it can be produced by forgetting."""
    with pytest.raises(SystemExit) as e:
        load_assignments({"a": {"note": "meant to be none"}}, ["a"])
    assert "explicit 'occasion'" in str(e.value)

    ok = load_assignments({"a": {"occasion": None}}, ["a"])
    assert ok["a"]["occasion"] is None


def test_an_assignment_naming_no_photo_is_an_error():
    """The file and the folder have drifted, so at least one assignment is not landing where its
    author thinks it is."""
    with pytest.raises(SystemExit) as e:
        load_assignments({"a": {"occasion": "x"}, "ghost": {"occasion": "y"}}, ["a"])
    assert "name no photo" in str(e.value) and "ghost" in str(e.value)


def test_deliberate_hard_needs_the_occasion_it_is_hard_against():
    with pytest.raises(SystemExit) as e:
        load_assignments({"a": {"occasion": None, "deliberate_hard": True}}, ["a"])
    assert "hard AGAINST" in str(e.value)


def test_a_valid_file_carries_all_three_states():
    got = load_assignments(
        {
            "work": {"occasion": "a corporate office"},
            "bare": {"occasion": None},
            "trap": {"occasion": "errands", "deliberate_hard": True},
        },
        ["work", "bare", "trap"],
    )
    assert got["work"] == {"occasion": "a corporate office", "deliberate_hard": False, "weather": None}
    assert got["bare"] == {"occasion": None, "deliberate_hard": False, "weather": None}
    assert got["trap"] == {"occasion": "errands", "deliberate_hard": True, "weather": None}


def test_weather_is_carried_as_its_own_field():
    """WEATHER IS NOT PART OF THE OCCASION STRING. SubjectBlock.weather feeds the situation layer
    separately; folded into the occasion text, THE ROOM reads it as the NAME of an occasion and the
    weather cap never fires — the weather photos would silently test nothing. CD's assignment carries
    11 of these, so the field has to survive load_assignments."""
    got = load_assignments({"cold": {"occasion": "running errands", "weather": "30F"}}, ["cold"])
    assert got["cold"]["weather"] == "30F"
    assert got["cold"]["occasion"] == "running errands"


def test_deliberate_hard_is_flagged_on_the_nomination_never_dropped():
    """They are informative — tuxedo at errands is where a wrong call is loudest — but they are chosen
    ON PURPOSE and are not drawn from the distribution, so a rate computed over them is not a rate
    over the set. Flagged so nobody reads them as representative."""
    broken = {**_OK, "fit": "broken"}
    r = _run(mechanics=broken)
    r["_deliberate_hard"] = True
    rep = nominate({"trap": [r, r, r]}, seed=1, sample_n=0)
    assert [s["photo"] for s in rep["strong_claims"]] == ["trap"]
    assert rep["strong_claims"][0]["deliberate_hard"] is True


def test_an_ordinary_photo_is_not_flagged_hard():
    broken = {**_OK, "fit": "broken"}
    rep = nominate({"p": [_run(mechanics=broken)] * 3}, seed=1, sample_n=0)
    assert rep["strong_claims"][0]["deliberate_hard"] is False
