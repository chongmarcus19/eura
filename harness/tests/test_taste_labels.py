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


# ---------------------------------------------------------------------------
# THE COLLECTOR. The sheet is where a person writes, because the sheet is the thing with the image
# in it. Asking the labeller to then transcribe four free-text answers into JSON puts a hand copy
# between the judgment and the record, and that is where a label quietly becomes a different one.
# ---------------------------------------------------------------------------

from harness.taste_labels.collect import collect, parse_sheet  # noqa: E402


def _filled(**answers) -> str:
    body = ["# f1", "", "![frame](../frames/f1.jpg)", ""]
    for key, prompt in QUESTIONS:
        body += [f"## {key}", "", prompt, "", f"> {answers.get(key, '')}", ""]
    return "\n".join(body)


def test_the_prompt_text_never_lands_in_a_label():
    """Only the blockquote is the answer. The prompt between the heading and the `>` is OURS, and
    a parser that swept it in would score Eura against our own instructions."""
    parsed = parse_sheet(_filled(label_change="Get pants that fit better"))
    assert parsed["label_change"] == "Get pants that fit better"
    assert "HIGHEST-LEVERAGE" not in parsed["label_change"]
    assert "only field that gets scored" not in parsed["label_change"]


def test_a_multi_line_answer_is_joined_not_truncated():
    sheet = _filled().replace("> \n\n## label_weakness", "> first line\n> second line\n\n## label_weakness")
    parsed = parse_sheet(sheet)
    assert parsed["label_strength"] == "first line second line"


def test_a_blank_answer_stays_blank_and_is_reported(tmp_path):
    """NEVER DEFAULTED, guessed, or filled from another frame. An unfilled field has to be
    visible, or a half-labelled frame reaches the scorer looking complete."""
    out = tmp_path / "out"
    (out / "sheets").mkdir(parents=True)
    (out / "sheets" / "f1.md").write_text(_filled(label_change="only this one"))
    report = collect(out, frames=("f1",))
    rows = json.loads((out / "labels.json").read_text())
    assert rows[0]["label_change"] == "only this one"
    assert rows[0]["label_strength"] == ""
    assert any("label_strength" in u for u in report["unfilled"])


def test_a_missing_sheet_is_a_missing_row_not_an_empty_one(tmp_path):
    """A frame with no sheet must leave the denominator, not enter it as a blank label."""
    out = tmp_path / "out"
    (out / "sheets").mkdir(parents=True)
    report = collect(out, frames=("f1",))
    assert report["labelled"] == 0
    assert report["missing"] == ["f1"]
    assert json.loads((out / "labels.json").read_text()) == []


def test_labelled_at_is_the_sheets_mtime_not_now(tmp_path):
    """Re-running the collector must not make an old label look fresh."""
    import os
    import time

    out = tmp_path / "out"
    (out / "sheets").mkdir(parents=True)
    sheet = out / "sheets" / "f1.md"
    sheet.write_text(_filled(label_change="x"))
    old = time.time() - 86_400
    os.utime(sheet, (old, old))
    collect(out, frames=("f1",))
    stamped = json.loads((out / "labels.json").read_text())[0]["labelled_at"]
    assert stamped.startswith(
        __import__("datetime").datetime.fromtimestamp(
            old, __import__("datetime").timezone.utc
        ).isoformat()[:13]
    )


def test_collect_does_not_touch_the_tracked_labels_file_unless_asked(tmp_path):
    """THE DEFECT THIS CLOSES, found by the suite eating the real labels. The first cut wrote the
    package copy unconditionally, so running these tests overwrote Marcus's hand read with a row
    for a frame called `f1`. `labels.json` is the one artifact in S1 that cannot be regenerated by
    running anything."""
    from harness.taste_labels import collect as collect_mod

    tracked = Path(collect_mod.__file__).resolve().parent / "labels.json"
    before = tracked.read_text() if tracked.is_file() else None

    out = tmp_path / "out"
    (out / "sheets").mkdir(parents=True)
    (out / "sheets" / "f1.md").write_text(_filled(label_change="fixture, not a real label"))
    collect(out, frames=("f1",))

    after = tracked.read_text() if tracked.is_file() else None
    assert after == before
    assert "fixture, not a real label" not in (after or "")


def test_an_explicit_tracked_path_is_honoured(tmp_path):
    out = tmp_path / "out"
    (out / "sheets").mkdir(parents=True)
    (out / "sheets" / "f1.md").write_text(_filled(label_change="x"))
    dest = tmp_path / "tracked.json"
    collect(out, frames=("f1",), tracked_path=dest)
    assert json.loads(dest.read_text())[0]["label_change"] == "x"
