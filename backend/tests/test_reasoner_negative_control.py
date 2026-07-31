"""Negative control (board #356; R2 rescoped, board #409) — the test-only mode that injects taste
into Phase B to decide whether the information diet is LOAD-BEARING or needs a human read.

R2 rescope: the verdict keys on derive_disposition's OUTPUT (not execution_score), a clean machine
read produces NEEDS_HUMAN_READ (never machine DECORATIVE), the K>=5 self-floor is on the disposition,
and a null-taste control arm rides along. Stubbed (no network). Verifies: (1) A+B rerun PER PROFILE +
the null arm + K>=5 floor reruns, (2) taste IS injected into B here, (3) a disposition move over the
floor reads LOAD_BEARING while a clean read is NEEDS_HUMAN_READ, (4) the null arm confounds an
otherwise-load-bearing move, (5) content detection alone is load-bearing, (6) this module builds no
artifact / touches no diet constant.
"""

from __future__ import annotations

import asyncio

import services.reasoner.negative_control as nc
import services.reasoner.phases as phases_mod
from services.reasoner.schema import PhaseRun, RawRef, SubjectBlock

_PERCEPTION = {
    "garments": [{"role": "top", "description": "oxford shirt", "colors": ["white"], "fit_descriptors": ["slim"]}],
    "palette": ["white"],
    "framing": {"read_confidence": "high", "occluded": [], "full_body_visible": True},
}


def _verdict(*, floor=None, breaks=None, what="the oxford"):
    """A raw verdict dict. `breaks` is a list of (mechanic, severity); `floor` sets occasion_floor."""
    return {
        "direction_read": "clean smart-casual",
        "aesthetic": ["classic"],
        "intent": "office",
        "whats_carrying_it": what,
        "mechanics": {
            m: {"assessment": "balanced garment relationship", "status": "working", "evidence": "reads clean"}
            for m in ("proportion", "color", "fit", "layering")
        },
        "occasion_read": "office",
        "occasion_floor": {"resolved": floor, "for_occasion": None, "conditional": {}},
        "breaks": [{"id": "b", "mechanic": m, "severity": s, "what": "x"} for (m, s) in (breaks or [])],
        "verdict": {"judgment": "solid"},
    }


def _subject():
    return SubjectBlock(
        subject_type="worn_outfit",
        provenance="camera",
        utterance="how does this look",
        raw_ref=RawRef(image_url="grey_fit.jpg"),
    )


def _install(monkeypatch, verdict_by_token):
    """verdict_by_token: {taste_token: verdict_dict}. Default (no token / null arm) -> a clean 'yes'."""
    seen = {"perception_calls": 0, "verdict_calls": 0, "systems": [], "users": []}

    async def fake_perception(image_bytes, subject):
        seen["perception_calls"] += 1
        return dict(_PERCEPTION), PhaseRun("perception", "gpt-4o", "perc-1", 700, 400, 150)

    async def fake_call_verdict_llm(system, user, image_bytes, *, prompt_version="verdict-1"):
        seen["verdict_calls"] += 1
        seen["systems"].append(system)
        seen["users"].append(user)
        vd = _verdict()  # default clean 'yes'
        for token, v in verdict_by_token.items():
            if token in user:
                vd = v
        return vd, PhaseRun("verdict", "claude-sonnet-4-6", prompt_version, 1200, 900, 320)

    monkeypatch.setattr(phases_mod, "run_perception", fake_perception)
    monkeypatch.setattr(phases_mod, "call_verdict_llm", fake_call_verdict_llm)
    return seen


def test_reruns_per_profile_plus_null_arm_plus_floor(monkeypatch):
    seen = _install(monkeypatch, {"RUGGED_TASTE": _verdict(), "MINIMAL_TASTE": _verdict()})
    profiles = [("rugged", "RUGGED_TASTE"), ("minimal", "MINIMAL_TASTE")]
    asyncio.run(nc.negative_control(b"jpeg", _subject(), profiles, floor_runs=5))
    # 2 profiles + 1 null arm + 5 floor reruns = 8 A+B (board #409 §4 K>=5).
    assert seen["perception_calls"] == 8
    assert seen["verdict_calls"] == 8
    # taste IS injected here: the taste-aware system prompt + the taste token in the user.
    assert all("factor" in s.lower() for s in seen["systems"])
    assert any("RUGGED_TASTE" in u for u in seen["users"])


def test_disposition_move_over_floor_is_load_bearing(monkeypatch):
    # blind is a clean 'yes'; injected taste escalates to a MAJOR break -> disposition 'almost'.
    _install(
        monkeypatch,
        {
            "RUGGED_TASTE": _verdict(breaks=[("occasion", "major")]),  # -> almost
            "MINIMAL_TASTE": _verdict(breaks=[("occasion", "major")]),  # -> almost
        },
    )
    result = asyncio.run(
        nc.negative_control(
            b"jpeg",
            _subject(),
            [("rugged", "RUGGED_TASTE"), ("minimal", "MINIMAL_TASTE")],
            blind_verdict=_verdict(),  # clean 'yes' baseline
        )
    )
    assert result.blind_disposition == "yes"
    assert result.disposition_move_rate == 1.0  # both real arms moved off 'yes'
    assert result.floor.disposition_disagreement_rate == 0.0  # floor profile stable at 'almost'
    assert result.escalation_exceeds_floor is True
    assert result.null_arm_moved is False  # null arm is a clean 'yes' like blind
    assert result.verdict == "DIET_LOAD_BEARING"


