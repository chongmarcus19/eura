"""Pipeline orchestration smoke — the join, diet audit, artifact assembly, provenance, and the
scoped knowledge fire, all WITHOUT network or API keys (the two LLM phase calls are stubbed).

Exercises the real fire_knowledge (pure CPU over the corpus) and the real retriever
(user_id=None short-circuits, no DB), so a green run here means the wiring holds end to end.
"""

from __future__ import annotations

import asyncio
import json

import services.reasoner.phases as phases_mod
import services.reasoner.pipeline as pipeline_mod
from services.reasoner import artifact_to_dict
from services.reasoner.pipeline import run_outfit_photo, run_taste_fit
from services.reasoner.schema import PhaseRun, RawRef, SubjectBlock


async def _no_fit_read(image_bytes, model=None):
    """K12's focused fit call, stubbed to 'no fit data'. Flag-gated off by default, but a double that
    leaves it live reaches the API the day someone runs with EURA_K1_FOCUSED_FIT=1 and keys set."""
    return {}, PhaseRun("fit_read", "stub", "fitread-1", 0, 0, 0)


_PERCEPTION = {
    "garments": [
        {"role": "top", "description": "oxford shirt", "colors": ["white"], "fit_descriptors": ["slim"]},
        {"role": "bottom", "description": "chinos", "colors": ["navy"]},
    ],
    "palette": ["white", "navy"],
    "framing": {"read_confidence": "high", "occluded": [], "full_body_visible": True},
}


def _verdict(*, floor_resolved, breaks):
    return {
        "direction_read": "clean smart-casual",
        "aesthetic": ["classic", "not-a-lane"],  # off-vocab value must spill to aesthetic_note
        "aesthetic_note": None,
        "intent": "office",
        "whats_carrying_it": "the oxford",
        "mechanics": {
            "proportion": {"assessment": "balanced", "status": "working", "evidence": "hem breaks clean"},
            "color": {"assessment": "muted", "status": "working", "evidence": "navy/white"},
            "fit": {"assessment": "trim", "status": "working", "evidence": "shoulders sit right"},
            "layering": {"assessment": "none", "status": "working", "evidence": "single layer"},
        },
        "occasion_read": "office / smart casual",
        "occasion_floor": (
            {"resolved": floor_resolved, "for_occasion": "interview", "conditional": None}
            if floor_resolved
            else {
                "resolved": None,
                "for_occasion": None,
                "conditional": {"formal": "fail", "business_casual": "pass", "casual": "pass"},
            }
        ),
        "breaks": breaks,
        "verdict": {"judgment": "solid"},
    }


_FIT = {
    "direction_alignment": {"aligned": "on_lane", "note": "reads like him"},
    "fixes": [],
    "enhancement": "add a leather watch strap",
    "recognition": None,
    "follow_up": None,
}


def _install_stubs(monkeypatch, verdict_block, occasion_fit="on"):
    # THREE calls since board #571 merge 1: THE READ beside the MERGED observation+room, then C fit.
    async def fake_observation_room(image_bytes, subject, model=None, floor=None):
        # The merged Thread B: one call, both halves. It is multimodal — that is what lets THE ROOM
        # stop chaining behind a separate observation call.
        assert image_bytes, "the merged Thread B must see the photo; the observation half depends on it"
        if not subject.occasion:
            return _PERCEPTION, None, [], PhaseRun("perception", "claude-sonnet-4-6", "obsroom-1", 900, 500, 200)
        clashes = "" if occasion_fit == "on" else "reads off for the occasion"
        bridge = "" if occasion_fit != "borderline" else "layer something with more weight"
        room = {"occasion_fit": occasion_fit, "what_clashes": clashes, "bridge": bridge}
        return (
            _PERCEPTION,
            room,
            [],
            PhaseRun("perception", "claude-sonnet-4-6", "obsroom-1", 1100, 700, 260, merged_into="observation+room"),
        )

    async def fake_verdict(image_bytes, subject, perception, mechanics_knowledge_text="", model=None, **_):
        # B is handed the IMAGE and NOT the perception. This assertion used to be the exact
        # opposite, and it is what caught the change when THE READ moved beside OBSERVATION rather
        # than behind it — B cannot start early while still waiting on A's output. Keep it pinned
        # in this direction: a future edit that quietly re-serialises the pipeline fails here.
        assert perception is None, "THE READ must not receive perception — it runs beside OBSERVATION"
        assert image_bytes, "THE READ is multimodal; the photo is now its only source"
        return verdict_block, PhaseRun("verdict", "claude-sonnet-4-6", "verdict-1", 1200, 900, 320)

    async def fake_situation(perception, occasion, weather=None, conversation=None, setting_facts=None, **_):
        # STILL THE REFINE PATH (rerun_situation_only): observation already in hand, occasion
        # refined, so THE ROOM runs alone and text-only. board #435 §5: occasion-fit is a SEPARATE
        # signal; it never sees B's verdict.
        assert perception is _PERCEPTION
        clashes = "" if occasion_fit == "on" else "reads off for the occasion"
        bridge = "" if occasion_fit != "borderline" else "layer something with more weight"
        return {"occasion_fit": occasion_fit, "what_clashes": clashes, "bridge": bridge}, PhaseRun(
            "situation", "claude-sonnet-4-6", "situation-1", 500, 300, 60
        )

    async def fake_fit(vb, taste_text, closet_for_c, know_text="", utterance=None, model=None, **_):
        return dict(_FIT), PhaseRun("fit", "claude-sonnet-4-6", "fit-1", 900, 1200, 250)

    async def fake_floor(occasion, setting_facts=None, model=None):
        """STEP 1 stubbed to 'no floor'. Without this the double reaches the LIVE API: run_ab calls
        run_floor unconditionally, and a test that patches only run_observation_room still makes a
        real network call. It passed locally because a dev machine has keys, and failed on CI
        because CI does not -- which is the correct outcome and the reason CI caught it."""
        return None, None

    monkeypatch.setattr(phases_mod, "run_floor", fake_floor)
    monkeypatch.setattr(phases_mod, "run_fit_read", _no_fit_read)
    monkeypatch.setattr(phases_mod, "run_observation_room", fake_observation_room)
    monkeypatch.setattr(phases_mod, "run_verdict", fake_verdict)
    monkeypatch.setattr(phases_mod, "run_situation", fake_situation)
    monkeypatch.setattr(phases_mod, "run_fit", fake_fit)
    # Keep taste resolution deterministic (no env/DB dependency in the smoke).
    monkeypatch.setattr(pipeline_mod, "resolve_taste_identity", lambda inline, user_id: inline)


