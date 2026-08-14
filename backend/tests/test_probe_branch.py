"""V2 / board #467c — an unresolved CONDITIONAL read outranks a verdict. Pure: no LLM, no DB.

CORRECTED AFTER SHIPPING, and the correction is worth more than the item. V2 first read
`needs_clarification` alone, on the strength of 8 of 40 baseline cells returning a confident verdict
under an open question. Both halves of that were wrong.

  THE 8 CELLS WERE ALL THE UNSTATED-OCCASION PATH. situation_for_unstated_occasion writes
  occasion_fit "on" with needs_clarification True deliberately, and its docstring says outright that
  derive_disposition is untouched there — the field is a signal for the venue gate, not a verdict
  input. Reading it alone made an unnamed occasion suppress the fit verdict, which is precisely what
  that function exists to prevent.

  AND THE DEFECT WAS IN THE HARNESS. _venue_clarification_gate intercepts the unstated-occasion turn
  at rating_handlers.py:1321, BEFORE any narration path, so production never voices a verdict under
  that question. The audit runner calls the narrator directly and bypasses the gate. The 8 cells
  were a path production does not take.

So probe now requires a genuine conditional read. On the same fixture 0 cells reach one, which
makes this branch currently inert — the honest state, and the reason the tests below pin the
unstated-occasion case explicitly rather than trusting the rule to stay narrow.
"""

from __future__ import annotations

import importlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))


def _derive(monkeypatch, enabled=True):
    monkeypatch.setenv("EURA_CALL_PROBE", "1" if enabled else "0")
    import services.reasoner.config as config

    return importlib.reload(config).derive_disposition


def test_a_conditional_read_with_an_open_question_suppresses_the_verdict(monkeypatch):
    """The case #467c was actually written for: the occasion IS stated, and THE ROOM cannot resolve
    it without knowing one more thing."""
    d = _derive(monkeypatch)
    assert d("conditional", None, True) == "probe"
    assert d("conditional", "major", True) == "probe"


def test_an_unnamed_occasion_never_changes_the_verdict(monkeypatch):
    """THE REGRESSION THIS ITEM SHIPPED WITH, pinned so it cannot come back.

    situation_for_unstated_occasion writes occasion_fit "on" + needs_clarification True on purpose,
    to hand _venue_clarification_gate the case it was written for. It is not a conditional read and
    it must not touch the disposition — "never wrongly veto an unconstrained turn" is the whole
    reason that block is written structurally instead of asked for."""
    d = _derive(monkeypatch)
    assert d("on", None, True) == "yes"
    assert d("on", None, False) == "yes"
    assert d("on", "major", True) == "almost"  # the BREAK demotes it, not the question


def test_a_hard_mismatch_outranks_the_question(monkeypatch):
    """`off` sits ABOVE probe deliberately. Asking "where are you headed?" about gym shorts at a
    black-tie wedding is not humility, it is a dodge — the answer cannot change the verdict."""
    d = _derive(monkeypatch)
    assert d("off", "major", True) == "no"


def test_a_borderline_read_is_not_a_conditional_one(monkeypatch):
    """`borderline` is a RESOLVED read that landed a notch off — bridgeable, and the bridge is the
    answer. Only `conditional` means the room could not be resolved at all."""
    d = _derive(monkeypatch)
    assert d("borderline", "major", True) == "almost"


def test_the_flag_restores_the_previous_interim_exactly(monkeypatch):
    d = _derive(monkeypatch, enabled=False)
    assert d("on", None, True) == "yes"
    assert d("borderline", "major", True) == "almost"
    assert d("conditional", None, True) == "almost"
    assert d("conditional", "major", True) == "almost"


def test_probe_is_a_valid_artifact_disposition():
    """checks.py validates the disposition against a tuple. Omitting probe there would mark every
    defer-and-ask artifact malformed."""
    from services.reasoner.schema import Disposition

    assert "probe" in getattr(Disposition, "__args__", ())


def test_the_narrator_accepts_probe_rather_than_falling_through_to_silence(monkeypatch):
    """The guard in _build_fork_rating_user_msg returns None for an unrecognised disposition, and
    None routes to the honest-failure line. Leaving probe out would make her say nothing at all on
    exactly the turns where the right answer is one short question."""
    from controller.handlers.rating_handlers import _build_fork_rating_user_msg

    verdict = {
        "derived": {"disposition": "probe"},
        "subject": {"occasion": "a night out"},
        "situation_block": {
            "occasion_fit": "conditional",
            "needs_clarification": True,
            "hinges_on": "venue formality",
            "clarifying_question": "where are you headed tonight?",
            "what_clashes": "",
            "bridge": "",
        },
        "fit_block": {"fixes": [], "register": "agree"},
        "verdict_block": {"breaks": [], "verdict": {"judgment": "j"}},
    }
    msg = _build_fork_rating_user_msg(verdict, "how's this look", "a night out", False, True)
    assert msg is not None
    assert "DO NOT GIVE A VERDICT" in msg
    assert "venue formality" in msg
    assert "where are you headed tonight?" in msg


def test_the_probe_turn_does_not_also_ask_a_reaction_question(monkeypatch):
    """Every other disposition ends on "how's that feel". On a probe that is two questions in thirty
    words and he answers neither — the clarifying question IS the turn."""
    from controller.handlers.rating_handlers import _build_fork_rating_user_msg

    verdict = {
        "derived": {"disposition": "probe"},
        "subject": {"occasion": "a night out"},
        "situation_block": {
            "occasion_fit": "conditional",
            "needs_clarification": True,
            "hinges_on": "venue formality",
            "clarifying_question": "where are you headed?",
            "what_clashes": "",
            "bridge": "",
        },
        "fit_block": {"fixes": [], "register": "agree"},
        "verdict_block": {"breaks": [], "verdict": {"judgment": "j"}},
    }
    msg = _build_fork_rating_user_msg(verdict, "x", "a night out", False, True)
    assert "reaction question about the outfit" not in msg
    assert "No verdict, no fix, no second" in msg


def test_the_artifact_validator_recomputes_probe_the_same_way_the_pipeline_derived_it(monkeypatch):
    """check_disposition recomputes DISPOSITION_RULE independently and diffs it against what was
    stored. It was omitting needs_clarification, which is an INPUT to that rule since V2 — so every
    conditional read the pipeline correctly called `probe` recomputed as `almost` and the check
    reported a well-formed artifact as a mismatch.

    Latent on the current fixture only because 0 cells reach a conditional read. The first one in
    production would have failed validation for being right."""
    # RELOADED DELIBERATELY. The flag tests above reload services.reasoner.config under monkeypatch,
    # which leaves the module mutated for whatever imports it next — this test read a flag-OFF
    # config and failed while the code under test was correct. Reloading both re-binds checks to a
    # config with the shipping default.
    monkeypatch.delenv("EURA_CALL_PROBE", raising=False)
    import services.reasoner.checks as checks_mod
    import services.reasoner.config as config

    importlib.reload(config)
    check_disposition = importlib.reload(checks_mod).check_disposition

    art = {
        "verdict_block": {"breaks": []},
        "situation_block": {"occasion_fit": "conditional", "needs_clarification": True},
        "derived": {"disposition": "probe"},
    }
    assert check_disposition(art) == []

    # and it still catches a genuine mismatch
    art["derived"]["disposition"] = "yes"
    assert check_disposition(art), "a real disposition mismatch must still be reported"
