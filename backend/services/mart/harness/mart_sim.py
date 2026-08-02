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

from services.mart.harness.domains import normalize_tokens
from services.mart.harness.engine import _graph_brand_index, _resolve_taste_tags
from services.mart.harness.identity import product_identity
from services.mart.harness.mart import NO_REPEAT_WINDOW, Mart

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

# 8-week convergence script (board #4, un-deferred): PIVOT in wk1-2 (establish the lane +
# a color direction), light STEADY-STATE shaping wk3-4, then PURE DROPS wk5-8 (no new signal)
# to see whether the tail SETTLES — the lane holds + the away stays down with no fresh input.
# 4 weeks can't show settling; this can.
DEFAULT_SCRIPT_8W: list[Week] = [
    [{"feedback": "less streetwear, more old-money"}],  # wk1 — establish the lane
    [{"feedback": "more earth tones"}],  # wk2 — add a color direction (routes to the color axis)
    [{"signal": "positive", "card_index": 0}],  # wk3 — steady-state: reinforce
    [{"signal": "interest", "card_index": 1}],  # wk4 — steady-state: nudge
    [],  # wk5 — pure drops from here: does the feed settle in-lane with no new input?
    [],  # wk6
    [],  # wk7
    [],  # wk8
]

# Named scripts the MCP tool can select by id (custom scripts still pass `script=` directly).
SCRIPTS: dict[str, list[Week]] = {"default": DEFAULT_SCRIPT, "8week": DEFAULT_SCRIPT_8W}


def _item_id(e: dict[str, Any]) -> tuple[str, str]:
    """R3 Pass C (C3): one shared normalizer across every identity site — see `harness/identity`.
    The simulator MUST key exactly as the surface it measures, or it stops measuring it."""
    return product_identity(e)


def _ref_for_action(feed: dict[str, Any] | None, action: dict[str, Any]) -> Any:
    """The card a gesture targets: an explicit `card` literal, else the feed entry at
    `card_index` (wrapped).

    R3 Pass C (C4): a card_index gesture now yields a STRUCTURED ref — `{title, source}` — instead
    of a bare title. The simulator generates the data every mart conclusion is reasoned from, so it
    is the last place that should be re-deriving intent from a display string. `source` was already
    on the entry (build_feed's `_flat` carries it), so this costs nothing but the dict.

    Looks keep their `look_id`: a look reacts as a UNIT and its id is already unambiguous."""
    if action.get("card"):
        return action["card"]
    entries = (feed or {}).get("feed", []) or []
    if not entries:
        return ""
    e = entries[action.get("card_index", 0) % len(entries)]
    if e.get("look_id"):
        return e["look_id"]
    if e.get("title") and e.get("source"):
        return {"title": e["title"], "source": e["source"]}
    return e.get("title") or e.get("brand") or ""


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


# ---------------------------------------------------------------------------
# Taste-alignment metric (#2, board #217/#219/#220) — does the feed ROTATE
# IN-LANE or churn directionlessly? `change_rate` counts HOW MANY cards changed;
# this measures WHETHER the new cards are in the user's established taste lane, the
# read change_rate alone can't give (CD #217: convergence = direction stabilizes
# while items rotate). Reuses the ENGINE's exact taste resolution (_graph_brand_index
# + _resolve_taste_tags) so the metric speaks the SAME vocabulary the graph_prefer
# sourcing stage acts on — one definition of "on-taste" across metric + mechanism.
# ---------------------------------------------------------------------------

GraphIndex = list  # list[tuple[list[str], set[str]]] — (match_strings, taste_directions) per brand


def _standalone(feed: dict[str, Any] | None) -> list[dict[str, Any]]:
    """The standalone (loose-piece) entries — the population that CHURNS. Looks rotate
    deterministically on taste (P1-A, a separate mechanism); excluded so a surfaced look
    (on-toward by construction) doesn't spuriously inflate alignment."""
    return [e for e in (feed or {}).get("feed", []) or [] if e.get("type") != "look"]


