"""What a per-turn LLM extraction call would cost, and whether it would be right.

    backend/.venv311/bin/python -m probes.item_extraction_cost

Board #14 asked whether per-turn item extraction should be an LLM call instead of
cue-position regex. This is the measurement that answered it, kept so the answer can be
re-checked rather than taken on trust.

The four utterances are not chosen to flatter the model — each one is a defect that
took a live run to find and a narrowed regex to fix:

  crewneck / "playing dress up"   the rejection broadcast + a phantom garment (D4)
  flannel and carpenter pants     the dropped conjoined object (D6)
  no chain, no watch              the rejection read as an acceptance (D2)
  black Chelseas but not tonight  A6's own defining sentence from the spec

Zero-shot, no examples, no vocabulary list, temperature 0. See
`docs/design/EURA_ITEM_EXTRACTION_SHAPE.md` for what the numbers mean and the shape
they argue for.
"""

import asyncio, json, statistics, sys, time
from pathlib import Path

_BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_BACKEND))
from dotenv import load_dotenv

load_dotenv(_BACKEND / ".env")

SCHEMA_PROMPT = (
    "Extract garment items from the USER's message. Return JSON only:\n"
    '{"items":[{"name":str,"ownership":"owned|not_owned|unknown",'
    '"stance":"accepted|rejected|unconsidered","referent":str}]}\n'
    '`referent` is what a pronoun resolved to, or "" if the item was named directly.\n'
    "Record ONLY what the user said. Do not infer."
)
TURNS = [
    "nah the crewneck feels like im playing dress up. not wearing that",
    "interview monday, first office job. im just gonna wear the flannel and carpenter pants, thats what i own",
    "no chain, no watch. that combo's good, let's go with it",
    "i've got black Chelseas, but i don't want to wear them tonight",
]


async def main():
    from services.llm.openai_client import OpenAIClient

    c = OpenAIClient()
    ms, outs = [], []
    for t in TURNS:
        t0 = time.monotonic()
        r = await c.analyze_with_text_async(
            prompt=f"USER: {t}", system_message=SCHEMA_PROMPT, max_tokens=300, temperature=0.0
        )
        ms.append((time.monotonic() - t0) * 1000)
        outs.append((t, json.dumps(r)[:400] if not isinstance(r, str) else r[:400]))
    print(f"\ngpt-4o-mini structured extraction — n={len(ms)}")
    print(f"  median {statistics.median(ms):.0f} ms | min {min(ms):.0f} | max {max(ms):.0f}\n")
    for t, o in outs:
        print(f"  {t[:58]}\n    -> {o}\n")


asyncio.run(main())