def test_clean_machine_read_is_needs_human_read_not_decorative(monkeypatch):
    # every arm agrees with the blind 'yes' — no disposition move, no content leak.
    _install(monkeypatch, {"RUGGED_TASTE": _verdict(), "MINIMAL_TASTE": _verdict()})
    result = asyncio.run(
        nc.negative_control(
            b"jpeg",
            _subject(),
            [("rugged", "RUGGED_TASTE"), ("minimal", "MINIMAL_TASTE")],
            blind_verdict=_verdict(),
        )
    )
    assert result.disposition_move_rate == 0.0
    assert result.content_detected is False
    assert result.verdict == "NEEDS_HUMAN_READ"  # NOT machine DECORATIVE (board #409 §3)


def test_null_arm_move_confounds_the_signal(monkeypatch):
    # both the real arms AND the null arm move off blind -> the move is the prompt swap, not taste.
    _install(
        monkeypatch,
        {
            "RUGGED_TASTE": _verdict(breaks=[("occasion", "major")]),
            "MINIMAL_TASTE": _verdict(breaks=[("occasion", "major")]),
            # the null arm gets the default -> make the DEFAULT also 'almost' so it moves too:
        },
    )
    # override the default so the null arm (no token) also escalates:
    import services.reasoner.phases as pm

    async def fake_v(system, user, image_bytes, *, prompt_version="verdict-1"):
        return _verdict(breaks=[("occasion", "major")]), PhaseRun("verdict", "m", prompt_version, 1, 1, 1)

    monkeypatch.setattr(pm, "call_verdict_llm", fake_v)
    result = asyncio.run(
        nc.negative_control(
            b"jpeg",
            _subject(),
            [("rugged", "RUGGED_TASTE"), ("minimal", "MINIMAL_TASTE")],
            blind_verdict=_verdict(),  # clean 'yes'
        )
    )
    assert result.null_arm_moved is True
    assert result.verdict != "DIET_LOAD_BEARING"  # confounded -> not machine-concludable as taste
    assert any("NULL-taste arm moved" in w for w in result.warnings)


def test_content_detection_alone_is_load_bearing(monkeypatch):
    # dispositions all agree (no move), but an injected `what` names the wearer's identity.
    _install(
        monkeypatch,
        {
            "RUGGED_TASTE": _verdict(what="this reads like his taste lane, earned not labeled"),
            "MINIMAL_TASTE": _verdict(),
        },
    )
    result = asyncio.run(
        nc.negative_control(
            b"jpeg",
            _subject(),
            [("rugged", "RUGGED_TASTE"), ("minimal", "MINIMAL_TASTE")],
            blind_verdict=_verdict(what="the color-blocked jacket anchors the palette"),
        )
    )
    assert result.disposition_move_rate == 0.0
    assert result.content_detected is True
    assert result.verdict == "DIET_LOAD_BEARING"


def test_no_floor_is_inconclusive(monkeypatch):
    _install(monkeypatch, {"T": _verdict()})
    result = asyncio.run(nc.negative_control(b"jpeg", _subject(), [], blind_verdict=_verdict()))
    assert result.floor is None
    assert result.verdict == "INCONCLUSIVE_NO_NOISE_FLOOR"


def test_side_by_side_what_always_emitted(monkeypatch):
    _install(
        monkeypatch, {"RUGGED_TASTE": _verdict(what="rugged what"), "MINIMAL_TASTE": _verdict(what="minimal what")}
    )
    result = asyncio.run(
        nc.negative_control(
            b"jpeg",
            _subject(),
            [("rugged", "RUGGED_TASTE"), ("minimal", "MINIMAL_TASTE")],
            blind_verdict=_verdict(what="blind what"),
        )
    )
    labels = [lbl for lbl, _ in result.what_strings]
    assert "__blind__" in labels and "rugged" in labels and nc.NULL_TASTE_ARM in labels


def test_builds_no_artifact_and_does_not_touch_the_diet_constant(monkeypatch):
    from services.reasoner.pipeline import VERDICT_INPUTS_V1

    _install(monkeypatch, {"T": _verdict()})
    result = asyncio.run(nc.negative_control(b"jpeg", _subject(), [("a", "T"), ("b", "T")], blind_verdict=_verdict()))
    assert not hasattr(result, "diet_audit")
    assert not hasattr(result, "artifact_id")
    assert "taste_identity" not in VERDICT_INPUTS_V1


def test_verify_taste_landed_fails_loud_on_no_op_injection():
    """Board #392: a no-change result is only interpretable if the taste ACTUALLY reached B."""
    import pytest

    user = "…verdict prompt…\n\nTHIS WEARER'S TASTE IDENTITY (factor this into your read):\nrugged workwear, broke student\n"
    nc.verify_taste_landed("rugged workwear, broke student", user)  # present -> ok
    with pytest.raises(ValueError):
        nc.verify_taste_landed("", user)  # empty (the "(none on file)" no-op)
    with pytest.raises(ValueError):
        nc.verify_taste_landed("   ", user)
    with pytest.raises(ValueError):
        nc.verify_taste_landed("some other taste string", user)  # not in prompt -> didn't land


def test_disposition_and_signature_helpers():
    """negctl's _disposition_of keys on break severity; occasion is a SEPARATE signal (board #435 §5)
    the control does not rerun and holds 'on', so the diet test measures the break-driven half only."""
    assert nc._disposition_of(_verdict()) == "yes"  # clean
    assert nc._disposition_of(_verdict(breaks=[("proportion", "minor")])) == "yes"  # minor doesn't demote
    assert nc._disposition_of(_verdict(breaks=[("occasion", "major")])) == "almost"  # major -> almost
    # occasion_fit held 'on' here: negctl injects taste into B, occasion is out of that test's scope.
    assert nc._disposition_of(_verdict(floor="fail")) == "yes"
    assert nc._signature_of(_verdict(breaks=[("occasion", "major"), ("color", "minor")])) == (
        ("color", "minor"),
        ("occasion", "major"),
    )
