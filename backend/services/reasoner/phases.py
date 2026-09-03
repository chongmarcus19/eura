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

# ONE model->provider table, shared with THE TASTE's override (board #549). Two copies would drift
# the first time a model family shipped.
from services.llm.model_router import call_openai_adaptive, provider_for_model, reasoning_tokens_from
from services.llm.persona_client import PersonaClient

from .config import (
    FIT_MODEL,
    FIT_PROMPT_VERSION,
    FLOOR_MODEL,
    FLOOR_PROMPT_VERSION,
    OBSERVATION_ROOM_MODEL,
    OBSERVATION_ROOM_PROMPT_VERSION,
    PERCEPTION_MODEL,
    PERCEPTION_PROMPT_VERSION,
    SITUATION_MODEL,
    SITUATION_PROMPT_VERSION,
    VERDICT_MODEL,
    VERDICT_PROMPT_VERSION,
    FIT_READ_PROMPT_VERSION,
    VERDICT_SEES_IMAGE,
)
from .prompts import (
    build_fit_prompt,
    build_floor_prompt,
    build_observation_room_prompt,
    build_perception_prompt,
    build_situation_prompt,
    build_taste_fit_prompt,
    build_verdict_prompt,
)
from .schema import PhaseRun, SubjectBlock

logger = logging.getLogger(__name__)


class ReasonerError(RuntimeError):
    """A phase produced output the instrument cannot use (bad JSON, missing blocks)."""


class ReasonerRefusal(ReasonerError):
    """The MODEL declined the frame. Not a schema break, and the difference is the whole point.

    Measured 2026-08-30 against the round's schema-failure telemetry: 7 of 8 real failures were
    photos with no garment in them (a dog, a landscape, a black frame), and every one arrived as
    `content = ""` with `finish_reason = "stop"`, `completion_tokens = 10`, and
    `message.refusal = "I'm sorry, I can't help with that."`. **The API said exactly why and we
    threw the field away** — `resp.choices[0].message.content or ""` never looks at `.refusal` —
    so a refusal was reported as non-JSON and blamed on max_tokens by the hint below.

    That blame was doubly wrong: the max_tokens hypothesis was already KILLED by measurement in
    `call_verdict_llm` (median 258 out of 2000), one screen down in this same file, and a refusal
    spends ten tokens rather than two thousand.

    A subclass, not a sibling: every existing `except ReasonerError` site keeps catching it, so
    the failure posture does not move. Only the NAME moves, and the name is the finding.
    """


def _refusal_of(resp: Any) -> str | None:
    """The refusal string on an OpenAI-shaped response, or None.

    Guarded at every hop — an older SDK, a provider behind an OpenAI-compatible shim, or a fake in
    a test has no `.refusal`, and a missing field must read as `no refusal` rather than raise. A
    populated-but-blank value is also None: it carries no information.
    """
    try:
        return (getattr(resp.choices[0].message, "refusal", None) or "").strip() or None
    except Exception:  # pragma: no cover — a response shape we do not model is not a refusal
        return None


def _parse_json(text: str) -> dict[str, Any]:
    cleaned = (text or "").strip()
    if cleaned.startswith("```json"):
        cleaned = cleaned.replace("```json", "").replace("```", "").strip()
    elif cleaned.startswith("```"):
        cleaned = cleaned.replace("```", "").strip()
    return json.loads(cleaned)


def _looks_like_an_image(image_bytes: bytes) -> bool:
    """Does this actually start like a JPEG, PNG or WEBP.

    `_media_type` DEFAULTS to image/jpeg for anything it does not recognise, which is right for a
    caller that already knows it holds an image and wrong for one deciding whether to send it.
    """
    if not image_bytes or len(image_bytes) < 64:
        return False
    return (
        image_bytes[:3] == b"\xff\xd8\xff"
        or image_bytes[:4] == b"\x89PNG"
        or (image_bytes[:4] == b"RIFF" and image_bytes[8:12] == b"WEBP")
    )


def _media_type(image_bytes: bytes) -> str:
    """Sniff the image media type from magic bytes (JPEG default)."""
    if image_bytes[:8].startswith(b"\x89PNG"):
        return "image/png"
    if image_bytes[:4] == b"RIFF" and image_bytes[8:12] == b"WEBP":
        return "image/webp"
    return "image/jpeg"


