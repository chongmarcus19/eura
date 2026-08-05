"""Unit tests must not reach the live API — the guard for the bug that turned main red.

WHAT HAPPENED. The floor layer (#593) made run_ab call phases.run_floor unconditionally. Every
reasoner test that stubbed run_observation_room but not run_floor therefore made a REAL network
call. They passed on a dev machine, which has keys, and 401'd on CI, which does not — so main
merged red and the failure looked like an environment problem rather than a defect.

THE REAL COST WAS NOT THE RED BUILD. It was that "306 passed" locally meant less than it appeared
to: those tests were exercising a live model instead of the double they were written around, so
whatever they asserted about the pipeline was true of a network call nobody intended to make.

THIS GUARD IS THE CHEAP HALF OF THE LESSON. It cannot stop a test from making a call, but it makes
the SHAPE of the mistake visible: every phase entry point that run_ab reaches must be stubbable, and
a new one added to the pipeline without a stub in the shared helpers will show up here rather than
six hours later in CI.
"""

from __future__ import annotations

import inspect

from services.reasoner import phases, pipeline

# Every phase call run_ab can make. A new entry point added to the pipeline belongs in this list AND
# in the test doubles — that is the pairing this file exists to enforce.
_PHASE_ENTRY_POINTS = ("run_verdict", "run_observation_room", "run_floor")

# ...and run_c's. THE GUARD WATCHED ONE FAN-OUT AND THERE ARE TWO. run_ab was where the bug happened,
# so it is where the guard was pointed — but run_c reaches the API on exactly the same terms, and
# "this test stubs run_fit" has always been a claim about ONE name rather than about the function.
# Adding the second fan-out costs one list and closes the class instead of the instance, which is the
# same correction #525 made to the first version of this file.
_C_ENTRY_POINTS = ("run_fit",)


def _phases_called_by(fn) -> set[str]:
    src = inspect.getsource(fn)
    return {name for name in dir(phases) if name.startswith("run_") and f"phases.{name}(" in src}


def test_every_phase_run_ab_calls_is_named_here():
    """If run_ab grows a new phases.* call, this fails until it is listed — and listing it is the
    prompt to go stub it in the doubles. The failure mode being prevented is a phase that only the
    live API can satisfy quietly becoming mandatory."""
    unlisted = _phases_called_by(pipeline.run_ab) - set(_PHASE_ENTRY_POINTS)
    assert not unlisted, (
        f"run_ab calls {sorted(unlisted)}, which no test double knows to stub. Add it to "
        f"_PHASE_ENTRY_POINTS and to the doubles in test_read_beside_observation, "
        f"test_observation_room_merge, test_reasoner_situation_context, "
        f"test_reasoner_pipeline_smoke and test_fork_flag_on_gates."
    )


def test_every_phase_run_c_calls_is_named_here():
    """The same guard on the OTHER fan-out, and it is the one a topology change reaches next: merge
    2's reasoner half gave run_c a second phase call, which would have made 'stubs run_fit' stop
    meaning 'makes no network call'. That seam was ruled out at #610 and the guard is worth keeping
    anyway — it was only ever one list entry away from being complete."""
    unlisted = _phases_called_by(pipeline.run_c) - set(_C_ENTRY_POINTS)
    assert not unlisted, (
        f"run_c calls {sorted(unlisted)}, which no test double knows to stub. Add it to "
        f"_C_ENTRY_POINTS and to the doubles in test_verdict_persistence and "
        f"test_reasoner_taste_and_verdict."
    )


def test_all_named_entry_points_exist_and_are_async():
    """A stale name in the list would make the check above silently weaker — it would stop matching
    the thing it is supposed to be watching."""
    for name in (*_PHASE_ENTRY_POINTS, *_C_ENTRY_POINTS):
        fn = getattr(phases, name, None)
        assert fn is not None, f"{name} no longer exists on phases; the guard list is stale"
        assert inspect.iscoroutinefunction(fn), f"{name} is not async — the pipeline awaits it"


def test_no_test_stubs_thread_b_without_also_stubbing_the_floor():
    """THE GUARD THAT WOULD ACTUALLY HAVE CAUGHT IT, added after the first one did not.

    The check above verifies run_ab's phases are LISTED. That makes a new mandatory phase visible,
    and it is worth having — but it says nothing about whether any given test STUBS them, so it
    passed while one unstubbed call site was still live. #524 fixed five files by script, the script
    replaced only the first call site per file, and this test module has two.

    So: any module that patches run_observation_room is exercising run_ab, and run_ab always calls
    run_floor. Patching one without the other means a live network call. Static, cheap, and it
    fails on the exact shape rather than on a symptom that reads as flakiness.
    """
    import pathlib

    tests_dir = pathlib.Path(__file__).parent
    offenders = []
    for path in sorted(tests_dir.glob("test_*.py")):
        if path.name == pathlib.Path(__file__).name:
            continue  # this file NAMES both symbols in its own assertion text
        src = path.read_text(encoding="utf-8")
        if '"run_observation_room"' not in src:
            continue
        n_thread_b = src.count('"run_observation_room"')
        n_floor = src.count('"run_floor"')
        if n_floor < n_thread_b:
            offenders.append(f"{path.name}: {n_thread_b} run_observation_room stubs, {n_floor} run_floor stubs")

    assert not offenders, (
        "these modules stub Thread B without stubbing the floor, so run_ab will make a REAL API "
        "call — it passes on a machine with keys and 401s on CI:\n  " + "\n  ".join(offenders)
    )


def test_run_floor_is_a_no_op_without_an_occasion():
    """The one entry point that can be satisfied WITHOUT a stub, and worth pinning: no occasion means
    no room to have requirements, so it returns before any client is constructed. That is what keeps
    the no-occasion tests honest rather than accidentally-passing."""
    import asyncio

    assert asyncio.run(phases.run_floor(None)) == (None, None)
    assert asyncio.run(phases.run_floor("   ")) == (None, None)
