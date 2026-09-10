"""THE READ runs BESIDE OBSERVATION, not after it — the shipping shape, no flag.

Critical path is max(READ, OBSERVATION+ROOM) + TASTE: 17.7-21.4s against 22.8-32.4s for the old
serial chain. THE READ pays by losing the perception handrail and the perception-keyed mechanics
retrieval; it still sees the photo, which is where its read came from anyway — the four-model
bake-off that chose Terra passed an EMPTY perception, so handrail-on was never the measured shape.

These guard the two things that make it honest rather than merely fast: THE READ really is handed no
perception (or the early start bought nothing while still changing the prompt), and the artifact's
DietAudit says so — a wrong audit is worse than no audit, being the structure built to prevent
exactly this drift.
"""

from __future__ import annotations

import asyncio

import pytest

from services.reasoner import pipeline
from services.reasoner.prompts import build_verdict_prompt
from services.reasoner.schema import PhaseRun, SubjectBlock


async def _no_fit_read(image_bytes, model=None):
    """K12's focused fit call, stubbed to 'no fit data'. Flag-gated off by default, but a double that
    leaves it live reaches the API the day someone runs with EURA_K1_FOCUSED_FIT=1 and keys set."""
    return {}, PhaseRun("fit_read", "stub", "fitread-1", 0, 0, 0)


PERCEPTION_D = {
    "garments": [{"role": "top", "description": "charcoal overshirt", "colors": ["charcoal"]}],
    "palette": ["charcoal"],
    "framing": {"read_confidence": "high", "occluded": [], "full_body_visible": True},
}
VERDICT_D = {
    "direction_read": "relaxed workwear",
    "aesthetic": [],
    "intent": "dinner",
    "whats_carrying_it": "the overshirt",
    "mechanics": {},
    "breaks": [],
    "occasion_floor": {"resolved": "pass", "for_occasion": "dinner", "conditional": None},
}
SITUATION_D = {"occasion_fit": "on", "what_clashes": "", "bridge": ""}


def _subject(occasion: str | None = "dinner") -> SubjectBlock:
    return SubjectBlock(subject_type="worn_outfit", provenance="camera", occasion=occasion, utterance="how is this")


def _patch(monkeypatch, *, on_verdict=None, on_room=None):
    async def fake_verdict(image, subject, perception, knowledge="", model=None):
        if on_verdict:
            on_verdict(perception)
        return VERDICT_D, PhaseRun("verdict", "m", "v", 10, 1, 1)

    async def fake_observation_room(image, subject, model=None, floor=None):
        """Thread B, merged (board #571). The room half is asked for ONLY when an occasion was
        stated — which is how the skip branch survives a merge that removed the separate call it
        used to skip."""
        if not subject.occasion:
            return PERCEPTION_D, None, [], PhaseRun("perception", "m", "obsroom-1", 10, 1, 1)
        if on_room:
            on_room()
        return (
            PERCEPTION_D,
            SITUATION_D,
            [],
            PhaseRun("perception", "m", "obsroom-1", 10, 1, 1, merged_into="observation+room"),
        )

    monkeypatch.setattr(pipeline.phases, "run_verdict", fake_verdict)

    async def fake_floor(occasion, setting_facts=None, model=None):
        """STEP 1 stubbed to 'no floor'. Without this the double reaches the LIVE API: run_ab calls
        run_floor unconditionally, and a test that patches only run_observation_room still makes a
        real network call. It passed locally because a dev machine has keys, and failed on CI
        because CI does not -- which is the correct outcome and the reason CI caught it."""
        return None, None

    monkeypatch.setattr(pipeline.phases, "run_floor", fake_floor)
    monkeypatch.setattr(pipeline.phases, "run_fit_read", _no_fit_read)
    monkeypatch.setattr(pipeline.phases, "run_observation_room", fake_observation_room)


def test_the_read_is_not_handed_perception(monkeypatch):
    """The actual mechanism. THE READ cannot start early if it still needs OBSERVATION's output, so
    this failing means the parallel shape is buying nothing while still changing the prompt."""
    seen = {}
    _patch(monkeypatch, on_verdict=lambda p: seen.update(perception=p))

    ab = asyncio.run(pipeline.run_ab(b"img", _subject()))
    assert seen["perception"] is None
    # ...and OBSERVATION's output still reaches the artifact — it was MOVED, not dropped.
    assert ab.perception.garments[0].description == "charcoal overshirt"
    assert ab.situation.occasion_fit == "on"


def test_no_occasion_still_skips_the_room(monkeypatch):
    """No occasion -> nothing for the outfit to be wrong FOR, so THE ROOM is skipped entirely.

    The branch has now survived two restructures — it moved inside the parallel arm when the serial
    path was deleted (#508), and it became "do not ask for the room half" when OBSERVATION and THE
    ROOM merged into one call (#571). Both times it could have been dropped silently, which would
    add a veto-capable judgement to every unconstrained turn. Hence its own test."""
    calls = {"room": 0}
    _patch(monkeypatch, on_room=lambda: calls.__setitem__("room", calls["room"] + 1))

    ab = asyncio.run(pipeline.run_ab(b"img", _subject(occasion=None)))
    assert calls["room"] == 0
    assert ab.situation.occasion_fit == "on"  # structurally 'on', never a veto
    assert ab.situation_run.latency_ms == 0
    # ...and it is not dressed up as a merged passenger either: nothing ran, so nothing to name.
    assert ab.situation_run.merged_into is None


