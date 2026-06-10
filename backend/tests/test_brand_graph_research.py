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
    "eura_view": "the reference point for old-money knitwear",
    "confidence": "high",
    "reason": "distinctive and genuinely good at knit",
}


def _smart_completer(*, batch=None, enrich=None, judgment=None):
    """Routes by prompt: judge prompts -> judgment, enrich prompts -> a candidate,
    generation prompts -> a batch array. Lets one fake serve a full pipeline."""

    async def _fn(prompt: str) -> str:
        if '"is_real"' in prompt:
            return json.dumps(judgment if judgment is not None else _GOOD_JUDGMENT)
        if "cataloguing a menswear brand" in prompt:
            return json.dumps(enrich if enrich is not None else {})
        return json.dumps(batch if batch is not None else [])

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
    completer = _completer_returning([_DRAKES, uniqlo])
    report = asyncio.run(propose_and_vet("old-money knit", count=2, completer=completer))
    statuses = {r["brand"]: r["status"] for r in report["rows"]}
    assert statuses["drakes"] == "NEW"
    assert statuses["uniqlo"] == "DUP"  # already in the real graph
    assert report["aesthetic"] == "old-money knit"


def test_vet_brands_enriches_names():
    # Eura "enriches" the name -> the fake completer returns a full Drake's record.
    completer = _completer_returning(_DRAKES)
    report = asyncio.run(vet_brands(["Drake's"], completer=completer))
    assert report["rows"][0]["status"] == "NEW"
    assert report["rows"][0]["brand"] == "drakes"


def test_vet_brands_accepts_dicts_without_llm():
    # Structure-only pass (with_judgment=False) needs no completer at all.
    report = asyncio.run(vet_brands([_DRAKES], with_judgment=False))
    assert report["rows"][0]["status"] == "NEW"
    assert "judgment" not in report["rows"][0]


def test_judge_brand_returns_normalized_judgment():
    j = asyncio.run(judge_brand(_DRAKES, completer=_smart_completer()))
    assert j["is_real"] is True
    assert j["worth_adding"] is True
    assert j["recommendation"] == "add"
    assert j["dropship_flag"] is False
    assert j["eura_view"]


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
    completer = _smart_completer(batch=[_DRAKES])
    report = asyncio.run(propose_and_vet("old-money knit", count=1, completer=completer))
    new_row = next(r for r in report["rows"] if r["status"] == "NEW")
    assert new_row["judgment"]["recommendation"] == "add"
    assert new_row["judgment"]["is_real"] is True


def test_vet_names_enriches_then_judges():
    completer = _smart_completer(enrich=_DRAKES)
    report = asyncio.run(vet_brands(["Drake's"], completer=completer))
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