def _item_dirs(entry: dict[str, Any], graph_idx: GraphIndex) -> tuple[bool, set[str]]:
    """(in_graph, taste_directions) for one standalone item — its brand/title/source
    resolved against the curated graph, exactly as the engine's sort key does
    (engine._apply_taste_sourcing)."""
    hay = normalize_tokens(f"{entry.get('brand', '')} {entry.get('title', '')} {entry.get('source', '')}")
    in_graph = False
    dirs: set[str] = set()
    for strings, td in graph_idx or []:
        if any(s in hay for s in strings):
            in_graph = True
            dirs |= td
    return in_graph, dirs


def _style_terms(terms: list[str]) -> list[str]:
    """Keep only terms that resolve to a graph STYLE taste tag (CD #223 anchor B): 'old-money'
    -> {classic, prep} stays; a COLOR term ('earth tones') or an incidental BRAND ('Nike')
    resolves to no tag and is dropped from the lane gauge (a different axis — #173 orthogonal
    vocab). The dropped terms are still REPORTED as coverage, never silently hidden."""
    from services.mart.harness.brand_gate import _parse_taste

    return [t for t in (terms or []) if _parse_taste(str(t))]


def _build_graph_index(graph: Any = None) -> GraphIndex:
    """Build the (match_strings, taste_directions) index once per run. `graph` is injected
    for offline tests; None lazy-loads the real graph, and degrades to [] offline (the metric
    then leans on the keyword fallback, with tag_coverage surfacing the low confidence)."""
    g = graph
    if g is None:
        try:
            from services.fashion.brand_graph import get_brand_graph

            g = get_brand_graph()
        except Exception:
            return []
    try:
        return _graph_brand_index(g)
    except Exception:
        return []


def taste_alignment(
    prev_feed: dict[str, Any] | None,
    new_feed: dict[str, Any] | None,
    *,
    toward: list[str],
    away: list[str],
    graph_idx: GraphIndex | None,
) -> dict[str, Any]:
    """Per-week taste-alignment over the NEW standalone items (board #219/#220, anchor = A).

    The LANE gauges count only STYLE-resolving toward/away terms (CD #223 anchor B): color
    ('earth tones') and incidental brand ('Nike') terms are a DIFFERENT axis and don't move
    the lane — but they're still REPORTED (style_signal_count / nonstyle_toward) so nothing's
    hidden. Each output is None when not measurable (no new items, or no STYLE direction yet):
      lane_alignment  (A-anchor, the LEAD gauge): share of NEW items aligned to the established
                      STYLE direction. Rises as the user shapes a stable lane even while items
                      rotate -> the convergence signal change_rate can't give.
      lane_cohesion   (B-anchor, secondary): share of NEW items sharing taste tags with the
                      KEPT (surviving) items -> internal cohesion of the rotation.
      away_leak       share of NEW items aligned to an `away` STYLE term (should FALL as the
                      dial-down works) — the most directly actionable failure (CD #220).
      tag_coverage    share of NEW items whose brand resolved to ANY graph taste_direction
                      (vs open-web / keyword-only) — the metric's CONFIDENCE; surfaced, never
                      hidden, so a low-coverage (noisy) reading is visible [no silent caps].
      style_signal_count  # of style-resolving toward terms — the threshold counter (CD #223:
                      narrow at >=2, full at >=3); nonstyle_toward = the color/brand terms dropped.
    """
    graph_idx = graph_idx or []
    prev_ids = {_item_id(e) for e in _standalone(prev_feed)}
    new_std = _standalone(new_feed)
    new_items = [e for e in new_std if _item_id(e) not in prev_ids]
    kept_items = [e for e in new_std if _item_id(e) in prev_ids]
    n_new = len(new_items)

    style_toward = _style_terms(toward)  # CD #223 anchor B — style-resolving terms only
    style_away = _style_terms(away)
    toward_tags, toward_raw = _resolve_taste_tags(style_toward)
    away_tags, away_raw = _resolve_taste_tags(style_away)
    kept_ref: set[str] = set()  # B-anchor reference: taste tags carried by the survivors
    for e in kept_items:
        _, dirs = _item_dirs(e, graph_idx)
        kept_ref |= dirs

    on_toward = on_away = on_kept = in_graph_n = 0
    for e in new_items:
        ig, dirs = _item_dirs(e, graph_idx)
        hay = normalize_tokens(f"{e.get('brand', '')} {e.get('title', '')} {e.get('source', '')}")
        if ig:
            in_graph_n += 1
        if (dirs & toward_tags) or any(t in hay for t in toward_raw):
            on_toward += 1
        if (dirs & away_tags) or any(t in hay for t in away_raw):
            on_away += 1
        if dirs & kept_ref:
            on_kept += 1

    def _ratio(num: int, measurable: bool) -> float | None:
        return round(num / n_new, 4) if (n_new and measurable) else None

    return {
        "n_new": n_new,
        "n_kept": len(kept_items),
        "lane_alignment": _ratio(on_toward, bool(toward_tags or toward_raw)),
        "lane_cohesion": _ratio(on_kept, bool(kept_ref)),
        "away_leak": _ratio(on_away, bool(away_tags or away_raw)),
        "tag_coverage": _ratio(in_graph_n, True),
        # the threshold counter (CD #223): style-resolving DIRECTIONS the user has expressed —
        # toward AND away both shape the lane ('old-money' + 'less streetwear' = 2, so narrowing
        # fires at >=2; color/brand terms never advance it). nonstyle_toward = what was dropped.
        "style_signal_count": len(style_toward) + len(style_away),
        "nonstyle_toward": [t for t in (toward or []) if t not in style_toward],
    }