# THE REASONER'S OPENAI CALLS NEED A LONGER CEILING THAN CHAT DOES.
#
# services.llm's default is 20.0s, tuned for chat-sized calls, with _MAX_RETRIES=3 on top. THE READ
# on gpt-5.6-terra MEASURES 11.7-18.8s -- its tail sits within ~1.2s of that ceiling, so a slow run
# does not fail fast, it times out and RETRIES: 20 +1s +20 +2s +20 = ~63s minimum, before the SDK's
# own retries multiply it further. That reads as a hang, not an error.
#
# This is a REGRESSION I SHIPPED WITH TERRA (#505/#506) and did not notice: THE READ used to be
# Sonnet through AsyncAnthropic(timeout=60.0) a few lines below. Making it provider-agnostic moved
# it onto the OpenAI path and silently cut its ceiling to a third, under a model whose measured tail
# does not fit. 90s matches the Anthropic side's intent with headroom for a bad run.
REASONER_REQUEST_TIMEOUT_S = 90.0


async def run_perception(image_bytes: bytes, subject: SubjectBlock) -> tuple[dict[str, Any], PhaseRun]:
    """Phase A — gpt-4o vision. Names what is on the body, taste-blind. Returns (perception, run)."""
    system, user = build_perception_prompt(subject)
    client = get_openai_client(model=PERCEPTION_MODEL, timeout=REASONER_REQUEST_TIMEOUT_S)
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
        reasoning_tokens=reasoning_tokens_from(usage),
    )
    return perception, run


async def _verdict_via_anthropic(
    system: str, user: str, image_bytes: bytes, model: str
) -> tuple[str, int, int, int, int]:
    """Anthropic multimodal. Returns (text, latency_ms, tokens_in, tokens_out, reasoning_tokens).

    The image is attached whenever image_bytes is non-empty. VERDICT_SEES_IMAGE is applied by
    call_verdict_llm, its owner, rather than here (board #571): this helper now also serves the
    merged OBSERVATION+ROOM call, and a flag meant to let THE READ fall back to text-only must not
    be able to blind the stage whose entire job is looking at the photo.
    """
    from anthropic import AsyncAnthropic

    content: list[dict[str, Any]] = [{"type": "text", "text": user}]
    if image_bytes:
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
    # Symmetrical with the OpenAI twin. Anthropic spells a decline as a stop_reason rather than a
    # message field, and carries no text with it. Guarded with getattr because an SDK that predates
    # the value simply never matches — an unknown stop_reason is not a refusal.
    if str(getattr(resp, "stop_reason", "") or "").lower() == "refusal":
        raise ReasonerRefusal(f"{model} declined the frame: stop_reason=refusal")
    text = "".join(getattr(b, "text", "") or "" for b in resp.content if getattr(b, "type", "") == "text")
    usage = getattr(resp, "usage", None)
    # 0 reasoning tokens, and that is a FACT about this path rather than a placeholder: Anthropic
    # extended thinking is not enabled here, so there are none to report. The OpenAI twin returns a
    # real number, and both return the same arity so no caller has to know which provider ran.
    return (
        text,
        latency_ms,
        int(getattr(usage, "input_tokens", 0) or 0),
        int(getattr(usage, "output_tokens", 0) or 0),
        0,
    )