def test_observation_and_read_actually_overlap(monkeypatch):
    """The latency claim itself. Both must be in flight at once — if OBSERVATION were still awaited
    first, every assertion above would still pass while the pipeline stayed serial."""
    order: list[str] = []
    started = asyncio.Event()

    async def fake_observation_room(image, subject, model=None, floor=None):
        order.append("observation_start")
        started.set()
        await asyncio.sleep(0)
        order.append("observation_end")
        return (
            PERCEPTION_D,
            SITUATION_D,
            [],
            PhaseRun("perception", "m", "obsroom-1", 10, 1, 1, merged_into="observation+room"),
        )

    async def fake_verdict(image, subject, perception, knowledge="", model=None):
        # only completes once Thread B is already running: proves overlap rather than ordering
        await asyncio.wait_for(started.wait(), timeout=1)
        order.append("read_end")
        return VERDICT_D, PhaseRun("verdict", "m", "v", 10, 1, 1)

    async def fake_floor(occasion, setting_facts=None, model=None):
        """Stubbed for the same reason as the shared helper above — and this test needs it stated
        separately because it builds its own doubles rather than using _patch. That divergence is
        exactly how it stayed the one test still reaching the live API after the others were fixed."""
        return None, None

    monkeypatch.setattr(pipeline.phases, "run_floor", fake_floor)
    monkeypatch.setattr(pipeline.phases, "run_fit_read", _no_fit_read)
    monkeypatch.setattr(pipeline.phases, "run_observation_room", fake_observation_room)
    monkeypatch.setattr(pipeline.phases, "run_verdict", fake_verdict)

    asyncio.run(pipeline.run_ab(b"img", _subject()))
    assert order.index("observation_start") < order.index("read_end")


def test_diet_audit_does_not_claim_perception():
    """The artifact must not claim THE READ was fed something it never saw."""
    assert "perception" not in pipeline.VERDICT_INPUTS_V1
    assert pipeline.VERDICT_INPUTS_V1 == ["subject", "image", "mechanics_knowledge"]
    # OBSERVATION still gets the image and still runs — this is one input moving, not a layer dying.
    # Its list WIDENED at merge 1 (#571) because it now shares a call with THE ROOM, so the same
    # request carries the occasion, weather, setting facts and recent turns. The audit records what
    # was actually in the envelope; a narrower list would be the structure lying about itself.
    assert pipeline.PERCEPTION_INPUTS_V1 == [
        "subject",
        "image",
        "occasion",
        "weather",
        "conversation",
        "setting_facts",
    ]


def test_the_merge_did_not_widen_thread_b_to_taste():
    """The wall that makes #342 structural. Thread B gained occasion/weather/conversation at merge 1
    — none of which are taste — and it must never gain the taste-bearing ones. Asserted on the
    post-merge list rather than remembered from before it, because a widening is exactly the moment
    a taste input would slip in unnoticed."""
    from services.reasoner.diet import FORBIDDEN_VERDICT_INPUTS

    assert not (set(pipeline.PERCEPTION_INPUTS_V1) & FORBIDDEN_VERDICT_INPUTS)
    assert not any("taste" in i or "lane" in i for i in pipeline.PERCEPTION_INPUTS_V1)


def test_taste_never_enters_the_read():
    """The diet's whole point (#350). Widening THE READ's room must never be a side effect of a
    latency change — so this is asserted on the post-change list, not just remembered from before."""
    assert not any("taste" in i for i in pipeline.VERDICT_INPUTS_V1)


@pytest.mark.parametrize("perception", [None, PERCEPTION_D])
def test_verdict_prompt_holds_its_contract_without_the_handrail(perception):
    """An absent handrail must read as ABSENT, not as an empty one. _render_perception on {} emits
    '(none named)' with palette/read_confidence None, which tells the model the photo showed nothing
    — worse than telling it less. The emit contract is unchanged either way.

    Still parameterized over a real perception because the offline harnesses (negative_control, the
    kimi probes, read_handrail_bakeoff's control arm) pass one, and that path must keep working.
    """
    _system, user = build_verdict_prompt(_subject(), perception, "")
    assert "whats_carrying_it" in user  # contract intact

    # P4/V3 (EURA_READ_OCCASION_BLIND, default ON) took occasion_floor OUT of THE READ
    # and gave the floor to THE ROOM. This used to assert it unconditionally, which made
    # the test fail on the shipped default. Asserted per flag state instead, so it now
    # guards the thing that actually matters: the blind READ must not be handed the
    # occasion back by accident.
    from services.reasoner.config import EURA_READ_OCCASION_BLIND

    if EURA_READ_OCCASION_BLIND:
        assert "occasion_floor" not in user, (
            "THE READ is occasion-blind by default (P4/V3) — an occasion_floor instruction "
            "here hands back the signal V3 moved to THE ROOM"
        )
    else:
        assert "occasion_floor" in user
    if perception is None:
        assert "the photo is your only source" in user.lower()
        assert "(none named)" not in user
        assert "read_confidence: None" not in user
    else:
        assert "charcoal overshirt" in user
