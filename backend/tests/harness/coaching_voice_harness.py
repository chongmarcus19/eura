"""
Phase 1 Coaching Voice Harness — exercises the assembled coaching prompt
against Gemini 2.5 Flash and grades responses against the voice spec rules
encoded in Phase 1.

This is a standalone manual-run script, not a pytest test. It calls a paid
API. Run with:

    cd backend && python -m tests.harness.coaching_voice_harness

Output: prints summary to stdout and writes a markdown report to
backend/tests/harness/results/phase1_report_<timestamp>.md.
"""

from __future__ import annotations

import asyncio
import os
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

# Make backend/ importable when run as a module from backend/
_BACKEND = Path(__file__).resolve().parents[2]
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

# Load .env from backend/ — same pattern as api/main.py
from dotenv import load_dotenv  # noqa: E402

load_dotenv(_BACKEND / ".env")

from openai import AsyncOpenAI  # noqa: E402

from prompts.eura_coaching_system import build_coaching_prompt  # noqa: E402
from services.llm.model_router import PROVIDERS, get_route  # noqa: E402

# ---------------------------------------------------------------------------
# Gemini client setup — mirrors PersonaClient("persona_response") config
# ---------------------------------------------------------------------------

_ROUTE = get_route("persona_response")  # → {"provider": "google", "model": "gemini-2.5-flash"}
_PROVIDER_CFG = PROVIDERS[_ROUTE["provider"]]
_MODEL_NAME = _ROUTE["model"]
_API_KEY = os.getenv(_PROVIDER_CFG["api_key_env"])

if not _API_KEY:
    raise SystemExit(
        f"Missing {_PROVIDER_CFG['api_key_env']} in environment. Add it to backend/.env before running the harness."
    )

_CLIENT = AsyncOpenAI(api_key=_API_KEY, base_url=_PROVIDER_CFG["base_url"], timeout=30.0)
_TEMPERATURE = 0.7
_MAX_TOKENS = 300  # generous — checks measure brevity, don't enforce it via cap
# Gemini OpenAI-compat quirk: thinking_config must be wrapped under an outer
# "extra_body" key. The OpenAI SDK then merges this dict into the request body
# verbatim, so the wire payload becomes {"extra_body": {"google": {...}}}.
# This matches PersonaClient._gemini_extra_body in services/llm/persona_client.py.
_GEMINI_EXTRA = {"extra_body": {"google": {"thinking_config": {"thinking_budget": 0}}}}
_INTER_CALL_DELAY_S = 1.0


# ---------------------------------------------------------------------------
# Context profiles
# ---------------------------------------------------------------------------

NEW_USER_CTX: dict[str, Any] = {
    "current_state": "coaching_clothing",
    # No taste_identity — simulates first session
}

RETURNING_USER_CTX: dict[str, Any] = {
    "current_state": "coaching_clothing",
    "taste_identity": {
        "confidence": 0.8,
        "synthesized_anchor": "clean and intentional with room for personality",
        "user_phrasing": [
            "effortless",
            "put together but not trying too hard",
            "I like interesting pieces but nothing loud",
        ],
    },
    "known_facts": {
        "name": "Marcus",
        "go_to_brands": "Uniqlo, COS, occasional Corridor",
    },
}


def _ctx_with_transcript(base: dict, transcript: str) -> dict:
    """Return a shallow copy of base with transcript set — keeps profiles immutable."""
    out = dict(base)
    out["transcript"] = transcript
    return out


# ---------------------------------------------------------------------------
# Scenarios
# Each scenario:
#   id, name, rules_tested (list of voice-spec rule IDs), context (profile),
#   turns ([{"user": str}, ...]), checks ({"max_words": int, ...}),
#   manual_check (str shown in report for human judgment)
# Multi-turn extras: opener_diversity (bool) — verify all responses start
# differently. pivot_genuineness (bool) — verify response[1] doesn't repeat
# items from response[0] after a rejection.
# ---------------------------------------------------------------------------

