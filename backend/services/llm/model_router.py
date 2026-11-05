"""
Model Router — central config table mapping task types to LLM providers/models.

Purpose: one source of truth for "which model runs task X." Lets us swap
providers (OpenAI ↔ Mistral ↔ Gemini) by editing this table, without
touching call sites. Enables A/B testing, per-task cost optimization,
and easy validation of new providers.

Usage:
    from services.llm.model_router import get_client, get_model_for_task

    client = get_client("intent_classification")
    model = get_model_for_task("intent_classification")
    response = await client.chat.completions.create(model=model, messages=[...])

Providers covered:
    - openai   → OpenAI API (gpt-4o-mini, gpt-4o, etc.)
    - mistral  → Mistral AI (OpenAI-compatible, drop-in via base_url)
    - google   → Gemini (uses google-genai SDK separately — not OpenAI-compatible)

Not wired into any production call sites yet. This is foundation + the
Mistral validation script (scripts/validate_mistral_classification.py)
uses it to smoke-test the provider swap before production rollout.
"""

from __future__ import annotations

import logging
import os
from typing import Any

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Provider registry
# ---------------------------------------------------------------------------

PROVIDERS: dict[str, dict[str, Any]] = {
    "openai": {
        "base_url": None,  # OpenAI SDK default (https://api.openai.com/v1)
        "api_key_env": "OPENAI_API_KEY",
        "openai_compatible": True,  # Use AsyncOpenAI client
    },
    "mistral": {
        "base_url": "https://api.mistral.ai/v1",
        "api_key_env": "MISTRAL_API_KEY",
        "openai_compatible": True,  # Mistral exposes OpenAI-compatible API
    },
    "google": {
        # Gemini exposes an OpenAI-compatible endpoint for chat completions.
        # The google-genai SDK is still required for some features (Veo/Imagen,
        # native batching), but text-generation coaching + persona calls flow
        # through the OpenAI SDK with this base_url.
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai/",
        "api_key_env": "GEMINI_API_KEY",
        "openai_compatible": True,
    },
    "anthropic": {
        # Anthropic uses its own SDK (not OpenAI-compat) so PersonaClient takes
        # a separate code path. Caching uses cache_control: ephemeral on the
        # system prompt — see PersonaClient._anthropic_system_blocks.
        "base_url": None,
        "api_key_env": "ANTHROPIC_API_KEY",
        "openai_compatible": False,
    },
}


# Model → provider, for ad-hoc overrides (board #547/#549). A PREFIX table rather than a lookup of
# every model name, so a model released tomorrow works without a code change. Deliberately NARROW: an
# unrecognised prefix RAISES rather than defaulting, because silently sending "gpt-5.6-terra" to
# Anthropic surfaces as a confusing auth error several frames from the actual mistake.
#
# Lives HERE, not in the reasoner, because "which SDK speaks to this model" is exactly what this
# module is for — and services/llm must not import from services/reasoner.
_MODEL_PROVIDER_PREFIXES: tuple[tuple[str, str], ...] = (
    ("claude-", "anthropic"),
    ("gpt-", "openai"),
    ("o1", "openai"),
    ("o3", "openai"),
    ("o4", "openai"),
    ("mistral", "mistral"),
    ("gemini", "google"),
)


def provider_for_model(model: str) -> str:
    """Which provider serves this model. Raises on an unknown prefix — see the table above."""
    m = (model or "").strip().lower()
    for prefix, provider in _MODEL_PROVIDER_PREFIXES:
        if m.startswith(prefix):
            return provider
    raise ValueError(
        f"cannot infer a provider for model={model!r}. Known prefixes: "
        f"{', '.join(p for p, _ in _MODEL_PROVIDER_PREFIXES)}. Pass provider= explicitly to override."
    )


#: What each model has already told us it will not accept: {model: {"drop": {...}, "rename": {old: new}}}.
#: PROCESS-LOCAL AND DELIBERATELY SO. It is a latency memo, not configuration — a worker that
#: restarts simply re-learns on its first call, and a model whose API changes is re-learned by the
#: next process rather than being wrong until someone edits a file. Nothing here is a source of
#: truth; `_apply_learned_quirks` only ever removes a round trip the API would have forced anyway.
_MODEL_QUIRKS: dict[str, dict[str, Any]] = {}

