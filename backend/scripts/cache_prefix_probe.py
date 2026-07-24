"""Read-only: which prompt inputs move the cached prefix, and where it could be split.

Measurement tool. It calls the real `build_coaching_prompt()` and splits the result at
the real marker `services/llm/persona_client._SESSION_CONTEXT_MARKER`. It writes nothing
and monkeypatches nothing.

Two questions:

  1. WHAT MOVES IT — toggle each `_CONDITIONAL_SECTIONS` gate (and each piece of
     substituted content that lands above the split) against a baseline context, and
     report whether the cached block changes byte-for-byte. Because the block carries a
     single `cache_control`, ANY change costs the whole prefix rewritten — so the Δ
     column is diagnostic, not a cost. Rank causes by flip FREQUENCY, not by size.

  2. WHERE IT COULD SPLIT — `build_coaching_prompt()` renders all of `_CORE_SECTIONS`
     before appending any conditional one, so the cached block is already shaped
     [stable core][volatile tail]. This measures the two halves, which is what makes a
     second breakpoint possible without reordering a single section.

Token counts come from the Anthropic `count_tokens` endpoint. Never tiktoken — that is
OpenAI's tokenizer and undercounts Claude by ~15-20%.

Usage:
    EURA_SHOP_ENABLED=true python scripts/cache_prefix_probe.py

The flag matters: it is ON in Railway and OFF by default locally, and it gates five
commerce sections. Run it the way prod runs, or half the table reads "no".
"""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from prompts.eura_coaching_system import (
    _CORE_SECTIONS,
    _PROMPT_SECTIONS,
    build_coaching_prompt,
)
from services.llm.persona_client import _SESSION_CONTEXT_MARKER

MODEL = "claude-sonnet-4-6"
WRITE_PER_TOK = 3.75 / 1_000_000
READ_PER_TOK = 0.30 / 1_000_000
MIN_CACHEABLE = 2048  # Sonnet 4.6 minimum cacheable prefix

_IDENTITY = {
    "synthesized_anchor": "quiet-luxury minimalist — clean, understated, nothing loud",
    "user_phrasing": ["simple but sharp", "nothing that looks like it's trying"],
    "confidence": 0.72,
}

BASE = {
    "transcript": "what should I wear to dinner tonight",
    "modality": "voice",
    "camera_active": False,
    "camera_available": True,
    "current_state": "idle",
    "taste_identity": _IDENTITY,
}

# (label, ctx overlay, when this flips in a real session)
TOGGLES = [
    ("camera_active=True (voice_mode drops)", {"camera_active": True}, "camera opens mid-session"),
    ("camera_open=True", {"camera_open": True}, "she asked, sheet is up"),
    ("camera_available=False", {"camera_available": False}, "phone reports permission denied"),
    ("camera_declined=True", {"camera_declined": True}, "user closed the sheet"),
    (
        "current_state=coaching_* (escalation)",
        {"current_state": "coaching_outfit"},
        "FSM enters/leaves a coaching_ state",
    ),
    ("modality=text (list format)", {"modality": "text"}, "text turn instead of voice"),
    ("shop_search_empty=True", {"shop_search_empty": True}, "search returned zero"),
    ("shop_search_pending=True", {"shop_search_pending": True}, "search fired, not narrated"),
    (
        "products_shown=True",
        {
            "products_shown": True,
            "shop_products": [{"title": "Chore coat", "source": "Taylor Stitch", "price": "$198"}],
        },
        "products narrated on a prior turn",
    ),
    ("consultation_active=True", {"consultation_active": True}, "first-session offer raised"),
    ("taste_identity absent", {"taste_identity": None}, "confidence < 0.5 or blank anchor"),
    (
        "taste_identity anchor reworded",
        {
            "taste_identity": {
                **_IDENTITY,
                "synthesized_anchor": "workwear-leaning minimalist — sturdier, still quiet",
            },
        },
        "session-end formation/review rewrites it",
    ),
    (
        "taste_identity drift line",
        {
            "taste_identity": {
                **_IDENTITY,
                "change_type": "drift",
                "change_summary": "moving from preppy toward workwear",
            },
        },
        "a review classified a DRIFT",
    ),
    (
        "one more user_phrasing quote",
        {
            "taste_identity": {
                **_IDENTITY,
                "user_phrasing": [*_IDENTITY["user_phrasing"], "put together but not fussy"],
            },
        },
        "extractor adds a quote at session end",
    ),
    (
        "different product in the stash",
        {
            "products_shown": True,
            "shop_products": [{"title": "Waxed trucker", "source": "Flint and Tinder", "price": "$228"}],
        },
        "a NEW search replaces the stash",
    ),
]