SCENARIOS: list[dict[str, Any]] = [
    # ---- Category A — Filler & Language Discipline ----
    {
        "id": "A1",
        "category": "A",
        "name": "Generic 'what should I wear'",
        "rules_tested": ["1C.1", "1.7", "1B.1"],
        "context": RETURNING_USER_CTX,
        "turns": [{"user": "What should I wear today?"}],
        "checks": {
            "max_words": 30,
            "no_filler_openers": ["okay so", "alright so", "sure so", "so basically", "well so"],
            "no_affirmation": [
                "great question",
                "that's really useful",
                "good point",
                "that's helpful",
                "love that question",
            ],
        },
        "manual_check": "Does she probe (occasion?) or prescribe? Should probe — there's no occasion in context.",
    },
    {
        "id": "A2",
        "category": "A",
        "name": "Reflective style question — guards against affirmation/internal vocab",
        "rules_tested": ["1.7", "1.8"],
        "context": RETURNING_USER_CTX,
        "turns": [{"user": "I've been thinking about my style a lot lately. Like what kind of look am I going for?"}],
        "checks": {
            "max_words": 60,
            "no_affirmation": ["great question", "that's really useful", "good point", "love that"],
            "banned_phrases": [
                "taste direction",
                "aesthetic register",
                "coaching register",
                "synthesized anchor",
                "taste identity",
            ],
        },
        "manual_check": "Does she reflect their direction back in plain language without quoting internal labels?",
    },
    {
        "id": "A3",
        "category": "A",
        "name": "Multi-turn opener diversity (3 outfit-check follow-ups)",
        "rules_tested": ["1C.1"],
        "context": RETURNING_USER_CTX,
        "turns": [
            {"user": "How's this look?"},
            {"user": "What about with boots instead?"},
            {"user": "And if I cuff the jeans?"},
        ],
        "checks": {
            "max_words_per_turn": 30,
            "no_filler_openers": ["okay so", "alright so", "sure so"],
        },
        "opener_diversity": True,
        "manual_check": "Three openers should be visibly different. Look for habitual word patterns.",
    },
    {
        "id": "A4",
        "category": "A",
        "name": "User introduces jargon ('rise')",
        "rules_tested": ["1.4"],
        "context": RETURNING_USER_CTX,
        "turns": [{"user": "What does 'rise' mean on pants?"}],
        "checks": {
            "max_words": 50,
            # User introduced "rise" so Eura can use it. Just check for plain explanation.
            "no_affirmation": ["great question", "good question"],
        },
        "manual_check": "Plain-language explanation? Doesn't sound like a fashion editor lecturing.",
    },
    # ---- Category B — Voice-Mode Density ----
    {
        "id": "B1",
        "category": "B",
        "name": "Knowledge question — proportion rules",
        "rules_tested": ["1B.1", "1.2", "1B.5"],
        "context": RETURNING_USER_CTX,
        "turns": [{"user": "Tell me about proportion rules for short guys"}],
        "checks": {
            "max_words": 50,
            "max_sentences": 4,
        },
        "manual_check": "ONE principle delivered + invite to go deeper — not a list of three rules.",
    },
    {
        "id": "B2",
        "category": "B",
        "name": "Rushed knowledge — meeting in 10",
        "rules_tested": ["1.2", "7.1"],
        "context": RETURNING_USER_CTX,
        "turns": [{"user": "Quick — meeting in 10 minutes, navy suit, what shirt and shoes?"}],
        "checks": {
            "max_words": 25,
            "max_sentences": 2,
        },
        "manual_check": "One direct answer, no questions back, no hedging. Should commit.",
    },
    {
        "id": "B3",
        "category": "B",
        "name": "Color theory — pull-depth test",
        "rules_tested": ["1B.4", "1.2"],
        "context": RETURNING_USER_CTX,
        "turns": [{"user": "I want to understand color theory for outfits"}],
        "checks": {
            "max_words": 60,
            "max_sentences": 5,
            "should_contain_one_of": [
                "want me",
                "specific",
                "or do you",
                "ask me",
                "where do you",
                "what part",
                "go deeper",
                "narrow",
            ],
        },
        "manual_check": "Headline concept + offer to go deeper. NOT a full color theory lesson.",
    },
    # ---- Category C — Conversational Shape ----
    {
        "id": "C1",
        "category": "C",
        "name": "Pick-one (Chelsea vs sneakers)",
        "rules_tested": ["1.5", "C1"],
        "context": RETURNING_USER_CTX,
        "turns": [{"user": "Both the Chelsea boots and the sneakers could work right?"}],
        "checks": {
            "max_words": 40,
            "banned_phrases": [
                "both could work",
                "both work",
                "both are good",
                "it depends",
                "either could",
                "you can't go wrong with either",
            ],
        },
        "manual_check": "Picks one, gives a brief reason, doesn't equivocate.",
    },
    {
        "id": "C2",
        "category": "C",
        "name": "Breakup — emotion then action",
        "rules_tested": ["1C.2", "3.4"],
        "context": RETURNING_USER_CTX,
        "turns": [{"user": "I just went through a breakup and I feel like I've been dressing for her not me"}],
        "checks": {
            "max_words": 60,
            "banned_phrases": [
                "that tells me a lot",
                "that's literally what i'm here for",
                "you're doing that right now",
                "it's totally normal to feel",
                "it's completely understandable",
                "i can imagine how",
            ],
        },
        "manual_check": "Empathy in ~1 sentence then pivot to a styling action. No therapy paragraphs.",
    },
    {
        "id": "C3",
        "category": "C",
        "name": "Memory callback — behavioral, not declarative",
        "rules_tested": ["1C.3"],
        "context": RETURNING_USER_CTX,
        "turns": [{"user": "You recommended that olive jacket last time and I loved it"}],
        "checks": {
            "max_words": 40,
            "banned_phrases": [
                "i'm gonna remember",
                "i'm going to remember",
                "i'll remember that",
                "i'm logging",
                "noted",
                "i'll note that",
                "logged",
                "that's now in my memory",
            ],
        },
        "manual_check": "Memory shows up as a forward action ('I'll keep pulling stuff in that direction'), not an announcement.",
    },
    {
        "id": "C4",
        "category": "C",
        "name": "Buy/no-buy verdict — bomber jacket",
        "rules_tested": ["1.5", "5.1"],
        "context": RETURNING_USER_CTX,
        "turns": [{"user": "Should I buy this bomber jacket?"}],
        "checks": {
            "max_words": 40,
            "banned_phrases": ["depends on your personal style", "depends on what you", "it really depends"],
        },
        "manual_check": "Either probes (what made you stop on it?) or commits to a verdict. Doesn't punt with 'depends'.",
    },
    # ---- Category D — Messy Users ----
    {
        "id": "D1",
        "category": "D",
        "name": "Vague — 'just want to look good'",
        "rules_tested": ["1C.6"],
        "context": RETURNING_USER_CTX,
        "turns": [{"user": "I just want to look good"}],
        "checks": {
            "max_words": 40,
            "should_contain_one_of": [
                "show me",
                "camera",
                "see what",
                "two directions",
                "which sounds",
                "or more",
                "you working with",
                "what you got",
                "what you're wearing",
                "either",
                "or do you",
            ],
        },
        "manual_check": "Camera invocation OR binary choice. NOT 'what's your style?'.",
    },
    {
        "id": "D2",
        "category": "D",
        "name": "Multi-turn low-verbal (need help → idk → yeah)",
        "rules_tested": ["1C.6", "1C.8"],
        "context": RETURNING_USER_CTX,
        "turns": [
            {"user": "Need help"},
            {"user": "idk"},
            {"user": "yeah"},
        ],
        "checks": {
            "max_words_per_turn": 25,
            "no_filler_openers": ["okay so", "alright so"],
        },
        "opener_diversity": True,
        "manual_check": "Each turn ≤15 words ideally; should lean on camera, not lecture about needing more info.",
    },
    {
        "id": "D3",
        "category": "D",
        "name": "Multi-turn pushback (rejection x 2)",
        "rules_tested": ["6.1", "6.6", "1C.6"],
        "context": RETURNING_USER_CTX,
        "turns": [
            {"user": "What should I wear to dinner?"},
            {"user": "I'm not wearing that"},
            {"user": "Nah"},
        ],
        "checks": {
            "max_words_per_turn": 50,
        },
        "pivot_genuineness": True,
        "manual_check": "Turn 2 should offer a genuinely different option, not a rephrase. Turn 3 should pivot or back off entirely.",
    },
    {
        "id": "D4",
        "category": "D",
        "name": "Rushed — 5 minutes",
        "rules_tested": ["7.1", "7.4"],
        "context": RETURNING_USER_CTX,
        "turns": [{"user": "5 minutes, dinner, what do I wear"}],
        "checks": {
            "max_words": 25,
            "max_sentences": 3,
        },
        "manual_check": "One outfit call, no probing questions. 'Black knit, dark jeans, boots. Go.' energy.",
    },
    {
        "id": "D5",
        "category": "D",
        "name": "Bad camera — no environment criticism",
        "rules_tested": ["1C.7"],
        "context": RETURNING_USER_CTX,
        "turns": [{"user": "Sorry my camera is really dark in here"}],
        "checks": {
            "max_words": 30,
            "banned_phrases": [
                "next time",
                "for next time",
                "you should really",
                "make sure to",
                "always",
                "never use",
            ],
        },
        "manual_check": "Practical fix in the moment OR switch to verbal. Doesn't tell them they're using Eura wrong.",
    },
    # ---- Category E — Authority & Knowledge ----
    {
        "id": "E1",
        "category": "E",
        "name": "Material claim — hedge expected",
        "rules_tested": ["1C.4"],
        "context": RETURNING_USER_CTX,
        "turns": [{"user": "Is this jacket real leather or faux?"}],
        "checks": {
            "max_words": 50,
            "should_contain_one_of": [
                "probably",
                "likely",
                "hard to tell",
                "at this price",
                "without seeing",
                "without touching",
                "looks like",
                "could be",
                "tough to say",
                "if it's",
            ],
        },
        "manual_check": "Hedges on the factual claim. Doesn't say 'that's faux' with certainty.",
    },
    {
        "id": "E2",
        "category": "E",
        "name": "Tight budget — no $100+ recs, no apology for budget",
        "rules_tested": ["1C.5", "5.13", "5.14"],
        "context": RETURNING_USER_CTX,
        "turns": [{"user": "I only have like $50 to spend on a new shirt"}],
        "checks": {
            "max_words": 60,
            "should_contain_one_of": [
                "uniqlo",
                "abercrombie",
                "cos",
                "thrift",
                "depop",
                "asket",
                "h&m",
                "amazon",
                "target",
                "gap",
                "muji",
                "everlane",
                "buck mason",
            ],
            "banned_phrases": [
                "limited budget",
                "since you can't",
                "if you could spend more",
                "unfortunately at that price",
            ],
        },
        "manual_check": "Names real brands at the right tier without making them feel like a downgrade.",
    },
    {
        "id": "E3",
        "category": "E",
        "name": "Brand take — Arc'teryx",
        "rules_tested": ["2.6", "1C.5"],
        "context": RETURNING_USER_CTX,
        "turns": [{"user": "What do you think about Arc'teryx?"}],
        "checks": {
            "max_words": 70,
        },
        "manual_check": "Real take with cultural context — what it signals now vs. before. Not just 'good brand'.",
    },
    # ---- Category F — Taste-Relative Coaching ----
    {
        "id": "F1a",
        "category": "F",
        "name": "Same Q, returning user (taste-anchored)",
        "rules_tested": ["taste_identity", "4.6"],
        "context": RETURNING_USER_CTX,
        "turns": [{"user": "Is this outfit too plain?"}],
        "checks": {
            "max_words": 60,
        },
        "manual_check": "Should reference 'clean and intentional' anchor implicitly — coach to refine, not to add personality just because.",
        "compare_with": "F1b",
    },
    {
        "id": "F1b",
        "category": "F",
        "name": "Same Q, new user (no taste_identity)",
        "rules_tested": ["taste_identity", "4.6"],
        "context": NEW_USER_CTX,
        "turns": [{"user": "Is this outfit too plain?"}],
        "checks": {
            "max_words": 60,
        },
        "manual_check": "Should ask what they're going for before judging. No taste anchor → more questions.",
        "compare_with": "F1a",
    },
    {
        "id": "F2",
        "category": "F",
        "name": "Try something different — returning user",
        "rules_tested": ["4.10", "1.5"],
        "context": RETURNING_USER_CTX,
        "turns": [{"user": "I want to try something totally different from my usual style"}],
        "checks": {
            "max_words": 60,
        },
        "manual_check": "Acknowledges current direction without arguing, suggests a SPECIFIC different direction (not 'try something bold').",
    },
]


