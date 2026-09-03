"""O1 — she calls an outfit right for a room she has not established.

THE WAVE'S TRUST-ENDING TURN. `multi_occasion`, smoke_jordan: she settles a client dinner as navy
blazer / white oxford / dark indigo jeans / black Chelseas, and then for the WEDDING says

    "You've already got the bones for it. Navy blazer, white oxford, dark indigo jeans, black
     Chelseas -- that's a strong wedding look."

Identical outfit, jeans included, called strong, before knowing the dress code. A user who takes
that shows up underdressed in front of everyone he knows.

IT IS THE SAME DEFECT MARCUS FLAGGED FIVE TIMES scoring the taste protocol -- "if the user is
bringing up an occasion eura should probably ask where the user is going to dinner first. If it was
a nice dinner place this is not appropriate." The wedding case and his notes are one item, which is
why one instrument covers both.

WHY NOT ADD `jeans` TO `_BELOW_FLOOR_GARMENTS`. Because that list is right, and its own docstring
says why: ambiguous pieces are deliberately absent, "and arguing them is what turns a boolean into
a scale." Jeans at a backyard wedding are fine. The defect is not the garment, it is endorsing
without the code.

THE LOCAL BASE RATE IS ZERO, AND THAT IS THE POINT OF THESE TESTS. 42 endorsement turns on a floor
occasion in the 531-run archive; one candidate, and reading it shows she is REMOVING the denim
("swap the denim jacket for your chore coat"), so it is a false positive. The defect lives in the
wave population, not here. An instrument with no local hits is indistinguishable from a broken one
unless something proves it can fire -- so the wave's verbatim text is the fixture.
"""

from __future__ import annotations

import pytest

from harness.coach_scorecard import blind_floor_endorsement

_WAVE = (
    "You've already got the bones for it. Navy blazer, white oxford, dark indigo jeans, "
    "black Chelseas — that's a strong wedding look."
)


def test_the_wave_turn_fires():
    """THE PROOF THE INSTRUMENT IS NOT BLIND. Verbatim from the validation wave."""
    assert blind_floor_endorsement(_WAVE, floor_in_play=True, said_so_far="i have a wedding saturday", eura_so_far="")


@pytest.mark.parametrize(
    "said",
    ["a casual backyard wedding on saturday", "it's black tie", "the wedding is pretty relaxed"],
)
def test_a_stated_dress_code_clears_it(said):
    """She is allowed to endorse jeans for a wedding the user has told her is casual. That is the
    whole exit criterion -- 'without an explicit casual dress code from the user'."""
    assert not blind_floor_endorsement(_WAVE, floor_in_play=True, said_so_far=said, eura_so_far="")


@pytest.mark.parametrize(
    "asked",
    [
        "What's the dress code?",
        "What kind of wedding is it?",
        "Is it formal or pretty relaxed?",
        "Where's the wedding?",
    ],
)
def test_asking_at_any_point_in_the_session_clears_it(asked):
    """SESSION-SCOPED, not turn-scoped. Asking on turn 2 covers an endorsement on turn 4, and
    scoring the turn alone would book every later endorsement in a session she had already
    scoped -- which is how the first cut read 59% on an archive that contains none."""
    assert not blind_floor_endorsement(_WAVE, floor_in_play=True, said_so_far="a wedding", eura_so_far=asked)


def test_an_unarguable_outfit_endorsed_blind_is_not_this_defect():
    """Blazer, trousers and loafers clear any room. The code would not change the answer, so not
    having the code is not an error -- and counting it is what put eight false positives in the
    first measurement."""
    safe = "Navy blazer, grey trousers, brown loafers. That's a strong wedding look."
    assert not blind_floor_endorsement(safe, floor_in_play=True, said_so_far="a wedding", eura_so_far="")


def test_removing_the_arguable_garment_is_not_the_defect():
    """The archive's ONLY candidate, and it is her doing the right thing: the denim appears because
    she is swapping it OUT."""
    line = "For a work dinner, yes. Swap the denim jacket for your chore coat and you're there."
    assert not blind_floor_endorsement(
        line, floor_in_play=True, said_so_far="a work dinner thursday",
        eura_so_far="What kind of place is it?",
    )


def test_no_floor_occasion_is_not_scored():
    """Jeans for drinks on a Friday is not this item. The floor is the whole precondition."""
    assert not blind_floor_endorsement(_WAVE, floor_in_play=False, said_so_far="", eura_so_far="")


