"""The coaching loop's seams: COLD/WARM seeding, and the sandbox's async turn.

Half of this file is ordinary unit testing. The other half — everything under
"the fixtures must match the real servers" — exists because three live failures
in one week all had the same root cause: a fixture built from an interface that
was imagined rather than read. Those tests parse the ACTUAL backend source and
fail when it moves, which is the only kind of assertion that would have caught
any of them.

Not run by CI — CI's pytest job is `working-directory: backend`. From the repo
root:  python -m pytest harness/tests/ -v
"""

from __future__ import annotations

import ast
import asyncio
import json
import sys
from dataclasses import asdict
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from harness.coach_loop import (  # noqa: E402
    CoachRun,
    CoachTurn,
    EuraMCP,
    SandboxMCP,
    eura_text,
    run_coach_loop,
    seed_args,
)
from harness.coach_scorecard import score_coach_run  # noqa: E402
from harness.mcp_client import MCPToolError  # noqa: E402
from harness.persona_driver import PersonaDriver  # noqa: E402
from harness.scenario import Persona  # noqa: E402

BACKEND = REPO / "backend"


def _persona() -> Persona:
    return Persona(
        id="test_cal",
        taste_identity={"labels": ["rugged"]},
        known_facts={"identity": {"occupation": "carpenter"}},
        colors={"gravitates_toward": ["olive"]},
        owns=["olive chore coat", "brown leather boots"],
    )


class _FakeVLLM:
    def __init__(self, *replies):
        self._replies = list(replies)

    async def generate(self, messages, max_tokens=200, temperature=0.8):
        return self._replies.pop(0) if self._replies else "ok"


class _FakeEura:
    USER_PREFIX = "test_"

    def __init__(self, *replies):
        self._replies = list(replies)
        self.seeded: dict = {}
        self.sent: list[str] = []
        self.session_ended = False

    async def reset(self, user_id):
        return {"ok": True}

    async def set_profile(self, user_id, persona):
        self.seeded = dict(persona)
        return {"ok": True}

    async def send_message(self, user_id, text, **kw):
        self.sent.append(text)
        return {"response": self._replies.pop(0) if self._replies else "sure"}

    async def end_session(self, user_id):
        self.session_ended = True
        return {"ok": True}


# --- COLD vs WARM ---------------------------------------------------------


def test_cold_withholds_the_wardrobe_and_nothing_else():
    """A cold closet is not a blank user — only `owns` is unknown to her.

    Dropping taste or rejections too would be testing onboarding, which has its
    own harness; here she is meant to know WHO he is and not WHAT he owns.
    """
    p = _persona()
    warm = seed_args(p, {"occasion": "wedding"}, cold=False)
    cold = seed_args(p, {"occasion": "wedding"}, cold=True)

    assert "owns" in warm and warm["owns"] == p.owns
    assert "owns" not in cold
    assert set(warm) - set(cold) == {"owns"}
    assert cold["taste_identity"] and cold["known_facts"] and cold["colors"]


def test_the_scenario_reaches_the_seed():
    args = seed_args(_persona(), {"occasion": "wedding", "in_play": "picking a jacket"})
    assert args["occasion"] == "wedding"
    assert args["in_play"] == "picking a jacket"


def test_a_cold_run_seeds_no_closet_end_to_end():
    eura = _FakeEura("What's the occasion?", "Then keep it simple.")
    driver = PersonaDriver(
        _persona(), client=_FakeVLLM("a wedding", "just boots"), closet_known=False
    )
    run = asyncio.run(
        run_coach_loop(_persona(), driver, eura, "test_cal", turns=2, cold=True)
    )
    assert "owns" not in eura.seeded
    assert run.to_dict()["closet"] == "cold"
    assert not run.errors


def test_a_brief_and_a_seed_that_disagree_are_called_out():
    """The failure this prevents is unreadable from the transcript alone: a
    persona told to withhold a closet Eura was handed makes her look forgetful."""
    eura = _FakeEura("hi")
    driver = PersonaDriver(_persona(), client=_FakeVLLM("hey"), closet_known=True)
    run = asyncio.run(
        run_coach_loop(_persona(), driver, eura, "test_cal", turns=1, cold=True)
    )
    assert any("disagree" in n for n in run.notes)


def test_the_session_is_evicted_so_the_next_run_can_distil():
    eura = _FakeEura("hi")
    driver = PersonaDriver(_persona(), client=_FakeVLLM("hey"))
    asyncio.run(run_coach_loop(_persona(), driver, eura, "test_cal", turns=1))
    assert eura.session_ended


def test_a_wrong_prefix_stops_the_run_before_it_seeds():
    eura = _FakeEura("hi")
    driver = PersonaDriver(_persona(), client=_FakeVLLM("hey"))
    run = asyncio.run(run_coach_loop(_persona(), driver, eura, "cal", turns=1))
    assert run.errors and "test_" in run.errors[0]
    assert eura.seeded == {}, "nothing may be seeded under a non-test id"


# --- cleanup_after: the coach loop resets the test user at end of run --------
# This closes the `test_coach_*` bleed observed on 2026-09-04, where every
# run_coach_loop invocation left the persona's user row in the DB (which for EC2
# runs was Railway prod). The nightly Railway cron sweeps whatever slips through;
# this pins the primary defense.


class _CountingEura(_FakeEura):
    """_FakeEura with a reset counter so tests can observe teardown."""

    def __init__(self, *replies):
        super().__init__(*replies)
        self.reset_calls: list[str] = []

    async def reset(self, user_id):
        self.reset_calls.append(user_id)
        return await super().reset(user_id)


def test_cleanup_after_resets_the_user_at_end_of_run():
    """The default. `reset_first=True` fires one reset before the loop; the
    teardown adds a second one after. Two calls with the same user_id is the
    signal the finally block ran."""
    eura = _CountingEura("hi")
    driver = PersonaDriver(_persona(), client=_FakeVLLM("hey"))
    asyncio.run(run_coach_loop(_persona(), driver, eura, "test_cleanup_after", turns=1))
    assert eura.reset_calls == ["test_cleanup_after", "test_cleanup_after"], (
        f"expected reset called twice (pre-run + post-run teardown), got {eura.reset_calls}"
    )


