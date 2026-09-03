"""R4 — every instrument field arrives non-null when the scorer runs the way PRODUCTION runs it.

WHY A SUBPROCESS, AND WHY THAT IS THE LOAD-BEARING HALF.

`coverage` and `intent_adherence` were null on every real run ever scored, from the day both
instruments were written until 2026-08-29. Both are injected from `controller.*`; both call
sites swallow the import behind `except Exception -> None`; and `coach_drive` runs from the
repo root, where `controller` is not importable. They reported null, null renders as NOT
MEASURED, and two of Phase D's ten closing conditions had no instrument at all.

The part that matters is that BOTH INSTRUMENTS ALREADY HAD A GREEN NON-NULL TEST.
`test_coverage.py` and `test_intent_adherence.py` each do `sys.path.insert(0, repo/"backend")`
at module import, so under pytest the import they were built to protect could never fail. Two
tests asserting `is not None` coexisted with `null` on every fired wave for the life of both
fields. A gate that imports the way those tests import would ship the same blindness with more
ceremony.

So this scores in a CHILD PROCESS launched from the repo root with `PYTHONPATH` cleared and
nothing on `sys.path` but the repo root itself — exactly `coach_drive`'s environment. The only
thing that may put `backend/` on the path is `coach_scorecard.py`'s own entry. Delete that
entry and this file goes red; that is the regression test for the gate, and it is asserted
below rather than left as a claim in a docstring.

WHY REAL RUNS RATHER THAN A CONSTRUCTED ONE. A hand-built `_Run` proves the scorer can populate
a field from an input shaped the way the test author believes inputs are shaped. That is the
belief that failed. `real_run_photo.json` is `coach-photo_then_followup-warm-916db738`, fired
on the box on 2026-08-29, pulled from Drive whole. `real_run_text.json` is a warm baseline run.
Neither is trimmed: a trimmed run is not a real run, and the fields most likely to go dark are
the ones a trimmer would judge uninteresting.

WHAT THIS DOES NOT DO. It does not check that a field carries the RIGHT value — only that it
arrives through the production import path. `test_field_writers.py` covers "nothing writes it";
this covers "something writes it and it still does not arrive."
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from dataclasses import fields
from pathlib import Path

import pytest

from harness.coach_scorecard import CoachScorecard

_REPO = Path(__file__).resolve().parents[2]
_FIXTURES = Path(__file__).parent / "fixtures"

#: The run classes a fixture can belong to. A field's expectation names the classes on which it
#: MUST be non-null; on any other class it is free to be null and that is a measurement.
PHOTO = "photo"
TEXT = "text"

#: field -> (classes it must be non-null on, why it is in this table)
#:
#: THIS IS THE NARROW CUT, ON PURPOSE. The wide version of R4 — "every new scorer field
#: asserted non-null on a real run" — produces false failures: `proactive_rate` is legitimately
#: null on a run with no proactive turns, `multi_occasion_complete` on a single-occasion pack.
#: Forcing those non-null pushes the next person toward an exemption, and an exemption granted
#: to silence a wrong failure is how a real absence gets in later.
#:
#: So the table covers the class that actually went dark: instruments INJECTED from `controller.*`
#: or assembled from a sub-module, where null never means "not applicable" — it only ever means
#: the wiring broke. Every new instrument field from this round joins it with its class named.
EXPECTATIONS: dict[str, tuple[tuple[str, ...], str]] = {
    "spoken_false_ownership": (
        (PHOTO, TEXT),
        "condition 5's SPOKEN half (CD board #119). B1's enforcement suppresses the card, so a "
        "turn asserting he already owns garments he does not own logs `claimed_all_owned`, ships "
        "the sentence, and reports zero on the card measure. Read off reference_card_outcomes, "
        "which is on every turn -- so a text run measures it as honestly as a photo run.",
    ),
    "coverage": (
        (PHOTO, TEXT),
        "injected from controller.look_state; null only ever meant the import failed. "
        "On a text run it correctly reports empty, which is not the same as absent.",
    ),
    "intent_adherence": (
        (PHOTO, TEXT),
        "injected from controller.coaching_keywords; same swallow, same history.",
    ),
    "grounding": (
        (PHOTO, TEXT),
        "assembled from harness.grounding; A1 is measured off its current_image class.",
    ),
    "mechanism": (
        (PHOTO, TEXT),
        "G3. Injected from controller.mechanism behind the same except-swallow as invention, "
        "and it additionally resolves rule slugs against the corpus -- two import paths, either "
        "of which can go dark and neither of which raises. TEXT as well as PHOTO because a "
        "causal claim needs no photo: the wave's black-leather-reflects-at-night line is a text "
        "turn. Null has never meant not-applicable here; a run with no causal claim reports a "
        "zero denominator, which is a measurement.",
    ),
    "basket_overspend": (
        (PHOTO, TEXT),
        "C1's SECOND SCOPE. Injected from controller.basket_budget behind the same except-swallow "
        "as `invention`, and null here has never meant not-applicable: the dict is written on "
        "every run, with `stated_total: None` when he named no ceiling. That is a MEASUREMENT -- "
        "no budget was stated -- and it is different in kind from the field being absent, which "
        "only ever means the import broke. The wave report's C1 pass was a hand-read of the final "
        "basket on three runs; this is the instrument that would have said 1 of 3.",
    ),
    "invention": (
        (PHOTO, TEXT),
        "G1. Injected from controller.invention behind an except-swallow, which is the exact "
        "shape coverage and intent_adherence went dark in -- both had green non-null tests "
        "that put backend/ on sys.path at import, so the import they protected could never "
        "fail under pytest. TEXT as well as PHOTO: arm B fires precisely when there is NO "
        "frame, so a text run is where it has the most to say, and arm A needs no photo at "
        "all. A null here has never meant not-applicable; it has only ever meant the wiring "
        "broke.",
    ),
    "directness": ((PHOTO, TEXT), "carried control for condition 11."),
    "hard_cap": ((PHOTO, TEXT), "condition 13's instrument."),
    "image_consumption": (
        (PHOTO,),
        "A1's instrument for condition 1. Pure-harness, so it has no import swallow to go dark "
        "behind -- registered because a NEW instrument that never joins this table is how the "
        "last two stayed invisible, not because this one is fragile in the same way.",
    ),
    "addressing": (
        (PHOTO, TEXT),
        "W0.3 -- register entry 11's instrument, the only one that reads output as an utterance. "
        "Pure-harness like image_consumption, so it has no import swallow to go dark behind, and "
        "registered for the same reason that one is: a new instrument that never joins this "
        "table is how the last two stayed invisible. TEXT as well as PHOTO, because the leak "
        "shapes cluster on multi-part instructions and nothing makes those photo-only.",
    ),
    "rule_31_arms_live": (
        (PHOTO,),
        "per-arm liveness for condition 12. Photo-class only: the text fixture predates the "
        "field, so this table cannot certify the text case and does not pretend to.",
    ),
    "unscoped_comparatives": (
        (PHOTO,),
        "Stage 0.6's comparative half, registered on the commit that adds it. PHOTO-class only "
        "and that is the field's whole shape rather than a gap in the fixture: the rule fires "
        "only where exactly one frame has been READ, so a text run has no denominator for it and "
        "certifying one would be inventing the thing the field refuses to invent. It can go dark "
        "one way -- the `controller.sensory_truth` import swallow -- which is the same way F1 "
        "went dark, and this row is what stops it becoming the next built-but-not-routed "
        "instrument.",
    ),
    "formulae": (
        (PHOTO, TEXT),
        "V3 (item 7) -- generalised praise grouped by FORMULA, with the concreteness beside it. "
        "Pure-harness, registered on the commit that adds it. `closings.distinct_formulae` counts "
        "distinct LINES and reports 89 across 254 closings, which reads as range; grouped by what "
        "the phrase does there are five and one is in 31.8% of runs. TEXT as well as PHOTO -- a "
        "formula needs no photo.",
    ),
    "doubt_moves": (
        (PHOTO, TEXT),
        "V2 (item 5) -- the three-move escalation. Pure-harness, registered on the commit that "
        "adds it. TEXT as well as PHOTO: doubt is expressed in words and needs no frame, and a "
        "run with no doubt turns reports zero across the closed set, which is a measurement and "
        "not an absence.",
    ),
    "no_change_across_frames": (
        (PHOTO,),
        "W6/S1 -- consecutive 'nothing to change' verdicts on DIFFERENT frames. PHOTO only: the "
        "discriminator is that the frame changed, so a text run has no frames and null is "
        "correct. 5 of 5 local `format_only_changes` runs do it, and two of that pack's three "
        "frames are ones Marcus labelled with a real change.",
    ),
    "prescribes_unowned_accessory": (
        (PHOTO, TEXT),
        "S2 re-aimed -- she names a specific object instead of asking what he owns. Four of "
        "Marcus's taste-protocol notes, 33% of accessory proposals in the archive. TEXT as well "
        "as PHOTO: an accessory suggestion needs no frame. Its DENOMINATOR is the point -- the "
        "rate must be readable beside the suggestion count so a drop to zero reads as the "
        "regression it would be.",
    ),
    "evaluative_stack": (
        (PHOTO, TEXT),
        "V3-REOPENED -- two or more evaluative adjectives with no mechanism named. V3 closed last "
        "round on `formulae`, which counts named phrases; the founder's read disagrees and every "
        "instance is a `partial` on a frame she got right. TEXT as well as PHOTO -- praise needs "
        "no frame. Real local base rate, 3.4%, so a zero here means the writer stopped.",
    ),
    "unanswered_buy_verdict": (
        (PHOTO, TEXT),
        "C1 -- an unconditional buy verdict after her own qualifying question came back "
        "unanswered. Sequence-scoped, so it is read off the run rather than a turn. TEXT as well "
        "as PHOTO: the shop path takes a photo or a description. A run where she never asks a "
        "qualifying question reports zero over zero, which is a measurement.",
    ),
    "self_contradicting_garments": (
        (PHOTO, TEXT),
        "O2 -- a turn that names a garment in the outfit and removes it in the same breath. Both "
        "of the wave's funeral runs did this and both were clean on every gate. TEXT as well as "
        "PHOTO: assembling an outfit needs no frame, and a run with none reports zero over its "
        "spoken turns, which is a measurement.",
    ),
    "blind_floor_endorsement": (
        (PHOTO, TEXT),
        "O1 -- she called an outfit right for a floor occasion whose room she never established. "
        "The wave's trust-ending turn and five of Marcus's taste-protocol notes are the same "
        "defect. TEXT as well as PHOTO: an occasion is named in words and needs no frame. A run "
        "with no floor occasion reports zero over zero endorsements, which is a measurement.",
    ),
    "accessory_already_worn": (
        (PHOTO,),
        "S2b -- she offered an accessory the frame already shows him wearing. PHOTO ONLY, and "
        "that is the whole point: the denominator is turns whose artifact carries a garment list, "
        "so a text run has no frame to contradict and null there is correct rather than broken. "
        "Pure-harness, reading the artifact the run already holds.",
    ),
    "infra_fallback_rate": (
        (PHOTO, TEXT),
        "R1 -- the canned-string rate. `infra_fallback_turns` has been in every archived "
        "scorecard and the wave still reported 13% of runs shipping an error string as an "
        "UNMEASURED finding, because a list of turn indices is not a number anyone aggregates "
        "across 55 runs. Pure-harness, so null only ever means the writer stopped running; a run "
        "with no canned turns reports zero over its spoken turns, which is a measurement and not "
        "an absence. TEXT as well as PHOTO -- six of the eight emission sites need no frame.",
    ),
    "accessory_registers": (
        (PHOTO, TEXT),
        "V1 (item 5) -- the three-way register split. Pure-harness like `addressing`, so it has "
        "no import swallow to go dark behind, and registered for the same reason that one is: a "
        "new instrument that never joins this table is how the last two stayed invisible. TEXT "
        "as well as PHOTO, because an accessory suggestion needs no photo -- and a text run "
        "reporting all three registers at zero is a measurement, not an absence.",
    ),
}

#: A5b (2026-08-29) — `scope_exceeded` is a NEW SUB-FIELD of `coverage`, not a new scorecard
#: field, so the non-null table above cannot see it. Registered here instead: the key must be
#: present on a photo run, and present as an INTEGER, because zero is a measurement and an
#: absent key is not. This row is what keeps A5b from becoming the fifteenth built-but-not-routed
#: instance. The plan's routing clause requires `scope_of_supply` to be either prod-called or
#: explicitly instrument-only by the end of wave 2; it is INSTRUMENT-ONLY today, and this is
#: where that is written down rather than left to be inferred from an absence of callers.
INSTRUMENT_ONLY: dict[str, tuple[str, str]] = {
    "coverage": (PHOTO, "scope_exceeded"),
    # F1 (Phase G, W0.2) -- A1's exit criterion is read off this SUB-FIELD, so the non-null table
    # above cannot see it. It can go dark two ways its parent cannot: the `controller.sensory_truth`
    # import swallow, and a `measure()` signature that silently drops the injected argument, which
    # would leave `image_consumption` fully populated and this key absent. The key must be present
    # and an INTEGER, because zero is a measurement and an absent key is not. This row is what keeps
    # F1 from becoming the next built-but-not-routed instrument -- and the class it counts was
    # undercounted 3 against 8 in the last wave precisely because nothing reported it separately.
    "image_consumption": (PHOTO, "false_sensory_claims"),
}

#: F2 (Phase G, W0.3) -- fields that are legitimately None on the FIXTURE runs and must still have
#: a writer. `leak_gate` is None on both fixtures because they were fired before the counters were
#: wired to the turn artifact, and None there is the CORRECT answer -- an absent instrument and a
#: gate that never fired are different findings. `test_field_writers` covers "nothing writes it";
#: this records why a null here is not the failure the table above is looking for.
NULL_ON_FIXTURES_BY_DESIGN = {
    "leak_gate": "pre-dates the wiring; the wave-1 fire is the first run that can carry it",
    # V4. NEITHER FIXTURE ASKS WHETHER SOMETHING IS WORTH BUYING, so None is the correct answer
    # here and putting it in the table above would have been the anti-pattern this round already
    # paid for once: `by_ordinal` passed this file for four fired arms while returning None on
    # every run that had a doubt turn, because neither fixture has one. A non-null test on a
    # fixture that LACKS the behaviour proves nothing. The writer is exercised behaviourally in
    # `test_worth_it.py`, on a run built to contain the turn.
    "worth_it": "neither fixture contains a worth-it question; exercised in test_worth_it.py",
}

#: Content assertions that a non-null check cannot make. A field that forwards its key and drops
#: its content passes a null check and fails this.
CONTENT: dict[str, tuple[str, str]] = {
    # THE DENOMINATOR IS THE POINT OF THIS FIELD. A rate that forwards `turns: 0` with no
    # `spoken_turns` reports a clean zero over a population it never measured, which is the exact
    # shape this round has had to correct three times.
    "infra_fallback_rate": (TEXT, "spoken_turns"),
    # Same reason as the rate above: `turns: 0` with no `turns_at_risk` is a clean zero over a
    # population that was never at risk of the error.
    "accessory_already_worn": (PHOTO, "turns_at_risk"),
    "self_contradicting_garments": (TEXT, "spoken_turns"),
    "evaluative_stack": (TEXT, "spoken_turns"),
    # `prescribes_unowned_accessory` IS DELIBERATELY NOT HERE. Its denominator is accessory
    # PROPOSALS and NEITHER fixture contains one -- measured, not assumed. Zero is the correct
    # answer on both, and forcing it non-null is what this file's header warns leads to a granted
    # exemption. Behavioural coverage is in `test_prescribes_unowned_accessory.py`.
    #
    # Worth noting on its own: the two fixtures carry no accessory suggestion at all, which is a
    # thin basis for V1's own reachability row one table up.
    # `blind_floor_endorsement` IS DELIBERATELY NOT HERE. Its denominator is endorsement turns ON A
    # FLOOR OCCASION, and neither fixture is on one -- so zero is the correct answer rather than a
    # broken writer. Forcing it non-null is what this file's own header warns against: it "pushes
    # the next person toward an exemption, and an exemption granted to silence a wrong failure is
    # how a real absence gets in later." The behavioural coverage lives in
    # `test_blind_floor_endorsement.py`, on inputs that actually contain the turn.
    "addressing": (TEXT, "turns_measured"),
    # The DENOMINATOR, not the count. A field forwarding `count: 0` with no `one_look_turns`
    # passes a null check and reports a clean zero over a population it never measured -- which
    # is condition 1's failure three rounds running, in miniature.
    "unscoped_comparatives": (PHOTO, "one_look_turns"),
    "coverage": (PHOTO, "photo_turns"),
    "intent_adherence": (PHOTO, "measured_turns"),
    "grounding": (PHOTO, "photo_turns"),
    "invention": (TEXT, "arm_b_denominator_spoken_turns"),
    # `mechanism` IS DELIBERATELY NOT HERE, and it was MEASURED rather than assumed: neither
    # fixture contains a single causal claim, so a zero denominator is the correct answer on
    # both. Forcing it non-null is what this file's own header warns leads to a granted
    # exemption. The archive base rate is 41 causal claims across 2,643 spoken turns -- 1.6% --
    # which is also why G3's behavioural exit cannot be a fresh wave. Behavioural coverage is in
    # `test_mechanism.py`, on inputs that actually contain the claim.
    "image_consumption": (PHOTO, "turns_with_a_read"),
}

_SCRIPT = """
import json, sys
sys.path.insert(0, {repo!r})

