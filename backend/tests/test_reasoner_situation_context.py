"""(e) CONVERSATION CONTEXT IN SITUATION — board #476 item 4.

The situation layer FEEDS derive_disposition, so this is not a cosmetic input: whatever reaches it
can move the verdict. These tests hold the three properties that make it safe — his words only,
SITUATION-ONLY (never B, never C), and the layer names what it took — plus the plumbing and the
backward compatibility of two optional schema fields.

Pure: no LLM, no DB. Whether the read is SMARTER with context is LLM behaviour, graded against
evals/reasoner/SITUATION_CONTEXT_PREDICTION.md.
"""

from __future__ import annotations

import asyncio

import services.reasoner.phases as phases_mod
import services.reasoner.pipeline as pipeline_mod
from controller.handlers.rating_handlers import SITUATIONAL_CONTEXT_TURNS, _situational_context
from services.reasoner.pipeline import _map_situation_block, run_ab
from services.reasoner.prompts import build_situation_prompt, build_verdict_prompt
from services.reasoner.schema import PhaseRun, RawRef, SituationBlock, SubjectBlock, artifact_to_dict


async def _no_fit_read(image_bytes, model=None):
    """K12's focused fit call, stubbed to 'no fit data'. Flag-gated off by default, but a double that
    leaves it live reaches the API the day someone runs with EURA_K1_FOCUSED_FIT=1 and keys set."""
    return {}, PhaseRun("fit_read", "stub", "fitread-1", 0, 0, 0)


_PERCEPTION = {
    "garments": [{"role": "top", "description": "linen shirt", "colors": ["white"]}],
    "palette": ["white"],
    "framing": {"read_confidence": "high", "occluded": [], "full_body_visible": True},
}

_ROOFTOP = "we're going to that rooftop place on 5th"
_TASTE_TALK = "I hate loafers, never wearing those again"


# --------------------------------------------------------------------------------------------
# The extractor — what leaves the controller
# --------------------------------------------------------------------------------------------
def test_takes_his_words_not_hers():
    """Eura's own replies are excluded. Her guess about the venue coming back to her as EVIDENCE for
    the venue is a feedback loop, not context."""
    history = [{"user": _ROOFTOP, "mira": "sounds like a dressy spot — is it?", "intents": []}]
    assert _situational_context(history) == [_ROOFTOP]


def test_current_utterance_is_included_and_last():
    """Most recent last: the live turn is the strongest situational signal on a rating beat."""
    history = [{"user": "rate this", "mira": "ok"}]
    assert _situational_context(history, "actually we're doing dinner first") == [
        "rate this",
        "actually we're doing dinner first",
    ]


def test_duplicate_live_turn_collapses():
    """The live utterance is usually ALSO the last history entry. The same sentence twice reads to
    the model as emphasis."""
    history = [{"user": _ROOFTOP, "mira": "nice"}]
    assert _situational_context(history, _ROOFTOP) == [_ROOFTOP]
    # Case-insensitive: the same sentence typed back in caps is the same sentence. The first
    # occurrence is the one kept — with identical content, position is all that differs.
    assert _situational_context(history, _ROOFTOP.upper()) == [_ROOFTOP]


def test_capped_and_ordered_oldest_first():
    """Oldest first, newest last, capped — a long session must not walk the whole transcript into a
    layer that can move the disposition."""
    history = [{"user": f"line {i}"} for i in range(6)]
    assert _situational_context(history, "live") == ["line 4", "line 5", "live"]
    assert SITUATIONAL_CONTEXT_TURNS == 3


def test_nothing_to_hand_over_is_todays_behaviour_exactly():
    """No history, junk history, blank turns -> empty list -> the prompt renders no section at all."""
    assert _situational_context(None) == []
    assert _situational_context([]) == []
    assert _situational_context(["not a dict", 7, None]) == []
    assert _situational_context([{"user": "   "}, {"mira": "only hers"}]) == []


# --------------------------------------------------------------------------------------------
# The prompt — what the model sees
# --------------------------------------------------------------------------------------------
def test_conversation_section_renders_verbatim():
    _, user = build_situation_prompt(_PERCEPTION, "a night out", None, [_ROOFTOP])
    assert "WHAT HE ALREADY SAID" in user
    assert _ROOFTOP in user
    assert "context_used" in user  # the emit contract carries the show-your-work field