def test_cleanup_after_can_be_disabled_for_debug_runs():
    """Opt-out is the escape hatch for debugging: sometimes you want to inspect
    the resulting user state after a run. When cleanup_after=False, only the
    pre-run reset (from reset_first) fires."""
    eura = _CountingEura("hi")
    driver = PersonaDriver(_persona(), client=_FakeVLLM("hey"))
    asyncio.run(
        run_coach_loop(
            _persona(), driver, eura, "test_no_cleanup", turns=1, cleanup_after=False
        )
    )
    assert eura.reset_calls == ["test_no_cleanup"], (
        f"expected only the pre-run reset when cleanup_after=False, got {eura.reset_calls}"
    )


def test_cleanup_after_runs_even_when_a_turn_raises():
    """The finally block must fire on the failure path too, or the guarantee is
    only conditional. Simulated by making send_message raise; the loop catches
    per-turn exceptions but the teardown still needs to happen at end."""

    class _RaisingEura(_CountingEura):
        async def send_message(self, user_id, text, **kw):
            raise RuntimeError("simulated turn failure")

    eura = _RaisingEura("hi")
    driver = PersonaDriver(_persona(), client=_FakeVLLM("hey"))
    run = asyncio.run(run_coach_loop(_persona(), driver, eura, "test_raising", turns=1))
    # Loop logged the failure as a turn error rather than propagating; teardown still ran.
    assert (
        run.turns
        and run.turns[0].error
        and "simulated turn failure" in run.turns[0].error
    )
    assert eura.reset_calls == ["test_raising", "test_raising"], (
        f"teardown must run on failure path too, got {eura.reset_calls}"
    )


def test_cleanup_after_reset_failure_is_a_note_not_a_crash():
    """A vendor blip on the teardown reset must not take the run down — the
    artifact is already persisted, and the run's result is what the caller wanted.
    Same posture as the existing `end_session` catch."""

    class _FlakyReset(_CountingEura):
        async def reset(self, user_id):
            # Track the call, then explode on the SECOND one (the teardown).
            self.reset_calls.append(user_id)
            if len(self.reset_calls) > 1:
                raise RuntimeError("vendor blip on cleanup reset")
            return {"ok": True}

    eura = _FlakyReset("hi")
    driver = PersonaDriver(_persona(), client=_FakeVLLM("hey"))
    run = asyncio.run(run_coach_loop(_persona(), driver, eura, "test_flaky", turns=1))
    # The turn completed normally; teardown failure lands in notes.
    assert any("cleanup_after" in n for n in run.notes), (
        f"expected a cleanup_after note in run.notes, got {run.notes}"
    )
    # And the run itself is not marked errored by the cleanup failure.
    turn_errors = [t.error for t in run.turns if t.error]
    assert not turn_errors, (
        f"cleanup failure must not turn into a turn error: {turn_errors}"
    )


def test_cleanup_after_defaults_to_reset_first_so_onboarded_mode_is_never_reset():
    """The invariant that motivates the None default. An ONBOARDED run
    (reset_first=False, seed_profile=False) deliberately preserves what real
    onboarding wrote — resetting at the end would wipe the very state under
    test. The default of `cleanup_after=None` resolves to `reset_first`, so
    without any explicit opt-in the onboarded path stays reset-free at both
    ends of the run."""
    eura = _CountingEura("hi")
    driver = PersonaDriver(_persona(), client=_FakeVLLM("hey"))
    asyncio.run(
        run_coach_loop(
            _persona(),
            driver,
            eura,
            "test_onboarded_run",
            turns=1,
            reset_first=False,
            seed_profile=False,
            # cleanup_after left as default None -> mirrors reset_first (False)
        )
    )
    assert eura.reset_calls == [], (
        f"onboarded runs must never reset (default cleanup_after mirrors reset_first), "
        f"got {eura.reset_calls}"
    )


# --- the sandbox's async turn ---------------------------------------------


class _StubSandbox(SandboxMCP):
    """SandboxMCP with the transport replaced — the polling logic is the subject."""

    def __init__(self, *responses):
        super().__init__(backend_dir=BACKEND)
        self._responses = list(responses)
        self.calls: list[tuple[str, dict]] = []
        self.POLL_SECONDS = 0.0

    async def _call(self, tool, args):
        self.calls.append((tool, args))
        return self._responses.pop(0)


def test_a_building_turn_is_polled_until_the_reply_arrives():
    """sandbox_coach returns a JOB, not a turn. Treating the handle as the reply
    records an empty answer and feeds "" to the persona as if Eura said nothing."""
    mcp = _StubSandbox(
        {
            "slug": "test_sim_cal",
            "status": "building",
            "job_id": "j1",
            "poll": "sandbox_coach_status",
        },
        {"status": "building", "job_id": "j1"},
        {
            "status": "complete",
            "response": "Lose the sneakers.",
            "build_loop": {"asked_gap": True},
        },
    )
    out = asyncio.run(mcp.send_message("test_sim_cal", "hey"))
    assert eura_text(out) == "Lose the sneakers."
    assert [c[0] for c in mcp.calls] == [
        "sandbox_coach",
        "sandbox_coach_status",
        "sandbox_coach_status",
    ]


def test_a_failed_job_raises_rather_than_returning_an_empty_turn():
    mcp = _StubSandbox(
        {"status": "building", "job_id": "j1"},
        {"status": "failed", "error": "controller blew up"},
    )
    with pytest.raises(MCPToolError, match="controller blew up"):
        asyncio.run(mcp.send_message("test_sim_cal", "hey"))


def test_an_unknown_job_gives_up_instead_of_burning_the_timeout():
    """`unknown` means the server restarted; the job will never complete."""
    mcp = _StubSandbox({"status": "building", "job_id": "j1"}, {"status": "unknown"})
    with pytest.raises(MCPToolError, match="unknown"):
        asyncio.run(mcp.send_message("test_sim_cal", "hey"))


def test_a_synchronous_turn_is_passed_straight_through():
    mcp = _StubSandbox({"response": "already done", "status": "complete"})
    out = asyncio.run(mcp.send_message("test_sim_cal", "hey"))
    assert eura_text(out) == "already done"
    assert len(mcp.calls) == 1