async def _verdict_via_openai(system: str, user: str, image_bytes: bytes, model: str) -> tuple[str, int, int, int, int]:
    """OpenAI-compatible multimodal — the same shape run_perception already uses for gpt-4o.

    The image is built here rather than through OpenAIClient._build_vision_messages because that
    helper hardcodes `data:image/jpeg`, and B is handed whatever the camera or Drive produced. A PNG
    labelled as JPEG is the kind of thing that works until it does not.
    """
    content: list[dict[str, Any]] = [{"type": "text", "text": user}]
    if image_bytes:  # VERDICT_SEES_IMAGE is applied by call_verdict_llm — see the Anthropic twin
        b64 = base64.standard_b64encode(image_bytes).decode("ascii")
        content.append(
            {
                "type": "image_url",
                "image_url": {"url": f"data:{_media_type(image_bytes)};base64,{b64}", "detail": "auto"},
            }
        )
    messages = [{"role": "system", "content": system}, {"role": "user", "content": content}]

    client = get_openai_client(model=model, timeout=REASONER_REQUEST_TIMEOUT_S)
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
    resp = await call_openai_adaptive(lambda **kw: async_call_with_retry(client.async_client, **kw), **kwargs)

    latency_ms = int((time.monotonic() - t0) * 1000)
    if (_refused := _refusal_of(resp)) is not None:
        # RAISED, not returned, and deliberately not swallowed here: the two callers each wrap this
        # in their own bounded content retry, because a refusal is not always deterministic. Probed
        # 2026-08-30 over three trials per frame: the dog refused 3/3, the landscape refused 1/2 —
        # same photo, same prompt, one call apart. So neither `retry always` nor `never retry` is
        # right on its own; retry once and say what happened is.
        raise ReasonerRefusal(f"{model} declined the frame: {_refused[:200]!r}")
    text = resp.choices[0].message.content or ""
    usage = getattr(resp, "usage", None)
    return (
        text,
        latency_ms,
        int(getattr(usage, "prompt_tokens", 0) or 0),
        int(getattr(usage, "completion_tokens", 0) or 0),
        reasoning_tokens_from(usage),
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
    # THE READ's text-only fallback lives here, at its owner, not inside the shared transport.
    image_bytes = image_bytes if VERDICT_SEES_IMAGE else b""

    async def _call() -> tuple[str, int, int, int, int]:
        if provider == "anthropic":
            return await _verdict_via_anthropic(system, user, image_bytes, model)
        return await _verdict_via_openai(system, user, image_bytes, model)

    # F3 — ONE BOUNDED CONTENT RETRY. `async_call_with_retry` covers TRANSPORT (rate limits,
    # timeouts, 5xx); a 200 carrying malformed or incomplete JSON was never retried, and that is
    # the failure actually seen in the wild: `verdict_block from gpt-4o missing keys` on three
    # independent surfaces — Phase C runs 5 and 11, six A4 cells, and the audit's
    # product_screenshot family.
    #
    # IT IS NONDETERMINISTIC, WHICH IS WHY A RETRY IS THE RIGHT SHAPE. Phase C runs 5 and 13 are
    # the same photo and the same pack, one failing and one succeeding.
    #
    # THE max_tokens HYPOTHESIS IS DEAD AND THIS IS NOT A BUDGET FIX. The empty-response hint
    # below blames max_tokens and board #16 flagged it as worth testing. Measured over the twelve
    # Phase C photo turns: verdict `tokens_out` median 258, p90 270, max 275 against a 2000 cap;
    # perception max 551. Successful calls use a seventh of the budget, so an empty response is
    # not truncation. Reported as a kill.
    #
    # ONE attempt, not a loop. A persistent failure is a real signal, and burying it under three
    # retries would cost latency on every genuine break to hide a defect worth seeing.
    last_error = ""
    # A2 — WHICH KIND OF FAILURE THE LAST ATTEMPT WAS. Carried because the raise below used to
    # construct a bare `ReasonerError`, which threw the subclass away and with it the only signal
    # that separates "the model declined this frame" from "the model broke". See the raise.
    last_was_refusal = False
    verdict_block = None
    for attempt in (1, 2):
        try:
            text, latency_ms, tokens_in, tokens_out, reasoning = await _call()
        except ReasonerRefusal as _ref:
            # A REFUSAL IS A CONTENT FAILURE, so it belongs inside F3's retry rather than past it.
            # It reaches here as an exception only because the 5-tuple has eight monkeypatch sites
            # across the suite and widening it to carry one diagnostic would have been the more
            # invasive change, not the safer one.
            last_error = str(_ref)
            last_was_refusal = True
            if attempt == 1:
                logger.warning("[REASONER_RETRY] stage=verdict attempt=1 refused: %s", last_error)
                continue
            break
        try:
            parsed = _parse_json(text)
        except json.JSONDecodeError:
            # Reasoning models return an EMPTY string when they exhaust max_tokens on internal
            # thinking (the Kimi probe hit exactly this and it reads as a JSON error, not as
            # truncation). Say so, so the next person does not go looking for a malformed brace
            # that is not there.
            hint = " (empty response — the model may have spent max_tokens before emitting)" if not text.strip() else ""
            last_error = f"verdict from {model} returned non-JSON{hint}: {text[:300]!r}"
            last_was_refusal = False
        else:
            if "verdict" in parsed and "mechanics" in parsed:
                verdict_block = parsed
                break
            last_error = f"verdict_block from {model} missing keys: {list(parsed.keys())}"
            last_was_refusal = False
        if attempt == 1:
            # LOGGED WHETHER OR NOT THE RETRY SAVES IT. A retry that silently rescues a call
            # turns a measurable defect rate into an invisible one, and the pre-fix rate is
            # exactly what F3 has to report against.
            logger.warning("[REASONER_RETRY] stage=verdict attempt=1 failed: %s", last_error)
    if verdict_block is None:
        raise (ReasonerRefusal if last_was_refusal else ReasonerError)(last_error)

    run = PhaseRun(
        phase="verdict",
        model=model,
        prompt_version=prompt_version,
        latency_ms=latency_ms,
        tokens_in=tokens_in,
        tokens_out=tokens_out,
        reasoning_tokens=reasoning,
    )
    return verdict_block, run


# ---------------------------------------------------------------------------
# K12 — THE FOCUSED FIT CALL. One vision question, asked on its own.
#
# WHY IT EXISTS. K1 established that the physical fit claim is the only layer of the read that is
# not reproducible -- 0 of 12 cells, modal agreement 0.49 -- while every categorical field sits at
# 0.93 to 1.00. Resolution and sampling were both tested and neither is the cause, and the model is
# demonstrably capable: asked the SAME question on the SAME photo as a standalone closed question it
# agrees 0.90. Putting that same closed list into the shipping emit contract recovered none of it.
# The variable is how much else the call is being asked at the same time.
#
# MEASURED, n=10 on six photos, against the bundle's 0.80 on the hem:
#     gpt-4o      one field      0.98   p50 1.5s
#     gpt-4o      ten fields     0.96   p50 3.7s   p90 11.2s
#     gpt-4o-mini ten fields     0.97   p50 2.1s   p90  3.8s   <- shipped
#     sonnet-4.6  ten fields     0.91   p50 2.9s   and twice the cost
#
# SO FOCUS IS ABOUT TOPIC, NOT FIELD COUNT -- ten fields hold what one field holds, and that was the
# open question worth answering before building this. And the cost surprise is worth recording:
# gpt-4o-mini bills 30,429 prompt tokens against gpt-4o's 2,028 for the same image, an image-token
# multiplier that almost exactly cancels its lower per-token price. It is 24% cheaper, not free.
FIT_READ_MODEL = "gpt-4o-mini"


async def run_fit_read(image_bytes: bytes, model: str | None = None) -> tuple[dict[str, Any], PhaseRun]:
    """Phase A2 — how each garment physically sits, and nothing else.

    Sees the image and NOTHING ELSE: no perception, no occasion, no taste. That is the whole design
    -- every extra thing in the call is what took the same question from 0.96 to 0.80.
    """
    from .prompts import FIT_READ_SYSTEM, build_fit_read_prompt

    t0 = time.time()
    system, user = FIT_READ_SYSTEM, build_fit_read_prompt()
    prompt_tok = completion_tok = 0
    parsed: dict[str, Any] = {}
    # DON'T SPEND A VISION CALL ON SOMETHING THAT IS NOT AN IMAGE. The provider rejects it with a
    # 400 either way, so this only decides whether the round trip is paid for first. It matters
    # because this call is DEFAULT ON and additive: it is the one stage whose failure is expected
    # to be routine rather than exceptional.
    if not _looks_like_an_image(image_bytes):
        logger.info("[FIT_READ] no usable image, skipping the call")
        return {}, PhaseRun(
            phase="fit_read",
            model=model or FIT_READ_MODEL,
            prompt_version=FIT_READ_PROMPT_VERSION,
            latency_ms=0,
            tokens_in=0,
            tokens_out=0,
        )
    # NEVER RAISES, AND THE TRANSPORT HALF OF THAT WAS MISSING UNTIL THE TESTS FOUND IT. The first
    # version wrapped only the JSON parse, so a 400, a timeout or a rate limit on THIS call would
    # take down the whole turn -- an additive channel failing the thing it was added beside. That
    # was latent while the flag was off and became a production risk the moment it defaulted on.
    # Thirteen existing reasoner tests caught it, which is what they are for.
    try:
        raw, prompt_tok, completion_tok, _rt, _rc = await _verdict_via_openai(
            system, user, image_bytes, model or FIT_READ_MODEL
        )
        start, end = raw.index("{"), raw.rindex("}") + 1
        parsed = json.loads(raw[start:end])
    except (ValueError, json.JSONDecodeError):
        logger.warning("[FIT_READ] unparseable response, degrading to no fit data")
    except Exception as e:  # noqa: BLE001 - transport, auth, rate limit, anything
        logger.warning("[FIT_READ] call failed (%s), degrading to no fit data: %s", type(e).__name__, e)
    return parsed, PhaseRun(
        phase="fit_read",
        model=model or FIT_READ_MODEL,
        prompt_version=FIT_READ_PROMPT_VERSION,
        latency_ms=int((time.time() - t0) * 1000),
        tokens_in=prompt_tok,
        tokens_out=completion_tok,
    )


async def run_verdict(
    image_bytes: bytes,
    subject: SubjectBlock,
    perception: dict[str, Any] | None,
    mechanics_knowledge_text: str = "",
    model: str | None = None,
    subject_constraint: str = "",
    fit_read: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], PhaseRun]:
    """Phase B — Sonnet 4.6, MULTIMODAL. Receives A's perception AND the image (VERDICT_SEES_IMAGE),
    so B is not a text-only judge reasoning over prose (#350). Returns (verdict_block, run).

    TASTE-BLIND: build_verdict_prompt carries no taste_identity. Uses the Anthropic SDK directly
    (via call_verdict_llm): PersonaClient is text-only, and attaching an image block IS a parameter,
    not new infrastructure (#350). If a run must fall back to text-only, set VERDICT_SEES_IMAGE=False
    — the run then records model but no image, flagged as a known limit.
    """
    system, user = build_verdict_prompt(subject, perception, mechanics_knowledge_text, subject_constraint, fit_read)
    return await call_verdict_llm(system, user, image_bytes, model=model)