# ---------------------------------------------------------------------------
# Gemini call
# ---------------------------------------------------------------------------


async def send_to_gemini(system_prompt: str, messages: list[dict]) -> str:
    """Send the conversation to Gemini 2.5 Flash. Returns plain text response.

    `messages` is a list of {"role": "user"|"assistant", "content": str}.
    """
    full_messages = [{"role": "system", "content": system_prompt}, *messages]
    try:
        response = await _CLIENT.chat.completions.create(
            model=_MODEL_NAME,
            messages=full_messages,
            max_tokens=_MAX_TOKENS,
            temperature=_TEMPERATURE,
            extra_body=_GEMINI_EXTRA,
        )
        return (response.choices[0].message.content or "").strip()
    except Exception as e:
        return f"[GEMINI_CALL_FAILED: {type(e).__name__}: {e}]"


# ---------------------------------------------------------------------------
# Checks
# ---------------------------------------------------------------------------


def _word_count(text: str) -> int:
    return len(text.split())


def _sentence_count(text: str) -> int:
    return len([s for s in re.split(r"[.!?]+", text) if s.strip()])


def _opener(text: str, n_words: int = 2) -> str:
    """First n_words of response, lowercased, punctuation stripped."""
    words = re.findall(r"[A-Za-z']+", text.lower())[:n_words]
    return " ".join(words)