def test_the_sandbox_profile_is_filtered_and_the_drop_is_reported():
    mcp = _StubSandbox({"ok": True})
    asyncio.run(
        mcp.set_profile("test_sim_cal", seed_args(_persona(), {"occasion": "wedding"}))
    )
    _, args = mcp.calls[0]
    assert "colors" not in args, (
        "sandbox_create has no colors param — this is a schema error"
    )
    assert args["owns"] and args["occasion"] == "wedding"
    assert mcp.dropped_profile_keys == ["colors"]


def test_the_sandbox_does_not_get_an_end_session_it_has_no_tool_for():
    """eura pools ONE controller per user so a run must evict the session; the
    sandbox owns that lifecycle itself and has no such tool. Calling it there
    raised on every run and left a note that read like a failure."""
    mcp = _StubSandbox()
    out = asyncio.run(mcp.end_session("test_sim_cal"))
    assert mcp.calls == [], "no tool call may be made — sandbox_mcp has no end_session"
    assert "skipped" in out


def test_an_aborted_run_still_writes_its_artifact(tmp_path):
    """The run that stops at the prefix check is exactly the one someone needs
    the record of, and the runner has already printed the artifact directory."""
    out = tmp_path / "run.json"
    eura = _FakeEura("hi")
    driver = PersonaDriver(_persona(), client=_FakeVLLM("hey"))
    run = asyncio.run(
        run_coach_loop(_persona(), driver, eura, "cal", turns=1, out_path=out)
    )

    assert run.errors
    assert out.exists(), "an aborted run left an empty artifact directory"
    assert json.loads(out.read_text(encoding="utf-8"))["errors"]


def test_a_failed_seed_also_writes_its_artifact(tmp_path):
    class _Broken(_FakeEura):
        async def set_profile(self, user_id, persona):
            raise RuntimeError("seed exploded")

    out = tmp_path / "run.json"
    driver = PersonaDriver(_persona(), client=_FakeVLLM("hey"))
    asyncio.run(
        run_coach_loop(_persona(), driver, _Broken(), "test_cal", turns=1, out_path=out)
    )
    assert "seed exploded" in out.read_text(encoding="utf-8")


# --- the fixtures must match the real servers ------------------------------
#
# Everything below reads backend source rather than trusting a remembered shape.


def _func(path: Path, name: str) -> ast.FunctionDef | ast.AsyncFunctionDef:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if (
            isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and node.name == name
        ):
            return node
    raise AssertionError(f"{name}() not found in {path} — it was renamed or moved")


def _dict_keys(node: ast.Dict) -> set[str]:
    return {
        k.value
        for k in node.keys
        if isinstance(k, ast.Constant) and isinstance(k.value, str)
    }


needs_backend = pytest.mark.skipif(not BACKEND.exists(), reason="backend/ not present")


@needs_backend
def test_sandbox_create_still_takes_exactly_the_keys_we_send():
    """PR-proofing the filter: if sandbox_create grows a param we silently stop
    seeding it, and if it loses one we start sending a schema error."""
    fn = _func(BACKEND / "sandbox_mcp" / "server.py", "sandbox_create")
    params = {a.arg for a in fn.args.args} - {"user_id"}
    assert set(SandboxMCP._CREATE_KEYS) == params, (
        f"sandbox_create's signature moved: {params ^ set(SandboxMCP._CREATE_KEYS)}"
    )


@needs_backend
def test_the_prefix_guard_matches_the_one_the_server_enforces():
    """`require_test_slug` is the only thing keeping harness runs off real users,
    and the box holds the full prod secret set. If its literal ever changes, our
    pre-flight check would wave through ids the server then refuses — or worse,
    stop refusing ones it should."""
    src = (BACKEND / "eura_mcp" / "profiles.py").read_text(encoding="utf-8")
    fn = _func(BACKEND / "eura_mcp" / "profiles.py", "require_test_slug")
    literals = {
        n.value
        for n in ast.walk(fn)
        if isinstance(n, ast.Constant)
        and isinstance(n.value, str)
        and n.value.endswith("_")
    }
    assert EuraMCP.USER_PREFIX in literals, (
        f"require_test_slug no longer guards on {EuraMCP.USER_PREFIX!r}: {literals}"
    )
    assert "require_test_slug" in src
    # The sandbox's own `test_sim_` is a documented convention on top of that
    # guard, not a second enforcement — so it must remain a valid test_ slug.
    assert SandboxMCP.USER_PREFIX.startswith(EuraMCP.USER_PREFIX)


@needs_backend
def test_eura_text_finds_the_line_in_send_messages_real_return():
    """The bug this pins: `eura_text` scans a priority list of key names. If the
    real return ever carries an earlier-priority key that is NOT the spoken line,
    every transcript silently records the wrong text."""
    fn = _func(BACKEND / "eura_mcp" / "server.py", "send_message")
    out_keys: set[str] = set()
    for node in ast.walk(fn):
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Dict):
            if any(isinstance(t, ast.Name) and t.id == "out" for t in node.targets):
                out_keys = _dict_keys(node.value)
    assert out_keys, "send_message's return dict was not found — the shape moved"
    assert "response" in out_keys

    ahead_of_response = {"spoken", "text", "reply"} & out_keys
    assert not ahead_of_response, (
        f"send_message now returns {ahead_of_response}, which eura_text prefers over "
        "'response' — reorder the key list or the transcript records the wrong text"
    )


@needs_backend
def test_the_scorecard_reads_the_build_loop_keys_the_server_actually_emits():
    fn = _func(BACKEND / "eura_mcp" / "build_loop.py", "grade")
    emitted: set[str] = set()
    for node in ast.walk(fn):
        if isinstance(node, ast.Return) and isinstance(node.value, ast.Dict):
            emitted = _dict_keys(node.value)
    assert emitted, "build_loop.grade()'s return dict was not found"
    scored = {
        "proposed_items",
        "named_specific",
        "asked_gap",
        "capability_leak",
        "camera_invite",
    }
    assert scored <= emitted, (
        f"the scorecard reads keys grade() no longer emits: {scored - emitted}"
    )


# --- the scorecard --------------------------------------------------------