def test_no_context_renders_no_section():
    """An empty section header with nothing under it invites the model to remark on the absence."""
    _, user = build_situation_prompt(_PERCEPTION, "a night out", None, [])
    assert "WHAT HE ALREADY SAID" not in user
    _, user_none = build_situation_prompt(_PERCEPTION, "a night out")
    assert "WHAT HE ALREADY SAID" not in user_none


def test_long_line_is_capped():
    from services.reasoner.prompts import CONVERSATION_LINE_CAP

    rambling = "x" * (CONVERSATION_LINE_CAP + 500)
    _, user = build_situation_prompt(_PERCEPTION, "brunch", None, [rambling])
    assert "x" * CONVERSATION_LINE_CAP in user
    assert "x" * (CONVERSATION_LINE_CAP + 1) not in user  # a rambling turn cannot crowd out the outfit


def test_system_prompt_states_both_halves_of_the_rule():
    """Rule 8 (USE what he told you — do not re-ask) and rule 9 (preferences are not yours) are the
    whole safety argument for passing turns verbatim. If either drifts out, the design is gone."""
    system, _ = build_situation_prompt(_PERCEPTION, "a night out", None, [_ROOFTOP])
    assert "do NOT ask a question he has already answered" in system
    assert "Preferences are ANOTHER STAGE'S JOB" in system
    assert "Ignore taste" in system
    assert "empty context_used" in system  # take nothing that is not there


def test_situational_context_never_reaches_phase_b():
    """THE DIET LINE. B is taste-blind AND occasion-blind (#467a); it must not receive the
    conversation either — B's prompt is built from subject + perception + mechanics knowledge only."""
    subject = SubjectBlock(
        subject_type="worn_outfit",
        provenance="camera",
        occasion="a night out",
        utterance="how's this",
        raw_ref=RawRef(),
        situational_context=[_ROOFTOP, _TASTE_TALK],
    )
    system, user = build_verdict_prompt(subject, _PERCEPTION, "")
    assert _ROOFTOP not in user and _ROOFTOP not in system
    assert _TASTE_TALK not in user and _TASTE_TALK not in system


# --------------------------------------------------------------------------------------------
# The mapper + schema
# --------------------------------------------------------------------------------------------
def test_context_used_is_mapped_and_defaults_empty():
    assert _map_situation_block({"occasion_fit": "on", "context_used": "rooftop bar, evening"}).context_used == (
        "rooftop bar, evening"
    )
    assert _map_situation_block({"occasion_fit": "on"}).context_used == ""
    assert _map_situation_block(None).context_used == ""


def test_pre_e_artifacts_still_parse():
    """Both new fields are optional with defaults, so every persisted pre-(e) row still constructs and
    round-trips — the harness reads old artifacts as baselines."""
    old_subject = SubjectBlock(subject_type="worn_outfit", provenance="camera", raw_ref=RawRef())
    assert old_subject.situational_context == []
    old_situation = SituationBlock(occasion_fit="on", what_clashes="", bridge="")
    assert old_situation.context_used == ""
    from services.reasoner.schema import DerivedBlock, DietAudit, VerdictArtifact

    art = VerdictArtifact(
        artifact_id="a",
        session_id="s",
        turn_index=0,
        created_ts="2026-08-01T00:00:00Z",
        endpoint="outfit_photo",
        subject=old_subject,
        diet_audit=DietAudit(),
        derived=DerivedBlock(disposition="yes"),
        situation_block=old_situation,
    )
    d = artifact_to_dict(art)
    assert d["subject"]["situational_context"] == []
    assert d["situation_block"]["context_used"] == ""


