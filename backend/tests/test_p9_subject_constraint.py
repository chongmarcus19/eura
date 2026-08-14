"""P9 — THE READ reads the person OBSERVATION picked (audit Finding 2, CD 2026-08-13).

WHAT BROKE. On a two-person frame OBSERVATION picks one body and records it in `subjects`. THE READ
is dispatched in the SAME asyncio.gather, so run_verdict receives perception=None — the pick does
not exist yet — and THE READ re-reads the photo free to land on the other person. THE CALL then
joins a room verdict about one outfit to a break count about another. Measured on the audit frame
before the fix: 9/10 agreement, one clean flip.

WHAT THESE GUARD, in order of how badly it hurts if it breaks:
  1. THE SINGLE-SUBJECT PATH PAYS NOTHING. This is the whole reason the trigger is `count > 1` and
     not "always pass the pick". If a refactor makes every turn re-read, the fix has quietly bought
     a second call on the longest pole in the pipeline for the majority of frames that never needed
     it. Test 1 is the one to keep.
  2. The constraint carries the IDENTIFICATION ONLY. Handing the garment list back would reverse
     #571 merge 1, whose trade is that THE READ gives up its handrail — and read_handrail_bakeoff
     measured both arms finding the same break. A subject fix must not smuggle the handrail in.
  3. A failed re-read still returns a verdict. The unconstrained read is what shipped before P9, so
     falling back to it is the old behaviour rather than a new failure mode.
"""

from __future__ import annotations

import asyncio

import pytest

import services.reasoner.pipeline as pipeline_mod
from services.reasoner.prompts import build_verdict_prompt
from services.reasoner.schema import PhaseRun, RawRef, SubjectBlock


def _subject() -> SubjectBlock:
    return SubjectBlock(
        subject_type="worn_outfit",
        provenance="camera",
        occasion="an outdoor wedding",
        raw_ref=RawRef(),
    )


def _run(latency_ms: int = 0, tokens_in: int = 0, tokens_out: int = 0) -> PhaseRun:
    return PhaseRun(
        phase="verdict",
        model="m",
        prompt_version="verdict-7",
        latency_ms=latency_ms,
        tokens_in=tokens_in,
        tokens_out=tokens_out,
    )


def _reread(perception_d, monkeypatch, *, boom: bool = False):
    """Drive _reread_for_subject with run_verdict stubbed; return (verdict, run, calls)."""
    calls: list[dict] = []

    async def fake_run_verdict(image, subject, perception, knowledge="", model=None, subject_constraint=""):
        calls.append({"perception": perception, "subject_constraint": subject_constraint})
        if boom:
            raise RuntimeError("re-read failed")
        return {"verdict": "constrained"}, _run(latency_ms=700, tokens_in=7, tokens_out=7)

    monkeypatch.setattr(pipeline_mod.phases, "run_verdict", fake_run_verdict)
    original_run = _run(latency_ms=300, tokens_in=3, tokens_out=3)
    verdict, run = asyncio.run(
        pipeline_mod._reread_for_subject(
            b"img", _subject(), perception_d, {"verdict": "original"}, original_run, "knowledge", None
        )
    )
    return verdict, run, calls


# ---------------------------------------------------------------------------
# 1. THE SINGLE-SUBJECT PATH IS UNTOUCHED — no second call, no added latency.
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "subjects",
    [
        {"count": 1, "reading": ""},
        {},  # OBSERVATION omitted the block entirely
        {"count": 2, "reading": ""},  # count says two but nothing names WHICH — nothing to act on
        {"count": "junk", "reading": "the person on the right"},  # unparseable count must not re-read
    ],
    ids=["single", "absent", "count-without-reading", "junk-count"],
)
def test_no_reread_without_a_named_second_subject(monkeypatch, subjects):
    verdict, run, calls = _reread({"subjects": subjects}, monkeypatch)
    assert calls == [], "the single-subject path must not spend a second READ"
    assert verdict == {"verdict": "original"}
    assert run.latency_ms == 300, "an untouched turn must not be re-billed"


# ---------------------------------------------------------------------------
# 1b. MALFORMED MODEL OUTPUT MUST NOT TAKE THE TURN DOWN.
#
# `subjects` is raw model JSON. A list and a bare string both reached _reread_for_subject during
# validation and raised AttributeError straight out of run_ab — trading a slightly-wrong verdict for
# NO verdict, on the voice path, which is strictly worse than the defect P9 fixes. The parse is
# _map_subjects' job precisely so these shapes resolve to "one subject" instead of an exception.
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "perception_d",
    [
        {"subjects": ["two people"]},
        {"subjects": "two people"},
        {"subjects": None},
        {},
        None,
    ],
    ids=["list", "string", "null", "no-subjects-key", "no-perception"],
)
def test_malformed_subjects_degrades_to_one_subject(monkeypatch, perception_d):
    verdict, run, calls = _reread(perception_d, monkeypatch)
    assert calls == [], "an unreadable subjects block means one subject, not a crash"
    assert verdict == {"verdict": "original"}
    assert run.latency_ms == 300


