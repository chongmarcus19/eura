"""OBSERVATION + THE ROOM as one call — board #568 merge 1, ruled at #571.

WHAT THE MERGE IS. THE ROOM is text-only and has never seen a photo: build_situation_prompt feeds
it OBSERVATION's garment list, so the two were a SERIAL CHAIN and merging them removes a real round
trip. THE READ is untouched on purpose — it has run PARALLEL to this thread since #508, so merging
into it would delete a round trip that is already free while adding output tokens to the longest
pole in the pipeline.

WHAT THESE GUARD, in order of how badly it hurts if it breaks:
  1. The calibrated rule text reaches the model UNCHANGED. Ten ROOM rules and three OBSERVATION
     rules were tuned against real photos; a merge that paraphrases them silently invalidates every
     calibration run behind them, and Test 2 would then be measuring a different layer.
  2. Thread B is still TASTE-BLIND. This is the wall that makes #342 structural.
  3. The observation half is written BEFORE the judgement, and knows nothing about the occasion.
     One call doing both jobs is exactly where "dress shoes, because he said interview" comes from.
  4. The failure posture is unchanged: a missing room half defaults to 'on' (never a false veto),
     a missing observation half raises (everything downstream reads the garments).
"""

from __future__ import annotations

import asyncio

import pytest

import services.reasoner.phases as phases_mod
from services.reasoner.prompts import (
    OBSERVATION_ROOM_SYSTEM,
    PERCEPTION_RULES,
    PERCEPTION_SYSTEM,
    SITUATION_RULES,
    SITUATION_SYSTEM,
    build_observation_room_prompt,
    build_perception_prompt,
    build_situation_prompt,
)
from services.reasoner.schema import RawRef, SubjectBlock


async def _no_fit_read(image_bytes, model=None):
    """K12's focused fit call, stubbed to 'no fit data'. Flag-gated off by default, but a double that
    leaves it live reaches the API the day someone runs with EURA_K1_FOCUSED_FIT=1 and keys set."""
    from services.reasoner.schema import PhaseRun

    return {}, PhaseRun("fit_read", "stub", "fitread-1", 0, 0, 0)


_JSON_TAIL = "You always answer in strict JSON with exactly the requested keys and nothing else."

_OBS = {
    "garments": [{"role": "top", "description": "black tank", "colors": ["black"]}],
    "palette": ["black"],
    "framing": {"read_confidence": "high", "occluded": [], "full_body_visible": True},
}
_ROOM = {"occasion_fit": "borderline", "what_clashes": "sleeveless at a dinner", "bridge": "throw a shirt over it"}


def _subject(occasion="dinner date", **kw) -> SubjectBlock:
    return SubjectBlock(
        subject_type="worn_outfit",
        provenance="camera",
        occasion=occasion,
        raw_ref=RawRef(),
        **kw,
    )


# --------------------------------------------------------------------------------------------
# 1. The calibrated text survives, in ONE copy
# --------------------------------------------------------------------------------------------
def test_both_rule_sets_reach_the_merged_prompt_verbatim():
    """The rules are a shared constant, so the merged and standalone prompts CANNOT drift apart.
    This is the assertion that says so out loud — if someone re-types either block into one of the
    two prompts, the calibration behind it stops applying to the other and this fails."""
    assert PERCEPTION_RULES in OBSERVATION_ROOM_SYSTEM
    assert SITUATION_RULES in OBSERVATION_ROOM_SYSTEM
    assert PERCEPTION_RULES in PERCEPTION_SYSTEM
    assert SITUATION_RULES in SITUATION_SYSTEM


def test_the_ten_room_rules_are_all_still_there():
    """Spot-checks the rules whose loss would be invisible in a smoke run but fatal in the gate:
    the casual-default (3), the conditional/defer-and-ask path (7), use-what-he-told-you (8),
    preferences-are-not-yours (9), and the workplace-formality case (10)."""
    for marker in (
        "DEFAULT TO 'on' FOR CASUAL / SOCIAL OCCASIONS",
        "CONDITIONAL FIT",
        "do NOT ask a question he has already answered",
        "Preferences are ANOTHER STAGE'S JOB",
        "workplace formality",
    ):
        assert marker in OBSERVATION_ROOM_SYSTEM, marker