#: Parameters this function knows how to adapt. A rejection involving anything else is re-raised
#: untouched — learning a quirk we cannot name would be guessing.
_ADAPTABLE = ("max_tokens", "temperature", "response_format", "reasoning_effort")


def _remember_quirk(model: str | None, before: dict, after: dict) -> None:
    """Record the adaptation that just worked, so the next call starts adapted."""
    if not model:
        return
    q = _MODEL_QUIRKS.setdefault(model, {"drop": set(), "rename": {}})
    for k in _ADAPTABLE:
        if k in before and k not in after:
            # max_tokens -> max_completion_tokens is a RENAME; the rest are drops.
            if k == "max_tokens" and "max_completion_tokens" in after:
                q["rename"]["max_tokens"] = "max_completion_tokens"
            else:
                q["drop"].add(k)


def _apply_learned_quirks(kwargs: dict) -> None:
    """Replay what this model already rejected, before spending a round trip rediscovering it."""
    q = _MODEL_QUIRKS.get(kwargs.get("model"))
    if not q:
        return
    for old, new in q["rename"].items():
        if old in kwargs:
            kwargs[new] = kwargs.pop(old)
    for k in q["drop"]:
        kwargs.pop(k, None)


async def call_openai_adaptive(create_fn, **kwargs):
    """Call an OpenAI-compatible `create()`, answering the parameter complaints newer models make.

    THE PROBLEM (board #547/#549, found by running gpt-5.6-terra rather than reading docs): OpenAI's
    newer models REJECT parameters the older ones require, and the two families are not
    distinguishable by name in any way that stays true next quarter.
        max_tokens        -> gpt-4o and friends; newer models demand max_completion_tokens
        temperature != 1  -> refused outright by the reasoning models
        response_format   -> not universally supported
    And they refuse them ONE AT A TIME, so a single retry adapts once and dies on the next complaint.

    ADAPTIVE, NOT A MODEL LIST: this reads the API's own error and answers it, so a family shipping
    tomorrow works without a code change. A hardcoded list rots silently, which is the worse failure
    because it looks like it is still working.

    Bounded at four attempts, and if an adaptation does not change the kwargs the ORIGINAL error is
    re-raised — the API's message is more useful than a wrapper saying "it kept rejecting things".

    ADAPTIVE, NOT AMNESIAC (2026-09-17). It re-discovered the same rejection on EVERY call, and
    on the voice path that is not free. Measured on a real production turn the day terra went
    live:

        17:37:44.677  POST -> 400   (max_tokens rejected)
        17:37:46.119  [MODEL_ADAPT] retrying with max_completion_tokens
        17:37:47.682  POST -> 200

    1.37s of a 3.0s coaching turn spent on a request that was always going to fail — ~45% of
    the latency, on the surface where latency is the user-felt metric. Every turn paid it.

    So a successful adaptation is REMEMBERED per model and replayed before the first attempt.
    Discovery is unchanged: an unknown model still learns by being told, which is the property
    that keeps this from rotting into a hardcoded list. The memo only skips the round trip for a
    model that has already answered the question once, in this process.

    And the memo is DISPOSABLE. If a replayed quirk leaves nothing to adapt — we pre-answered the
    complaint and the model made it anyway — the entry is discarded and the call rediscovers from
    the caller's kwargs. A memo that is written once and never re-checked turns a single wrong
    entry into a permanent failure for the process, which is a strictly worse outcome than the
    round trip it was saving.
    """
    original = dict(kwargs)
    _apply_learned_quirks(kwargs)
    replaying_memo = kwargs != original
    last_exc = None
    for _ in range(4):
        try:
            return await create_fn(**kwargs)
        except Exception as exc:
            last_exc = exc
            msg = str(exc)
            before = dict(kwargs)
            if "max_tokens" in msg and "max_completion_tokens" in msg:
                kwargs["max_completion_tokens"] = kwargs.pop("max_tokens", 2000)
            elif "temperature" in msg and ("unsupported" in msg.lower() or "does not support" in msg.lower()):
                kwargs.pop("temperature", None)
            elif "response_format" in msg and ("unsupported" in msg.lower() or "does not support" in msg.lower()):
                kwargs.pop("response_format", None)
            elif "reasoning_effort" in msg:
                # The mirror of the temperature case: the REASONING models accept this and the
                # older families reject it, and `persona_response` now sets it unconditionally
                # on the OpenAI path because leaving it off costs 14% of turns on terra. Dropping
                # it here means a route to gpt-4o still works without a model list to maintain —
                # which is the whole argument of this function.
                kwargs.pop("reasoning_effort", None)
            if kwargs == before:
                # Nothing left to adapt. If we arrived here REPLAYING A MEMO, the memo is the
                # suspect: we answered this complaint before the first attempt, and the model
                # complained anyway, so what we remembered is no longer true. Forget it and
                # rediscover from the caller's own kwargs.
                #
                # Without this, one stale entry is permanently fatal for the process. The memo is
                # written once and never re-checked, so a model that changes what it accepts — or
                # a wrong entry learned from a confusing error — would turn every subsequent call
                # for that model into this re-raise, on the voice path, until a redeploy. That is
                # a strictly worse failure than the round trip the memo exists to save, and the
                # adapter's whole argument is that it reads the API rather than trusting a list.
                if replaying_memo:
                    _MODEL_QUIRKS.pop(kwargs.get("model"), None)
                    logger.warning(
                        "[MODEL_ADAPT] %s rejected a parameter we had already adapted; "
                        "discarding the learned quirks and rediscovering",
                        kwargs.get("model"),
                    )
                    kwargs = dict(original)
                    replaying_memo = False
                    continue
                raise
            _remember_quirk(kwargs.get("model"), before, kwargs)
            logger.info("[MODEL_ADAPT] %s rejected a parameter; retrying with %s", kwargs.get("model"), sorted(kwargs))
    raise last_exc  # pragma: no cover - four distinct rejections in a row