def test_off_schema_reading_is_coerced_rather_than_raising(monkeypatch):
    """An off-schema `reading` degrades, it does not crash.

    _str coerces any non-None to str() — the convention across this whole module — so a dict-shaped
    reading reaches the prompt as its repr. That is a WORSE constraint, not a broken turn, and
    tightening _str to fix it would change how every other field in the module parses for a shape
    the schema does not ask for. Pinned so the distinction is deliberate rather than discovered.
    """
    _verdict, _run, calls = _reread({"subjects": {"count": 2, "reading": {"who": "right"}}}, monkeypatch)
    assert len(calls) == 1
    assert isinstance(calls[0]["subject_constraint"], str)


# ---------------------------------------------------------------------------
# 2. A NAMED SECOND SUBJECT RE-READS, CARRYING THE IDENTIFICATION ONLY.
# ---------------------------------------------------------------------------
def test_reread_passes_the_pick_and_not_the_handrail(monkeypatch):
    verdict, _run, calls = _reread(
        {"subjects": {"count": 2, "reading": "the person on the right, in the brown blazer"}}, monkeypatch
    )
    assert len(calls) == 1
    assert calls[0]["subject_constraint"] == "the person on the right, in the brown blazer"
    # #571 merge 1 stays intact: the re-read is still handrail-free.
    assert calls[0]["perception"] is None
    assert verdict == {"verdict": "constrained"}


def test_reread_bills_both_calls(monkeypatch):
    """P9's cost is the reason the trigger is narrow. Reporting only the second call would hide it."""
    _, run, _ = _reread({"subjects": {"count": 2, "reading": "the person on the right"}}, monkeypatch)
    assert run.latency_ms == 300 + 700
    assert run.tokens_in == 3 + 7
    assert run.tokens_out == 3 + 7


# ---------------------------------------------------------------------------
# 3. A FAILED RE-READ KEEPS THE TURN'S VERDICT (pre-P9 behaviour, not a new risk).
# ---------------------------------------------------------------------------
def test_failed_reread_falls_back_to_the_unconstrained_read(monkeypatch):
    verdict, run, calls = _reread(
        {"subjects": {"count": 2, "reading": "the person on the right"}}, monkeypatch, boom=True
    )
    assert len(calls) == 1
    assert verdict == {"verdict": "original"}
    assert run.latency_ms == 300


# ---------------------------------------------------------------------------
# 4. THE FIX IS REACHED FROM run_ab — not merely correct in isolation.
#
# Everything above drives _reread_for_subject directly, so all of it would still pass if the call
# site in run_ab were deleted. That is the gap this closes: the fix has to be ON the shipping path,
# and run_ab is the only caller that puts it there.
# ---------------------------------------------------------------------------
def _wire_run_ab(monkeypatch, subjects: dict) -> list[str]:
    """Stub every live call in run_ab and record the subject_constraint THE READ was given."""
    seen: list[str] = []

    async def fake_run_verdict(image, subject, perception, knowledge="", model=None, subject_constraint=""):
        seen.append(subject_constraint)
        return {"verdict": {"judgment": "j"}, "mechanics": {}}, _run(latency_ms=1)

    async def fake_run_observation_room(image, subject, model=None, floor=None):
        perception_d = {"garments": [], "palette": [], "framing": {}, "subjects": subjects}
        return perception_d, {"occasion_fit": "on"}, [], _run(latency_ms=1)

    async def fake_run_floor(occasion, setting_facts=None, model=None):
        return None, None

    monkeypatch.setattr(pipeline_mod.phases, "run_verdict", fake_run_verdict)
    monkeypatch.setattr(pipeline_mod.phases, "run_observation_room", fake_run_observation_room)
    monkeypatch.setattr(pipeline_mod.phases, "run_floor", fake_run_floor)
    asyncio.run(pipeline_mod.run_ab(b"img", _subject(), None))
    return seen


def test_run_ab_reaches_the_reread_on_a_two_person_frame(monkeypatch):
    seen = _wire_run_ab(monkeypatch, {"count": 2, "reading": "the person on the right"})
    assert len(seen) == 2, "run_ab must dispatch THE READ, then re-read it for the named subject"
    assert seen[0] == "", "the first READ runs beside OBSERVATION and cannot know the pick yet"
    assert seen[1] == "the person on the right"


def test_run_ab_does_not_reread_a_single_subject_frame(monkeypatch):
    seen = _wire_run_ab(monkeypatch, {"count": 1, "reading": ""})
    assert seen == [""], "a one-person frame must cost exactly one READ"


# ---------------------------------------------------------------------------
# 5. THE PROMPT RENDERS THE CONSTRAINT ONLY WHEN THERE IS ONE.
# ---------------------------------------------------------------------------
def test_constraint_absent_by_default():
    _, user = build_verdict_prompt(_subject(), None, "")
    assert "WHICH PERSON" not in user


def test_constraint_leads_the_user_turn_and_forbids_blending():
    _, user = build_verdict_prompt(_subject(), None, "", "the person on the right, in the brown blazer")
    assert user.startswith("WHICH PERSON: the person on the right, in the brown blazer")
    assert "Judge ONLY that person's clothes" in user
    # The blend is the actual harm — an outfit nobody is wearing — so the ban has to be explicit.
    assert "borrow anything from what anyone else" in user
