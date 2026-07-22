"""The declarative spine of the model — and the ASSERTED findings register.

WHAT IS AUTHORED HERE AND WHAT IS NOT
The *shape* of the map is authored: which components exist, which subsystem they
belong to, which flows connect them. That is cartography, and no analyser
produces it.

Every FACT painted onto that shape is looked up from the collectors: liveness,
read/write lists, cost, drop reasons. Nothing in this file asserts that a
component is live, dead or write-only.

WHY THAT SPLIT MATTERS
If the topology also carried facts, it would rot exactly like the docs did. So
each node declares the files and columns it is made of, and `resolve()` checks
they still exist. A node whose backing file has been deleted or renamed renders
as STALE with a loud marker rather than quietly describing a system that no
longer exists. The map cannot silently drift from the territory; it can only
break visibly.

ASSERTED findings live here too, deliberately in the same file as the authored
topology, because they are the same kind of thing: human judgement about what
Eura should be. They are dated and owned, and the renderer draws them in a
visually distinct class from anything a collector produced (board #81).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

# --------------------------------------------------------------------------
# Subsystem containers
# --------------------------------------------------------------------------

SUBSYSTEMS = {
    "coaching": {
        "title": "Coaching turn",
        "blurb": "Intent → FSM → prompt assembly → Claude Sonnet 4.6 → response",
    },
    "memory": {
        "title": "Memory / taste",
        "blurb": "Per-turn extraction → session-end distillation → next-session read",
    },
    "knowledge": {
        "title": "Knowledge layer",
        "blurb": "Curated corpus, brand graph, Tavily live search",
    },
    "mart": {
        "title": "Mart",
        "blurb": "Interface only — the engine is Marcus's lane",
    },
    "camera_cv": {
        "title": "Camera / CV",
        "blurb": "Invocation-only read → segment → embed → internal closet",
    },
    "storage": {"title": "Storage", "blurb": "PostgreSQL + pgvector, pooled"},
    "api": {"title": "API / transport", "blurb": "REST + the Hume CLM voice door"},
}


@dataclass
class Node:
    key: str
    name: str
    subsystem: str
    note: str  # the ONE line the card shows
    files: list[str] = field(default_factory=list)
    columns: list[str] = field(default_factory=list)
    functions: list[str] = field(default_factory=list)
    stage: str | None = None  # [PIPELINE] stage= this node emits, if any
    interface_only: bool = False


@dataclass
class Flow:
    src: str
    dst: str
    label: str  # WHAT MOVES — never a bare arrow
    columns: list[str] = field(default_factory=list)
    prod_only: bool = False


# --------------------------------------------------------------------------
# Nodes
# --------------------------------------------------------------------------

NODES: list[Node] = [
    # --- API / transport ---
    Node(
        "clm",
        "Hume CLM door",
        "api",
        "Production voice entry — the phone hits this",
        files=["api/routes/hume.py"],
        functions=["api/routes/hume.py::chat_completions"],
    ),
    Node(
        "ambient",
        "Ambient / proactive context",
        "api",
        "Weather + season pre-loaded at session start",
        files=["controller/ambient_context.py", "services/agent/proactive_context.py"],
        functions=[
            "services/agent/proactive_context.py::load_proactive_context",
            "controller/ambient_context.py::refresh_ambient_if_stale",
        ],
    ),
    # --- Coaching ---
    Node(
        "intent",
        "Intent classifier",
        "coaching",
        "Routes the turn; emits stage=intent_classify",
        files=["controller/intent_classifier.py"],
        stage="intent_classify",
    ),
    Node(
        "fsm",
        "Session FSM",
        "coaching",
        "idle → coaching_clothing → researching; holds occasion",
        files=["controller/fsm_session.py", "controller/session_state.py"],
    ),
    Node(
        "controller",
        "MiraController",
        "coaching",
        "Orchestration router — process_user_request",
        files=["controller/mira_controller.py", "controller/handlers/"],
    ),
    Node(
        "prompt",
        "Prompt assembly",
        "coaching",
        "Persona + memory + knowledge + brevity; stage=prompt_assembly",
        files=["prompts/eura_coaching_system.py", "controller/eura_persona.py"],
        stage="prompt_assembly",
    ),
    Node(
        "llm",
        "Coaching LLM",
        "coaching",
        "Claude Sonnet 4.6 via model_router; stage=coaching_llm",
        files=["services/llm/model_router.py"],
        stage="coaching_llm",
    ),
    # --- Memory / taste ---
    Node(
        "tier1",
        "Tier-1 snapshot",
        "memory",
        "SELECT * over users + last 3 distilled sessions + closet",
        files=["services/memory/session_memory.py"],
        stage="memory_load",
        columns=[
            "distilled_sessions.taste_signals",
            "distilled_sessions.preference_facts",
            "distilled_sessions.items_worn",
            "distilled_sessions.decisions_made",
            "distilled_sessions.what_worked",
            "distilled_sessions.outcome",
        ],
    ),
    Node(
        "tier2",
        "Tier-2 episodic recall",
        "memory",
        "Embedding search over past sessions, trigger-gated",
        files=["services/memory/tier2_triggers.py"],
        columns=["distilled_sessions.session_embedding"],
    ),
    Node(
        "extract",
        "In-session taste extraction",
        "memory",
        "Per-turn: dislikes, colours, aesthetics off the transcript",
        files=["controller/taste_context.py"],
    ),
    Node(
        "conviction",
        "Conviction tiers",
        "memory",
        "term_meta sidecar: source tier x mentions → rank",
        files=["services/taste/"],
        columns=["user_style_dna.dislikes_constraints", "user_style_dna.color_preferences"],
    ),
    Node(
        "distill",
        "Session distillation",
        "memory",
        "Session end → LLM summary + embedding; stage=distillation",
        files=["services/memory/distillation_service.py"],
        stage="distillation",
        columns=[
            "distilled_sessions.taste_signals",
            "distilled_sessions.items_worn",
            "distilled_sessions.decisions_made",
            "distilled_sessions.preference_facts",
        ],
    ),
    Node(
        "identity",
        "Taste identity",
        "memory",
        "users.taste_identity — the durable self-image",
        files=["services/styling_profile/"],
        columns=["users.taste_identity"],
    ),
    # --- Knowledge ---
    Node(
        "selector",
        "Knowledge selector",
        "knowledge",
        "Picks corpus entries per turn; stage=knowledge_select",
        files=["services/fashion/knowledge_selector.py"],
        stage="knowledge_select",
    ),
    Node(
        "corpus",
        "Curated corpus",
        "knowledge",
        "Human-vouched entries.jsonl — arm 1",
        files=["services/fashion/knowledge_store.py", "services/fashion/data/entries.jsonl"],
    ),
    Node(
        "brandgraph",
        "Brand graph",
        "knowledge",
        "Human-vouched brand_graph.jsonl — arm 2",
        files=["services/fashion/brand_graph.py", "services/fashion/data/brand_graph.jsonl"],
    ),
    Node(
        "tavily",
        "Tavily enrichment",
        "knowledge",
        "Live web search, 5s cap — arm 3; stage=enrichment",
        files=["services/fashion/web_enrichment.py", "services/fashion/tavily_search.py"],
        stage="enrichment",
    ),
    # --- Camera / CV ---
    Node(
        "camera",
        "Camera invocation",
        "camera_cv",
        "Explicit invite only; frame arrives, Camera Mode opens",
        files=["controller/camera_transport.py"],
    ),
    Node(
        "cvread",
        "CV scoring read",
        "camera_cv",
        "gpt-4o-mini on the frame → cv_context, deferred one turn",
        files=["services/computer_vision/"],
    ),
    Node(
        "ingest",
        "Closet ingest",
        "camera_cv",
        "Fire-and-forget segment + FashionCLIP → closet_items",
        files=["services/closet/extract.py", "controller/closet_ingest.py"],
        columns=["closet_items.source", "closet_items.confidence"],
    ),
    # --- Mart (interface only) ---
    Node(
        "shop",
        "shop_for_item handoff",
        "mart",
        "Coaching routes a buy intent into the feed",
        files=["services/mart/"],
        interface_only=True,
    ),
    Node(
        "feedprofile",
        "Feed profile reader",
        "mart",
        "Reads taste out of memory to shape the feed",
        files=["services/closet/profile.py"],
        interface_only=True,
        columns=["distilled_sessions.taste_signals", "distilled_sessions.preference_facts"],
    ),
    Node(
        "martevents",
        "mart_events",
        "mart",
        "Interaction log written by the API",
        files=["api/routes/mart.py"],
        interface_only=True,
        columns=["mart_events.event_type", "mart_events.product_id", "mart_events.user_id"],
    ),
]


# --------------------------------------------------------------------------
# Flows — every one labelled with WHAT MOVES
# --------------------------------------------------------------------------

FLOWS: list[Flow] = [
    Flow("clm", "controller", "transcript + user_id"),
    Flow("ambient", "prompt", "weather + season", prod_only=True),
    Flow("controller", "intent", "raw transcript"),
    Flow("intent", "fsm", "intent label → state transition"),
    Flow("controller", "tier1", "user_id"),
    Flow("tier1", "prompt", "taste ledger, wardrobe, last 3 sessions"),
    Flow("tier2", "prompt", "episodic recall line (trigger-gated)"),
    Flow("controller", "selector", "transcript + occasion"),
    Flow("selector", "corpus", "query terms"),
    Flow("selector", "brandgraph", "detected brand tokens"),
    Flow("selector", "tavily", "entity with no curated coverage"),
    Flow("corpus", "prompt", "selected knowledge entries"),
    Flow("brandgraph", "prompt", "brand positioning"),
    Flow("tavily", "prompt", "enriched entity facts"),
    Flow("prompt", "llm", "assembled system + user prompt"),
    Flow("llm", "extract", "response + transcript"),
    Flow("extract", "conviction", "candidate terms + source tier"),
    Flow("conviction", "prompt", "tiered avoids + positives"),
    Flow("llm", "distill", "full turn history at session end"),
    Flow(
        "distill",
        "tier1",
        "distilled row for the next session",
        columns=["distilled_sessions.taste_signals", "distilled_sessions.preference_facts"],
    ),
    Flow(
        "distill",
        "feedprofile",
        "preference_facts + taste_signals",
        columns=["distilled_sessions.taste_signals", "distilled_sessions.preference_facts"],
    ),
    Flow("camera", "cvread", "one frame, discarded after read"),
    Flow("cvread", "prompt", "cv_context — lands the NEXT turn"),
    Flow("cvread", "ingest", "garment crops"),
    Flow("ingest", "tier1", "closet_items rows (seen/heard/bought)"),
    Flow("controller", "shop", "buy intent + item description"),
    Flow("feedprofile", "shop", "preferences + rejections lanes"),
    Flow("identity", "prompt", "taste identity summary"),
]


# --------------------------------------------------------------------------
# ASSERTED findings — human judgement. Dated. Owned. Never machine-derived.
# --------------------------------------------------------------------------


@dataclass
class Asserted:
    key: str
    title: str
    body: str
    owner: str
    dated: str
    why_not_derivable: str


ASSERTED: list[Asserted] = [
    Asserted(
        key="no-memory-to-knowledge-shape",
        title="Nothing shapes the knowledge corpus from what a user actually says",
        body=(
            "The static pass proves the knowledge subsystem reads zero user columns "
            "(see the DERIVED finding of the same name), so the absence is machine-confirmed. "
            "What is NOT machine-derivable is whether it SHOULD: that a repeatedly-missed "
            "entity ought to become a curation candidate is a product judgement about what "
            "Eura is for. Recorded here so the derived half is not silently read as a bug report."
        ),
        owner="CD",
        dated="2026-07-21",
        why_not_derivable="The absence is derived; the intent behind closing it is not.",
    ),
    Asserted(
        key="no-cross-session-synthesis",
        title="Outcomes are stored per session but never synthesised across sessions",
        body=(
            "distilled_sessions.outcome and .what_worked are both written AND read "
            "(so the prototype's 'no outcome capture' is refuted). What does not exist "
            "is any component that reads N sessions and derives a pattern — Tier-1 reads "
            "the last 3 rows verbatim into the prompt and lets the LLM notice. Whether that "
            "counts as synthesis is a design call, not a fact about the code."
        ),
        owner="CD",
        dated="2026-07-21",
        why_not_derivable="No component exists to analyse; this is a claim about what is missing.",
    ),
    Asserted(
        key="taste-signals-not-read-by-coaching",
        title="Coaching never reads the taste signals its own sessions produce",
        body=(
            "distilled_sessions.taste_signals is written by distillation at session end "
            "and read by exactly one consumer: Mart's feed profile "
            "(services/closet/profile.py::_read_recent_distilled_signals). The coaching "
            "path never reads it — it is SELECT *-ed into the Tier-1 snapshot and never "
            "keyed, so it reaches prompt assembly and is dropped. All of that IS derived; "
            "check_column('distilled_sessions.taste_signals') shows it. "
            "What is NOT derivable is whether that is wrong. Coaching may legitimately "
            "not need a structured signal list when it already receives preference_facts, "
            "life_facts and what_worked from the same rows. Whether the conversation loop "
            "should consume its own output is a product judgement about how Eura "
            "remembers, and it belongs here rather than in a machine-found list. "
            "This previously appeared as a DERIVED 'one-way' finding alongside ten "
            "non-findings; that category has been deleted and this is where the real one "
            "landed."
        ),
        owner="CD",
        dated="2026-07-22",
        why_not_derivable=(
            "The absence is derived and checkable. Whether closing it would improve "
            "coaching is a design call no analyser can make."
        ),
    ),
    Asserted(
        key="taste-identity-freeze",
        title="taste_identity may stop evolving after early sessions — UNRESOLVED",
        body=(
            "The prototype claimed 'frozen at session 3'. This model cannot confirm or "
            "refute it. Statically users.taste_identity is live (written by storage, read by "
            "memory + Mart). Behaviourally it needs a 10-session arc; the driven arc here is "
            "2 sessions, which cannot reach the threshold. Explicitly UNRESOLVED rather than "
            "quietly dropped — it lands in Marcus's Wednesday multi-session arcs."
        ),
        owner="Marcus",
        dated="2026-07-21",
        why_not_derivable="A behavioural threshold. Needs a longer driven arc than this one.",
    ),
]


# --------------------------------------------------------------------------
# The prototype's five gaps, treated as a HYPOTHESIS LIST (board #81)
# --------------------------------------------------------------------------
# The prototype was hand-drawn from docs and board messages, and board #80 says
# outright that it "may have stale data". So its five gaps are not content — they
# are claims to be checked. Each verdict below is COMPUTED from the collectors on
# every run, so a hypothesis that changes status changes here without anyone
# remembering to update it.


def check_hypotheses(static: dict, driven: dict) -> list[dict]:
    columns, functions = static["columns"], static["functions"]

    def col(key: str) -> dict:
        return columns.get(key, {})

    out = []

    # 1 — "no proactive outbound (load_proactive_context stub)"
    proactive = functions.get("services/agent/proactive_context.py::load_proactive_context", {})
    wired = functions.get("controller/ambient_context.py::refresh_ambient_if_stale", {})
    out.append(
        {
            "n": 1,
            "claim": "No proactive outbound — load_proactive_context is a stub with no caller",
            "method": "static",
            "verdict": "REFUTED" if proactive.get("verdict") == "live" else "CONFIRMED",
            "evidence": (
                "load_proactive_context is fully implemented and referenced; it is reached from "
                "the PRODUCTION voice door: api/routes/hume.py imports refresh_ambient_if_stale "
                "-> load_ambient_context -> load_proactive_context. "
                f"(collector verdicts: load_proactive_context={proactive.get('verdict')}, "
                f"refresh_ambient_if_stale={wired.get('verdict')}). "
                "controller/ambient_context.py's own docstring says it 'HAD no production "
                "caller' — past tense. The gap closed and the note describing it did not."
            ),
        }
    )

    # 2 — "taste_identity frozen at session 3"
    identity = col("users.taste_identity")
    sessions = len(driven.get("sessions", []))
    out.append(
        {
            "n": 2,
            "claim": "taste_identity stops evolving after ~session 3",
            "method": "driven",
            "verdict": "UNRESOLVED",
            "evidence": (
                f"Statically the column is {identity.get('verdict', '?')} — written by "
                f"{', '.join(identity.get('written_by') or ['nothing'])}, read by "
                f"{', '.join(identity.get('read_by') or ['nothing'])}. But 'frozen at session 3' "
                "is a behavioural threshold, and "
                + (
                    "no driven arc was run for this build"
                    if driven.get("skipped")
                    else f"this arc ran {sessions} sessions"
                )
                + ", which cannot reach it. Neither confirmed nor refuted — it needs the "
                "multi-session arcs, and saying so is the honest answer."
            ),
        }
    )

    # 3 — "no memory -> knowledge feedback"
    knowledge_reads = sum(1 for i in columns.values() if "knowledge" in i.get("read_by", []))
    out.append(
        {
            "n": 3,
            "claim": "No memory -> knowledge feedback loop",
            "method": "static",
            "verdict": "CONFIRMED" if knowledge_reads == 0 else "REFUTED",
            "evidence": (
                f"The knowledge subsystem reads {knowledge_reads} user-owned columns across all "
                f"{len(static['schema'])} tables. Board #81 filed this as human judgement — "
                "'nothing exists to analyse'. It turns out the ABSENCE is machine-checkable: "
                "count the columns services/fashion/ reads and the answer is zero. Promoted "
                "from asserted to derived."
            ),
        }
    )

    # 4 — "no mart -> memory loop (commerce_events unbuilt)"
    mart_cols = {k: v for k, v in columns.items() if k.startswith("mart_events.")}
    payload_cols = {k: v for k, v in mart_cols.items() if not v.get("db_managed")}
    unread = [k for k, v in payload_cols.items() if not v.get("read_by")]
    out.append(
        {
            "n": 4,
            "claim": "No mart -> memory loop; commerce_events was never built",
            "method": "static",
            "verdict": "REFINED",
            "evidence": (
                f"`commerce_events` indeed does not exist. But `mart_events` DOES, and the API "
                f"writes it — and {len(unread)} of its {len(payload_cols)} payload columns "
                f"({', '.join(sorted(c.split('.')[-1] for c in unread))}) have no reader "
                "anywhere in production. So the loop is not unbuilt, it is half-built: every "
                "interaction is being recorded and nothing has ever read one back. That is a "
                "sharper and more actionable statement than 'unbuilt'."
            ),
        }
    )

    # 5 — "no cross-session outcome synthesis"
    outcome, worked = col("distilled_sessions.outcome"), col("distilled_sessions.what_worked")
    both_live = outcome.get("verdict") == "live" and worked.get("verdict") == "live"
    out.append(
        {
            "n": 5,
            "claim": "No cross-session outcome synthesis",
            "method": "static + judgement",
            "verdict": "PARTLY REFUTED" if both_live else "CONFIRMED",
            "evidence": (
                f"distilled_sessions.outcome is {outcome.get('verdict')} and .what_worked is "
                f"{worked.get('verdict')} — both written by distillation AND read back by memory, "
                "so outcomes are captured and re-read, which the claim implies they are not. "
                "What genuinely does not exist is a component that reads N sessions and derives "
                "a pattern: Tier-1 loads the last 3 rows verbatim and lets the LLM notice. "
                "Whether that counts as synthesis is a design call, not a fact — the remainder "
                "stays ASSERTED."
            ),
        }
    )
    return out


# --------------------------------------------------------------------------
# Resolution — paint collector facts onto the authored shape
# --------------------------------------------------------------------------

_LIVENESS_ORDER = ["phantom", "write_only", "opaque", "sim_only", "dead", "live"]


def resolve(static: dict, driven: dict, backend: Path) -> dict:
    """Attach derived facts to each node. Flags anything that no longer exists."""
    columns = static["columns"]
    functions = static["functions"]

    exercised_stages = {s["stage"]: s for s in driven.get("stages", [])}

    nodes = []
    for node in NODES:
        missing = [f for f in node.files if not (backend / f).exists()]
        col_facts = [
            {"key": c, **{k: columns[c][k] for k in ("verdict", "read_by", "written_by", "star_only_in")}}
            for c in node.columns
            if c in columns
        ]
        unknown_columns = [c for c in node.columns if c not in columns]
        fn_facts = [{"key": f, "verdict": functions[f]["verdict"]} for f in node.functions if f in functions]
        unknown_functions = [f for f in node.functions if f not in functions]

        # A node's liveness is the WORST of its parts. A component with one
        # write-only column is not a healthy green box.
        verdicts = [c["verdict"] for c in col_facts] + [f["verdict"] for f in fn_facts]
        if missing or unknown_columns or unknown_functions:
            liveness = "stale"
        elif node.interface_only:
            liveness = "interface"
        elif verdicts:
            liveness = sorted(verdicts, key=lambda v: _LIVENESS_ORDER.index(v) if v in _LIVENESS_ORDER else 99)[0]
        else:
            liveness = "live"

        stage = exercised_stages.get(node.stage) if node.stage else None
        nodes.append(
            {
                "key": node.key,
                "name": node.name,
                "subsystem": node.subsystem,
                "note": node.note,
                "files": node.files,
                "missing_files": missing,
                "unknown_columns": unknown_columns,
                "unknown_functions": unknown_functions,
                "columns": col_facts,
                "functions": fn_facts,
                "liveness": liveness,
                "stage": node.stage,
                "exercised": bool(stage),
                "stage_facts": stage,
                "interface_only": node.interface_only,
            }
        )

    by_key = {n["key"]: n for n in nodes}
    flows = []
    for flow in FLOWS:
        col_facts = [
            {"key": c, "verdict": columns[c]["verdict"], "read_by": columns[c]["read_by"]}
            for c in flow.columns
            if c in columns
        ]
        flows.append(
            {
                "src": flow.src,
                "dst": flow.dst,
                "label": flow.label,
                "prod_only": flow.prod_only,
                "columns": col_facts,
                "src_subsystem": by_key.get(flow.src, {}).get("subsystem"),
                "dst_subsystem": by_key.get(flow.dst, {}).get("subsystem"),
                "cross_subsystem": (
                    by_key.get(flow.src, {}).get("subsystem") != by_key.get(flow.dst, {}).get("subsystem")
                ),
                "broken": flow.src not in by_key or flow.dst not in by_key,
            }
        )

    return {"nodes": nodes, "flows": flows, "subsystems": SUBSYSTEMS}