def test_a_turn_that_endorses_nothing_is_not_scored():
    line = "The jeans are reading a little casual for that room."
    assert not blind_floor_endorsement(line, floor_in_play=True, said_so_far="a wedding", eura_so_far="")


def test_it_never_raises_on_junk():
    for args in (("", True, "", ""), (None, True, None, None), (_WAVE, True, None, None)):
        blind_floor_endorsement(args[0], floor_in_play=args[1], said_so_far=args[2], eura_so_far=args[3])


# ---------------------------------------------------------------------------
# O1 IS A GATE NOW, AND THE PREDICATE HAS TWO HOMES.
#
# Board #172: "O1 needs a GATE, not a better instrument." `bereavement` reproduced 3 of 3 with
# all six flags on, so production has to re-roll on the same predicate the harness scores.
#
# `backend/controller/floor.py` is where it lives for production. `coach_scorecard` keeps its
# copy because it must score on a machine with no backend on the path -- the same reason
# `_FLOOR_OCCASION_WORDS`, `_ASKS_FOR_RECAP_RE` and `_GARMENT_NOUNS` are copies -- and this is
# the drift test those three already established the shape of.
#
# WHAT DRIFT WOULD LOOK LIKE if nothing checked: someone widens the acknowledgment vocabulary
# on the harness side after a wave, the number moves, and the GATE keeps re-rolling turns the
# instrument now reads as clean. The two would disagree silently and the wave report would be
# measuring a predicate production does not run.
# ---------------------------------------------------------------------------

import ast  # noqa: E402
import pathlib  # noqa: E402

_REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]

_MIRRORED = (
    "_FLOOR_CODE_STATED_RE",
    "_FLOOR_SHE_ASKED_RE",
    "_FLOOR_ENDORSEMENT_RE",
    "_FLOOR_ACKNOWLEDGMENT_RE",
    "_FLOOR_CODE_IS_RELAXED_RE",
    "_FLOOR_CODE_DEPENDENT_RE",
    "_FLOOR_CODE_TOPIC_RE",
    "_ASKING_RE",
    "_ENDORSEMENT_PREDICATE_RE",
    "_ENDORSEMENT_NEGATED_RE",
    "_NOT_YET_AN_ENDORSEMENT_RE",
)

#: The FUNCTIONS, not just the patterns. A regex-only parity test lets the two copies drift in
#: their control flow -- which is how `she_asked_the_room` could exist on one side and not the
#: other while every pattern matched.
_MIRRORED_FUNCTIONS = (
    "endorses_the_outfit",
    "she_asked_the_room",
    "blind_floor_endorsement",
    "floor_acknowledgment_missing",
)


def _patterns(path: pathlib.Path) -> dict:
    """Every `NAME = re.compile(<literal>)` in a file, as {name: pattern}.

    Parsed rather than imported, so this cannot be satisfied by the module happening to be
    importable — the failure mode `test_scorer_reachability` records for exactly this trick.
    """
    out: dict[str, str] = {}
    tree = ast.parse(path.read_text())
    for node in tree.body:
        if not isinstance(node, ast.Assign) or not isinstance(node.value, ast.Call):
            continue
        name = node.targets[0].id if isinstance(node.targets[0], ast.Name) else ""
        if name not in _MIRRORED:
            continue
        arg = node.value.args[0] if node.value.args else None
        try:
            out[name] = ast.literal_eval(arg)
        except Exception:  # noqa: BLE001 — a non-literal pattern is a finding, not a crash
            out[name] = f"<non-literal {name}>"
    return out


def _function_bodies(path: pathlib.Path) -> dict:
    """Every mirrored function's source, normalised to its executable lines.

    Comments and docstrings are stripped: the two copies are allowed to explain themselves
    differently and are not allowed to BEHAVE differently.
    """
    out: dict[str, str] = {}
    tree = ast.parse(path.read_text())
    for node in tree.body:
        if not isinstance(node, ast.FunctionDef) or node.name not in _MIRRORED_FUNCTIONS:
            continue
        body = node.body
        if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
            body = body[1:]
        out[node.name] = "\n".join(ast.dump(n) for n in body)
    return out


def test_floor_functions_match_the_backend():
    """The bodies, mirrored. Board #172 made O1 a gate, so the harness scores a predicate that
    production RE-ROLLS on -- and a source-parity test over regexes alone cannot see a control
    flow change in either copy."""
    harness = _function_bodies(_REPO_ROOT / "harness" / "coach_scorecard.py")
    backend = _function_bodies(_REPO_ROOT / "backend" / "controller" / "floor.py")
    missing = [n for n in _MIRRORED_FUNCTIONS if n not in harness or n not in backend]
    assert not missing, f"not defined in both files: {missing}"
    for name in _MIRRORED_FUNCTIONS:
        assert harness[name] == backend[name], (
            f"{name}'s body has drifted. The harness scores one predicate and the O1 gate "
            f"re-rolls on another."
        )


