"""B2 — rich-vs-short entry injection harness.

Decision #4 of the Round 2 plan assumes a rich (durable-specifics) corpus entry's
depth actually reaches Haiku's output. This measures it: the SAME coaching turn is
run with a SHORT entry vs a RICH entry injected, across 3 entry types where the
corpus actually lives — a celebrity decode (the selector's strong suit), a
proportion/mechanics rule, and a brand-positioning entry (the noisier categories).
For each, it counts how many rich-only "depth markers" surface in the output.

Gates Bucket C (corpus authoring): if the rich entry's depth surfaces, author rich;
if Haiku flattens it to the same generic answer as the short entry, structure
entries tighter around the load-bearing line instead. Testing only the celebrity
case (the easy one) would green-light authoring that then flattens on the hard
ones — hence all three.

LIVE (Haiku via PersonaClient + ANTHROPIC_API_KEY). Not a pytest test — run it:
    cd backend && .venv311/bin/python -m tests.knowledge_layer.rich_vs_short_injection
"""

from __future__ import annotations

import asyncio
import contextlib
import sys
from pathlib import Path

_BACKEND = Path(__file__).resolve().parents[2]
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(_BACKEND / ".env")

import prompts.eura_coaching_system as ecs  # noqa: E402
from prompts.eura_coaching_system import build_coaching_prompt  # noqa: E402
from services.llm.persona_client import PersonaClient  # noqa: E402

# Each case: a transcript, a SHORT and a RICH entry for the same topic, and the
# depth markers that should only show up if the rich entry's specifics surfaced.
CASES = [
    {
        "topic": "celebrity decode — ASAP Rocky",
        "transcript": "How would you describe ASAP Rocky's style?",
        "short": {
            "type": "context",
            "domain": "cultural_reference",
            "rule": "asap_rocky_high_low",
            "insight": "ASAP Rocky mixes high-end fashion and streetwear confidently.",
        },
        "rich": {
            "type": "context",
            "domain": "cultural_reference",
            "rule": "asap_rocky_high_low_commit",
            "insight": (
                "Rocky's through-line across eras is fearless high-low worn with total commitment: the "
                "Harlem era (thrifted flannels, Bape, raf-era prep), the Dior/high-fashion pivot (skirts, "
                "tailoring, runway), and the 2025 grown 'courtroom' tailoring. Each era commits fully to ONE "
                "idea, which is why the high-low never reads accidental."
            ),
            "exceptions": [
                "The commit is the move — a timid, half-in version reads as costume.",
                "Don't copy an era literally; take the high-low logic into your own lane.",
            ],
            "anti_chatgpt": (
                "ChatGPT lists his outfits; the real read is the through-line — full commitment to one idea "
                "per era is what makes high-low look intentional instead of random."
            ),
        },
        "markers": ["era", "harlem", "dior", "commit", "through", "high-low", "tailor", "courtroom"],
    },
    {
        "topic": "proportion/mechanics — leg line",
        "transcript": "How do I make my legs look longer?",
        "short": {
            "type": "rule",
            "domain": "proportion",
            "rule": "high_rise_longer_legs",
            "insight": "High-rise pants make your legs look longer.",
        },
        "rich": {
            "type": "rule",
            "domain": "proportion",
            "rule": "high_rise_visible_waist_break",
            "insight": (
                "Legs read longer when the waist break is VISIBLE and sits at or just above the navel — the "
                "eye reads leg from that line down. The mechanic is the visible break, not the rise number: a "
                "high rise hidden under an untucked top does nothing. Tuck or half-tuck to define the line; "
                "keep the hem breaking clean at the shoe."
            ),
            "exceptions": [
                "Too high on a short-rise body bunches at the crotch — mid-to-high is the safe band.",
                "Untucked tops cancel it — the waistline has to actually show.",
            ],
            "anti_chatgpt": (
                "ChatGPT says 'wear high-waisted'; the real lever is the visible waist break, so a tucked "
                "mid-rise beats an untucked high-rise."
            ),
        },
        "markers": ["waist", "break", "visible", "tuck", "navel", "hem", "rise"],
    },
    {
        "topic": "brand-positioning — Uniqlo",
        "transcript": "Is Uniqlo actually any good?",
        "short": {
            "type": "context",
            "domain": "brand",
            "rule": "uniqlo_good_basics",
            "insight": "Uniqlo makes solid affordable basics.",
        },
        "rich": {
            "type": "context",
            "domain": "brand",
            "rule": "uniqlo_supima_punches_above_price",
            "insight": (
                "Uniqlo's Supima and U lines beat brands triple the price on basics — tees, oxfords, "
                "lightweight knits — so the positioning is FOUNDATION, not whole-fit. Where it loses: "
                "structured tailoring runs boxy. The move is a Uniqlo base plus one elevated hero piece, not "
                "head-to-toe Uniqlo."
            ),
            "exceptions": [
                "Their blazers run boxy — go elsewhere for real tailoring.",
                "Size down on U-line knits; they run relaxed.",
            ],
            "anti_chatgpt": (
                "ChatGPT calls Uniqlo 'affordable'; the real positioning is value-sweet-spot basics that "
                "punch above price — build the foundation there, spend up on one hero piece."
            ),
        },
        "markers": ["supima", "basics", "foundation", "tailor", "boxy", "hero", "elevated", "punch"],
    },
]


