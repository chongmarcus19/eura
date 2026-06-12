"""Unit tests for the staging->graph merge (add-only policy).

All file I/O is against tmp_path — the real brand_graph.jsonl is never touched.

Run:  cd backend && pytest tests/test_brand_graph_merge.py -q
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.fashion.brand_graph_merge import accept_brand, list_pending_vouches, merge_staging, stage_report


def _cand(slug, rec, **over):
    c = {
        "brand": slug,
        "full_name": slug.replace("_", " ").title(),
        "tier": "premium",
        "price_range": "$100-400",
        "taste_directions": ["classic"],
        "best_categories": ["outerwear"],
        "editorial_sources": 5,
        "sources": [f"https://{slug}.com"],
    }
    c.update(over)
    return {
        "status": "NEW",
        "brand": slug,
        "full_name": c["full_name"],
        "dedup": "new",
        "errors": [],
        "candidate": c,
        "judgment": {"is_real": True, "recommendation": rec, "eura_view": f"{slug} take"},
    }


def _base(slug, rec="watch", **over):
    r = {
        "brand": slug,
        "full_name": slug.title(),
        "tier": "premium",
        "price_range": "$100-300",
        "taste_directions": ["classic"],
        "best_categories": ["boots"],
        "eura_take": "",
        "quality_note": "",
        "_review": {"recommendation": rec, "editorial_sources": 5},
        "editorial_sources": 5,
        "sources": ["https://x.com"],
    }
    r.update(over)
    return r


def _write(path, records):
    path.write_text("\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")


def test_watch_merges_with_blank_voice(tmp_path):
    staging, graph = tmp_path / "s.jsonl", tmp_path / "g.jsonl"
    _write(staging, [_base("vans", "watch")])
    graph.write_text("", encoding="utf-8")
    report = merge_staging(staging, graph)
    assert report["counts"]["merged"] == 1
    assert "vans" in report["merged"]
    # staging emptied; graph has vans WITHOUT intake metadata.
    assert _read(staging) == []
    g = _read(graph)
    assert g[0]["brand"] == "vans"
    assert "_review" not in g[0] and "editorial_sources" not in g[0] and "sources" not in g[0]


def test_add_without_take_is_pending(tmp_path):
    staging, graph = tmp_path / "s.jsonl", tmp_path / "g.jsonl"
    _write(staging, [_base("filson", "add")])  # add + blank eura_take
    graph.write_text("", encoding="utf-8")
    report = merge_staging(staging, graph)
    assert report["counts"]["merged"] == 0
    assert report["counts"]["pending"] == 1
    assert _read(staging)[0]["brand"] == "filson"  # left in staging


def test_add_with_take_merges(tmp_path):
    staging, graph = tmp_path / "s.jsonl", tmp_path / "g.jsonl"
    _write(staging, [_base("filson", "add", eura_take="Heritage workwear that earns its keep.")])
    graph.write_text("", encoding="utf-8")
    report = merge_staging(staging, graph)
    assert "filson" in report["merged"]


def test_dup_is_skipped(tmp_path):
    staging, graph = tmp_path / "s.jsonl", tmp_path / "g.jsonl"
    _write(staging, [_base("uniqlo", "watch")])
    graph.write_text(json.dumps({"brand": "uniqlo"}) + "\n", encoding="utf-8")
    report = merge_staging(staging, graph)
    assert report["counts"]["merged"] == 0 and report["counts"]["dup"] == 1
    assert _read(staging)[0]["brand"] == "uniqlo"  # kept


def test_invalid_is_skipped(tmp_path):
    staging, graph = tmp_path / "s.jsonl", tmp_path / "g.jsonl"
    _write(staging, [_base("bad", "watch", tier="mythical")])  # bad tier
    graph.write_text("", encoding="utf-8")
    report = merge_staging(staging, graph)
    assert report["counts"]["invalid"] == 1 and report["counts"]["merged"] == 0


def test_dry_run_writes_nothing(tmp_path):
    staging, graph = tmp_path / "s.jsonl", tmp_path / "g.jsonl"
    _write(staging, [_base("vans", "watch")])
    graph.write_text("", encoding="utf-8")
    report = merge_staging(staging, graph, dry_run=True)
    assert report["counts"]["merged"] == 1  # would merge
    assert _read(graph) == [] and len(_read(staging)) == 1  # but nothing written


def test_accept_brand_authors_then_merges(tmp_path):
    staging, graph = tmp_path / "s.jsonl", tmp_path / "g.jsonl"
    _write(staging, [_base("filson", "add")])  # add, no take yet
    graph.write_text("", encoding="utf-8")
    out = accept_brand("filson", eura_take="The real thing.", staging_path=staging, graph_path=graph)
    assert out["ok"] is True
    g = _read(graph)
    assert g[0]["brand"] == "filson" and g[0]["eura_take"] == "The real thing."


def test_backup_written_before_graph_change(tmp_path):
    staging, graph = tmp_path / "s.jsonl", tmp_path / "g.jsonl"
    _write(staging, [_base("vans", "watch")])
    graph.write_text(json.dumps({"brand": "old"}) + "\n", encoding="utf-8")
    merge_staging(staging, graph)
    assert (tmp_path / "g.jsonl.bak").exists()


def test_stage_report_writes_keepers_with_review(tmp_path):
    staging = tmp_path / "s.jsonl"
    report = {
        "rows": [
            _cand("filson", "add"),
            _cand("vans", "watch"),
            {
                "status": "DUP",
                "brand": "uniqlo",
                "dedup": "duplicate",
                "candidate": {"brand": "uniqlo"},
                "judgment": {},
            },
            {
                "status": "NEW",
                "brand": "junk",
                "candidate": {"brand": "junk"},
                "judgment": {"is_real": False, "recommendation": "reject"},
            },
        ]
    }
    out = stage_report(report, staging_path=staging)
    assert out["staged"] == 2 and set(out["brands"]) == {"filson", "vans"}  # DUP + not-real skipped
    recs = {r["brand"]: r for r in _read(staging)}
    assert recs["filson"]["eura_take"] == "" and recs["filson"]["_review"]["recommendation"] == "add"
    assert recs["filson"]["_review"]["sources"] == ["https://filson.com"]


def test_stage_report_dedups_against_existing_staging(tmp_path):
    staging = tmp_path / "s.jsonl"
    stage_report({"rows": [_cand("filson", "add")]}, staging_path=staging)
    out = stage_report({"rows": [_cand("filson", "add"), _cand("barbour", "add")]}, staging_path=staging)
    assert out["brands"] == ["barbour"]  # filson already staged
    assert len(_read(staging)) == 2


def test_list_pending_vouches_only_unauthored_adds(tmp_path):
    staging = tmp_path / "s.jsonl"
    stage_report(
        {"rows": [_cand("filson", "add"), _cand("vans", "watch"), _cand("barbour", "add")]}, staging_path=staging
    )
    # author barbour -> it leaves the pending list; vans is 'watch' so never on it.
    accept_brand("barbour", eura_take="The waxed jacket.", staging_path=staging, graph_path=tmp_path / "g.jsonl")
    pending = list_pending_vouches(staging_path=staging)
    assert [p["brand"] for p in pending] == ["filson"]
    assert pending[0]["eura_view"] == "filson take" and pending[0]["sources"] == ["https://filson.com"]


def _read(path):
    if not Path(path).exists():
        return []
    return [json.loads(x) for x in Path(path).read_text(encoding="utf-8").splitlines() if x.strip()]
