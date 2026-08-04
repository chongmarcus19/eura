"""The phase calls — THREE physical calls (board #350): A perception (gpt-4o vision),
B verdict (Sonnet 4.6 MULTIMODAL — sees A's perception AND the image), C fit (Sonnet 4.6).

Each call captures tokens_in / tokens_out / latency_ms so phase_runs is the cost graph for free
(REDLINE 3). We drop to the raw provider SDKs (OpenAI via the repo retry helper; Anthropic direct)
to capture `usage`, which the shared wrappers discard on the OpenAI path.

Returns parsed JSON dicts + PhaseRun objects. Mapping dict -> dataclass happens in pipeline.py.
"""

from __future__ import annotations

import base64
import json
import logging
import os
import time
from typing import Any

from services.llm import async_call_with_retry, get_openai_client
from services.llm.persona_client import PersonaClient

from .config import (
    FIT_MODEL,
    FIT_PROMPT_VERSION,
    PERCEPTION_MODEL,
    PERCEPTION_PROMPT_VERSION,
    SITUATION_MODEL,
    SITUATION_PROMPT_VERSION,
    VERDICT_MODEL,
    VERDICT_PROMPT_VERSION,
    VERDICT_SEES_IMAGE,
)
from .prompts import (
    build_fit_prompt,
    build_perception_prompt,
    build_situation_prompt,
    build_taste_fit_prompt,
    build_verdict_prompt,
)
from .schema import PhaseRun, SubjectBlock

logger = logging.getLogger(__name__)


class ReasonerError(RuntimeError):
    """A phase produced output the instrument cannot use (bad JSON, missing blocks)."""


def _parse_json(text: str) -> dict[str, Any]:
    cleaned = (text or "").strip()
    if cleaned.startswith("```json"):
        cleaned = cleaned.replace("```json", "").replace("```", "").strip()
    elif cleaned.startswith("```"):
        cleaned = cleaned.replace("```", "").strip()
    return json.loads(cleaned)


def _media_type(image_bytes: bytes) -> str:
    """Sniff the image media type from magic bytes (JPEG default)."""
    if image_bytes[:8].startswith(b"\x89PNG"):
        return "image/png"
    if image_bytes[:4] == b"RIFF" and image_bytes[8:12] == b"WEBP":
        return "image/webp"
    return "image/jpeg"


async def run_perception(image_bytes: bytes, subject: SubjectBlock) -> tuple[dict[str, Any], PhaseRun]:
    """Phase A — gpt-4o vision. Names what is on the body, taste-blind. Returns (perception, run)."""
    system, user = build_perception_prompt(subject)
    client = get_openai_client(model=PERCEPTION_MODEL)
    messages = client._build_vision_messages(user, [image_bytes], system, "auto")

    t0 = time.monotonic()
    resp = await async_call_with_retry(
        client.async_client,
        model=PERCEPTION_MODEL,
        messages=messages,
        max_tokens=1000,
        temperature=0.2,
        response_format={"type": "json_object"},
    )
    latency_ms = int((time.monotonic() - t0) * 1000)
    usage = getattr(resp, "usage", None)
    content = resp.choices[0].message.content or ""
    try:
        perception = _parse_json(content)
    except json.JSONDecodeError as exc:
        raise ReasonerError(f"perception returned non-JSON: {content[:300]!r}") from exc
    if "garments" not in perception:
        raise ReasonerError(f"perception missing garments: keys={list(perception.keys())}")

    run = PhaseRun(
        phase="perception",
        model=PERCEPTION_MODEL,
        prompt_version=PERCEPTION_PROMPT_VERSION,
        latency_ms=latency_ms,
        tokens_in=int(getattr(usage, "prompt_tokens", 0) or 0),
        tokens_out=int(getattr(usage, "completion_tokens", 0) or 0),
    )
    return perception, run


# Model -> provider, for the verdict override (board #545). A PREFIX table rather than a lookup of
# every model name, so a model released tomorrow works without a code change. Deliberately NARROW:
# an unrecognised prefix RAISES rather than defaulting, because silently sending "gpt-5.6-terra" to
# Anthropic produces a confusing auth/model error four frames away from the actual mistake.
# `provider=` on the call escapes the heuristic entirely for anything exotic.
_MODEL_PROVIDER_PREFIXES: tuple[tuple[str, str], ...] = (
    ("claude-", "anthropic"),
    ("gpt-", "openai"),
    ("o1", "openai"),
    ("o3", "openai"),
    ("o4", "openai"),
)


def provider_for_model(model: str) -> str:
    """Which SDK speaks to this model. Raises on an unknown prefix — see the table above."""
    m = (model or "").strip().lower()
    for prefix, provider in _MODEL_PROVIDER_PREFIXES:
        if m.startswith(prefix):
            return provider
    raise ReasonerError(
        f"cannot infer a provider for model={model!r}. Known prefixes: "
        f"{', '.join(p for p, _ in _MODEL_PROVIDER_PREFIXES)}. "
        f"Pass provider= explicitly to override."
    )


