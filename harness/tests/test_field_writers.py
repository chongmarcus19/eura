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

#: Fields written by the CALLER or by the constructor rather than by a per-turn writer. No
#: assertion is made about their write-site count in either direction — they are simply not this
#: check's business.
_WRITTEN_ELSEWHERE: dict[str, str] = {
    # Set by the caller from the run record, not derived from turns.
    "persona_id": "written by score_coach_run's caller",
    "cold": "written by score_coach_run's caller",
    "onboarded": "written by score_coach_run's caller",
    "turns": "written by score_coach_run's caller",
}

#: A class constant, not a per-run measurement. `fields()` returns it because it carries a type
#: annotation; nothing writes it and nothing should.
_NOT_A_MEASUREMENT: dict[str, str] = {
    "GATE_FIELDS": "class constant — the list of fields that fail a run, not a field itself",
}

#: FIELDS CLAIMED TO HAVE NO WRITER AT ALL. This dict carries an ASSERTION, not a licence: a
#: name in here must have ZERO write sites, and the moment someone wires one the entry is stale
#: and the test says so. An exemption is a claim about the code, and a claim nobody rechecks is
#: how the next absence gets in.
#:
#: `facts_saved` was in here until 2026-08-29 and the entry was WRONG in a way that cost a
#: reader. It said "no writer"; there has been a writer since 2026-08-25
#: (`card.facts_saved.setdefault(...)`, coach_scorecard.py:1822). What was missing was the
#: INPUT: the writer reads `_t.state_diff`, and `CoachTurn` never declared the field, so the
#: MCP's `state_diff` was dropped at the harness boundary and the carryover line read 0 on every
#: run. Routed-but-silent, wearing a writerless field's clothes. The exemption sent the next
#: person to look for a missing writer in the scorer, which is not where the defect was.
#: `test_every_turn_attribute_the_scorer_reads_is_declared` below is what would have caught it.
_OPEN_FINDINGS: dict[str, str] = {
    # `session_contaminated` is the fourth writerless field found by accident (the plan named
    # it). Nothing sets it, so `run_status` can never return STATUS_CONTAMINATED and the
    # contamination caveat is unreachable. Writing the detector is its own piece of work and
    # is out of scope for this round; it is named rather than quietly carried.
    "session_contaminated": "OPEN FINDING — no writer, so STATUS_CONTAMINATED is unreachable",
}

#: Every name this file declines to assert a writer for, for whatever reason.
_EXEMPT: dict[str, str] = {**_WRITTEN_ELSEWHERE, **_NOT_A_MEASUREMENT, **_OPEN_FINDINGS}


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


@pytest.mark.parametrize("field_name", sorted(_OPEN_FINDINGS))
def test_an_open_finding_that_has_been_closed_is_reported_as_closed(field_name):
    """An OPEN FINDING claims there is no writer. Check the claim rather than trusting it.

    The previous version of this file asserted only that an exempted field still EXISTED, so an
    exemption could stay green for months after the thing it described stopped being true. That
    is not a hypothetical: `facts_saved` sat here as "no writer" while a writer had existed for
    four days, and the real defect was one layer upstream.
    """
    n = _write_sites(_source(), field_name)
    assert n == 0, (
        f"`{field_name}` is listed as an OPEN FINDING with no writer, and {n} write site(s) "
        f"now exist. Either the finding is closed — remove the entry — or the writer does not "
        f"do what the entry describes, in which case rewrite the entry to say what is actually "
        f"wrong. An exemption nobody rechecks is how the next absence gets in."
    )


def test_every_turn_attribute_the_scorer_reads_is_declared():
    """A writer that reads an attribute no turn carries is silent, not absent.

    This is the check that would have caught `facts_saved`, and it catches the general class:
    `coach_scorecard` reads per-turn attributes off `CoachTurn`, `coach_loop` populates them
    from `send_message`'s return by a HAND-WRITTEN KEY LIST, and a name that exists on one side
    and not the other produces a field that reports MEASURED AND ZERO forever. The comment at
    that copy site says a field added to send_message and not added here is invisible and that
    a test asserts the set so it cannot happen quietly — but that assertion covers
    REASONED_TURN_FIELDS only, and `state_diff` fell through the gap beside it.

    Static rather than behavioural, for the same reason as the writer check above: a
    behavioural test proves the read works for one input, and what is wrong here is that the
    name is not on the other side at all.
    """
    from harness.coach_loop import CoachTurn

    declared = {f.name for f in fields(CoachTurn)}
    src = _source()
    reads: dict[str, list[int]] = {}
    getattr_form = re.compile(r'getattr\(\s*(?:_?t|_t\w*|turn)\s*,\s*"([a-z_]+)"')
    attr_form = re.compile(r"\b(?:_?t|_t\w*|turn)\.([a-z_]+)\b")
    for lineno, line in enumerate(src.split("\n"), 1):
        for m in getattr_form.finditer(line):
            reads.setdefault(m.group(1), []).append(lineno)
        for m in attr_form.finditer(line):
            reads.setdefault(m.group(1), []).append(lineno)

    undeclared = {k: sorted(set(v)) for k, v in reads.items() if k not in declared}
    assert not undeclared, (
        f"the scorer reads turn attributes that CoachTurn does not declare: {undeclared}. "
        f"Every one of these is None on every turn of every run, so whatever field it feeds "
        f"reports measured-and-zero. Either declare it on CoachTurn and copy it in "
        f"coach_loop's key list, or stop reading it."
    )