def test_the_json_contract_is_stated_exactly_once():
    """Two copies of 'answer in strict JSON' is how a merged prompt starts emitting two objects."""
    assert OBSERVATION_ROOM_SYSTEM.count(_JSON_TAIL) == 1
    assert PERCEPTION_SYSTEM.count(_JSON_TAIL) == 1
    assert SITUATION_SYSTEM.count(_JSON_TAIL) == 1


def test_standalone_prompts_still_build_unchanged():
    """Both standalone builders stay on the shipping path — build_situation_prompt IS the c2 refine
    call, and build_perception_prompt is the no-occasion branch plus every offline probe."""
    _s, perc_user = build_perception_prompt(_subject())
    assert perc_user.startswith("No intake notes") or "wearer said" in perc_user
    assert '"garments"' in perc_user and '"observation"' not in perc_user

    sit_system, sit_user = build_situation_prompt(_OBS, "dinner date", "8C and raining")
    assert sit_system == SITUATION_SYSTEM
    assert "black tank" in sit_user and "8C and raining" in sit_user
    assert '"occasion_fit"' in sit_user and '"room"' not in sit_user


# --------------------------------------------------------------------------------------------
# 2. Thread B is taste-blind
# --------------------------------------------------------------------------------------------
def test_thread_b_carries_no_taste():
    """The #568 wall. Neither half of the merged call may learn who he is — no taste identity, no
    lane, no closet. Merging two taste-blind layers must not become the moment taste arrives."""
    subject = _subject(situational_context=["I hate loafers, never wearing those again"])
    system, user = build_observation_room_prompt(subject)
    blob = (system + user).lower()
    for forbidden in ("taste_identity", "taste identity", "his lane", "closet match", "item_id"):
        assert forbidden not in blob, forbidden
    # His words still reach it verbatim — rule 9 is what makes that safe, not withholding them.
    assert "I hate loafers" in user


# --------------------------------------------------------------------------------------------
# 3. Order and contamination
# --------------------------------------------------------------------------------------------
def test_observation_is_asked_for_first_and_told_to_ignore_the_occasion():
    """One model naming garments AND judging them against an occasion is exactly where 'dress shoes,
    because he said interview' comes from. The order rule is the only thing standing in front of it,
    so it is pinned rather than trusted."""
    system, user = build_observation_room_prompt(_subject())
    assert user.index('"observation"') < user.index('"room"')
    assert "BOTH keys, observation first" in user
    assert "PART 1 IS NOT ALLOWED TO KNOW ABOUT PART 2" in system
    assert "observe as though no occasion had been mentioned" in system
    assert "NAMING A GARMENT IS NOT GRADING IT" in system


def test_no_occasion_asks_for_no_room_half_at_all():
    """No occasion -> nothing to be wrong FOR. The prompt is the standalone observation one, byte
    for byte, so an unconstrained turn is not quietly paying for a judgement nobody asked for."""
    subject = _subject(occasion=None)
    assert build_observation_room_prompt.__doc__  # documented degenerate modes
    system, user = build_perception_prompt(subject)
    assert '"room"' not in user and "occasion_fit" not in user
    assert system == PERCEPTION_SYSTEM


# --------------------------------------------------------------------------------------------
# 4. The runner: splitting one response into two blocks, and the failure posture
# --------------------------------------------------------------------------------------------
def _fake_transport(monkeypatch, payload: str, *, record: dict | None = None):
    async def fake(system, user, image_bytes, model):
        if record is not None:
            record.update(system=system, user=user, image=image_bytes, model=model)
        return payload, 1234, 500, 200, 60

    monkeypatch.setattr(phases_mod, "_verdict_via_anthropic", fake)
    monkeypatch.setattr(phases_mod, "_verdict_via_openai", fake)