async def _verdict_via_anthropic(system: str, user: str, image_bytes: bytes, model: str) -> tuple[str, int, int, int]:
    """Anthropic multimodal. Returns (text, latency_ms, tokens_in, tokens_out)."""
    from anthropic import AsyncAnthropic

    content: list[dict[str, Any]] = [{"type": "text", "text": user}]
    if VERDICT_SEES_IMAGE and image_bytes:
        content.append(
            {
                "type": "image",
                "source": {
                    "type": "base64",
                    "media_type": _media_type(image_bytes),
                    "data": base64.standard_b64encode(image_bytes).decode("ascii"),
                },
            }
        )

    client = AsyncAnthropic(api_key=os.getenv("ANTHROPIC_API_KEY"), timeout=60.0)
    t0 = time.monotonic()
    try:
        resp = await client.messages.create(
            model=model,
            max_tokens=2000,
            temperature=0.2,
            system=system,
            messages=[{"role": "user", "content": content}],
        )
    finally:
        await client.close()
    latency_ms = int((time.monotonic() - t0) * 1000)
    text = "".join(getattr(b, "text", "") or "" for b in resp.content if getattr(b, "type", "") == "text")
    usage = getattr(resp, "usage", None)
    return text, latency_ms, int(getattr(usage, "input_tokens", 0) or 0), int(getattr(usage, "output_tokens", 0) or 0)


async def _verdict_via_openai(system: str, user: str, image_bytes: bytes, model: str) -> tuple[str, int, int, int]:
    """OpenAI-compatible multimodal — the same shape run_perception already uses for gpt-4o.

    The image is built here rather than through OpenAIClient._build_vision_messages because that
    helper hardcodes `data:image/jpeg`, and B is handed whatever the camera or Drive produced. A PNG
    labelled as JPEG is the kind of thing that works until it does not.
    """
    content: list[dict[str, Any]] = [{"type": "text", "text": user}]
    if VERDICT_SEES_IMAGE and image_bytes:
        b64 = base64.standard_b64encode(image_bytes).decode("ascii")
        content.append(
            {
                "type": "image_url",
                "image_url": {"url": f"data:{_media_type(image_bytes)};base64,{b64}", "detail": "auto"},
            }
        )
    messages = [{"role": "system", "content": system}, {"role": "user", "content": content}]

    client = get_openai_client(model=model)
    t0 = time.monotonic()

    # OpenAI's newer models REJECT the parameters the older ones require, and the two families are
    # not distinguishable by name in any way that will still be true next quarter:
    #   max_tokens        -> gpt-4o and friends; newer models demand max_completion_tokens
    #   temperature != 1  -> rejected outright by the reasoning models (the Kimi probe hit this too)
    # gpt-5.6-terra rejected max_tokens on its very first real call here, so this is not theoretical.
    #
    # ADAPTIVE rather than a hardcoded model list: try the standard kwargs, and on a 400 that names
    # the offending parameter, drop or rename it and retry ONCE. A list would rot silently the next
    # time a family ships; this reads the API's own complaint.
    kwargs: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "max_tokens": 2000,
        "temperature": 0.2,
        "response_format": {"type": "json_object"},
    }
    # BOUNDED LOOP, not a single retry: gpt-5.6-terra rejected max_tokens, and then rejected
    # temperature on the very next attempt. A model family can refuse several parameters and it
    # refuses them ONE AT A TIME, so one adaptation is not enough. Capped at len(kwargs) so a
    # persistent 400 cannot spin.
    resp = None
    for _ in range(4):
        try:
            resp = await async_call_with_retry(client.async_client, **kwargs)
            break
        except Exception as exc:
            msg = str(exc)
            before = dict(kwargs)
            if "max_tokens" in msg and "max_completion_tokens" in msg:
                kwargs["max_completion_tokens"] = kwargs.pop("max_tokens", 2000)
            elif "temperature" in msg and ("unsupported" in msg.lower() or "does not support" in msg.lower()):
                kwargs.pop("temperature", None)
            elif "response_format" in msg and ("unsupported" in msg.lower() or "does not support" in msg.lower()):
                kwargs.pop("response_format", None)
            if kwargs == before:
                raise  # not a parameter complaint we know how to answer — surface it
            logger.info("[REASONER_MODEL_ADAPT] %s rejected a parameter; retrying with %s", model, sorted(kwargs))
    if resp is None:
        raise ReasonerError(f"{model} kept rejecting parameters after 4 attempts; last kwargs={sorted(kwargs)}")

    latency_ms = int((time.monotonic() - t0) * 1000)
    text = resp.choices[0].message.content or ""
    usage = getattr(resp, "usage", None)
    return (
        text,
        latency_ms,
        int(getattr(usage, "prompt_tokens", 0) or 0),
        int(getattr(usage, "completion_tokens", 0) or 0),
    )