# --------------------------------------------------------------------------------------------
# The pipeline passthrough
# --------------------------------------------------------------------------------------------
def _stub_phases(monkeypatch, seen: dict):
    async def fake_observation_room(image_bytes, subject, model=None, floor=None):
        """Thread B since board #571 — OBSERVATION and THE ROOM in one call. The conversation now
        reaches THE ROOM through the SUBJECT rather than as its own argument, so what this records
        is the same property one layer up: his words got into the room half's request."""
        if not subject.occasion:
            return _PERCEPTION, None, [], PhaseRun("perception", "m", "obsroom-1", 1, 1, 1)
        seen["conversation"] = list(subject.situational_context or [])
        seen["called"] = seen.get("called", 0) + 1
        return (
            _PERCEPTION,
            {"occasion_fit": "on", "context_used": "rooftop, evening"},
            [],  # floor_check: no floor in this stub, so the derivations do not fire
            PhaseRun("perception", "m", "obsroom-1", 1, 1, 1, merged_into="observation+room"),
        )

    async def fake_verdict(image_bytes, subject, perception, knowledge_text="", model=None, **_):
        seen["verdict_prompt_subject"] = subject
        return {
            "direction_read": "d",
            "aesthetic": ["classic"],
            "intent": "i",
            "whats_carrying_it": "w",
            "mechanics": {
                k: {"assessment": "a", "status": "working"} for k in ("proportion", "color", "fit", "layering")
            },
            "occasion_read": "o",
            "occasion_floor": {"resolved": "pass", "for_occasion": "a night out", "conditional": None},
            "breaks": [],
            "verdict": {"judgment": "j"},
        }, PhaseRun("verdict", "m", "v", 1, 1, 1)

    async def fake_situation(perception, occasion, weather=None, conversation=None, setting_facts=None, **_):
        seen["conversation"] = conversation
        seen["called"] = seen.get("called", 0) + 1
        return {"occasion_fit": "on", "context_used": "rooftop, evening"}, PhaseRun("situation", "m", "v", 1, 1, 1)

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
    monkeypatch.setattr(phases_mod, "run_situation", fake_situation)  # still the c2 refine path
    monkeypatch.setattr(pipeline_mod, "phases", phases_mod)


def test_the_merged_prompt_still_carries_his_words_to_the_room_half():
    """The (e) input has to survive the merge in the TEXT, not only in the plumbing. The merged
    prompt is built from the same _room_context_section as the standalone one, so this is the
    assertion that keeps that true — a merged prompt that quietly dropped the section would leave
    every `said` test at #566 measuring a layer that no longer receives them."""
    from services.reasoner.prompts import build_observation_room_prompt

    subject = SubjectBlock(
        subject_type="worn_outfit",
        provenance="camera",
        occasion="a night out",
        raw_ref=RawRef(),
        situational_context=[_ROOFTOP],
    )
    system, user = build_observation_room_prompt(subject)
    assert "WHAT HE ALREADY SAID" in user and _ROOFTOP in user
    assert "context_used" in user
    # Both halves of the safety rule survive into the merged system prompt, verbatim.
    assert "do NOT ask a question he has already answered" in system
    assert "Preferences are ANOTHER STAGE'S JOB" in system


def test_run_ab_hands_the_conversation_to_situation_only(monkeypatch):
    seen: dict = {}
    _stub_phases(monkeypatch, seen)
    subject = SubjectBlock(
        subject_type="worn_outfit",
        provenance="camera",
        occasion="a night out",
        raw_ref=RawRef(),
        situational_context=[_ROOFTOP],
    )
    ab = asyncio.run(run_ab(b"img", subject))
    assert seen["conversation"] == [_ROOFTOP]
    assert ab.situation.context_used == "rooftop, evening"  # survives the map onto the block


def test_no_occasion_still_skips_the_situation_call_entirely(monkeypatch):
    """SCOPE (SITUATION_CONTEXT_PREDICTION): context REFINES a stated occasion, it does not CREATE
    one. Letting an incidental remark supply a missing occasion label would put a veto behind it —
    CD's call, not this PR's. The skip branch must stay untouched: no call, no veto, no latency."""
    seen: dict = {}
    _stub_phases(monkeypatch, seen)
    subject = SubjectBlock(
        subject_type="worn_outfit",
        provenance="camera",
        occasion=None,
        raw_ref=RawRef(),
        situational_context=[_ROOFTOP],
    )
    ab = asyncio.run(run_ab(b"img", subject))
    assert seen.get("called") is None  # situation never ran
    assert ab.situation.occasion_fit == "on" and ab.situation.context_used == ""


def test_partial_rerun_carries_the_conversation_too(monkeypatch):
    """c2's partial re-run is the defer-and-ask path — the turn where the user JUST answered the venue
    question. If context did not reach the re-run, (e) would miss the case it most exists for."""
    seen: dict = {}
    _stub_phases(monkeypatch, seen)
    base = SubjectBlock(subject_type="worn_outfit", provenance="camera", occasion="a night out", raw_ref=RawRef())
    cached = asyncio.run(run_ab(b"img", base))
    refined = SubjectBlock(
        subject_type="worn_outfit",
        provenance="camera",
        occasion="a night out — a cocktail bar",
        raw_ref=RawRef(),
        situational_context=[_ROOFTOP, "the cocktail place"],
    )
    asyncio.run(pipeline_mod.rerun_situation_only(cached, refined))
    assert seen["conversation"] == [_ROOFTOP, "the cocktail place"]