async def _call_fit(system: str, user: str, model: str | None = None) -> tuple[dict[str, Any], PhaseRun]:
    """Shared fit-call core (used by both the outfit_photo and taste_fit paths).

    `model` overrides the route for an A/B probe (board #549), symmetrical with THE READ's
    override. None = the coaching_read route, i.e. Sonnet, unchanged.
    """
    # FIT_MODEL, not the bare coaching_read route: that route is ALSO used by
    # mira_controller.coaching_read_llm (the prod outfit narrator) and by THE ROOM. Routing THE
    # TASTE through its own config constant means changing this layer's model cannot silently swap
    # the model under two surfaces nobody probed.
    client = PersonaClient("coaching_read", model=model or FIT_MODEL)  # no 150-token cap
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
        model=client.model,
        prompt_version=FIT_PROMPT_VERSION,
        latency_ms=latency_ms,
        tokens_in=int(cache.get("input", 0) or 0),
        tokens_out=int(cache.get("output", 0) or 0),
        reasoning_tokens=int(cache.get("reasoning", 0) or 0),
    )
    return fit_block, phase_run


async def run_fit(
    verdict_block: dict[str, Any],
    taste_identity_text: str,
    closet_matches: list[dict[str, Any]],
    taste_brand_knowledge_text: str = "",
    utterance: str | None = None,
    model: str | None = None,
    room_floor: str | None = None,
) -> tuple[dict[str, Any], PhaseRun]:
    """The serial fit call (outfit_photo path). Sees B's breaks -> fixes are targeted.

    `room_floor` is V3: the floor resolved by THE ROOM, replacing THE READ's own occasion_floor as
    the formality signal THE TASTE reaches `direct` on.

    `model` overrides the route for an A/B probe (board #549). None = Sonnet, unchanged."""
    system, user = build_fit_prompt(
        verdict_block,
        taste_identity_text,
        closet_matches,
        taste_brand_knowledge_text,
        utterance,
        room_floor=room_floor,
    )
    return await _call_fit(system, user, model)