async def call_verdict_llm(
    system: str,
    user: str,
    image_bytes: bytes,
    *,
    prompt_version: str = VERDICT_PROMPT_VERSION,
    model: str | None = None,
    provider: str | None = None,
) -> tuple[dict[str, Any], PhaseRun]:
    """Prompt-agnostic AND provider-agnostic verdict call: attaches the image (multimodal), parses
    JSON, records a PhaseRun. The shipping run_verdict builds the taste-BLIND prompt and calls this;
    the negative control (negative_control.py) builds a taste-INJECTED prompt and calls this too, so
    the SDK mechanics live once and the taste-injection text never enters this module or prompts.py.

    PROVIDER-AGNOSTIC as of board #545/#547. B was hand-wired to the Anthropic SDK with an
    Anthropic-shaped image block, so probing an OpenAI model on THE READ — the layer that is 60-65%
    of wall clock and therefore the whole latency question — was not a parameter but a rewrite. Now
    `model=` picks the model and the provider follows from it, so Terra, Sol, Opus and Haiku are all
    one argument.

    DEFAULT UNCHANGED: model=None means VERDICT_MODEL (Sonnet) on the Anthropic path, byte-identical
    to before. This is a knob for A/B probes, not a behaviour change.

    THE JSON CONTRACT IS ENFORCED IN ONE PLACE, below, for BOTH providers. That is the point of the
    split: a model that cannot hold the emit contract must fail the same way whoever serves it, or
    an A/B comparison is measuring the harness instead of the model.
    """
    model = model or VERDICT_MODEL
    provider = provider or provider_for_model(model)

    if provider == "anthropic":
        text, latency_ms, tokens_in, tokens_out = await _verdict_via_anthropic(system, user, image_bytes, model)
    else:
        text, latency_ms, tokens_in, tokens_out = await _verdict_via_openai(system, user, image_bytes, model)

    try:
        verdict_block = _parse_json(text)
    except json.JSONDecodeError as exc:
        # Reasoning models return an EMPTY string when they exhaust max_tokens on internal thinking
        # (the Kimi probe hit exactly this and it reads as a JSON error, not as truncation). Say so,
        # so the next person does not go looking for a malformed brace that is not there.
        hint = " (empty response — the model may have spent max_tokens before emitting)" if not text.strip() else ""
        raise ReasonerError(f"verdict from {model} returned non-JSON{hint}: {text[:300]!r}") from exc
    if "verdict" not in verdict_block or "mechanics" not in verdict_block:
        raise ReasonerError(f"verdict_block from {model} missing keys: {list(verdict_block.keys())}")

    run = PhaseRun(
        phase="verdict",
        model=model,
        prompt_version=prompt_version,
        latency_ms=latency_ms,
        tokens_in=tokens_in,
        tokens_out=tokens_out,
    )
    return verdict_block, run


async def run_verdict(
    image_bytes: bytes,
    subject: SubjectBlock,
    perception: dict[str, Any],
    mechanics_knowledge_text: str = "",
    model: str | None = None,
) -> tuple[dict[str, Any], PhaseRun]:
    """Phase B — Sonnet 4.6, MULTIMODAL. Receives A's perception AND the image (VERDICT_SEES_IMAGE),
    so B is not a text-only judge reasoning over prose (#350). Returns (verdict_block, run).

    TASTE-BLIND: build_verdict_prompt carries no taste_identity. Uses the Anthropic SDK directly
    (via call_verdict_llm): PersonaClient is text-only, and attaching an image block IS a parameter,
    not new infrastructure (#350). If a run must fall back to text-only, set VERDICT_SEES_IMAGE=False
    — the run then records model but no image, flagged as a known limit.
    """
    system, user = build_verdict_prompt(subject, perception, mechanics_knowledge_text)
    return await call_verdict_llm(system, user, image_bytes, model=model)