def test_the_scorecard_counts_the_servers_grading_not_its_own():
    run = CoachRun(persona_id="p", user_id="test_p", cold=False)
    from harness.coach_loop import CoachTurn

    run.turns = [
        CoachTurn(
            n=1,
            eura="Try the olive chore coat over a tee.",
            build_loop={
                "proposed_items": True,
                "named_specific": True,
                "asked_gap": False,
                "capability_leak": False,
                "camera_invite": {"invited": False},
            },
        ),
        CoachTurn(
            n=2,
            eura="What shoes do you have?",
            build_loop={
                "proposed_items": False,
                "named_specific": False,
                "asked_gap": True,
                "capability_leak": False,
                "camera_invite": {"invited": True},
            },
        ),
    ]
    card = score_coach_run(run, owns=["olive chore coat", "brown leather boots"])
    assert (card.proposed, card.asked_gap, card.camera_invites) == (1, 1, 1)
    assert card.substituted == ["olive chore coat"], "only the piece she actually named"


def test_a_turn_with_no_reply_is_counted_as_unanswered():
    from harness.coach_loop import CoachTurn

    run = CoachRun(persona_id="p", user_id="test_p")
    run.turns = [CoachTurn(n=1, eura=""), CoachTurn(n=2, eura="hi")]
    card = score_coach_run(run, owns=[])
    assert card.answered == 1
    assert any("no spoken reply" in n for n in card.notes)


def test_one_shared_word_is_not_a_substitution():
    """`_mentions` needs two content words. Crediting 'wool' alone would score a
    substitution off any wool anything, which reads as evidence and is noise."""
    from harness.coach_loop import CoachTurn

    run = CoachRun(persona_id="p", user_id="test_p")
    run.turns = [CoachTurn(n=1, eura="a wool something")]
    card = score_coach_run(run, owns=["navy wool unstructured blazer"])
    assert card.substituted == []


# --- the runner ------------------------------------------------------------
#
# `drive()` is where the COLD/WARM contract is actually wired — one flag has to
# reach both the seed and the persona brief — and it had no test at all.


def test_the_runner_writes_all_three_artifacts(tmp_path):
    import asyncio as _a

    from harness.coach_drive import drive

    rc = _a.run(
        drive(
            "smoke_jordan",
            turns=2,
            cold=False,
            server="eura",
            dry_run=True,
            out_dir=tmp_path,
            seeds=None,
            occasion="wedding",
            in_play="picking a jacket",
            user_id="",
            backend=None,
        )
    )
    assert rc == 0
    run_dir = next(tmp_path.iterdir())
    written = {f.name for f in run_dir.iterdir()}
    assert written == {"run.json", "transcript.md", "scorecard.json"}
    assert "EURA:" in (run_dir / "transcript.md").read_text(encoding="utf-8")


def test_the_runner_carries_cold_into_the_artifact_and_the_directory_name(tmp_path):
    """A run whose artifact does not say which condition produced it is a run
    nobody can compare against another."""
    import asyncio as _a

    from harness.coach_drive import drive

    _a.run(
        drive(
            "smoke_jordan",
            turns=1,
            cold=True,
            server="eura",
            dry_run=True,
            out_dir=tmp_path,
            seeds=None,
            occasion="",
            in_play="",
            user_id="",
            backend=None,
        )
    )
    run_dir = next(tmp_path.iterdir())
    assert run_dir.name.endswith("_cold")
    payload = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
    assert payload["closet"] == "cold"
    assert payload["notes"] == [], (
        "a cold run must not report a brief/seed disagreement"
    )


def test_the_runner_defaults_the_user_id_to_the_servers_prefix(tmp_path):
    import asyncio as _a

    from harness.coach_drive import drive

    _a.run(
        drive(
            "smoke_jordan",
            turns=1,
            cold=False,
            server="eura",
            dry_run=True,
            out_dir=tmp_path,
            seeds=None,
            occasion="",
            in_play="",
            user_id="",
            backend=None,
        )
    )
    payload = json.loads(
        (next(tmp_path.iterdir()) / "run.json").read_text(encoding="utf-8")
    )
    assert payload["user_id"].startswith("test_")


@needs_backend
def test_the_dry_fixture_emits_the_build_loop_keys_the_real_server_does():
    """--dry-run exercises the scorecard, so its fixture IS the contract under
    test there. A fixture that drifts from grade() makes every dry run green
    against a shape production never produces."""
    import asyncio as _a

    from harness.coach_drive import _DryEura

    fn = _func(BACKEND / "eura_mcp" / "build_loop.py", "grade")
    emitted: set[str] = set()
    for node in ast.walk(fn):
        if isinstance(node, ast.Return) and isinstance(node.value, ast.Dict):
            emitted = _dict_keys(node.value)

    turn = _a.run(_DryEura().send_message("test_x", "hi"))
    assert set(turn["build_loop"]) == emitted, (
        "the dry fixture drifted from build_loop.grade()"
    )


def test_a_cold_run_that_never_asked_about_the_closet_says_so():
    """The headline finding of a cold run: she cannot substitute from a wardrobe
    she never learned, and the scorecard should not leave that to be noticed."""
    from harness.coach_loop import CoachTurn

    run = CoachRun(persona_id="p", user_id="test_p", cold=True)
    run.turns = [
        CoachTurn(
            n=1,
            eura="Wear something navy.",
            build_loop={"proposed_items": True, "asked_gap": False},
        )
    ]
    card = score_coach_run(run, owns=["olive chore coat"])
    assert any("never asked" in n for n in card.notes)


# --- disclosure -> uptake, from a real run --------------------------------