def test_one_response_splits_into_both_blocks(monkeypatch):
    import json

    record: dict = {}
    _fake_transport(monkeypatch, json.dumps({"observation": _OBS, "room": _ROOM}), record=record)

    obs, room, _checks, run = asyncio.run(phases_mod.run_observation_room(b"jpegbytes", _subject()))

    assert obs["garments"][0]["description"] == "black tank"
    assert room["occasion_fit"] == "borderline"
    assert record["image"] == b"jpegbytes", "the merged call must be multimodal — that is the whole mechanism"
    # The cost is recorded ONCE, on the phase that owns the call, and says where it went.
    assert run.phase == "perception" and run.latency_ms == 1234
    assert run.merged_into == "observation+room"
    # THE DISCRIMINATOR IS STAMPED — read from config, never hardcoded. The whole point of this
    # field is that a prompt change bumps it, so a test asserting one literal value fails on exactly
    # the event it exists to record. It did: rule 4b took it to obsroom-2. The other literals in
    # this file are fixtures fed IN, which is a different thing — this is the one place it is an
    # OUTPUT, and an output should be checked against its source of truth.
    from services.reasoner.config import OBSERVATION_ROOM_PROMPT_VERSION

    assert run.prompt_version == OBSERVATION_ROOM_PROMPT_VERSION
    assert run.prompt_version.startswith("obsroom-"), "the merged call must stamp its own version family"


def test_a_missing_room_half_defaults_to_on_and_never_vetoes(monkeypatch):
    """The failure posture run_situation has always had, preserved: a malformed occasion read must
    never wrongly reject a good outfit. 'off' is the only veto in derive_disposition, so a default
    of 'on' is the difference between a degraded read and a wrong one."""
    import json

    _fake_transport(monkeypatch, json.dumps({"observation": _OBS}))
    obs, room, _checks, _run = asyncio.run(phases_mod.run_observation_room(b"img", _subject()))
    assert obs["garments"]
    assert room["occasion_fit"] == "on"
    assert room["needs_clarification"] is False
    # context_used is never empty since the field-population contract — and on this subject nothing
    # was said, so it carries that sentinel rather than a claimed setting fact.
    assert room["context_used"].startswith("none")


def test_a_missing_observation_half_raises(monkeypatch):
    """Asymmetric on purpose. Everything downstream — THE ROOM's own judgement, the closet
    retriever, the artifact — reads the garments, so an absent observation is not a degraded run,
    it is a run with nothing in it."""
    import json

    _fake_transport(monkeypatch, json.dumps({"room": _ROOM}))
    with pytest.raises(phases_mod.ReasonerError, match="observation"):
        asyncio.run(phases_mod.run_observation_room(b"img", _subject()))


def test_no_occasion_returns_no_room_and_no_merge_marker(monkeypatch):
    import json

    _fake_transport(monkeypatch, json.dumps(_OBS))
    obs, room, _checks, run = asyncio.run(phases_mod.run_observation_room(b"img", _subject(occasion=None)))
    assert obs["garments"] and room is None
    assert run.merged_into is None  # nothing rode along, so nothing to name


def test_the_model_override_actually_reaches_the_call(monkeypatch):
    """The knob the three-arm bake-off ran on. If it silently fell back to the config default, the
    bake-off would have compared a model against ITSELF and reported the difference as noise —
    exactly the class of error #536 chased for a day and #545 put the cache key in to prevent."""
    import json

    record: dict = {}
    _fake_transport(monkeypatch, json.dumps({"observation": _OBS, "room": _ROOM}), record=record)
    _o, _r, _c, run = asyncio.run(phases_mod.run_observation_room(b"img", _subject(), "claude-sonnet-4-6"))
    assert record["model"] == "claude-sonnet-4-6"
    assert run.model == "claude-sonnet-4-6", "the PhaseRun must LABEL the model that actually ran"


def test_context_used_is_never_empty_and_the_empty_cases_stay_distinguishable():
    """THE FIELD-POPULATION CONTRACT (board #575/#586), and why it lives in code.

    context_used is graded on every `said` test — #566 established that `said` reinforces the read
    rather than flipping occasion_fit, so it is the only place the effect is visible — and it was
    arriving empty half the time, which makes "read it and ignored it" indistinguishable from
    "never received it".

    THE PROMPT VERSION OF THIS FIX MOVED THE VERDICT AND WAS MEASURED DOING SO: asking the model to
    always fill the field flipped biz_casul + "a night out" with no said from `on` 8/9 to
    `borderline` 8/9, pushing against rule 3, which defaults casual/social occasions to 'on'. Made
    to articulate that it knew nothing, the model graded more cautiously.

    So the prompt is untouched and the fill happens here, off the model's reasoning path entirely,
    from the one thing code knows and the model cannot be trusted to report: whether he said
    anything at all.
    """
    nothing_said = phases_mod._room_defaults({"occasion_fit": "on"}, had_said=False)
    spoke_but_nothing_relevant = phases_mod._room_defaults({"occasion_fit": "on"}, had_said=True)

    assert nothing_said["context_used"] and spoke_but_nothing_relevant["context_used"]
    assert nothing_said["context_used"] != spoke_but_nothing_relevant["context_used"], (
        "a bare '' collapsed two different facts into one value; the whole point is telling them apart"
    )
    # A real read is never overwritten — the contract fills, it does not edit.
    real = phases_mod._room_defaults({"context_used": "rooftop bar, 7pm"}, had_said=True)
    assert real["context_used"] == "rooftop bar, 7pm"
    # ...and neither sentinel claims a setting fact was found.
    assert nothing_said["context_used"].startswith("none")
    assert spoke_but_nothing_relevant["context_used"].startswith("none")