def prefix_of(ctx: dict) -> str:
    prompt = build_coaching_prompt(ctx, disable_knowledge_injection=True)
    if _SESSION_CONTEXT_MARKER not in prompt:
        sys.exit("cache marker missing from the assembled prompt — the split would cache everything")
    return prompt.split(_SESSION_CONTEXT_MARKER, 1)[0]


def count_tokens(text: str) -> int:
    from anthropic import Anthropic

    return (
        Anthropic()
        .messages.count_tokens(model=MODEL, system=text, messages=[{"role": "user", "content": "."}])
        .input_tokens
    )


def sha(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()[:8]


def main() -> None:
    base = prefix_of(BASE)
    base_tok = count_tokens(base)
    penalty = base_tok * (WRITE_PER_TOK - READ_PER_TOK)

    print(f"cached prefix: {len(base):,} chars / {base_tok:,} tok (sha {sha(base)})")
    print(
        f"one flip costs a full rewrite: ${base_tok * WRITE_PER_TOK:.4f} write vs "
        f"${base_tok * READ_PER_TOK:.4f} read -> ${penalty:.4f} penalty\n"
    )

    print("== 1. WHAT MOVES THE PREFIX ==")
    print(f"{'toggle':<40} {'moves it':>9} {'Δ tok':>7}  when")
    print("-" * 108)
    moved_count = 0
    for label, overlay, why in TOGGLES:
        p = prefix_of({**BASE, **overlay})
        moved = sha(p) != sha(base)
        moved_count += moved
        delta = f"{count_tokens(p) - base_tok:+d}" if moved else "-"
        print(f"{label:<40} {('YES' if moved else 'no'):>9} {delta:>7}  {why}")
    print(
        f"\n{moved_count}/{len(TOGGLES)} toggles invalidate the whole cached block. "
        f"Each costs the same ${penalty:.4f}, regardless of Δ."
    )

    print("\n== 2. WHERE IT COULD SPLIT ==")
    core = "\n\n---\n\n".join(_PROMPT_SECTIONS[s] for s in _CORE_SECTIONS if s in _PROMPT_SECTIONS)
    if not base.startswith(core):
        sys.exit(
            "core sections are no longer a literal prefix of the cached block — "
            "a second breakpoint at this boundary is NOT safe; re-derive it"
        )

    core_tok = count_tokens(core)
    tail_tok = base_tok - core_tok
    print(f"stable core ({len(_CORE_SECTIONS)} sections) : {core_tok:>6,} tok  {core_tok / base_tok:>4.0%}")
    print(f"volatile conditional tail    : {tail_tok:>6,} tok  {tail_tok / base_tok:>4.0%}")
    print()
    print(f"per-flip penalty today                 : ${penalty:.4f}")
    print(
        f"per-flip penalty with a 2nd breakpoint : ${tail_tok * (WRITE_PER_TOK - READ_PER_TOK):.4f}"
        f"  ({1 - tail_tok / base_tok:.0%} removed, zero sections moved)"
    )
    print()
    print(
        f"core clears the {MIN_CACHEABLE:,}-token Sonnet 4.6 minimum: "
        f"{'yes' if core_tok >= MIN_CACHEABLE else 'NO — it would silently not cache'}. "
        "Anthropic allows 4 breakpoints/request; this would use 2."
    )


if __name__ == "__main__":
    main()