def reasoning_tokens_from(usage: object) -> int:
    """Reasoning tokens out of an OpenAI-shaped usage object. 0 when the model emits none.

    THE BLIND SPOT THIS CLOSES (board #621, measured on 5 photos). completion_tokens is NOT all
    emitted text on a reasoning model: gpt-5.6-terra spends a MEDIAN 21% of THE READ's completion
    on reasoning, and 46% on one photo. Nothing recorded it, so "THE READ is generation-bound at
    ~1000 tokens" was true and half legible -- and the invisible half is exactly the half no
    emit-contract change can reach, which is what the #610 trimming investigation turned on.

    HERE rather than in either caller, for the reason the provider table above is here: the
    reasoner's own transports and PersonaClient both need it, they sit on opposite sides of the
    llm/reasoner boundary, and a second copy would drift the first time a provider renamed the
    field. services.llm must not import services.reasoner, so this is the shared floor.
    """
    details = getattr(usage, "completion_tokens_details", None)
    return int(getattr(details, "reasoning_tokens", 0) or 0)


# ---------------------------------------------------------------------------
# Task → model mapping
#
# These are the CURRENT models (post-N11.1). To roll out N11.2 (Mistral for
# text tasks) or N11.3 (Gemini for vision/scoring), change the provider+model
# here — no call site edits needed once callers are migrated to the router.
# ---------------------------------------------------------------------------

