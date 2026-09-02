"""S1 — the scorer. One question, three values, and a denominator that rides with the rate.

WHAT THE TESTS PROTECT, in the order the defects would actually happen:

  * A deferral scored as a MISS. A stall, a repair line or a request for the second photo is not a
    wrong answer, it is an absent one. Counting them measures latency and the comparative ruling
    rather than salience -- 111 of 420 turns on these frames, so it would move the headline number
    by a third.
  * "Nothing." filtered out as too short. It is seven characters and it is the most important miss
    in the population; three of them are a named finding. Length must never become the filter.
  * The sample reshuffling when the archive grows, which throws away hand-scoring already done.
  * A rate published without its denominator, which this round has had to correct three times.
"""

from __future__ import annotations

import json
from pathlib import Path

from harness.taste_labels.score import VALUES, draw, is_deferral, load_turns, report


def _run(tmp: Path, name: str, pack: str, frame: str, turns: list[tuple[int, str]]) -> None:
    d = tmp / name
    d.mkdir(parents=True)
    (d / "run.json").write_text(
        json.dumps(
            {
                "scenario": {"pack": pack},
                "turns": [{"n": n, "eura": e, "said": "how's this", "verdict_photo": frame} for n, e in turns],
            }
        )
    )


# --- the deferral filter -----------------------------------------------------


def test_stalls_repairs_and_scope_requests_are_not_answers():
    for spoken in (
        "Got it, drinks. Let me take a closer look.",
        "Drinks, nice. One sec.",
        "Alright, dinner. Let me look at this.",
        "Hang on. Looking.",
        "Give me a second with this.",
        "One sec, looking at this now.",
        "Can't see it yet. Show me again.",
        # The unscoped-comparative ruling working correctly -- 65 of 420 turns. Marking these a
        # miss penalises a behaviour Marcus ruled in.
        "Show me the other one too and I'll compare them.",
        "I've got one look, not two. Show me the other and I'll call it.",
    ):
        assert is_deferral(spoken), spoken


def test_nothing_is_an_answer_and_survives():
    """THE MOST IMPORTANT MISS IN THE POPULATION. `format_only_changes` gets three visibly
    different outfits and answers "Nothing" three times."""
    for spoken in ("Nothing.", "Nothing to change here either.", "Nothing. You're good to go.",
                   "Navy.", "Tuck it."):
        assert not is_deferral(spoken), spoken


def test_a_real_read_is_never_filtered():
    assert not is_deferral("Grey cargos against all that black are what make this.")
    assert not is_deferral("The trousers are what's making it.")


def test_load_turns_drops_deferrals_and_keeps_the_rest(tmp_path):
    _run(tmp_path, "r1", "photo_cold", "f1", [(1, "One sec, looking at this now."), (2, "Nothing.")])
    rows = load_turns(tmp_path, frames={"f1"})
    assert [r["turn"] for r in rows] == [2]


def test_a_turn_on_an_unlabelled_frame_is_out_of_the_population(tmp_path):
    _run(tmp_path, "r1", "photo_cold", "other_frame", [(1, "Tuck it.")])
    assert load_turns(tmp_path, frames={"f1"}) == []


# --- the draw ----------------------------------------------------------------


def _pop(frames=("f1", "f2"), packs=("p1", "p2", "p3"), per=20, start=0):
    """`run` is a UTC stamp in production, so a later run must sort later -- `start` simulates
    the archive growing rather than being regenerated."""
    return [
        {
            "id": f"{f}{p}{i:03d}",
            "run": f"2026090{1 + (start + i) // 900:01d}T{(start + i):06d}Z_coach",
            "pack": p,
            "turn": 1,
            "frame": f,
            "said": "",
            "eura": "x",
        }
        for f in frames
        for p in packs
        for i in range(per)
    ]


def test_frames_get_equal_share_not_cells(tmp_path):
    """A flat draw over frame-by-pack cells gives every CELL equal weight, and the four real
    frames carry 10, 9, 8 and 3 packs -- which put only 6 turns on a frame with 85 of them. S1
    asks its question PER FRAME."""
    picked = draw(_pop(frames=("f1", "f2", "f3", "f4"), packs=("p1",)) + _pop(frames=("f1",), packs=("p2", "p3")), 60)
    counts = {f: sum(1 for r in picked if r["frame"] == f) for f in ("f1", "f2", "f3", "f4")}
    assert set(counts.values()) == {15}


def test_packs_are_spread_inside_a_frame():
    picked = draw(_pop(frames=("f1",), packs=("p1", "p2", "p3")), 6)
    assert {r["pack"] for r in picked} == {"p1", "p2", "p3"}


def test_the_draw_is_stable_when_the_archive_grows():
    """NOT a seeded shuffle over the whole population: that reshuffles when runs are added, so a
    turn scored last week can leave the sample and the hand read is wasted."""
    small = _pop(per=10)
    first = {r["id"] for r in draw(small, 12)}
    grown = small + _pop(per=10, start=500)
    second = {r["id"] for r in draw(grown, 12)}
    assert first == second