# THE context_used FIELD-POPULATION CONTRACT (board #575/#586), IN CODE RATHER THAN IN THE PROMPT.
#
# The field is graded on every `said` test — #566 established that `said` REINFORCES THE ROOM's read
# rather than flipping occasion_fit, so this is the only place its effect is visible — and it was
# arriving empty half the time. At that rate "read the input and ignored it" and "never received it"
# are indistinguishable, and no said test is gradeable.
#
# THE PROMPT VERSION OF THIS FIX MOVED THE VERDICT, AND WAS MEASURED DOING SO. Asking the model to
# always write the field (and to write "none" when it had nothing) flipped biz_casul + "a night out"
# with no said from `on` 8/9 to `borderline` 8/9 — n=6 per arm in one sitting, plus n=3 earlier. It
# pushed AGAINST rule 3, which explicitly defaults casual/social occasions to 'on' and names "a
# night out". Made to articulate that it knew nothing about the setting, the model graded more
# cautiously. That is a chain-of-thought effect, exactly the risk raised at #574 and adopted at #586
# as the standing rule for this layer: anything that makes THE ROOM write something out before it
# grades is a judgement change until measured otherwise.
#
# So the prompt is byte-identical to before and the contract lives HERE. Code already knows the one
# thing the grader needs and the model cannot be trusted to report: whether `said` was provided at
# all. Filling the field from that is reporting in the literal sense — it cannot reach the model,
# so it cannot reach the verdict.
_CTX_NOTHING_SAID = "none — nothing was said this turn"
_CTX_NOTHING_RELEVANT = "none — he spoke, but nothing in it bore on the setting"


_floor_cache: dict[tuple, Any] = {}