def feed_quality_proxies(
    feed: dict[str, Any] | None, *, toward: list[str], graph_idx: GraphIndex | None
) -> dict[str, Any]:
    """The board #6 P9 VARIANCE proxies — deliberately WHOLE-FEED, not delta-scoped.

    `lane_alignment` / `tag_coverage` (taste_alignment, above) measure only the items that are
    NEW this week. That is the right shape for a convergence read, and the wrong shape for a
    variance study: they move with how MUCH churned as well as with how good it is, so a week
    with 2 new items and a week with 9 are not comparable readings. These three describe what
    the feed IS, independent of what changed, which is what "run the same state N times and
    measure the spread" needs.

      onlane_brand_share  share of standalone items whose graph taste_directions intersect the
                          user's established STYLE direction. None when no style direction has
                          been expressed yet (not 0 — unmeasurable is not "zero on-lane").
      graph_brand_share   share of standalone items whose brand resolves in the curated graph
                          at all (vs open-web / keyword-only). The feed's provenance quality.
      tier_share_<tier>   source-tier mix, one scalar per tier, via `classify_source` — the
                          SAME authoritative tier the sourcing stage acts on (CD #240), so the
                          metric and the mechanism can't drift apart.

    Shares are over standalone items only: looks rotate deterministically on taste (P1-A) and
    would spuriously stabilise exactly the number we're trying to measure the wobble of."""
    from services.mart.harness.domains import classify_source

    items = _standalone(feed)
    n = len(items)
    if not n:
        return {"onlane_brand_share": None, "graph_brand_share": None, "source_tier_mix": {}}

    toward_tags, _ = _resolve_taste_tags(_style_terms(toward or []))
    in_graph = on_lane = 0
    tiers: dict[str, int] = {}
    for e in items:
        ig, dirs = _item_dirs(e, graph_idx or [])
        if ig:
            in_graph += 1
        if toward_tags and (dirs & toward_tags):
            on_lane += 1
        tier = classify_source(
            source=str(e.get("source") or ""),
            product_url=str(e.get("product_url") or ""),
            brand=str(e.get("brand") or ""),
            title=str(e.get("title") or ""),
        )
        tiers[tier] = tiers.get(tier, 0) + 1

    out: dict[str, Any] = {
        # None, not 0.0 — "no style direction expressed yet" is unmeasurable, not zero on-lane.
        "onlane_brand_share": round(on_lane / n, 4) if toward_tags else None,
        "graph_brand_share": round(in_graph / n, 4),
        "source_tier_mix": {k: round(v / n, 4) for k, v in sorted(tiers.items())},
    }
    # flat scalars too, so average_logs can average the tier mix without special-casing a dict
    for k, v in tiers.items():
        out[f"tier_share_{k}"] = round(v / n, 4)
    return out


