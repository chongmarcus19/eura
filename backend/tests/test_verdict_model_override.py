"""THE READ is provider-agnostic (board #545/#547) so models can be A/B'd on the same photo.

WHY THIS WAS NOT A ONE-LINE PARAMETER: call_verdict_llm was hand-wired to the Anthropic SDK and
hand-built the image as an Anthropic content block. Passing an OpenAI model string sent it to
Anthropic's API and failed. THE READ is 60-65% of pipeline wall clock, so it is the layer the whole
latency question turns on — and it was the only one that could not be swapped.

The test that matters most is the LAST one: the default must be byte-identical to before. This is a
knob for probes, not a behaviour change, and if the default drifts the probe is measuring drift.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.reasoner import phases
from services.reasoner.config import VERDICT_MODEL


@pytest.mark.parametrize(
    "model,expected",
    [
        ("claude-sonnet-4-6", "anthropic"),
        ("claude-opus-4-6", "anthropic"),
        ("claude-haiku-4-5", "anthropic"),
        ("gpt-5.6-terra", "openai"),
        ("gpt-5.6-sol", "openai"),
        ("gpt-4o", "openai"),
        ("o3-mini", "openai"),
        ("GPT-5.6-Terra", "openai"),  # case-insensitive: a model name copied from a docs page
    ],
)
def test_the_provider_follows_from_the_model_name(model, expected):
    assert phases.provider_for_model(model) == expected


@pytest.mark.parametrize("model", ["mistral-large", "mistral-small"])
def test_the_shared_table_also_knows_the_other_configured_providers(model):
    """provider_for_model moved to model_router (#549) so THE READ and THE TASTE share ONE table.
    That table covers every provider PROVIDERS configures, not just the two the reasoner used."""
    assert phases.provider_for_model(model) == "mistral"


def test_gemini_routes_to_google():
    assert phases.provider_for_model("gemini-2.5-flash") == "google"


@pytest.mark.parametrize("model", ["llama-3-70b", "", "some-local-thing"])
def test_an_unknown_model_RAISES_rather_than_guessing(model):
    """Defaulting to a provider would send the model somewhere it does not exist and surface as an
    auth or 404 error several frames from the actual mistake. Fail at the decision point instead."""
    with pytest.raises(ValueError) as e:
        phases.provider_for_model(model)
    assert "cannot infer a provider" in str(e.value)


def _fake_anthropic_response(text):
    ns = type("NS", (), {})
    block = ns()
    block.type = "text"
    block.text = text
    usage = ns()
    usage.input_tokens = 11
    usage.output_tokens = 22
    resp = ns()
    resp.content = [block]
    resp.usage = usage
    return resp


def _fake_openai_response(text):
    ns = type("NS", (), {})
    msg = ns()
    msg.content = text
    choice = ns()
    choice.message = msg
    usage = ns()
    usage.prompt_tokens = 33
    usage.completion_tokens = 44
    resp = ns()
    resp.choices = [choice]
    resp.usage = usage
    return resp


_GOOD = '{"verdict": {"judgment": "clean"}, "mechanics": {}, "breaks": []}'


@pytest.fixture
def _capture(monkeypatch):
    """Intercept BOTH SDKs and record which one was used with what model."""
    seen = {}

    async def fake_anthropic(system, user, image_bytes, model):
        seen.update(provider="anthropic", model=model)
        return _GOOD, 1234, 11, 22, 0

    async def fake_openai(system, user, image_bytes, model):
        seen.update(provider="openai", model=model)
        return _GOOD, 4321, 33, 44, 7

    monkeypatch.setattr(phases, "_verdict_via_anthropic", fake_anthropic)
    monkeypatch.setattr(phases, "_verdict_via_openai", fake_openai)
    return seen


@pytest.mark.parametrize(
    "model,provider,latency",
    [
        ("claude-opus-4-6", "anthropic", 1234),
        ("gpt-5.6-terra", "openai", 4321),
        ("claude-haiku-4-5", "anthropic", 1234),
    ],
)
def test_the_model_picks_the_sdk_and_lands_in_the_phase_run(_capture, model, provider, latency):
    """The PhaseRun must record the model ACTUALLY used — the probe compares latency per model, so a
    run that reports the default while calling something else makes the whole comparison a lie."""
    import asyncio

    block, run = asyncio.run(phases.call_verdict_llm("sys", "usr", b"jpg", model=model))
    assert _capture["provider"] == provider
    assert _capture["model"] == model
    assert run.model == model
    assert run.latency_ms == latency
    assert block["verdict"]["judgment"] == "clean"


def test_an_explicit_provider_overrides_the_heuristic(_capture):
    """The escape hatch: a self-hosted or oddly-named OpenAI-compatible endpoint should not need a
    code change to the prefix table."""
    import asyncio

    asyncio.run(phases.call_verdict_llm("sys", "usr", b"jpg", model="llama-3-70b", provider="openai"))
    assert _capture["provider"] == "openai"


@pytest.mark.parametrize("provider_model", ["claude-opus-4-6", "gpt-5.6-terra"])
def test_the_json_contract_is_enforced_IDENTICALLY_on_both_providers(monkeypatch, provider_model):
    """The point of the split. A model that cannot hold the emit contract must fail the same way
    whoever serves it — otherwise an A/B comparison measures the harness, not the model."""
    import asyncio

    async def bad(system, user, image_bytes, model):
        return '{"nothing": "useful"}', 10, 1, 1, 0

    monkeypatch.setattr(phases, "_verdict_via_anthropic", bad)
    monkeypatch.setattr(phases, "_verdict_via_openai", bad)
    with pytest.raises(phases.ReasonerError) as e:
        asyncio.run(phases.call_verdict_llm("sys", "usr", b"jpg", model=provider_model))
    assert "missing keys" in str(e.value)
    assert provider_model in str(e.value), "the error must name the model under test"


def test_an_empty_response_says_it_ran_out_of_tokens(monkeypatch):
    """The Kimi probe hit exactly this: a reasoning model spends max_tokens on internal thinking and
    returns an EMPTY string, which reads as a JSON error rather than truncation. Terra may do the
    same, and an hour lost to a phantom malformed brace is an hour lost."""
    import asyncio

    async def empty(system, user, image_bytes, model):
        return "", 10, 1, 1, 40

    monkeypatch.setattr(phases, "_verdict_via_openai", empty)
    with pytest.raises(phases.ReasonerError) as e:
        asyncio.run(phases.call_verdict_llm("sys", "usr", b"jpg", model="gpt-5.6-terra"))
    assert "spent max_tokens" in str(e.value)


def test_no_model_argument_means_THE_CONFIGURED_DEFAULT(_capture):
    """The durable invariant, which survives changing the default.

    This used to assert "no argument means Sonnet on the Anthropic path" — correct while the override
    was purely a probe knob, and WRONG the moment #553 made Terra the shipped model. The thing worth
    pinning was never the specific model; it is that an omitted argument resolves to VERDICT_MODEL
    and its matching provider, so config is the single place the default lives.

    The concrete values are pinned separately in test_the_shipped_models_are_what_we_measured, where
    a change is a deliberate edit rather than a surprise here.
    """
    import asyncio

    from services.llm.model_router import provider_for_model

    _, run = asyncio.run(phases.call_verdict_llm("sys", "usr", b"jpg"))
    assert _capture["model"] == VERDICT_MODEL
    assert _capture["provider"] == provider_for_model(VERDICT_MODEL)
    assert run.model == VERDICT_MODEL


# --- parameter adaptation: found by running a REAL Terra call, not by reading docs ---


class _Rejects:
    """An OpenAI client that rejects parameters ONE AT A TIME, like the real API does."""

    def __init__(self, complaints):
        self.complaints = list(complaints)
        self.attempts = []

    async def __call__(self, _client, **kwargs):
        self.attempts.append(sorted(kwargs))
        if self.complaints:
            raise RuntimeError(self.complaints.pop(0))
        return _fake_openai_response(_GOOD)


@pytest.fixture
def _openai_stub(monkeypatch):
    def install(complaints):
        rej = _Rejects(complaints)
        monkeypatch.setattr(phases, "async_call_with_retry", rej)
        # **kwargs, not `model` alone: the reasoner now also passes timeout= (its 20s ceiling sat
        # inside gpt-5.6-terra's 18.8s tail, so a slow read hung on retries). A stub pinned to the
        # old signature turns a widened call into a TypeError that looks like a logic failure.
        monkeypatch.setattr(phases, "get_openai_client", lambda **_kw: type("C", (), {"async_client": None})())
        return rej

    return install


def test_it_adapts_to_max_completion_tokens(_openai_stub):
    """gpt-5.6-terra's FIRST real call here died on this. Not theoretical."""
    import asyncio

    rej = _openai_stub(
        ["Unsupported parameter: 'max_tokens' is not supported with this model. Use 'max_completion_tokens'"]
    )
    asyncio.run(phases.call_verdict_llm("sys", "usr", b"jpg", model="gpt-5.6-terra"))
    assert "max_tokens" in rej.attempts[0] and "max_completion_tokens" not in rej.attempts[0]
    assert "max_completion_tokens" in rej.attempts[1] and "max_tokens" not in rej.attempts[1]


def test_it_adapts_to_SEVERAL_rejections_in_a_row(_openai_stub):
    """THE bug my first version had. Terra rejected max_tokens, and then rejected temperature on the
    very next attempt — a single retry adapted once and died on the second complaint. Model families
    refuse parameters ONE AT A TIME, so the loop has to keep answering."""
    import asyncio

    rej = _openai_stub(
        [
            "Unsupported parameter: 'max_tokens' is not supported with this model. Use 'max_completion_tokens'",
            "Unsupported value: 'temperature' does not support 0.2 with this model. Only the default (1) is supported.",
        ]
    )
    asyncio.run(phases.call_verdict_llm("sys", "usr", b"jpg", model="gpt-5.6-terra"))
    assert len(rej.attempts) == 3
    assert "temperature" not in rej.attempts[2]
    assert "max_completion_tokens" in rej.attempts[2]


def test_an_unrelated_error_is_NOT_swallowed_by_the_adapter(_openai_stub):
    """The loop must only answer parameter complaints. A rate limit or an auth failure retried as if
    it were a parameter problem would burn attempts and then report the wrong cause."""
    import asyncio

    _openai_stub(["rate limit exceeded"])
    with pytest.raises(RuntimeError, match="rate limit"):
        asyncio.run(phases.call_verdict_llm("sys", "usr", b"jpg", model="gpt-5.6-terra"))


def test_a_repeated_complaint_surfaces_the_REAL_error_rather_than_spinning(_openai_stub):
    """A model that keeps making the SAME complaint has told us the adaptation did not help. The loop
    detects that the kwargs stopped changing and re-raises the API's OWN message — which is more
    useful than a wrapper saying "it kept rejecting things", and it cannot spin on the coaching
    path. (I expected my wrapper error here and the code was right: surface the source.)"""
    import asyncio

    rej = _openai_stub(["Unsupported parameter: 'max_tokens' ... Use 'max_completion_tokens'"] * 10)
    with pytest.raises(RuntimeError, match="max_completion_tokens"):
        asyncio.run(phases.call_verdict_llm("sys", "usr", b"jpg", model="gpt-5.6-terra"))
    assert len(rej.attempts) == 2, "one adaptation, one confirmation that it did not help, then stop"


# --- the production defaults, pinned (board #553) ----------------------------


def test_the_shipped_models_are_what_we_measured():
    """Pinned because these constants ARE the decision, and a silent revert would undo it with
    nothing else in the suite noticing. This guard has now caught one deliberate change (#153)
    and that is the job — it forces the edit to be argued rather than slipped in.

    THE READ moved to gpt-4o at board #153, retiring D18 for this node. Measured over #143-#152,
    3-5 photos x 3-5 draws per arm:
        direction_read stability   terra 15/15 distinct draws   gpt-4o 9/14
        mechanic-status stability  terra 18/20                  gpt-4o 20/20
        median stage latency       terra 9.7s                   gpt-4o 3.3s   (7.1s end-to-end)
        WORST CASE end to end      terra 16.2s                  gpt-4o 8.3s
        temperature                terra CANNOT (API: only the default, 1)   gpt-4o 0.2
    Terra's original justification did not survive: the kango_fit hem it was chosen for catching
    is a correct NON-call per Marcus's ruling (prompts.py:384).

    THE OPEN RISK, recorded so a reverter knows what to look for: gpt-4o flagged ZERO mechanics
    as non-working across 20 slots where terra flagged 2 and Sonnet 7. On a photo set with no
    confirmed faults that is indistinguishable from correct calibration. If the labelled fault set
    (#151) shows gpt-4o is blind to real faults, put terra back — it is one line.
    """
    from services.reasoner.config import FIT_MODEL, SITUATION_MODEL, VERDICT_MODEL

    assert VERDICT_MODEL == "gpt-4o", "THE READ: stabler reads, 3x faster, temperature controllable (#153)"
    assert FIT_MODEL == "gpt-5.6-terra", "THE TASTE: unchanged on purpose — one stage at a time (#149)"
    # THE ROOM moved Sonnet -> gpt-4o for COST, not latency. #548's argument still holds and is
    # unchanged: THE ROOM runs PARALLEL to THE READ and finishes inside its shadow, so the swap buys
    # ZERO wall clock in either direction — nobody should re-litigate this one for speed. What made
    # it safe to move is the bounded failure mode: run_situation defaults occasion_fit='on' on a
    # parse miss, so a weaker read here loses an occasion veto and can never invent one.
    assert SITUATION_MODEL == "gpt-4o", "THE ROOM: moved for cost; the latency argument is a wash"


def test_the_shared_coaching_read_route_was_NOT_touched():
    """THE BLAST-RADIUS GUARD, and the reason the flip used config constants instead of the route.

    `coaching_read` is also the route for mira_controller.coaching_read_llm — the PRODUCTION OUTFIT
    NARRATOR — and for THE ROOM. Neither was probed. Moving the route would have swapped the model
    under two surfaces nobody measured, which is the kind of change that looks like a two-line config
    edit and is not.
    """
    from services.llm.model_router import MODEL_ROUTES

    assert MODEL_ROUTES["coaching_read"] == {"provider": "anthropic", "model": "claude-sonnet-4-6"}
    # Names the model rather than the provider so this keeps meaning "the voice persona is
    # untouched" across a coaching-model swap. It moved Sonnet 4.6 -> gpt-5.6-terra on
    # 2026-09-17; what this test guards is that the VERDICT override did not reach it.
    assert MODEL_ROUTES["persona_response"]["model"] == "gpt-5.6-terra", "the voice persona is untouched"


@pytest.mark.parametrize(
    "fn,constant",
    [("_call_fit", "FIT_MODEL"), ("run_situation", "SITUATION_MODEL")],
)
def test_each_layer_SELECTS_by_its_own_constant_not_the_shared_route(fn, constant):
    """The mechanism behind the guard above, and a real bug the gate caught.

    THE ROOM used to SELECT via PersonaClient("coaching_read") while LABELLING its PhaseRun with
    SITUATION_MODEL — two independent values that merely happened to agree. Move the shared route and
    THE ROOM changes model silently while the cost graph still reports Sonnet. Worse, a test
    asserting SITUATION_MODEL == "claude-sonnet-4-6" would still PASS while being false, which is the
    kind of green that is worse than red.

    Both layers now select by the same constant they report, so the label is true by construction.
    """
    import inspect

    from services.reasoner import phases

    src = inspect.getsource(getattr(phases, fn))
    assert "model=" in src and constant in src, f"{fn} must select by {constant}, not the bare route"
    assert 'PersonaClient("coaching_read")' not in src, "selecting by the bare route lets it drift"


def test_recognition_no_longer_hands_the_model_a_ready_made_answer():
    """fit-5 (#551). The old line ended with the literal string Terra then returned as its answer 5
    times in 8. The field is now DESCRIBED, and both alignment values that count as a departure are
    named — the second edit was my own wording bug, not the model's."""
    from services.reasoner.config import FIT_PROMPT_VERSION
    from services.reasoner.prompts import build_fit_prompt

    _, user = build_fit_prompt(
        {"direction_read": "d", "breaks": [], "mechanics": {}}, closet_matches=[], taste_identity_text="old money"
    )
    assert "this is different for you and it is working" not in user, "the example string must be gone"
    assert "FABRICATION" in user, "copying an example must be named as fabrication"
    # T3 (EURA_RECOGNITION_ALWAYS, default ON) swapped in a second wording of the same
    # rule, so pinning the OFF variant's literal failed on the shipped default. What is
    # worth guarding is the RULE — `adjacent` must count as a departure alongside
    # `off_lane` — so assert that in whichever variant is live.
    from services.reasoner.config import EURA_RECOGNITION_ALWAYS

    assert "adjacent" in user and "off_lane" in user, "both alignment values must be named"
    if EURA_RECOGNITION_ALWAYS:
        assert "Both count" in user, "the ON variant must still say adjacent counts"
    else:
        assert "BOTH are departures" in user, "adjacent counts as a departure, not just off_lane"
    # The version must MOVE when the prompt changes — that is its whole job — so this pins the
    # family and the fact that it was bumped past what the prompt looked like before #551, not a
    # literal. A literal fails on exactly the event the field exists to record; it did, on P5.
    assert FIT_PROMPT_VERSION.startswith("fit-")
    assert FIT_PROMPT_VERSION != "fit-4", "a prompt edit must bump the version"


# --- BEHAVIOURAL: the constant actually reaches the client (a grep cannot prove this) ---


@pytest.fixture
def _spy_persona(monkeypatch):
    """Capture what model PersonaClient is actually constructed with, without any network."""
    seen = {}

    class _Spy:
        def __init__(self, task, model=None, provider=None):
            seen.update(task=task, model=model)
            self.model = model or "route-default"
            self.last_call_ms = 1234

        async def analyze_with_text_async(self, **kw):
            return {
                "direction_alignment": {"aligned": "on_lane"},
                "fixes": [],
                "occasion_fit": "on",
                "what_clashes": "",
                "bridge": "",
                "_cache": {},
            }

        async def close(self):
            pass

    from services.reasoner import phases

    monkeypatch.setattr(phases, "PersonaClient", _Spy)
    return seen


def test_THE_TASTE_passes_its_configured_model_to_the_client(_spy_persona):
    """The behavioural half of the constant-not-route guard. The source grep proves the code SAYS
    FIT_MODEL; this proves the value ARRIVES. If PersonaClient were ever constructed with model=None
    the layer would silently fall back to the shared coaching_read route and the grep would still
    pass."""
    import asyncio

    from services.reasoner import phases
    from services.reasoner.config import FIT_MODEL

    asyncio.run(phases.run_fit({"direction_read": "d", "breaks": [], "mechanics": {}}, "old money", []))
    assert _spy_persona["model"] == FIT_MODEL


def test_THE_ROOM_passes_its_configured_model_to_the_client(_spy_persona):
    """Same, for the layer where the label/selector split was the actual bug Stage 1 found."""
    import asyncio

    from services.reasoner import phases
    from services.reasoner.config import SITUATION_MODEL

    asyncio.run(phases.run_situation({"garments": []}, "a work dinner"))
    assert _spy_persona["model"] == SITUATION_MODEL


def test_an_explicit_override_still_beats_the_constant(_spy_persona):
    """The probe knob must keep working after the flip — otherwise the next bake-off silently
    measures the new default against itself."""
    import asyncio

    from services.reasoner import phases

    asyncio.run(
        phases.run_fit({"direction_read": "d", "breaks": [], "mechanics": {}}, "old money", [], model="claude-opus-4-6")
    )
    assert _spy_persona["model"] == "claude-opus-4-6"


# --- the shared adapter, tested where it now LIVES (both clients depend on it) ---


def test_the_shared_adapter_does_not_swallow_a_rate_limit():
    """call_openai_adaptive moved to model_router and is now used by BOTH THE READ and THE TASTE, so
    a bug here is two layers wide. A rate limit or auth failure retried as a parameter complaint
    would burn attempts and then report the wrong cause."""
    import asyncio

    from services.llm.model_router import call_openai_adaptive

    calls = []

    async def always_rate_limited(**kw):
        calls.append(kw)
        raise RuntimeError("429 rate limit exceeded")

    with pytest.raises(RuntimeError, match="rate limit"):
        asyncio.run(call_openai_adaptive(always_rate_limited, model="gpt-5.6-terra", max_tokens=10))
    assert len(calls) == 1, "a non-parameter error must not be retried at all"


def test_the_shared_adapter_answers_complaints_one_at_a_time():
    """Terra rejects max_tokens, then temperature, one per response. Both clients rely on this."""
    import asyncio

    from services.llm.model_router import call_openai_adaptive

    complaints = [
        "Unsupported parameter: 'max_tokens' is not supported. Use 'max_completion_tokens'",
        "Unsupported value: 'temperature' does not support 0.2 with this model",
    ]
    attempts = []

    async def picky(**kw):
        attempts.append(sorted(kw))
        if complaints:
            raise RuntimeError(complaints.pop(0))
        return "ok"

    got = asyncio.run(call_openai_adaptive(picky, model="m", max_tokens=10, temperature=0.2))
    assert got == "ok"
    assert len(attempts) == 3
    assert "temperature" not in attempts[2] and "max_completion_tokens" in attempts[2]


def test_the_xray_cache_treats_two_models_as_two_runs():
    """Two models on one photo must never be served from each other's cache — that would compare a
    model against itself and is the exact class of mistake that produced the false break discrepancy
    at #536. fit_model and verdict_model are both in the key."""
    import inspect

    from board_mcp import pipeline_inspect

    ab_src = inspect.getsource(pipeline_inspect._run_ab)
    full_src = inspect.getsource(pipeline_inspect._run_full)
    assert "verdict_model)" in ab_src, "THE READ's model must be in the A+B cache key"
    assert "verdict_model, fit_model)" in full_src, "both models must be in the artifact cache key"
