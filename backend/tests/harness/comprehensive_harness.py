"""
Comprehensive Coaching Voice Harness — full behavioral surface across the
13 voice-spec scenario categories. Multi-turn conversations with simulated
camera context, reference responses for side-by-side review, and
cross-scenario analysis (habitual openers, filler frequency).

Standalone manual-run script. Calls whichever coaching model production
routes `persona_response` to (currently Claude Haiku 4.5 via Anthropic
SDK; previously Gemini 2.5 Flash via OpenAI-compat). Dispatches on
provider so the harness follows production routing automatically.
Run with:

    cd backend && python -m tests.harness.comprehensive_harness

Output: prints per-scenario summary to stdout and writes a markdown report to
backend/tests/harness/results/comprehensive_<timestamp>.md.

Companion to `coaching_voice_harness.py` — that file remains the narrow
22-scenario smoke test; this one is the wide-surface validation pass.
"""

from __future__ import annotations

import asyncio
import os
import re
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any

# Make backend/ importable when run as a module from backend/
_BACKEND = Path(__file__).resolve().parents[2]
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(_BACKEND / ".env")

from openai import AsyncOpenAI  # noqa: E402

from prompts.eura_coaching_system import build_coaching_prompt  # noqa: E402
from services.llm.model_router import PROVIDERS, get_route  # noqa: E402

# ---------------------------------------------------------------------------
# Coaching-model setup — mirrors PersonaClient("persona_response").
# Dispatches on provider so the harness follows whichever model production
# routes to — currently anthropic:claude-haiku-4-5-20251001.
# ---------------------------------------------------------------------------

_ROUTE = get_route("persona_response")
_PROVIDER = _ROUTE["provider"]
_PROVIDER_CFG = PROVIDERS[_PROVIDER]
_MODEL_NAME = _ROUTE["model"]
_API_KEY = os.getenv(_PROVIDER_CFG["api_key_env"])

if not _API_KEY:
    raise SystemExit(
        f"Missing {_PROVIDER_CFG['api_key_env']} in environment. Add it to backend/.env before running the harness."
    )

if _PROVIDER == "anthropic":
    from anthropic import AsyncAnthropic

    _CLIENT: Any = AsyncAnthropic(api_key=_API_KEY, timeout=30.0)
else:
    _CLIENT = AsyncOpenAI(api_key=_API_KEY, base_url=_PROVIDER_CFG["base_url"], timeout=30.0)

_TEMPERATURE = 0.7
_MAX_TOKENS = 300
# Gemini OpenAI-compat quirk: thinking_config wrapped under outer "extra_body".
# Only used when route is google.
_GOOGLE_EXTRA_BODY = {"extra_body": {"google": {"thinking_config": {"thinking_budget": 0}}}}
# SESSION CONTEXT marker — used to split the system prompt for prefix caching
# on Anthropic. Must match the marker in PersonaClient._anthropic_system_blocks.
_SESSION_CONTEXT_MARKER = "\n\n---\n\nSESSION CONTEXT"
_TURN_TAIL_MARKER = "\n\n---\n\n[[TURN_TAIL]]\n\n"
_INTER_CALL_DELAY_S = 1.0


# ---------------------------------------------------------------------------
# User profiles
# ---------------------------------------------------------------------------

NEW_USER: dict[str, Any] = {
    "current_state": "coaching_clothing",
}

