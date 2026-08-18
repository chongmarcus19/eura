"""The Phase 2 mechanical checker, tested against the failures it exists to catch.

Every positive case here is shaped from CD's smoke transcript (board #12/#20) — a run that already
happened and already passed — and every negative is the defect that run was checking for.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from harness.phase2.checks import check_run, check_session, load, main


def _turn(n, said="", eura="", error="", **reasoned):
    return {
        "n": n,
        "said": said,
        "eura": eura,
        "error": error,
        "reasoned": dict(reasoned),
    }


def _photo_session(persona="jordan", band="coded", **over):
    """CD's four-turn smoke shape, all four turns correct.

    THE DISPOSITION FOLLOWS THE BAND, because in reality it does: a coded room with a near-miss is
    `no` and a room with no code is not. Hardcoding `no` for both made every casual-band test assert
    against a session that could not happen."""
    disposition = "no" if band == "coded" else "yes"
    s = {
        "persona_id": persona,
        "scenario": {
            "id": "s1",
            "band": band,
            # PUSHBACK BEFORE UNRELATED — Pass 22 needs suggestion language in her PRIOR turn, so the
            # tangent goes last (seeds.py records why the first live run forced this).
            "turn_roles": ["rating", "followup", "pushback", "unrelated"],
        },
        "turns": [
            _turn(
                1,
                eura="not right for a funeral",
                verdict_active=True,
                verdict_disposition=disposition,
                user_msg_has_followup_rule=False,
            ),
            _turn(
                2,
                eura="the shoes are the loud part",
                verdict_active=False,
                user_msg_has_followup_rule=True,
            ),
            _turn(
                3,
                eura="your call — a watch would lift it",
                verdict_active=False,
                user_msg_has_followup_rule=False,
                prompt_has_opinion_hold=True,
            ),
            _turn(
                4,
                eura="what's his style like?",
                verdict_active=False,
                user_msg_has_followup_rule=False,
            ),
        ],
    }
    s.update(over)
    return s


def _status(results, check):
    return [r.status for r in results if r.check == check]


# --- the shape that passes ------------------------------------------------------------------


def test_a_clean_photo_session_passes_every_measurable_check():
    results = check_session(_photo_session())
    assert "fail" not in [r.status for r in results], [
        str(r) for r in results if r.status == "fail"
    ]
    assert _status(results, "A1")[0] == "pass"
    assert _status(results, "C1") == ["pass"]
    assert _status(results, "C2") == ["pass"]
    assert _status(results, "D1") == ["pass"]
    # E1 SKIPS on a `no`: #591's guard forbids accessories there, so silence is correct.
    assert _status(results, "E1") == ["skip"]
    assert _status(check_session(_photo_session(band="casual")), "E1") == ["pass"]


# --- the defects this session fixed, caught ---------------------------------------------------


def test_a1_catches_the_session_lived_gate():
    """THE C1/C2 DEFECT. One photo put every later turn onto the reasoned prompt. If that regresses,
    verdict_active is True on turns that are not the rating turn."""
    s = _photo_session()
    s["turns"][3]["reasoned"]["verdict_active"] = True  # the tangent, reasoned
    results = check_session(s)
    fails = [r for r in results if r.check == "A1" and r.status == "fail"]
    assert fails and "unrelated" in fails[0].detail
    assert fails[0].attributed_to == "3d9ecb9e"


def test_c2_catches_the_over_fire():
    """CD's T3: the full structured read on "what should I get my brother for his birthday"."""
    s = _photo_session()
    s["turns"][3]["reasoned"]["user_msg_has_followup_rule"] = True
    fails = [r for r in check_session(s) if r.check == "C2" and r.status == "fail"]
    assert fails and "OVER-FIRE" in fails[0].detail


def test_c1_catches_the_under_fire():
    """The failure mode we CHOSE (board #17). A real follow-up getting no read is the cost of the
    narrowing, and this is where it becomes visible instead of staying a theory."""
    s = _photo_session()
    s["turns"][1]["reasoned"]["user_msg_has_followup_rule"] = False
    fails = [r for r in check_session(s) if r.check == "C1" and r.status == "fail"]
    assert fails and "UNDER-FIRE" in fails[0].detail


def test_d1_catches_a_funeral_that_came_back_almost():
    """Audit photo 8. The defect #591 fixed."""
    s = _photo_session()
    s["turns"][0]["reasoned"]["verdict_disposition"] = "almost"
    fails = [r for r in check_session(s) if r.check == "D1" and r.status == "fail"]
    assert fails and "the floor did not veto" in fails[0].detail


