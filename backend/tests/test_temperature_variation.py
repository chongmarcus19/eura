"""
Temperature variation harness for the coaching LLM (Claude Haiku 4.5).

Reproduces the "Eura sounds the same every session" bug at temperature=0.7
and measures how much variation increases as temperature climbs. The output
table tells us which temperature maximizes lexical variety without losing
coherence.

Usage:
    cd backend && python tests/test_temperature_variation.py

Cost: 4 inputs x 6 temperatures x 3 runs = 72 calls. At Haiku 4.5 pricing
(~$1/M input, ~$5/M output) with max_tokens=300 and a ~1500-token system
prompt, this is ~$0.50 total. Should complete in 2-3 minutes.

Reads ANTHROPIC_API_KEY from backend/.env if not present in the environment.
"""

from __future__ import annotations

import asyncio
import os
import sys
import time
from pathlib import Path
from statistics import mean

# backend/ on sys.path so we can reuse the real prompt assembly.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def _load_env_from_dotenv() -> None:
    """Pull ANTHROPIC_API_KEY out of backend/.env if it's not already set."""
    if os.getenv("ANTHROPIC_API_KEY"):
        return
    env_path = Path(__file__).resolve().parent.parent / ".env"
    if not env_path.exists():
        return
    for raw in env_path.read_text().splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, _, v = line.partition("=")
        k = k.strip()
        v = v.strip().strip('"').strip("'")
        if k and v and k not in os.environ:
            os.environ[k] = v


_load_env_from_dotenv()

from anthropic import AsyncAnthropic  # noqa: E402

MODEL = "claude-haiku-4-5-20251001"
MAX_TOKENS = 300
TEMPERATURES = [0.7, 0.8, 0.85, 0.9, 0.95, 1.0]
RUNS_PER_CELL = 3

TEST_INPUTS = [
    "Hey im trying to figure out my style. I think im into like a relaxed streetwear thing but I also want to look put together",
    "Is gorpcore dead?",
    "What do you think about layering in the summer?",
    "Should I get New Balance 990s or is that played out?",
]


def _build_realistic_system_prompt() -> str:
    """Approximate the real coaching system prompt.

    We don't import build_coaching_prompt() because it pulls in DB / knowledge
    selector / brand_graph singletons that aren't useful for the variation
    measurement. The shape that matters is: personality rules + knowledge
    entries + a per-turn instruction block. Realistic length (~1.5K tokens).
    """
    return (
        "You are Eura, a personal fashion stylist. You have genuine fashion "
        "expertise — color theory, proportion, silhouette, fabric, occasion "
        "dressing — and you share it naturally, like a knowledgeable friend. "
        "You have opinions and state them directly. You're warm but never "
        "generic — when you compliment, you're specific about what works and "
        "why. When something doesn't work, you say so honestly.\n\n"
        "BREVITY: Answer fashion questions in 2-4 sentences. Give the rule, "
        "one exception or example, and move on. If they want more depth, "
        "they'll ask.\n\n"
        "RELEVANT STYLING KNOWLEDGE:\n"
        "- relaxed_streetwear_proportions: Loose top + slightly less-loose "
        "bottom keeps the look intentional, not sloppy. Anchor with one fitted "
        "element (a slim cap, a tucked layer, fitted footwear).\n"
        "- gorpcore_status_2026: Gorpcore as a pure trend has faded — the "
        "technical-shell-as-streetwear move is now baseline, not novelty. "
        "Salomons, Arc'teryx fleeces, Patagonia retro pieces still read well, "
        "but pairing them with traditional menswear is what reads current.\n"
        "- summer_layering_principle: Layering in summer works only with "
        "breathable, ventilated fabrics — open-weave linen overshirt, sheer "
        "merino, mesh underlayer. The added piece must serve a function "
        "(sun, AC, transition) or it looks try-hard.\n"
        "- new_balance_990_status: The 990 line is established silhouette, "
        "not hype — it's never played out, but the colorway and pairing "
        "matter. Grey is the canonical move; the 990v6 is the latest "
        "iteration. 2002R is the cheaper sibling with similar shape.\n\n"
        "TEXT MODE DENSITY:\n"
        "Keep responses to 3 sentences max — even when you have knowledge "
        "to draw from. Pick the single most relevant point, not all of them. "
        "The user can always ask for more. Think text message, not paragraph.\n\n"
        "BANNED FILLERS:\n"
        'Never start a response with "Okay so", "So basically", "Alright so", '
        "or any filler-then-content pattern. Start with the substance.\n"
        'Don\'t say: "Okay so gorpcore is..." '
        'Do say: "Gorpcore shifted..."'
    )