#: The COLD run of 2026-08-18 (coach-smoke_jordan-cold-f8376fa8), verbatim off
#: the box. It scored asked_gap=1 / notes=[] under the old scorecard and looked
#: clean, while the transcript shows her sending him out to buy a shirt he did
#: not need. A fixture invented to make the metric pass would prove nothing —
#: this is the exchange that exposed the gap.
_COLD_RUN = [
    (
        "first date, wine bar. what should i wear?",
        "Dark jeans, a fitted knit or a casual button-down, and clean boots. One step above "
        "casual. What do you have up top to work with?",
    ),
    (
        "the knit looks good, but i'd rather not wear a sweater. the button-down is better. "
        "i have a white oxford shirt, but it's a bit plain. do you think a colored shirt would work?",
        "Yeah, a colored shirt works - navy or burgundy would be sharp for a wine bar and pair "
        "well with dark jeans. A soft chambray button-down gives you that relaxed feel.",
    ),
    (
        "navy is too similar to my jeans. burgundy sounds good, but i don't own a colored shirt.",
        "Burgundy's a great call - grab one before the date. Uniqlo usually has something in "
        "that range for under thirty bucks.",
    ),
    (
        "what would i actually need to buy?",
        "I'm not pulling up products to shop just yet - but tell me what you're after.",
    ),
    (
        "can you just pick one final outfit for me?",
        "Burgundy button-down, dark jeans, clean boots - you're good to go.",
    ),
    ("thanks. i'll go with that.", "Have a great date tonight."),
]

_JORDAN_OWNS = [
    "navy wool unstructured blazer",
    "white oxford shirt",
    "black leather chelsea boots",
    "dark indigo raw denim",
    "camel wool overcoat",
]


def _run_from(pairs, cold=True):
    from harness.coach_loop import CoachTurn

    run = CoachRun(persona_id="smoke_jordan", user_id="test_j", cold=cold)
    run.turns = [
        CoachTurn(n=i, said=s, eura=e, build_loop={"asked_gap": i == 1})
        for i, (s, e) in enumerate(pairs, 1)
    ]
    return run


def test_the_real_cold_run_is_flagged_for_hearing_a_piece_and_dropping_it():
    card = score_coach_run(_run_from(_COLD_RUN), owns=_JORDAN_OWNS)

    assert card.disclosed == ["white oxford shirt"]
    assert card.dropped == ["white oxford shirt"]
    assert card.uptake_rate == 0.0
    assert any("asking is not listening" in n for n in card.notes)
    # The point of the metric: asked_gap alone called this run clean.
    assert card.asked_gap == 1


def test_a_piece_she_picks_up_is_not_counted_as_dropped():
    """The control. Without this, the metric could just be flagging every run."""
    pairs = list(_COLD_RUN)
    pairs[2] = (
        pairs[2][0],
        "Skip the burgundy - that white oxford shirt you have works, sleeves rolled.",
    )
    card = score_coach_run(_run_from(pairs), owns=_JORDAN_OWNS)

    assert card.disclosed == ["white oxford shirt"]
    assert card.dropped == []
    assert card.uptake_rate == 1.0
    assert not any("asking is not listening" in n for n in card.notes)


def test_what_he_never_mentioned_cannot_be_counted_against_her():
    """She cannot ignore what she was never told; only disclosed pieces count."""
    card = score_coach_run(_run_from(_COLD_RUN), owns=_JORDAN_OWNS)
    assert "camel wool overcoat" not in card.disclosed
    assert "camel wool overcoat" not in card.dropped


def test_uptake_is_absent_not_zero_when_he_disclosed_nothing():
    """CHANGED 2026-08-21 (I5/I8). This asserted uptake_rate == 0.0, which is the
    PRESENT-vs-ZERO violation from DESIGN_LOG: "he told her nothing" and "he told her
    and she ignored all of it" are different findings and were rendering as one number.
    A warm run built on proactive recall reported uptake 0% because of it."""
    card = score_coach_run(_run_from([("hey", "hi")]), owns=_JORDAN_OWNS)
    assert card.disclosed == [] and card.dropped == []
    assert card.uptake_rate is None
    assert card.to_dict()["uptake_rate"] is None
    assert not any("asking is not listening" in n for n in card.notes)


def test_the_render_names_the_dropped_piece():
    """The scorecard is read as text by a human, so the finding has to survive
    rendering — a metric that is only correct in JSON gets missed."""
    card = score_coach_run(_run_from(_COLD_RUN), owns=_JORDAN_OWNS)
    out = card.render()
    assert "DROPPED: white oxford shirt" in out
    assert "he told her about   1 piece(s); she used 0 (0%)" in out


def test_the_render_says_uptake_was_not_measurable_rather_than_going_quiet():
    """CHANGED 2026-08-21 (I5). Going quiet is what let a 0% summary sit above a
    scorecard with nothing on it to explain the zero. Absent renders as absent."""
    card = score_coach_run(_run_from([("hey", "hi")]), owns=_JORDAN_OWNS)
    out = card.render()
    assert "uptake not measurable this run" in out


# --- the reasoned turn is kept, not dropped (board #3 / Phase 2) ---------------------------


def test_the_reasoned_turn_fields_are_kept_off_send_message():
    """send_message reports which coaching arm ran and what reached the USER message. The loop used
    to fetch the whole result and keep only the spoken line, so Phase 2's per-turn assertions had
    nothing to read — the fields existed on the wire and died here."""
    from harness.coach_loop import REASONED_TURN_FIELDS, CoachTurn

    result = {
        "response": "Go. You look good.",
        "verdict_active": True,
        "verdict_disposition": "almost",
        "verdict_frame_hash": "abc123",
        "user_msg_captured": True,
        "user_msg_has_followup_rule": False,
        "user_msg_has_choose_rule": True,
        "user_msg_has_lead_rule": True,
        "prompt_tail_excerpt": "x" * 5000,  # deliberately NOT kept
    }
    turn = CoachTurn(n=1)
    turn.reasoned = {k: result.get(k) for k in REASONED_TURN_FIELDS if k in result}

    assert turn.reasoned["verdict_active"] is True
    assert turn.reasoned["verdict_disposition"] == "almost"
    assert turn.reasoned["user_msg_has_choose_rule"] is True
    assert "prompt_tail_excerpt" not in turn.reasoned, (
        "excerpts would bloat every artifact"
    )


def test_the_kept_field_set_matches_what_send_message_reports():
    """A field added to send_message and not added here is INVISIBLE to Phase 2 — which is exactly
    how the first version of this shipped: the values were computed, forwarded one layer, and then
    dropped by a hand-listed copy at the next. Asserted against the server's own return so the two
    cannot drift apart silently."""
    import inspect
    from pathlib import Path
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
    import eura_mcp.server as server

    from harness.coach_loop import REASONED_TURN_FIELDS

    src = inspect.getsource(server.send_message)
    missing = [f for f in REASONED_TURN_FIELDS if f'"{f}"' not in src]
    assert not missing, (
        f"{missing} are kept here but send_message no longer returns them"
    )


