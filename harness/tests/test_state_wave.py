"""The state-ledger wave's two guards: an empty cell is a failure, and a persona cannot drift.

WHY THIS FILE EXISTS. `cd_wave._fire` accepts a cell on `returncode == 0 and run.json exists`.
On 2026-09-04 a seed refusal produced exactly that shape -- the drive completed, exited clean,
and wrote a `run.json` carrying the refusal in `errors` and an EMPTY `turns` list. A resumable
probe books that as a landed cell and never fires it again, so the hole is worse than a silent
pass: it is a silent pass that persists across every later invocation.

The second guard is for a gap `_check_pins` cannot cover. Only five packs in this round's
manifest carry a `persona` key in `PACKS`; for the rest the persona is the wave author's choice
and `coach_drive` would accept a substitution without complaint, producing a run that looks
entirely valid and answers a different question.
"""

import json

import pytest

from harness.probes.state_wave import (
    ARMS,
    MANIFEST,
    S_FLAGS,
    _check_pins,
    _env_for,
    _inspect,
    cells,
)


def _write(tmp_path, payload):
    (tmp_path / "run.json").write_text(json.dumps(payload))
    return tmp_path


# ---------------------------------------------------------------------------------------
# the hole cd_wave left
# ---------------------------------------------------------------------------------------


def test_an_empty_turns_list_is_a_failure_not_a_landed_cell(tmp_path):
    """THE REGRESSION. This is the exact shape a refused seed writes."""
    d = _write(
        tmp_path,
        {
            "persona_id": "old_money",
            "turn_count": 0,
            "turns": [],
            "errors": ["Refusing to seed test user"],
        },
    )
    ok, why = _inspect(d, "old_money")
    assert ok is False
    assert "ZERO TURNS" in why
    assert (
        "Refusing to seed" in why
    )  # the reason travels with the verdict, not just the verdict


def test_the_refusal_reason_is_surfaced_even_when_errors_is_empty(tmp_path):
    d = _write(
        tmp_path,
        {"persona_id": "old_money", "turn_count": 0, "turns": [], "errors": []},
    )
    ok, why = _inspect(d, "old_money")
    assert ok is False
    assert "none reported" in why


def test_a_real_conversation_passes(tmp_path):
    d = _write(
        tmp_path,
        {
            "persona_id": "old_money",
            "turn_count": 2,
            "turns": [{"n": 1}, {"n": 2}],
            "errors": [],
        },
    )
    assert _inspect(d, "old_money") == (True, "")


def test_a_turn_count_that_disagrees_with_the_turns_is_a_failure(tmp_path):
    """Both fields are written by the same code path; disagreement means something truncated."""
    d = _write(
        tmp_path,
        {"persona_id": "old_money", "turn_count": 0, "turns": [{"n": 1}], "errors": []},
    )
    ok, why = _inspect(d, "old_money")
    assert ok is False
    assert "turn_count" in why


def test_an_unreadable_run_json_is_a_failure_not_a_crash(tmp_path):
    (tmp_path / "run.json").write_text("{not json")
    ok, why = _inspect(tmp_path, "old_money")
    assert ok is False
    assert "unreadable" in why


def test_persona_drift_is_caught_where_check_pins_cannot_reach(tmp_path):
    """`interrupts` carries no `persona` key, so nothing upstream of this would refuse."""
    d = _write(
        tmp_path,
        {
            "persona_id": "streetwear",
            "turn_count": 2,
            "turns": [{"n": 1}, {"n": 2}],
            "errors": [],
        },
    )
    ok, why = _inspect(d, "smoke_jordan")
    assert ok is False
    assert "persona drift" in why


# ---------------------------------------------------------------------------------------
# the arms
# ---------------------------------------------------------------------------------------


def test_the_off_arm_forces_every_s_flag_to_zero_rather_than_unsetting():
    """A shell export must not leak into the baseline. This is why the control names them all."""
    env = _env_for("off")
    for name in S_FLAGS:
        assert env[name] == "0", name