MODEL_ROUTES: dict[str, dict[str, str]] = {
    "intent_classification": {"provider": "openai", "model": "gpt-4o-mini"},
    # Shop search planner (services/mart/query_planner.py): writes 1-3 retail queries from the whole
    # ask before retrieval. Small and fast on purpose — it sits in front of the search on every shop
    # turn, with a 1.3s voice / 2s text timeout. Swap with MODEL_ROUTE_SHOP_QUERY_PLANNING.
    "shop_query_planning": {"provider": "openai", "model": "gpt-4o-mini"},
    # THE COACHING MODEL. History: Gemini 2.5 Flash → Haiku 4.5 (2026-05-08) → Sonnet 4.6
    # (Pass 7, 2026-06-19) → gpt-5.6-terra (2026-09-17).
    #
    # Terra shipped on an env var first — MODEL_ROUTE_PERSONA_RESPONSE on Railway — which meant
    # THE DEFAULT AND THE TRUTH WERE DIFFERENT THINGS. Every turn in production ran on terra
    # while this table said Sonnet, so a Railway service recreated, a new environment brought up
    # without the var, or anyone running the backend locally silently got a different model than
    # the one being shipped. Nothing in the logs names the model, so that divergence is invisible
    # until behaviour drifts. The default is now the thing we actually ship.
    #
    # The evidence for terra (bakeoff + tail round, see docs/plans/EURA_TERRA_COACHING_BAKEOFF_HANDOFF.md):
    #   - Marcus picked terra BLIND 4/4 on paired transcripts; the differentiator he named was
    #     that it "just talks more naturally"
    #   - §6.2 register assertions: no reproducible regression against Sonnet at HEAD, measured
    #     against a HEAD-vs-HEAD noise floor that flips 8/28 gate verdicts on its own
    #   - camera wave: terra 9/12 vs Sonnet 8/12
    #   - prompt-cache read 0% → 69.1%, ~1.8x cheaper per turn
    #   - Sonnet's "unnatural AI phrase" tic traced to reduce_em_dash_density /
    #     defuse_premature_closure firing ~20x per Sonnet run and 0x on terra
    #
    # MODEL_ROUTE_PERSONA_RESPONSE=anthropic:claude-sonnet-4-6 is the rollback, and it is a
    # Railway variable change with no deploy. The 5C.3 closure rewriter / phrase scrub / 5A
    # injections stay as safety nets either way.
    "persona_response": {"provider": "openai", "model": "gpt-5.6-terra"},
    # NOT moved with persona_response. `coaching_read` is unrouted today (its only consumers are
    # in the routing-severed generation_handlers, and the reasoner passes an explicit model=), so
    # there is no evidence for or against terra on it — and an unrouted route is exactly where an
    # unevidenced swap would sit undetected until something routes to it again.
    "coaching_read": {"provider": "anthropic", "model": "claude-sonnet-4-6"},
    # Scoring/rating/classification tasks stay on OpenAI — validated there,
    # not re-tested on Gemini yet.
    "batch_scoring": {"provider": "openai", "model": "gpt-4o-mini"},
    "scorecard": {"provider": "openai", "model": "gpt-4o-mini"},
    "rating_photo": {"provider": "openai", "model": "gpt-4o-mini"},
    "rating_items": {"provider": "openai", "model": "gpt-4o-mini"},
    "target_inference": {"provider": "openai", "model": "gpt-4o-mini"},
    "research_extraction": {"provider": "openai", "model": "gpt-4o-mini"},
    # Web mart intake (eura.style/make): reads a person's lines, pulls out what they
    # already said, asks at most one question per line. Public and called while they
    # type, so it has to be fast and cheap; structured extraction is what mini is for.
    "mart_brief_parse": {"provider": "openai", "model": "gpt-4o-mini"},
    # Knowledge-rule sourcing (board #103.4 / step B): Claude-as-2026-stylist proposes
    # mart fit rules + Eura vets them. FRONTIER tier on purpose — structured stylist
    # judgment with conditionals is the same instruction-following class as coaching
    # (Pass 5C/7), where gpt-4o-mini / Haiku hit a ceiling. Anthropic SDK path, not
    # OpenAI-compatible (knowledge_intake calls AsyncAnthropic directly).
    "knowledge_rule_sourcing": {"provider": "anthropic", "model": "claude-sonnet-4-6"},
    # Brand intake (propose/enrich/judge). FRONTIER tier — same reasoning as
    # knowledge_rule_sourcing: vetting a brand for the curated moat is structured
    # stylist judgment, above the gpt-4o-mini ceiling. SEPARATE route from
    # research_extraction so each upgrades independently.
    "brand_intake_research": {"provider": "anthropic", "model": "claude-sonnet-4-6"},
    # Mart FEED generation + holistic judging — FRONTIER tier (board #138/#140). The
    # per-step model sweep (mini / haiku / sonnet x 3 steps x 3 personas, scored on real
    # feeds) showed: need-gen on sonnet beats mini ~+2 consistently (richer, more on-taste
    # queries → better feeds; corroborated by the model-agnostic item-score), and the
    # holistic feed judge MUST be sonnet — mini/haiku rate every feed an 8 (no
    # discrimination) while sonnet separates good from mediocre (the calibration bar).
    # SEPARATE routes (env: MODEL_ROUTE_NEED_GENERATION / MODEL_ROUTE_FEED_JUDGE) so each
    # is tuned/reverted independently. The per-ITEM grader (batch_scoring) STAYS on mini —
    # the sweep showed swapping it is a no-op on output, and it's the highest-volume call.
    #
    # NEED-GEN MOVED TO gpt-5.6-terra (mart cost pass). It is the larger of the two frontier calls
    # on the live feed path — ~2000 output tokens per regen against the judge's ~600 — and it is a
    # GENERATION task, so the one thing terra cannot do (temperature != 1; the API refuses with
    # "Only the default (1)") costs least here: need-gen already ran at 0.5, and the adaptation
    # DROPS the parameter rather than failing, so this now generates at 1.0. Expect more varied
    # queries run-to-run; that is the trade, and it is visible in the feed reports.
    #
    # THE JUDGE STAYS ON SONNET, deliberately, and not out of caution. It runs at temperature 0.0
    # because it is the calibration instrument every eval report in evals/ is scored against —
    # pinning it at 1.0 makes it worse at its only job and silently breaks comparison with every
    # historical report. #138/#140 also already measured the cheap tier here: mini and haiku rate
    # every feed an 8. Move this one only against a labelled set, if at all.
    "need_generation": {"provider": "openai", "model": "gpt-5.6-terra"},
    "feed_judge": {"provider": "anthropic", "model": "claude-sonnet-4-6"},
    # Sim harness (board #283 / SIM_HARNESS_PLAN §2.4 Stage 4). sim_user_roleplay = the programmatic
    # user PLAYING the persona per turn (utterances, not judgment) — mini is plenty for in-character
    # user lines. sim_coaching_judge = the coaching-quality judge — sonnet on purpose (board #140:
    # only sonnet discriminates; mini/haiku rate everything the same). A same-family judge is
    # DIRECTIONAL not ground truth (plan D4) — the report prints that caveat. SEPARATE routes so
    # each swaps independently (env: MODEL_ROUTE_SIM_USER_ROLEPLAY / MODEL_ROUTE_SIM_COACHING_JUDGE).
    "sim_user_roleplay": {"provider": "openai", "model": "gpt-4o-mini"},
    "sim_coaching_judge": {"provider": "anthropic", "model": "claude-sonnet-4-6"},
    # Memory tasks — structured JSON, OpenAI is reliable, no reason to switch.
    "memory_extraction": {"provider": "openai", "model": "gpt-4o-mini"},  # conversational entries
    "memory_distillation": {"provider": "openai", "model": "gpt-4o-mini"},  # post-session summary
    "memory_embedding": {"provider": "openai", "model": "text-embedding-3-small"},  # Tier 2 pgvector
    # Onboarding. The seven per-turn EXTRACTORS stay on mini (`memory_extraction`):
    # they run in the ~20s while the user answers the next question, and they are
    # measurably fine at it — a rambling spoken answer yielded occupation, city,
    # three colours, the avoids and the fit note.
    #
    # The ANCHOR is a different job — one call at finalize, picking which of this
    # person's own sentences captures how they want to look. It looked like taste
    # judgement, so terra (THE TASTE's model) was the obvious call. MEASURED
    # instead, on the real transcript from the first Qwen run: mini, terra and luna
    # all select the SAME quote, in 0.9s / 1.2s / 1.4s.
    #
    # So it stays on mini. The task is narrower than it looks — choose one of six
    # short strings, returning an index — and a frontier model bought nothing
    # measurable. One transcript is one sample; if real runs start producing bad
    # picks, flip this line (or MODEL_ROUTE_ONBOARDING_ANCHOR=openai:gpt-5.6-terra)
    # and re-measure rather than assuming the bigger model fixes it.
    "onboarding_anchor": {"provider": "openai", "model": "gpt-4o-mini"},
}

