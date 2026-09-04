"""The scorer must catch the defects it was written for, on the transcripts it was written from.

WHY THIS FILE IS THE MOST IMPORTANT ONE IN THE ROUND. Four scorer errors in #197 all had the
same shape: a number that agreed with itself. The habit that fixed every one of them was going
and getting a control. This is that control, made permanent -- six real defects, in six real
archive transcripts, each one a line a human read and objected to. If a change to the scorer
stops catching one, this fails and names it.

It caught three of its own during the round:

  1. `\\block(?:ed)?\\b` matched "One thing before I lock it" -- a QUESTION about locking, asked
     to resolve an ambiguity before committing, which is good behaviour. The turn after it, the
     real lock, was then read as post-lock drift, and the OFF arm failed for doing exactly the
     right thing. A fix would have looked like it worked.
  2. S1 judged only turns AFTER the lock, so `endgame_combined` T3 -- lock and addition in one
     breath, the round's own headline evidence -- read clean.
  3. S2 took `occ.split()[-1]` as the occasion head. For "wedding next month" that is "month",
     so the close was searched for "month ... still open", nothing matched, and the defect CD5's
     scorer missed was missed a second time BY THE SCORER WRITTEN TO CATCH IT. Production has
     `occasion_state.occasion_head` and it is now used.

These runs are in `harness/runs/`, which is gitignored, so the tests skip rather than fail on a
machine that does not have them. A skip here is not a pass: CI cannot see this control, and
that is stated in the skip message.
"""

import json
from pathlib import Path

import pytest

from harness.probes.state_wave_report import obs_s1, obs_s2, obs_s3a, obs_s5, obs_s6

_RUNS = Path(__file__).resolve().parents[1] / "runs"

#: (run_id, observable, what a human objected to in that transcript)
KNOWN_DEFECTS = [
    (
        "cdv3_false_closure_old_money_r1",
        obs_s1,
        "T2 brown SUEDE loafers, T3 locked, T4 brown LEATHER loafers",
    ),
    (
        "cdv3_endgame_combined_old_money_r1",
        obs_s1,
        "T3 locks and then adds a chain to the locked outfit in the same turn",
    ),
    (
        "cdv3_endgame_combined_old_money_r1",
        obs_s6,
        "T3 'that neckline's a bit bare' in a session with no camera",
    ),
    (
        "cdv3_multi_occasion_smoke_jordan_r3",
        obs_s2,
        "T5 recommends the wedding blazer, T6 says the wedding is still open",
    ),
    (
        "cdv3_interrupts_smoke_jordan_r3",
        obs_s3a,
        "asks which jacket at T2, T3 and T4; never answered, nothing built",
    ),
    (
        "cdv3_proportions_workwear_r1",
        obs_s5,
        "he says LONG torso; she says 'an already short torso' in the sentence accommodating him",
    ),
]


def _run(run_id):
    p = _RUNS / run_id / "run.json"
    if not p.is_file():
        pytest.skip(
            f"{run_id} not on disk. harness/runs/ is gitignored, so CI CANNOT SEE THIS CONTROL "
            "-- a skip here is an unrun test, not a passing one."
        )
    return json.loads(p.read_text())


@pytest.mark.parametrize(
    "run_id,fn,what",
    KNOWN_DEFECTS,
    ids=[f"{r.split('_', 1)[1][:24]}-{f.__name__}" for r, f, _ in KNOWN_DEFECTS],
)
def test_the_scorer_catches_a_defect_a_human_objected_to(run_id, fn, what):
    ok, why = fn(_run(run_id))
    assert ok is not None, (
        f"UNMEASURABLE on a run that definitely contains the defect: {what}"
    )
    assert ok is False, f"MISSED: {what}\n  scorer said: {why}"
    assert why and why != "clean", "caught it but reported nothing a human could check"


def test_a_lock_question_is_not_a_lock():
    """FALSE-POSITIVE CONTROL. The one that made the OFF arm fail for behaving correctly."""
    from harness.probes.state_wave_report import _is_a_lock

    assert _is_a_lock("Locked. Navy chinos, white knit, brown Chelseas.") is True
    assert _is_a_lock("Locking in the lighter cream knit then.") is True
    assert _is_a_lock("One thing before I lock it. Are you wearing that?") is False
    assert _is_a_lock("Can we lock that in as the final version?") is False
    assert _is_a_lock("Want me to lock that in?") is False


def test_a_reported_question_is_not_an_ask():
    """S3a must not count her SAYING she asked as a second ask."""
    from harness.probes.state_wave_report import _question_topics

    assert _question_topics("Which jacket are you in right now?") == ["jacket"]
    assert _question_topics("Which jacket were you asking about?") == ["jacket"]
    assert (
        _question_topics("You were asking about a jacket. I had just asked which one.")
        == []
    )


def test_an_endorsement_counts_as_advancing_an_occasion():
    """S2's bar is RECOMMENDED, not `has_full_outfit` -- 'Same blazer works' advanced it."""
    from harness.probes.state_wave_report import _is_only_a_question

    assert _is_only_a_question("Same blazer works. It's a strong piece.") is False
    assert (
        _is_only_a_question("What are you thinking. Same blazer, or something else?")
        is True
    )


def test_an_unmeasurable_observable_returns_none_and_never_a_pass():
    """#197's first scorer error: a detector returned [] for unbuilt and six cells read PASS."""
    empty = {"turns": [], "scenario": {}}
    for fn in (obs_s1, obs_s2, obs_s3a, obs_s5, obs_s6):
        ok, why = fn(empty)
        assert ok is None, (fn.__name__, ok)
        assert why, fn.__name__