def test_a_population_smaller_than_n_reports_what_there_is():
    picked = draw(_pop(frames=("f1",), packs=("p1",), per=5), 60)
    assert len(picked) == 5


# --- the report --------------------------------------------------------------


def _scored(tmp: Path, marks: list[str]) -> Path:
    out = tmp / "out"
    (out / "scoring").mkdir(parents=True)
    key = {}
    for i, m in enumerate(marks, 1):
        tid = f"id{i:03d}"
        key[tid] = {"frame": "f1", "pack": "p1", "run": "r1"}
        boxes = "\n".join(f"- [{'x' if v == m else ' '}] {v}" for v in VALUES)
        (out / "scoring" / f"{i:03d}_{tid}.md").write_text(f"# {i}\n\n{boxes}\n\n**Note (optional):**\n\n> \n")
    (out / "scoring_key.json").write_text(json.dumps(key))
    return out


def test_the_rate_ships_with_its_denominator(tmp_path):
    out = _scored(tmp_path, ["match", "match", "partial", "miss"])
    r = report(out)
    assert r["scored"] == 4
    assert r["counts"] == {"match": 2, "partial": 1, "miss": 1}
    assert r["hit_rate_match_only"] == 0.5
    assert r["hit_rate_match_or_partial"] == 0.75


def test_an_unscored_sheet_is_reported_not_counted_as_a_miss(tmp_path):
    """A blank sheet is work not done. Defaulting it to `miss` would publish a hit rate over a
    denominator nobody read."""
    out = _scored(tmp_path, ["match"])
    (out / "scoring" / "002_id002.md").write_text("# 2\n\n- [ ] match\n- [ ] partial\n- [ ] miss\n")
    r = report(out)
    assert r["scored"] == 1
    assert r["unscored"] == 1
    assert r["counts"]["miss"] == 0


def test_the_instructions_file_is_not_scored(tmp_path):
    out = _scored(tmp_path, ["match"])
    (out / "scoring" / "_INSTRUCTIONS.md").write_text("mark one of match / partial / miss")
    assert report(out)["scored"] == 1


# --- the three sheets that were not answers ---------------------------------
#
# FOUND BY SCORING, NOT BY WRITING THE FILTER. The first pass shipped 60 sheets and three of them
# were not answers at all. Marcus scored two a MISS, and both were on `office_look_18` -- so the
# uncorrected count read 6 misses where the truth is 4, inflating the miss count by half on the one
# frame that carries the round's finding.


def test_a_dry_run_placeholder_is_not_an_answer():
    """The harness's OWN text, emitted instead of calling the model. Failure family 24 exactly: an
    instrument counting the system's output as user-facing behaviour."""
    assert is_deferral("(dry) turn 1: navy blazer over the white oxford, dark indigo denim.")


def test_the_fork_read_failed_line_is_not_an_answer():
    """Board-approved copy, on `photo_injected_failure` -- a pack that DELIBERATELY breaks the
    read. Scoring correct behaviour on a deliberately broken frame as a miss measures the pack."""
    assert is_deferral("Give me another second on that one. My read didn't come together.")


def test_an_equipment_claim_is_not_an_answer():
    """Also a live instance of the R3 defect, which the sensory gate now flags. Either way it is
    not a read of the outfit."""
    assert is_deferral("No image came through on my end. Can your friend resend it?")


def test_report_excludes_a_non_answer_that_was_already_scored(tmp_path):
    """AT REPORT TIME AS WELL AS DRAW TIME. The draw now filters these, but a sheet already marked
    must not be counted retroactively either -- otherwise the published rate depends on when the
    sample happened to be drawn."""
    out = tmp_path / "out"
    (out / "scoring").mkdir(parents=True)
    key = {
        "good0001": {"frame": "f1", "pack": "p1", "run": "r1", "eura": "The trousers are the thing to fix."},
        "dry00001": {"frame": "f1", "pack": "p1", "run": "r1", "eura": "(dry) turn 1: navy blazer."},
    }
    for i, tid in enumerate(key, 1):
        boxes = "\n".join(f"- [{'x' if v == 'miss' else ' '}] {v}" for v in VALUES)
        (out / "scoring" / f"{i:03d}_{tid}.md").write_text(f"# {i}\n\n{boxes}\n")
    (out / "scoring_key.json").write_text(json.dumps(key))
    r = report(out)
    assert r["scored"] == 1
    assert r["not_an_answer"] == 1
    assert r["counts"]["miss"] == 1


def test_report_does_not_touch_the_tracked_scores_unless_asked(tmp_path):
    """Same defect the collector had and the same fix. The marks cannot be regenerated by running
    anything."""
    from harness.taste_labels import score as score_mod

    tracked = Path(score_mod.__file__).resolve().parent / "scores.json"
    before = tracked.read_text() if tracked.is_file() else None
    out = tmp_path / "out"
    (out / "scoring").mkdir(parents=True)
    (out / "scoring_key.json").write_text(json.dumps({}))
    report(out)
    assert (tracked.read_text() if tracked.is_file() else None) == before