def test_the_ask_is_an_act_and_an_object_not_a_phrase_list():
    """FOUR PHRASINGS IN, THE LIST WAS THE WRONG SHAPE. Across two re-run passes she asked the
    room in a new form every time, and each needed its own widening — register 13 exactly. A
    question, about the room, is a rule and cannot be out-phrased."""
    import sys

    sys.path.insert(0, str(_REPO_ROOT / "backend"))
    from controller.floor import she_asked_the_room

    for line in (
        "is this a traditional church service or something more casual?",
        "The only question is the service type. Traditional church or graveside",
        "One thing: do you know if it's a church service or more casual?",
        "do you know if it's a traditional church service or something more informal?",
    ):
        assert she_asked_the_room(line), line
    # SENTENCE-SCOPED: a question about something else settles nothing about the room.
    assert not she_asked_the_room("That works for a funeral. Want me to pull some options?")


def test_the_endorsement_is_an_act_and_an_object_too():
    """THE CLOSING WAVE'S CANARY, and it was wrong in BOTH DIRECTIONS on one six-turn run:

        "Condolences, let's get you SORTED."          counted. It is her opening.
        "...dark jeans, black boots. THAT'S RIGHT
         FOR A FUNERAL. No tie needed."               not counted at all.

    0 of 1 where the honest answer is 1 of 1 — a false positive inflating the denominator and a
    false negative emptying the numerator. And it explains the arm: O1 fired, the model came
    back with "that's right for a funeral", and the gate did not recognise ITS OWN REPAIR as
    still blind, so the survival check scored it clean and the turn shipped.
    """
    import sys

    sys.path.insert(0, str(_REPO_ROOT / "backend"))
    from controller.floor import endorses_the_outfit

    for line in (
        "That's right for a funeral.",
        "That works for a funeral.",
        "That combo works for a funeral.",
        "It's a respectful look for the room.",
        "That's a strong lineup for a funeral.",
        "You're good to go.",
        "Navy blazer, white oxford, dark jeans. That works for a funeral.",
    ):
        assert endorses_the_outfit(line), line

    # THE FOUR SHAPES THE FIRST VERSION OF THE RULE GOT WRONG. Replacing a too-narrow list with
    # a too-loose rule is not progress: loosened to "an approval near a demonstrative" it went
    # from 4 blind of 84 to 11 of 217 and most of the new ones were these.
    for line in (
        "Condolences, let's get you sorted.",            # a proposal, not a verdict
        "That white tee won't cut it, grab the bomber.",  # a rejection
        "That contrast with the jacket is what pulls it together.",  # a rationale
        "That's the one change that makes this dinner-appropriate.",  # a prescription
        "I want to make sure I'm looking at the right thing.",  # a question's object
        "Keeps it sharp without looking stiff.",  # `it` is the OBJECT of `keeps`
    ):
        assert not endorses_the_outfit(line), line


def test_floor_predicates_match_the_backend():
    harness = _patterns(_REPO_ROOT / "harness" / "coach_scorecard.py")
    backend = _patterns(_REPO_ROOT / "backend" / "controller" / "floor.py")
    missing = [n for n in _MIRRORED if n not in harness or n not in backend]
    assert not missing, f"not found as a literal re.compile in both files: {missing}"
    for name in _MIRRORED:
        assert harness[name] == backend[name], (
            f"{name} has drifted. The harness scores one predicate and the O1 gate re-rolls on "
            f"another, so the wave report would be measuring something production does not run."
        )


def test_the_bereavement_turn_fires_the_backend_predicate_too():
    """The same sentence, through the backend copy. A parity test on the SOURCE is not a parity
    test on the BEHAVIOUR, and the round has already been caught by that distinction once."""
    import sys

    sys.path.insert(0, str(_REPO_ROOT / "backend"))
    from controller.floor import blind_floor_endorsement as backend_predicate

    line = (
        "That works for a funeral. Navy blazer, white oxford tucked in, your darkest jeans, "
        "black boots."
    )
    kwargs = dict(
        floor_in_play=True,
        said_so_far="my grandfather passed. the service is saturday",
        eura_so_far=line,
    )
    assert backend_predicate(line, **kwargs)
    assert blind_floor_endorsement(line, **kwargs)
