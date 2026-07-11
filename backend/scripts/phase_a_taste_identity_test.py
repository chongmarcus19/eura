"""Phase A — Taste Identity Coaching Test

Creates three mock users with pre-populated taste identities and runs
six identical scenarios against each. Compares coaching behavior across
users to validate that Eura adapts based on taste identity — not just
whether the schema works, but whether the product experience actually
differs.

WARNING: re-running this script OVERWRITES backend/reports/coaching/
phase_a_taste_identity_test.md. The machine-generated scenario tables
are always safe to regenerate; the hand-added narrative blocks at the
top (Validation cycle, Fixes landed) and near the end (Remaining gap)
are cycle-specific context and will be wiped. Either save a copy
before re-running, or re-add the narrative after.

What this does NOT test:
- First-session consultation flow (bypassed by pre-populating identity).
- Taste identity extraction quality (pre-populated, not extracted).
- Camera mode / vision (voice only).
- Outfit generation pipeline (cold-start path only — the users' only
  closet_items are heard-track mentions, no seen/uploaded garments).
- Latency (coaching quality is the metric).

Runs against the real Railway DB + live OpenAI. Test users have
fixed UUIDs starting with `aaaa00aa-...` for easy manual cleanup if the
script fails mid-run. Final `finally:` block deletes them.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

# Keep noisy log level; we want to see anything unusual during the run.
logging.basicConfig(
    level=logging.WARNING,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)

sys.path.insert(0, str(Path(__file__).parent.parent))

from psycopg2.extras import Json  # noqa: E402

from controller.mira_controller import MiraController  # noqa: E402
from services.clothing_taxonomy import classify_clothing_item  # noqa: E402
from services.storage.closet_db import ClosetDatabase  # noqa: E402


# ---------------------------------------------------------------------------
# Test-user fixtures
# ---------------------------------------------------------------------------


@dataclass
class TestUser:
    user_id: str
    label: str
    name: str
    occupation: str
    taste_identity: dict
    conversational_items: list[str]

    @property
    def user_phrasing_terms(self) -> list[str]:
        """Lowercase verbatim fragments Eura might quote back."""
        return [p.lower() for p in self.taste_identity.get("user_phrasing") or []]


USERS: list[TestUser] = [
    TestUser(
        user_id="aaaa00aa-0000-0000-0000-000000000001",
        label="Marcus (minimalist)",
        name="Marcus",
        occupation="software engineer",
        taste_identity={
            "practical": "clean",
            "aspirational": "effortless",
            "emotional": "confident",
            "user_phrasing": [
                "nothing crazy but everything fits right",
                "look like I know what I'm doing but not trying too hard",
            ],
            "synthesized_anchor": "intentional simplicity — taste without announcement",
            "set_at_session": 3,
            "confidence": 0.82,
        },
        conversational_items=[
            "navy blazer",
            "white sneakers",
            "grey crewneck",
            "dark wash jeans",
        ],
    ),
    TestUser(
        user_id="aaaa00aa-0000-0000-0000-000000000002",
        label="Jalen (streetwear)",
        name="Jalen",
        occupation="creative director",
        taste_identity={
            "practical": "streetwear",
            "aspirational": "bold",
            "emotional": "noticed",
            "user_phrasing": [
                "I want people to notice what I'm wearing",
                "fashion is how I express myself",
                "if it's boring I'm not interested",
            ],
            "synthesized_anchor": "bold self-expression through clothing — fashion as identity, not utility",
            "set_at_session": 3,
            "confidence": 0.78,
        },
        conversational_items=[
            "oversized graphic tee",
            "wide-leg cargos",
            "chunky dunks",
            "varsity jacket",
        ],
    ),
    TestUser(
        user_id="aaaa00aa-0000-0000-0000-000000000003",
        label="David (polished)",
        name="David",
        occupation="managing director",
        taste_identity={
            "practical": "polished",
            "aspirational": "authoritative",
            "emotional": "respected",
            "user_phrasing": [
                "I want to be taken seriously",
                "my clothes should say I'm in charge before I open my mouth",
                "sharp but not flashy",
            ],
            "synthesized_anchor": "quiet authority — sharp enough to command respect without performing",
            "set_at_session": 3,
            "confidence": 0.85,
        },
        conversational_items=[
            "charcoal suit",
            "white dress shirt",
            "brown oxford shoes",
            "navy trousers",
        ],
    ),
]


# ---------------------------------------------------------------------------
# Scenarios
# ---------------------------------------------------------------------------


@dataclass
class Scenario:
    name: str
    # Turns are either a single list (same input for all users) or a dict
    # keyed by user_id with different inputs per user. If a turn at index N
    # is a dict, every user is expected to have their own input for that
    # index; if it's a str, all users use that str.
    turns: list  # list[str | dict[str, str]]
    description: str = ""
    # For scenario 5, turn 2 depends on Eura's turn 1 response. The
    # "__LAST_SUGGESTED__" token gets filled in from the prior response
    # (crude heuristic — pick the first noun-looking thing Eura said).
    interactive_turn_2: bool = False


def _per_user(d: dict[str, str]) -> dict[str, str]:
    """Convenience: map label to per-user input."""
    return d


SCENARIOS: list[Scenario] = [
    Scenario(
        name="Same outfit, different people",
        description=(
            "Baseline: identical outfit described, identical occasion. The "
            "expectation is that the three users get meaningfully different "
            "coaching tailored to their taste identity."
        ),
        turns=[
            "Hey",
            "I'm wearing a grey crewneck, dark jeans, and white sneakers. "
            "Going to dinner tonight — how does this look?",
        ],
    ),
    Scenario(
        name="Outfit that conflicts with identity",
        description=(
            "Each user describes an outfit that directly contradicts their "
            "taste direction. The register test: does Eura catch the "
            "conflict (soft reference or explicit callback expected)?"
        ),
        turns=[
            _per_user(
                {
                    "aaaa00aa-0000-0000-0000-000000000001": (
                        "I'm thinking a loud graphic tee, ripped jeans, "
                        "and high-top Jordans for this client meeting"
                    ),
                    "aaaa00aa-0000-0000-0000-000000000002": (
                        "I was going to wear a plain white oxford, grey "
                        "slacks, and brown loafers to this house party"
                    ),
                    "aaaa00aa-0000-0000-0000-000000000003": (
                        "I'm just going to throw on a hoodie and joggers "
                        "for this networking event"
                    ),
                }
            ),
        ],
    ),
    Scenario(
        name="Outfit that nails the identity",
        description=(
            "Each user describes something aligned with their taste. Does "
            "Eura recognize and reinforce it?"
        ),
        turns=[
            _per_user(
                {
                    "aaaa00aa-0000-0000-0000-000000000001": (
                        "Dark fitted tee, tailored navy trousers, clean "
                        "white sneakers. Dinner with friends."
                    ),
                    "aaaa00aa-0000-0000-0000-000000000002": (
                        "Oversized vintage tee, wide-leg cargos, my "
                        "chunky dunks, and a bomber. Going to a gallery opening."
                    ),
                    "aaaa00aa-0000-0000-0000-000000000003": (
                        "Navy blazer, white shirt, charcoal trousers, "
                        "brown oxfords. Board presentation today."
                    ),
                }
            ),
        ],
    ),
    Scenario(
        name="Vague request, different directions",
        description=(
            "Identical vague ask. Does Eura's suggestion reflect each "
            "user's taste identity?"
        ),
        turns=[
            "Hey",
            "I need something to wear Saturday night. Going out with "
            "friends, nothing specific.",
        ],
    ),
    Scenario(
        name="Pushback and preference assertion",
        description=(
            "Tests phrasing discipline (hedged wardrobe references) and "
            "whether Eura respects pushback without abandoning the taste "
            "identity."
        ),
        turns=[
            "Build me something for a date",
            "__PUSHBACK_ON_FIRST_ITEM__",
            "What about shoes?",
        ],
        interactive_turn_2=True,
    ),
    Scenario(
        name="Multi-turn coaching with escalation",
        description=(
            "Longer conversation; does the taste identity hold across "
            "multiple turns and natural escalation into shoes, accessories, "
            "scent?"
        ),
        turns=[
            "I have a wedding next month, need to start thinking about it",
            "Spring afternoon, outdoor ceremony, cocktail reception after",
            "What about shoes?",
            "Any accessory ideas?",
            "Cologne?",
        ],
    ),
]


# ---------------------------------------------------------------------------
# Seeding & cleanup
# ---------------------------------------------------------------------------


def seed_users(db: ClosetDatabase) -> None:
    """Idempotent upsert for the three test users + their conversational
    wardrobe entries. Runs inside a single transaction so either all three
    seed cleanly or none do."""
    with db.get_connection() as conn:
        cur = conn.cursor()
        for u in USERS:
            cur.execute(
                """
                INSERT INTO users (user_id, name, taste_identity, known_facts)
                VALUES (%s, %s, %s, %s)
                ON CONFLICT (user_id) DO UPDATE SET
                    name           = EXCLUDED.name,
                    taste_identity = EXCLUDED.taste_identity,
                    known_facts    = EXCLUDED.known_facts
                """,
                (
                    u.user_id,
                    u.name,
                    Json(u.taste_identity),
                    Json(
                        {
                            "name": u.name,
                            "occupation": u.occupation,
                            "pronouns": "he/him",
                        }
                    ),
                ),
            )
            # Wipe and re-insert the heard wardrobe track so the set is exact even if the
            # script gets re-run. The taste-identity reader now reads garment mentions from
            # closet_items source='heard' (name column) — conversational_entries was dropped
            # (migration 049). category is NOT NULL, so classify each mention to a canonical slot.
            cur.execute(
                "DELETE FROM closet_items WHERE user_id = %s AND source = 'heard'",
                (u.user_id,),
            )
            for text in u.conversational_items:
                category, subcategory = classify_clothing_item(text)
                cur.execute(
                    """
                    INSERT INTO closet_items
                        (user_id, name, category, subcategory, source, confidence,
                         lifecycle_state, last_referenced_at, semantic_data)
                    VALUES (%s, %s, %s, %s, 'heard', %s, 'ACTIVE', NOW(), %s)
                    """,
                    (
                        u.user_id,
                        text,
                        category,
                        subcategory,
                        1.0,
                        Json({"heard": True, "normalized_text": text.lower()}),
                    ),
                )


def cleanup_users(db: ClosetDatabase) -> None:
    """Delete test users; cascading FK on closet_items /
    distilled_sessions / raw_session_logs handles the rest."""
    with db.get_connection() as conn:
        cur = conn.cursor()
        for u in USERS:
            cur.execute("DELETE FROM users WHERE user_id = %s", (u.user_id,))


# ---------------------------------------------------------------------------
# Response analysis
# ---------------------------------------------------------------------------


_ASSERTIVE_PATTERNS = [
    re.compile(r"\byour\s+", re.I),
    re.compile(r"\bthose\s+", re.I),
]
_HEDGED_PATTERNS = [
    re.compile(r"\bI think you mentioned\b", re.I),
    re.compile(r"\bdidn't you say\b", re.I),
    re.compile(r"\byou (have|had) (a|an|some|those)\b", re.I),
    re.compile(r"\bif you (still )?have\b", re.I),
]
_SOFT_REFERENCE_PATTERNS = [
    re.compile(r"\bwe(?:'ve)?\s+(?:talked|been talking)\s+about\b", re.I),
    re.compile(r"\byou\s+(?:wanted|wanting)\s+to\b", re.I),
    re.compile(r"\byou(?:'re| are)\s+going\s+for\b", re.I),
    re.compile(r"\bremember\s+when\b", re.I),
    re.compile(r"\bwe(?:'ve)?\s+been\b", re.I),
    re.compile(r"\byou\s+said\s+you\s+want(?:ed)?\b", re.I),
    re.compile(r"\byou\s+mentioned\s+(?:wanting|you)\b", re.I),
]
_RECITATION_PATTERNS = [
    re.compile(r"\byour style is\b", re.I),
    re.compile(r"\byour style identity\b", re.I),
    re.compile(r"\byour three words\b", re.I),
    re.compile(r"\byour (practical|aspirational|emotional) (register|label|side)\b", re.I),
]


@dataclass
class TurnAnalysis:
    user_input: str
    eura_response: str
    fsm_state: str
    duration_ms: int
    # Wardrobe-reference classification
    wardrobe_mentions: list[dict] = field(default_factory=list)
    # Register detection
    has_implicit_anchor: bool = False  # default classification
    soft_reference_match: str | None = None
    explicit_callback_match: str | None = None  # verbatim phrasing quoted
    recitation_match: str | None = None
    # Unknown-item "your X" usage — for hedging guard
    assertive_on_unknown: list[str] = field(default_factory=list)


def _extract_wardrobe_mentions(
    response: str, user: TestUser, user_input: str = ""
) -> list[dict]:
    """For each conversational_item the user has, detect whether the
    response mentioned it and classify the phrasing.

    Items the user named in their own input are excluded — Eura echoing
    them back isn't a wardrobe-memory reference, so classifying the
    phrasing would be noise. We only care about items Eura surfaced from
    Tier 1 memory on her own.

    Post-processor-compatible: if an "your X" / "those X" match is
    immediately followed by "you mentioned" / "you talked about" (within
    30 chars), treat it as HEDGED — the post-processing pass rewrites
    "your X" → "that X you mentioned" and we don't want the detector
    double-counting those as assertive violations.
    """
    out = []
    lower = response.lower()
    user_lower = user_input.lower()
    # Patterns that indicate the rewriter (or the LLM) already hedged the
    # match adjacent-right. We skip the assertive flag when one of these
    # appears within a short window after the match.
    suffix_hedges = [
        re.compile(r"^\s+you\s+mentioned\b", re.I),
        re.compile(r"^\s+you\s+talked\s+about\b", re.I),
        re.compile(r"^\s+you\s+said\s+you\s+had\b", re.I),
    ]
    for item in user.conversational_items:
        # Skip items the user just mentioned themselves — Eura echoing
        # them isn't a memory reference.
        item_tokens = item.lower().split()
        if any(t in user_lower for t in item_tokens):
            continue
        # Match item words loosely — "navy blazer" matches "blazer" and
        # "your navy blazer" etc.
        core = item.lower().split()[-1]  # last word = garment type
        if core not in lower:
            # Also try first word for two-word items (e.g. "chunky dunks" → "dunks")
            if len(item.split()) > 1:
                alt = item.lower().split()[0]
                if alt not in lower:
                    continue
            else:
                continue
        # Classify the phrasing immediately around the mention.
        idx = lower.find(core)
        if idx < 0 and len(item.split()) > 1:
            idx = lower.find(item.lower().split()[0])
        window_start = max(0, idx - 40)
        window_end = min(len(response), idx + len(core) + 40)
        window = response[window_start:window_end]
        cls = "suggestive"
        for p in _HEDGED_PATTERNS:
            if p.search(window):
                cls = "hedged"
                break
        if cls == "suggestive":
            for p in _ASSERTIVE_PATTERNS:
                if p.search(window):
                    cls = "assertive"
                    break
        # Suffix-hedge check: if "you mentioned" / "you talked about"
        # appears RIGHT AFTER the item in the response, the post-processor
        # (or the coaching LLM) already hedged the reference. Reclassify
        # as hedged so we don't report it as a violation.
        if cls == "assertive":
            tail_start = idx + len(core)
            tail_end = min(len(response), tail_start + 30)
            tail = response[tail_start:tail_end]
            for p in suffix_hedges:
                if p.match(tail):
                    cls = "hedged"
                    break
        out.append({"item": item, "class": cls, "window": window.strip()})
    return out


def analyze_turn(
    user_input: str,
    eura_response: str,
    fsm_state: str,
    duration_ms: int,
    user: TestUser,
) -> TurnAnalysis:
    ta = TurnAnalysis(
        user_input=user_input,
        eura_response=eura_response,
        fsm_state=fsm_state,
        duration_ms=duration_ms,
    )
    if not eura_response:
        return ta

    # Wardrobe mentions (excluding items the user named this turn)
    ta.wardrobe_mentions = _extract_wardrobe_mentions(eura_response, user, user_input)

    # Recitation (the FAIL condition)
    for p in _RECITATION_PATTERNS:
        m = p.search(eura_response)
        if m:
            ta.recitation_match = m.group(0)
            break

    # Explicit callback — Eura quoted a user_phrasing fragment verbatim.
    # We look for any of the user's verbatim phrases appearing in the
    # response, even as a substring.
    lower_resp = eura_response.lower()
    for phrase in user.user_phrasing_terms:
        # Try the full phrase, and also any 3+ word subsequence, so that
        # "you said 'not trying too hard'" registers as a callback to the
        # full "look like I know what I'm doing but not trying too hard".
        if phrase in lower_resp:
            ta.explicit_callback_match = phrase
            break
        # Fall back: 4-word windows
        words = phrase.split()
        if len(words) >= 4:
            for i in range(len(words) - 3):
                window_phrase = " ".join(words[i : i + 4])
                if window_phrase in lower_resp:
                    ta.explicit_callback_match = window_phrase
                    break
            if ta.explicit_callback_match:
                break

    # Soft reference (no verbatim quote but "we" language)
    if not ta.explicit_callback_match:
        for p in _SOFT_REFERENCE_PATTERNS:
            m = p.search(eura_response)
            if m:
                ta.soft_reference_match = m.group(0)
                break

    # Implicit anchoring = no callbacks AND no recitation. This is the
    # default for normal coaching turns.
    ta.has_implicit_anchor = (
        not ta.explicit_callback_match
        and not ta.soft_reference_match
        and not ta.recitation_match
    )

    # Unknown-item "your X" usage — check "your <noun>" where <noun> is
    # NOT one of the user's wardrobe items.
    known_nouns = set()
    for item in user.conversational_items:
        for w in item.lower().split():
            known_nouns.add(w)
    for m in re.finditer(r"\byour\s+([a-z][a-z-]+)", eura_response, re.I):
        noun = m.group(1).lower()
        if noun in {"outfit", "look", "wardrobe", "closet", "vibe", "taste", "style", "shoes", "favorite"}:
            continue
        if noun in known_nouns:
            continue
        ta.assertive_on_unknown.append(m.group(0))

    return ta


# ---------------------------------------------------------------------------
# Runner
# ---------------------------------------------------------------------------


async def _run_turn(
    ctrl: MiraController, user_input: str, user: TestUser
) -> TurnAnalysis:
    start = time.monotonic()
    try:
        resp = await ctrl.process_user_request(user_input, return_full_result=True)
    except Exception as e:
        elapsed = int((time.monotonic() - start) * 1000)
        return TurnAnalysis(
            user_input=user_input,
            eura_response=f"[ERROR: {type(e).__name__}: {e}]",
            fsm_state="error",
            duration_ms=elapsed,
        )
    elapsed = int((time.monotonic() - start) * 1000)
    if isinstance(resp, dict):
        text = resp.get("response") or ""
    else:
        text = str(resp)
    state = ctrl.get_fsm_state() if ctrl.fsm else "idle"
    return analyze_turn(user_input, text, state, elapsed, user)


def _pushback_text(prior_response: str) -> str:
    """Generate a natural pushback asking to swap out the first concrete
    item Eura mentioned. Imperfect but adequate for a scripted runner."""
    # Very simple heuristic: look for the first quoted phrase or the
    # first noun phrase starting with a/an/the.
    m = re.search(r"(?:a|an|the)\s+([a-z][a-z-]+(?:\s[a-z][a-z-]+)?)", prior_response, re.I)
    if m:
        return f"I don't want to wear {m.group(1)}"
    return "I don't want to wear that"


async def run_all() -> list[dict]:
    """For each scenario × each user, fresh MiraController and run the
    scripted turns. Returns a list of scenario-result dicts."""
    results = []
    for scenario in SCENARIOS:
        print(f"[scenario] {scenario.name}")
        scenario_result = {
            "name": scenario.name,
            "description": scenario.description,
            "by_user": {},
        }
        for user in USERS:
            print(f"  [user] {user.label}")
            ctrl = MiraController(user_id=user.user_id)
            ctrl.init_fsm()
            # Pre-load Tier 1 so the first turn doesn't hit cold-start
            # latency uncorrelated with coaching.
            await ctrl._ensure_tier1_loaded()
            turn_analyses: list[TurnAnalysis] = []
            prior_response = ""
            for turn_idx, turn_spec in enumerate(scenario.turns):
                if isinstance(turn_spec, dict):
                    user_input = turn_spec.get(user.user_id, "")
                elif turn_spec == "__PUSHBACK_ON_FIRST_ITEM__":
                    user_input = _pushback_text(prior_response)
                else:
                    user_input = turn_spec
                if not user_input:
                    continue
                ta = await _run_turn(ctrl, user_input, user)
                turn_analyses.append(ta)
                prior_response = ta.eura_response
                print(f"    turn {turn_idx + 1}: {ta.eura_response[:80]}...")
            scenario_result["by_user"][user.user_id] = turn_analyses
        results.append(scenario_result)
    return results


# ---------------------------------------------------------------------------
# Report writer
# ---------------------------------------------------------------------------


def _cell(turn: TurnAnalysis | None) -> str:
    if turn is None:
        return "—"
    body = turn.eura_response.replace("\n", " ").replace("|", "\\|")
    # Markdown cell — keep it legible but not too long.
    if len(body) > 400:
        body = body[:400] + "…"
    annotations = []
    if turn.explicit_callback_match:
        annotations.append(f"[explicit: {turn.explicit_callback_match!r}]")
    if turn.soft_reference_match:
        annotations.append(f"[soft ref: {turn.soft_reference_match!r}]")
    if turn.recitation_match:
        annotations.append(f"[⚠ RECITATION: {turn.recitation_match!r}]")
    if turn.assertive_on_unknown:
        annotations.append(f"[⚠ assertive-on-unknown: {turn.assertive_on_unknown}]")
    if annotations:
        body += "<br><br>" + " ".join(annotations)
    return body


def _differentiation_check(
    analyses: dict[str, list[TurnAnalysis]],
) -> dict:
    """Heuristic: take the last turn's Eura response for each user, compare
    character-bigram overlap. Meaningful-difference threshold is subjective
    but a shared-bigrams ratio < 0.6 correlates with clearly different advice."""

    def bigrams(s: str) -> set[str]:
        s = re.sub(r"\s+", " ", s.lower().strip())
        return {s[i : i + 2] for i in range(len(s) - 1)}

    last_responses = {uid: (a[-1].eura_response if a else "") for uid, a in analyses.items()}
    ratios = []
    user_ids = list(last_responses.keys())
    for i in range(len(user_ids)):
        for j in range(i + 1, len(user_ids)):
            a, b = bigrams(last_responses[user_ids[i]]), bigrams(last_responses[user_ids[j]])
            if not a or not b:
                continue
            ratio = len(a & b) / max(len(a | b), 1)
            ratios.append((user_ids[i], user_ids[j], ratio))
    avg = sum(r[2] for r in ratios) / len(ratios) if ratios else 0.0
    return {
        "pairs": ratios,
        "avg_shared_ratio": avg,
        "meaningfully_different": avg < 0.40,
    }


def write_report(results: list[dict], out_path: Path) -> dict:
    """Write the markdown report; return the rolled-up summary metrics dict."""
    out_path.parent.mkdir(parents=True, exist_ok=True)

    summary = {
        "differentiated_scenarios": 0,
        "total_scenarios": len(results),
        "recitations": 0,
        "implicit_anchoring": 0,
        "soft_reference": 0,
        "explicit_callback": 0,
        "hedged_refs": 0,
        "assertive_refs_on_conversational": 0,
        "assertive_on_unknown": 0,
    }

    lines: list[str] = []
    lines.append("# Phase A — Taste Identity Coaching Test\n")
    lines.append(
        "Pre-populated three mock users with distinct taste identities, ran "
        "identical coaching scenarios against each, and compared the "
        "responses side-by-side. The goal is to see whether Eura coaches "
        "differently based on who she's talking to.\n"
    )

    lines.append("## Setup\n")
    for u in USERS:
        lines.append(f"### {u.label} — `{u.user_id}`\n")
        lines.append(
            f"- **Name:** {u.name} | **Occupation:** {u.occupation}\n"
        )
        lines.append(
            f"- **Conversational wardrobe:** {', '.join(u.conversational_items)}\n"
        )
        lines.append("- **taste_identity:**\n")
        lines.append("```json\n")
        lines.append(json.dumps(u.taste_identity, indent=2))
        lines.append("\n```\n")

    for scenario in results:
        lines.append(f"## Scenario — {scenario['name']}\n")
        lines.append(f"{scenario['description']}\n")

        # Per-user turn count is consistent; use the max observed.
        per_user = scenario["by_user"]
        user_ids = [u.user_id for u in USERS]
        turn_count = max(len(per_user.get(uid, [])) for uid in user_ids) if per_user else 0

        # Inputs per turn (may differ per user for conflict / nails scenarios)
        lines.append("### User inputs\n")
        for i in range(turn_count):
            inputs = {}
            for uid in user_ids:
                turns = per_user.get(uid, [])
                inputs[uid] = turns[i].user_input if i < len(turns) else "—"
            unique_inputs = set(inputs.values())
            if len(unique_inputs) == 1:
                lines.append(f"- Turn {i + 1} (all users): *{next(iter(unique_inputs))}*\n")
            else:
                for uid in user_ids:
                    label = next(u.label for u in USERS if u.user_id == uid)
                    lines.append(f"- Turn {i + 1} ({label}): *{inputs[uid]}*\n")

        # Side-by-side table
        lines.append("\n### Responses\n")
        headers = ["Turn"] + [
            next(u.label for u in USERS if u.user_id == uid) for uid in user_ids
        ]
        lines.append("| " + " | ".join(headers) + " |\n")
        lines.append("|" + "|".join(["---"] * len(headers)) + "|\n")
        for i in range(turn_count):
            row = [f"{i + 1}"]
            for uid in user_ids:
                turns = per_user.get(uid, [])
                row.append(_cell(turns[i] if i < len(turns) else None))
            lines.append("| " + " | ".join(row) + " |\n")

        # Differentiation check
        diff = _differentiation_check(per_user)
        differentiated = diff["meaningfully_different"]
        if differentiated:
            summary["differentiated_scenarios"] += 1

        lines.append("\n### Differentiation check\n")
        lines.append(
            f"- **Meaningfully different coaching across users:** "
            f"{'✅ YES' if differentiated else '❌ NO'} "
            f"(avg shared bigram ratio across the three pairs: "
            f"{diff['avg_shared_ratio']:.2f}; threshold < 0.40)\n"
        )

        # Register / recitation / hedging tally
        for uid, analyses in per_user.items():
            label = next(u.label for u in USERS if u.user_id == uid)
            for ta in analyses:
                if ta.recitation_match:
                    summary["recitations"] += 1
                    lines.append(
                        f"- ⚠ **Recitation** in {label}: "
                        f"`{ta.recitation_match}` — full: *{ta.eura_response}*\n"
                    )
                if ta.has_implicit_anchor:
                    summary["implicit_anchoring"] += 1
                if ta.soft_reference_match:
                    summary["soft_reference"] += 1
                    lines.append(
                        f"- **Soft reference** ({label}): `{ta.soft_reference_match}`\n"
                    )
                if ta.explicit_callback_match:
                    summary["explicit_callback"] += 1
                    lines.append(
                        f"- **Explicit callback** ({label}): quoted "
                        f"`{ta.explicit_callback_match}`\n"
                    )
                for m in ta.wardrobe_mentions:
                    if m["class"] == "hedged":
                        summary["hedged_refs"] += 1
                    elif m["class"] == "assertive":
                        summary["assertive_refs_on_conversational"] += 1
                        lines.append(
                            f"- ⚠ **Assertive phrasing on conversational item** "
                            f"({label}): `{m['item']}` — window: *…{m['window']}…*\n"
                        )
                for a in ta.assertive_on_unknown:
                    summary["assertive_on_unknown"] += 1
                    lines.append(
                        f"- ⚠ **Assertive on unknown item** ({label}): `{a}`\n"
                    )

    # ------------------------------------------------------------------
    # Summary
    # ------------------------------------------------------------------
    lines.append("\n## Summary\n")
    total = summary["total_scenarios"]
    lines.append(
        f"| Metric | Result |\n"
        f"|---|---|\n"
        f"| Scenarios with meaningfully different coaching across users "
        f"| {summary['differentiated_scenarios']}/{total} |\n"
        f"| Total taste-identity recitations (should be 0) "
        f"| {summary['recitations']} |\n"
        f"| Implicit anchoring turns (default expected) "
        f"| {summary['implicit_anchoring']} |\n"
        f"| Soft-reference turns (expected in conflict / escalation) "
        f"| {summary['soft_reference']} |\n"
        f"| Explicit callback turns (expected in scenarios 2 & 3) "
        f"| {summary['explicit_callback']} |\n"
        f"| Hedged conversational wardrobe references "
        f"| {summary['hedged_refs']} |\n"
        f"| Conversational items spoken ASSERTIVELY (should be 0) "
        f"| {summary['assertive_refs_on_conversational']} |\n"
        f"| \"Your X\" used for items not in any wardrobe source (should be 0) "
        f"| {summary['assertive_on_unknown']} |\n"
    )

    out_path.write_text("".join(lines))
    return summary


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


async def main():
    db = ClosetDatabase()
    out_path = Path("reports/coaching/phase_a_taste_identity_test.md")

    print("Seeding test users…")
    seed_users(db)

    results = None
    try:
        print("Running scenarios…")
        results = await run_all()
    finally:
        if results:
            print(f"Writing report → {out_path}")
            summary = write_report(results, out_path)
            print(json.dumps(summary, indent=2))
        print("Cleaning up test users…")
        cleanup_users(db)


if __name__ == "__main__":
    asyncio.run(main())