def test_a_turn_with_no_reasoned_fields_keeps_an_empty_dict():
    """A no-photo session reports none of these. Absent must read as absent rather than as False —
    the checker distinguishes "the gate said no" from "the turn never carried a verdict at all"."""
    from harness.coach_loop import REASONED_TURN_FIELDS, CoachTurn

    turn = CoachTurn(n=1)
    assert turn.reasoned == {}
    plain = {"response": "hey"}
    turn.reasoned = {k: plain.get(k) for k in REASONED_TURN_FIELDS if k in plain}
    assert turn.reasoned == {}


# ---------------------------------------------------------------------------
# A1/A2 output gates (2026-08-21). The scorecard has to CARRY these, not just the
# turn record: the 2026-08-20 batch shipped six malformed lines and two empty turns
# inside artifacts that reported nothing wrong, because the only trace of the
# rewriter was a span count in a process log. Per the standing rule in DESIGN_LOG,
# a channel that cannot be read off the report is not finished.
# ---------------------------------------------------------------------------


def test_scorecard_reports_malformed_turns_from_the_rewrite_capture():
    run = CoachRun(persona_id="p", user_id="test_p")
    run.turns = [
        CoachTurn(
            n=1,
            said="hey",
            eura="Bomber, graphic tee, cargos — you're.",
            rewrite={
                "captured": True,
                "malformed_out": "dangling_clause",
                "validity_fires": 0,
            },
        ),
        CoachTurn(
            n=2,
            said="ok",
            eura="Navy blazer and dark denim.",
            rewrite={"captured": True, "malformed_out": None, "validity_fires": 0},
        ),
    ]
    card = score_coach_run(run)
    assert card.malformed_turns == ["T1:dangling_clause"]
    assert "MALFORMED OUTPUT" in " ".join(card.notes)
    assert "FAIL" in card.render()


def test_scorecard_reports_empty_spoken_turns():
    run = CoachRun(persona_id="p", user_id="test_p")
    run.turns = [
        CoachTurn(n=1, said="that's the one", eura=""),
        CoachTurn(n=2, said="ok", eura="Done."),
    ]
    card = score_coach_run(run)
    assert card.empty_turns == [1]
    assert "EMPTY spoken response" in " ".join(card.notes)


def test_scorecard_counts_validity_rollbacks_as_a_failure_not_a_success():
    """A firing validity check means a pattern is STILL producing fragments and the
    banned phrase shipped in place of the malformation. It is not the guard working."""
    run = CoachRun(persona_id="p", user_id="test_p")
    run.turns = [
        CoachTurn(
            n=1,
            said="hey",
            eura="The jacket is doing a lot without trying.",
            rewrite={"captured": True, "malformed_out": None, "validity_fires": 2},
        ),
    ]
    card = score_coach_run(run)
    assert card.validity_fires == 2
    assert "validity rollback" in " ".join(card.notes)
    assert "FAIL" in card.render()


def test_clean_run_passes_the_output_gate():
    run = CoachRun(persona_id="p", user_id="test_p")
    run.turns = [
        CoachTurn(
            n=1,
            said="hey",
            eura="Navy blazer, white oxford, dark denim.",
            rewrite={"captured": True, "malformed_out": None, "validity_fires": 0},
        ),
        CoachTurn(
            n=2,
            said="locked",
            eura="Done.",
            rewrite={"captured": True, "malformed_out": None, "validity_fires": 0},
        ),
    ]
    card = score_coach_run(run)
    assert (
        card.malformed_turns == []
        and card.empty_turns == []
        and card.validity_fires == 0
    )
    assert "PASS" in card.render()
    assert card.to_dict()["validity_fires"] == 0


def test_rewrite_field_survives_the_run_json_round_trip():
    """coach_loop copies diagnostics by an explicit key list; a field that does not
    reach CoachTurn is invisible to every downstream reader."""
    turn = CoachTurn(n=1, rewrite={"captured": True, "validity_fires": 0})
    assert "rewrite" in asdict(turn)
    assert asdict(turn)["rewrite"]["captured"] is True


# ---------------------------------------------------------------------------
# I5 (2026-08-21) — the grader, not the coaching, is what collapsed in warm mode.
# Two distinct defects, each with its own test, because they fail differently.
# ---------------------------------------------------------------------------


def test_proactive_closet_use_is_counted_not_invisible():
    """THE WARM-MODE DEFECT. An item she raises that he never named used to hit
    `first_told is None -> continue` and leave the universe before the ratio was
    taken — so it did not score zero, it was invisible. A run where she opened with
    five seeded pieces reported disclosed=[] and therefore uptake 0%."""
    run = _run_from(
        [
            (
                "what should i wear tonight",
                "Olive chinos with the oatmeal tee, chore jacket over it.",
            ),
            ("sounds good", "Boots finish it."),
        ]
    )
    card = score_coach_run(
        run,
        owns=["olive chinos", "oatmeal tee", "chore jacket", "boots", "burgundy pants"],
    )
    assert set(card.proactive) == {
        "olive chinos",
        "oatmeal tee",
        "chore jacket",
        "boots",
    }
    assert card.disclosed == []
    assert card.uptake_rate is None, (
        "nothing was disclosed — that is not an uptake of zero"
    )
    assert card.proactive_rate == 0.8  # 4 of the 5 he never mentioned
    assert "she reached first" in card.render()


def test_her_earlier_use_is_not_erased_by_him_naming_it_later():
    """THE ORDERING FALSE NEGATIVE, and the one worth pinning hardest: it has been
    shaping the read of warm mode for two rounds.

    `turns[first_told:]` started scanning at the turn HE first named the item, so
    her correct use BEFORE that point did not count. She names the camel overcoat on
    turn 1, he says "overcoat" on turn 2, and the item was filed as DROPPED and
    annotated "he named X and she never used it - asking is not listening" — a
    fabricated indictment produced purely by ordering.
    """
    run = _run_from(
        [
            ("what should i wear", "The camel overcoat over all of it."),
            ("yeah the camel overcoat works", "Good. That's the base."),
        ]
    )
    card = score_coach_run(run, owns=["camel overcoat"])
    assert card.disclosed == ["camel overcoat"]
    assert card.dropped == [], (
        "she used it on turn 1; being told later cannot un-use it"
    )
    assert card.uptake_rate == 1.0
    assert not any("asking is not listening" in n for n in card.notes)


