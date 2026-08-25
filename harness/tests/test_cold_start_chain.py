"""The path every TestFlight user walks, and the seam neither harness has crossed.

A tester arrives as a blank account and goes onboarding -> first coaching turn -> first
photo in one sitting. Both halves exist and are well covered SEPARATELY; nothing has ever
run them against each other, and `seed_args` says so in its own docstring — dropping the
rest of the seed "would be testing onboarding, which already has its own harness".

The failure these exist to prevent is not a crash. It is a chain that runs green and tests
nothing: `run_coach_loop` resets and then seeds, so an onboarded user handed to an ordinary
run gets everything onboarding wrote wiped and replaced by the persona fixture, producing a
perfectly readable scorecard about a condition that never happened.

Not run by CI — CI's pytest job is `working-directory: backend`. From the repo root:
    python -m pytest harness/tests/ -v
"""

from __future__ import annotations

import shlex
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from harness.remote_mcp import ssh_runner  # noqa: E402
from harness.remote_mcp.config import Config  # noqa: E402


@pytest.fixture
def cfg() -> Config:
    return Config(
        instance_id="i-test",
        region="us-east-1",
        ssh_key="/nowhere/key.cer",
        ssh_user="ubuntu",
        ssh_host="",
        drive_folder_id=None,
        remote_repo="/home/ubuntu/eura-repo",
        remote_venv="/home/ubuntu/eura-venv",
    )


@pytest.fixture
def captured(monkeypatch) -> list[str]:
    sent: list[str] = []
    monkeypatch.setattr(
        ssh_runner,
        "run_ssh",
        lambda cfg, host, cmd, timeout=60: sent.append(cmd) or "STARTED\n",
    )
    return sent


def _payload(remote_cmd: str) -> str:
    tokens = shlex.split(remote_cmd)
    return tokens[tokens.index("-lc") + 1]


# --- the two halves reach the same user -----------------------------------


def test_onboarding_and_coaching_run_against_ONE_user(cfg, captured):
    """The entire point. Two processes in two working directories, and the slug is the only
    thing that survives between them — different ids would silently test nothing."""
    ssh_runner.trigger_coach(cfg, "1.2.3.4", persona="smoke_jordan", onboarding=True)
    payload = _payload(captured[0])

    onboarding_slug = payload.split("--user-slug ")[1].split()[0]
    coach_user = payload.split("--user-id ")[1].split()[0]
    assert onboarding_slug == coach_user, (
        "onboarding filled one user and coaching read another"
    )


def test_the_shared_identity_is_a_test_slug(cfg, captured):
    """Both guards check the PREFIX, not the uuid — the MCP refuses a non-test_ slug to protect
    real users, and coach_loop refuses one too. A harness identity has to satisfy both."""
    ssh_runner.trigger_coach(cfg, "1.2.3.4", persona="smoke_jordan", onboarding=True)
    slug = _payload(captured[0]).split("--user-slug ")[1].split()[0]
    assert slug.startswith("test_"), f"{slug} would be refused by the MCP's own guard"


def test_two_runs_do_not_share_a_user(cfg, captured):
    """A cold start is only cold once. Reusing a slug would hand the second run a user the
    first one already onboarded, which is the warm case wearing the cold case's label."""
    ssh_runner.trigger_coach(cfg, "1.2.3.4", onboarding=True)
    ssh_runner.trigger_coach(cfg, "1.2.3.4", onboarding=True)
    slugs = [_payload(c).split("--user-slug ")[1].split()[0] for c in captured]
    assert slugs[0] != slugs[1]


# --- the coaching half must not overwrite what onboarding produced --------


def test_the_coaching_half_is_told_not_to_seed(cfg, captured):
    """Without --onboarded the loop resets and seeds, wiping onboarding's work and replacing
    it with the fixture. The run would go green and mean nothing."""
    ssh_runner.trigger_coach(cfg, "1.2.3.4", onboarding=True)
    assert "--onboarded" in _payload(captured[0])


def test_cold_is_not_passed_on_an_onboarded_run(cfg, captured):
    """`--cold` describes a SEED, and this path seeds nothing. Passing both would label the
    artifact with a condition that did not happen."""
    ssh_runner.trigger_coach(cfg, "1.2.3.4", cold=True, onboarding=True)
    assert "--cold" not in _payload(captured[0])