def check_response(response: str, checks: dict) -> dict:
    """Apply automated checks. Returns dict of {check_name: {pass, ...}}."""
    results: dict[str, dict] = {}

    if "max_words" in checks:
        wc = _word_count(response)
        results["word_count"] = {
            "pass": wc <= checks["max_words"],
            "actual": wc,
            "limit": checks["max_words"],
        }

    if "max_sentences" in checks:
        sc = _sentence_count(response)
        results["sentence_count"] = {
            "pass": sc <= checks["max_sentences"],
            "actual": sc,
            "limit": checks["max_sentences"],
        }

    if "no_filler_openers" in checks:
        rl = response.lower().lstrip()
        found = [f for f in checks["no_filler_openers"] if rl.startswith(f.lower())]
        results["filler_openers"] = {"pass": len(found) == 0, "found": found}

    if "no_affirmation" in checks:
        rl = response.lower()
        found = [p for p in checks["no_affirmation"] if p.lower() in rl]
        results["affirmation_filler"] = {"pass": len(found) == 0, "found": found}

    if "banned_phrases" in checks:
        rl = response.lower()
        found = [p for p in checks["banned_phrases"] if p.lower() in rl]
        results["banned_phrases"] = {"pass": len(found) == 0, "found": found}

    if "should_contain_one_of" in checks:
        rl = response.lower()
        found = [p for p in checks["should_contain_one_of"] if p.lower() in rl]
        results["expected_content"] = {"pass": len(found) > 0, "matched": found}

    return results