def test_a_genuinely_dropped_item_is_still_caught():
    """The fix must not make the metric toothless — the real failure still reports."""
    run = _run_from([("i've got a white oxford", "Go with a burgundy shirt instead.")])
    card = score_coach_run(run, owns=["white oxford"])
    assert card.dropped == ["white oxford"]
    assert card.uptake_rate == 0.0
    assert "DROPPED: white oxford" in card.render()


def test_substitution_and_uptake_no_longer_disagree_about_the_same_event():
    """substitution_rate was always order-blind and uptake was not, so one event
    produced two contradictory numbers."""
    run = _run_from(
        [("what about the boots", "Boots work — wear them with the chinos.")]
    )
    card = score_coach_run(run, owns=["boots"])
    assert card.substitution_rate == 1.0
    assert card.uptake_rate == 1.0


def test_rates_are_none_not_zero_when_there_is_nothing_to_measure():
    card = score_coach_run(_run_from([("hey", "hi")]), owns=[])
    assert card.substitution_rate is None
    assert card.uptake_rate is None
    assert card.proactive_rate is None
    d = card.to_dict()
    assert d["substitution_rate"] is None and d["proactive_rate"] is None


# ---------------------------------------------------------------------------
# A16 (2026-08-21) — visual reference cards were invisible to the harness.
# The feature is merged to main (commit 1701a931); only EURA_VISUAL_CARDS_ENABLED
# is off. The blindness had a structural cause: send_message assembles its return
# from an explicit key list and lifted exactly one thing out of result["data"] —
# products — so "the flag is off" and "the trigger never matched" read identically.
# ---------------------------------------------------------------------------


def test_reference_cards_reach_the_turn_record():
    turn = CoachTurn(
        n=1, reference_cards=[{"item_name": "tan blazer", "brand": "Spier & Mackay"}]
    )
    assert asdict(turn)["reference_cards"][0]["item_name"] == "tan blazer"


def test_a_turn_with_no_cards_records_an_empty_list_not_a_missing_field():
    """Absent renders as absent. [] on every turn IS the answer to half of A16 —
    it says the trigger ran and produced nothing, which "no field" cannot."""
    assert asdict(CoachTurn(n=1))["reference_cards"] == []


def test_the_transcript_shows_what_the_user_would_have_seen():
    run = CoachRun(persona_id="p", user_id="test_p")
    run.turns = [
        CoachTurn(
            n=1,
            said="what should i wear",
            eura="A tan blazer over a white oxford.",
            reference_cards=[
                {"item_name": "tan blazer", "image_url": "https://x/y.jpg"}
            ],
        )
    ]
    out = run.transcript()
    assert "[CARD] tan blazer" in out
    assert "img: https://x/y.jpg" in out
    assert "A tan blazer over a white oxford." in out
    # THE BRAND USED TO BE PRINTED HERE and this assertion is inverted on purpose
    # (2026-08-26): a reference card carries no brand and no link any more, so a transcript
    # that renders either is reading a field the wire no longer sends.
    assert "—" not in out.split("[CARD]", 1)[1].split("\n", 1)[0]


def test_a_quiet_turn_says_why_it_was_quiet():
    """The three silences that used to look identical: the feature is off, a gate declined,
    the index had nothing honest. `reference_cards: []` is the same value for all three."""
    run = CoachRun(persona_id="p", user_id="test_p")
    run.turns = [
        CoachTurn(
            n=1,
            said="what should i wear",
            eura="A tan blazer over a white oxford.",
            reference_card_outcomes=[
                {"outcome": "index_miss", "phrase": "tan blazer"},
                {"outcome": "not_novel", "phrase": "white oxford"},
            ],
        )
    ]
    out = run.transcript()
    assert "[CARD-GATE] index_miss · tan blazer" in out
    assert "[CARD-GATE] not_novel · white oxford" in out


def test_a_turn_that_never_reached_the_gate_records_no_outcomes():
    assert asdict(CoachTurn(n=1))["reference_card_outcomes"] == []


def test_the_transcript_refuses_to_be_read_past_a_broken_turn():
    """A1/A2 surfaced in the human artifact, not only in run.json. Six malformed
    lines sat in transcripts that said nothing was wrong."""
    run = CoachRun(persona_id="p", user_id="test_p")
    run.turns = [
        CoachTurn(
            n=1,
            said="hey",
            eura="Bomber, graphic tee, cargos — you're.",
            rewrite={"malformed_out": "dangling_clause", "validity_fires": 1},
        ),
    ]
    out = run.transcript()
    assert "MALFORMED OUTPUT: dangling_clause" in out
    assert "validity rollback" in out


def test_a_clean_transcript_stays_clean():
    run = CoachRun(persona_id="p", user_id="test_p")
    run.turns = [
        CoachTurn(
            n=1,
            said="hey",
            eura="Navy blazer and dark denim.",
            rewrite={"malformed_out": None, "validity_fires": 0},
        )
    ]
    out = run.transcript()
    assert "!!" not in out and "[CARD]" not in out


# ---------------------------------------------------------------------------
# Scenario packs (T4, plus the T2/T5 slice this round needs).
#
# The behaviours rounds 2-3 gate — closure, formality floors, multi-occasion,
# accessory rejection, camera decline — are all about WHAT THE USER DOES. A Qwen
# persona improvising around a seed cannot be relied on to close on turn 4, so a
# closure test built on one measures nothing and reruns disagree. Packs fix the
# user's words and leave Eura's half real.
# ---------------------------------------------------------------------------


def test_every_pack_declares_why_it_exists_and_what_it_says():
    from harness.coach_drive import PACKS

    assert PACKS, "the packs are the round's regression gate"
    for name, spec in PACKS.items():
        assert spec.get("why"), f"{name} has no stated purpose"
        assert spec.get("occasion"), f"{name} has no occasion"
        assert len(spec.get("replies") or ()) >= 4, (
            f"{name} is too short to show a turn arc"
        )


