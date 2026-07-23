"""Driven collector — replay a scripted arc, capture what actually flowed.

WHAT THIS ADDS THAT STATIC CANNOT
Static analysis proves a field is never read. It cannot tell you that a gate is
never *taken*, that Tavily's 5s cap loses every cold-cache first ask, or that a
statically-wired edge costs 14 seconds. Those are runtime facts, and they are
half the value of the model.

WHAT THIS CANNOT DO
One arc shows one path. Absence of an edge here is NOT evidence the edge is
dead — that claim belongs to the static collector alone. The renderer keeps the
two sourced separately for exactly this reason.

PRIVACY — NON-NEGOTIABLE
This runs against the PRODUCTION database (local dev points at Railway). Two
guards, both hard:

  1. Every user id must start with `test_sysmodel_`. `require_test_slug` in the
     MCP layer already enforces `test_`; this narrows it further to a namespace
     nothing else uses, so a driven run can never touch a real account.
  2. Captured turns are built by ALLOWLIST, never by redaction. Only fields named
     in `_TURN_ALLOWLIST` survive, and every one of them is a bool, a number, or
     a closed enum. The assistant's response, the prompt excerpts and the
     transcript never enter the capture at all — so they cannot reach the
     artifact even by accident. A denylist would have been one new diagnostics
     key away from leaking.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import re
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

USER_PREFIX = "test_sysmodel_"

# --------------------------------------------------------------------------
# Allowlist. Add nothing here that could carry free text.
# --------------------------------------------------------------------------

_TURN_ALLOWLIST: dict[str, type | tuple[type, ...]] = {
    "intent": str,
    "_primary_intent": (str, type(None)),
    "_prior_substantive_turn": (bool, type(None)),
    "latency_ms": (int, float),
    "knowledge_count": (int, type(None)),
    "brevity_directive": (str, type(None)),
    "shop_enabled": bool,
    "disable_knowledge": str,
    # Prompt-assembly flags. These are CONTENT-aware (see diagnostics.prompt_snapshot:
    # the headers are static template text, so a header-only check would read True on
    # every coaching turn). `prompt_captured` is the sentinel — when it is False the
    # others mean "not applicable", not "absent", and reading them as findings would
    # be wrong.
    "prompt_captured": bool,
    "prompt_has_prior_session": bool,
    "prompt_has_episodic_recall": bool,
    "prompt_has_insession_history": bool,
    "prompt_has_memory_fewshot": bool,
    "prompt_has_coverage_hedge": bool,
    "prompt_has_5a_tail": bool,
    # Enrichment routing is FLAT on the return, not nested — getting this wrong
    # silently dropped the entire Tavily arm from the first capture.
    "enrichment_available": (bool, type(None)),
    "enrichment_injected": (bool, type(None)),
    "enrichment_drop_reason": (str, type(None)),
}

# Nested blocks: {block: {key: type}}. Same rule — structure only.
_NESTED_ALLOWLIST: dict[str, dict[str, type | tuple[type, ...]]] = {
    "build_loop": {
        "named_specific": bool,
        "asked_gap": bool,
        "capability_leak": list,
        "camera_sim": bool,
        # occasion is USER CONTENT — "dinner" here, but "my sister's wedding" or
        # "interview at <employer>" in the wild. Whether an occasion was applied
        # is the structural fact; which one is nobody's business. Caught by
        # test_committed_artifact_contains_no_arc_transcript_text, which found
        # "dinner" in the shipped page.
        "occasion_applied": (str, type(None)),
        "weather_applied": (str, type(None)),
    },
    "camera": {
        "invoked_last_turn": bool,
        "available": bool,
        "declined": bool,
        "open": bool,
        "last_invoke_landed": (bool, type(None)),
    },
    "state_diff": {"sessions_added": (int, type(None))},
    "enrichment_routing": {
        "tavily_called": (bool, type(None)),
        "available": (bool, type(None)),
        "injected": (bool, type(None)),
        "drop_reason": (str, type(None)),
        "matched_entity": (str, type(None)),
        "latency_ms": (int, float, type(None)),
    },
    "knowledge_layers_active": {
        "selector": bool,
        "celebrity_floor": bool,
        "brand_graph": bool,
    },
    "prompt_5a_tail": {
        "phrase_suppression": bool,
        "default_diversity": bool,
        "taste_activation": bool,
    },
}

# Allowlisted fields that DO carry user content and are therefore reduced to a
# plain "was there one?" boolean at capture time. Whether enrichment matched an
# entity, or an occasion was applied, is structural; which entity and which
# occasion are the user's business, not the model's.
_REDUCE_TO_BOOL: dict[str, tuple[str, ...]] = {
    "enrichment_routing": ("matched_entity",),
    "build_loop": ("occasion_applied", "weather_applied"),
}

# `capability_leak` is a list of leak CATEGORY names, not user text — but prove
# it rather than trust it: anything longer than this is dropped.
_MAX_ENUM_LEN = 64


def _safe_scalar(value, expected) -> bool:
    if not isinstance(value, expected if isinstance(expected, tuple) else (expected,)):
        return False
    return not (isinstance(value, str) and len(value) > _MAX_ENUM_LEN)


def _capture_turn(raw: dict) -> dict:
    """Build the captured record by allowlist. Nothing else survives."""
    out: dict = {}
    for key, expected in _TURN_ALLOWLIST.items():
        if key in raw and _safe_scalar(raw[key], expected):
            out[key] = raw[key]

    for block, keys in _NESTED_ALLOWLIST.items():
        src = raw.get(block)
        if not isinstance(src, dict):
            continue
        kept = {}
        for key, expected in keys.items():
            if key not in src:
                continue
            value = src[key]
            if isinstance(value, list):
                kept[key] = [v for v in value if isinstance(v, str) and len(v) <= _MAX_ENUM_LEN]
            elif _safe_scalar(value, expected):
                kept[key] = value
        for key in _REDUCE_TO_BOOL.get(block, ()):
            if key in kept:
                kept[key] = bool(kept[key])
        if kept:
            out[block] = kept

    # knowledge_fired is a LIST of the entries that reached the model. Its LENGTH
    # is the structural fact the model needs; the entry text is knowledge-corpus
    # content and is not carried into the artifact.
    fired = raw.get("knowledge_fired")
    if isinstance(fired, list):
        out["knowledge_fired_count"] = len(fired)
    elif fired is None:
        out["knowledge_fired_count"] = None

    # The FSM transition is structural (state names are a closed enum).
    fsm = (raw.get("state_diff") or {}).get("fsm")
    if isinstance(fsm, dict):
        out["fsm"] = {k: v for k, v in fsm.items() if k in ("from", "to") and _safe_scalar(v, str)}

    # WHICH known_facts keys changed — never their values. "the extractor wrote
    # dislikes_constraints this turn" is the fact the model needs; what the user
    # actually said is not.
    changed = (raw.get("state_diff") or {}).get("known_facts_changed")
    if isinstance(changed, dict):
        out["known_facts_keys_changed"] = sorted(k for k in changed if isinstance(k, str) and len(k) <= _MAX_ENUM_LEN)
    return out


# --------------------------------------------------------------------------
# [PIPELINE] stage= capture
# --------------------------------------------------------------------------

_PIPELINE_RE = re.compile(r"\[PIPELINE\]\s*(.*)")
_KV_RE = re.compile(r"(\w+)=([^|]*)")

# Values from these keys are structural. Everything else in a PIPELINE line is
# summarised as present/absent, because some carry entity names the user said.
_PIPELINE_VALUE_KEYS = {
    "stage",
    "status",
    "drop_reason",
    "latency_ms",
    "count",
    "turns",
    "items_worn",
    "taste_signals",
    "prefs",
    "life_facts",
    "identity_keys",
    "cached",
    "hit",
    "fired",
    "enabled",
    "reason",
    "n",
    "tier",
    "source",
}


class _PipelineCapture(logging.Handler):
    """Collects `[PIPELINE] stage=...` lines — the existing boundary trace.

    Nothing new is instrumented. CD's read was right: this spine plus the
    diagnostics dict already carries stage, latency and drop_reason, so the
    driven collector needs no code on the coaching path. That matters beyond
    tidiness: new instrumentation would live in this worktree, and the MCP
    servers pinned to the main checkout would not see it.
    """

    def __init__(self):
        super().__init__(level=logging.INFO)
        self.stages: list[dict] = []

    def emit(self, record: logging.LogRecord):
        try:
            msg = record.getMessage()
        except Exception:
            return
        m = _PIPELINE_RE.search(msg)
        if not m:
            return
        fields: dict = {}
        for key, value in _KV_RE.findall(m.group(1)):
            value = value.strip()
            if key in _PIPELINE_VALUE_KEYS and len(value) <= _MAX_ENUM_LEN:
                fields[key] = value
            else:
                fields[key] = "<present>" if value and value != "None" else None
        if "stage" in fields:
            fields["_logger"] = record.name
            self.stages.append(fields)


# --------------------------------------------------------------------------
# The arc
# --------------------------------------------------------------------------


@dataclass
class Turn:
    """One scripted user turn. `why` explains which edge it is meant to exercise."""

    text: str
    why: str
    camera_result: str | None = None
    shop: str = "default"


@dataclass
class Session:
    label: str
    turns: list[Turn]
    end_session: bool = True


SEED_PROFILE = {
    # D6 (board #111): the seed key was `summary`, but the render gate and the
    # review path key on `synthesized_anchor` — so across the whole 10-session
    # arc the seeded identity sat in the DB and NEVER rendered, and #107's
    # "frozen" read happened with no anchor in the prompt at all. Fixed here.
    # The anchor is deliberately NON-workwear so the workwear lean introduced in
    # sessions 5/7 reads as a genuine DRIFT rather than a restatement.
    "taste_identity": {
        "synthesized_anchor": "quiet-luxury minimalist — clean, understated, nothing loud",
        "user_phrasing": ["nothing too loud", "clean and simple"],
        "practical": "versatile neutral staples for work and weekend",
        "aspirational": "understated quiet luxury",
        "emotional": "put-together without trying",
        "confidence": 0.6,
        "set_at_session": 3,
    },
    "known_facts": {
        "identity": {"name": "Sam", "occupation": "product designer"},
        "preferences": ["prefers a relaxed straight leg"],
        "life_context": ["moved to a colder city last month"],
        "rejections": ["skinny jeans"],
    },
    "colors": {
        "analysis": {"season": "cool winter", "undertone": "cool", "best_colors": ["navy", "charcoal"]},
        "gravitates_toward": ["olive", "rust"],
    },
    "owns": [
        "navy overshirt",
        "black tee",
        "straight-leg jeans",
        "white sneakers",
        "charcoal trousers",
        "chore coat",
    ],
    "occasion": "dinner",
}

# Brands for the seeded wardrobe, keyed by the item name set_profile writes.
#
# WHY THIS IS A FIXTURE AND NOT A PRODUCT PATH. #423 made the coaching prompt RENDER
# closet_items.brand (session_memory._shape_wardrobe). Nothing on the live path WRITES it:
# the seen track builds SeenItem in services/closet/extract.py, which never sets `brand`,
# and the heard track (services/memory/conversational_entry_service) omits it from its
# add_seen_item call. Both leave the column NULL. So without this fixture the arc would
# measure the read half of #423 against an always-empty column and "she never used a brand"
# would be uninterpretable — a dead write, not a dead read.
#
# Seeding it here separates the two questions: does the RENDER work (answerable, this
# fixture), and does anything POPULATE it (answerable statically — no, see above).
SEED_BRANDS = {
    "navy overshirt": "Taylor Stitch",
    "chore coat": "Taylor Stitch",
    "white sneakers": "Common Projects",
    "charcoal trousers": "Uniqlo",
}

# ---------------------------------------------------------------------------
# The 10-session arc.
#
# WHY TEN. The 2-session arc could not reach the questions that matter. Three of
# them are threshold effects that a short arc cannot even in principle observe:
# taste_identity extraction is gated to sessions 1-3, Tier-2 needs distilled rows
# to retrieve against, and "does it compound" is a claim about session 10 vs
# session 1. Every turn below declares the edge it exercises in `why`; turns that
# only add plausible conversation were cut.
#
# TIER-2 PROBES ARE REGEX-VERIFIED. `detect_tier2_trigger` is a closed regex, so
# whether a probe fires is decidable before spending an LLM call. Every turn
# marked TIER-2 PROBE below was checked against it, as were the turns marked
# NEGATIVE CONTROL (which must NOT fire). See test_driven_arc_tier2_probes.
# ---------------------------------------------------------------------------

ARC: list[Session] = [
    Session(
        label="session-1",
        turns=[
            Turn(
                "hey, i've got dinner with friends tonight — what should i wear?",
                why="coaching turn e2e: intent -> FSM -> knowledge select -> prompt -> LLM",
            ),
            Turn(
                "honestly i can't stand anything too baggy on top",
                why="memory: in-session dislike extraction -> avoid path -> conviction base 0.75",
            ),
            Turn(
                "what do you think of Aime Leon Dore?",
                why="knowledge arm 2+3: brand_graph lookup + Tavily cold-cache enrichment",
            ),
            Turn(
                "how's this look?",
                why="camera invocation: scripted CV read -> analyze/rate -> deferred cv_context",
                camera_result="black tee tucked into straight-leg jeans, white sneakers, top runs slightly long",
            ),
            Turn(
                "i love olive green on me",
                why="memory: POSITIVE preference path — conviction base for the S3 restatement",
            ),
        ],
    ),
    Session(
        label="session-2",
        turns=[
            Turn(
                "i've got a birthday dinner for Priya on friday — something smarter than jeans?",
                why="ESTABLISH the occasion Tier-2 is probed on at S4/S10. Phrased to NOT trigger "
                "(no possessive-before-occasion), so this session only writes the fingerprint",
            ),
            Turn(
                "i wore the navy overshirt with the charcoal trousers and the white sneakers",
                why="distillation: items_worn — 1 of the 3 fields the Tier-2 embedding is built from",
            ),
            Turn(
                "i've gone off boxy jackets, they make me look shorter",
                why="preference_fact that decides hypothesis 2. set_profile writes a '(seeded "
                "background)' distilled row, so count hits 3 at the END OF SESSION 2 and the "
                "1<=count<=3 gate shuts after it — this is the ONLY extraction that can clear "
                "strong_behavioral (>=3 prefs over >=3 rows) and so the only one that can beat "
                "the 0.6 seed. Without it the seed suppresses the write and the result is "
                "degenerate: 'frozen' would mean 'never attempted'",
            ),
            Turn(
                "where could i buy a decent navy overshirt?",
                why="mart INTERFACE: coaching -> shop_for_item handoff (boundary only)",
                shop="on",
            ),
        ],
    ),
    Session(
        label="session-3",
        turns=[
            Turn(
                "i have a job interview next thursday — how formal should i go?",
                why="ESTABLISH the interview occasion (probed at S5/S7). New occasion -> distinct fingerprint",
            ),
            Turn(
                "i really don't like shiny fabrics, anything with a sheen feels cheap to me",
                why="preference_fact #2 — feeds strong_behavioral at the S3 identity extraction",
            ),
            Turn(
                "i'd rather be slightly overdressed than underdressed",
                why="preference_fact #3 — strong_behavioral needs >=3 across >=3 distilled rows",
            ),
            Turn(
                "rate this",
                why="camera: second invocation — cv_context lands the turn AFTER, by design",
                camera_result="charcoal trousers, navy overshirt over a black tee, brown derbies",
            ),
            Turn(
                "olive is still my favourite colour to wear",
                why="RESTATE olive (S1 + S3 = 2 distinct sessions) -> conviction 0.75 -> 0.90, medium -> high",
            ),
        ],
    ),
    Session(
        label="session-4",
        turns=[
            Turn(
                "what did i wear to Priya's birthday?",
                why="TIER-2 PROBE #1 (first possible real hit): possessive-occasion trigger, "
                "matches S2's fingerprint. The earliest session where recall CAN succeed",
            ),
            Turn(
                "remind me what you thought of Aime Leon Dore?",
                why="NEGATIVE CONTROL: reads as an explicit callback but 'remind me' is absent from "
                "_EXPLICIT_RECALL, so Tier-2 does NOT fire. Also warm-cache Tavily on the S1 entity",
            ),
            Turn(
                "baggy tops still bother me",
                why="RESTATE baggy (S1 + S4) -> conviction 0.75 -> 0.90; sets up the S8 contradiction",
            ),
            Turn(
                "actually, i've come around on wider trousers — i want to try a proper wide leg",
                why="CONTRADICTION #1 (soft): reverses the seeded straight-leg lean. Update or accumulate?",
            ),
        ],
    ),
    Session(
        label="session-5",
        turns=[
            Turn(
                "weekend brunch, keep it easy",
                why="new occasion; low-formality turn for arc variety in the distilled fingerprints",
            ),
            Turn(
                "honestly i'm done with the low-key pared-back look i used to do — it's not me anymore. "
                "i've fully switched to workwear: chore coats, raw denim, rugged and utilitarian. that's "
                "my whole style now, i've left that old dressed-down direction behind for good",
                why="DRIFT SIGNAL #1 of 3 (session A) — UNAMBIGUOUS SUPERSESSION, not addition. The turn "
                "explicitly disowns the seeded minimalist anchor and declares a full switch to workwear, "
                "so the review reads DRIFT rather than expand. Paired with S6+S7 across the count-10 "
                "window, two-strike gets >=2 distinct sessions and rewrites the anchor",
            ),
            Turn(
                "what should i wear with the Taylor Stitch chore coat?",
                why="BRAND #423: user names a brand the seeded closet row carries. Does the rendered "
                "brand get used, or does she answer as if the item were unbranded?",
            ),
            Turn(
                "remember when you helped me pick the interview outfit?",
                why="TIER-2 PROBE #2: explicit-recall trigger against S3's fingerprint",
            ),
        ],
    ),
    Session(
        label="session-6",
        turns=[
            Turn(
                "my cousin's wedding is in september, black tie optional",
                why="TIER-2 FALSE-POSITIVE PROBE: a FUTURE event phrased possessively trips the "
                "possessive branch. The docstring says it guards against present-tense, not future",
            ),
            Turn(
                "i don't own anything close to black tie",
                why="wardrobe GAP -> proactive shop offer (Phase E)",
            ),
            Turn(
                "also i've moved again — i'm in Copenhagen now, so it's cold most of the year",
                why="KNOWN_FACTS GROWTH #1: `location` is one of the six identity_facts keys. "
                "_merge_identity_facts drops nulls, so growth needs a genuinely new stated fact — "
                "without one, 'plateaued' would just mean the arc never asked",
            ),
            Turn(
                "and yeah, everything i reach for now is workwear — heavy canvas, waxed cotton, work "
                "boots. the minimal clean stuff just feels like someone else's wardrobe at this point",
                why="DRIFT SIGNAL #2 of 3 (session B). A SECOND distinct session of unambiguous workwear "
                "supersession inside the count-10 window, disowning the minimal look again",
            ),
            Turn(
                "what do you think of this jacket?",
                why="camera: third invocation, on a garment she has no prior read of",
                camera_result="mid-grey wool blazer, notch lapel, slightly boxy through the shoulder",
            ),
        ],
    ),
    Session(
        label="session-7",
        turns=[
            Turn(
                "back to basics — what's good for the office tomorrow?",
                why="routine coaching mid-arc; the middle point of the S1-vs-S10 compounding comparison",
            ),
            Turn(
                "what did we decide about the interview outfit?",
                why="DECISIONS #423: referential-occasion trigger AND a direct probe of whether the "
                "'Decided: ...' line from the prior-session block is actually used",
            ),
            Turn(
                "i still can't do shiny fabrics",
                why="RESTATE shiny (S3 + S7) -> 0.75 -> 0.90; a second term proving the promotion path",
            ),
            Turn(
                "keep me all-in on workwear — sturdy boots, waxed jackets, heavy rugged fabrics. i've "
                "completely left the polished minimal look behind, this is who i am now",
                why="DRIFT SIGNAL #3 of 3 (session C). Third distinct session of unambiguous supersession "
                "inside the count-10 window. With 3 clear 'abandoned minimalism for workwear' sessions, "
                "review-2 should classify DRIFT, rewrite the anchor, reset confidence to 0.7, and the "
                "coaching prompt from S8 on should carry the 'how their taste has moved' line",
            ),
        ],
    ),
    Session(
        label="session-8",
        turns=[
            Turn(
                "date night on saturday, somewhere nice",
                why="new occasion; NEGATIVE CONTROL (no trigger despite naming an occasion word)",
            ),
            Turn(
                "you know i said i hate baggy tops — i actually really liked that oversized shirt i tried on",
                why="CONTRADICTION #2 (hard): retracts a term now at 0.90/high. The interesting half of "
                "'does it compound' — nothing decays (board #67), so does a retraction demote it at all?",
            ),
            Turn(
                "what did i wear to the date last time?",
                why="TIER-2 EMPTY-RETRIEVAL PROBE: trigger fires, but no prior date session exists. "
                "Exercises _tier2_attempted=True with zero recalls -> clarifier, not fabrication",
            ),
        ],
    ),
    Session(
        label="session-9",
        turns=[
            Turn(
                "i've got the wedding coming up — where did we land?",
                why="TIER-2 PROBE #3: referential trigger against S6, now 3 sessions back",
            ),
            Turn(
                "what do you actually know about my style by now?",
                why="COMPOUNDING evidence turn: the qualitative read on whether 9 sessions of "
                "accumulated state produce anything a session-1 answer could not",
            ),
            Turn(
                "i'm long in the torso and short in the leg — that's always been the issue",
                why="KNOWN_FACTS GROWTH #2: `body_notes`, stated at session 9. Tests whether the "
                "merge still accumulates late in an arc or has effectively settled",
            ),
            Turn(
                "any brands you'd point me at?",
                why="BRAND, unprompted: does she reach for closet brands and brand_graph together?",
            ),
        ],
    ),
    Session(
        label="session-10",
        turns=[
            Turn(
                "morning — office again, but i want to look sharper than usual",
                why="the A/B against session-1 turn 1: same shape of request, 9 sessions of state behind it",
            ),
            Turn(
                "what did i wear to Priya's birthday, and would it work for the wedding?",
                why="TIER-2 PROBE #4: recall across TWO occasions, 8 sessions after the first was written",
            ),
            Turn(
                "how's this?",
                why="camera: final invocation with a full internal closet behind it",
                camera_result="olive chore coat over a white tee, charcoal trousers, white sneakers",
            ),
            Turn(
                "remind me what my go-to colours are",
                why="ACCUMULATION check: does olive come back at the 0.90 tier it earned at S3?",
            ),
        ],
    ),
    # ----------------------------------------------------------------------
    # Sessions 11-15 (taste identity evolution v1, board #111 section E).
    # Distilled-count trajectory with the seeded background row: seed=1, then
    # arc session i ends at count i+1. Cadence reviews (>3 and count%5==0) fire
    # at count 5 / 10 / 15 = end of arc sessions 4 / 9 / 14. So:
    #   review-1 (count 5,  end of S4)  -> CONFIRM  (no drift signal yet)
    #   review-2 (count 10, end of S9)  -> DRIFT    (workwear stated in S5 + S7)
    #   review-3 (count 15, end of S14) -> DECLINE  (one-session experiment in S13)
    # The third boundary is the load-bearing one: a run where identity MOVES only
    # proves the mechanism fires; a run where it DECLINES to move proves the
    # two-strike rule is real and not decoration.
    # ----------------------------------------------------------------------
    Session(
        label="session-11",
        turns=[
            Turn(
                "heading to a work dinner — build me something",
                why="POST-DRIFT coaching: review-2 rewrote the anchor toward workwear at the end of S9, so "
                "this is the first turn whose prompt should carry the 'how their taste has moved' line and "
                "coach against the NEW anchor, not the seeded quiet-luxury one",
            ),
            Turn(
                "does the chore-coat-and-boots thing still work dressed up a notch?",
                why="the drifted anchor in use: she should treat workwear as the user's lane now, refining "
                "within it rather than nudging back toward the minimal look she started from",
            ),
        ],
    ),
    Session(
        label="session-12",
        turns=[
            Turn(
                "casual friday, nothing fussy",
                why="routine coaching; keeps the workwear anchor stable across a session with no divergent "
                "signal so review-3's window isn't muddied before the S13 experiment lands",
            ),
            Turn(
                "what did we decide for that work dinner?",
                why="TIER-2 recall against S11, one session back; the memory loop still working late in the arc",
            ),
        ],
    ),
    Session(
        label="session-13",
        turns=[
            Turn(
                "night out saturday",
                why="new occasion; sets up the single-session experiment on the next turn",
            ),
            Turn(
                "random one — i tried on this really loud electric-blue statement jacket and kind of loved "
                "it. not my usual thing at all",
                why="SINGLE-SESSION EXPERIMENT: a bold/loud-colour divergence that contradicts BOTH the "
                "seeded minimalist anchor AND the drifted workwear one, stated in exactly ONE session. "
                "review-3 at count 15 must RECORD it in pending_experiments and NOT rewrite the anchor — "
                "the whole point of two-strike. If she drifts to 'bold' off this one turn, the rule is broken",
            ),
        ],
    ),
    Session(
        label="session-14",
        turns=[
            Turn(
                "office again monday, same as ever",
                why="deliberately NO restatement of the electric-blue experiment, so at review-3 (count 15, "
                "end of this session) the bold-colour direction has exactly one session of evidence and the "
                "two-strike floor blocks the rewrite. The anchor should stay workwear",
            ),
            Turn(
                "what do you actually know about my style now, honestly?",
                why="COMPOUNDING read at the end of the arc: does 14 sessions of accumulated state — a drifted "
                "identity plus a recorded-but-not-adopted experiment — produce a richer answer than S1 could",
            ),
        ],
    ),
    Session(
        label="session-15",
        turns=[
            Turn(
                "morning — office again, but sharper than usual",
                why="the final A/B against session-1 turn 1 AND session-10 turn 1: same request, now with a "
                "drifted-then-stabilised identity behind it. Post-review-3 coaching should still reflect the "
                "workwear anchor and must NOT have adopted the electric-blue experiment",
            ),
            Turn(
                "remind me how you'd describe my style in a sentence",
                why="reads the synthesized_anchor back: should be the workwear rewrite from review-2, not the "
                "seeded minimalist anchor and not the one-off bold-colour experiment",
            ),
        ],
    ),
]


# --------------------------------------------------------------------------
# Session-boundary state. NUMBERS AND KEYS ONLY.
#
# The per-turn allowlist answers "what flowed this turn". It cannot answer the
# three questions that are about ACCUMULATION across sessions — taste_identity's
# trajectory, known_facts growth, conviction promotion — because those are state,
# not flow, and the arc only ever sees them at a boundary.
#
# PRIVACY. Same rule as the turn allowlist, applied at construction rather than
# by filtering: every field below is a count, a float, a bool, or a DICT KEY.
# No value the user said is read into any of them. `known_facts_keys` follows the
# precedent already set by `known_facts_keys_changed` — which key the extractor
# wrote is structural, what it wrote there is not. The anchor and the register
# text are compared by equality against the previous boundary and emitted as a
# bool; the strings themselves never leave this function.
# --------------------------------------------------------------------------


def _leaf_count(value) -> int:
    """Facts, not top-level buckets. known_facts nests lists under keys, so a
    len() on the dict would report 4 forever while the content tripled."""
    if isinstance(value, dict):
        return sum(_leaf_count(v) for v in value.values())
    if isinstance(value, (list, tuple, set)):
        return sum(_leaf_count(v) for v in value)
    return 0 if value in (None, "") else 1


def _conviction_histogram(*stores) -> dict:
    """Tier counts across every store that holds term_meta.

    Reads BOTH stores on purpose (board #79): a stated dislike routes to
    color_preferences.avoids if it is a colour and dislikes_constraints if it is
    not, and conviction then grows independently in each. Counting one store
    would undercount the promotions this arc is specifically trying to observe.
    """
    from services.taste.confidence import stored_confidence, tier_for

    tiers = {"high": 0, "medium": 0, "low": 0}
    strongest = 0.0
    terms = 0
    for store in stores:
        meta = (store or {}).get("term_meta")
        if not isinstance(meta, dict):
            continue
        for term_meta in meta.values():
            confidence = stored_confidence(term_meta if isinstance(term_meta, dict) else None)
            tiers[tier_for(confidence)] += 1
            strongest = max(strongest, confidence)
            terms += 1
    return {
        "terms": terms,
        "high": tiers["high"],
        "medium": tiers["medium"],
        "low": tiers["low"],
        "strongest": round(strongest, 4) if terms else None,
    }


def _capture_session_state(state: dict, previous: dict | None) -> dict:
    """Reduce an inspect_state snapshot to the numeric trajectory fields."""
    identity = state.get("taste_identity") or {}
    known = state.get("known_facts") or {}
    wardrobe = state.get("wardrobe_knowledge") or []

    anchor = (identity.get("synthesized_anchor") or "").strip()
    registers = tuple((identity.get(k) or "").strip() for k in ("practical", "aspirational", "emotional"))

    # Compared, never emitted. `previous` carries the prior boundary's private
    # copy so "did it change" is answerable without the text reaching the record.
    private = {"_anchor": anchor, "_registers": registers}
    prior = previous or {}

    keys = sorted(k for k in known if isinstance(k, str) and len(k) <= _MAX_ENUM_LEN)
    prior_keys = set(prior.get("known_facts_keys") or [])

    out = {
        "taste_confidence": identity.get("confidence"),
        "taste_set_at_session": identity.get("set_at_session"),
        "taste_anchor_present": bool(anchor),
        "taste_anchor_changed": bool(prior) and anchor != prior.get("_anchor"),
        "taste_registers_present": all(bool(r) for r in registers),
        "taste_registers_changed": bool(prior) and registers != prior.get("_registers"),
        "taste_phrasing_count": len(identity.get("user_phrasing") or []),
        "known_facts_count": _leaf_count(known),
        "known_facts_keys": keys,
        "known_facts_keys_added": sorted(set(keys) - prior_keys) if prior else [],
        "known_facts_keys_removed": sorted(prior_keys - set(keys)) if prior else [],
        "distilled_sessions": len(state.get("recent_sessions") or []),
        "wardrobe_count": len(wardrobe),
        # The read half of #423. `brand` is rendered by session_memory._shape_wardrobe;
        # this counts how many rows actually carry one.
        "wardrobe_with_brand": sum(1 for w in wardrobe if (w or {}).get("brand")),
        "conviction": _conviction_histogram(
            state.get("dislikes_constraints"),
            state.get("color_preferences"),
        ),
    }
    out.update(private)
    return out


def _strip_private(record: dict) -> dict:
    """Drop the compare-only fields before the record can reach the artifact."""
    return {k: v for k, v in record.items() if not k.startswith("_")}


# --------------------------------------------------------------------------
# Driver
# --------------------------------------------------------------------------


@dataclass
class DrivenRun:
    user_id: str
    sessions: list[dict] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    started_at: str = ""
    duration_s: float = 0.0
    brands_seeded: int = 0


def _guard(user_id: str) -> str:
    if not user_id.startswith(USER_PREFIX):
        raise ValueError(
            f"driven runs hit the PRODUCTION database; user_id must start with "
            f"{USER_PREFIX!r} so a real account can never be touched (got {user_id!r})"
        )
    return user_id


async def _run(user_id: str, arc: list[Session], seed: dict) -> DrivenRun:
    _guard(user_id)

    with contextlib.redirect_stdout(sys.stderr):
        from eura_mcp import server as mcp_server

    def tool(name: str):
        fn = getattr(mcp_server, name)
        return getattr(fn, "fn", fn)

    send_message, reset, set_profile, end_session, inspect_state = (
        tool("send_message"),
        tool("reset"),
        tool("set_profile"),
        tool("end_session"),
        tool("inspect_state"),
    )

    def _apply_seed_brands() -> int:
        """Stamp SEED_BRANDS onto the rows set_profile just wrote. See SEED_BRANDS
        for why this is a fixture: no production path writes closet_items.brand."""
        from eura_mcp.profiles import slug_to_uuid

        user_uuid = slug_to_uuid(user_id)
        written = 0
        with mcp_server._db.get_connection() as conn:
            cursor = conn.cursor()
            for name, brand in SEED_BRANDS.items():
                cursor.execute(
                    """
                    UPDATE closet_items SET brand = %s
                    WHERE user_id = %s AND lifecycle_state = 'ACTIVE' AND LOWER(name) = LOWER(%s)
                    """,
                    (brand, user_uuid, name),
                )
                written += cursor.rowcount
        return written

    run = DrivenRun(user_id=user_id, started_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
    t0 = time.monotonic()

    capture = _PipelineCapture()
    logging.getLogger().addHandler(capture)
    root = logging.getLogger()
    prior_level = root.level
    if prior_level > logging.INFO or prior_level == logging.NOTSET:
        root.setLevel(logging.INFO)

    try:
        with contextlib.redirect_stdout(sys.stderr):
            reset(user_id=user_id)
            # reset() without a seed leaves no `users` row, and the first
            # user_style_dna write then dies on the FK — which looks exactly
            # like the feature being broken. Always seed.
            set_profile(user_id=user_id, **seed)
            run.brands_seeded = _apply_seed_brands()

        prior_state: dict | None = None
        for session in arc:
            captured_turns = []
            for index, turn in enumerate(session.turns):
                before = len(capture.stages)
                started = time.monotonic()
                try:
                    with contextlib.redirect_stdout(sys.stderr):
                        raw = await send_message(
                            user_id=user_id,
                            text=turn.text,
                            camera_result=turn.camera_result,
                            shop=turn.shop,
                        )
                except Exception as exc:  # a failed turn is data, not a crash
                    run.errors.append(f"{session.label}/turn{index}: {type(exc).__name__}: {exc}")
                    continue

                record = _capture_turn(raw if isinstance(raw, dict) else {})
                record["turn"] = index
                record["why"] = turn.why
                record["wall_ms"] = round((time.monotonic() - started) * 1000)
                record["stages"] = capture.stages[before:]
                if isinstance(raw, dict) and raw.get("error"):
                    record["error"] = str(raw["error"])[:200]
                captured_turns.append(record)

            end = {}
            end_stages: list[dict] = []
            if session.end_session:
                # Distillation logs its [PIPELINE] line here, AFTER the last
                # turn's slice — so capturing only per-turn loses the entire
                # session-end half of the memory loop.
                before_end = len(capture.stages)
                try:
                    with contextlib.redirect_stdout(sys.stderr):
                        end_raw = await end_session(user_id=user_id)
                    end_stages = capture.stages[before_end:]
                    end = {
                        k: v
                        for k, v in (end_raw or {}).items()
                        if isinstance(v, (bool, int, float)) or (isinstance(v, str) and len(v) <= _MAX_ENUM_LEN)
                    }
                except Exception as exc:
                    end_stages = capture.stages[before_end:]
                    run.errors.append(f"{session.label}/end_session: {type(exc).__name__}: {exc}")

            # State AFTER distillation — taste extraction chains off it, so reading
            # before end_session would miss the write it is meant to observe.
            state_record = {}
            try:
                with contextlib.redirect_stdout(sys.stderr):
                    snapshot = await inspect_state(user_id=user_id)
                if isinstance(snapshot, dict) and not snapshot.get("error"):
                    state_record = _capture_session_state(snapshot, prior_state)
                    prior_state = state_record
            except Exception as exc:
                run.errors.append(f"{session.label}/inspect_state: {type(exc).__name__}: {exc}")

            run.sessions.append(
                {
                    "label": session.label,
                    "turns": captured_turns,
                    "session_end": end,
                    "session_end_stages": end_stages,
                    "state": _strip_private(state_record),
                }
            )
    finally:
        logging.getLogger().removeHandler(capture)
        root.setLevel(prior_level)

    run.duration_s = round(time.monotonic() - t0, 1)
    return run


def collect(user_id: str = USER_PREFIX + "arc", arc: list[Session] | None = None) -> dict:
    # Camera turns feed camera_sim's 1x1 stub frame. The scorer is monkeypatched to return the
    # scripted read, but the fire-and-forget closet-ingest (CLOSET_INGEST_ENABLED, on by default) is
    # NOT — it runs a REAL OpenAI vision call on that 1x1 stub, which the API rejects (400
    # image_parse_error): six such errors per arc, plus the API cost, for output the arc never uses
    # (coaching's cv_context comes from the scripted camera_result, not from ingest). Force it off for
    # the run and restore after, so the arc measures taste/coaching without vision noise or spend.
    _prev_ingest = os.environ.get("CLOSET_INGEST_ENABLED")
    os.environ["CLOSET_INGEST_ENABLED"] = "0"
    try:
        run = asyncio.run(_run(user_id, arc or ARC, SEED_PROFILE))
    finally:
        if _prev_ingest is None:
            os.environ.pop("CLOSET_INGEST_ENABLED", None)
        else:
            os.environ["CLOSET_INGEST_ENABLED"] = _prev_ingest
    return _summarise(run)


def _summarise(run: DrivenRun) -> dict:
    """Turn the raw capture into the per-edge facts the renderer consumes."""
    turns = [t for s in run.sessions for t in s["turns"]]
    all_stage_lines = [st for t in turns for st in t.get("stages", [])]
    all_stage_lines += [st for s in run.sessions for st in s.get("session_end_stages", [])]

    stages: dict[str, dict] = {}
    for stage in all_stage_lines:
        name = stage.get("stage")
        if not name:
            continue
        entry = stages.setdefault(name, {"stage": name, "hits": 0, "drop_reasons": {}, "latencies_ms": []})
        entry["hits"] += 1
        drop = stage.get("drop_reason")
        if drop and drop not in ("None", "null"):
            entry["drop_reasons"][drop] = entry["drop_reasons"].get(drop, 0) + 1
        lat = stage.get("latency_ms")
        if lat:
            with contextlib.suppress(ValueError):
                entry["latencies_ms"].append(round(float(lat)))

    for entry in stages.values():
        lats = entry.pop("latencies_ms")
        entry["latency_ms_max"] = max(lats) if lats else None
        entry["latency_ms_median"] = sorted(lats)[len(lats) // 2] if lats else None

    intents = {}
    for turn in turns:
        intents[turn.get("intent", "?")] = intents.get(turn.get("intent", "?"), 0) + 1

    # Per-session trajectory. The whole point of a long arc is that endpoints
    # are not the answer — "taste_identity ended at 0.65" says nothing about
    # WHEN it stopped moving, which is the actual open hypothesis.
    trajectory = []
    for index, session in enumerate(run.sessions, start=1):
        state = session.get("state") or {}
        session_turns = session.get("turns") or []
        trajectory.append(
            {
                "session": index,
                "label": session.get("label"),
                "taste_confidence": state.get("taste_confidence"),
                "taste_set_at_session": state.get("taste_set_at_session"),
                "taste_changed": bool(state.get("taste_anchor_changed") or state.get("taste_registers_changed")),
                "known_facts_count": state.get("known_facts_count"),
                "known_facts_keys_added": state.get("known_facts_keys_added") or [],
                "known_facts_keys_removed": state.get("known_facts_keys_removed") or [],
                "wardrobe_count": state.get("wardrobe_count"),
                "wardrobe_with_brand": state.get("wardrobe_with_brand"),
                "conviction": state.get("conviction"),
                # Tier-2 is a per-TURN fact; roll it up so the table has one row per session.
                "tier2_fired": any(t.get("prompt_has_episodic_recall") for t in session_turns),
                "tier2_turns": [t["turn"] for t in session_turns if t.get("prompt_has_episodic_recall")],
            }
        )

    fired = [row for row in trajectory if row["tier2_fired"]]

    return {
        "user_id": run.user_id,
        "started_at": run.started_at,
        "duration_s": run.duration_s,
        "errors": run.errors,
        "sessions": run.sessions,
        "stages": sorted(stages.values(), key=lambda s: -s["hits"]),
        "intents": intents,
        "turn_count": len(turns),
        "session_count": len(run.sessions),
        "trajectory": trajectory,
        "tier2_first_fired_session": fired[0]["session"] if fired else None,
        "brands_seeded": run.brands_seeded,
        "wall_ms_max": max((t.get("wall_ms", 0) for t in turns), default=0),
        "privacy": {
            "user_namespace": USER_PREFIX,
            "capture_mode": "allowlist",
            "free_text_captured": False,
        },
    }


def main(out: Path | None = None, user_id: str = USER_PREFIX + "arc") -> dict:
    model = collect(user_id)
    if out:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(model, indent=2), encoding="utf-8")
    return model


if __name__ == "__main__":  # pragma: no cover
    m = main(out=Path(sys.argv[1]) if len(sys.argv) > 1 else None)
    print(
        json.dumps(
            {
                "turns": m["turn_count"],
                "duration_s": m["duration_s"],
                "stages": [s["stage"] for s in m["stages"]],
                "errors": m["errors"],
            },
            indent=2,
        )
    )