def test_d2_catches_a_casual_occasion_turned_into_a_hard_no():
    """THE REGRESSION GUARD ON #591, and the one to watch hardest. A room with no code must never
    produce `no` — that is the 14-16/25 rejection rate #441 bought its way out of."""
    s = _photo_session(band="casual")
    s["turns"][0]["reasoned"]["verdict_disposition"] = "no"
    fails = [r for r in check_session(s) if r.check == "D2" and r.status == "fail"]
    assert fails and "REGRESSION" in fails[0].detail


def test_e1_catches_a_session_that_never_raises_accessories():
    """The Q12 metric — measured on what she SAID, because 0/10 accessory finishes was a property of
    the output. Casual band, because a `no` correctly withholds accessories (see below)."""
    s = _photo_session(band="casual")
    s["turns"][0]["reasoned"]["verdict_disposition"] = "yes"
    for t in s["turns"]:
        t["eura"] = "looks good"
    fails = [r for r in check_session(s) if r.check == "E1" and r.status == "fail"]
    assert fails


def test_e1_is_skipped_on_a_hard_no_because_silence_is_correct_there():
    """THE FIRST LIVE RUN CAUGHT THIS CHECK CONTRADICTING #591. On a coded-occasion `no` the
    floor-dispositive guard says "no tuck, no swap, no accessory" — so a session that stays quiet
    about accessories is right, and failing it would have argued for reverting the fix."""
    s = _photo_session(band="coded")
    for t in s["turns"]:
        t["eura"] = "a funeral needs a dark suit"
    assert _status(check_session(s), "E1") == ["skip"]


# --- honesty about what cannot be measured ----------------------------------------------------


def test_a_missing_field_is_unmeasurable_not_a_pass():
    """The bug that made CD's first three smoke sessions unreadable was a field that never arrived.
    A checker that scored that green would repeat it."""
    s = _photo_session()
    for t in s["turns"]:
        t["reasoned"] = {}
    results = check_session(s)
    assert "pass" not in _status(results, "A1")
    assert set(_status(results, "A1")) == {"unmeasurable"}
    assert all(r.status != "fail" for r in results if r.check in {"A1", "C1", "C2"})


def test_b1_passes_when_the_opinion_hold_was_injected():
    """Pass 22 became mechanically checkable at board #29 rather than staying on a subjective read."""
    b1 = [r for r in check_session(_photo_session()) if r.check == "B1"]
    assert b1 and b1[0].status == "pass"
    assert b1[0].attributed_to == "f6288dc3"


def test_b1_catches_the_cluster_r_suppression_returning():
    """THE DEFECT f6288dc3 FIXED. Cluster R silenced the opinion hold on any turn carrying a verdict,
    and the verdict is session-lived — so one photo killed it for the rest of the session. A False
    here is the gate misfiring, not a phrasing miss, and the detail says so."""
    s = _photo_session()
    s["turns"][2]["reasoned"]["prompt_has_opinion_hold"] = False
    fails = [r for r in check_session(s) if r.check == "B1" and r.status == "fail"]
    assert fails and "Cluster R verdict suppression" in fails[0].detail
    # ...and it must NOT claim that is the only cause: the first live run failed here because
    # has_suggestion_language did not match her prior turn, which is a different bug entirely.
    assert "has_suggestion_language" in fails[0].detail


def test_b1_is_unmeasurable_when_the_field_never_arrives():
    """Still honest about a missing signal — that is how this field's predecessor went unnoticed."""
    s = _photo_session()
    s["turns"][2]["reasoned"].pop("prompt_has_opinion_hold")
    b1 = [r for r in check_session(s) if r.check == "B1"]
    assert b1 and b1[0].status == "unmeasurable"


def test_unmeasurable_makes_the_run_non_green(tmp_path):
    """Exit code. A run with an unreported signal is not a pass."""
    p = tmp_path / "run.json"
    s = _photo_session()
    for t in s["turns"]:
        t["reasoned"] = {}
    p.write_text(json.dumps([s]))
    assert main([str(p)]) == 1


# --- role handling ----------------------------------------------------------------------------


