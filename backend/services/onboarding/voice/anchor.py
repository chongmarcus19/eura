"""The one sentence Eura carries about who this person is, style-wise.

CHOOSE, DON'T COMPOSE. This module exists because the previous approach — glue
extracted term-lists into a template — produced four sentences across four runs
and only one of them read like a person wrote it:

    "no tie, everything sat right — leans workwear-ish"
    "sharp, cohesive — leans workwear-ish"
    "unstructured — leans clean but not stiff and kind of boring"
    "unstructured, clean look, good fit — leans simple and structured"

That last one describes a BLAZER. It landed in the slot where his identity goes,
because f-string concatenation cannot tell the difference. Every fix was a better
filter on the debris; the method was the problem.

Meanwhile the good sentence was already in hand. The same conversation contained
"I want to look put together but not like I'm trying too hard" and "clean but not
stiff" — a taste identity in his own voice, captured as quotes and then ignored.

So the model SELECTS one of his sentences. It returns an index, never text, which
is what makes this safe: the anchor is a thing the user actually said, so it cannot
assert a taste he doesn't have. That property is the whole reason the original
version refused to use a model at all — this keeps it while getting a sentence that
reads.

Falls back to the deterministic composition when there's nothing to choose from or
the call fails. A mediocre anchor beats none; none beats an invented one.
"""

from __future__ import annotations

import logging
import re
from typing import Any

from utils.prompt_guard import sanitize_for_prompt

logger = logging.getLogger(__name__)

ANCHOR_TASK = "onboarding_anchor"

# Long enough to be a statement, short enough to render. A 200-character ramble is
# not an anchor even if the user said it.
_MAX_ANCHOR_CHARS = 120

_SELECT_SYSTEM = """You are choosing the single sentence that best captures how a person
wants to LOOK, from things they said out loud about their clothes.

You will be given a numbered list of their own quotes. Return JSON:
{"index": <number>, "reason": "<a few words>"}

Choose the quote that reads as a statement about how they want to come across —
their taste, their register, the impression they're after.

Prefer:  "I want to look put together but not like I'm trying too hard"
         "clean but not stiff"
         "I don't want to look like everyone else"

Reject:  anything about ONE specific garment ("that navy blazer at the wedding")
         anything not about clothes at all ("my days kind of meander")
         anything that is only a fact ("I'm a product designer")

If NONE of the quotes is a statement about how they want to look, return
{"index": -1}. That is a real and useful answer — a wrong anchor is worse than no
anchor, because it is read back as something the stylist concluded about them.

You may ONLY choose. Do not write, merge, shorten or rephrase a quote. Return JSON only.
"""


def _tidy(quote: str) -> str:
    """Trim a spoken fragment into something renderable, without rewording it.

    Leading conjunctions and filler ("and", "so", "I mean") are how speech joins
    to the sentence before it, and they read as broken when the sentence is lifted
    out on its own. Dropping them is not rephrasing — every remaining word is still
    the user's, in their order.
    """
    text = quote.strip().strip('"').strip()
    text = re.sub(r"^(and|but|so|like|i mean|well|honestly|yeah|um|uh)[,\s]+", "", text, flags=re.IGNORECASE)
    text = text.rstrip(" .,;:")
    return text[0].upper() + text[1:] if text else text


def is_renderable(quote: str) -> bool:
    """Could this be shown as an anchor at all? (Length only — the model judges fit.)"""
    tidied = _tidy(quote)
    return bool(tidied) and len(tidied) <= _MAX_ANCHOR_CHARS


async def choose_anchor_quote(quotes: list[str], llm_client=None) -> str | None:
    """Pick the quote that best states how this person wants to look, or None.

    NEVER raises. A failure here means we fall back to composition, which is worse
    but not broken — and one dead call must not cost the user their whole
    onboarding write.
    """
    candidates = [q for q in quotes if is_renderable(q)]
    if not candidates:
        return None
    # NO SHORT-CIRCUIT ON A SINGLE CANDIDATE. The first version returned it
    # unasked, on the reasoning that there was nothing to choose between — but the
    # question isn't "which of these" so much as "is this one an anchor at all".
    # With one quote that skipped the judgement entirely, and a test caught it
    # making "I'm a product designer" someone's taste identity. One quote still
    # gets asked; the model can still answer -1.

    if llm_client is None:
        # PersonaClient, NOT OpenAIClient. The GPT-5.6 family rejects `max_tokens`
        # outright ("use max_completion_tokens instead", HTTP 400), so the shared
        # OpenAIClient cannot call terra at all — found by trying it. PersonaClient
        # is the door the reasoner already uses for exactly these models, and it
        # resolves the route from the task name.
        from services.llm.persona_client import PersonaClient

        llm_client = PersonaClient(ANCHOR_TASK)

    numbered = "\n".join(f"{i}. {sanitize_for_prompt(q, max_len=200)}" for i, q in enumerate(candidates))
    try:
        result = await llm_client.analyze_with_text_async(
            prompt=f"Their quotes:\n{numbered}",
            system_message=_SELECT_SYSTEM,
            max_tokens=120,
            temperature=0.0,
            response_format={"type": "json_object"},
        )
        index = _extract_index(result)
        if index is None or index < 0 or index >= len(candidates):
            logger.info(f"[ONB_ANCHOR] no quote selected (index={index}) — falling back")
            return None
        chosen = _tidy(candidates[index])
        logger.info(f"[ONB_ANCHOR] selected {chosen!r} from {len(candidates)} candidates")
        return chosen
    except Exception as e:
        logger.warning(f"[ONB_ANCHOR] selection failed (non-fatal): {type(e).__name__}: {e}")
        return None


def _extract_index(result: Any) -> int | None:
    """Pull the index out, tolerating the `{"response": "<json string>"}` fallback
    both LLM clients produce when their own JSON parse fails."""
    import json

    if not isinstance(result, dict):
        return None
    if "index" not in result and isinstance(result.get("response"), str):
        try:
            result = json.loads(result["response"])
        except (ValueError, TypeError):
            return None
    value = result.get("index") if isinstance(result, dict) else None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None
