"""The join: disposition is DERIVED from floor + severity + has-break — NOT from execution_score
(board #397 R1). Deriving it from the break set means it CANNOT contradict its own breaks: the old
bug where an independently-emitted score sat at 8 beside a major break (disposition capped at
"almost" while the raw score stayed 8) is structurally impossible. The three levels map onto
floor-fail / floor-pass-with-break / floor-pass-clean.
"""

from __future__ import annotations

from services.reasoner.config import derive_disposition


def test_occasion_off_is_the_only_veto():
    """board #435 §5: occasion is a SEPARATE graded signal. occasion_fit 'off' (a hard, non-bridgeable
    mismatch) is the ONLY thing that produces 'no' — taste never rejects and a garment break never
    rejects, only the situation does (#394 §5). 'off' dominates regardless of break severity."""
    assert derive_disposition("off", None) == "no"
    assert derive_disposition("off", "major") == "no"
    assert derive_disposition("off", "minor") == "no"


def test_occasion_borderline_is_almost():
    """A good outfit a notch off for the occasion (borderline) is BRIDGEABLE -> 'almost' + bridge, NOT
    'no' (the #441 fix: a hoodie for a night out is not broken). Same rung as a serious garment fix."""
    assert derive_disposition("borderline", None) == "almost"
    assert derive_disposition("borderline", "minor") == "almost"
    assert derive_disposition("borderline", "major") == "almost"


def test_no_major_break_is_yes_clean_or_minor_only():
    """occasion 'on' (or None = unconstrained) + no MAJOR break -> 'yes' (severity is the discriminator).
    A MINOR break does NOT demote — she agrees and can still name the small thing. Demoting on any break
    would make 'yes' fire only on an empty break list (rare), re-creating the always-object failure."""
    assert derive_disposition("on", None) == "yes"  # clean, right for the occasion
    assert derive_disposition(None, None) == "yes"  # clean, no occasion stated -> never vetoes
    assert derive_disposition("on", "minor") == "yes"  # minor break stays yes
    assert derive_disposition(None, "minor") == "yes"


def test_major_break_is_almost():
    """A MAJOR garment break + occasion on/unstated -> 'almost' (a serious fix to voice). Never 'no' —
    only occasion 'off' vetoes."""
    assert derive_disposition("on", "major") == "almost"
    assert derive_disposition(None, "major") == "almost"


def test_no_score_no_contradiction():
    """The bug #397 §6b fixed: disposition derives from the break set + situation, never a model scalar,
    so a major-broken read is NEVER 'yes' (execution_score deleted, board R3)."""
    assert derive_disposition("on", "major") == "almost"  # major break -> never yes
    assert derive_disposition("on", None) == "yes"  # clean + right occasion -> yes