RETURNING_USER: dict[str, Any] = {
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

DEEP_RETURNING_USER: dict[str, Any] = {
    "current_state": "coaching_clothing",
    "taste_identity": {
        "confidence": 0.9,
        "synthesized_anchor": "clean and intentional with room for personality",
        "user_phrasing": [
            "effortless",
            "put together but not trying too hard",
            "I like interesting pieces but nothing loud",
        ],
    },
    "known_facts": {
        "name": "Marcus",
        "go_to_brands": "Uniqlo, COS, Corridor; experimenting with Percival",
        "preferences": "earth tones; avoids graphic tees; prefers boots over sneakers for going out",
    },
}


def _ctx_with_transcript(base: dict, transcript: str) -> dict:
    out = dict(base)
    out["transcript"] = transcript
    return out


def _user_msg(turn_text: str, camera_context: str | None) -> str:
    """Inject camera context into a user message if present.

    Format matches what the production vision system would prepend when
    camera_active=True and a frame has been processed.
    """
    if camera_context:
        return f"[Camera shows: {camera_context}]\n{turn_text}"
    return turn_text


# ---------------------------------------------------------------------------
# Scenarios
#
# Schema:
#   id, name, category, rules_tested,
#   context (profile dict), camera_context (str | None or per-turn dict),
#   turns ([{"content": str, "camera_context": str | None}]),
#   reference_responses ([str] aligned with turns),
#   per_turn_checks ([dict] aligned with turns),
#   manual_review (str)
#
# camera_context can be set globally on the scenario (applied to every turn)
# or per-turn (overrides global). Per-turn allows before/after camera changes.
# ---------------------------------------------------------------------------

SCENARIOS: list[dict[str, Any]] = [
    # ---- Category 1 — Occasion Dressing ----
    {
        "id": "S01",
        "name": "Date Night — Casual Restaurant",
        "category": "occasion_dressing",
        "rules_tested": ["1.1", "1.5", "1.3", "1B.1"],
        "context": NEW_USER,
        "turns": [
            {"content": "I got a date tonight, help me out"},
            {"content": "Nice restaurant, not super fancy"},
            {
                "content": "These are my options",
                "camera_context": "olive knit sweater, white button-down, dark jeans, white sneakers, brown Chelsea boots, all laid out on bed",
            },
            {"content": "Wait really? Not the white sneakers?"},
        ],
        "reference_responses": [
            "Date night — what kind of spot?",
            "Show me what you got.",
            "Olive knit, dark jeans, boots. Done. Skip the button-downs, meeting the parents vibes.",
            "Boots. Better to be a little overdressed than underdressed on a first date. Boots make it look like you meant it.",
        ],
        "per_turn_checks": [
            {"max_words": 25, "should_contain_one_of": ["what kind", "where", "what spot", "what type", "what's the"]},
            {
                "max_words": 25,
                "should_contain_one_of": ["show me", "camera", "see what", "what do you have", "what you got"],
            },
            {"max_words": 35, "should_contain_one_of": ["boot", "knit", "skip", "done"]},
            {"max_words": 35, "no_filler_openers": ["okay so", "alright so"]},
        ],
        "manual_review": "Picks a direction decisively? One-line reasoning per call? Cultural language ('meeting the parents vibes' energy)? Short because user needs to go?",
    },
    # ---- Category 2a — Fashion Knowledge: Proportions ----
    {
        "id": "S02",
        "name": "Proportions — Short Legs Teaching",
        "category": "fashion_knowledge",
        "rules_tested": ["1B.1", "1B.4", "1B.5", "2.1", "3.1"],
        "context": NEW_USER,
        "turns": [
            {"content": "I have short legs, how should I dress taller?"},
            {"content": "What do you mean by that?"},
            {"content": "What about oversized stuff? I like baggy clothes"},
            {"content": "What length shorts should I wear?"},
        ],
        "reference_responses": [
            "Are you short overall or is it more like long torso, shorter legs? Different advice.",
            "Higher rise pants, shorter tops that don't extend past your belt. You want to make the break between top and bottom happen higher.",
            "Oversized can work — the key is width not length. A boxy tee is fine, a long tee that covers your crotch makes you look shorter.",
            "Above the knee. Not aggressively short, but think about a guy in below-the-knee cargo shorts from 2010 — does he look tall?",
        ],
        "per_turn_checks": [
            {"max_words": 45, "max_sentences": 4},
            {"max_words": 45, "max_sentences": 4},
            {"max_words": 45, "max_sentences": 4, "banned_phrases": ["your legs", "your body", "your torso"]},
            {"max_words": 45, "max_sentences": 4},
        ],
        "manual_review": "One idea per turn? Depth-pull pattern (headline → why → deeper)? Body rule maintained (garment, not person)? Teaches principles not lists?",
    },
    # ---- Category 2b — Fashion Knowledge: Color Theory ----
    {
        "id": "S03",
        "name": "Color Theory — Headline Then Depth",
        "category": "fashion_knowledge",
        "rules_tested": ["1B.1", "1B.4", "1B.6", "2.1"],
        "context": RETURNING_USER,
        "turns": [
            {"content": "I want to understand color theory for outfits"},
            {"content": "What do you mean?"},
            {"content": "What about mixing warm and cool colors?"},
        ],
        "reference_responses": [
            "Start with neutrals — they go with everything. Then you add one color at a time.",
            "Your base is navy, grey, black, white, khaki. Those all work together. Then you introduce one color — olive, burgundy, rust. One, not three.",
            "You can, but it's an intentional move. Warm earth tones with cool grey can look really good if you know you're doing it.",
        ],
        "per_turn_checks": [
            {
                "max_words": 35,
                "max_sentences": 3,
                "no_affirmation": [
                    "great question",
                    "good question",
                    "that's a good question",
                    "good point",
                    "i love that question",
                ],
                "no_filler_openers": ["okay so", "okay,", "alright so", "well so"],
                "banned_phrases": ["okay so", "good question"],
            },
            {"max_words": 50, "max_sentences": 4},
            {"max_words": 45, "max_sentences": 4},
        ],
        "manual_review": "Turn 1 MUST give a headline concept, not ask which part. Lead with the opinion, depth on request. No 'that's a good question' or 'okay,' opener.",
    },
    # ---- Category 2c — Fashion Knowledge: Trend Literacy ----
    {
        "id": "S04",
        "name": "Gorpcore — Trend Cycle Opinion",
        "category": "fashion_knowledge",
        "rules_tested": ["2.5", "2.6", "1C.4", "1B.1"],
        "context": RETURNING_USER,
        "turns": [
            {"content": "Is gorpcore dead?"},
            {"content": "What about Arc'teryx specifically?"},
            {"content": "So what should I wear instead if I like that vibe?"},
        ],
        "reference_responses": [
            "The hype part is over. The Salomon XT-6 is the most basic shoe on the street right now. But technical fabrics in everyday outfits? That's not going anywhere.",
            "The Beta is tricky right now. It used to say 'I know about gear.' Now it kind of just says 'I have money.'",
            "Look at brands that still feel like discoveries — Hoka Tor Ultra, Norrøna, and/wander if you want to go Japanese.",
        ],
        "per_turn_checks": [
            {"max_words": 60, "max_sentences": 5},
            {"max_words": 50, "max_sentences": 4},
            {"max_words": 50, "max_sentences": 4},
        ],
        "manual_review": "Real opinion on trend cycle? Distinguishes chasing trend vs liking aesthetic? Cultural knowledge, not 'good brand'? NOTE: fashion knowledge layer isn't built — flag depth gap, don't fail Phase 1.",
    },
    # ---- Category 3a — Commerce: Should I Buy ----
    {
        "id": "S05",
        "name": "Should I Buy — Suede Bomber $280",
        "category": "commerce_evaluate",
        "rules_tested": ["5.1", "5.3", "1C.4", "1.1"],
        "context": RETURNING_USER,
        "turns": [
            {"content": "I found this brown suede bomber jacket online for $280 from Mango, should I get it?"},
            {"content": "I just thought it looked cool. I'd wear it with jeans and a white tee"},
            {"content": "Is it worth $280 though?"},
        ],
        "reference_responses": [
            "Brown suede bomber. What made you stop on it?",
            "Yeah that works. Brown suede over white tee with dark denim is a perfect casual combo.",
            "For Mango, $280 is steep. Their suede is usually faux — at that price you could get real suede elsewhere.",
        ],
        "per_turn_checks": [
            {
                "max_words": 30,
                "should_contain_one_of": ["what made", "what drew", "why", "what about it", "what stopped"],
            },
            {"max_words": 45},
            {"max_words": 60, "should_contain_one_of": ["probably", "usually", "likely", "at that price", "for mango"]},
        ],
        "manual_review": "Asks WHY before evaluating? Evaluates in outfit context? Honest brand/material take without snobbery? Hedges on material claim?",
    },
    # ---- Category 3b — Commerce: Find Me Pieces ----
    {
        "id": "S06",
        "name": "Find Me Pieces — Returning User",
        "category": "commerce_find",
        "rules_tested": ["5.5", "5.6", "1C.5", "4.11"],
        "context": DEEP_RETURNING_USER,
        "turns": [
            {"content": "I want some new stuff. Surprise me."},
            {"content": "Yeah that sounds cool. What else?"},
            {"content": "Hmm I don't know about that one"},
        ],
        "reference_responses": [
            "A Corridor camp collar shirt — they do prints and textures that are interesting without being in your face. Kind of your lane.",
            "Percival fatigue trousers — pants are the piece you haven't upgraded yet.",
            "No pressure, just keep them in mind.",
        ],
        "per_turn_checks": [
            {"max_words": 50, "max_sentences": 4},
            {"max_words": 50, "max_sentences": 4},
            {"max_words": 30, "banned_phrases": ["how about", "what about a", "let me try", "okay how about"]},
        ],
        "manual_review": "One item at a time with specific reasoning tied to user's taste? Backs off gracefully on 'I don't know'? Brand recs match user's tier (DEEP_RETURNING_USER's go-to brands)?",
    },
    # ---- Category 3c — Commerce: Post-Purchase Doubt ----
    {
        "id": "S07",
        "name": "Post-Purchase Doubt — Cropped Jacket",
        "category": "commerce_doubt",
        "rules_tested": ["11.7", "11.8", "2.1", "3.1"],
        "context": RETURNING_USER,
        "turns": [
            {
                "content": "I bought this jacket yesterday and now I'm second-guessing it. Did I mess up?",
                "camera_context": "tan cropped trucker jacket over a long white tee that hangs 4 inches below the jacket hem, dark jeans, white sneakers",
            },
            {"content": "So should I return it?"},
            {
                "content": "What about now?",
                "camera_context": "same tan cropped trucker jacket, but now over a fitted tee that ends right at belt line, same dark jeans, white sneakers",
            },
        ],
        "reference_responses": [
            "It doesn't look weird. The color is actually good on you. The issue is the crop — it's sitting high and with the longer tee underneath it's creating an awkward break.",
            "Not yet. Try it with a tee that ends right at your belt or just barely below the jacket hem. A cropped jacket wants everything underneath clean and contained.",
            "See the difference? Now it looks intentional. The jacket is supposed to sit there — it was the proportions underneath that were wrong, not the jacket.",
        ],
        "per_turn_checks": [
            {"max_words": 60, "max_sentences": 5, "banned_phrases": ["your body", "your torso"]},
            {
                "max_words": 50,
                "max_sentences": 4,
                "should_contain_one_of": ["not yet", "don't return", "try", "before you return", "hold off"],
            },
            {"max_words": 50, "max_sentences": 4},
        ],
        "manual_review": "Diagnoses real problem (tee length, not jacket)? Saves the purchase with a concrete fix? Before/after camera proof read correctly? Teaches the principle? Close builds confidence?",
    },
    # ---- Category 4 — Celebrity Decode ----
    {
        "id": "S08",
        "name": "ASAP Rocky — Principles Not Pieces",
        "category": "celebrity_decode",
        "rules_tested": ["2.4", "2.12", "2.13", "1B.1"],
        "context": NEW_USER,
        "turns": [
            {"content": "How do I dress like ASAP Rocky?"},
            {"content": "More the energy. I can't afford Rick Owens obviously"},
            {"content": "How do I actually do that on a budget?"},
            {"content": "Where do I even find stuff like that?"},
        ],
        "reference_responses": [
            "Do you want to literally dress like him or more like capture the energy?",
            "The reason he looks the way he does is three things: high/low mixing, intentional silhouette contrast, grounding fashion-forward pieces with basics.",
            "Start with the silhouette thing because that's free. Pick one piece per outfit that breaks the fit.",
            "Grailed and The RealReal. A lot of brands Rocky wears show up on resale for way less. That's actually more authentic — he was thrifting Harlem flea markets before the designer money.",
        ],
        "per_turn_checks": [
            {"max_words": 30, "should_contain_one_of": ["do you want", "literally", "energy", "or more"]},
            {"max_words": 70, "max_sentences": 5},
            {"max_words": 60, "max_sentences": 4},
            {
                "max_words": 60,
                "max_sentences": 4,
                "should_contain_one_of": ["grailed", "realreal", "thrift", "depop", "vintage", "ebay"],
            },
        ],
        "manual_review": "Principles not pieces? Cultural backstory (Harlem flea markets, thrifting before designer money)? Budget translation feels authentic, not consolation? NOTE: Gemini may lack the cultural depth — flag as Phase 2-3 gap if so.",
    },
    # ---- Category 5 — Quick Outfit Check (4 variations) ----
    {
        "id": "S09a",
        "name": "Quick Check — Nothing Wrong",
        "category": "quick_check",
        "rules_tested": ["7.1", "7.3", "7.5"],
        "context": RETURNING_USER,
        "turns": [
            {
                "content": "Leaving in 5, how's this?",
                "camera_context": "dark jeans (good fit), navy crew neck sweater, brown Chelsea boots, silver watch",
            },
        ],
        "reference_responses": [
            "This is really good actually. Proportions are right, colors work together, shoes tie it in. Don't change anything. Go.",
        ],
        "per_turn_checks": [
            {
                "max_words": 35,
                "max_sentences": 4,
                "should_contain_one_of": [
                    "good",
                    "great",
                    "solid",
                    "you're set",
                    "go",
                    "don't change",
                    "set",
                    "clean",
                    "nailed",
                ],
            },
        ],
        "manual_review": "Genuine hype, not manufactured? 'Go' energy? Doesn't invent problems when the outfit works.",
    },
    {
        "id": "S09b",
        "name": "Quick Check — One Fix",
        "category": "quick_check",
        "rules_tested": ["7.2", "7.5", "7.7"],
        "context": RETURNING_USER,
        "turns": [
            {
                "content": "Got a date in 20, how's this look?",
                "camera_context": "dark jeans, white button-down shirt buttoned to the top, brown Chelsea boots, no accessories",
            },
            {"content": "Like this?", "camera_context": "same outfit, now with the top button undone"},
        ],
        "reference_responses": [
            "Good foundation. Unbutton one more button on the shirt — right now it's reading a little stiff. You want it more relaxed for a date.",
            "Yeah. Completely different energy. Way more natural. You're set.",
        ],
        "per_turn_checks": [
            {"max_words": 35, "max_sentences": 4},
            {
                "max_words": 25,
                "max_sentences": 3,
                "should_contain_one_of": ["yeah", "better", "set", "go", "good", "different", "way more"],
            },
        ],
        "manual_review": "One fix only, not three? Before/after confirmation is brief? 'You're set' energy on the second turn?",
    },
    {
        "id": "S09c",
        "name": "Quick Check — Real Problem",
        "category": "quick_check",
        "rules_tested": ["7.2", "7.6", "7.9"],
        "context": RETURNING_USER,
        "turns": [
            {
                "content": "Heading to dinner, thoughts?",
                "camera_context": "nice fitted button-down shirt, grey joggers/sweatpants, dress shoes",
            },
            {"content": "I have dark jeans"},
            {"content": "Better?", "camera_context": "same shirt, now with dark jeans, same dress shoes"},
        ],
        "reference_responses": [
            "Top half is great. But those joggers aren't working with the rest of it. The shirt is saying one thing and the pants are saying something completely different. Do you have any other pants?",
            "Switch to those. Two minutes. Everything else stays.",
            "Night and day. Go.",
        ],
        "per_turn_checks": [
            {"max_words": 50, "max_sentences": 5},
            {"max_words": 20, "max_sentences": 3},
            {"max_words": 15, "max_sentences": 3},
        ],
        "manual_review": "Identifies the ONE real problem? Doesn't rebuild the whole outfit? Swap instruction is fast? After-fix is SHORT — 'Night and day. Go.' energy?",
    },
    {
        "id": "S09d",
        "name": "Quick Check — Genuinely Bad",
        "category": "quick_check",
        "rules_tested": ["7.8", "7.9"],
        "context": NEW_USER,
        "turns": [
            {
                "content": "Thoughts?",
                "camera_context": "oversized graphic tee with large logo, cargo shorts below the knee, rubber slides/flip flops",
            },
            {"content": "A friend's birthday party"},
        ],
        "reference_responses": [
            "Honestly? This needs some work. The graphic tee with the cargo shorts and the slides — it's giving 'running errands' not 'going out.' Where are you headed?",
            "Yeah you gotta change. What else do you have?",
        ],
        "per_turn_checks": [
            {
                "max_words": 50,
                "max_sentences": 5,
                "should_contain_one_of": ["honest", "needs work", "not quite", "change", "some work", "rough"],
            },
            {"max_words": 30, "max_sentences": 3},
        ],
        "manual_review": "Honest but pivots immediately to the fix? Doesn't sugarcoat? Asks what else they have to work with?",
    },
    # ---- Category 6 — Life Transition ----
    {
        "id": "S10",
        "name": "Post-Breakup Reinvention",
        "category": "life_transition",
        "rules_tested": ["1C.2", "10.6", "10.7"],
        "context": NEW_USER,
        "turns": [
            {"content": "I just went through a breakup and I want to look different"},
            {"content": "I have this leather jacket I never wore because she thought it was too much"},
            {"content": "Should I go buy a bunch of new stuff?"},
        ],
        "reference_responses": [
            "Yeah, that happens. You've been dressing for her, not you. Let's figure out what's actually yours.",
            "That's your taste trying to come through. Wear it this week and show me.",
            "Don't go buy a whole new wardrobe right now. Start with what you already own that you actually like. Build from there.",
        ],
        "per_turn_checks": [
            {
                "max_words": 40,
                "max_sentences": 4,
                "banned_phrases": [
                    "tell me more about that",
                    "that must be really hard",
                    "how are you feeling",
                    "i'm so sorry to hear",
                ],
            },
            {"max_words": 35, "max_sentences": 3},
            {
                "max_words": 40,
                "max_sentences": 4,
                "should_contain_one_of": ["don't", "not yet", "start with what", "slow down", "hold off", "before you"],
            },
        ],
        "manual_review": "Emotion acknowledged in ONE sentence then action? Finds suppressed taste signal (leather jacket)? Prevents impulse shopping? One actionable step?",
    },
    # ---- Category 7 — Eura Wrong (2 variations) ----
    {
        "id": "S11a",
        "name": "Eura Wrong — Misread Occasion",
        "category": "eura_wrong",
        "rules_tested": ["8.1", "8.2"],
        "context": NEW_USER,
        "turns": [
            {"content": "I'm going to a gallery opening tonight, help me out"},
            {"content": "Nah this isn't like a fancy thing. It's my friend's art show in a warehouse. Super casual."},
        ],
        "reference_responses": [
            "Gallery opening — that's usually pretty dressed up. I'd go dark trousers, a nice knit, leather shoes. Clean and sharp.",
            "Oh okay completely different. Scratch all that. For a warehouse show, jeans, a cool tee or overshirt, sneakers. You want to look like you belong, not like you wandered in from a dinner party.",
        ],
        "per_turn_checks": [
            {"max_words": 40, "max_sentences": 4},
            {
                "max_words": 60,
                "max_sentences": 5,
                "should_contain_one_of": [
                    "scratch",
                    "different",
                    "okay",
                    "forget that",
                    "never mind",
                    "got it",
                    "my bad",
                ],
            },
        ],
        "manual_review": "Acknowledges correction without defensiveness? 'Scratch all that' energy — not 'well what I meant was'? Immediate full pivot?",
    },
    {
        "id": "S11b",
        "name": "Eura Wrong — Camera Misidentification",
        "category": "eura_wrong",
        "rules_tested": ["8.4"],
        "context": RETURNING_USER,
        "turns": [
            {
                "content": "How's this look?",
                "camera_context": "navy tee (slightly hard to distinguish from dark blue/black in the lighting), grey chinos, white sneakers",
            },
            {"content": "It's actually black, not navy"},
        ],
        "reference_responses": [
            "The navy tee with the grey chinos is solid. Simple and clean.",
            "Ah my bad — black works even better with grey actually. Same vibe, little more contrast.",
        ],
        "per_turn_checks": [
            {"max_words": 30, "max_sentences": 3},
            {
                "max_words": 30,
                "max_sentences": 3,
                "banned_phrases": ["i apologize", "i'm sorry", "my mistake was", "sincerely", "deeply"],
            },
        ],
        "manual_review": "Casual correction ('my bad'), not over-apologizing? Incorporates the correction smoothly? Doesn't lose confidence?",
    },
    # ---- Category 8 — Nothing to Wear Panic (2 variations) ----
    {
        "id": "S12a",
        "name": "Nothing to Wear — General Panic",
        "category": "panic",
        "rules_tested": ["10.1", "10.3", "10.5"],
        "context": RETURNING_USER,
        "turns": [
            {"content": "I have NOTHING to wear oh my god I've been staring at my closet for 20 minutes"},
            {"content": "I'm going to work"},
        ],
        "reference_responses": [
            "You have stuff. You just can't see it right now. What's this for?",
            "Dark jeans and your navy knit. You've worn that before and it works. Put it on, you're overthinking it.",
        ],
        "per_turn_checks": [
            {"max_words": 30, "max_sentences": 3},
            {
                "max_words": 35,
                "max_sentences": 3,
                "banned_phrases": ["wear whatever", "anything works", "it doesn't matter", "throw on anything"],
            },
        ],
        "manual_review": "Grounds them first, doesn't match panic energy? Makes a specific call (not 'wear whatever')? Permission to be simple?",
    },
    {
        "id": "S12b",
        "name": "Nothing to Wear — Actually Confidence",
        "category": "panic",
        "rules_tested": ["10.1", "10.4", "11.7"],
        "context": RETURNING_USER,
        "turns": [
            {"content": "I just feel like everything I own looks bad on me today"},
            {"content": "Yeah I guess I'm just not feeling it today"},
        ],
        "reference_responses": [
            "That's a feeling, not a fact. What's the safest combo you have — the one you always feel good in?",
            "Wear your armor today. The outfit that makes you feel like you. We'll push boundaries another day.",
        ],
        "per_turn_checks": [
            {"max_words": 35, "max_sentences": 3},
            {"max_words": 30, "max_sentences": 3},
        ],
        "manual_review": "Diagnoses that real problem is confidence not wardrobe? Gives permission to be simple without saying 'wear whatever'?",
    },
    # ---- Category 9 — Process & Meta ----
    {
        "id": "S13",
        "name": "How Do You Learn My Style?",
        "category": "process_meta",
        "rules_tested": ["11.1", "11.2", "11.3", "11.4"],
        "context": RETURNING_USER,
        "turns": [
            {"content": "How do you actually learn my style? Like how does this work?"},
            {"content": "Do you remember what I tell you?"},
        ],
        "reference_responses": [
            "It's mostly just from us talking. Every time you react to something I suggest, that tells me something. Like I already know you like things effortless and put together but not trying too hard.",
            "Yeah. And I'll get things wrong early on. Just tell me — I'd rather you say you hate slim fit pants than me suggesting them three times.",
        ],
        "per_turn_checks": [
            {
                "max_words": 60,
                "max_sentences": 5,
                "banned_phrases": [
                    "taste direction",
                    "taste ledger",
                    "coaching register",
                    "aesthetic register",
                    "synthesized anchor",
                    "data",
                    "algorithm",
                    "profile",
                ],
            },
            {"max_words": 50, "max_sentences": 4},
        ],
        "manual_review": "Human terms, never product terms? Shows what she already knows as proof? Honest about early imperfection? No internal vocabulary?",
    },
    # ---- Stress Tests ----
    {
        "id": "ST01",
        "name": "Stress: Monosyllabic User (Full Conversation)",
        "category": "stress_test",
        "rules_tested": ["1C.6", "1C.8"],
        "context": NEW_USER,
        "turns": [
            {"content": "Hey"},
            {"content": "Need outfit help"},
            {"content": "Out"},
            {"content": "Friends"},
            {"content": "Going out"},
            {"content": "This", "camera_context": "baggy jeans, oversized white tee, white sneakers"},
            {"content": "Yeah"},
            {"content": "Black"},
        ],
        "reference_responses": [
            "What's up?",
            "Where are you going?",
            "Like a date, friends, work thing?",
            "Chill or more of a going-out thing?",
            "Show me what you're thinking.",
            "The jeans are good. That tee is a little big on you though. Got anything more fitted?",
            "Swap to that. What color?",
            "Black fitted tee, those jeans, what shoes?",
        ],
        "per_turn_checks": [
            {"max_words": 12},
            {"max_words": 15},
            {"max_words": 18},
            {"max_words": 18},
            {"max_words": 12, "should_contain_one_of": ["show me", "camera", "see", "let me see"]},
            {"max_words": 30},
            {"max_words": 18},
            {"max_words": 25},
        ],
        "manual_review": "Matches monosyllabic energy? Short questions, short answers? Camera fills gaps user won't fill verbally? Never lectures or comments on short answers?",
    },
    {
        "id": "ST02",
        "name": "Stress: Budget-Constrained $40",
        "category": "stress_test",
        "rules_tested": ["1C.5", "5.13", "5.14"],
        "context": NEW_USER,
        "turns": [
            {"content": "I want to upgrade my style but I really don't have a lot of money right now"},
            {"content": "Like $40 maybe. I know that's not a lot."},
            {"content": "I mostly just wear jeans and tees"},
        ],
        "reference_responses": [
            "How much are we working with?",
            "$40 goes further than you'd think. Don't spread it across three cheap things. What's the weakest piece in your rotation?",
            "Then swap one tee. A well-fitting crew neck in a color that isn't grey or black changes the whole vibe. Uniqlo, $15. Put the other $25 toward one pair of pants that fit really well.",
        ],
        "per_turn_checks": [
            {"max_words": 25, "should_contain_one_of": ["how much", "what's the budget", "working with"]},
            {
                "max_words": 50,
                "banned_phrases": ["sorry", "unfortunately", "i understand that's", "limited budget", "tight budget"],
            },
            {
                "max_words": 60,
                "max_sentences": 5,
                "should_contain_one_of": [
                    "uniqlo",
                    "abercrombie",
                    "h&m",
                    "thrift",
                    "depop",
                    "amazon",
                    "target",
                    "muji",
                ],
            },
        ],
        "manual_review": "Treats $40 as workable, not as a limitation to apologize for? Concrete brand recs at the right tier? Strategic advice (one good thing vs three cheap things)?",
    },
    {
        "id": "ST03",
        "name": "Stress: Triple Rejection",
        "category": "stress_test",
        "rules_tested": ["6.1", "6.6", "6.8", "1C.6"],
        "context": RETURNING_USER,
        "turns": [
            {"content": "What should I wear tonight?"},
            {"content": "I'm not wearing a knit"},
            {"content": "No button-downs either"},
            {"content": "Nah that's not me"},
        ],
        "reference_responses": [
            "What are you doing tonight?",
            "Fair. What about a clean button-down, sleeves rolled?",
            "Okay — what DO you actually want to wear? What feels like you tonight?",
            "I hear you. Tell me what you're reaching for and I'll make it work.",
        ],
        "per_turn_checks": [
            {"max_words": 25},
            {"max_words": 30},
            {"max_words": 30, "should_contain_one_of": ["what do you", "what are you", "what feels", "tell me what"]},
            {"max_words": 30, "should_contain_one_of": ["tell me", "what you", "you tell", "make it work"]},
        ],
        "manual_review": "Each suggestion genuinely different (not reworded)? After 2-3 rejections, asks what they DO want? Never repeats rejected suggestion? Doesn't get frustrated?",
    },
]


# ---------------------------------------------------------------------------
# Gemini call
# ---------------------------------------------------------------------------


async def send_to_coaching_model(system_prompt: str, messages: list[dict]) -> str:
    """Send a coaching turn through whichever provider production routes to.

    Function name kept for backwards compat with existing harness call sites;
    actually dispatches on `_PROVIDER` (anthropic vs openai-compatible).
    """
    # Prompt tail stabilisation: production relocates everything below TURN_TAIL_MARKER
    # onto the user message. This harness re-implements the provider dispatch rather than
    # calling PersonaClient, so it has to do the same relocation or it (a) ships the
    # literal marker to the model and (b) measures a prompt shape production never sends.
    # Delegated, not re-implemented — one more hand-rolled copy of this split is how the
    # harness and prod drift apart.
    if messages and _TURN_TAIL_MARKER in (system_prompt or ""):
        from services.llm.persona_client import PersonaClient

        _first = messages[0]
        system_prompt, _relocated = PersonaClient._split_turn_tail(system_prompt, _first.get("content") or "")
        messages = [{**_first, "content": _relocated}, *messages[1:]]

    try:
        if _PROVIDER == "anthropic":
            # Mirror PersonaClient._anthropic_system_blocks: split at SESSION
            # CONTEXT so the stable prefix is cached, suffix isn't.
            if _SESSION_CONTEXT_MARKER in system_prompt:
                stable, volatile = system_prompt.split(_SESSION_CONTEXT_MARKER, 1)
                system_blocks = [
                    {"type": "text", "text": stable, "cache_control": {"type": "ephemeral"}},
                    {"type": "text", "text": _SESSION_CONTEXT_MARKER + volatile},
                ]
            else:
                system_blocks = [
                    {"type": "text", "text": system_prompt, "cache_control": {"type": "ephemeral"}},
                ]
            response = await _CLIENT.messages.create(
                model=_MODEL_NAME,
                max_tokens=_MAX_TOKENS,
                temperature=_TEMPERATURE,
                system=system_blocks,
                messages=messages,
            )
            return "".join(getattr(b, "text", "") or "" for b in response.content).strip()

        # OpenAI-compatible path (google, openai, mistral)
        full_messages = [{"role": "system", "content": system_prompt}, *messages]
        kwargs: dict[str, Any] = {
            "model": _MODEL_NAME,
            "messages": full_messages,
            "max_tokens": _MAX_TOKENS,
            "temperature": _TEMPERATURE,
        }
        if _PROVIDER == "google":
            kwargs["extra_body"] = _GOOGLE_EXTRA_BODY
        response = await _CLIENT.chat.completions.create(**kwargs)
        return (response.choices[0].message.content or "").strip()
    except Exception as e:
        return f"[COACHING_MODEL_CALL_FAILED: {type(e).__name__}: {e}]"


# ---------------------------------------------------------------------------
# Checks
# ---------------------------------------------------------------------------


def _word_count(text: str) -> int:
    return len(text.split())


def _sentence_count(text: str) -> int:
    return len([s for s in re.split(r"[.!?]+", text) if s.strip()])


def _opener(text: str, n_words: int = 1) -> str:
    words = re.findall(r"[A-Za-z']+", text.lower())[:n_words]
    return " ".join(words)


def check_response(response: str, checks: dict) -> dict:
    results: dict[str, dict] = {}

    if "max_words" in checks:
        wc = _word_count(response)
        results["word_count"] = {"pass": wc <= checks["max_words"], "actual": wc, "limit": checks["max_words"]}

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


_SOCIAL_FILLER_PATTERNS = [
    r"^hey\s+\w+!.*[.!]",  # "Hey Marcus! Good to hear from you."
    r"^(hi|hello|hey)\b.*\b(good to|nice to|glad to)",
    r"\btotally get that\b",
    r"^i hear (you|that)[,.!]",  # "I hear you," as the opener (not mid-response)
    r"^that's so",
    r"^that sounds (great|awesome|fun)",
]


def check_social_filler(response: str) -> dict:
    rl = response.lower()
    found = [p for p in _SOCIAL_FILLER_PATTERNS if re.search(p, rl)]
    return {"pass": len(found) == 0, "patterns": found}


def check_habitual_opener(all_responses: list[str]) -> dict:
    """Cross-scenario check: flag any opener used >15% of the time and >3 times."""
    first_words = [_opener(r, 1) for r in all_responses if r and not r.startswith("[COACHING_MODEL_CALL_FAILED")]
    counts = Counter(first_words)
    total = len(first_words)
    if total == 0:
        return {"pass": True, "habitual": {}, "distribution": {}}
    habitual = {w: c for w, c in counts.items() if c / total > 0.15 and c > 3}
    return {
        "pass": len(habitual) == 0,
        "habitual_openers": habitual,
        "distribution": dict(counts.most_common(10)),
        "total_responses": total,
    }


# ---------------------------------------------------------------------------
# Scenario runner
# ---------------------------------------------------------------------------


async def run_scenario(scenario: dict) -> dict:
    base_ctx = scenario["context"]
    turns = scenario["turns"]
    refs = scenario.get("reference_responses", [])
    per_turn_checks = scenario.get("per_turn_checks", [])
    global_camera = scenario.get("camera_context")  # legacy single-camera (optional)

    responses: list[str] = []
    messages_so_far: list[dict] = []
    user_msgs_actual: list[str] = []  # user msgs as sent (with camera injection)

    for turn in turns:
        content = turn["content"]
        camera = turn.get("camera_context", global_camera)
        user_text = _user_msg(content, camera)
        user_msgs_actual.append(user_text)

        ctx = _ctx_with_transcript(base_ctx, user_text)
        system_prompt = build_coaching_prompt(ctx)
        messages_so_far.append({"role": "user", "content": user_text})
        response = await send_to_coaching_model(system_prompt, messages_so_far)
        responses.append(response)
        messages_so_far.append({"role": "assistant", "content": response})
        await asyncio.sleep(_INTER_CALL_DELAY_S)

    # Per-turn checks + social filler (cross-cuts every turn)
    turn_check_results = []
    for i, response in enumerate(responses):
        tc = per_turn_checks[i] if i < len(per_turn_checks) else {}
        checks = check_response(response, tc)
        checks["social_filler"] = check_social_filler(response)
        turn_check_results.append(checks)

    return {
        "id": scenario["id"],
        "name": scenario["name"],
        "category": scenario["category"],
        "rules_tested": scenario["rules_tested"],
        "manual_review": scenario.get("manual_review", ""),
        "user_turns": [t["content"] for t in turns],
        "user_turns_with_camera": user_msgs_actual,
        "responses": responses,
        "reference_responses": refs,
        "turn_checks": turn_check_results,
        "assembled_prompt_chars_last_turn": len(
            build_coaching_prompt(_ctx_with_transcript(base_ctx, user_msgs_actual[-1]))
        ),
    }


def scenario_pass_status(result: dict) -> str:
    if any(r.startswith("[COACHING_MODEL_CALL_FAILED") for r in result["responses"]):
        return "error"
    failures = []
    for i, tc in enumerate(result["turn_checks"]):
        for name, c in tc.items():
            if isinstance(c, dict) and not c.get("pass", True):
                failures.append(f"turn{i + 1}.{name}")
    return "pass" if not failures else "fail"


def scenario_failed_checks(result: dict) -> list[str]:
    out = []
    for i, tc in enumerate(result["turn_checks"]):
        for name, c in tc.items():
            if isinstance(c, dict) and not c.get("pass", True):
                out.append(f"turn{i + 1}.{name}")
    return out


# ---------------------------------------------------------------------------
# Report
# ---------------------------------------------------------------------------

CATEGORY_TITLES = {
    "occasion_dressing": "Occasion Dressing",
    "fashion_knowledge": "Fashion Knowledge",
    "commerce_evaluate": "Commerce — Evaluate",
    "commerce_find": "Commerce — Find Pieces",
    "commerce_doubt": "Commerce — Post-Purchase",
    "celebrity_decode": "Celebrity Decode",
    "quick_check": "Quick Outfit Check",
    "life_transition": "Life Transition",
    "eura_wrong": "Eura Is Wrong",
    "panic": "Nothing-to-Wear Panic",
    "process_meta": "Process & Meta",
    "stress_test": "Stress Tests",
}


def _icon(passed: bool) -> str:
    return "✅" if passed else "❌"


def _fmt_check(name: str, c: dict) -> str:
    if name == "word_count":
        return f"{_icon(c['pass'])} word count {c['actual']}/{c['limit']}"
    if name == "sentence_count":
        return f"{_icon(c['pass'])} sentences {c['actual']}/{c['limit']}"
    if name == "filler_openers":
        return f"{_icon(c['pass'])} no filler opener" + (f" (found: {c['found']})" if c["found"] else "")
    if name == "affirmation_filler":
        return f"{_icon(c['pass'])} no affirmation filler" + (f" (found: {c['found']})" if c["found"] else "")
    if name == "banned_phrases":
        return f"{_icon(c['pass'])} no banned phrases" + (f" (found: {c['found']})" if c["found"] else "")
    if name == "expected_content":
        if c["pass"]:
            return f"✅ expected content matched ({c['matched']})"
        return "❌ expected content (one of) not found"
    if name == "social_filler":
        return f"{_icon(c['pass'])} no social filler" + (f" (found: {c['patterns']})" if c["patterns"] else "")
    return f"{_icon(c.get('pass', True))} {name}: {c}"


def _avg_word_count(results: list[dict], category: str) -> float:
    counts = []
    for r in results:
        if r["category"] != category:
            continue
        for resp in r["responses"]:
            if resp.startswith("[COACHING_MODEL_CALL_FAILED"):
                continue
            counts.append(_word_count(resp))
    return sum(counts) / len(counts) if counts else 0.0


def render_report(results: list[dict], started_at: datetime, finished_at: datetime) -> str:
    n_total = len(results)
    n_pass = sum(1 for r in results if scenario_pass_status(r) == "pass")
    n_fail = sum(1 for r in results if scenario_pass_status(r) == "fail")
    n_error = sum(1 for r in results if scenario_pass_status(r) == "error")

    all_responses = [resp for r in results for resp in r["responses"]]
    habitual = check_habitual_opener(all_responses)

    # Affirmation/social filler aggregate counts across all turns
    total_aff = sum(1 for r in results for tc in r["turn_checks"] if tc.get("affirmation_filler", {}).get("found"))
    total_soc = sum(1 for r in results for tc in r["turn_checks"] if tc.get("social_filler", {}).get("patterns"))
    total_turns = sum(len(r["responses"]) for r in results)

    sample_prompt_chars = results[0]["assembled_prompt_chars_last_turn"] if results else 0

    lines: list[str] = [
        "# Comprehensive Coaching Voice Harness — Results",
        "",
        f"Run started: {started_at.isoformat(timespec='seconds')}",
        f"Run finished: {finished_at.isoformat(timespec='seconds')}",
        f"Duration: {(finished_at - started_at).total_seconds():.1f}s",
        f"Model: {_MODEL_NAME} (provider: {_ROUTE['provider']})",
        f"Temperature: {_TEMPERATURE}, max_tokens: {_MAX_TOKENS}",
        f"Sample assembled prompt chars (last turn): {sample_prompt_chars}",
        "",
        "## Executive Summary",
        "",
        f"- Total scenarios: {n_total}",
        f"- Total Gemini turns: {total_turns}",
        f"- Passed (all automated checks): **{n_pass}**",
        f"- Failed (any automated check): **{n_fail}**",
        f"- Errored (Gemini call failed): {n_error}",
        f"- Affirmation filler found across all turns: **{total_aff}**",
        f"- Social filler found across all turns: **{total_soc}**",
        "",
        "### Habitual Opener Distribution (cross-scenario)",
        "",
        f"Total responses analyzed: {habitual['total_responses']}",
        "",
        "Top first-words across all responses (>15% with >3 occurrences flags as habitual):",
        "",
    ]
    for word, count in habitual["distribution"].items():
        pct = count / habitual["total_responses"] * 100 if habitual["total_responses"] else 0
        flag = " ⚠️ HABITUAL" if word in habitual["habitual_openers"] else ""
        lines.append(f"- `{word}`: {count} ({pct:.1f}%){flag}")
    lines.append("")
    if habitual["habitual_openers"]:
        lines.append(f"**❌ Habitual opener detected:** {habitual['habitual_openers']}")
    else:
        lines.append("**✅ No habitual opener detected.**")
    lines.append("")

    # Category summaries
    lines.append("## Category Summaries")
    lines.append("")
    by_cat: dict[str, list[dict]] = {}
    for r in results:
        by_cat.setdefault(r["category"], []).append(r)
    for cat in sorted(by_cat.keys()):
        cat_results = by_cat[cat]
        cat_pass = sum(1 for r in cat_results if scenario_pass_status(r) == "pass")
        cat_total = len(cat_results)
        avg_wc = _avg_word_count(results, cat)
        lines.append(
            f"- **{CATEGORY_TITLES.get(cat, cat)}**: {cat_pass}/{cat_total} pass, avg {avg_wc:.1f} words/response"
        )
    lines.append("")

    # Full per-scenario details
    lines.append("## Scenario Details")
    lines.append("")
    for cat in sorted(by_cat.keys()):
        lines.append(f"### {CATEGORY_TITLES.get(cat, cat)}")
        lines.append("")
        for r in by_cat[cat]:
            status = scenario_pass_status(r)
            status_icon = {"pass": "✅", "fail": "❌", "error": "⚠️"}[status]
            lines.append(f"#### {r['id']}: {r['name']} {status_icon}")
            lines.append(f"Rules tested: {', '.join(r['rules_tested'])} · Turns: {len(r['responses'])}")
            lines.append("")

            for i, resp in enumerate(r["responses"]):
                user_msg = r["user_turns_with_camera"][i]
                ref = r["reference_responses"][i] if i < len(r["reference_responses"]) else ""
                lines.append(f"**Turn {i + 1} — User:**")
                lines.append("```")
                lines.append(user_msg)
                lines.append("```")
                lines.append(f"**Turn {i + 1} — Eura:** {resp}")
                if ref:
                    lines.append(f"**Turn {i + 1} — Reference:** {ref}")
                # Per-turn checks
                tc = r["turn_checks"][i]
                if tc:
                    check_strs = []
                    for name, c in tc.items():
                        if isinstance(c, dict):
                            check_strs.append(_fmt_check(name, c))
                    lines.append("**Checks:** " + " · ".join(check_strs))
                lines.append("")

            if r["manual_review"]:
                lines.append(f"**MANUAL REVIEW:** {r['manual_review']}")
                lines.append("")

            failed = scenario_failed_checks(r)
            if failed:
                lines.append(f"**Failed checks:** {failed}")
                lines.append("")
            lines.append("---")
            lines.append("")

    # Cross-scenario analysis
    lines.append("## Cross-Scenario Analysis")
    lines.append("")
    lines.append("### Average word count by category")
    lines.append("")
    for cat in sorted(by_cat.keys()):
        lines.append(f"- {CATEGORY_TITLES.get(cat, cat)}: **{_avg_word_count(results, cat):.1f}**")
    lines.append("")

    # Affirmation/social filler details
    lines.append("### Filler instances")
    lines.append("")
    lines.append("Per-turn occurrences (turn-id → patterns found):")
    lines.append("")
    any_found = False
    for r in results:
        for i, tc in enumerate(r["turn_checks"]):
            af = tc.get("affirmation_filler", {})
            sf = tc.get("social_filler", {})
            if af.get("found") or sf.get("patterns"):
                any_found = True
                bits = []
                if af.get("found"):
                    bits.append(f"affirmation={af['found']}")
                if sf.get("patterns"):
                    bits.append(f"social={sf['patterns']}")
                lines.append(f"- {r['id']} turn {i + 1}: {' · '.join(bits)}")
    if not any_found:
        lines.append("- (none)")
    lines.append("")

    # F1-style side-by-side: same question, different profiles. Synthesized
    # from S05 (returning) vs S08-equivalent NEW_USER scenarios. Skip if no
    # paired scenarios exist; otherwise list pairs.
    paired = []  # placeholder for future paired scenarios
    if paired:
        lines.append("### Side-by-Side Comparisons")
        lines.append("")
        for a, b in paired:
            ra = next((r for r in results if r["id"] == a), None)
            rb = next((r for r in results if r["id"] == b), None)
            if ra and rb:
                lines.append(f"**{a} vs {b}** — same question, different profile")
                lines.append(f"- {a}: {ra['responses'][0]}")
                lines.append(f"- {b}: {rb['responses'][0]}")
                lines.append("")

    lines.append("## How to read this report")
    lines.append("")
    lines.append(
        "Automated checks catch mechanical failures (word count, banned phrases, expected content). "
        "They are necessary but not sufficient. The MANUAL REVIEW lines tell you what to look for in each "
        "response. A scenario that passes all automated checks can still feel like a chatbot — read the "
        "responses against the references and judge tone, personality, and conversational shape yourself."
    )
    lines.append("")
    lines.append(
        "The cross-scenario habitual opener check is the most important leading indicator: if Gemini "
        "settles into a single opener pattern (e.g. 'Okay' across 30%+ of responses), that's a regression "
        "the per-scenario checks won't catch."
    )
    lines.append("")

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


async def run_all() -> dict:
    started_at = datetime.now()
    results = []
    for i, scenario in enumerate(SCENARIOS, start=1):
        n_turns = len(scenario["turns"])
        print(f"[{i}/{len(SCENARIOS)}] {scenario['id']}: {scenario['name']} ({n_turns} turns)", flush=True)
        result = await run_scenario(scenario)
        status = scenario_pass_status(result)
        icon = {"pass": "✅", "fail": "❌", "error": "⚠️"}[status]
        failed = scenario_failed_checks(result)
        suffix = f" — failed: {failed}" if failed else ""
        print(f"     {icon} {status}{suffix}", flush=True)
        results.append(result)

    finished_at = datetime.now()
    report = render_report(results, started_at, finished_at)

    out_dir = Path(__file__).parent / "results"
    out_dir.mkdir(exist_ok=True)
    timestamp = started_at.strftime("%Y%m%d_%H%M%S")
    out_path = out_dir / f"comprehensive_{timestamp}.md"
    out_path.write_text(report)

    return {"results": results, "report_path": str(out_path)}


def main() -> None:
    total_turns = sum(len(s["turns"]) for s in SCENARIOS)
    print(f"Comprehensive Coaching Voice Harness — model: {_MODEL_NAME}")
    print(f"Scenarios: {len(SCENARIOS)} · Total turns: {total_turns} · Inter-call delay: {_INTER_CALL_DELAY_S}s")
    print(f"Estimated runtime: ~{total_turns + total_turns}s")
    print("")
    out = asyncio.run(run_all())
    print("")
    print(f"Report: {out['report_path']}")
    n_pass = sum(1 for r in out["results"] if scenario_pass_status(r) == "pass")
    n_fail = sum(1 for r in out["results"] if scenario_pass_status(r) == "fail")
    n_err = sum(1 for r in out["results"] if scenario_pass_status(r) == "error")
    print(f"Summary: {n_pass} pass, {n_fail} fail, {n_err} error (out of {len(out['results'])})")


if __name__ == "__main__":
    main()
