"""J0.5 — the flag's OFF path is byte-identical, and the finding is pinned as a limitation.

The tests that matter here are not "does the new text exist". They are (a) that flag-off is
unchanged, because this touches the prompt every photo turn runs through, and (b) that the
LIMITATION survives -- opening the channel did not reach the labels, and a later reader must not
mistake the observation fix for a taste fix.
"""

from __future__ import annotations

import importlib
import os

import pytest


def _prompts(flag: str):
    """Re-import the prompt module under a given flag value. config reads os.getenv at import."""
    prev = os.environ.get("EURA_J05_MINOR_RUNG")
    os.environ["EURA_J05_MINOR_RUNG"] = flag
    try:
        import services.reasoner.config as cfg
        import services.reasoner.prompts as pr

        importlib.reload(cfg)
        importlib.reload(pr)
        return pr, cfg
    finally:
        if prev is None:
            os.environ.pop("EURA_J05_MINOR_RUNG", None)
        else:
            os.environ["EURA_J05_MINOR_RUNG"] = prev


@pytest.fixture(scope="module", autouse=True)
def _restore():
    yield
    _prompts("0")  # leave the module in its default state for every other test in the session


def _verdict_user(pr):
    from services.reasoner.schema import SubjectBlock

    _s, u = pr.build_verdict_prompt(SubjectBlock(subject_type="single", provenance="unknown"), {"garments": []})
    return u


class TestTheOffPathIsUnchanged:
    """This edits the prompt on the photo path. Flag off must be the prompt that shipped."""

    def test_verdict_user_block_is_byte_identical_off(self):
        off, _ = _prompts("0")
        baseline = _verdict_user(off)
        on, _ = _prompts("1")
        assert _verdict_user(on) != baseline, "flag on must change something or it is not wired"
        off2, _ = _prompts("0")
        assert _verdict_user(off2) == baseline, "flag off drifted after a flag-on import"

    def test_perception_rules_off_carry_no_sweep(self):
        off, _ = _prompts("0")
        assert "SWEEP FOR HOW THE GARMENTS SIT" not in off.PERCEPTION_RULES
        assert "HOW THIS GARMENT SITS ON THIS BODY" not in off._OBSERVATION_FIELDS

    def test_prompt_version_records_the_arm(self):
        """A run's artifact must say which prompt produced it, or the two arms are not separable
        after the fact -- the round's rule against reading a number off a stored card."""
        _off, cfg_off = _prompts("0")
        assert not cfg_off.VERDICT_PROMPT_VERSION.endswith("+minor")
        _on, cfg_on = _prompts("1")
        assert cfg_on.VERDICT_PROMPT_VERSION.endswith("+minor")


class TestBothLocksShipTogether:
    """Either half alone measured 0/3. Shipping one without the other is a no-op that looks
    like a fix, so the flag must gate both or neither."""

    def test_on_carries_the_observation_half_and_the_verdict_half(self):
        on, _ = _prompts("1")
        assert "HOW THIS GARMENT SITS ON THIS BODY" in on._OBSERVATION_FIELDS
        assert "SWEEP FOR HOW THE GARMENTS SIT" in on.PERCEPTION_RULES
        assert "CHECK EACH ONE BEFORE YOU ANSWER" in _verdict_user(on)

    def test_the_sweep_demands_every_applicable_item(self):
        """Reporting only the hem is the omission the sweep exists to stop: with the first draft
        the waistband was never emitted on any of three reps."""
        on, _ = _prompts("1")
        assert "EMIT EVERY ITEM THAT APPLIES" in on.PERCEPTION_RULES


class TestTheGuardsThatMustNotBeRelaxed:
    def test_broken_is_not_widened(self):
        """The fix is on `minor`. #654's `broken` rung and Marcus's kango_fit ruling are the
        over-calling guard and this item must not touch them."""
        on, _ = _prompts("1")
        u = _verdict_user(on)
        assert "FABRIC THAT MERELY REACHES THE FLOOR IS DRAPE, NOT DAMAGE" in u
        assert "VOLUME, LENGTH AND LOOSENESS ARE CHOICES AND ARE NEVER BROKEN BY THEMSELVES" in u

    def test_the_new_minor_text_restates_the_guard(self):
        """A positive list is an invitation to over-call unless the guard travels with it."""
        on, _ = _prompts("1")
        u = _verdict_user(on)
        i = u.index("CHECK EACH ONE BEFORE YOU ANSWER")
        tail = u[i : i + 1400]
        assert "DELIBERATE wide leg" in tail
        assert "merely reaches the floor" in tail

    def test_the_sweep_stays_taste_blind(self):
        """PERCEPTION_RULES rule 1 is that the stage carries no valuation. A sweep that asked
        'do these fit' would move the grading upstream of the stage that is allowed to grade."""
        on, _ = _prompts("1")
        assert "STILL RULE 1" in on.PERCEPTION_RULES
        assert "never the verdict" in on.PERCEPTION_RULES


class TestTheLimitationIsPinned:
    """THE POINT OF THIS CLASS. The flag fixes the OBSERVATION (0/12 -> 12/12) and does NOT move
    the break rate (0/12 -> 0/12) or reach the founder labels. A later reader who sees a
    green suite and an observation fix must not conclude the taste gap closed."""

    def test_the_report_records_that_breaks_did_not_move(self):
        from pathlib import Path

        doc = Path(__file__).resolve().parents[2] / "docs" / "plans" / "EURA_PHASE_J_J05_BREAKS_CHANNEL.md"
        assert doc.is_file(), "the J0.5 finding must ship with the code that produced it"
        text = doc.read_text()
        assert "0 / 12" in text and "12 / 12" in text
        assert "It looks, and it disagrees" in text
        assert "not reproducible" in text
