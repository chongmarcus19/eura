"""The runner: what a session cost, and whether a dry run proves the right shape."""

from __future__ import annotations

import pytest

from harness.review_drive import _DRY_PNG, review_once, render_summary, token_totals
from harness.review_loop import ReviewRun, ReviewTurn


def _run_with(*artifacts: dict) -> ReviewRun:
    run = ReviewRun(persona_id="jordan", user_id="test_review_jordan")
    for i, a in enumerate(artifacts, start=1):
        run.turns.append(ReviewTurn(n=i, photo={"name": f"p{i}.jpg"}, verdict=a))
    return run


def test_phase_counts_are_summed_from_the_reasoners_own_numbers():
    run = _run_with({
        "phase_runs": [
            {"phase": "perception", "tokens_in": 1000, "tokens_out": 200},
            {"phase": "verdict", "tokens_in": 3000, "tokens_out": 400, "reasoning_tokens": 90},
        ]
    })
    t = token_totals(run)
    assert t["tokens_in"] == 4000
    assert t["tokens_out"] == 600
    assert t["total"] == 4600
    assert t["reasoning_tokens"] == 90
    assert t["by_phase"]["verdict"]["tokens_in"] == 3000


def test_counts_accumulate_across_turns_rather_than_being_overwritten():
    run = _run_with(
        {"phase_runs": [{"phase": "verdict", "tokens_in": 100, "tokens_out": 10}]},
        {"phase_runs": [{"phase": "verdict", "tokens_in": 250, "tokens_out": 20}]},
    )
    assert token_totals(run)["by_phase"]["verdict"] == {
        "tokens_in": 350, "tokens_out": 30, "reasoning_tokens": 0}


def test_a_run_with_no_verdicts_reports_zero_rather_than_raising():
    run = ReviewRun(persona_id="jordan", user_id="test_review_jordan")
    run.turns.append(ReviewTurn(n=1))
    assert token_totals(run)["total"] == 0


def test_a_malformed_runs_entry_is_skipped_not_fatal():
    """Cost accounting must never take down a run whose transcript is already captured."""
    run = _run_with({"phase_runs": ["not-a-dict", {"phase": "verdict", "tokens_in": 5}]})
    assert token_totals(run)["tokens_in"] == 5


def test_a_missing_runs_key_is_tolerated():
    # An older persisted artifact, or a path that produced no provenance.
    assert token_totals(_run_with({"derived": {"disposition": "no"}}))["total"] == 0


def test_the_total_says_what_it_does_not_cover():
    """A confidently wrong cost number is worse than an honestly partial one — the coaching call
    and the narrator are not PhaseRuns and are not in this figure."""
    note = token_totals(_run_with({"phase_runs": []}))["note"]
    assert "reasoner phases only" in note


def test_the_summary_names_a_photo_turn_with_no_verdict_as_missing():
    run = ReviewRun(persona_id="jordan", user_id="u")
    run.turns.append(ReviewTurn(n=1, photo={"name": "p.jpg", "category": "mens_casual"}, verdict=None))
    run.photo = {"name": "p.jpg", "category": "mens_casual"}
    assert "verdict=MISSING" in render_summary(run, token_totals(run))


def test_a_text_only_run_is_labelled_as_saying_nothing_about_her_read():
    run = ReviewRun(persona_id="elena", user_id="u", photo=None)
    assert "text-only" in render_summary(run, token_totals(run))


def test_the_dry_png_is_a_real_decodable_image():
    """b"fake" would short-circuit image_turn's decode/downscale/re-encode, so a dry run would
    prove the shape of a path the real run does not take."""
    from io import BytesIO

    from PIL import Image

    assert Image.open(BytesIO(_DRY_PNG)).format == "PNG"


@pytest.mark.asyncio
async def test_a_dry_run_walks_the_photo_turn_end_to_end(tmp_path):
    """The whole point of --dry-run is proving the shape of the run that will execute. A dry run
    that skipped the photo would prove a different one."""
    run = await review_once(turns=3, photo_turn=2, dry_run=True, out_dir=tmp_path)

    assert [t.n for t in run.turns if t.photo] == [2]
    assert len(run.verdict_turns) == 1
    assert run.errors == []
    assert (tmp_path / "run.json").is_file()
    assert (tmp_path / "transcript.md").is_file()
    assert (tmp_path / "tokens.json").is_file()
    assert token_totals(run)["total"] > 0, "a dry run must still exercise the cost accounting"


@pytest.mark.asyncio
async def test_the_dry_transcript_marks_the_photo(tmp_path):
    run = await review_once(turns=3, photo_turn=2, dry_run=True, out_dir=tmp_path)
    assert "[sends photo:" in (tmp_path / "transcript.md").read_text(encoding="utf-8")


def test_the_phase_run_key_matches_the_real_artifact_shape():
    """Read the key off `artifact_to_dict`'s own output, not off memory.

    The first version of token_totals read "runs" and the fake agreed with it, so the offline
    suite confirmed a guess and the live run reported total=0. Asserting against the real
    serialiser is the only version of this test that could have failed.
    """
    import sys
    from pathlib import Path as _P

    backend = _P(__file__).resolve().parents[2] / "backend"
    if str(backend) not in sys.path:
        sys.path.insert(0, str(backend))
    import dataclasses

    from services.reasoner.schema import VerdictArtifact

    names = {f.name for f in dataclasses.fields(VerdictArtifact)}
    assert "phase_runs" in names, f"artifact field renamed; token_totals reads it: {sorted(names)}"
