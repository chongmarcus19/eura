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

from services.mart.harness.mart_sim import (
    DEFAULT_SCRIPT,
    SCRIPTS,
    average_logs,
    feed_quality_proxies,
    init_sim,
    run_sim,
    sim_result,
    step_week,
    write_sim_log,
)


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


def test_tool_replay_without_fixture_returns_note(tmp_path, monkeypatch):
    """Hermetic on purpose. Emptying the in-process fixture is not enough: the replay path
    calls `_load_sim_fixture()` first, which hydrates from `evals/sim_fixtures/sim_fixture.json`
    when it exists — deliberately, so a restart does not force a re-record. That file is
    UNTRACKED, so this test used to pass in CI (fresh clone, no file) and fail on any machine
    that had ever recorded one. It was testing the developer's history, not the guard.
    """
    import mart_mcp.server as server

    server._SIM_FIXTURE = {"search": {}, "need": {}, "feedback": {}}  # ensure empty
    server._SIM_SESSIONS.clear()  # no stale session that would skip the fixture check
    monkeypatch.setattr(server, "_SIM_FIXTURE_PATH", tmp_path / "no_such_fixture.json")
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


# --- durable test rig: 8-week script + N-run averaging + fixture persistence ---


def test_8week_script_runs_offline():
    res = _run(SCRIPTS["8week"], feedback_completer=_const(json.dumps({"toward": ["old-money"]})))
    assert len(res["weeks"]) == 8  # pivot wk1-2, steady wk3-4, pure drops wk5-8
    assert SCRIPTS["default"] is DEFAULT_SCRIPT


def _write_log(path, per_week):
    # minimal sim-log shape: week 0 (no metrics) then one line/week with a metrics dict
    recs = [{"week": 0, "metrics": {}}]
    recs += [{"week": i + 1, "metrics": m} for i, m in enumerate(per_week)]
    return write_sim_log(recs, path)


def test_average_logs_means_and_spread(tmp_path):
    a = _write_log(tmp_path / "a.jsonl", [{"lane_alignment": 0.4, "away_leak": 0.6, "change_rate": 2.0}])
    b = _write_log(tmp_path / "b.jsonl", [{"lane_alignment": 0.8, "away_leak": 0.2, "change_rate": 1.0}])
    out = average_logs([a, b])
    assert out["runs"] == 2
    wk1 = out["weeks"][0]
    assert wk1["week"] == 1 and wk1["n_runs"] == 2
    # board #6 P9: SD + the raw per-run values ride alongside mean/min/max. Range alone grows
    # with N and is set by the single most extreme run, so it can't gate an acceptance criterion.
    assert wk1["lane_alignment"] == {
        "mean": 0.6,
        "sd": 0.2828,  # sample SD (n-1) over [0.4, 0.8]
        "n": 2,
        "min": 0.4,
        "max": 0.8,
        "values": [0.4, 0.8],
    }
    assert wk1["away_leak"]["mean"] == 0.4


def test_average_logs_reports_no_sd_for_a_single_run(tmp_path):
    # one observation has no measurable dispersion; sd must be None, never 0.0 — a 0.0 there
    # reads as "perfectly stable" in exactly the case we know least about.
    a = _write_log(tmp_path / "a.jsonl", [{"lane_alignment": 0.5}])
    wk1 = average_logs([a])["weeks"][0]
    assert wk1["lane_alignment"]["sd"] is None
    assert wk1["lane_alignment"]["n"] == 1


def test_average_logs_discovers_metrics_not_in_the_baseline_tuple(tmp_path):
    # `tier_share_*` names depend on which tiers a feed actually contains, so they can't be
    # enumerated in _AVG_METRICS ahead of time — they must be picked up from the logs.
    a = _write_log(tmp_path / "a.jsonl", [{"tier_share_retail": 0.6, "graph_brand_share": 0.5}])
    b = _write_log(tmp_path / "b.jsonl", [{"tier_share_retail": 0.4, "graph_brand_share": 0.9}])
    out = average_logs([a, b])
    assert "tier_share_retail" in out["metrics"]
    assert out["weeks"][0]["tier_share_retail"]["mean"] == 0.5
    assert out["weeks"][0]["graph_brand_share"]["mean"] == 0.7