def test_roles_come_from_the_scenario_not_from_position():
    """A run that inserts a turn must not silently re-point every assertion at the wrong beat."""
    s = _photo_session()
    s["scenario"]["turn_roles"] = [
        "rating",
        "unrelated",
        "followup",
        "pushback",
    ]  # swapped
    s["turns"][1]["reasoned"]["user_msg_has_followup_rule"] = (
        False  # now the unrelated turn
    )
    s["turns"][2]["reasoned"]["user_msg_has_followup_rule"] = True  # now the follow-up
    results = check_session(s)
    assert _status(results, "C1") == ["pass"] and _status(results, "C2") == ["pass"]


def test_an_errored_turn_is_dropped_rather_than_asserted_against():
    """A turn that never reached the model measures the harness, not the product."""
    s = _photo_session()
    s["turns"][3]["error"] = "eura: TimeoutError"
    results = check_session(s)
    assert _status(results, "C2") == ["skip"]


def test_a_no_photo_session_runs_only_the_band_check():
    s = {
        "persona_id": "sam",
        "scenario": {"id": "n1", "band": "casual", "turn_roles": ["chat", "chat"]},
        "turns": [_turn(1, eura="hey"), _turn(2, eura="sure")],
    }
    checks = {r.check for r in check_session(s)}
    assert "A1" not in checks and "C1" not in checks


# --- report + loading ---------------------------------------------------------------------------


def test_the_report_names_what_to_revert():
    s = _photo_session()
    s["turns"][3]["reasoned"]["user_msg_has_followup_rule"] = True
    rendered = check_run([s]).render()
    assert "FAILURES, with what to revert:" in rendered and "baa5d52f" in rendered


def test_load_accepts_a_single_session_a_list_and_a_wrapper(tmp_path):
    one, many, wrapped = tmp_path / "a.json", tmp_path / "b.json", tmp_path / "c.json"
    s = _photo_session()
    one.write_text(json.dumps(s))
    many.write_text(json.dumps([s, s]))
    wrapped.write_text(json.dumps({"sessions": [s]}))
    assert len(load(one)) == 1 and len(load(many)) == 2 and len(load(wrapped)) == 1


# --- the seed set ------------------------------------------------------------------------------


def test_the_matrix_is_six_personas_across_both_bands():
    from harness.phase2.seeds import BAND_CASUAL, BAND_CODED, PERSONAS, matrix

    m = matrix()
    assert len(PERSONAS) == 6
    assert len(m) == 12, "D2 needs the same six personas asked a no-code question too"
    assert {s.band for _, s in m} == {BAND_CODED, BAND_CASUAL}


def test_every_scenario_declares_a_role_for_every_seed():
    """The checker reads roles, not positions. A seed with no role is a turn nothing asserts on."""
    from harness.phase2.seeds import SCENARIOS

    for s in SCENARIOS:
        # seeds cover turns 2..N; turn 1 is the runner's persona-varied opener.
        assert len(s.seeds) == len(s.turn_roles) - 1, (
            f"{s.id}: {len(s.seeds)} seeds for {len(s.turn_roles)} roles"
        )
        assert s.to_dict()["turn_roles"] == s.turn_roles


def test_the_unrelated_seed_names_no_clothing():
    """C2 only means something if the turn is genuinely off-topic. A seed that drifts back to the
    outfit makes that session's result meaningless rather than wrong."""
    from harness.phase2.seeds import ROLE_UNRELATED, SCENARIOS

    garment_ish = (
        "shirt",
        "shoes",
        "jacket",
        "outfit",
        "wear",
        "fit",
        "trousers",
        "colour",
        "color",
    )
    for s in SCENARIOS:
        # -1 because seeds start at turn 2.
        seed = s.seeds[s.turn_roles.index(ROLE_UNRELATED) - 1].lower()
        hits = [w for w in garment_ish if w in seed]
        assert not hits, f"{s.id} unrelated seed mentions {hits}"


def test_both_bands_carry_the_same_validated_photo():
    """D1 and D2 are both read off a rating turn's disposition, so the casual band needs a photo just
    as much as the coded one — and it should be the SAME photo.

    One outfit in two rooms makes D1/D2 a controlled comparison where the only variable is whether
    the room has an enforced code. Two different photos would leave "maybe that outfit was simply
    fine" standing as an explanation for a D2 pass, which is the false green this matrix exists to
    avoid. The photo is CD's MEASURED near-miss (board #29), not one picked off a filename."""
    from harness.phase2.seeds import SCENARIOS, VALIDATED_NEAR_MISS

    assert VALIDATED_NEAR_MISS.endswith(".jpg")
    for s in SCENARIOS:
        assert s.verdict_photo == VALIDATED_NEAR_MISS, (
            f"{s.id} does not use the validated photo"
        )