def test_the_handle_says_which_condition_ran(cfg, captured):
    """Three seeding modes now exist, and a handle that cannot tell them apart makes two
    artifacts indistinguishable.

    Uses the `captured` fixture rather than assigning ssh_runner.run_ssh directly: the first
    draft of this test did the latter and left the stub installed for the whole session, which
    took out four unrelated tests in test_ec2_readiness. A test that mutates module state
    without monkeypatch does not fail alone.
    """
    handle = ssh_runner.trigger_coach(cfg, "1.2.3.4", onboarding=True)
    assert handle["closet"] == "onboarded"
    assert "onboarded" in handle["run_id"]


# --- ordering and failure behaviour ---------------------------------------


def test_onboarding_runs_first_and_gates_the_coaching(cfg, captured):
    """Chained with && on purpose, unlike the publish: coaching a user onboarding failed to
    fill produces a scorecard about nothing, and reading it is worse than having none."""
    ssh_runner.trigger_coach(cfg, "1.2.3.4", onboarding=True)
    payload = _payload(captured[0])

    onboarding_at = payload.index("scripts.onboarding_drive")
    coach_at = payload.index("harness.coach_drive")
    assert onboarding_at < coach_at
    assert "&&" in payload[onboarding_at:coach_at], (
        "a failed onboarding must not reach the coach"
    )


def test_the_log_still_publishes_even_if_the_chain_dies(cfg, captured):
    """The publish stays on `;`. A failed chain's log is the only artifact it leaves."""
    ssh_runner.trigger_coach(cfg, "1.2.3.4", onboarding=True)
    payload = _payload(captured[0])
    assert " ; " in payload[payload.index("harness.publish") - 40 :]


def test_an_ordinary_run_is_untouched(cfg, captured):
    """The flag is additive — the default path must not grow an onboarding step."""
    ssh_runner.trigger_coach(cfg, "1.2.3.4", persona="smoke_jordan", cold=True)
    payload = _payload(captured[0])
    assert "onboarding_drive" not in payload
    assert "--onboarded" not in payload
    assert "--cold" in payload


# --- the scorecard must not describe a condition that did not happen -------


def _card(onboarded: bool, cold: bool = False):
    """A minimal run with one graded turn — enough to exercise the labelling."""
    from types import SimpleNamespace

    from harness.coach_scorecard import score_coach_run

    turn = SimpleNamespace(
        n=1,
        eura="wear the navy knit",
        build_loop={"proposed_items": ["knit"]},
        error=None,
    )
    run = SimpleNamespace(
        persona_id="smoke_jordan", cold=cold, turns=[turn], notes=[], errors=[]
    )
    return score_coach_run(
        run, owns=["a", "b", "c", "d", "e"], onboarded=onboarded
    ).to_dict()


def test_an_onboarded_run_is_not_labelled_warm():
    """The first live chain reported closet "warm" for a run that was neither. A label naming a
    condition that did not happen makes two artifacts indistinguishable."""
    assert _card(onboarded=True)["closet"] == "onboarded"


def test_substitution_is_blank_not_zero_when_there_is_no_ground_truth():
    """0.0 reads as "she failed to use his wardrobe". What happened is that there was no wardrobe
    and nothing to measure against — the 5 owned_items in the first live run came from the persona
    FIXTURE, which the onboarded user does not have."""
    card = _card(onboarded=True)
    assert card["substitution_rate"] is None
    assert card["owned_items"] == 0


def test_the_artifact_says_why_the_number_is_missing():
    """A blank with no explanation is its own puzzle."""
    assert any("unmeasurable" in n for n in _card(onboarded=True)["notes"])


def test_cold_and_warm_runs_still_report_a_number():
    """The suppression is scoped to the mode that has no ground truth — it must not blank the two
    conditions that do."""
    for cold in (True, False):
        card = _card(onboarded=False, cold=cold)
        assert card["substitution_rate"] is not None
        assert card["owned_items"] == 5
        assert card["closet"] == ("cold" if cold else "warm")


def test_the_rendered_text_does_not_claim_a_wardrobe_he_lacks():
    """The JSON was fixed and the rendered line was not: the first corrected live run still
    printed "substituted 2/5 of his wardrobe (n/a)" while to_dict reported owned_items 0. The
    number a human reads is the one that gets quoted in a report."""
    from types import SimpleNamespace

    from harness.coach_scorecard import score_coach_run

    turn = SimpleNamespace(
        n=1, eura="wear the boots", build_loop={"proposed_items": ["boots"]}, error=None
    )
    run = SimpleNamespace(
        persona_id="smoke_jordan", cold=False, turns=[turn], notes=[], errors=[]
    )
    out = score_coach_run(run, owns=["a", "b", "c", "d", "e"], onboarded=True).render()

    assert "of his wardrobe" not in out, (
        "the render claimed a wardrobe this user does not have"
    )
    assert "unknown on this run" in out