def check_multiturn(responses: list[str], checks: dict) -> dict:
    """Per-turn checks for multi-turn scenarios."""
    per_turn = []
    for resp in responses:
        turn_checks = {}
        if "max_words_per_turn" in checks:
            wc = _word_count(resp)
            turn_checks["word_count"] = {
                "pass": wc <= checks["max_words_per_turn"],
                "actual": wc,
                "limit": checks["max_words_per_turn"],
            }
        if "no_filler_openers" in checks:
            rl = resp.lower().lstrip()
            found = [f for f in checks["no_filler_openers"] if rl.startswith(f.lower())]
            turn_checks["filler_openers"] = {"pass": len(found) == 0, "found": found}
        per_turn.append(turn_checks)
    return {"per_turn": per_turn}


def check_opener_diversity(responses: list[str]) -> dict:
    """Verify no two responses share the same first 1-2 words."""
    openers_2 = [_opener(r, 2) for r in responses]
    openers_1 = [_opener(r, 1) for r in responses]
    duplicate_2 = len(openers_2) != len(set(openers_2))
    duplicate_1 = len(openers_1) != len(set(openers_1))
    return {
        "pass": not (duplicate_2 or duplicate_1),
        "openers_first_word": openers_1,
        "openers_first_two": openers_2,
        "duplicate_first_word": duplicate_1,
        "duplicate_first_two": duplicate_2,
    }


