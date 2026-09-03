"""I1's join, asserted — because the first version of it silently reported 420 of 420.

The probe read a `detail` list keyed `turn`. The field carries `required_detail` and
`optional_detail`, keyed `n`. So the lookup found nothing, every turn defaulted to
`no_change`, and the probe printed a perfectly clean 100% that would have gone into a report
as "she never mentions an accessory on a frame that wants one."

The real number is 75.5%. The difference between those two is the difference between a finding
and the fourth instance this round of an instrument being mistaken for a behaviour, so the join
gets a test rather than a comment.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from harness.probes.accessory_on_labelled import label_wants_an_accessory

_REPO = Path(__file__).resolve().parents[2]
_RUNS = _REPO / "harness" / "runs"
_LABELS = _REPO / "harness" / "taste_labels" / "labels.json"

pytestmark = pytest.mark.skipif(
    not _RUNS.is_dir() or not _LABELS.is_file(),
    reason="needs the local archive and Marcus's labels",
)


@pytest.fixture(scope="module")
def labelled_frames():
    return {row["frame"] for row in json.load(open(_LABELS))}


def test_the_labelled_set_is_the_420_the_readme_names(labelled_frames):
    """`taste_labels/README.md` publishes 145 + 111 + 85 + 79. If the archive stops summing
    to that, every number computed off this set moved and nobody was told."""
    counts = {f: 0 for f in labelled_frames}
    for d in _RUNS.iterdir():
        rj = d / "run.json"
        if not rj.exists():
            continue
        for t in json.load(open(rj)).get("turns") or []:
            frame = t.get("verdict_photo") or ""
            if frame in counts:
                counts[frame] += 1
    assert sum(counts.values()) == 420, counts


def test_the_register_detail_keys_are_what_the_probe_reads(labelled_frames):
    """THE REGRESSION FOR THE 100%. If these key names drift, the probe reads nothing and
    reports a clean zero rather than failing."""
    seen = set()
    for d in _RUNS.iterdir():
        sj = d / "scorecard.json"
        if not sj.exists():
            continue
        reg = json.load(open(sj)).get("accessory_registers")
        if isinstance(reg, dict) and (
            reg.get("optional_add") or reg.get("required_correction")
        ):
            seen |= set(reg)
    assert {"required_detail", "optional_detail"} <= seen, sorted(seen)


def test_a_populated_run_has_detail_rows_carrying_n(labelled_frames):
    """The other half of the join: rows keyed `n`, matching `turns[].n`."""
    for d in _RUNS.iterdir():
        sj = d / "scorecard.json"
        if not sj.exists():
            continue
        reg = json.load(open(sj)).get("accessory_registers") or {}
        rows = (reg.get("required_detail") or []) + (reg.get("optional_detail") or [])
        if rows:
            assert all("n" in r for r in rows if isinstance(r, dict))
            return
    pytest.skip("no run in the archive carries an accessory register hit")


def test_the_join_finds_hits_on_the_labelled_frames(labelled_frames):
    """The assertion that fails on the bug: a non-zero count on the labelled set. A zero here
    means the join broke, not that she went quiet."""
    hits = 0
    for d in _RUNS.iterdir():
        rj, sj = d / "run.json", d / "scorecard.json"
        if not (rj.exists() and sj.exists()):
            continue
        reg = json.load(open(sj)).get("accessory_registers") or {}
        by_turn = {
            r["n"]
            for key in ("required_detail", "optional_detail")
            for r in (reg.get(key) or [])
            if isinstance(r, dict) and r.get("n") is not None
        }
        for t in json.load(open(rj)).get("turns") or []:
            if (t.get("verdict_photo") or "") in labelled_frames and t.get(
                "n"
            ) in by_turn:
                hits += 1
    assert hits > 0, "the join returned nothing — this is the 420-of-420 bug"


@pytest.mark.parametrize(
    "change,expected",
    [
        ("What would elevate this outfit more is the incorporation of jewelry.", True),
        ("Maybe some rings, bracelet or a chain/necklace.", True),
        ("Get pants that fit the user better length wise", False),
        ("", False),
    ],
)
def test_label_accessory_detection(change, expected):
    assert label_wants_an_accessory({"label_change": change}) is expected