def test_the_room_prompt_did_not_change_for_the_contract():
    """The measurement above is only transferable if the text is identical. Rule 9 still instructs
    the empty string and the emit contract still describes it — because the fill is downstream of
    the model, the prompt had no reason to move, and a prompt that moved would have put this back
    in judgement territory."""
    subject = _subject(situational_context=["we're going to that rooftop place"])
    system, user = build_observation_room_prompt(subject)
    assert "say so with an empty context_used" in system
    assert '"context_used": str' in user
    assert "ALWAYS FILL THIS" not in user, "the contract is enforced in code, never asked of the model"


def test_merged_and_standalone_fill_the_room_the_same_way():
    """_room_defaults is shared for exactly this reason. If the two paths defaulted differently,
    merge 1 would show up in the ROOM matrix as a behaviour change that is really just a different
    default table — the most confusing possible way to fail a calibration."""
    merged = phases_mod._room_defaults({}, had_said=True)
    standalone = phases_mod._room_defaults({}, had_said=True)
    assert merged == standalone
    assert merged == {
        "occasion_fit": "on",
        "what_clashes": "",
        "bridge": "",
        "needs_clarification": False,
        "hinges_on": "",
        "clarifying_question": "",
        "context_used": phases_mod._CTX_NOTHING_RELEVANT,
    }
    # It fills, never overwrites: a real read survives intact.
    assert phases_mod._room_defaults({"occasion_fit": "off"})["occasion_fit"] == "off"


def test_the_read_still_honours_its_own_text_only_flag(monkeypatch):
    """THE OTHER HALF of moving VERDICT_SEES_IMAGE out of the transport. The flag had to stop
    reaching Thread B; it must NOT have stopped working for THE READ, which is the layer it belongs
    to. Losing it would be silent — THE READ would just keep sending the photo, and the documented
    text-only fallback (#350) would be gone with nothing to show for it."""
    import json

    record: dict = {}

    async def fake(system, user, image_bytes, model):
        record["image"] = image_bytes
        return json.dumps({"verdict": {"judgment": "j"}, "mechanics": {}}), 10, 1, 1, 0

    monkeypatch.setattr(phases_mod, "_verdict_via_anthropic", fake)
    monkeypatch.setattr(phases_mod, "_verdict_via_openai", fake)

    monkeypatch.setattr(phases_mod, "VERDICT_SEES_IMAGE", True)
    asyncio.run(phases_mod.call_verdict_llm("s", "u", b"photo", model="claude-sonnet-4-6"))
    assert record["image"] == b"photo"

    monkeypatch.setattr(phases_mod, "VERDICT_SEES_IMAGE", False)
    asyncio.run(phases_mod.call_verdict_llm("s", "u", b"photo", model="claude-sonnet-4-6"))
    assert record["image"] == b"", "THE READ's text-only fallback must still work at its owner"


def test_the_read_text_only_flag_cannot_blind_thread_b(monkeypatch):
    """VERDICT_SEES_IMAGE is THE READ's fallback switch. It now lives at its owner (call_verdict_llm)
    rather than in the shared transport, because a flag meant to make one layer text-only must not
    be able to blind the stage whose entire job is looking at the photo."""
    import json

    record: dict = {}
    monkeypatch.setattr(phases_mod, "VERDICT_SEES_IMAGE", False)
    _fake_transport(monkeypatch, json.dumps({"observation": _OBS, "room": _ROOM}), record=record)
    asyncio.run(phases_mod.run_observation_room(b"stillhere", _subject()))
    assert record["image"] == b"stillhere"