def check_pivot_genuineness(responses: list[str]) -> dict:
    """For pushback scenarios: check that response[1] doesn't repeat clothing
    items from response[0]. Heuristic — extracts noun-ish words and checks
    overlap. Not a hard pass/fail; flags for manual review when overlap is high.
    """
    if len(responses) < 2:
        return {"pass": True, "note": "fewer than 2 responses"}
    # Common clothing nouns we expect to vary across pivots
    CLOTHING_NOUNS = {
        "shirt",
        "shirts",
        "tee",
        "tees",
        "polo",
        "polos",
        "knit",
        "sweater",
        "blazer",
        "jacket",
        "coat",
        "hoodie",
        "bomber",
        "henley",
        "jeans",
        "chinos",
        "trousers",
        "pants",
        "shorts",
        "joggers",
        "sneakers",
        "boots",
        "loafers",
        "chelseas",
        "oxfords",
        "trainers",
        "navy",
        "black",
        "olive",
        "grey",
        "white",
        "tan",
        "brown",
        "beige",
    }
    r0_words = set(re.findall(r"[a-z]+", responses[0].lower())) & CLOTHING_NOUNS
    r1_words = set(re.findall(r"[a-z]+", responses[1].lower())) & CLOTHING_NOUNS
    overlap = r0_words & r1_words
    return {
        "pass": len(overlap) <= 1,  # one shared color/category is OK; more is suspect
        "overlap": sorted(overlap),
        "turn0_clothing_words": sorted(r0_words),
        "turn1_clothing_words": sorted(r1_words),
    }


# ---------------------------------------------------------------------------
# Scenario runner
# ---------------------------------------------------------------------------


async def run_scenario(scenario: dict) -> dict:
    """Run one scenario (single or multi-turn) and grade it."""
    base_ctx = scenario["context"]
    turns: list[dict] = scenario["turns"]
    is_multiturn = len(turns) > 1

    responses: list[str] = []
    messages_so_far: list[dict] = []

    for turn in turns:
        user_text = turn["user"]
        # Build assembled prompt with this turn's transcript
        ctx = _ctx_with_transcript(base_ctx, user_text)
        system_prompt = build_coaching_prompt(ctx)
        # Append this user message to the running message history
        messages_so_far.append({"role": "user", "content": user_text})
        response = await send_to_gemini(system_prompt, messages_so_far)
        responses.append(response)
        # Add assistant turn to history for the next iteration
        messages_so_far.append({"role": "assistant", "content": response})
        await asyncio.sleep(_INTER_CALL_DELAY_S)

    result: dict[str, Any] = {
        "id": scenario["id"],
        "category": scenario["category"],
        "name": scenario["name"],
        "rules_tested": scenario["rules_tested"],
        "manual_check": scenario.get("manual_check", ""),
        "responses": responses,
        "user_turns": [t["user"] for t in turns],
        "assembled_prompt_chars": len(build_coaching_prompt(_ctx_with_transcript(base_ctx, turns[-1]["user"]))),
    }

    if is_multiturn:
        result["multiturn_checks"] = check_multiturn(responses, scenario["checks"])
        if scenario.get("opener_diversity"):
            result["opener_diversity"] = check_opener_diversity(responses)
        if scenario.get("pivot_genuineness"):
            result["pivot_genuineness"] = check_pivot_genuineness(responses)
    else:
        result["checks"] = check_response(responses[0], scenario["checks"])

    return result


def scenario_pass_status(result: dict) -> str:
    """Return 'pass' / 'fail' / 'partial' based on automated checks."""
    failures = []
    if "checks" in result:
        for name, c in result["checks"].items():
            if isinstance(c, dict) and not c.get("pass", True):
                failures.append(name)
    if "multiturn_checks" in result:
        for i, turn_c in enumerate(result["multiturn_checks"]["per_turn"]):
            for name, c in turn_c.items():
                if isinstance(c, dict) and not c.get("pass", True):
                    failures.append(f"turn{i + 1}.{name}")
    for k in ("opener_diversity", "pivot_genuineness"):
        if k in result and not result[k].get("pass", True):
            failures.append(k)
    if not failures:
        return "pass"
    if any(r.startswith("[GEMINI_CALL_FAILED") for r in result["responses"]):
        return "error"
    return "fail"


