"""R4d — the registry of call sites that must not quietly disappear.

Phase D produced FOURTEEN instances of correct code reaching nothing, two of them the
instruments for two of its own closing conditions. The pattern is never a deletion someone
argued about; it is a line that looked unused, in a file being tidied for another reason.

A row here costs one line and buys the failure a name. Every wave that adds a call site adds a
row in the same commit. A row whose `why` is vague is a row nobody will act on when it goes
red, so `why` states what stops arriving, not what the code does.

See `_reachability.py` for what a green row does and does not prove.
"""

from __future__ import annotations

import re
from dataclasses import fields

import pytest

from harness.tests._reachability import assert_reachable

#: (id, where, token, why)
#:
#: `where` is a module, function, or path; `token` is text that must still be in its source.
CALL_SITES: list[tuple[str, str, str, str]] = [
    (
        "harness-look-state-refused",
        "backend/eura_mcp/server.py",
        "refused=_reasoner_refused,",
        "the harness stamp drops the one argument that produces NOT_CLOTHING, so every "
        "garmentless frame reads as INVALID_MODEL_OUTPUT and 'I couldn't read it, one more?' "
        "invites a second photo of the dog. This call site is a hand-rolled copy of the prod "
        "stamp and it has already drifted once, by being called as a method.",
    ),
    (
        "harness-read-outcome",
        "backend/eura_mcp/server.py",
        '"read_outcome"',
        "the per-turn refused/broke/complied split stops being recorded, and a fire where the "
        "stage refuses every time reads as a clean pass while never exercising the arm that "
        "fabricates an outfit. 1b's exit is unreadable without it.",
    ),
    (
        "coverage-injection",
        "harness/coach_scorecard.py",
        "_coverage.measure(",
        "the coverage instrument stops running and `coverage` reads null, which renders as "
        "NOT MEASURED. Two of Phase D's ten closing conditions were in exactly this state.",
    ),
    (
        "coverage-labeller-import",
        "harness/coach_scorecard.py",
        "from controller.look_state import coverage_of as _coverage_of",
        "the harness builds its own second copy of the labeller instead of injecting the "
        "backend's, and the instrument silently stops measuring what production decides.",
    ),
    (
        "intent-adherence-injection",
        "harness/coach_scorecard.py",
        "_intent.measure(",
        "`intent_adherence` reads null, and condition 7 (doubt) has no instrument at all.",
    ),
    (
        "grounding-injection",
        "harness/coach_scorecard.py",
        "_grounding.measure(",
        "`grounding` reads null. A1 is measured off its `current_image` class, so condition 1 "
        "loses its instrument with it.",
    ),
    (
        "backend-on-the-path",
        "harness/coach_scorecard.py",
        "sys.path.insert(0, str(_BACKEND))",
        "every injected labeller fails to import when the scorer runs from the repo root, "
        "which is how coverage and intent_adherence stayed dark from the day they were built.",
    ),
    (
        "scorecard-is-scored",
        "harness/coach_drive.py",
        "score_coach_run(",
        "a fired run produces no scorecard.json at all.",
    ),
    (
        "state-diff-is-copied",
        "harness/coach_loop.py",
        "turn.state_diff =",
        "`facts_saved` goes back to reading 0 on every run. The scorer's writer reads "
        "`_t.state_diff`; delete this copy and the writer has an input again only in theory.",
    ),
    (
        "rule-31-arms-are-tallied",
        "harness/coach_scorecard.py",
        'rw.get("rule_31_arms_live")',
        "condition 12 can no longer say whether either arm was awake, so a zero on the gate "
        "beside it means nothing.",
    ),
    (
        "image-consumption-injection",
        "harness/coach_scorecard.py",
        "_image_consumption.measure(",
        "condition 1 loses its instrument. A1's exit criterion is a count off this, and a "
        "missing measure() call reads as zero violations rather than as no measurement.",
    ),
    (
        "reasoner-error-is-copied",
        "harness/coach_loop.py",
        "turn.reasoner_error =",
        "condition 3's schema-failure rate loses its input again. The scorer counts off "
        "`t.reasoner_error`; without this copy it reads zero failures on every run forever, "
        "which is the shape it has had since the field was returned.",
    ),
    (
        "camera-mode-reaches-the-wire",
        "harness/coach_loop.py",
        'photo_args["camera_mode"] = True',
        "a pack declaring camera_mode gets the OLD frame door and its run reads as "
        "prod-faithful when it is not, which is worse than not having the flag.",
    ),
    (
        "prod-frame-door-exists",
        "backend/eura_mcp/server.py",
        "from controller.camera_transport import receive_invocation_frame",
        "the pinned-photo seam stops reaching the prod frame writer, so camera_active is "
        "False on every photo turn and intent routing is measured against the wrong signal.",
    ),
]


@pytest.mark.parametrize("site", CALL_SITES, ids=[s[0] for s in CALL_SITES])
def test_the_caller_still_calls(site):
    _id, where, token, why = site
    assert_reachable(where, token, why=why)


def test_every_row_states_what_it_costs():
    """A `why` that describes the code rather than the loss is a row nobody acts on."""
    thin = [s[0] for s in CALL_SITES if len((s[3] or "").split()) < 8]
    assert not thin, f"rows whose `why` does not say what stops arriving: {thin}"


def test_row_ids_are_unique():
    ids = [s[0] for s in CALL_SITES]
    dupes = sorted({i for i in ids if ids.count(i) > 1})
    assert not dupes, f"duplicate row ids: {dupes}"


def test_every_coach_turn_field_is_populated_somewhere_in_the_loop():
    """The other half of R4b's turn-attribute check, and the half that was still open.

    `test_field_writers.py` asserts that everything the scorer READS off a turn is DECLARED on
    `CoachTurn`. That does not catch the reverse: a field declared and never assigned, which is
    where `state_diff` would have landed if the declaration had gone in without the copy. Both
    directions produce the same symptom -- a scorecard field reporting measured-and-zero
    forever -- and neither is visible in a transcript.
    """
    import inspect

    from harness import coach_loop
    from harness.coach_loop import CoachTurn

    src = inspect.getsource(coach_loop)
    # `n` is the constructor positional; every other field is assigned through the turn.
    unpopulated = [
        f.name
        for f in fields(CoachTurn)
        if f.name != "n" and not re.search(rf"\bturn\.{f.name}\s*=", src)
    ]
    assert not unpopulated, (
        f"declared on CoachTurn and never assigned in coach_loop: {unpopulated}. Each one is "
        f"its default on every turn of every run, so anything the scorer derives from it "
        f"reports measured-and-zero."
    )