SYSTEM_PROMPT = _build_realistic_system_prompt()


async def _call_haiku(client: AsyncAnthropic, user_input: str, temperature: float) -> tuple[str, int]:
    """Returns (response_text, char_count). Empty string on any error."""
    try:
        resp = await client.messages.create(
            model=MODEL,
            max_tokens=MAX_TOKENS,
            temperature=temperature,
            system=SYSTEM_PROMPT,
            messages=[{"role": "user", "content": user_input}],
        )
        text = "".join(getattr(b, "text", "") or "" for b in resp.content)
        return text.strip(), len(text)
    except Exception as e:
        print(f"  ERROR @ temp={temperature} input={user_input[:40]!r}: {e}")
        return "", 0


def _opening_phrase(text: str, n_words: int = 5) -> str:
    """First N words, lowercased, stripped of punctuation. Used as the
    'lexical fingerprint' for variation scoring — if Eura starts the same
    three responses with "That's actually the sweet spot", variation is low."""
    words = text.split()[:n_words]
    cleaned = " ".join(w.strip(".,!?\"'").lower() for w in words)
    return cleaned


def _pairwise_distance(responses: list[str]) -> float:
    """Average pairwise character-level edit distance, normalized by max length.
    Returns 0.0 for identical responses, ~1.0 for completely different ones.
    No external dependencies — quadratic Levenshtein is fine for 3 short strings."""
    if len(responses) < 2:
        return 0.0
    valid = [r for r in responses if r]
    if len(valid) < 2:
        return 0.0

    def lev(a: str, b: str) -> int:
        if not a:
            return len(b)
        if not b:
            return len(a)
        prev = list(range(len(b) + 1))
        for i, ca in enumerate(a, 1):
            cur = [i] + [0] * len(b)
            for j, cb in enumerate(b, 1):
                cost = 0 if ca == cb else 1
                cur[j] = min(cur[j - 1] + 1, prev[j] + 1, prev[j - 1] + cost)
            prev = cur
        return prev[-1]

    pairs = [(valid[i], valid[j]) for i in range(len(valid)) for j in range(i + 1, len(valid))]
    distances = []
    for a, b in pairs:
        max_len = max(len(a), len(b))
        if max_len == 0:
            continue
        distances.append(lev(a, b) / max_len)
    return mean(distances) if distances else 0.0


def _coherence_flag(text: str, user_input: str) -> bool:
    """Returns True if the response looks incoherent. Heuristic: very short
    (under 20 chars), repeats the user's exact question, contains obvious
    LLM error markers ("I cannot", "as an AI"), or has clearly nonsensical
    repetition (same 4-word phrase twice in a row)."""
    if not text or len(text) < 20:
        return True
    lower = text.lower()
    if any(marker in lower for marker in ("as an ai", "i cannot help", "i'm just an ai")):
        return True
    if user_input.lower().strip("?.!") in lower:
        # Echo-back of the question is a coherence failure
        return True
    words = lower.split()
    return any(words[i : i + 4] == words[i + 4 : i + 8] for i in range(len(words) - 7))


def _bucket(score: float, thresholds: tuple[float, float]) -> str:
    lo, hi = thresholds
    if score < lo:
        return "low"
    if score < hi:
        return "medium"
    return "high"