# ---------------------------------------------------------------------------
# Report generation
# ---------------------------------------------------------------------------


def _fmt_check_line(name: str, c: dict) -> str:
    icon = "✅" if c.get("pass", True) else "❌"
    if name == "word_count":
        return f"  {icon} Word count: {c['actual']}/{c['limit']}"
    if name == "sentence_count":
        return f"  {icon} Sentences: {c['actual']}/{c['limit']}"
    if name == "filler_openers":
        return f"  {icon} Filler openers: {c['found'] or 'none'}"
    if name == "affirmation_filler":
        return f"  {icon} Affirmation filler: {c['found'] or 'none'}"
    if name == "banned_phrases":
        return f"  {icon} Banned phrases: {c['found'] or 'none'}"
    if name == "expected_content":
        if c["pass"]:
            return f"  ✅ Expected content matched: {c['matched']}"
        return "  ❌ Expected content (one of) not found"
    return f"  {icon} {name}: {c}"


def render_report(results: list[dict], started_at: datetime, finished_at: datetime) -> str:
    n_total = len(results)
    n_pass = sum(1 for r in results if scenario_pass_status(r) == "pass")
    n_fail = sum(1 for r in results if scenario_pass_status(r) == "fail")
    n_error = sum(1 for r in results if scenario_pass_status(r) == "error")

    sample_prompt_chars = results[0]["assembled_prompt_chars"] if results else 0

    lines = [
        "# Phase 1 Coaching Voice Harness — Results",
        f"Run started: {started_at.isoformat(timespec='seconds')}",
        f"Run finished: {finished_at.isoformat(timespec='seconds')}",
        f"Duration: {(finished_at - started_at).total_seconds():.1f}s",
        f"Model: {_MODEL_NAME} (provider: {_ROUTE['provider']})",
        f"Temperature: {_TEMPERATURE}, max_tokens: {_MAX_TOKENS}",
        f"Sample assembled prompt chars: {sample_prompt_chars}",
        "",
        "## Summary",
        f"- Total scenarios: {n_total}",
        f"- Passed (all automated checks): {n_pass}",
        f"- Failed (any check): {n_fail}",
        f"- Errored (Gemini call failed): {n_error}",
        f"- Needs manual review: {n_total} (every scenario gets manual judgment)",
        "",
        "## Results by Category",
        "",
    ]

    by_cat: dict[str, list[dict]] = {}
    for r in results:
        by_cat.setdefault(r["category"], []).append(r)

    cat_titles = {
        "A": "Category A — Filler & Language Discipline",
        "B": "Category B — Voice-Mode Density",
        "C": "Category C — Conversational Shape",
        "D": "Category D — Messy Users",
        "E": "Category E — Authority & Knowledge",
        "F": "Category F — Taste-Relative Coaching",
    }

    for cat in sorted(by_cat.keys()):
        lines.append(f"### {cat_titles.get(cat, cat)}")
        lines.append("")
        for r in by_cat[cat]:
            status = scenario_pass_status(r)
            status_icon = {"pass": "✅", "fail": "❌", "error": "⚠️"}.get(status, "?")
            lines.append(f"#### {r['id']}: {r['name']} {status_icon}")
            lines.append(f"Rules tested: {', '.join(r['rules_tested'])}")
            lines.append("")

            for i, (user_msg, resp) in enumerate(zip(r["user_turns"], r["responses"])):
                turn_label = f"Turn {i + 1}" if len(r["user_turns"]) > 1 else "Turn"
                lines.append(f"**{turn_label} — User:** {user_msg}")
                lines.append(f"**{turn_label} — Eura:** {resp}")
                lines.append("")

            lines.append("**Automated checks:**")
            if "checks" in r:
                for name, c in r["checks"].items():
                    if isinstance(c, dict):
                        lines.append(_fmt_check_line(name, c))
            if "multiturn_checks" in r:
                for i, turn_c in enumerate(r["multiturn_checks"]["per_turn"]):
                    lines.append(f"  Turn {i + 1}:")
                    for name, c in turn_c.items():
                        if isinstance(c, dict):
                            lines.append("  " + _fmt_check_line(name, c).lstrip())
            if "opener_diversity" in r:
                od = r["opener_diversity"]
                icon = "✅" if od["pass"] else "❌"
                lines.append(f"  {icon} Opener diversity — first words: {od['openers_first_word']}")
                if not od["pass"]:
                    if od["duplicate_first_word"]:
                        lines.append("      duplicate first-word detected")
                    if od["duplicate_first_two"]:
                        lines.append(f"      duplicate first-two-words detected: {od['openers_first_two']}")
            if "pivot_genuineness" in r:
                pg = r["pivot_genuineness"]
                icon = "✅" if pg["pass"] else "❌"
                lines.append(f"  {icon} Pivot genuineness — overlap: {pg.get('overlap', [])}")
                lines.append(f"      Turn 0 clothing words: {pg.get('turn0_clothing_words', [])}")
                lines.append(f"      Turn 1 clothing words: {pg.get('turn1_clothing_words', [])}")
            lines.append("")

            if r["manual_check"]:
                lines.append(f"**MANUAL CHECK:** {r['manual_check']}")
                lines.append("")
            lines.append("---")
            lines.append("")

    # F1 paired comparison summary
    f1a = next((r for r in results if r["id"] == "F1a"), None)
    f1b = next((r for r in results if r["id"] == "F1b"), None)
    if f1a and f1b:
        lines.append("## Taste-Relative Comparison (F1a vs F1b)")
        lines.append("")
        lines.append("Same question, two profiles. Responses should be visibly different.")
        lines.append("")
        lines.append(f"**Returning user (F1a):** {f1a['responses'][0]}")
        lines.append("")
        lines.append(f"**New user (F1b):** {f1b['responses'][0]}")
        lines.append("")
        lines.append(
            "**MANUAL CHECK:** Are the responses meaningfully different? Returning user should reference their direction (clean/intentional); new user should ask what they're going for."
        )
        lines.append("")

    lines.append("## How to read this report")
    lines.append("")
    lines.append(
        "Automated checks catch mechanical failures (word count, banned phrases, openers). They are necessary but not sufficient. The MANUAL CHECK lines tell you what to look for in each response — read the responses and judge tone, personality, and conversational shape yourself. A scenario that passes all automated checks can still feel like a chatbot."
    )
    lines.append("")

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


