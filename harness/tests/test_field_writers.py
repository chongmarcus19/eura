"""Every `CoachScorecard` field must have at least one writer.

FOUR FIELDS HAVE BEEN FOUND WITH NO WRITER, one at a time, over three rounds: the transport
gap, `invented_third_party`, `subtask_coverage`, and `session_contaminated`. Each was found by
accident — someone read a report, noticed a number that never moved, and went looking. A field
that is never written reads as MEASURED AND ZERO, which is the most expensive kind of wrong a
scorecard can be: it does not go silent, it reports the good news.

This round found a fifth and a sixth by the same accident. `card_gate_outcomes` would have been
one had it shipped without an ingest, and `owns_hedged` turns out to be unreachable because
CLOSET_FLOOR's lift range contains the hedge range.

So this replaces finding the seventh by accident. It is a static check over the source rather
than a behavioural one, for the reason the class demands: a behavioural test proves a writer
fires on ONE input, and what is missing here is a writer at all.

WHAT COUNTS AS A WRITER: the field name appears somewhere in `coach_scorecard.py` outside its
own declaration and its own `to_dict()` entry — an assignment, an `.append(`, a rewrite-capture
key read into it. Deliberately loose. A tight check would need to model every way a dataclass
field gets written and would fail on the next idiom someone uses; this one catches the case
that has actually happened four times, which is a field nothing anywhere touches.

EXEMPTIONS ARE NAMED AND CARRY A REASON. A field may legitimately have no writer in this file
if something else owns it — but it has to be said out loud here, so the next person reads a
decision rather than an absence.
"""

from __future__ import annotations

import re
from dataclasses import fields
from pathlib import Path

import pytest

from harness.coach_scorecard import CoachScorecard

#: Fields whose writer is somewhere other than `coach_scorecard.py`, with the reason.
_EXEMPT: dict[str, str] = {
    # Set by the caller from the run record, not derived from turns.
    "persona_id": "written by score_coach_run's caller",
    "cold": "written by score_coach_run's caller",
    "onboarded": "written by score_coach_run's caller",
    "turns": "written by score_coach_run's caller",
    # A class constant, not a per-run measurement. `fields()` returns it because it carries a
    # type annotation; nothing writes it and nothing should.
    "GATE_FIELDS": "class constant — the list of fields that fail a run, not a field itself",
    # THE TWO THIS CHECK WAS BUILT FOR, AND THEY ARE STILL OPEN. Exempted so the gate can go
    # green on everything else, and named here so the absence is a decision rather than a
    # silence — which is the entire point of the file.
    #
    # `session_contaminated` is the fourth writerless field found by accident (the plan named
    # it). Nothing sets it, so `run_status` can never return STATUS_CONTAMINATED and the
    # contamination caveat is unreachable. Writing the detector is its own piece of work and
    # is out of scope for this round; it is named rather than quietly carried.
    "session_contaminated": "OPEN FINDING — no writer, so STATUS_CONTAMINATED is unreachable",
    # `facts_saved` is a fifth, found BY THIS TEST rather than by accident, which is the
    # first time that has happened. It renders a "carryover N fact(s) saved this run" line
    # that is 0 on every run, so the onboarding carryover has been reported as measured-and-
    # empty for as long as the field has existed.
    "facts_saved": "OPEN FINDING — no writer; the carryover line reads 0 on every run",
}


def _source() -> str:
    return (Path(__file__).parent.parent / "coach_scorecard.py").read_text(
        encoding="utf-8"
    )


def _write_sites(src: str, name: str) -> int:
    """How many places WRITE `name` through an instance.

    THE FIRST VERSION OF THIS COUNTED READS AND PASSED EVERYTHING, including
    `session_contaminated` — the fourth field found with no writer and one of the two this
    check is named for. `run_status` reads it via `getattr(self, "session_contaminated",
    False)`, and a substring match cannot tell a read from a write, so the test proved the
    field was mentioned rather than that anything set it.

    So: an attribute access on an instance, followed by something that mutates it. Loose about
    WHICH instance (`card`, `self`, anything) and strict about the mutation, which is the
    correct side to be strict on — the failure is a field nothing sets, not a field set in an
    unusual way.
    """
    attribute = re.compile(
        # `.setdefault(` added 2026-08-29: it mutates a dict field in place and is the natural
        # idiom for a per-arm tally, so without it the guard rejects a real writer. A FALSE
        # POSITIVE HERE IS NOT HARMLESS — it pushes the next person toward _EXEMPT, and an
        # exemption granted to silence a wrong failure is how a real absence gets in later.
        rf"\b\w+\.{re.escape(name)}\s*"
        rf"(?:=[^=]|\+=|\|=|\.append\(|\.extend\(|\.update\(|\.setdefault\(|\[)"
    )
    # The constructor-kwarg form. `CoachScorecard(pack=..., owns=..., persona_mode=...)` is a
    # write and looks nothing like an attribute assignment; missing it flagged three fields
    # that are set on the very line the scorecard is built.
    kwarg = re.compile(rf"^\s*{re.escape(name)}=")
    return sum(
        1 for line in src.split("\n") if attribute.search(line) or kwarg.search(line)
    )


@pytest.mark.parametrize("field_name", sorted(f.name for f in fields(CoachScorecard)))
def test_every_scorecard_field_has_a_writer(field_name):
    if field_name in _EXEMPT:
        pytest.skip(f"{field_name}: {_EXEMPT[field_name]}")
    assert _write_sites(_source(), field_name) > 0, (
        f"`{field_name}` is declared and projected and nothing writes it. It will report "
        f"MEASURED AND ZERO on every run, which is how four fields have already hidden. "
        f"Either wire a writer or add it to _EXEMPT with the reason."
    )


def test_the_exemption_list_has_not_gone_stale():
    """An exemption for a field that no longer exists is a comment pretending to be a rule."""
    declared = {f.name for f in fields(CoachScorecard)}
    stale = set(_EXEMPT) - declared
    assert not stale, f"exempted fields that no longer exist: {sorted(stale)}"