async def _sweep() -> dict:
    """Returns nested dict keyed by temperature → {variation, coherence, length, samples}."""
    client = AsyncAnthropic(api_key=os.environ["ANTHROPIC_API_KEY"])
    results: dict[float, dict] = {}

    for temp in TEMPERATURES:
        print(f"\n=== Temperature {temp} ===")
        per_input_variation: list[float] = []
        per_input_openings_unique: list[int] = []
        coherence_issues = 0
        all_lengths: list[int] = []
        samples: dict[str, list[str]] = {}

        for user_input in TEST_INPUTS:
            print(f"  input: {user_input[:60]}...")
            tasks = [_call_haiku(client, user_input, temp) for _ in range(RUNS_PER_CELL)]
            outcomes = await asyncio.gather(*tasks)
            texts = [t for t, _ in outcomes]
            samples[user_input] = texts
            lengths = [n for _, n in outcomes if n > 0]
            all_lengths.extend(lengths)

            # Variation: pairwise edit distance across the 3 runs
            var_score = _pairwise_distance(texts)
            per_input_variation.append(var_score)

            # Opening uniqueness: count distinct opening phrases
            openings = {_opening_phrase(t) for t in texts if t}
            per_input_openings_unique.append(len(openings))

            # Coherence
            for t in texts:
                if _coherence_flag(t, user_input):
                    coherence_issues += 1

            print(
                f"    variation={var_score:.2f} | unique_openings={len(openings)}/3 | "
                f"avg_len={mean(lengths) if lengths else 0:.0f}"
            )

        results[temp] = {
            "variation": mean(per_input_variation) if per_input_variation else 0.0,
            "openings_unique_avg": mean(per_input_openings_unique) if per_input_openings_unique else 0.0,
            "coherence_issues": coherence_issues,
            "avg_length": mean(all_lengths) if all_lengths else 0.0,
            "samples": samples,
        }

    return results


def _print_table(results: dict) -> None:
    print("\n" + "=" * 88)
    print(
        f"{'Temperature':<12} | {'Variation':<10} | {'Unique opens':<13} | {'Coherence':<10} | {'Avg len':<8} | Verdict"
    )
    print("-" * 88)
    var_scores = [r["variation"] for r in results.values()]
    var_thresh = (
        (max(var_scores) - min(var_scores)) * 0.33 + min(var_scores),
        (max(var_scores) - min(var_scores)) * 0.67 + min(var_scores),
    )
    best: tuple[float, float] | None = None
    for temp, r in results.items():
        variation = r["variation"]
        bucket = _bucket(variation, var_thresh)
        coh = r["coherence_issues"]
        verdict_parts = []
        if bucket == "low":
            verdict_parts.append("too repetitive")
        if coh > 0:
            verdict_parts.append(f"{coh} coherence issue(s)")
        if not verdict_parts:
            verdict_parts.append("ok")
            if best is None or variation > best[1]:
                best = (temp, variation)
        print(
            f"{temp:<12} | {bucket:<10} ({variation:.2f}) | "
            f"{r['openings_unique_avg']:<13.2f} | {coh:<10} | "
            f"{r['avg_length']:<8.0f} | {', '.join(verdict_parts)}"
        )
    print("=" * 88)
    if best is not None:
        print(f"\nRECOMMENDED: temperature={best[0]} (variation={best[1]:.2f}, 0 coherence issues)")
    else:
        print("\nNo temperature passed both gates — manual review needed.")


def _print_samples(results: dict) -> None:
    """Dump the actual responses for the highest-temperature cell — useful for
    sanity-checking coherence claims."""
    top = max(results.keys())
    print(f"\n=== Sample responses at temperature={top} ===")
    for user_input, texts in results[top]["samples"].items():
        print(f"\nINPUT: {user_input}")
        for i, t in enumerate(texts, 1):
            print(f"  [{i}] {t[:200]}{'...' if len(t) > 200 else ''}")


async def main() -> int:
    if not os.getenv("ANTHROPIC_API_KEY"):
        print("ERROR: ANTHROPIC_API_KEY not set (checked env and backend/.env)")
        return 1
    t0 = time.monotonic()
    results = await _sweep()
    elapsed = time.monotonic() - t0
    _print_table(results)
    _print_samples(results)
    print(f"\nElapsed: {elapsed:.1f}s | Total calls: {len(TEMPERATURES) * len(TEST_INPUTS) * RUNS_PER_CELL}")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
