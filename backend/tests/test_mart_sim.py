"""Unit tests for the Mart Delta Simulator (board #151, CD #210/#211).

Fully offline + deterministic: fake search_fn (a product per query), fake need + feedback
completers, with_taste off. No LLM, no SerpAPI. Mirrors test_mart_surface's seams.

Run:  cd backend && pytest tests/test_mart_sim.py -q
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.mart.harness.mart_sim import DEFAULT_SCRIPT, init_sim, run_sim, sim_result, step_week, write_sim_log


def _const(content: str):
    async def fn(prompt: str) -> str:
        return content

    return fn


def _raw(title, source="brand.com", price="$80.00"):
    return {
        "product_id": title,
        "title": title,
        "brand": title.split()[0],
        "price": price,
        "currency": "USD",
        "image_url": "",
        "product_url": f"https://{source}/{title}",
        "source": source,
        "extensions": [],
    }


def _query_search(query, brands, max_results, start, max_price=None):
    return [_raw(f"{query} item")][:max_results]


_FIXED_NEEDS = json.dumps(
    [
        {"category": "outerwear", "query": "field jacket", "intent": "open", "origin": "gap", "rationale": "x"},
        {"category": "knitwear", "query": "wool sweater", "intent": "open", "origin": "affinity", "rationale": "x"},
        {"category": "boots", "query": "leather boots", "intent": "open", "origin": "affinity", "rationale": "x"},
    ]
)

_PROFILE = {
    "gender": "men",
    "taste_identity": "rugged-casual menswear",
    "preferences": ["earthy tones"],
    "rejections": ["flashy"],
    "owns": ["denim jacket"],
}


def _run(script, *, no_repeat=True, need_completer=None, feedback_completer=None):
    return asyncio.run(
        run_sim(
            dict(_PROFILE),
            script,
            looks=[],
            standalone_count=3,
            config="raw_serpapi",
            with_taste=False,
            grade_looks=False,
            no_repeat=no_repeat,
            search_fn=_query_search,
            need_completer=need_completer or _const(_FIXED_NEEDS),
            feedback_completer=feedback_completer or _const(json.dumps({})),
        )
    )


def test_run_sim_produces_per_week_records_and_summary():
    res = _run([[{"feedback": "x"}], [{"signal": "interest", "card_index": 0}]])
    assert len(res["weeks"]) == 2
    # week 0 is the initial feed (no delta); weeks 1..N each carry a delta + metrics.
    assert res["records"][0]["week"] == 0
    for w in res["weeks"]:
        assert "delta" in w and "metrics" in w
        assert {"change_rate", "carry_over_pct", "taste_drift", "feed_coherence"} <= set(w["metrics"])
    s = res["summary"]
    assert s["weeks"] == 2
    assert len(s["change_rate_trend"]) <= 2 and "converged" in s


def test_run_sim_is_deterministic_offline():
    a = _run([[{"feedback": "x"}], [{"signal": "negative", "card_index": 1}]])
    b = _run([[{"feedback": "x"}], [{"signal": "negative", "card_index": 1}]])
    assert a["summary"] == b["summary"]


def test_no_repeat_excludes_prior_drops_vs_repeat_mode():
    # fixed needs -> same items every drop. With no_repeat OFF, week 1 re-shows week 0's
    # items; with no_repeat ON, those items are excluded (each drop is new).
    script = [[], []]  # two empty weeks -> just drops, no interactions

    rep = _run(script, no_repeat=False)
    norep = _run(script, no_repeat=True)
    # repeat mode: week-1 standalone count > 0 (re-shown); no-repeat: week-1 excluded -> fewer
    assert rep["weeks"][0]["delta"]["size_after"] >= norep["weeks"][0]["delta"]["size_after"]
    # no-repeat surfaced strictly new items across the run (shown set grew past one feed)
    assert norep["shown_total"] >= rep["weeks"][0]["delta"]["size_before"]


def test_default_script_runs_end_to_end():
    res = _run(DEFAULT_SCRIPT, feedback_completer=_const(json.dumps({"toward": ["old-money"], "away": ["streetwear"]})))
    assert len(res["weeks"]) == len(DEFAULT_SCRIPT)
    # the typed feedback in week 1 registered as taste state
    assert "old-money" in res["final_state"]["toward"] or "streetwear" in str(res["final_state"])


def test_write_sim_log_round_trips(tmp_path):
    res = _run([[{"feedback": "x"}]])
    p = write_sim_log(res["records"], tmp_path / "sim.jsonl")
    lines = [json.loads(line) for line in Path(p).read_text(encoding="utf-8").splitlines()]
    assert lines[0]["week"] == 0
    assert any(line.get("week") == 1 and "delta" in line for line in lines)


# --- the mart_sim MCP tool (offline branches; the live path is the keyed verify run) ---


def test_tool_unknown_persona_returns_roster():
    import mart_mcp.server as server

    out = asyncio.run(server.mart_sim(persona_id="nobody"))
    assert "error" in out and "personas" in out


def test_tool_replay_without_fixture_returns_note():
    import mart_mcp.server as server

    server._SIM_FIXTURE = {"search": {}, "need": {}, "feedback": {}}  # ensure empty
    server._SIM_SESSIONS.clear()  # no stale session that would skip the fixture check
    out = asyncio.run(server.mart_sim(persona_id="dev", live=False, reset=True))
    assert "note" in out  # tells the user to record a fixture live first


def test_init_step_result_matches_run_sim():
    # the stepped API (init_sim -> step_week* -> sim_result) must produce the SAME result as
    # the whole-script run_sim — that equivalence is what lets the tool chunk a live run.
    script = [[{"feedback": "x"}], [{"signal": "negative", "card_index": 1}]]
    whole = _run(script)

    async def stepped():
        state = await init_sim(
            dict(_PROFILE),
            looks=[],
            standalone_count=3,
            config="raw_serpapi",
            with_taste=False,
            grade_looks=False,
            no_repeat=True,
            search_fn=_query_search,
            need_completer=_const(_FIXED_NEEDS),
            feedback_completer=_const(json.dumps({})),
        )
        for w, actions in enumerate(script, start=1):
            await step_week(state, w, actions)
        return sim_result(state)

    assert asyncio.run(stepped())["summary"] == whole["summary"]


def test_tool_chunked_live_replay_runs_one_week_per_call_to_done():
    # CD #214: a live run is chunked — each call advances ONE week (weeks_per_call=1) and
    # reports done/week_idx; replay reuses the recorded fixture. We seed the fixture by
    # recording fake seams against the SAME build params the tool uses, then drive the tool.
    import mart_mcp.server as server
    from services.mart.harness import frozen
    from services.mart.harness.looks import get_look_set
    from services.mart.harness.personas import get_persona

    prof = get_persona("dev").profile("cold")
    script = [[{"feedback": "x"}], [{"signal": "interest", "card_index": 0}]]
    s, n, f = {}, {}, {}
    asyncio.run(
        run_sim(
            prof,
            script,
            looks=get_look_set("eura_mart_looks"),
            standalone_count=3,
            config="raw_serpapi",
            no_repeat=True,
            search_fn=frozen.recording_search(_query_search, s),
            need_completer=frozen.recording_judge(_const(_FIXED_NEEDS), n),
            feedback_completer=frozen.recording_judge(_const(json.dumps({})), f),
        )
    )
    server._SIM_FIXTURE = {"search": s, "need": n, "feedback": f}
    server._SIM_SESSIONS.clear()

    async def go():
        a = await server.mart_sim(
            persona_id="dev", script=script, standalone_count=3, config="raw_serpapi", live=False, weeks_per_call=1
        )
        b = await server.mart_sim(
            persona_id="dev", script=script, standalone_count=3, config="raw_serpapi", live=False, weeks_per_call=1
        )
        return a, b

    a, b = asyncio.run(go())
    assert a["done"] is False and a["week_idx"] == 1 and "next" in a
    assert b["done"] is True and b["week_idx"] == 2 and "log_path" in b


def test_sim_digest_is_text_only_with_summary():
    from mart_mcp.server import _sim_digest

    res = {
        "weeks": [
            {
                "week": 1,
                "metrics": {
                    "change_rate": 0.5,
                    "kept": 2,
                    "new": 3,
                    "dropped": 3,
                    "moved": 0,
                    "carry_over_pct": 0.4,
                    "feed_coherence": 0.8,
                    "taste_drift": 1,
                },
            }
        ],
        "summary": {
            "weeks": 1,
            "change_rate_trend": [0.5],
            "carry_over_trend": [0.4],
            "coherence_trend": [0.8],
            "total_taste_drift": 1,
            "mean_change_rate": 0.5,
            "converged": False,
        },
    }
    d = _sim_digest(res)
    assert d["weeks"] and "converged=" in d["summary"]
    assert "wk1" in d["weeks"][0]
