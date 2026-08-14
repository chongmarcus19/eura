"""T2 — the remedy ladder in THE TASTE's system prompt.

WHY THIS ITEM EXISTS, in one measurement. On the frozen 40-cell fixture, before and after every
other change this run, `styling_move_fixes` was 0 and 18 of the 24 fix-bearing cells prescribed
tailoring or length work. Not one fix in forty asked the user to do something with the clothes
already on his body. The stage was never told it had a cheaper rung to reach for.

The risk the ladder creates is the mirror image: a stage that softens a real tailoring call into a
tuck that does not solve it. Rung 4 must stay reachable, which is what the last test here pins.
"""

from __future__ import annotations

import importlib
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))


def _prompts(monkeypatch, ladder: str):
    monkeypatch.setenv("EURA_REMEDY_LADDER", ladder)
    import services.reasoner.config as config
    import services.reasoner.prompts as prompts

    importlib.reload(config)
    return importlib.reload(prompts), config


def test_the_ladder_is_present_and_stamped_when_the_flag_is_on(monkeypatch):
    prompts, config = _prompts(monkeypatch, "1")
    assert "THE REMEDY LADDER" in prompts.FIT_SYSTEM
    assert "+ladder" in config.FIT_PROMPT_VERSION


def test_the_flag_removes_it_cleanly(monkeypatch):
    """Revertible without a code change — the run ships behind flags and this is the way back."""
    prompts, config = _prompts(monkeypatch, "0")
    assert "THE REMEDY LADDER" not in prompts.FIT_SYSTEM
    assert "+ladder" not in config.FIT_PROMPT_VERSION
    # the rest of the stage's contract is untouched by the flag
    assert "HARD RULES:" in prompts.FIT_SYSTEM
    assert "taste_direction" in prompts.FIT_SYSTEM


def test_all_four_rungs_are_named_in_cost_order(monkeypatch):
    prompts, _ = _prompts(monkeypatch, "1")
    text = prompts.FIT_SYSTEM
    rungs = [text.index(f"RUNG {n} —") for n in (1, 2, 3, 4)]
    assert rungs == sorted(rungs), "the rungs must read cheapest-first or the instruction inverts"


def test_rung_four_stays_reachable(monkeypatch):
    """THE MIRROR-IMAGE FAILURE. A ladder that only pushes downward would trade an over-called hem
    for an under-called one — a tuck that does not solve the break is a WRONG fix, not a cheap one,
    and this stage's worse failure has always been going quiet on a real problem."""
    prompts, _ = _prompts(monkeypatch, "1")
    text = prompts.FIT_SYSTEM
    assert "DO NOT CLIMB DOWN FOR THE SAKE OF IT" in text
    assert "not a cheaper answer, it is a wrong one" in text
    assert "never what to pretend" in text


def test_the_ladder_does_not_contradict_the_headwear_rule(monkeypatch):
    """Rung 1 names moves involving what he has on; C9's protected items must stay out of scope."""
    prompts, _ = _prompts(monkeypatch, "1")
    ladder = prompts.FIT_SYSTEM[prompts.FIT_SYSTEM.index("8. THE REMEDY LADDER") :]
    for protected in ("durag", "kufi", "turban", "hijab", "hat", "headwrap", "brace"):
        # WORD-BOUNDED, because the naive form matched "hat" inside "that" and failed on the
        # ladder's own prose. A substring test here would have looked like a real contradiction.
        assert not re.search(rf"\b{protected}\b", ladder, re.I), protected
    assert "NEVER A FIX THAT REMOVES HEADWEAR" in prompts.FIT_SYSTEM


def test_attempt_two_is_reverted_and_stays_reverted(monkeypatch):
    """ATTEMPT 2, AND ITS RESULT. The prose rule alone moved styling moves from 0 to 2 of 18
    fix-bearing cells, so attempt 2 made the ladder an EMITTED field — the reasoning being that a
    constraint the model must say out loud holds where advice does not, which is what happened for
    P1's visibility contract and C1's lead.

    It does not hold here. The field reached the assembled prompt (verified directly) and
    gpt-5.6-terra emitted a rung on 0 of 26 fixes. Pinned so nobody re-adds inert text to a prompt
    that is deliberately kept tight."""
    prompts, _ = _prompts(monkeypatch, "1")
    _, user = prompts.build_fit_prompt({"breaks": [], "verdict": {}}, "lane", [], "", None)
    assert '"rung"' not in user


def test_the_rung_survives_the_mapper_and_a_pre_t2_artifact_still_maps():
    """Persisted rather than discarded, so the scoreboard can read the stage's OWN classification
    instead of inferring one from the fix text with a regex that has been wrong twice this run."""
    from services.reasoner.schema import Fix

    assert Fix(rank=1, addresses_break_id="b", fix="f", taste_direction="t", source="gap").rung is None
    assert Fix(rank=1, addresses_break_id="b", fix="f", taste_direction="t", source="gap", rung=1).rung == 1


def test_only_a_real_rung_number_is_kept():
    """A model that writes "rung": "one" or omits it must not produce a bogus integer — the field is
    evidence, and a fabricated one would be worse than none."""
    import services.reasoner.pipeline as pipeline

    src = Path(pipeline.__file__).read_text(encoding="utf-8")
    assert 'in ("1", "2", "3", "4") else None' in src


def test_a_clean_yes_says_the_elevation_rather_than_offering_it():
    """T4, SECOND HALF. Removing the TASTE-side gate got `enhancement` emitted on 22 of 40 cells,
    and elevation_rate_on_yes stayed at 0.0 across 120 draws. It reached the prompt every time and
    lost every time: offered as "optional, only if it fits the budget" inside a 30-word cap, it is
    the first thing cut. Same shape as C1 — a candidate handed over as optional is not a candidate.

    D7 is that a `yes` owes him something, and Wahab's example of what taste is for — "an
    enhancement that fits your taste is a simple watch" — is exactly this line."""
    from controller.handlers.rating_handlers import _build_fork_rating_user_msg

    v = {
        "derived": {"disposition": "yes"},
        "subject": {"occasion": "a night out"},
        "situation_block": {"occasion_fit": "on"},
        "fit_block": {"fixes": [], "register": "agree", "enhancement": "a slim unbranded watch"},
        "verdict_block": {"breaks": [], "verdict": {"judgment": "j"}},
    }
    msg = _build_fork_rating_user_msg(v, "x", "a night out", False, True)
    assert "the one thing you owe him" in msg
    assert "a slim unbranded watch" in msg
    assert "only if it fits the budget" not in msg