def test_average_logs_aligns_uneven_runs_and_surfaces_n_runs(tmp_path):
    # a 2-week run + a 1-week run -> week 2 has n_runs=1 (short run contributes fewer weeks, not dropped)
    a = _write_log(tmp_path / "a.jsonl", [{"lane_alignment": 0.5}, {"lane_alignment": 0.7}])
    b = _write_log(tmp_path / "b.jsonl", [{"lane_alignment": 0.3}])
    out = average_logs([a, b])
    assert out["weeks"][0]["n_runs"] == 2 and out["weeks"][0]["lane_alignment"]["mean"] == 0.4
    assert out["weeks"][1]["n_runs"] == 1 and out["weeks"][1]["lane_alignment"]["mean"] == 0.7


def test_average_logs_empty_is_zero_runs():
    assert average_logs([])["runs"] == 0


# --------------------------------------------------------------------------- #
# board #6 P9 — whole-feed variance proxies
# --------------------------------------------------------------------------- #

# (match_strings, taste_directions) per brand — the shape _item_dirs indexes over. The
# directions are the CANONICAL graph vocabulary, not the user's words: a toward term is run
# through _parse_taste first, so 'rugged' arrives as {workwear, outdoor} (CD #223).
_GRAPH = [(["filson"], {"workwear", "outdoor"}), (["nike"], {"sport"})]


def _feed(*entries):
    return {"feed": list(entries), "size": len(entries)}


def _item(title, brand, source="brand.com"):
    return {"type": "item", "title": title, "brand": brand, "source": source}


def test_proxies_are_whole_feed_not_delta_scoped():
    # the point of these three (vs lane_alignment/tag_coverage): they describe what the feed IS,
    # so two runs off the SAME state are comparable regardless of how much churned between them.
    feed = _feed(_item("Filson Cruiser", "Filson"), _item("Nike Tee", "Nike"), _item("Unknown Thing", "Nobody"))
    out = feed_quality_proxies(feed, toward=["rugged"], graph_idx=_GRAPH)
    assert out["graph_brand_share"] == round(2 / 3, 4)  # filson + nike resolve; nobody doesn't
    assert out["onlane_brand_share"] == round(1 / 3, 4)  # only filson is in the 'rugged' lane


def test_onlane_share_is_none_not_zero_without_a_style_direction():
    # unmeasurable != zero on-lane. A 0.0 here would look like a catastrophically off-lane feed
    # on week 1 of every run, and would drag any averaged acceptance criterion with it.
    feed = _feed(_item("Filson Cruiser", "Filson"))
    assert feed_quality_proxies(feed, toward=[], graph_idx=_GRAPH)["onlane_brand_share"] is None
    # a COLOR term is not a style direction either (CD #223) — still unmeasurable
    assert feed_quality_proxies(feed, toward=["earth tones"], graph_idx=_GRAPH)["onlane_brand_share"] is None


def test_proxies_exclude_looks_and_survive_an_empty_feed():
    # looks rotate deterministically on taste (P1-A) — counting them would damp the very
    # wobble the variance study is trying to measure.
    feed = _feed({"type": "look", "look_id": "L1", "taste_lane": "rugged"}, _item("Filson Cruiser", "Filson"))
    assert feed_quality_proxies(feed, toward=["rugged"], graph_idx=_GRAPH)["graph_brand_share"] == 1.0
    empty = feed_quality_proxies({"feed": []}, toward=["rugged"], graph_idx=_GRAPH)
    assert empty["graph_brand_share"] is None and empty["source_tier_mix"] == {}