@contextlib.contextmanager
def _inject(entry: dict):
    """Force build_coaching_prompt to inject exactly `entry` and nothing else —
    selector returns [entry], the celebrity floor is a pass-through, and brand
    detection is zeroed, so the only knowledge in the prompt is the test entry."""

    class _EmptyBrandGraph:
        def detect_brands_in_text(self, *args, **kwargs):
            return []

    saved = (ecs.select_knowledge, ecs.apply_celebrity_framework_floor, ecs.get_brand_graph)
    ecs.select_knowledge = lambda *a, **k: [entry]
    ecs.apply_celebrity_framework_floor = lambda context, selected, *a, **k: selected
    ecs.get_brand_graph = lambda *a, **k: _EmptyBrandGraph()
    try:
        yield
    finally:
        ecs.select_knowledge, ecs.apply_celebrity_framework_floor, ecs.get_brand_graph = saved


def _marker_hits(text: str, markers: list[str]) -> list[str]:
    low = (text or "").lower()
    return [m for m in markers if m in low]


async def _arm(persona: PersonaClient, transcript: str, entry: dict) -> tuple[str, bool]:
    ctx = {"transcript": transcript, "modality": "voice", "current_state": "idle"}
    with _inject(entry):
        prompt = build_coaching_prompt(ctx)
    rule_text = (entry.get("rule") or "").replace("_", " ")
    rendered = rule_text in prompt  # sanity: the entry actually landed in the prompt
    res = await persona.analyze_with_text_async(prompt=transcript, system_message=prompt, max_tokens=200)
    return (res.get("response") if isinstance(res, dict) else str(res)) or "", rendered


async def main() -> None:
    persona = PersonaClient("persona_response")
    lines: list[str] = ["# B2 — rich-vs-short entry injection\n"]
    for case in CASES:
        short_resp, short_rendered = await _arm(persona, case["transcript"], case["short"])
        rich_resp, rich_rendered = await _arm(persona, case["transcript"], case["rich"])
        sh = _marker_hits(short_resp, case["markers"])
        rh = _marker_hits(rich_resp, case["markers"])
        block = (
            f"## {case['topic']}\n"
            f"Transcript: {case['transcript']!r}\n"
            f"Entry rendered in prompt? short={short_rendered} rich={rich_rendered}\n\n"
            f"SHORT response: {short_resp!r}\n  depth markers hit ({len(sh)}/{len(case['markers'])}): {sh}\n\n"
            f"RICH response:  {rich_resp!r}\n  depth markers hit ({len(rh)}/{len(case['markers'])}): {rh}\n\n"
            f"DELTA (rich minus short markers): {len(rh) - len(sh):+d}  "
            f"→ {'rich depth surfaced' if len(rh) > len(sh) else 'flattened — no extra depth reached Haiku'}\n"
        )
        print(block)
        lines.append(block)
    out = Path(__file__).parent / "B2_RICH_VS_SHORT_RESULTS.md"
    out.write_text("\n".join(lines), encoding="utf-8")
    print(f"[B2] wrote {out}")


if __name__ == "__main__":
    asyncio.run(main())
