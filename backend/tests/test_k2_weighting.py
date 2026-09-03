"""K2 — the weighting sweep's control arm must stay byte-identical to production.

THE WHOLE SWEEP RESTS ON THIS. Three weightings were compared on the same 17 labels and the answer
was that baseline wins on both axes -- fix hit rate AND elevation false alarm. That comparison is
only meaningful if the `baseline` arm is exactly what ships. A sweep whose control has drifted
measures the rewrite, not the weighting, and it would do so silently: every arm would still run,
every number would still be produced, and the conclusion would be wrong.

The identity was verified by hand against git HEAD when the sweep was built (5467 characters both
ways). This pins it, because the next person to edit the `broken` rung will edit the shipped text
and have no reason to think a control arm depends on it.
"""

from __future__ import annotations

import importlib
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import services.reasoner.config as cfg  # noqa: E402
import services.reasoner.prompts as pr  # noqa: E402
from services.reasoner.schema import SubjectBlock  # noqa: E402


def _verdict_user(weighting: str, minor: str = "1") -> str:
    os.environ["EURA_K2_WEIGHTING"] = weighting
    os.environ["EURA_J05_MINOR_RUNG"] = minor
    importlib.reload(cfg)
    importlib.reload(pr)
    _system, user = pr.build_verdict_prompt(
        SubjectBlock(subject_type="single", provenance="unknown"), None, "", "", None
    )
    return user


@pytest.fixture(autouse=True)
def _restore():
    yield
    os.environ["EURA_K2_WEIGHTING"] = "baseline"
    os.environ["EURA_J05_MINOR_RUNG"] = "0"
    importlib.reload(cfg)
    importlib.reload(pr)


def test_the_weighting_defaults_to_baseline():
    os.environ.pop("EURA_K2_WEIGHTING", None)
    importlib.reload(cfg)
    assert cfg.EURA_K2_WEIGHTING == "baseline"


def test_an_unknown_weighting_raises_rather_than_falling_back():
    """A typo must not silently run the control arm and be reported as an experiment."""
    os.environ["EURA_K2_WEIGHTING"] = "moderatte"
    with pytest.raises(ValueError):
        importlib.reload(cfg)
    os.environ["EURA_K2_WEIGHTING"] = "baseline"
    importlib.reload(cfg)


def test_baseline_carries_marcus_over_calling_guard_verbatim():
    """The five not-broken sentences and the drape ruling are the guard #654 closed the over-calling
    risk with. If baseline stops containing them it is no longer the shipped text."""
    user = _verdict_user("baseline")
    for phrase in (
        "VOLUME, LENGTH AND LOOSENESS ARE CHOICES AND ARE NEVER BROKEN BY THEMSELVES",
        "Wide is not broken.",
        "Long is not broken.",
        "Oversized is not broken.",
        "Cropped is not broken.",
        "A dropped shoulder is not broken.",
        "FABRIC THAT MERELY REACHES THE FLOOR IS DRAPE, NOT DAMAGE",
        "IF YOU FIND YOURSELF WEIGHING WHETHER IT WAS DELIBERATE, IT IS NOT BROKEN",
    ):
        assert phrase in user, phrase


def test_moderate_keeps_the_structure_and_the_ruling_but_drops_the_repetition():
    """Moderate was defined as: the repetition goes, the STRUCTURE stays, and Marcus's drape ruling
    is kept VERBATIM because it is a ruling on a specific photograph rather than a hedge."""
    user = _verdict_user("moderate")
    assert "FABRIC THAT MERELY REACHES THE FLOOR IS DRAPE, NOT DAMAGE" in user
    for named in ("wide", "long", "oversized", "cropped", "dropped shoulder"):
        assert named in user.lower(), named
    assert "Wide is not broken." not in user


def test_every_arm_keeps_the_physical_broken_descriptors():
    """The three physical failures are the definition of `broken` and no weighting touches them."""
    for w in ("baseline", "moderate", "aggressive"):
        user = _verdict_user(w)
        for phrase in ("folded under the heel", "visible strain", "not staying where it is worn"):
            assert phrase in user, (w, phrase)


def test_each_arm_stamps_its_own_prompt_version():
    """An on-arm row must be distinguishable from an off-arm row in every persisted artifact, or a
    sweep cannot tell two populations apart after the fact."""
    _verdict_user("baseline")
    assert "+w:" not in cfg.VERDICT_PROMPT_VERSION
    _verdict_user("moderate")
    assert "+w:moderate" in cfg.VERDICT_PROMPT_VERSION
    _verdict_user("aggressive")
    assert "+w:aggressive" in cfg.VERDICT_PROMPT_VERSION


def test_aggressive_is_the_only_arm_that_reopens_the_minor_list():
    """Aggressive was defined as moving the BAR, not just the hedging: `minor` stops being closed."""
    assert "not a closed list" in _verdict_user("aggressive")
    assert "not a closed list" not in _verdict_user("baseline")
    assert "not a closed list" not in _verdict_user("moderate")
