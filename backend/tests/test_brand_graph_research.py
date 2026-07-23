"""Unit tests for brand-graph research (LLM gen/enrich + vet orchestration).

Fully offline: a fake async `completer` is injected, so no model_router / network
call is made. Dedup runs against the real (read-only) graph singleton. The vetting
log is written to a tmp path. Nothing touches the live graph.

Run:  cd backend && pytest tests/test_brand_graph_research.py -q
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.fashion.brand_graph_research import (
    enrich_brand,
    judge_brand,
    log_rows,
    parse_json_array,
    parse_json_object,
    propose_and_vet,
    record_decision,
    summarize_report,
    vet_brands,
)

_DRAKES = {
    "brand": "drakes",
    "full_name": "Drake's",
    "tier": "premium",
    "price_range": "$150-400",
    "taste_directions": ["classic", "prep"],
    "best_categories": ["knitwear", "shirts"],
    "skip_categories": ["streetwear"],
    "url": "https://www.drakes.com",
    "source_why": "London heritage knit + ties",
    "confidence": "high",
}

# A clearly-synthetic brand guaranteed never to be in the real graph, so dedup
# yields NEW regardless of how many brands the live graph happens to hold. Tests
# that assert the NEW/enrich/judge path use this instead of a real brand like
# Drake's (which now lives in the graph).
_NEW = {
    "brand": "zzztest_madeup_brand",
    "full_name": "ZZZ Test Madeup Brand",
    "tier": "premium",
    "price_range": "$150-400",
    "taste_directions": ["classic", "prep"],
    "best_categories": ["knitwear", "shirts"],
    "skip_categories": ["streetwear"],
    "url": "https://www.zzztest-madeup-brand.example",
    "source_why": "synthetic fixture; never a real brand in the graph",
    "confidence": "high",
}


def _completer_returning(payload):
    text = json.dumps(payload)

    async def _fn(prompt: str) -> str:
        return text

    return _fn


_GOOD_JUDGMENT = {
    "is_real": True,
    "legitimacy_note": "established London maker with its own stores",
    "worth_adding": True,
    "recommendation": "add",
    "eura_take": "the reference point for old-money knitwear",
    "confidence": "high",
    "reason": "distinctive and genuinely good at knit",
}


def _smart_completer(*, batch=None, enrich=None, judgment=None, refine=None):
    """Routes by prompt: judge -> judgment, refine -> corrected record, enrich ->
    candidate, generation -> batch array. Lets one fake serve a full pipeline."""

    async def _fn(prompt: str) -> str:
        if '"is_real"' in prompt:
            return json.dumps(judgment if judgment is not None else _GOOD_JUDGMENT)
        if "Correct this brand record" in prompt:
            return json.dumps(refine if refine is not None else {})
        if "cataloguing a menswear brand" in prompt:
            return json.dumps(enrich if enrich is not None else {})
        return json.dumps(batch if batch is not None else [])

    return _fn


def _searcher_returning(*results):
    """Fake Tavily searcher (sync). Pass dicts with url/content; none -> 0 sources."""

    def _fn(name):
        return {"success": True, "results": list(results)}

    return _fn


def test_parse_json_array_tolerates_fences_and_prose():
    raw = 'Here you go:\n```json\n[{"brand": "x"}, {"brand": "y"}]\n```'
    out = parse_json_array(raw)
    assert [d["brand"] for d in out] == ["x", "y"]


def test_parse_json_object_sets_slug_from_name():
    obj = parse_json_object('{"full_name": "Red Wing", "tier": "premium"}', fallback_name="Red Wing")
    assert obj["brand"] == "red_wing"


def test_parse_json_array_returns_empty_on_garbage():
    assert parse_json_array("the model refused to answer") == []


def test_propose_and_vet_with_fake_completer():
    uniqlo = {
        "brand": "uniqlo",
        "full_name": "Uniqlo",
        "tier": "entry",
        "price_range": "$10-50",
        "taste_directions": ["minimalist"],
        "best_categories": ["basics"],
    }
    completer = _completer_returning([_NEW, uniqlo])
    report = asyncio.run(propose_and_vet("old-money knit", count=2, completer=completer))
    statuses = {r["brand"]: r["status"] for r in report["rows"]}
    assert statuses["zzztest_madeup_brand"] == "NEW"  # synthetic — never in the graph
    assert statuses["uniqlo"] == "DUP"  # already in the real graph
    assert report["aesthetic"] == "old-money knit"


def test_vet_brands_enriches_names():
    # Eura "enriches" the name -> the fake completer returns a full synthetic record.
    completer = _completer_returning(_NEW)
    report = asyncio.run(vet_brands(["ZZZ Test Madeup Brand"], completer=completer))
    assert report["rows"][0]["status"] == "NEW"
    assert report["rows"][0]["brand"] == "zzztest_madeup_brand"


def test_vet_brands_accepts_dicts_without_llm():
    # Structure-only pass (with_judgment=False) needs no completer at all.
    report = asyncio.run(vet_brands([_NEW], with_judgment=False))
    assert report["rows"][0]["status"] == "NEW"
    assert "judgment" not in report["rows"][0]


def test_vet_brands_stage_writes_keepers_as_coverage(tmp_path):
    # The 'curated household-name list -> stage as coverage' path: each staged
    # record carries Eura's own take; user_take stays blank (you add it later).
    staging = tmp_path / "s.jsonl"
    completer = _smart_completer(enrich={**_NEW, "confidence": "high"}, judgment={**_GOOD_JUDGMENT})
    report = asyncio.run(vet_brands(["ZZZ Test Madeup Brand"], completer=completer, stage=True, staging_path=staging))
    assert report["staged"]["brands"] == ["zzztest_madeup_brand"]
    rec = next(json.loads(x) for x in staging.read_text(encoding="utf-8").splitlines() if x.strip())
    assert rec["eura_take"] == _GOOD_JUDGMENT["eura_take"]  # Eura's own
    assert rec.get("user_take", "") == ""  # yours stays blank until you vouch


def test_judge_brand_returns_normalized_judgment():
    j = asyncio.run(judge_brand(_DRAKES, completer=_smart_completer()))
    assert j["is_real"] is True
    assert j["worth_adding"] is True
    assert j["recommendation"] == "add"
    assert j["dropship_flag"] is False
    assert j["eura_take"]  # Eura's own generated opinion


def test_judge_brand_dropship_blocklist_overrides_model():
    # Even if the model insists it's a real, add-worthy brand, the deterministic
    # blocklist wins for a known dropshipper.
    dropship = {"brand": "pomuyoo", "full_name": "Pomuyoo", "url": "https://pomuyoo.com"}
    lying_model = _smart_completer(judgment={**_GOOD_JUDGMENT, "is_real": True, "recommendation": "add"})
    j = asyncio.run(judge_brand(dropship, completer=lying_model))
    assert j["is_real"] is False
    assert j["recommendation"] == "reject"
    assert j["dropship_flag"] is True


def test_propose_and_vet_attaches_judgment_to_new_rows():
    completer = _smart_completer(batch=[_NEW])
    report = asyncio.run(propose_and_vet("old-money knit", count=1, completer=completer))
    new_row = next(r for r in report["rows"] if r["status"] == "NEW")
    assert new_row["judgment"]["recommendation"] == "add"
    assert new_row["judgment"]["is_real"] is True


def test_vet_names_enriches_then_judges():
    completer = _smart_completer(enrich=_NEW)
    report = asyncio.run(vet_brands(["ZZZ Test Madeup Brand"], completer=completer))
    row = report["rows"][0]
    assert row["status"] == "NEW"
    assert row["judgment"]["worth_adding"] is True


def test_enrich_brand_returns_candidate():
    completer = _completer_returning(_DRAKES)
    obj = asyncio.run(enrich_brand("Drake's", completer=completer))
    assert obj["brand"] == "drakes" and obj["tier"] == "premium"


def test_vetting_log_roundtrip(tmp_path):
    log = tmp_path / "vet.jsonl"
    completer = _completer_returning([_DRAKES])
    report = asyncio.run(propose_and_vet("x", count=1, completer=completer))
    n = log_rows(report, source="test", path=log)
    assert n == 1
    record_decision("drakes", "accept", note="good fit", path=log)
    lines = [json.loads(x) for x in log.read_text(encoding="utf-8").splitlines()]
    assert lines[0]["brand"] == "drakes" and lines[0]["decision"] is None
    assert lines[1]["decision"] == "accept"


def test_record_decision_rejects_bad_verdict(tmp_path):
    out = record_decision("drakes", "maybe", path=tmp_path / "v.jsonl")
    assert "error" in out


def test_summarize_report_groups_vouch_known_skipped():
    report = {
        "aesthetic": "heritage",
        "summary": {"total": 3, "new": 2, "dup": 1, "invalid": 0},
        "rows": [
            {
                "status": "NEW",
                "brand": "filson",
                "full_name": "Filson",
                "candidate": {"tier": "premium", "price_range": "$100-400", "editorial_sources": 5},
                "judgment": {"recommendation": "add", "eura_take": "heritage workwear"},
            },
            {
                "status": "NEW",
                "brand": "vans",
                "full_name": "Vans",
                "candidate": {"tier": "accessible", "price_range": "$50-90"},
                "judgment": {"recommendation": "watch", "eura_take": "skate staple"},
            },
            {
                "status": "DUP",
                "brand": "uniqlo",
                "full_name": "Uniqlo",
                "dedup": "duplicate",
                "dedup_detail": "already in graph",
                "candidate": {},
                "judgment": {},
            },
        ],
    }
    md = summarize_report(report)
    assert "# Brand intake — heritage" in md
    assert "## Eura's picks — 1 (distinctive — vouch if you wear them)" in md and "Filson" in md
    assert "## Known staples — 1 (merge as coverage)" in md and "Vans" in md
    assert "## Skipped — 1" in md and "Uniqlo" in md
    assert "5 sources" in md and "heritage workwear" in md  # Eura's take shown
    # the legend (two-take definitions) + the tool order are embedded in the doc.
    assert "**eura_take**" in md and "**user_take**" in md and "needs deep check" in md
    assert "How to use these tools, in order" in md and "vouch_brand" in md


def test_intake_guide_has_definitions_and_order():
    from services.fashion.brand_graph_research import intake_guide

    g = intake_guide()
    assert "eura_take" in g and "user_take" in g and "Skipped" in g
    assert "merge_staging" in g and "list_brands" in g and "vouch_brand" in g


def test_vouch_brand_new_brand_sources_and_merges(tmp_path):
    # Case C: brand isn't in graph or staging -> Eura enriches + forms HER take, you
    # add yours, it merges carrying both. Offline via fake completer.
    from services.fashion.brand_graph_research import vouch_brand

    staging, graph = tmp_path / "s.jsonl", tmp_path / "g.jsonl"
    staging.write_text("", encoding="utf-8")
    graph.write_text("", encoding="utf-8")
    completer = _smart_completer(enrich={**_DRAKES, "confidence": "high"}, judgment={**_GOOD_JUDGMENT})
    out = asyncio.run(
        vouch_brand(
            "Drake's",
            "Best knit I own.",
            completer=completer,
            searcher=_searcher_returning(),  # offline, deterministic
            staging_path=staging,
            graph_path=graph,
        )
    )
    assert out["ok"] is True
    g0 = next(json.loads(x) for x in graph.read_text(encoding="utf-8").splitlines() if x.strip())
    assert g0["brand"] == "drakes"
    assert g0["user_take"] == "Best knit I own."  # yours
    assert g0["eura_take"] == _GOOD_JUDGMENT["eura_take"]  # Eura's own, generated


def test_vouch_brand_requires_user_take():
    from services.fashion.brand_graph_research import vouch_brand

    out = asyncio.run(vouch_brand("Drake's", "  "))
    assert out["ok"] is False and "user_take" in out["reason"]


# --- value tier + grounding -----------------------------------------------------


def test_judge_brand_value_tier_real_but_not_vouch():
    # A genuine VALUE brand (cider is in VALUE_BRANDS). SHEIN used to sit here, but
    # 8966acb moved it to LOW_CREDIBILITY — see the low-cred test below. This test
    # now exercises the value path with a brand that is actually in that set.
    cider = {"brand": "cider", "full_name": "Cider", "url": "https://shopcider.com", "tier": "value"}
    # Even if the model gushed, value rules apply: real, caveated, not a vouch.
    j = asyncio.run(judge_brand(cider, completer=_smart_completer(judgment={**_GOOD_JUDGMENT})))
    assert j["is_real"] is True  # it's real (ships the cheap thing)
    assert j["worth_adding"] is False  # but never a taste vouch
    assert j["recommendation"] == "watch"
    assert j["value_tier"] is True
    assert j["caveat"]  # carries the honest preface
    assert j["dropship_flag"] is False  # value != scam


def test_judge_brand_low_credibility_real_but_not_vouch():
    # SHEIN's current classification (8966acb moved it value -> LOW_CREDIBILITY).
    # Regression guard for the gap that made this whole thing fail: with no low-cred
    # override, judge_brand fell through to the model here and returned the gushing
    # _GOOD_JUDGMENT's worth_adding=True — SHEIN was vouchable. It must not be.
    shein = {"brand": "shein", "full_name": "SHEIN", "url": "https://shein.com", "tier": "value"}
    j = asyncio.run(judge_brand(shein, completer=_smart_completer(judgment={**_GOOD_JUDGMENT})))
    assert j["is_real"] is True  # real goods
    assert j["worth_adding"] is False  # deterministic — the model does not get to vouch it
    assert j["recommendation"] == "watch"  # known, never surfaced as a vouch
    assert j["low_credibility_flag"] is True
    assert j["value_tier"] is False  # low-cred is its own tier, not the value caveat tier
    assert j["dropship_flag"] is False  # untrusted != scam
    assert j["caveat"]  # still carries the honest preface


def test_real_common_brand_never_rejected_becomes_watch():
    # The model rejects a real, common brand for being generic -> Eura must still
    # KNOW it: reject is for not-real/scam only, so it downgrades to 'watch'.
    vans = {"brand": "vans", "full_name": "Vans", "url": "https://www.vans.com"}
    judged = _smart_completer(judgment={**_GOOD_JUDGMENT, "is_real": True, "recommendation": "reject"})
    j = asyncio.run(judge_brand(vans, completer=judged))
    assert j["is_real"] is True
    assert j["recommendation"] == "watch"  # known, not excluded


def test_judge_brand_scam_still_beats_value_and_model():
    pomuyoo = {"brand": "pomuyoo", "full_name": "Pomuyoo", "url": "https://pomuyoo.com"}
    j = asyncio.run(judge_brand(pomuyoo, completer=_smart_completer(judgment={**_GOOD_JUDGMENT})))
    assert j["is_real"] is False and j["recommendation"] == "reject"
    assert j["dropship_flag"] is True
    assert j["value_tier"] is False


def test_enrich_skips_grounding_when_confident():
    called = {"n": 0}

    def _searcher(name):
        called["n"] += 1
        return {"results": []}

    completer = _smart_completer(enrich={**_DRAKES, "confidence": "high"})
    out = asyncio.run(enrich_brand("Drake's", completer=completer, searcher=_searcher))
    assert called["n"] == 0  # high confidence -> no Tavily call
    assert "editorial_sources" not in out


def test_enrich_grounds_low_confidence_and_refines():
    low = {**_DRAKES, "confidence": "low", "price_range": "$0-0"}
    completer = _smart_completer(enrich=low, refine={"price_range": "$150-400", "confidence": "medium"})
    searcher = _searcher_returning(
        {"url": "https://permanentstyle.com/drakes", "content": "Drake's is a premium London maker..."}
    )
    out = asyncio.run(enrich_brand("Drake's", completer=completer, searcher=searcher))
    assert out["editorial_sources"] == 1
    assert out["sources"] == ["https://permanentstyle.com/drakes"]
    assert out["price_range"] == "$150-400"  # refined from the source, not the guess
    assert out.get("needs_deep_check") is not True


def test_enrich_grounding_unavailable_is_not_a_footprint():
    # No TAVILY_API_KEY / error: grounding couldn't run -> must NOT claim 0 footprint
    # or a deep-check (that would mislabel every brand "obscure" when offline).
    def _unavailable(name):
        return {"success": False, "results": [], "unavailable": True}

    low = {**_DRAKES, "confidence": "low"}
    out = asyncio.run(enrich_brand("Drake's", completer=_smart_completer(enrich=low), searcher=_unavailable))
    assert out.get("grounded") is False
    assert "editorial_sources" not in out
    assert out.get("needs_deep_check") is not True


def test_enrich_zero_footprint_flags_deep_check():
    low = {**_DRAKES, "full_name": "Obscuro Label", "brand": "obscuro_label", "confidence": "low"}
    completer = _smart_completer(enrich=low)
    out = asyncio.run(enrich_brand("Obscuro Label", completer=completer, searcher=_searcher_returning()))
    assert out["editorial_sources"] == 0
    assert out["needs_deep_check"] is True  # 0 sources -> escalate to Kimi (reported)


def test_footprint_reported_not_punitive_in_judgment():
    # editorial_sources=0 must NOT auto-flip is_real; it's surfaced for the human.
    cand = {"brand": "obscuro_label", "full_name": "Obscuro Label", "editorial_sources": 0, "needs_deep_check": True}
    j = asyncio.run(judge_brand(cand, completer=_smart_completer(judgment={**_GOOD_JUDGMENT, "is_real": True})))
    assert j["editorial_sources"] == 0
    assert j["needs_deep_check"] is True
    assert j["is_real"] is True  # footprint reported, not punitive