def _subject(occasion=None):
    return SubjectBlock(
        subject_type="worn_outfit",
        provenance="mms_photo",
        occasion=occasion,
        utterance="how does this look",
        raw_ref=RawRef(image_url="http://x/y"),
    )


def test_outfit_photo_assembles_valid_artifact(monkeypatch):
    _install_stubs(monkeypatch, _verdict(floor_resolved=None, breaks=[]))
    art = asyncio.run(
        run_outfit_photo(session_id="s1", turn_index=0, image_bytes=b"jpeg", subject=_subject(), taste_identity=None)
    )
    payload = artifact_to_dict(art)
    json.dumps(payload)  # JSONB-ready

    # diet held: taste never in B's room.
    assert art.diet_audit.taste_in_verdict_room is False
    assert "taste_identity" not in art.diet_audit.verdict_inputs

    # controlled vocab enforced on the persisted column; off-vocab spilled to the note.
    assert art.verdict_block.aesthetic == ["classic"]
    assert art.verdict_block.aesthetic_note and "not-a-lane" in art.verdict_block.aesthetic_note

    # empty breaks -> no fixes, enhancement fires.
    assert art.fit_block.fixes == []
    assert art.fit_block.enhancement == "add a leather watch strap"

    # derived disposition (unknown occasion, score 9, no breaks) -> yes.
    assert art.derived.disposition == "yes"

    # provenance: every phase that ran is on the artifact, knowledge counters populated (fire ran
    # over the corpus).
    #
    # K12's `fit_read` is RETIRED (EURA_K1_FOCUSED_FIT now defaults OFF), so the shipping shape has
    # no third vision call. The assertion still keys off the flag rather than hardcoding the shorter
    # list: the reason that run is carried onto ABResult is so a vision call cannot be paid for
    # invisibly, and that has to keep holding for anyone who turns the stage back on.
    from services.reasoner.config import EURA_K1_FOCUSED_FIT

    expected = ["perception", "verdict", "situation", "fit"]
    if EURA_K1_FOCUSED_FIT:
        expected.insert(3, "fit_read")
    assert [r.phase for r in art.phase_runs] == expected
    assert isinstance(art.verdict_block.knowledge_considered, int)
    assert art.verdict_block.min_score_applied == 0.4


def test_proof_case_pipeline_level(monkeypatch):
    """A strong garment fit but occasion_fit 'off' (a hard, non-bridgeable mismatch) -> disposition 'no'
    (board #435 §5: occasion is the ONLY veto, now a separate graded signal). The garment verdict stays
    clean — the 'no' comes from the SITUATION layer, not a break."""
    _install_stubs(monkeypatch, _verdict(floor_resolved=None, breaks=[]), occasion_fit="off")
    art = asyncio.run(
        run_outfit_photo(
            session_id="s2",
            turn_index=0,
            image_bytes=b"jpeg",
            subject=_subject(occasion="black tie wedding"),
            taste_identity=None,
        )
    )
    assert art.verdict_block.verdict.judgment == "solid"  # garment verdict clean
    assert art.situation_block.occasion_fit == "off"  # the separate signal carries the mismatch
    assert art.derived.disposition == "no"  # occasion 'off' is the only veto