def test_the_on_arm_arms_every_s_flag():
    env = _env_for("on")
    for name in S_FLAGS:
        assert env[name] == "1", name


@pytest.mark.parametrize("arm", ["off", "on"])
def test_the_cd_flags_are_on_in_both_arms(arm):
    """THE ROUND'S PREMISE: S is measured against shipped #197 behaviour, not against pre-197."""
    env = _env_for(arm)
    for name in (
        "EURA_CD1_ACCESSORY_EARNED",
        "EURA_CD4_LOW_INFO_DEFAULT",
        "EURA_CD9_DENIM_BOTTOM",
    ):
        assert env[name] == "1", (arm, name)


@pytest.mark.parametrize("arm", ["off", "on"])
def test_the_phase_k_arm_is_production_defaults_in_both(arm):
    env = _env_for(arm)
    assert env["EURA_K1_FOCUSED_FIT"] == "1"
    assert env["EURA_K1_FIT_IN_READ"] == "0"
    assert env["EURA_K2_WEIGHTING"] == "baseline"


def test_the_two_arms_differ_only_by_the_s_flags():
    off, on = _env_for("off"), _env_for("on")
    differing = {k for k in set(off) | set(on) if off.get(k) != on.get(k)}
    assert differing == set(S_FLAGS), differing


def test_s_flags_are_read_from_the_production_module_not_restated():
    """A wave arming a flag name the code does not read produces a clean, believable zero."""
    from controller.s_flags import ALL as PRODUCTION_NAMES

    assert set(S_FLAGS) == set(PRODUCTION_NAMES)


# ---------------------------------------------------------------------------------------
# the manifest
# ---------------------------------------------------------------------------------------


def test_every_pinned_pack_matches_its_pin():
    """`_check_pins` runs before the plan print, on the FULL manifest, not the filtered plan."""
    assert _check_pins() == []


def test_no_two_cells_share_a_run_id():
    """A duplicate silently SKIPS on the resumability check rather than firing twice.

    This is why the five packs that are both fix packs and #197 regression packs appear once,
    at n=3, instead of twice.
    """
    ids = [f"{p}_{pe}_{a}_r{r}" for p, pe, a, r, _w in cells()]
    assert len(ids) == len(set(ids))


def test_doubt_dense_fit_is_on_the_arm_because_s6_cannot_be_falsified_without_it():
    """It is the only pack in the round with a real photo. Left out, S6's falsifier reads 0/0."""
    sighted = [c for c in cells() if c[0] == "doubt_dense_fit"]
    assert len(sighted) == 3, "n=3, on arm only"
    assert {c[2] for c in sighted} == {"on"}


def test_the_regression_packs_ride_the_on_arm_only():
    """Their off-arm control is the cdv3 archive, which costs no model calls."""
    regression = [c for c in cells() if "regression" in c[4]]
    assert regression, "the regression group must not be empty"
    assert {c[2] for c in regression} == {"on"}


def test_discovery_is_present_because_it_is_s3s_falsifier():
    """S3 suppresses asking. `discovery` is the pack whose turns are SUPPOSED to ask."""
    assert any(c[0] == "discovery" for c in cells())


def test_the_canary_is_a_real_manifest_cell():
    """A canary that is not in the plan proves nothing about the plan."""
    from harness.probes.state_wave import CANARY

    assert any(
        p == CANARY[0] and pe == CANARY[1] and a == CANARY[3]
        for p, pe, a, _r, _w in cells()
    )


def test_every_manifest_row_names_the_item_it_answers_for():
    """`cd_wave`'s fifth field is why a cell is in the wave. An unexplained cell is unreadable."""
    for pack, _persona, _reps, _arms, why in MANIFEST:
        assert why and len(why) > 15, pack


def test_arms_declares_exactly_two():
    assert set(ARMS) == {"off", "on"}
    assert ARMS["off"] == {}
