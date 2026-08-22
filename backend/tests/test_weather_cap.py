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


# --------------------------------------------------------------------------------------------
# THE DISCRIMINATOR (2026-08-12). `weather is stated` turned out to be the wrong question.
# --------------------------------------------------------------------------------------------
def test_the_production_default_does_not_soften_a_veto():
    """THE BUG THIS PINS, and the whole reason the cap needed a second look.

    The original discriminator was "was weather stated". In production the answer is ALWAYS yes:
    session_state defaults context["weather"] to "mild" and the ambient producer overwrites it with
    "72°F, clear", so both reasoner call sites in rating_handlers pass a weather string on every
    turn. Every unfloored `off` was therefore softened to `borderline` — a flat verdict downgrade
    across the board, since `off` is the only veto in derive_disposition.

    It hid because the harness passes weather=None on the control above, the one input production
    never sends. Measured on the matrix at n=2: tuxedo + a beach hangout is `off` with weather=None
    and `borderline` with weather="mild". Same photo, same occasion, same code path.

    "mild" carries no temperature. It is an unstated weather wearing a word, and it must behave
    like one."""
    for weather in ("mild", "72°F, clear", "clear", "sunny", "temperate"):
        got = cap_weather_veto(_sit("off"), weather, floor_failed=False).occasion_fit
        assert got == "off", f"{weather!r} softened a veto it has no business touching"


def test_the_ruled_examples_still_cap():
    """#626's ruling is untouched: "you will be cold" is a warning, not a rejection. Both rows that
    produced that ruling must still soften, or this narrowing has quietly repealed it."""
    for weather in ("30F", "30F and windy", "95F", "freezing", "scorching"):
        got = cap_weather_veto(_sit("off"), weather, floor_failed=False).occasion_fit
        assert got == "borderline", f"{weather!r} is adverse and should still cap"


def test_a_descriptive_word_counts_as_stated_weather():
    """Somebody who says "it's freezing" has said something about the temperature. Reading only
    measurements would put the cap back to firing on vocabulary rather than on meaning."""
    assert cap_weather_veto(_sit("off"), "cold", floor_failed=False).occasion_fit == "borderline"
    assert cap_weather_veto(_sit("off"), "mild", floor_failed=False).occasion_fit == "off"


def test_the_band_edges_are_where_config_says_they_are():
    """The thresholds are founder-tunable and live in config. Pinned so a change is a deliberate
    edit with a failing test attached, not a silent drift in what "adverse" means."""
    from services.reasoner.config import WEATHER_ADVERSE_ABOVE_F, WEATHER_ADVERSE_BELOW_F, weather_is_adverse

    assert weather_is_adverse(f"{WEATHER_ADVERSE_BELOW_F - 1}F")
    assert not weather_is_adverse(f"{WEATHER_ADVERSE_BELOW_F}F")
    assert weather_is_adverse(f"{WEATHER_ADVERSE_ABOVE_F + 1}F")
    assert not weather_is_adverse(f"{WEATHER_ADVERSE_ABOVE_F}F")


def test_weather_is_a_named_field_and_only_these_two():
    """#626 ITEM 2 WAS SUPERSEDED BY V6 (PR #567) — READ BOTH BEFORE CHANGING THIS.

    CD's #626 ruling was "do not build weather its own structured signal", and this
    test used to pin that. V6 then added `thermal` and `precipitation` to
    SituationBlock deliberately, arguing from Marcus's own ordering (weather first,
    occasion second, garment third) and from the evidence that precipitation reached
    the spoken line in 0 of 40 audit cells including a 41F funeral in the rain — a
    thing that goes first has to be a field you can read. The schema comment carries
    the full reasoning.

    The guard is kept rather than deleted, re-pointed at the CURRENT contract: weather
    is exactly TWO named fields with closed value sets. What #626 was really protecting
    against was weather sprawling through the artifact, and that risk is unchanged — a
    third weather field, or a free-text one, is a design change and should fail here.

    RATIFIED 2026-08-22 (board #776 ruling 4): V6 is the standing ruling and #626 item 2 is
    superseded. The board now agrees with the code, so this guard is the design of record
    rather than a note about a disagreement.
    """
    from dataclasses import fields

    names = {f.name for f in fields(SituationBlock)}
    weather_fields = {n for n in names if n in {"thermal", "precipitation"}}
    assert weather_fields == {"thermal", "precipitation"}, (
        f"V6's two weather fields are the contract; got {sorted(weather_fields)}"
    )

    stray = {n for n in names if ("weather" in n or "thermal" in n) and n != "thermal"}
    assert not stray, (
        f"a THIRD weather field appeared on SituationBlock ({sorted(stray)}) — #626's "
        "concern was sprawl, and that half of the ruling still stands"
    )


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