def test_ab_once_c_per_profile_tier2_invariant(monkeypatch):
    """#352 Tier 2 by construction: run_ab once + run_c per profile -> the verdict half is the SAME
    object across profiles (identical disposition/breaks/aesthetic/mechanics), while C differs.
    Also proves A+B are not recomputed per profile."""
    from services.reasoner.pipeline import run_ab, run_c

    calls = {"perception": 0, "verdict": 0, "fit": 0}

    async def fake_observation_room(image_bytes, subject, model=None, floor=None):
        calls["perception"] += 1
        room = {"occasion_fit": "on", "what_clashes": "", "bridge": ""} if subject.occasion else None
        return (
            _PERCEPTION,
            room,
            [],
            PhaseRun("perception", "claude-sonnet-4-6", "obsroom-1", 1100, 700, 260, merged_into="observation+room"),
        )

    async def fake_verdict(image_bytes, subject, perception, mechanics_knowledge_text="", model=None, **_):
        calls["verdict"] += 1
        return _verdict(floor_resolved=None, breaks=[]), PhaseRun(
            "verdict", "claude-sonnet-4-6", "verdict-1", 1200, 900, 320
        )

    fit_variants = iter(
        [
            {"direction_alignment": {"aligned": "on_lane", "note": "A"}, "fixes": [], "enhancement": "eA"},
            {"direction_alignment": {"aligned": "off_lane", "note": "B"}, "fixes": [], "enhancement": "eB"},
        ]
    )

    async def fake_situation(perception, occasion, weather=None, conversation=None, setting_facts=None, **_):
        return {"occasion_fit": "on", "what_clashes": "", "bridge": ""}, PhaseRun(
            "situation", "claude-sonnet-4-6", "situation-1", 500, 300, 60
        )

    async def fake_fit(vb, taste_text, closet_for_c, know_text="", utterance=None, model=None, **_):
        calls["fit"] += 1
        return next(fit_variants), PhaseRun("fit", "claude-sonnet-4-6", "fit-1", 900, 1200, 250)

    async def fake_floor(occasion, setting_facts=None, model=None):
        return None, None

    monkeypatch.setattr(phases_mod, "run_floor", fake_floor)
    monkeypatch.setattr(phases_mod, "run_fit_read", _no_fit_read)
    monkeypatch.setattr(phases_mod, "run_observation_room", fake_observation_room)
    monkeypatch.setattr(phases_mod, "run_verdict", fake_verdict)
    monkeypatch.setattr(phases_mod, "run_situation", fake_situation)
    monkeypatch.setattr(phases_mod, "run_fit", fake_fit)
    monkeypatch.setattr(pipeline_mod, "resolve_taste_identity", lambda inline, user_id: {"u": user_id})

    async def _run():
        ab = await run_ab(b"jpeg", _subject())
        a1 = await run_c(ab, session_id="p1", turn_index=0, base_subject=_subject(), user_id="test_a")
        a2 = await run_c(ab, session_id="p1", turn_index=0, base_subject=_subject(), user_id="test_b")
        return a1, a2

    a1, a2 = asyncio.run(_run())
    # A+B ran exactly once; C ran twice.
    assert calls == {"perception": 1, "verdict": 1, "fit": 2}
    # IDENTICAL across profiles (the diet invariant), keyed on the disposition (board R3):
    assert a1.derived.disposition == a2.derived.disposition
    assert a1.derived.disposition == a2.derived.disposition
    assert a1.verdict_block.aesthetic == a2.verdict_block.aesthetic
    assert a1.verdict_block is a2.verdict_block  # same shared object
    # DIFFERENT across profiles (C is taste-bearing):
    assert a1.fit_block.direction_alignment.aligned != a2.fit_block.direction_alignment.aligned


def test_taste_fit_adapter(monkeypatch):
    async def fake_taste_fit(subject, taste_text, know_text=""):
        return {
            "direction_alignment": {"aligned": "adjacent", "note": "a stretch that works"},
            "fixes": [],
            "enhancement": "pair with your neutrals",
            "recognition": None,
            "follow_up": None,
        }, PhaseRun("fit", "claude-sonnet-4-6", "fit-1", 700, 500, 200)

    monkeypatch.setattr(phases_mod, "run_taste_fit", fake_taste_fit)
    monkeypatch.setattr(pipeline_mod, "resolve_taste_identity", lambda inline, user_id: inline)
    subject = SubjectBlock(
        subject_type="product_record", provenance="product_library", utterance="does this fit my style"
    )
    art = asyncio.run(run_taste_fit(session_id="s3", turn_index=0, subject=subject, taste_identity={"lane": "prep"}))

    assert art.endpoint == "taste_fit"
    assert art.perception is None and art.verdict_block is None
    assert art.derived.disposition == "almost"  # adjacent -> almost
    assert art.diet_audit.taste_in_verdict_room is False
    json.dumps(artifact_to_dict(art))