async def _call_fit(system: str, user: str) -> tuple[dict[str, Any], PhaseRun]:
    """Shared Sonnet fit-call core (used by both the outfit_photo and taste_fit paths)."""
    client = PersonaClient("coaching_read")  # Sonnet 4.6, no 150-token cap (unlike persona_response)
    try:
        result = await client.analyze_with_text_async(
            prompt=user,
            system_message=system,
            max_tokens=2000,
            temperature=0.3,
        )
    finally:
        await client.close()

    latency_ms = int(client.last_call_ms or 0)
    cache = result.get("_cache") or {}
    fit_block = {k: v for k, v in result.items() if not k.startswith("_")}
    if "direction_alignment" not in fit_block:
        raw = result.get("response", fit_block)
        raise ReasonerError(f"fit call did not return a fit_block: {str(raw)[:300]!r}")
    # Cluster R commit A. Defaulting register to "agree" rather than "steer" is deliberate: a model
    # that omits the field has told us nothing, and inventing an objection out of a missing value is
    # exactly the nitpicking failure #377 §2 named.
    fit_block.setdefault("taste_why", "")
    # Board #536 bug 3: an empty taste_why is now a PROMPT MISS, not a licensed state. The contract
    # used to permit "" on an agree turn, which made the field ambiguous — "nothing to hold" and "the
    # model forgot" looked identical and neither was distinguishable from the other. The prompt now
    # requires it always, so log the misses rather than papering over them.
    #
    # DELIBERATELY NOT SYNTHESISED from enhancement/recognition, which was the other option on the
    # table. Composing a reason out of adjacent fields is manufacturing one, and removing exactly
    # that is what Cluster R commit B was for. An absent reason must stay visibly absent — the
    # advisor already omits the line, so coaching says nothing rather than something invented.
    if not str(fit_block.get("taste_why") or "").strip():
        import logging as _logging

        _logging.getLogger(__name__).info(
            "[REASONER_TASTE_WHY] empty | register=%s | the prompt asked for it and the model skipped it",
            fit_block.get("register"),
        )
    if fit_block.get("register") not in ("direct", "steer", "agree"):
        fit_block["register"] = "agree"

    phase_run = PhaseRun(
        phase="fit",
        model=FIT_MODEL,
        prompt_version=FIT_PROMPT_VERSION,
        latency_ms=latency_ms,
        tokens_in=int(cache.get("input", 0) or 0),
        tokens_out=int(cache.get("output", 0) or 0),
    )
    return fit_block, phase_run


async def run_fit(
    verdict_block: dict[str, Any],
    taste_identity_text: str,
    closet_matches: list[dict[str, Any]],
    taste_brand_knowledge_text: str = "",
    utterance: str | None = None,
) -> tuple[dict[str, Any], PhaseRun]:
    """The serial Sonnet fit call (outfit_photo path). Sees B's breaks -> fixes are targeted."""
    system, user = build_fit_prompt(
        verdict_block,
        taste_identity_text,
        closet_matches,
        taste_brand_knowledge_text,
        utterance,
    )
    return await _call_fit(system, user)


async def run_situation(
    perception: dict[str, Any],
    occasion: str | None,
    weather: str | None = None,
    conversation: list[str] | tuple[str, ...] | None = None,
    setting_facts: dict[str, str] | None = None,
) -> tuple[dict[str, Any], PhaseRun]:
    """Phase S (board #435 §5) — OCCASION FIT, a SEPARATE read from the garment verdict. Sees the
    garments (from perception) + occasion + weather + (e) the recent user turns + (#530) the setting
    facts he gave in earlier sessions, never B's verdict, so it cannot inherit or contradict garment
    quality. Runs PARALLEL to B (both need only perception). A parse miss defaults to
    occasion_fit='on' — a malformed situation read must never wrongly veto a good outfit."""
    system, user = build_situation_prompt(perception, occasion, weather, conversation, setting_facts)
    client = PersonaClient("coaching_read")  # Sonnet; parallel to B so no added wall-clock
    try:
        result = await client.analyze_with_text_async(
            prompt=user, system_message=system, max_tokens=400, temperature=0.2
        )
    finally:
        await client.close()

    latency_ms = int(client.last_call_ms or 0)
    cache = result.get("_cache") or {}
    block = {k: v for k, v in result.items() if not k.startswith("_")}
    if "occasion_fit" not in block:
        block = _parse_json(str(result.get("response", ""))) or {}
    block.setdefault("occasion_fit", "on")
    block.setdefault("what_clashes", "")
    block.setdefault("bridge", "")
    block.setdefault("needs_clarification", False)
    block.setdefault("hinges_on", "")
    block.setdefault("clarifying_question", "")
    block.setdefault("context_used", "")  # (e) the setting facts it took from conversation

    phase_run = PhaseRun(
        phase="situation",
        model=SITUATION_MODEL,
        prompt_version=SITUATION_PROMPT_VERSION,
        latency_ms=latency_ms,
        tokens_in=int(cache.get("input", 0) or 0),
        tokens_out=int(cache.get("output", 0) or 0),
    )
    return block, phase_run


async def run_taste_fit(
    subject: SubjectBlock,
    taste_identity_text: str,
    taste_brand_knowledge_text: str = "",
) -> tuple[dict[str, Any], PhaseRun]:
    """The taste_fit adapter — straight into C, no A/B (§10). perception/verdict_block stay null."""
    system, user = build_taste_fit_prompt(subject, taste_identity_text, taste_brand_knowledge_text)
    return await _call_fit(system, user)