async def run_floor(
    occasion: str | None,
    setting_facts: dict[str, str] | None = None,
    model: str | None = None,
):
    """STEP 1 — what the occasion DEMANDS. Text-only, no image, no garments (board #581/#585).

    Returns (OccasionFloor | None, PhaseRun | None). None when no occasion was stated: there is no
    room to have requirements, and inventing one would put a bar behind a turn nobody constrained.

    THE OVERRIDE TIER RUNS FIRST and costs nothing — a founder row beats generation, and at v1 the
    file is empty so every occasion goes to generation. That is the real shipping path, not a
    fallback (#585).

    CACHED ON THE OCCASION STRING. Occasions repeat heavily across turns and users, so after the
    first hit this is free — which is what lets it sit in the gather beside Thread A and Thread B
    without costing wall clock even on a cold cache, since it only needs the occasion string and
    that is known before the photo is even compressed.

    WHY THIS CALL IS BLIND. At #580 THE READ graded biz_casul against "interviews where a suit is
    not explicitly expected" — it read the outfit, inferred a lenient occasion from it, and judged
    the outfit against that. There is deliberately no image parameter here to pass.
    """
    from .floors import FloorSpec, OccasionFloor, find_override, fires

    if not occasion or not occasion.strip():
        return None, None

    override = find_override(occasion)
    if override is not None:
        return override, None

    key = (occasion.strip().lower(), tuple(sorted((setting_facts or {}).items())))
    if key in _floor_cache:
        return _floor_cache[key], None  # a cached None means 'no floor for this room'

    system, user = build_floor_prompt(occasion, setting_facts)
    model = model or FLOOR_MODEL
    provider = provider_for_model(model)
    # image_bytes=b"" — the transport attaches nothing, so this is text-only by construction rather
    # than by a flag someone could flip.
    if provider == "anthropic":
        text, latency_ms, tokens_in, tokens_out, reasoning = await _verdict_via_anthropic(system, user, b"", model)
    else:
        text, latency_ms, tokens_in, tokens_out, reasoning = await _verdict_via_openai(system, user, b"", model)

    try:
        payload = _parse_json(text)
    except json.JSONDecodeError:
        # A floor we cannot parse must not veto the turn: no floor means the layer behaves exactly
        # as it did before this shipped, which is a known state rather than a new failure.
        logger.warning("[REASONER_FLOOR] unparseable floor for %r; proceeding without one", occasion)
        return None, None

    specs = [floor_spec_from_payload(s) for s in (payload.get("plausible") or []) if isinstance(s, dict)]
    if not specs:
        return None, None

    # RULE 5 SAYS hinges_on IS NON-EMPTY IF AND ONLY IF THERE IS MORE THAN ONE ENTRY, and the model
    # breaks its own contract: "the office" comes back as ONE bucket with hinges_on="workplace
    # formality" — it named the ambiguity and then resolved it anyway. Left alone, that row claims
    # an unresolved question while presenting a resolved answer, and should_ask would read the
    # resolved half and never fire.
    #
    # Normalising here makes the row internally consistent rather than inventing the second bucket
    # the model declined to emit: a single-bucket floor IS resolved, whatever it says alongside.
    # The gap that leaves — "the office" not triggering the rule-10 ask — is real, measured, and
    # reported rather than tuned away with an example in the prompt.
    # (c) — A FLOOR ONLY EXISTS FOR ROOMS WITH A CODE (board #593). Buckets below business_formal
    # are dropped, and if nothing survives there is NO FLOOR: no checklist enters Thread B's prompt,
    # no floor_check comes back, no derivation fires, and the prompt for a casual room is
    # byte-identical to the one that shipped before any of this. That is what makes "a creative room
    # structurally cannot be failed by a floor" true rather than merely intended — the floor is not
    # lenient there, it is absent.
    # A FLOOR THAT DEMANDS NOTHING IS NOT A FLOOR. Rule 7 tells the model to answer an invariance
    # failure with an empty required list, and it sometimes keeps the formal BUCKET while doing so
    # ("the office" and "a client meeting" both came back business_formal with required=[]). Such a
    # floor cannot fail anything — the checklist finds nothing missing — so it only costs prompt
    # tokens and puts a checklist in front of the model for no reason. Dropping it here means rule 7
    # produces the same outcome whether the model expresses the failure by lowering the bucket or by
    # emptying the list.
    specs = [s for s in specs if fires(s.bucket) and (s.required or s.disqualifying)]
    if not specs:
        _floor_cache[key] = None
        return None, None

    hinges = str(payload.get("hinges_on") or "").strip()
    if len({s.bucket for s in specs}) < 2:
        hinges = ""

    floor = OccasionFloor(
        occasion=occasion,
        plausible=specs,
        source="generated",
        hinges_on=hinges,
    )
    _floor_cache[key] = floor
    run = PhaseRun(
        phase="perception",  # rides Thread B's slot; the cost graph keeps four rows (board #571)
        model=model,
        prompt_version=FLOOR_PROMPT_VERSION,
        latency_ms=latency_ms,
        tokens_in=tokens_in,
        tokens_out=tokens_out,
        reasoning_tokens=reasoning,
        merged_into="floor",
    )
    return floor, run


def _room_defaults(block: dict[str, Any], *, had_said: bool = False) -> dict[str, Any]:
    """Fill THE ROOM's optional fields. Shared by the standalone and merged calls so a model that
    omits a field produces the SAME block either way — otherwise the merge would show up as a
    behaviour change that is really just a different default table."""
    block.setdefault("occasion_fit", "on")  # a malformed read must never wrongly veto a good outfit
    block.setdefault("what_clashes", "")
    block.setdefault("bridge", "")
    block.setdefault("needs_clarification", False)
    block.setdefault("hinges_on", "")
    block.setdefault("clarifying_question", "")
    # (e) the setting facts it took from conversation — never empty, and the empty CASES stay
    # distinguishable from each other, which a bare "" never was.
    if not str(block.get("context_used") or "").strip():
        block["context_used"] = _CTX_NOTHING_RELEVANT if had_said else _CTX_NOTHING_SAID
    return block


