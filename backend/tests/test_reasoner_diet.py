"""Build-failing information-diet invariant (kickoff task 2, schema §2, DESIGN_LOG DECISION 4).

The whole authoritative-verdict guarantee rests on ONE property: Phase B never receives taste.
These tests FAIL THE BUILD if taste_identity (or any taste-bearing signal) ever appears in the
verdict room. This is the enforcement, not a convention.
"""

from __future__ import annotations

import pytest

from services.reasoner.diet import (
    FORBIDDEN_VERDICT_INPUTS,
    DietViolation,
    assert_verdict_diet_clean,
    build_diet_audit,
)
from services.reasoner.pipeline import (
    FIT_INPUTS_V1,
    PERCEPTION_INPUTS_V1,
    VERDICT_INPUTS_V1,
)


def test_pipeline_verdict_inputs_contain_no_taste():
    """The EXACT inputs the pipeline hands Phase B must never include a taste-bearing signal."""
    assert "taste_identity" not in VERDICT_INPUTS_V1
    assert set(VERDICT_INPUTS_V1).isdisjoint(FORBIDDEN_VERDICT_INPUTS), (
        f"taste leaked into B's inputs: {set(VERDICT_INPUTS_V1) & FORBIDDEN_VERDICT_INPUTS}"
    )


def test_taste_identity_is_forbidden_in_verdict():
    assert "taste_identity" in FORBIDDEN_VERDICT_INPUTS


def test_build_diet_audit_clean_row():
    audit = build_diet_audit(PERCEPTION_INPUTS_V1, VERDICT_INPUTS_V1, FIT_INPUTS_V1)
    assert audit.taste_in_verdict_room is False
    # The persisted proof: taste is present in C's room, absent from B's.
    assert "taste_identity" in audit.fit_inputs
    assert "taste_identity" not in audit.verdict_inputs


def test_build_diet_audit_raises_when_taste_leaks():
    with pytest.raises(DietViolation):
        build_diet_audit(
            perception_inputs=["subject"],
            verdict_inputs=["subject", "perception", "taste_identity"],  # the forbidden merge
            fit_inputs=FIT_INPUTS_V1,
        )


def test_assert_verdict_diet_clean_raises_on_any_forbidden():
    for forbidden in FORBIDDEN_VERDICT_INPUTS:
        with pytest.raises(DietViolation):
            assert_verdict_diet_clean(["subject", "perception", forbidden])


def test_fit_may_carry_taste():
    """The one forbidden merge is B<-taste. C carrying taste is correct and must NOT raise."""
    assert_verdict_diet_clean(VERDICT_INPUTS_V1)  # clean
    audit = build_diet_audit(PERCEPTION_INPUTS_V1, VERDICT_INPUTS_V1, FIT_INPUTS_V1)
    assert audit.taste_in_verdict_room is False
