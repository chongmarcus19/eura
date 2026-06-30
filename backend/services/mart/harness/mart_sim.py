"""Mart Delta Simulator — the mart's build-loop: feed evolution over weeks.

The coaching build-loop tests COACHING; this tests the MART. It drives ONE `Mart`
object through a SCRIPTED week-by-week interaction sequence and measures how the feed
EVOLVES — v0 -> v1 -> v2 ... -> per-week deltas + convergence metrics. It answers the
question a single regen can't: does the feed CONVERGE on the user's taste as they shape
it, or THRASH? (board #151, scope `planning/MART_DELTA_SIM_SCOPE.md`; CD #210/#211.)

CADENCE (CD #212): each "week" is a DROP. Within a week the scripted interactions
ACCUMULATE (feedback + gestures, regen_now=False); at week-end ONE `commit_drop` rebuilds
the feed and yields that week's delta. Clean week boundaries — exactly the cadence the
dirty-flag fix gives us. NO-REPEAT drops: a `shown` set carries across weeks so each drop
surfaces NEW items (the saved collection persists separately, never re-shown).

COST: the core is SEAM-INJECTABLE — inject fake search/completers and it runs fully
offline at zero cost (every unit test does). A real persona run costs SerpAPI + LLM per
DISTINCT query; the MCP tool wraps the real seams in `frozen.recording_*` so repeats
across weeks are free, and can replay a recorded run for a zero-cost sweep. The simulator
NEVER renders images in this core — it returns structured data + a JSONL log; the cheap
CD text digest and the human browser timeline are rendering layers on top.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from services.mart.harness.mart import Mart

# An interaction is one of:
#   {"feedback": "less streetwear, more old-money"}   typed feedback (accumulates)
#   {"signal": "positive"|"negative"|"interest", "card_index": 2}   gesture on a feed position
#   {"signal": "negative", "card": "Filson"}          gesture on a literal brand/title ref
# A WEEK is a list of interactions; a SCRIPT is a list of weeks (drop at each week-end).
Week = list  # list[dict[str, Any]]

# A generic taste-pivot script: type a direction, then shape with gestures. Uses card_index
# (robust to dynamic feed contents) so the same script runs against any persona.
DEFAULT_SCRIPT: list[Week] = [
    [{"feedback": "less streetwear, more old-money"}],
    [{"signal": "negative", "card_index": 2}],
    [{"signal": "positive", "card_index": 0}],
    [{"signal": "interest", "card_index": 3}, {"feedback": "more earth tones"}],
]


def _item_id(e: dict[str, Any]) -> tuple[str, str]:
    return ((e.get("title") or "").strip().lower(), (e.get("source") or "").strip().lower())


def _shown_ids(feed: dict[str, Any] | None) -> set[tuple[str, str]]:
    """Standalone-item identities in a feed (for the no-repeat `shown` set). Looks rotate
    on taste and aren't excluded; their internal products would, but v1 tracks loose pieces."""
    return {_item_id(e) for e in (feed or {}).get("feed", []) or [] if e.get("type") != "look"}


def _ref_for_action(feed: dict[str, Any] | None, action: dict[str, Any]) -> Any:
    """The card a gesture targets: an explicit `card` literal, else the feed entry at
    `card_index` (wrapped), resolved to a look_id / title / brand the Mart can match."""
    if action.get("card"):
        return action["card"]
    entries = (feed or {}).get("feed", []) or []
    if not entries:
        return ""
    e = entries[action.get("card_index", 0) % len(entries)]
    return e.get("look_id") or e.get("title") or e.get("brand") or ""


async def _apply_action(mart: Mart, action: dict[str, Any], current_feed: dict[str, Any] | None) -> None:
    """Apply ONE scripted interaction, ACCUMULATING it (regen_now=False) so the week-end
    drop folds everything in at once — the cadence the simulator measures on."""
    if "feedback" in action:
        await mart.apply_feedback(str(action["feedback"]), regen_now=False)
    elif "signal" in action:
        await mart.apply_signal(str(action["signal"]), _ref_for_action(current_feed, action), regen_now=False)


def _ledger_terms(mart: Mart) -> int:
    """How many taste terms the user has expressed (toward + away + hard rejections). Its
    growth week-over-week is the taste-drift signal."""
    return len(mart.toward) + len(mart.away) + len(mart.hard_rejections)


def _feed_coherence(feed: dict[str, Any] | None) -> float | None:
    """Mean of the feed's per-entry quality scores — standalone item score + look set
    coherence (falling back to set_score when ungraded). The trend tells convergence-vs-
    decay of feed quality as taste is shaped."""
    vals: list[float] = []
    for e in (feed or {}).get("feed", []) or []:
        if e.get("type") == "look":
            sc = e.get("set_coherence")
            if sc is None:
                sc = e.get("set_score")
        else:
            sc = e.get("score")
        if isinstance(sc, (int, float)):
            vals.append(float(sc))
    return round(sum(vals) / len(vals), 4) if vals else None


def _week_metrics(
    delta: dict[str, Any], ledger_before: int, ledger_after: int, feed: dict[str, Any] | None
) -> dict[str, Any]:
    """Per-week measures derived from the v->v delta + state. carry_over_pct = how much of
    last week's feed survived (rises as taste settles); taste_drift = new terms this week;
    feed_coherence = mean quality of the new feed."""
    size_before = delta.get("size_before", 0) or 0
    return {
        "change_rate": delta.get("change_rate"),
        "kept": delta.get("kept"),
        "new": delta.get("new"),
        "dropped": delta.get("dropped"),
        "moved": delta.get("moved"),
        "carry_over_pct": round((delta.get("kept", 0) or 0) / max(1, size_before), 4),
        "taste_drift": max(0, ledger_after - ledger_before),
        "feed_coherence": _feed_coherence(feed),
    }