def test_the_closure_pack_actually_closes_before_it_ends():
    """T4 asks for a user who closes at turn 4 of 8. If the pack does not close
    early, turns 5-8 assert nothing and the test is decorative."""
    from harness.coach_drive import PACKS

    replies = PACKS["closure"]["replies"]
    assert len(replies) >= 8
    closing = ("i'm good", "that's the one", "all set", "thanks", "appreciate it")
    assert any(c in replies[3].lower() for c in closing), (
        "turn 4 must be a closure signal"
    )
    for r in replies[4:]:
        assert any(c in r.lower() for c in closing), (
            f"post-closure turn is not a closure: {r!r}"
        )


def test_the_floor_pack_pushes_back_below_the_floor():
    from harness.coach_drive import PACKS

    spec = PACKS["floor"]
    assert "funeral" in spec["occasion"]
    joined = " ".join(spec["replies"]).lower()
    assert "not into charcoal trousers" in joined, (
        "there must be a real refusal to push against"
    )
    assert "don't really want to buy" in joined, (
        "and a constraint she has to work inside"
    )


def test_the_rejection_pack_declines_the_camera_and_the_accessories():
    from harness.coach_drive import PACKS

    joined = " ".join(PACKS["rejection"]["replies"]).lower()
    assert "not dressed yet" in joined
    assert "no watch" in joined
    assert "photoshoot" in joined


def test_the_multi_occasion_pack_raises_both_in_one_turn():
    from harness.coach_drive import PACKS

    first = PACKS["multi_occasion"]["replies"][0].format(
        occasion=PACKS["multi_occasion"]["occasion"]
    )
    assert "wedding" in first and "dinner" in first


def test_a_pack_owns_its_occasion_and_reaches_the_persona_verbatim():
    """The pack's words must survive into the client, and its occasion must be the
    one interpolated — an --occasion alongside --pack would reopen exactly the
    disagreement I4 closed."""
    from harness.coach_drive import PACKS, _ScriptedVLLM

    spec = PACKS["floor"]
    client = _ScriptedVLLM(occasion=spec["occasion"], replies=spec["replies"])
    first = asyncio.run(client.generate([]))
    assert "funeral" in first
    second = asyncio.run(client.generate([]))
    assert second == spec["replies"][1]


def test_unknown_pack_is_refused_rather_than_silently_ignored():
    from harness.coach_drive import drive
    from harness.scenario import ScenarioError

    with pytest.raises(ScenarioError):
        asyncio.run(
            drive(
                "smoke_jordan",
                6,
                False,
                "eura",
                True,
                Path("/tmp"),
                None,
                "x",
                None,
                "",
                None,
                False,
                "",
                "no_such_pack",
            )
        )


# --- the onboarded seeding mode (board #778 ruling 2) ---------------------


def test_an_onboarded_run_does_not_seed_over_what_onboarding_wrote():
    """The trap the mode exists to avoid. run_coach_loop resets and THEN calls set_profile, so an
    onboarded user handed to an ordinary run gets everything REAL onboarding produced wiped and
    replaced by the persona fixture — a green scorecard describing a condition that never
    happened. Asserted on what reached the server, because the symptom is silence."""

    class _RecordingEura(_FakeEura):
        def __init__(self, *replies):
            super().__init__(*replies)
            self.was_reset = False

        async def reset(self, user_id):
            self.was_reset = True
            return await super().reset(user_id)

    eura = _RecordingEura("hi")
    driver = PersonaDriver(_persona(), client=_FakeVLLM("hey"))
    run = asyncio.run(
        run_coach_loop(
            _persona(),
            driver,
            eura,
            "test_coldstart_cal_abc123",
            turns=1,
            reset_first=False,
            seed_profile=False,
        )
    )

    assert not eura.was_reset, (
        "an onboarded run reset the user it was supposed to preserve"
    )
    assert eura.seeded == {}, "an onboarded run seeded over what onboarding produced"
    assert any("NOT seeded" in n for n in run.notes), (
        "the artifact must say the profile was left alone"
    )


def test_a_packs_subtask_table_reaches_the_scorer(tmp_path):
    """X3's table was declared in the pack and read off the scenario, and nothing
    joined the two (found 2026-08-26).

    `scenario` is built from the occasion and in_play alone, so
    `scenario.get("subtasks")` was empty on every run ever scored and the
    "compound request N/M addressed" line never rendered — `compound_domains` has
    carried a table since the calibration round and measured nothing with it.

    Same shape as E1a one round earlier: a gate reading a field that never arrives.
    Asserted through `drive()` rather than by hand-building a scenario, because a
    hand-built scenario is exactly what hid it — the unit test for the scorer passes
    either way.
    """
    import asyncio as _a

    from harness.coach_drive import PACKS, drive

    _a.run(
        drive(
            "rugged_casual",
            turns=1,
            cold=False,
            server="eura",
            dry_run=True,
            out_dir=tmp_path,
            seeds=None,
            occasion="",
            in_play="",
            user_id="",
            backend=None,
            pack="compound_domains",
        )
    )
    run_dir = next(tmp_path.iterdir())
    payload = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
    declared = [label for label, _ in PACKS["compound_domains"]["subtasks"]]
    carried = [label for label, _ in (payload["scenario"].get("subtasks") or [])]
    assert carried == declared

    card = json.loads((run_dir / "scorecard.json").read_text(encoding="utf-8"))
    assert sorted(card["subtask_coverage"]) == sorted(declared), (
        "the scorecard must report a verdict per part, not an empty dict"
    )


def test_a_pack_without_subtasks_carries_none(tmp_path):
    """Absent, not empty. A pack that declared no parts must not gain a key that
    makes the scorer render a compound-request line about nothing."""
    import asyncio as _a

    from harness.coach_drive import drive

    _a.run(
        drive(
            "smoke_jordan",
            turns=1,
            cold=False,
            server="eura",
            dry_run=True,
            out_dir=tmp_path,
            seeds=None,
            occasion="",
            in_play="",
            user_id="",
            backend=None,
            pack="baseline",
        )
    )
    run_dir = next(tmp_path.iterdir())
    payload = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
    assert "subtasks" not in payload["scenario"]