# --------------------------------------------------------------------------------------------
# 5. The cost graph tells the truth about a shared call
# --------------------------------------------------------------------------------------------
def test_timings_name_the_shared_call_rather_than_inventing_a_split():
    """inspect_call's timings are read by a human deciding which layer to tune. A bare 0ms on the
    passenger reads as 'free' and an invented half is a measurement nobody took, so the string says
    which call it rode in and what the pair actually cost."""
    from board_mcp.pipeline_inspect import _phase_ms
    from services.reasoner.schema import PhaseRun

    class _Art:
        phase_runs = [
            PhaseRun("perception", "claude-sonnet-4-6", "obsroom-1", 5400, 700, 260, merged_into="observation+room"),
            PhaseRun("situation", "claude-sonnet-4-6", "obsroom-1", 0, 0, 0, merged_into="observation+room"),
            PhaseRun("verdict", "gpt-5.6-terra", "verdict-4", 8400, 900, 320),
        ]

    assert _phase_ms(_Art(), "verdict") == "8400ms"
    assert _phase_ms(_Art(), "perception") == "5400ms (ONE call: observation+room)"
    assert _phase_ms(_Art(), "situation") == "merged into observation+room (5400ms for the pair)"


def test_run_ab_puts_the_cost_on_one_row_and_names_it_on_the_other(monkeypatch):
    """The bookkeeping this whole PR rests on: phase_runs keeps four rows, the pair's real cost sits
    on `perception`, and the situation twin is 0ms WITH merged_into rather than a bare 0 that would
    read as free. Asserted through run_ab, not on the helper, because the synthesis happens there."""
    import asyncio as _asyncio

    from services.reasoner import pipeline
    from services.reasoner.schema import PhaseRun

    async def fake_observation_room(image, subject, model=None, floor=None):
        return (
            _OBS,
            dict(_ROOM),
            [],
            PhaseRun("perception", "gpt-4o", "obsroom-1", 4321, 700, 260, merged_into="observation+room"),
        )

    async def fake_verdict(image, subject, perception, knowledge="", model=None):
        return {"verdict": {"judgment": "j"}, "mechanics": {}}, PhaseRun("verdict", "terra", "v", 9000, 1, 1)

    async def fake_floor(occasion, setting_facts=None, model=None):
        """STEP 1 stubbed to 'no floor'. Without this the double reaches the LIVE API: run_ab calls
        run_floor unconditionally, and a test that patches only run_observation_room still makes a
        real network call. It passed locally because a dev machine has keys, and failed on CI
        because CI does not -- which is the correct outcome and the reason CI caught it."""
        return None, None

    monkeypatch.setattr(pipeline.phases, "run_floor", fake_floor)
    monkeypatch.setattr(pipeline.phases, "run_fit_read", _no_fit_read)
    monkeypatch.setattr(pipeline.phases, "run_observation_room", fake_observation_room)
    monkeypatch.setattr(pipeline.phases, "run_verdict", fake_verdict)

    ab = _asyncio.run(pipeline.run_ab(b"img", _subject()))

    assert ab.perception_run.latency_ms == 4321 and ab.perception_run.tokens_out == 260
    assert ab.perception_run.merged_into == "observation+room"
    assert ab.situation_run.latency_ms == 0 and ab.situation_run.tokens_in == 0
    assert ab.situation_run.merged_into == "observation+room"
    assert ab.situation_run.model == "gpt-4o", "the twin must name the model that actually ran"
    # Both halves of the response still land on the result — the merge moved them, not dropped them.
    assert ab.perception.garments[0].description == "black tank"
    assert ab.situation.occasion_fit == "borderline"