# Env var override pattern: MODEL_ROUTE_<TASK_UPPER>=provider:model
# e.g., MODEL_ROUTE_INTENT_CLASSIFICATION=mistral:mistral-small-2503
# Used for A/B testing without code changes.


def _apply_env_overrides(routes: dict[str, dict[str, str]]) -> dict[str, dict[str, str]]:
    """Apply MODEL_ROUTE_<TASK> env var overrides to the route table."""
    resolved = {k: dict(v) for k, v in routes.items()}
    for task in resolved:
        env_key = f"MODEL_ROUTE_{task.upper()}"
        override = os.getenv(env_key, "")
        if not override:
            continue
        if ":" not in override:
            logger.warning(f"Invalid {env_key} format: expected 'provider:model', got {override!r}")
            continue
        provider, model = override.split(":", 1)
        if provider not in PROVIDERS:
            logger.warning(f"Invalid provider in {env_key}: {provider!r}")
            continue
        resolved[task] = {"provider": provider.strip(), "model": model.strip()}
        logger.info(f"Model route override: {task} → {provider}:{model}")
    return resolved


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def get_route(task: str) -> dict[str, str]:
    """Return the {provider, model} entry for a task (env overrides applied)."""
    routes = _apply_env_overrides(MODEL_ROUTES)
    if task not in routes:
        raise ValueError(f"Unknown task '{task}'. Valid tasks: {sorted(routes)}")
    return routes[task]