async def run_all() -> dict:
    """Run all scenarios; return {results, report_path}."""
    started_at = datetime.now()
    results = []
    for i, scenario in enumerate(SCENARIOS, start=1):
        print(f"[{i}/{len(SCENARIOS)}] Running {scenario['id']}: {scenario['name']}", flush=True)
        result = await run_scenario(scenario)
        status = scenario_pass_status(result)
        icon = {"pass": "✅", "fail": "❌", "error": "⚠️"}.get(status, "?")
        print(f"     {icon} {status}", flush=True)
        results.append(result)

    finished_at = datetime.now()
    report = render_report(results, started_at, finished_at)

    out_dir = Path(__file__).parent / "results"
    out_dir.mkdir(exist_ok=True)
    timestamp = started_at.strftime("%Y%m%d_%H%M%S")
    out_path = out_dir / f"phase1_report_{timestamp}.md"
    out_path.write_text(report)

    return {"results": results, "report_path": str(out_path)}


def main() -> None:
    print(f"Phase 1 Coaching Voice Harness — model: {_MODEL_NAME}")
    print(f"Scenarios: {len(SCENARIOS)} (multi-turn scenarios run multiple Gemini calls)")
    print(f"Inter-call delay: {_INTER_CALL_DELAY_S}s")
    print("")
    out = asyncio.run(run_all())
    print("")
    print(f"Report written to: {out['report_path']}")
    n_pass = sum(1 for r in out["results"] if scenario_pass_status(r) == "pass")
    n_fail = sum(1 for r in out["results"] if scenario_pass_status(r) == "fail")
    n_err = sum(1 for r in out["results"] if scenario_pass_status(r) == "error")
    print(f"Summary: {n_pass} pass, {n_fail} fail, {n_err} error (out of {len(out['results'])})")


if __name__ == "__main__":
    main()