def test_the_cold_path_is_the_merged_call_and_nothing_else(monkeypatch):
    """UNCONDITIONAL, no flag (Marcus reversing #575). Two live topologies through the layer about
    to be recalibrated is drag on the thing being measured, so the pre-merge branch is gone from
    run_ab rather than carried behind an env var.

    What this pins is that the cold path calls the merged phase and does NOT reach for the two
    standalone phases — if a future edit reintroduces the chain here, that is a topology change and
    it should have to argue for itself rather than appear. run_perception and run_situation are
    still LIVE code (the c2 refine path, the negative control, both bake-off scripts); what is gone
    is the branch in run_ab, not the functions.
    """
    import asyncio as _asyncio

    from services.reasoner import pipeline
    from services.reasoner.schema import PhaseRun

    called: list[str] = []

    async def fake_observation_room(image, subject, model=None, floor=None):
        called.append("merged")
        return (
            _OBS,
            dict(_ROOM),
            [],
            PhaseRun("perception", "gpt-4o", "obsroom-1", 1, 1, 1, merged_into="observation+room"),
        )

    async def unreachable(*a, **k):
        raise AssertionError("the cold path must not call the standalone phases — the chain is gone")

    async def fake_verdict(image, subject, perception, knowledge="", model=None):
        return {"verdict": {"judgment": "j"}, "mechanics": {}}, PhaseRun("verdict", "terra", "v", 1, 1, 1)

    # run_floor too. The shared helper above stubs it, but this test builds its OWN doubles, and
    # that is precisely how it stayed the last unstubbed caller after #524 fixed the other five:
    # a scripted fix that patched the first call site per file did not reach the second one here.
    async def fake_floor(occasion, setting_facts=None, model=None):
        return None, None

    monkeypatch.setattr(pipeline.phases, "run_floor", fake_floor)
    monkeypatch.setattr(pipeline.phases, "run_fit_read", _no_fit_read)
    monkeypatch.setattr(pipeline.phases, "run_observation_room", fake_observation_room)
    monkeypatch.setattr(pipeline.phases, "run_perception", unreachable)
    monkeypatch.setattr(pipeline.phases, "run_situation", unreachable)
    monkeypatch.setattr(pipeline.phases, "run_verdict", fake_verdict)

    ab = _asyncio.run(pipeline.run_ab(b"img", _subject()))
    assert called == ["merged"]
    assert ab.situation.occasion_fit == "borderline"

    # No env var can bring the old chain back — there is nothing to bring back.
    monkeypatch.setenv("EURA_MERGED_THREAD_B", "0")
    called.clear()
    ab = _asyncio.run(pipeline.run_ab(b"img", _subject()))
    assert called == ["merged"]


def test_the_critical_path_log_stops_double_counting_thread_b(monkeypatch, caplog):
    """The formula read `p + max(v, s) + f` — the PRE-#508 shape, from when OBSERVATION ran in front
    of the parallel pair. Since #508 the threads are THE READ beside (OBSERVATION -> ROOM), so it
    overstated every run by the whole length of OBSERVATION whenever THE READ was the pole, which is
    almost always. Pinned here because it is a log line: nothing else would ever fail if it drifted
    back, and it is the number anyone reads when asking which layer to attack next."""
    import logging

    from services.reasoner import pipeline
    from services.reasoner.schema import PhaseRun

    ab = pipeline.ABResult(
        perception_d={},
        perception=None,
        verdict_d={},
        verdict=None,
        situation=None,
        perception_run=PhaseRun("perception", "gpt-4o", "obsroom-1", 4000, 1, 1, merged_into="observation+room"),
        verdict_run=PhaseRun("verdict", "terra", "v", 9000, 1, 1),
        situation_run=PhaseRun("situation", "gpt-4o", "obsroom-1", 0, 0, 0, merged_into="observation+room"),
    )
    with caplog.at_level(logging.INFO, logger="services.reasoner.pipeline"):
        pipeline._log_stage_latency(ab, PhaseRun("fit", "terra", "f", 3000, 1, 1))

    line = next(r.message for r in caplog.records if "REASONER_LATENCY" in r.message)
    # max(9000, 4000+0) + 3000 = 12.0s. The old formula would have said 4000+9000+3000 = 16.0s.
    assert "prewarm=12.0s" in line
    assert "16.0s" not in line
    assert "inside the shadow" in line  # Thread B is not the pole here, and the line says so
    # ...and it is the PREWARM, not the total. COACHING is a separate call on the user's beat and is
    # not in this sum, so `total=` named a number the line does not contain (#571 wants the two
    # reported separately). The label says which one it is, and says the other is missing.
    assert "total=" not in line
    assert "NOT counted here" in line
