"""S1 scaffold — the sheet resolves the bytes, and the cache's two traps do not reach a label.

WHY THESE TWO CASES AND NOT A HAPPY PATH. The four production frames are extensionless and unique,
so a test over them proves nothing about the failures the cache actually contains:

  * `mens_casual_just_something_simple_and_relevant_06.jpg` carries an extension where its
    neighbours do not, so a frame id built by stripping a suffix is wrong for one file in the pool.
  * `images (3)` and `images (3).jpeg` are BYTE-IDENTICAL under two names. A frame written twice is
    counted twice, and S1's whole output is a hit rate over a denominator.

Both are built here as real files rather than mocked, because the thing under test is filename
handling and a mock filename cannot have a space in it by accident.
"""

from __future__ import annotations

import json
from pathlib import Path

from harness.taste_labels.build_sheet import (
    QUESTIONS,
    build,
    frame_id,
    inventory,
    resolve_cache_path,
)


def _cache(tmp_path: Path) -> Path:
    cache = tmp_path / "_verdict_photo_cache"
    cache.mkdir()
    return cache


def test_an_extensionless_frame_resolves_to_its_exact_bytes(tmp_path):
    cache = _cache(tmp_path)
    (cache / "mens_casual_office_look_18").write_bytes(b"\xff\xd8plain")
    got = resolve_cache_path("mens_casual_office_look_18", cache)
    assert got is not None
    assert got.read_bytes() == b"\xff\xd8plain"


def test_a_frame_carrying_an_extension_resolves_when_named_without_one(tmp_path):
    """`..._06.jpg` is the one file in the pool with a suffix. A caller holding the bare name --
    which is what a pack manifest carries -- must still reach it."""
    cache = _cache(tmp_path)
    (cache / "mens_casual_just_something_simple_and_relevant_06.jpg").write_bytes(b"withext")
    got = resolve_cache_path("mens_casual_just_something_simple_and_relevant_06", cache)
    assert got is not None
    assert got.read_bytes() == b"withext"


def test_a_name_with_a_space_round_trips_to_the_exact_file(tmp_path):
    """`Screenshot 2026-08-26 at 10.53.08 PM.png` is a real cache entry. The sanitised id is for
    filenames; `origin` is what has to reach the bytes."""
    cache = _cache(tmp_path)
    origin = "Screenshot 2026-08-26 at 10.53.08 PM.png"
    (cache / origin).write_bytes(b"shot")
    got = resolve_cache_path(origin, cache)
    assert got is not None
    assert got.read_bytes() == b"shot"
    assert " " not in frame_id(origin)


def test_byte_identical_frames_are_written_once(tmp_path):
    """`images (3)` and `images (3).jpeg` are the same bytes. Writing both doubles that frame's
    weight in the hit rate, which is a silently wrong denominator rather than a visible error."""
    cache = _cache(tmp_path)
    (cache / "images (3)").write_bytes(b"same")
    (cache / "images (3).jpeg").write_bytes(b"same")
    out = tmp_path / "out"
    report = build(out, runs_dir=tmp_path / "noruns", cache_dir=cache,
                   frames=("images (3)", "images (3).jpeg"))
    assert len(report["frames"]) == 1
    assert any("duplicate bytes" in m for m in report["missing"])
    assert len(list((out / "frames").iterdir())) == 1


def test_a_missing_frame_is_reported_not_raised(tmp_path):
    report = build(tmp_path / "out", runs_dir=tmp_path / "noruns", cache_dir=_cache(tmp_path),
                   frames=("not_in_the_cache",))
    assert report["frames"] == []
    assert "not_in_the_cache" in report["missing"]


def test_the_sheet_carries_the_image_and_the_four_questions_and_no_transcript(tmp_path):
    """THE BLINDING. A labeller who has read what Eura said is scoring their memory of her answer.
    The run/turn inventory lives in its own file for the same reason."""
    cache = _cache(tmp_path)
    (cache / "f1").write_bytes(b"img")
    out = tmp_path / "out"
    build(out, runs_dir=tmp_path / "noruns", cache_dir=cache, frames=("f1",))
    sheet = (out / "sheets" / "f1.md").read_text()
    for key, _ in QUESTIONS:
        assert key in sheet
    assert "../frames/f1" in sheet
    assert "EURA" not in sheet.upper().replace("EURA_", "")


def test_the_template_has_a_blank_row_per_frame_and_no_generated_label(tmp_path):
    """NO MODEL WRITES A LABEL, NOT EVEN AS A PLACEHOLDER. A generated label in `labels.json` is
    indistinguishable from a real one a week later."""
    cache = _cache(tmp_path)
    (cache / "f1").write_bytes(b"img")
    out = tmp_path / "out"
    build(out, runs_dir=tmp_path / "noruns", cache_dir=cache, frames=("f1",))
    rows = json.loads((out / "labels.template.json").read_text())
    assert len(rows) == 1
    assert rows[0]["origin"] == "f1"
    for key, _ in QUESTIONS:
        assert rows[0][key] == ""


def test_inventory_joins_on_verdict_photo_and_skips_a_partial_run(tmp_path):
    """The join is `(run dir, turn.n, verdict_photo)` and it needed no schema change. A run.json
    that will not parse must cost its own rows and nothing else."""
    runs = tmp_path / "runs"
    (runs / "20260901T000000Z_a").mkdir(parents=True)
    (runs / "20260901T000000Z_a" / "run.json").write_text(json.dumps({
        "scenario": {"pack": "photo_cold"},
        "turns": [{"n": 1, "verdict_photo": "f1"}, {"n": 2, "verdict_photo": ""}],
    }))
    (runs / "20260901T000001Z_b").mkdir(parents=True)
    (runs / "20260901T000001Z_b" / "run.json").write_text("{ not json")
    inv = inventory(runs, frames=("f1",))
    assert inv["f1"] == [{"run": "20260901T000000Z_a", "pack": "photo_cold", "turn": 1}]


def test_rebuilding_does_not_touch_an_existing_labels_json(tmp_path):
    """`labels.json` is Marcus's work and this script has to stay re-runnable."""
    cache = _cache(tmp_path)
    (cache / "f1").write_bytes(b"img")
    out = tmp_path / "out"
    out.mkdir()
    (out / "labels.json").write_text('[{"frame": "f1", "label_change": "hem"}]')
    build(out, runs_dir=tmp_path / "noruns", cache_dir=cache, frames=("f1",))
    assert json.loads((out / "labels.json").read_text())[0]["label_change"] == "hem"
