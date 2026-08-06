"""WEATHER CAN WARN, IT CANNOT VETO — board #625 found it, #626 ruled it.

THE DEFECT, measured on the matrix at n=3 on main. `off` is the ONLY veto in derive_disposition, so
it becomes disposition `no`, a flat rejection. Three `off` rows carried no floor — the branch
is_replacement (#581 §4) structurally cannot reach, because that rule reads a FloorCheck and weather
does not produce one:

    black_tank + errands @30F   bridge "add a warm jacket and suitable footwear"    was off
    kango + gallery @95F        bridge "remove the jacket"                          was off
    tuxedo + a casual beach hangout (no weather stated)                             off, and RIGHT

So a cold errands turn returned a flat no for an outfit a coat fixes — exactly the harm #575 named,
surviving in the one branch the #581 §4 fix could not see.

MARCUS'S RULING: weather is almost always ADD A COAT. A stylist who says start over when the answer
is grab a jacket is a bad stylist. Cap by construction, not by asking the model — a prompt rule
would be ignored the way the bridge rule was ignored 8 times out of 8.
"""

from __future__ import annotations

from services.reasoner.floors import FloorCheck
from services.reasoner.pipeline import cap_weather_veto
from services.reasoner.schema import SituationBlock


def _sit(fit="off", **kw) -> SituationBlock:
    return SituationBlock(occasion_fit=fit, what_clashes=kw.pop("clash", ""), bridge=kw.pop("bridge", ""), **kw)


# --------------------------------------------------------------------------------------------
# The cap itself
# --------------------------------------------------------------------------------------------
def test_a_weather_off_is_softened_to_borderline():
    """The measured case: black_tank + errands @30F, bridge 'add a warm jacket'. A coat is an
    addition, so `no` was the wrong answer and `almost` is the right one."""
    sit = cap_weather_veto(_sit("off", clash="inadequate warmth for cold weather"), "30F", floor_failed=False)
    assert sit.occasion_fit == "borderline"


def test_a_failed_floor_is_never_softened_by_weather():
    """The floor is the mechanism that is ALLOWED to reject (#581 §6) and it is computed without the
    photo. A tank top at a black tie gala in July is still off — weather has no business touching a
    formality veto."""
    sit = cap_weather_veto(_sit("off"), "95F", floor_failed=True)
    assert sit.occasion_fit == "off"


def test_no_weather_stated_leaves_the_veto_alone():
    """tuxedo + a casual beach hangout carries NO weather, and its `off` is correct — the bridge
    there is 'swap tuxedo for a casual shirt and shorts', which is a replacement, not an addition.
    The cap must not reach it."""
    for weather in (None, "", "   "):
        assert cap_weather_veto(_sit("off"), weather, floor_failed=False).occasion_fit == "off"


def test_the_cap_only_ever_touches_off():
    """It is a CAP, not a grader. Everything below the veto is THE ROOM's call and stays untouched —
    the layer has been calibrated since #435 and this must not become a second opinion on it."""
    for fit in ("on", "borderline", "conditional"):
        assert cap_weather_veto(_sit(fit), "30F", floor_failed=False).occasion_fit == fit


def test_the_cap_never_hardens():
    """It can only soften. A weather turn must never make a passing read worse."""
    assert cap_weather_veto(_sit("on"), "30F", floor_failed=False).occasion_fit == "on"


# --------------------------------------------------------------------------------------------
# The wiring — where the bug actually was
# --------------------------------------------------------------------------------------------
def test_floor_failed_is_computed_from_the_checks_not_from_the_result():
    """THE TAUTOLOGY THIS PINS, which is the bug I wrote first and caught before running anything.

    The obvious wiring reads `situation.occasion_fit == "off"` after apply_floor and passes that as
    floor_failed. It is a tautology: by that point THE ROOM's own weather-driven `off` is
    indistinguishable from a floor veto, because both have landed in the SAME FIELD. The cap would
    then see every off as a floor failure and never fire — a fix that ships, passes review, and does
    nothing.

    So the call site derives it from worst_check(floor_checks). This test states the property that
    makes the difference visible: identical situations, identical weather, opposite outcomes,
    decided ONLY by where floor_failed came from.
    """
    passing = FloorCheck(bucket="business_formal", satisfied=["collared shirt"], missing=[], disqualifiers_present=[])
    failing = FloorCheck(bucket="business_formal", satisfied=[], missing=["a suit"], disqualifiers_present=[])

    assert passing.passes and not failing.passes

    # A floor that PASSED cannot be the reason for the off -> weather softens it.
    assert cap_weather_veto(_sit("off"), "30F", floor_failed=not passing.passes).occasion_fit == "borderline"
    # A floor that FAILED is the reason -> the veto survives.
    assert cap_weather_veto(_sit("off"), "30F", floor_failed=not failing.passes).occasion_fit == "off"


def test_the_join_does_not_read_the_result_to_decide_floor_failed():
    """The static half of the test above: if someone later 'simplifies' the call site back to
    reading occasion_fit, the cap silently stops working and every other test here still passes,
    because they all call cap_weather_veto directly."""
    import inspect

    from services.reasoner import pipeline

    src = inspect.getsource(pipeline.resolve_situation)
    call = src[src.index("cap_weather_veto") :]
    assert "worst_check" in src, "floor_failed must come from the floor checks"
    assert 'occasion_fit == "off"' not in call, (
        "reading the RESULT to decide whether the floor caused it is the tautology — the cap would never fire"
    )


def test_there_is_exactly_one_join_and_both_callers_use_it():
    """WHY resolve_situation EXISTS AT ALL. The calibration harness used to call apply_floor itself
    and stop there, so the instrument grading the join ran a DIFFERENT code path than production —
    the weather cap measured as "not firing" on its first run purely because room_matrix never
    called it.

    Pinning it here rather than trusting it: run_ab must not fold the floor by hand, and the harness
    must reach the join through the same function. The failure this prevents is silent and it
    flatters — a harness that quietly stops exercising a layer keeps reporting confidently."""
    import inspect
    from pathlib import Path

    from services.reasoner import pipeline

    assert "resolve_situation" in inspect.getsource(pipeline.run_ab)
    assert "apply_floor" not in inspect.getsource(pipeline.run_ab), "run_ab must go through the join, not around it"

    harness = (Path(__file__).parent.parent / "scripts/room_matrix.py").read_text(encoding="utf-8")
    assert "resolve_situation" in harness, "the calibration harness must measure the shipping join"
    assert "apply_floor(" not in harness, "reconstructing the join is how the instrument desyncs"
