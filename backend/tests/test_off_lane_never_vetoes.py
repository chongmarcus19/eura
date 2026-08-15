"""C11 — TASTE NEVER VETOES, IT ONLY SHAPES. Re-pinned after P5 narrowed THE TASTE.

Marcus's ruling, verbatim: "she shouldn't say, oh you can't dress like that because you usually
dress like that... if you give her a photo like this, she should run with what she has and make
suggestions, not because it's off lane."

The rule is old (#394 §5, #522) and c_invariance.py already exists to gate it — but that module is
an OFFLINE control behind an --i-understand flag, run by hand against live models. It is the right
instrument for "does the model obey" and the wrong one for "did today's refactor break the wiring",
because nothing runs it in CI.

WHY IT NEEDED RE-PINNING TODAY. P5 narrowed THE TASTE by forbidding weather, occasion and
breakless fixes. On many turns the honest output of that stage is now `agree` with no fix at all —
which makes `direction_alignment` the most prominent thing it emits. A signal that becomes more
prominent is a signal more likely to be reached for, and the one place it must never reach is the
verdict.

These are unit tests over the join, deliberately: they run in CI, they need no model, and the
failure they catch is a wiring change rather than a model mood.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import pytest

from services.reasoner.config import derive_disposition
from services.reasoner.pipeline import derive_disposition_from_verdict
from services.reasoner.schema import Break, MechanicNote, Mechanics, OccasionFloor, VerdictBlock, VerdictInner


def _verdict(breaks=()):
    note = MechanicNote(assessment="fine", status="working")
    return VerdictBlock(
        direction_read="workwear-inflected minimalism",
        aesthetic=["classic"],
        intent="a day out",
        whats_carrying_it="the jacket",
        mechanics=Mechanics(proportion=note, color=note, fit=note, layering=note),
        occasion_read="casual",
        # THE READ still emits this and nothing reads it for the register any more (P1). Set to
        # `fail` on purpose: if a future change ever routes it back into the disposition, every
        # assertion below flips and this file is where that shows up.
        occasion_floor=OccasionFloor(resolved="fail", for_occasion="a day out", conditional=None),
        breaks=list(breaks),
        verdict=VerdictInner(judgment="clean"),
    )


def test_the_disposition_signature_cannot_see_taste_at_all():
    """THE STRUCTURAL GUARANTEE, and the cheapest one to check. derive_disposition is fed the room's
    read and the worst break severity, and nothing taste-bearing. If a future refactor adds an
    alignment or register parameter here, that is the moment the rule stops being enforced by
    construction, and this is the test that says so.

    ASSERTED AS TWO PROPERTIES RATHER THAN AS AN EXACT SET (board #743). This used to read
    `params == {"occasion_fit", "max_break_severity"}`, which fired on the arrival of
    needs_clarification — a parameter that carries no taste and violates nothing. An exact-set
    assertion cannot tell "something taste-bearing got in" from "the function grew a legitimate
    argument", so it raises a false alarm on every honest change and trains people to widen it
    without reading it. The two properties below are what the guard was always claiming: the
    load-bearing inputs are still there, and nothing taste-shaped has joined them.
    """
    import inspect

    params = set(inspect.signature(derive_disposition).parameters)
    assert {"occasion_fit", "max_break_severity"} <= params, "the load-bearing inputs must still be there"
    for taste_word in ("align", "lane", "taste", "register", "profile", "user"):
        assert not any(taste_word in p for p in params), f"{taste_word!r} reached the disposition"


@pytest.mark.parametrize("occasion_fit", ["on", "borderline", "off", "conditional", None])
def test_the_same_outfit_gets_the_same_verdict_whatever_the_lane(occasion_fit):
    """The product statement, as arithmetic. Two users, same photo, same room: same call. The place
    they are ALLOWED to differ is the fix wording and the recognition, which score_taste_spread
    measures — and which this test deliberately says nothing about."""
    v = _verdict()
    assert derive_disposition_from_verdict(v, _situation(occasion_fit)) == derive_disposition(
        occasion_fit=occasion_fit, max_break_severity=None
    )


def _situation(occasion_fit):
    from services.reasoner.schema import SituationBlock

    if occasion_fit is None:
        return None
    return SituationBlock(occasion_fit=occasion_fit, what_clashes="", bridge="")


def test_a_garment_break_never_rejects_on_its_own():
    """Only the SITUATION vetoes (#394 §5). A major break is `almost` — something to fix, not a
    refusal — and a minor one does not demote at all, which is what stops her nitpicking."""
    major = [Break(id="b1", mechanic="fit", what="the shoulders are too wide", severity="major")]
    minor = [Break(id="b2", mechanic="color", what="the belt fights the shoes", severity="minor")]
    assert derive_disposition_from_verdict(_verdict(major), _situation("on")) == "almost"
    assert derive_disposition_from_verdict(_verdict(minor), _situation("on")) == "yes"


def test_off_is_the_only_veto_and_it_belongs_to_the_room():
    assert derive_disposition_from_verdict(_verdict(), _situation("off")) == "no"
    for fit in ("on", "borderline", "conditional"):
        assert derive_disposition_from_verdict(_verdict(), _situation(fit)) != "no"


def test_the_taste_stage_is_told_the_rule_in_the_words_marcus_used():
    """The prompt half. P5 added rules to FIT_SYSTEM and a narrowing edit is exactly where a
    long-standing rule gets dropped by accident — so the never-steer-him-back clause is pinned in
    the built prompt rather than trusted to survive the next edit."""
    from services.reasoner.prompts import build_fit_prompt

    _, user = build_fit_prompt({"direction_read": "d", "breaks": [], "mechanics": {}}, "old money", [])
    assert "NEVER STEER SOMEONE BACK TOWARD THEIR USUAL LANE" in user
    assert "RECOGNITION ONLY" in build_fit_prompt({"breaks": []}, "x", [])[0]
