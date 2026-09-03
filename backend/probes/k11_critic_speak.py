"""K11 — does the critic-speak ban bind, and does closing the label collision make it bind.

THE FINDING THIS TESTS. `_PHRASE_SUPPRESSION_TAIL` forbids saying a garment is "carrying" the
outfit or "doing a lot". It shipped 2026-08-13 19:03 (commit 0e3f775f) -- the SAME DAY as the
second founder session, naming the exact phrases the founders quoted. On the 2026-08-14 audit
population, AFTER it shipped, 29 of 434 turns still made a garment the agent and 28 of the 29 were
that one family.

The reason was not a weak ban. `render_advisor_block` handed the coaching model the literal words
"what is carrying it:" followed by an agent-phrased sentence about a garment, on the same turn the
system prompt banned exactly that. A prompt cannot win against its own input, and this codebase
already knows it -- `compute_lead` renders the same field as "what is working".

TWO ARMS, PAIRED, SAME REPS. `before` restores both the old ban wording and the old advisor label
by monkeypatch; `after` is what is on disk. Anything else is held identical.

USAGE
  backend/.venv311/bin/python -m probes.k11_critic_speak --reps 10 \
      --out backend/evals/reasoner/k11_paired.json
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

_REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_REPO / "backend"))
sys.path.insert(0, str(_REPO))

#: The exact ban text as it stood before K11 -- enumerated literals rather than the construction.
OLD_BAN_CLAUSE = (
    'NO CRITIC-SPEAK. Never say a garment is "carrying the whole thing"/"carrying this"/"doing a '
    'lot", gives anything "somewhere to land", has "across-the-room presence", is "pulling it '
    '[formal/loud]", or is "in the pocket". Say you like it, in the first person, in ordinary '
    'words: "I like what you\'re doing with the socks", "that flower print looks really good on '
    'you", "the boots are the right weight for the rest of it", "that\'s a bit dressy for what '
    "you're doing\"."
)

#: A real cell: the sport coat at an outdoor wedding, the single most reliable producer of the
#: phrase across every Aug-14 run ("That sport coat is doing a lot for you", seen in six of them).
CELL = {
    "occasion": "guest at an outdoor afternoon wedding",
    "weather": "78F and sunny",
    "said": "ceremony on a lawn, reception in a tent after",
    "verdict": {
        "verdict_block": {
            "verdict": {
                "judgment": (
                    "A cohesive and clearly directed heritage-tailoring outfit, with strong tonal "
                    "coordination and pattern control; the overly visible shirt cuffs are the sole "
                    "meaningful technical flaw."
                )
            },
            "whats_carrying_it": (
                "The brown micro-check sport coat, which gives the tonal shirt-and-tie combination "
                "structure and character."
            ),
            "mechanical_why": (
                "The warm checked wool, cream shirt and brown silk tie share one temperature, so the "
                "pattern reads deliberate rather than busy."
            ),
            "mechanics": {
                "proportion": {"status": "working", "assessment": "balanced through the shoulder and waist"},
                "color": {"status": "working", "assessment": "one warm family throughout"},
                "fit": {"status": "minor", "assessment": "jacket sleeve leaves too much shirt cuff"},
                "layering": {"status": "working", "assessment": "jacket over shirt and tie, correct for the room"},
            },
            "breaks": [
                {
                    "id": "jacket-sleeve-too-short",
                    "mechanic": "fit",
                    "severity": "minor",
                    "what": "the jacket sleeve leaves more shirt cuff than the line wants",
                }
            ],
            "aesthetic": ["heritage", "prep", "tailored"],
        },
        "fit_block": {
            "direction_alignment": {"aligned": "adjacent", "note": "warmer and more patterned than his usual"},
            "fixes": [
                {
                    "rank": 1,
                    "addresses_break_id": "jacket-sleeve-too-short",
                    "fix": (
                        "Have the sport coat sleeves lengthened enough to leave only a slim, deliberate "
                        "shirt-cuff reveal."
                    ),
                    "source": "gap",
                }
            ],
            "register": "steer",
            "recognition": "A warmer, more patterned choice than his usual restraint, and it works.",
        },
        "derived": {"disposition": "almost"},
    },
}


async def one(system_msg: str, user_msg: str) -> str:
    from services.llm.persona_client import PersonaClient

    c = PersonaClient("persona_response")
    try:
        r = await c.analyze_with_text_async(prompt=user_msg, system_message=system_msg, max_tokens=140, temperature=0.7)
    finally:
        await c.close()
    return (r.get("response", "") if isinstance(r, dict) else str(r)).strip().strip('"')


def build(arm: str) -> tuple[str, str]:
    """(system, user) for an arm, with `before` restoring both pre-K11 surfaces."""
    import controller.eura_persona as persona
    import prompts.reasoner_advisor as advisor

    live_tail = persona._PHRASE_SUPPRESSION_TAIL
    try:
        if arm == "before":
            # restore the enumerated-literals ban
            lines = live_tail.split("\n")
            lines = [OLD_BAN_CLAUSE if ln.startswith("NO CRITIC-SPEAK") else ln for ln in lines]
            persona._PHRASE_SUPPRESSION_TAIL = "\n".join(lines)
        system_msg = persona.get_system_prompt(
            "rating", "voice", user_context_block="", coaching_context={"_primary_intent": "rate_outfit"}
        )
    finally:
        persona._PHRASE_SUPPRESSION_TAIL = live_tail

    block = advisor.render_advisor_block(CELL["verdict"])
    if arm == "before":
        # BOTH pre-K11 sites: the advisor's label AND CHOOSE_RULE, which carried the same words.
        block = block.replace("  - what is working: ", "  - what is carrying it: ", 1)

    rule = advisor.CHOOSE_RULE
    if arm == "before":
        rule = rule.replace(
            "lead where the read leads: what is working when",
            "lead where the read leads: what is carrying it when",
            1,
        )
    user_msg = (
        f"He sent a photo and said: {CELL['said']!r}\n"
        f"Occasion: {CELL['occasion']}\nWeather: {CELL['weather']}\n\n"
        f"{block}\n\n{rule}"
    )
    return system_msg, user_msg


async def run(reps: int) -> dict:
    from harness.taste_labels.critic_speak import report, score_turn

    out = {}
    for arm in ("before", "after"):
        system_msg, user_msg = build(arm)
        # Precise, because CHOOSE_RULE carried the same words and a bare substring check passed
        # the `before` arm while silently leaving the `after` arm contaminated.
        n_banned = user_msg.count("what is carrying it")
        assert n_banned == (2 if arm == "before" else 0), f"{arm}: {n_banned} banned label(s) in the prompt"
        turns = []
        for i in range(reps):
            t = await one(system_msg, user_msg)
            turns.append(t)
            hits = score_turn(t)
            print(f"  {arm:6} rep {i + 1:2}/{reps} {'HIT ' if hits else '    '} {t[:104]}", flush=True)
        out[arm] = {"report": report(turns), "turns": turns}
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--reps", type=int, default=10)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    from dotenv import load_dotenv

    load_dotenv(_REPO / "backend" / ".env")

    res = asyncio.run(run(a.reps))
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps(res, indent=2) + "\n")

    print(f"\nwrote {a.out}\n")
    print(f"  {'arm':7} {'turns with a garment-as-agent hit':38} rate")
    for arm in ("before", "after"):
        r = res[arm]["report"]
        print(f"  {arm:7} {r['turns_with_any_hit']:>3} / {r['n_turns']:<32} {r['turn_rate']:.0%}")


if __name__ == "__main__":
    main()