def test_tier_shares_are_emitted_as_flat_scalars_that_sum_to_one():
    feed = _feed(_item("A", "Filson"), _item("B", "Nike"))
    out = feed_quality_proxies(feed, toward=["rugged"], graph_idx=_GRAPH)
    flat = {k: v for k, v in out.items() if k.startswith("tier_share_")}
    assert flat, "tier mix must also be flat scalars so average_logs can average it"
    assert round(sum(flat.values()), 4) == 1.0
    assert {k.removeprefix("tier_share_") for k in flat} == set(out["source_tier_mix"])


def test_sim_fixture_persist_round_trip(tmp_path, monkeypatch):
    import mart_mcp.server as server

    monkeypatch.setattr(server, "_SIM_FIXTURE_PATH", tmp_path / "fx.json")
    monkeypatch.setattr(
        server, "_SIM_FIXTURE", {"search": {"q": [{"title": "x"}]}, "need": {"p": "[]"}, "feedback": {}}
    )
    server._persist_sim_fixture()
    # simulate a fresh process: empty fixture, then hydrate from disk
    monkeypatch.setattr(server, "_SIM_FIXTURE", {"search": {}, "need": {}, "feedback": {}})
    server._load_sim_fixture()
    assert server._SIM_FIXTURE["search"] == {"q": [{"title": "x"}]}
    assert server._SIM_FIXTURE["need"] == {"p": "[]"}


# --------------------------------------------------------------------------------------
# R3 Pass C (C4) — the simulator's ref contract. `_ref_for_action` had no coverage at all,
# and C4 changed what it emits: the sim generates the data every mart conclusion is
# reasoned from, so a silent break here is expensive and invisible.
# --------------------------------------------------------------------------------------


def _entry(title, brand, source, **kw):
    return {"type": "item", "title": title, "brand": brand, "source": source, **kw}


def test_ref_for_action_emits_a_structured_identity_not_a_bare_title():
    from services.mart.harness.mart_sim import _ref_for_action

    feed = {"feed": [_entry("Nautica Men's Crewneck T-Shirt", "Nautica", "macys.com")]}
    assert _ref_for_action(feed, {"card_index": 0}) == {
        "title": "Nautica Men's Crewneck T-Shirt",
        "source": "macys.com",
    }


def test_ref_for_action_disambiguates_two_cards_of_one_brand():
    """The whole point of C4. Under the old bare-title ref both taps still resolved, but a
    brand-shaped ref would have tied; an identity ref cannot tie by construction."""
    from services.mart.harness.mart import Mart
    from services.mart.harness.mart_sim import _ref_for_action

    feed = {
        "feed": [
            _entry("Nautica Linen Deck Short", "Nautica", "nautica.com"),
            _entry("Nautica Crew Tee", "Nautica", "nautica.com"),
        ]
    }
    m = Mart({"gender": "men"}, looks=[], with_taste=False)
    m.feed = feed
    for idx, expected in ((0, "Nautica Linen Deck Short"), (1, "Nautica Crew Tee")):
        _kind, _terms, payload = m._resolve_card(_ref_for_action(feed, {"card_index": idx}))
        assert payload["title"] == expected


def test_ref_for_action_keeps_look_id_for_a_look_and_honours_an_explicit_card():
    from services.mart.harness.mart_sim import _ref_for_action

    looks = {"feed": [{"type": "look", "look_id": "old_money", "name": "Old Money"}]}
    assert _ref_for_action(looks, {"card_index": 0}) == "old_money"
    # an explicit literal still wins, so existing scripts are untouched
    assert _ref_for_action(looks, {"card": "Filson"}) == "Filson"


def test_ref_for_action_falls_back_when_the_entry_has_no_source():
    from services.mart.harness.mart_sim import _ref_for_action

    feed = {"feed": [_entry("Sourceless Tee", "Brand", "")]}
    assert _ref_for_action(feed, {"card_index": 0}) == "Sourceless Tee"
    assert _ref_for_action({"feed": []}, {"card_index": 0}) == ""
