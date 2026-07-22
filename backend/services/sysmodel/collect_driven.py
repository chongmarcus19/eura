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
    "taste_identity": {
        "summary": "quiet-luxury leaning minimalist, workwear-adjacent",
        "confidence": 0.6,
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
    "owns": ["navy overshirt", "black tee", "straight-leg jeans", "white sneakers"],
    "occasion": "dinner",
}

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
                why="memory: in-session dislike extraction -> avoid path -> conviction tier",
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
                why="memory: POSITIVE preference path — the conviction asymmetry's other half",
            ),
        ],
    ),
    Session(
        label="session-2",
        turns=[
            Turn(
                "morning — i have a work thing on friday, something smarter?",
                why="memory loop closes: Tier-1 recall of session 1's distilled row",
            ),
            Turn(
                "remind me what you thought of Aime Leon Dore?",
                why="knowledge: WARM Tavily cache — the same entity that missed cold",
            ),
            Turn(
                "where could i buy a decent navy overshirt?",
                why="mart INTERFACE: coaching -> shop_for_item handoff (boundary only)",
                shop="on",
            ),
        ],
    ),
]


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

    send_message, reset, set_profile, end_session = (
        tool("send_message"),
        tool("reset"),
        tool("set_profile"),
        tool("end_session"),
    )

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

            run.sessions.append(
                {
                    "label": session.label,
                    "turns": captured_turns,
                    "session_end": end,
                    "session_end_stages": end_stages,
                }
            )
    finally:
        logging.getLogger().removeHandler(capture)
        root.setLevel(prior_level)

    run.duration_s = round(time.monotonic() - t0, 1)
    return run


def collect(user_id: str = USER_PREFIX + "arc", arc: list[Session] | None = None) -> dict:
    run = asyncio.run(_run(user_id, arc or ARC, SEED_PROFILE))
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

    return {
        "user_id": run.user_id,
        "started_at": run.started_at,
        "duration_s": run.duration_s,
        "errors": run.errors,
        "sessions": run.sessions,
        "stages": sorted(stages.values(), key=lambda s: -s["hits"]),
        "intents": intents,
        "turn_count": len(turns),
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