def _summary(weeks: list[dict[str, Any]]) -> dict[str, Any]:
    """Run-level convergence read. The feed CONVERGES if churn (change_rate) trends down and
    settles low; it THRASHES if churn stays high. carry_over should rise as it settles."""
    crs = [w["metrics"]["change_rate"] for w in weeks if w["metrics"]["change_rate"] is not None]
    cos = [w["metrics"]["carry_over_pct"] for w in weeks]
    coh = [w["metrics"]["feed_coherence"] for w in weeks]
    converged = len(crs) >= 2 and crs[-1] <= crs[0] and crs[-1] < 0.5
    return {
        "weeks": len(weeks),
        "change_rate_trend": crs,
        "carry_over_trend": cos,
        "coherence_trend": coh,
        "total_taste_drift": sum(w["metrics"]["taste_drift"] for w in weeks),
        "mean_change_rate": round(sum(crs) / len(crs), 4) if crs else None,
        "converged": converged,
    }


async def init_sim(
    profile: dict[str, Any],
    *,
    looks: list[Any] | None = None,
    looks_count: int = 2,
    standalone_count: int = 7,
    budget_tier: str = "accessible",
    config: str = "brand_gate_filtered_sourced",
    with_taste: bool = False,  # the sim measures composition/cadence, not the taste judge -> cheaper
    grade_looks: bool = False,
    no_repeat: bool = True,
    # injectable seams (offline tests / frozen replay) ---------------------------
    search_fn: Any = None,
    need_completer: Any = None,
    feedback_completer: Any = None,
    grade_completer: Any = None,
    judge_fn: Any = None,
) -> dict[str, Any]:
    """Build the Mart + the initial drop (week 0) and return a SESSION-STATE dict that
    `step_week` advances ONE week at a time. The split (init / step / result) lets the MCP
    tool run one week per call — each call finishes well under the MCP timeout while the
    recorded fixture accumulates — instead of one long multi-week call that blows the
    4-minute ceiling (CD #214). `run_sim` is the whole-script convenience over the same parts."""
    mart = Mart(
        profile,
        looks=looks,
        looks_count=looks_count,
        standalone_count=standalone_count,
        budget_tier=budget_tier,
        config=config,
        with_taste=with_taste,
        grade_looks=grade_looks,
        resolve_links=False,
        use_vision=False,
        search_fn=search_fn,
        need_completer=need_completer,
        feedback_completer=feedback_completer,
        grade_completer=grade_completer,
        judge_fn=judge_fn,
    )
    v0 = await mart.ensure_feed()  # week 0 — the initial drop
    shown: set[tuple[str, str]] = set()
    if no_repeat:
        shown |= _shown_ids(v0)
    return {
        "mart": mart,
        "no_repeat": no_repeat,
        "shown": shown,
        "weeks": [],
        "records": [
            {
                "week": 0,
                "label": "v0",
                "actions": [],
                "metrics": {"feed_coherence": _feed_coherence(v0)},
                "state": mart.state_view(),
                "feed_size": (v0 or {}).get("size"),
            }
        ],
    }


async def step_week(state: dict[str, Any], week_no: int, actions: list[dict[str, Any]]) -> dict[str, Any]:
    """Advance the sim ONE week: ACCUMULATE the week's interactions, fire the weekly DROP
    (no-repeat-aware), record the delta + metrics. Mutates `state` in place; returns the
    week record. One `step_week` == one MCP-tool-call's worth of work for a live run."""
    mart: Mart = state["mart"]
    ledger_before = _ledger_terms(mart)
    for action in actions:
        await _apply_action(mart, action, mart.feed)
    drop = await mart.commit_drop(exclude=state["shown"] if state["no_repeat"] else None)
    if state["no_repeat"]:
        state["shown"] |= _shown_ids(mart.feed)
    metrics = _week_metrics(drop["delta"], ledger_before, _ledger_terms(mart), mart.feed)
    rec = {
        "week": week_no,
        "actions": actions,
        "delta": drop["delta"],
        "metrics": metrics,
        "state": mart.state_view(),
        "feed_size": (mart.feed or {}).get("size"),
    }
    state["records"].append(rec)
    state["weeks"].append(rec)
    return rec


def sim_result(state: dict[str, Any]) -> dict[str, Any]:
    """Assemble the run result from a (possibly PARTIAL) session state — so a stepped run
    can report progress after each week, not only at the end."""
    mart: Mart = state["mart"]
    return {
        "weeks": state["weeks"],
        "summary": _summary(state["weeks"]),
        "records": state["records"],
        "final_state": mart.state_view(),
        "saved": list(mart.saved_collection),
        "shown_total": len(state["shown"]),
    }


async def run_sim(profile: dict[str, Any], script: list[Week] | None = None, **kw: Any) -> dict[str, Any]:
    """Whole-script convenience: init + step every week + result, in one call. The per-week
    parts (init_sim / step_week / sim_result) exist so the MCP tool can chunk a LIVE run
    under the MCP timeout; this runs the lot at once (fine for offline/replay). The JSONL log
    is written by `write_sim_log` on the returned `records`."""
    script = script if script is not None else DEFAULT_SCRIPT
    state = await init_sim(profile, **kw)
    for w, actions in enumerate(script, start=1):
        await step_week(state, w, actions)
    return sim_result(state)


def write_sim_log(records: list[dict[str, Any]], path: str | Path) -> str:
    """Write the run as JSONL — the single, replayable source of truth (one line per week,
    week 0 = the initial feed). Returns the path."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("w", encoding="utf-8") as f:
        for rec in records:
            f.write(json.dumps(rec) + "\n")
    return str(p)