async def run_observation_room(
    image_bytes: bytes,
    subject: SubjectBlock,
    model: str | None = None,
    floor: Any = None,
) -> tuple[dict[str, Any], dict[str, Any] | None, list[Any], PhaseRun]:
    """THREAD B, merged: OBSERVATION and THE ROOM in ONE multimodal call (board #568/#571).

    Returns (observation, room_or_None, run). room is None when no occasion was stated — there is
    nothing for the outfit to be wrong FOR, so occasion_fit is 'on' STRUCTURALLY and no room half is
    even asked for. That branch predates the merge (it was worth an LLM call to skip) and survives
    it unchanged; here it also means such a turn's prompt stays byte-identical to the pre-merge
    OBSERVATION call.

    WHY THIS PAIR: THE ROOM is text-only and has never seen a photo — build_situation_prompt feeds
    it OBSERVATION's garment list — so the two were a SERIAL CHAIN, and merging them removes a real
    round trip. THE READ is deliberately untouched: it already runs parallel to this thread, so
    merging INTO it would delete a round trip that is already free while adding output tokens to the
    longest pole in the pipeline.

    Taste-blind, both halves — this is Thread B of the #568 wall: no taste_identity, no lane, no
    closet. `situational_context` can carry preferences he voiced, exactly as it could before the
    merge, and PART 2 rule 9 is what keeps them out of the read. Unchanged, not weakened.

    `model` overrides the route for an A/B probe, symmetrical with THE READ's (#545) and THE
    TASTE's (#549). Thread B is now the only layer whose model was chosen without a bake-off — #548
    kept THE ROOM on Sonnet because swapping it saved zero wall clock, which was a reason not to
    look rather than a finding — so it needs the same knob the other two have.
    """
    system, user = (
        build_observation_room_prompt(subject, floor) if subject.occasion else build_perception_prompt(subject)
    )

    model = model or OBSERVATION_ROOM_MODEL
    provider = provider_for_model(model)

    async def _call() -> tuple[str, int, int, int, int]:
        if provider == "anthropic":
            return await _verdict_via_anthropic(system, user, image_bytes, model)
        return await _verdict_via_openai(system, user, image_bytes, model)

    # ONE BOUNDED CONTENT RETRY, the same shape F3 gave `call_verdict_llm` and for the same reason.
    # This stage never had one, and it is the stage that actually fails: 6 of the round's 8 real
    # schema failures were observation+room, every one of them a REFUSAL on a frame with no garment
    # in it. Probed over three trials per frame on 2026-08-30 — the dog refused 3/3, the landscape
    # refused 1/2. The landscape is precisely F3's stated case (same photo, one call apart, one
    # fail one pass) arriving at the stage F3 did not cover; the dog costs one extra call and still
    # lands on the repair line, correctly.
    #
    # THE max_tokens HINT THAT USED TO LIVE HERE IS DELETED, not softened. It contradicted a kill
    # already recorded in `call_verdict_llm` above (median 258 out of 2000), and the real answer
    # was in `message.refusal` all along — ten completion tokens and an apology. Stale prose sitting
    # directly on the thing it misexplains is how the last three of these lasted a round each.
    last_error = ""
    last_was_refusal = False
    payload = None
    for attempt in (1, 2):
        try:
            text, latency_ms, tokens_in, tokens_out, reasoning = await _call()
            payload = _parse_json(text)
        except ReasonerRefusal as _ref:
            last_error = str(_ref)
            last_was_refusal = True
        except json.JSONDecodeError:
            last_error = f"observation+room from {model} returned non-JSON: {text[:300]!r}"
            last_was_refusal = False
        else:
            break
        if attempt == 1:
            # Logged whether or not the retry saves it, per F3 — a retry that silently rescues a
            # call turns a measurable defect rate into an invisible one, and this stage's rate is
            # the one condition 14 reports.
            logger.warning("[REASONER_RETRY] stage=observation_room attempt=1 failed: %s", last_error)
    if payload is None:
        # A2 — THE SUBCLASS, NOT THE BASE. This line is why `LookState.NOT_CLOTHING` was
        # unreachable in production for the life of the tier. `ReasonerRefusal`'s own docstring
        # says "only the NAME moves, and the name is the finding" -- and then both retry loops
        # constructed a fresh `ReasonerError`, so `_is_refusal` (rating_handlers.py:1133) was
        # always False, `refused` was always False, and every dog, screenshot and landscape landed
        # on INVALID_MODEL_OUTPUT: "I got that, but I couldn't read it. One more?" -- the exact
        # line look_state.py:958-960 says must never ship for this case, because it invites a
        # second photo of the dog. This is the stage where it mattered: 6 of the round's 8 real
        # schema failures were observation+room, every one a refusal on a garmentless frame.
        raise (ReasonerRefusal if last_was_refusal else ReasonerError)(last_error)

    if subject.occasion:
        observation = payload.get("observation")
        if not isinstance(observation, dict):
            raise ReasonerError(f"observation+room missing the observation block: keys={list(payload.keys())}")
        # A missing ROOM half is not fatal: occasion_fit defaults to 'on' and the turn proceeds
        # un-vetoed, which is exactly the failure posture run_situation has always had. A missing
        # OBSERVATION half IS fatal (raised above) — everything downstream reads the garments.
        raw_room = payload.get("room")
        room = _room_defaults(
            raw_room if isinstance(raw_room, dict) else {},
            had_said=bool(subject.situational_context),
        )
    else:
        observation, room = payload, None

    if "garments" not in observation:
        raise ReasonerError(f"observation missing garments: keys={list(observation.keys())}")

    # STEP 3's answer. A floor that was asked for and not checked degrades to no floor rather than
    # to a half-applied one — an empty list means the derivations simply do not fire.
    from .floors import FloorCheck

    # VALIDATED AGAINST THE BUCKETS WE ACTUALLY ASKED FOR. One run came back with bucket="REQUIRES"
    # and bucket="RULES OUT" — the model echoing the checklist's own label text — and the
    # derivations read those as bucket names. Anything not in the requested set is dropped rather
    # than coerced: a check against a bucket nobody asked about is not a weaker signal, it is a
    # different question.
    wanted = {s.bucket for s in getattr(floor, "plausible", [])} if floor is not None else set()
    checks: list[FloorCheck] = []
    for c in payload.get("floor_check") or []:
        if isinstance(c, dict) and str(c.get("bucket") or "") in wanted:
            checks.append(
                FloorCheck(
                    bucket=str(c["bucket"]),
                    satisfied=[str(x) for x in (c.get("satisfied") or [])],
                    missing=[str(x) for x in (c.get("missing") or [])],
                    disqualifiers_present=[str(x) for x in (c.get("disqualifiers_present") or [])],
                )
            )

    run = PhaseRun(
        phase="perception",
        model=model,
        prompt_version=OBSERVATION_ROOM_PROMPT_VERSION,
        latency_ms=latency_ms,
        tokens_in=tokens_in,
        tokens_out=tokens_out,
        reasoning_tokens=reasoning,
        merged_into="observation+room" if room is not None else None,
    )
    return observation, room, checks, run