def _week_metrics(
    delta: dict[str, Any],
    ledger_before: int,
    ledger_after: int,
    feed: dict[str, Any] | None,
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
    # Taste-alignment trends (#2). The reframed convergence read (CD #217/#220): the feed
    # converges if lane_alignment RISES (rotation stays in-lane) while away_leak FALLS — NOT
    # if change_rate goes to zero (a frozen feed is dead). change_rate alone can't tell the two.
    las = [w["metrics"].get("lane_alignment") for w in weeks]
    leaks = [w["metrics"].get("away_leak") for w in weeks]
    cov = [w["metrics"].get("tag_coverage") for w in weeks]
    converged = len(crs) >= 2 and crs[-1] <= crs[0] and crs[-1] < 0.5
    return {
        "weeks": len(weeks),
        "change_rate_trend": crs,
        "carry_over_trend": cos,
        "coherence_trend": coh,
        "lane_alignment_trend": las,
        "away_leak_trend": leaks,
        "tag_coverage_trend": cov,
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
    no_repeat_window: int
    | None = None,  # CD #229 D1: tune N on the rig; None -> NO_REPEAT_WINDOW (or 0 if no_repeat off)
    graph: Any = None,  # taste-alignment metric (#2): injected for offline tests; None -> real graph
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
    # CD #229: no-repeat is now a WINDOW the Mart owns (last N drops + terminal liked/disliked),
    # not a sim-local exclude-forever set. `no_repeat=False` -> window 0 (neutral repeats allowed,
    # the diagnostic isolation CD ran); an explicit `no_repeat_window` overrides for tuning N.
    window = no_repeat_window if no_repeat_window is not None else (NO_REPEAT_WINDOW if no_repeat else 0)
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
        no_repeat_window=window,
        search_fn=search_fn,
        need_completer=need_completer,
        feedback_completer=feedback_completer,
        grade_completer=grade_completer,
        judge_fn=judge_fn,
    )
    v0 = await mart.ensure_feed()  # week 0 — the initial drop (records itself into the window)
    return {
        "mart": mart,
        "no_repeat": no_repeat,
        "graph_idx": _build_graph_index(graph),  # built once; the taste-alignment metric's substrate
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
    prev_feed = mart.feed  # the week's STARTING feed (accumulated gestures don't rebuild it)
    ledger_before = _ledger_terms(mart)
    for action in actions:
        await _apply_action(mart, action, mart.feed)
    # CD #229: the Mart applies its OWN no-repeat window (exclusion_set) + L1 product rotation on
    # commit_drop — the sim no longer threads an exclude-forever set, so surface and sim share one
    # window definition (and it moves to prod cadence #182 with the object).
    drop = await mart.commit_drop()
    metrics = _week_metrics(drop["delta"], ledger_before, _ledger_terms(mart), mart.feed)
    # Taste-alignment (#2): anchor on the direction this drop was generated under — the
    # ledger AFTER the week's signals (CD #220: A-lead `toward` anchor + away_leak + coverage).
    signals = mart.mart_signals()
    metrics.update(
        taste_alignment(
            prev_feed, mart.feed, toward=signals["toward"], away=signals["away"], graph_idx=state.get("graph_idx")
        )
    )
    # board #6 P9: whole-feed quality proxies, the variance-study read (see feed_quality_proxies).
    metrics.update(feed_quality_proxies(mart.feed, toward=signals["toward"], graph_idx=state.get("graph_idx")))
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
        "shown_total": mart.shown_total(),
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


_AVG_METRICS = (
    "change_rate",
    "carry_over_pct",
    "lane_alignment",
    "away_leak",
    "tag_coverage",
    "feed_coherence",
    # board #6 P9 variance proxies (whole-feed — see feed_quality_proxies)
    "onlane_brand_share",
    "graph_brand_share",
)


def _dispersion(vals: list[float]) -> dict[str, Any]:
    """mean / SD / n / raw values for one metric at one week across runs.

    SD, not range (board #6 P9 review): range grows with N and is set by whichever single run
    was most extreme, so "spread" is not comparable between a 3-run and a 5-run arm and one
    outlier defines it. `sd` is the SAMPLE standard deviation (n-1) — the population form would
    understate dispersion at N=5, which is the direction that flatters a variance claim.
    n < 2 -> sd is None, never 0.0: one observation has no measurable dispersion, and reporting
    0.0 there would read as "perfectly stable" in exactly the case we know least about.
    `values` is retained so the protocol can compute effect sizes and the minimum detectable
    effect without re-reading every log."""
    n = len(vals)
    mean = sum(vals) / n
    if n < 2:
        sd: float | None = None
    else:
        sd = (sum((v - mean) ** 2 for v in vals) / (n - 1)) ** 0.5
    return {
        "mean": round(mean, 4),
        "sd": round(sd, 4) if sd is not None else None,
        "n": n,
        "min": round(min(vals), 4),
        "max": round(max(vals), 4),
        "values": [round(v, 4) for v in vals],
    }


def average_logs(paths: list[str | Path]) -> dict[str, Any]:
    """Average per-week metrics across N sim JSONL logs — the DURABLE convergence read that
    smooths the SerpAPI week-level variance a single live run has (lane/away wobble +/-0.2-0.5).

    Each log must be an INDEPENDENT LIVE run: replay is deterministic, so averaging replays of
    one fixture is a no-op (identical runs). Aligns logs by week index and reports mean + SD +
    the raw per-run values per metric over the runs that reached that week — so a partial/short
    run just contributes fewer weeks (surfaced as n_runs), never silently dropped.

    Metric names are the _AVG_METRICS baseline UNION any other numeric metric present in the
    logs, so a new proxy (e.g. the per-tier `tier_share_*` scalars, whose names depend on which
    tiers a feed actually contains) is picked up without editing a tuple here."""
    runs: list[dict[int, dict[str, Any]]] = []
    for p in paths:
        weeks: dict[int, dict[str, Any]] = {}
        for line in Path(p).read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            rec = json.loads(line)
            if rec.get("week", 0) >= 1 and isinstance(rec.get("metrics"), dict):
                weeks[int(rec["week"])] = rec["metrics"]
        if weeks:
            runs.append(weeks)
    if not runs:
        return {"runs": 0, "weeks": [], "metrics": []}

    # bool is an int subclass — exclude it, a flag averaged into a "share" is a silent lie.
    def _num(v: Any) -> bool:
        return isinstance(v, (int, float)) and not isinstance(v, bool)

    discovered = {k for r in runs for wk in r.values() for k, v in wk.items() if _num(v)}
    names = list(_AVG_METRICS) + sorted(discovered - set(_AVG_METRICS))

    rows: list[dict[str, Any]] = []
    for wk in sorted({w for r in runs for w in r}):
        row: dict[str, Any] = {"week": wk, "n_runs": sum(1 for r in runs if wk in r)}
        for m in names:
            vals = [v for r in runs if wk in r and _num(v := r[wk].get(m))]
            row[m] = _dispersion(vals) if vals else None
        rows.append(row)
    return {"runs": len(runs), "weeks": rows, "metrics": names}