class AD(dict):
    # The instruments do BOTH: `coverage` gates on isinstance(verdict, dict) while reading
    # turn.eura by attribute. A SimpleNamespace reconstruction silently reports photo_turns: 0
    # on every photo pack, which is the shape this whole file exists to refuse.
    __getattr__ = dict.get

def rebuild(o):
    if isinstance(o, dict):
        return AD({{k: rebuild(v) for k, v in o.items()}})
    if isinstance(o, list):
        return [rebuild(v) for v in o]
    return o

from harness.coach_scorecard import score_coach_run

run = rebuild(json.load(open({fixture!r})))
card = score_coach_run(run, owns=[])
sys.stdout.write("---SCORECARD---" + json.dumps(card.to_dict(), default=str))
"""


def _score_in_a_clean_child(fixture: Path) -> dict:
    """Score `fixture` the way `coach_drive` scores: repo root on the path, nothing else."""
    env = dict(os.environ)
    env.pop("PYTHONPATH", None)
    proc = subprocess.run(
        [sys.executable, "-c", _SCRIPT.format(repo=str(_REPO), fixture=str(fixture))],
        cwd=str(_REPO),
        env=env,
        capture_output=True,
        text=True,
        timeout=600,
    )
    assert proc.returncode == 0, (
        f"scoring {fixture.name} in a clean child failed:\n{proc.stderr[-4000:]}"
    )
    marker = "---SCORECARD---"
    assert marker in proc.stdout, f"no scorecard on stdout:\n{proc.stdout[-2000:]}"
    return json.loads(proc.stdout.split(marker, 1)[1])


@pytest.fixture(scope="module")
def scored() -> dict[str, dict]:
    return {
        PHOTO: _score_in_a_clean_child(_FIXTURES / "real_run_photo.json"),
        TEXT: _score_in_a_clean_child(_FIXTURES / "real_run_text.json"),
    }


class TestTheInstrumentsArriveWhenProductionScores:
    @pytest.mark.parametrize("run_class", [PHOTO, TEXT])
    @pytest.mark.parametrize("field_name", sorted(EXPECTATIONS))
    def test_the_field_is_not_null(self, scored, field_name, run_class):
        classes, why = EXPECTATIONS[field_name]
        if run_class not in classes:
            pytest.skip(f"{field_name} is not required on a {run_class} run")
        card = scored[run_class]
        assert card.get(field_name) is not None, (
            f"`{field_name}` is null on a real {run_class} run scored from the repo root. "
            f"{why} Check the injection's except arm and `coach_scorecard.py`'s sys.path entry."
        )

    @pytest.mark.parametrize("field_name", sorted(CONTENT))
    def test_the_field_arrives_with_content_not_just_a_key(self, scored, field_name):
        run_class, inner = CONTENT[field_name]
        card = scored[run_class]
        value = card.get(field_name)
        assert isinstance(value, dict), (
            f"`{field_name}` is {type(value).__name__}, not a dict"
        )
        assert value.get(inner), (
            f"`{field_name}[{inner!r}]` is {value.get(inner)!r} on a run whose pack pins a "
            f"photo. A field that forwards its key and drops its content passes a null check."
        )

    @pytest.mark.parametrize("field_name", sorted(INSTRUMENT_ONLY))
    def test_an_instrument_only_subfield_still_arrives_as_a_number(
        self, scored, field_name
    ):
        run_class, inner = INSTRUMENT_ONLY[field_name]
        block = scored[run_class].get(field_name)
        assert isinstance(block, dict), (
            f"`{field_name}` is not a dict on a {run_class} run"
        )
        assert inner in block, (
            f"`{field_name}[{inner!r}]` is absent. Zero is a measurement; an absent key is a "
            f"detector nobody can tell ran."
        )
        assert isinstance(block[inner], int), (
            f"`{field_name}[{inner!r}]` is {block[inner]!r}, not an int — the sibling counts "
            f"are all ints and a reader compares them side by side."
        )

    @pytest.mark.parametrize("run_class", [PHOTO, TEXT])
    def test_no_instrument_reported_itself_unmeasured(self, scored, run_class):
        """The swallow appends its reason to `notes`. An empty notes list is the assertion."""
        notes = scored[run_class].get("notes") or []
        unmeasured = [n for n in notes if "unmeasured" in str(n).lower()]
        assert not unmeasured, (
            f"an instrument declined to measure on a real run: {unmeasured}"
        )


class TestTheGateCanFail:
    """A gate that cannot fail is a gate that cannot report.

    `coach_scorecard.py`'s sys.path entry is the single line that made two dark instruments
    report. If someone removes it, THIS FILE MUST GO RED — otherwise R4 is ceremony. Rather
    than asserting that in prose, score a copy of the scorer with the entry removed and require
    the null back.
    """

    def test_removing_the_backend_path_entry_turns_the_gate_red(self, tmp_path):
        src = (_REPO / "harness" / "coach_scorecard.py").read_text(encoding="utf-8")
        needle = "sys.path.insert(0, str(_BACKEND))"
        assert needle in src, (
            "the sys.path entry this gate is built around has moved or been rewritten; "
            "re-point this test at whatever now puts backend/ on the path for the scorer"
        )

        shadow = tmp_path / "harness"
        shadow.mkdir()
        for item in (_REPO / "harness").iterdir():
            if item.name in {"runs", "tests", "__pycache__"}:
                continue
            target = shadow / item.name
            if item.is_dir():
                target.symlink_to(item, target_is_directory=True)
            elif item.name != "coach_scorecard.py":
                target.symlink_to(item)
        (shadow / "coach_scorecard.py").write_text(
            src.replace(needle, "pass  # R4: path entry removed on purpose"),
            encoding="utf-8",
        )

        env = dict(os.environ)
        env.pop("PYTHONPATH", None)
        proc = subprocess.run(
            [
                sys.executable,
                "-c",
                _SCRIPT.format(
                    repo=str(tmp_path), fixture=str(_FIXTURES / "real_run_photo.json")
                ),
            ],
            cwd=str(tmp_path),
            env=env,
            capture_output=True,
            text=True,
            timeout=600,
        )
        assert proc.returncode == 0, (
            f"the shadow scorer did not run:\n{proc.stderr[-3000:]}"
        )
        card = json.loads(proc.stdout.split("---SCORECARD---", 1)[1])
        assert card.get("coverage") is None and card.get("intent_adherence") is None, (
            "removing the backend path entry did NOT darken the injected instruments. "
            "Either something else is putting backend/ on the path — in which case this gate "
            "is measuring that instead — or the injection no longer needs it."
        )


class TestTheTableHasNotGoneStale:
    """A table entry for a field that no longer exists is a comment pretending to be a rule."""

    def test_every_expectation_names_a_declared_field(self):
        declared = {f.name for f in fields(CoachScorecard)}
        stale = sorted(set(EXPECTATIONS) - declared)
        assert not stale, f"expectations for fields that no longer exist: {stale}"

    def test_every_content_assertion_has_an_expectation(self):
        orphan = sorted(set(CONTENT) - set(EXPECTATIONS))
        assert not orphan, f"content assertions with no non-null expectation: {orphan}"

    def test_every_expectation_states_a_reason(self):
        silent = sorted(
            k for k, (_, why) in EXPECTATIONS.items() if not (why or "").strip()
        )
        assert not silent, f"expectations with no stated reason: {silent}"


class TestTheConsoleShowsWhatTheArtifactHolds:
    """R4c — an instrument that reaches `scorecard.json` and not `render()` is half-wired.

    `render()` is a HAND-LISTED projection, so a new field joins it by hand or not at all, and
    the two most recently added instruments did not: `hard_cap` carries condition 13's p90 — the
    density condition Phase D failed — and `rule_31_arms_live` says whether either Rule 3.1 arm
    was awake when its gate read zero. Both were in the artifact. Neither was on the console.
    Nobody reads a run by opening the JSON.

    Behavioural rather than a source scan. The first draft of this checked whether the field
    NAME appeared in `render()`'s source and reported four false failures: the harm gates
    surface through `gate_reason`, which prints the names out of `gate_failures()` at runtime,
    so the name is nowhere in the source and everywhere in the output. A source check would
    have sent someone to add a line that already exists.
    """

    #: field -> (a populated value, a token that must then appear in `render()`)
    PROJECTED: dict[str, tuple[object, str]] = {
        "hard_cap": (
            {
                "coaching": {
                    "cap": 30,
                    "turns_measured": 9,
                    "over_cap_turns": 3,
                    "p90": 35,
                    "verdict": "BREACH",
                }
            },
            "35",
        ),
        "rule_31_arms_live": (
            {"colour": {"live": 4, "dark": 0}, "body": {"live": 0, "dark": 4}},
            "rule 3.1",
        ),
        # CD board #119. The card half of condition 5 is enforced and the spoken half is not, so
        # a reader who sees only the card line concludes the condition is clean. This asserts the
        # spoken count reaches the console on its own.
        "spoken_false_ownership": (
            ["T3: heavyweight tee, carpenter pants, service boots"],
            "spoken ownership",
        ),
        # Stage 0.6. Same argument as the row above it, one round later: the four runs carrying
        # this defect were indexed CLEAN ON EVERY GATE, so a count that lands only in the JSON
        # changes nothing about what a reader concludes.
        # V1. Same argument as the two rows above it: the count that decides the item cannot
        # land only in the JSON, and the DENOMINATOR renders with it because a zero over no
        # accessory suggestions at all is this item's falsifier rather than its pass.
        # V2. `distinct_move_classes` is the exit number and `probe_only` is the loop; both have
        # to reach a reader looking at the console rather than at the JSON.
        # V3. Both numbers render: a formula count alone cannot show the falsifier, which is
        # more ways to say nothing.
        "formulae": (
            {
                "spoken_turns": 6,
                "closing_formulae": {"have_fun": 1},
                "praise_formulae": {"the_whole_fit": 2},
                "generic_praise_turns": 2,
                "generic_praise_with_mechanism": 1,
                "mechanism_share": 0.5,
                "mechanism_turns": 3,
                "in_scope_praise_formulae": {"the_whole_fit": 1},
                "in_scope_praise_turns": 1,
                "out_of_scope": {"reinforcement": 1},
            },
            "formulaic praise",
        ),
        # R1 — the token is the RATE, because the rate is the thing the list could not give a
        # reader. `infra_fallback_turns` was in every archived scorecard and the wave still
        # reported its 13% as unmeasured.
        "no_change_across_frames": (
            {"streaks": 1, "photo_turns": 3,
             "detail": [{"turns": [1, 2], "frames": ["a", "b"], "lines": ["Nothing.", "Nothing."]}]},
            "1 streak",
        ),
        "prescribes_unowned_accessory": (
            {"turns": 1, "accessory_proposals": 3,
             "detail": [{"n": 2, "described_as": ["worn leather"], "line": "a worn leather belt"}]},
            "1/3",
        ),
        "evaluative_stack": (
            {"turns": 2, "spoken_turns": 9,
             "detail": [{"n": 1, "adjectives": ["clean", "sharp"], "line": "Clean, sharp."}]},
            "2/9",
        ),
        "unanswered_buy_verdict": (
            {"turns": 1, "questions_asked": 2,
             "detail": [{"asked_turn": 2, "verdict_turn": 4, "line": "Grey tee, get it."}]},
            "1/2",
        ),
        "self_contradicting_garments": (
            {"turns": 1, "spoken_turns": 6,
             "detail": [{"n": 5, "garments": ["bomber"], "line": "Lose the bomber."}]},
            "1/6",
        ),
        "blind_floor_endorsement": (
            {"turns": 1, "endorsement_turns": 3,
             "detail": [{"n": 5, "line": "that's a strong wedding look"}]},
            "1/3",
        ),
        "accessory_already_worn": (
            {"turns": 1, "turns_at_risk": 4,
             "detail": [{"n": 2, "accessory": "watch", "clause": "Want to add a leather watch?"}]},
            "1/4",
        ),
        "infra_fallback_rate": (
            {"turns": 2, "spoken_turns": 8, "rate": 0.25, "detail": [1, 4]},
            "0.25",
        ),
        "doubt_moves": (
            {
                "doubt_turns": 4,
                "spoken_turns": 7,
                "names_the_axis": 1,
                "offers_an_alternative": 1,
                "releases_the_outfit": 1,
                "unclassified": 1,
                "probe_only": 1,
                "distinct_move_classes": 3,
                "reaffirms_before_probe": 1,
                "reaffirm_detail": [
                    {"n": 2, "line": "It's working. What's bothering you?"}
                ],
            },
            "doubt moves",
        ),
        "accessory_registers": (
            {
                "spoken_turns": 6,
                "required_correction": 1,
                "optional_add": 2,
                "no_change": 3,
                "no_change_contradictions": 1,
                "contradiction_detail": [
                    {"n": 3, "line": "Add a watch and you're there."}
                ],
            },
            "accessory register",
        ),
        "unscoped_comparatives": (
            {
                "spoken_turns": 5,
                "one_look_turns": 3,
                "count": 1,
                "detail": [
                    {
                        "n": 2,
                        "frames_read": 1,
                        "line": "Both are too casual for a wedding.",
                    }
                ],
            },
            "one-look verdict",
        ),
    }

    @pytest.mark.parametrize("field_name", sorted(PROJECTED))
    def test_a_populated_instrument_reaches_the_console(self, field_name):
        value, token = self.PROJECTED[field_name]
        card = CoachScorecard(persona_id="r4c-probe")
        setattr(card, field_name, value)
        out = card.render()
        assert token in out, (
            f"`{field_name}` was populated and {token!r} never reached render(). It is in "
            f"scorecard.json and invisible to every reader, which is how a failing condition "
            f"goes unquoted for a round."
        )

    @pytest.mark.parametrize("field_name", sorted(EXPECTATIONS))
    def test_every_expected_instrument_is_either_projected_or_named_here(
        self, field_name
    ):
        """A field this file requires non-null should be visible somewhere a human looks.

        `coverage`, `intent_adherence`, `grounding` and `directness` already have render blocks
        of their own and are checked by their own test modules; the two added in R4c are checked
        above. This asserts the two lists between them cover the table, so a NEW instrument
        added to EXPECTATIONS cannot skip the console question entirely.
        """
        has_own_block = field_name in {
            "coverage",
            "intent_adherence",
            "grounding",
            "directness",
            "image_consumption",
            # G1 renders its own block AND prints up to three offending clauses verbatim.
            # A count alone would have been useless here: the whole reason four inventions
            # crossed a wave unnoticed is that nobody could see WHICH garment was invented
            # without opening the transcript.
            "invention",
            # G3 renders its own block and prints the offending claim, for invention's reason.
            "mechanism",
            # C1's second scope renders its own block and prints the offending combination
            # with both prices, for the same reason invention prints the clause: "1 combination
            # over $400" is not readable without knowing WHICH two things she put up.
            "basket_overspend",
            # W0.3 — `addressing` renders its own block in `CoachScorecard.render`, including
            # the leaking sentences themselves. A count alone would not be readable: the whole
            # finding is WHAT was said and to whom, and a reader who cannot see the sentence
            # cannot hand-read the flag, which R7 requires of every rate.
            "addressing",
        }
        assert has_own_block or field_name in self.PROJECTED, (
            f"`{field_name}` is required non-null by this file and nothing here says whether a "
            f"reader can see it. Add it to PROJECTED with a token, or to the set of fields that "
            f"already own a render block."
        )
