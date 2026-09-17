#!/usr/bin/env python
"""Does the new prompt shape actually cache on OpenAI? The question the work exists for.

Two arms, same model, same six turns, same spacing. OLD = the tail back inside the system
message (what HEAD sends). NEW = the tail relocated onto the user message (what the change
sends). OpenAI's cache is automatic and, measured in the bakeoff, all-or-nothing on the
system message — so the prediction is OLD ~0% and NEW high.

Reads `usage.prompt_tokens_details.cached_tokens` off the real API. Sequential, spaced,
one session per arm, arms interleaved so neither gets a warmer minute than the other.
"""

import asyncio, os, sys, time

sys.path.insert(0, "backend")
os.chdir("backend")
from dotenv import load_dotenv

load_dotenv(".env")
sys.path.insert(0, ".")

from openai import AsyncOpenAI  # noqa: E402
from prompts.eura_coaching_system import TURN_TAIL_MARKER, build_coaching_prompt  # noqa: E402

MODEL = "gpt-5.6-terra"
SPACING = 20

BASE = dict(occasion="client dinner thursday", modality="voice", camera_available=True)
TURNS = [
    dict(transcript="what should i wear thursday", current_state="idle"),
    dict(transcript="ok what shoes", current_state="coaching_active"),
    dict(transcript="i don't have brown loafers", current_state="coaching_active"),
    dict(
        transcript="is linen ok in november",
        current_state="coaching_active",
        intent="fashion_question",
    ),
    dict(
        transcript="cool lock it in",
        current_state="coaching_active",
        outfit_already_stated=True,
    ),
    dict(transcript="thanks", user_closed=True),
]


def shape(ctx, relocate: bool):
    p = build_coaching_prompt({**BASE, **ctx})
    stable, tail = p.split(TURN_TAIL_MARKER, 1)
    user = 'The user just said: "%s"\n\nYour response:' % ctx["transcript"]
    if relocate:
        return stable, f"{tail}\n\n{user}"
    return stable + "\n\n---\n\n" + tail, user


async def run(client, label, relocate):
    rows = []
    for i, ctx in enumerate(TURNS):
        sysm, user = shape(ctx, relocate)
        r = await client.chat.completions.create(
            model=MODEL,
            messages=[
                {"role": "system", "content": sysm},
                {"role": "user", "content": user},
            ],
            max_completion_tokens=400,
            reasoning_effort="none",
        )
        u = r.usage
        cached = getattr(u, "prompt_tokens_details", None) or {}
        cached = getattr(cached, "cached_tokens", 0) or 0
        rows.append((u.prompt_tokens, cached))
        print(
            f"  [{label}] T{i + 1} prompt={u.prompt_tokens:>7,} cached={cached:>7,} "
            f"({cached / u.prompt_tokens:>5.1%})",
            flush=True,
        )
        if i < len(TURNS) - 1:
            await asyncio.sleep(SPACING)
    later = rows[1:]
    tot, cac = sum(p for p, _ in later), sum(c for _, c in later)
    print(
        f"  [{label}] TURNS 2+ cached: {cac:,}/{tot:,} = {cac / tot:.1%}\n", flush=True
    )
    return cac / tot


async def main():
    client = AsyncOpenAI(api_key=os.environ["OPENAI_API_KEY"])
    print(f"model={MODEL}  spacing={SPACING}s\n")
    print("ARM A — OLD shape (tail inside the system message, what HEAD sends)")
    old = await run(client, "OLD", relocate=False)
    print("ARM B — NEW shape (tail relocated to the user message)")
    new = await run(client, "NEW", relocate=True)
    print(f"RESULT  old={old:.1%}  new={new:.1%}")
    await client.close()


asyncio.run(main())