def floor_spec_from_payload(s: dict) -> "FloorSpec":
    """One STEP 1 `plausible` entry -> a FloorSpec. Module level so the coercion is testable without
    an LLM call, since it is the half of the contract that can HARDEN a read.

    `replaces` is validated as a SUBSET of `required`, and anything outside it is DROPPED rather than
    kept. Marking a requirement as a replacement is what turns "nearly there, add a jacket" into
    "this is not the right outfit for this room", so a model naming a replacement it never required
    would smuggle in a veto for something the floor does not actually demand. Same posture as the
    bucket validation in run_observation_room: not in the requested set, not a weaker signal — a
    different question, so it does not count.
    """
    from .floors import FloorSpec

    required = [str(x) for x in (s.get("required") or []) if str(x).strip()]
    _req = {" ".join(str(r).lower().split()) for r in required}
    replaces = [
        str(x) for x in (s.get("replaces") or []) if str(x).strip() and " ".join(str(x).lower().split()) in _req
    ]
    return FloorSpec(
        bucket=str(s.get("bucket") or "casual"),
        required=required,
        disqualifying=[str(x) for x in (s.get("disqualifying") or []) if str(x).strip()],
        replaces=replaces,
    )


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
    # SITUATION_MODEL, not the bare route — same reasoning as _call_fit above. This PhaseRun is
    # LABELLED with SITUATION_MODEL, so selecting by route meant the label and the truth were two
    # independent values that merely happened to agree: move the shared coaching_read route and
    # THE ROOM would silently change model while the cost graph still said Sonnet. Selecting by
    # the same constant makes the label true by construction.
    client = PersonaClient("coaching_read", model=SITUATION_MODEL)  # parallel to B, no added wall-clock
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
    block = _room_defaults(block, had_said=bool(conversation))

    phase_run = PhaseRun(
        phase="situation",
        model=SITUATION_MODEL,
        prompt_version=SITUATION_PROMPT_VERSION,
        latency_ms=latency_ms,
        tokens_in=int(cache.get("input", 0) or 0),
        tokens_out=int(cache.get("output", 0) or 0),
        reasoning_tokens=int(cache.get("reasoning", 0) or 0),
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