def get_model_for_task(task: str) -> str:
    """Return just the model name string for a task."""
    return get_route(task)["model"]


def get_provider_for_task(task: str) -> str:
    """Return just the provider name string for a task."""
    return get_route(task)["provider"]


def get_client(task: str, *, timeout: float | None = None) -> Any:
    """
    Return an LLM client configured for the given task.

    For OpenAI-compatible providers (openai, mistral), returns an
    AsyncOpenAI instance with the appropriate base_url and API key.

    For Google/Gemini, raises NotImplementedError — Gemini uses the
    google-genai SDK separately (see services.research.research_service
    for the pattern). The router returns config but not a client for now.

    Raises:
        ValueError: if task is unknown, or if the provider API key is missing.
        NotImplementedError: if the provider doesn't use an OpenAI-compatible API.
    """
    route = get_route(task)
    provider_name = route["provider"]
    provider_config = PROVIDERS[provider_name]

    api_key = os.getenv(provider_config["api_key_env"], "")
    if not api_key:
        raise ValueError(f"Missing {provider_config['api_key_env']} for provider '{provider_name}' (task={task})")

    if not provider_config["openai_compatible"]:
        raise NotImplementedError(
            f"Provider '{provider_name}' is not OpenAI-compatible. "
            f"Use the provider-specific SDK directly (task={task})."
        )

    # Lazy import so the router module loads even without openai installed
    from openai import AsyncOpenAI

    # 20.0s is tuned for chat-sized gpt-4o-mini calls and is NOT universal: a newer/reasoning model
    # on a longer stage times out and RETRIES rather than failing, which reads as a hang (the
    # #505/#506 regression, written up in services/reasoner/phases.py). Callers on those routes pass
    # their own ceiling; nobody who does not gets a behaviour change.
    kwargs: dict[str, Any] = {"api_key": api_key, "timeout": timeout if timeout is not None else 20.0}
    if provider_config["base_url"]:
        kwargs["base_url"] = provider_config["base_url"]

    return AsyncOpenAI(**kwargs)
