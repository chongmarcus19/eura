"""Unit tests for the staging->graph merge + the user-take (vouch) model.

All file I/O is against tmp_path — the real brand_graph.jsonl is never touched.

Run:  cd backend && pytest tests/test_brand_graph_merge.py -q
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.fashion.brand_graph_merge import (
    add_user_take,
    list_brands,
    merge_record,
    merge_staging,
    stage_report,
    vouch_staged,
)


def _staged(slug, **over):
    """A staging record: graph-shaped, carries EURA's take, blank user_take."""
    r = {
        "brand": slug,
        "full_name": slug.replace("_", " ").title(),
        "tier": "premium",
        "price_range": "$100-300",
        "taste_directions": ["classic"],
        "best_categories": ["boots"],
        "eura_take": f"Eura on {slug}.",
        "user_take": "",
        "_review": {"recommendation": "watch", "sources": ["https://x.com"]},
        "editorial_sources": 5,
    }
    r.update(over)
    return r


def _row(slug, rec="watch", eura_take=None, **cand_over):
    c = {
        "brand": slug,
        "full_name": slug.replace("_", " ").title(),
        "tier": "premium",
        "price_range": "$100-300",
        "taste_directions": ["classic"],
        "best_categories": ["boots"],
        "editorial_sources": 5,
        "sources": [f"https://{slug}.com"],
    }
    c.update(cand_over)
    return {
        "status": "NEW",
        "brand": slug,
        "candidate": c,
        "judgment": {"is_real": True, "recommendation": rec, "eura_take": eura_take or f"Eura on {slug}."},
    }


def _write(path, records):
    path.write_text("\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")


def _read(path):
    if not Path(path).exists():
        return []
    return [json.loads(x) for x in Path(path).read_text(encoding="utf-8").splitlines() if x.strip()]


# --- merge_staging: everything valid merges as coverage (no add-only gate) -------


def test_merge_staging_merges_all_valid_as_coverage(tmp_path):
    staging, graph = tmp_path / "s.jsonl", tmp_path / "g.jsonl"
    _write(staging, [_staged("vans"), _staged("filson")])
    graph.write_text("", encoding="utf-8")
    report = merge_staging(staging, graph)
    assert report["counts"]["merged"] == 2
    assert _read(staging) == []  # all moved out
    g = {r["brand"]: r for r in _read(graph)}
    assert g["vans"]["eura_take"] == "Eura on vans."  # Eura's take rides along
    assert "_review" not in g["vans"] and "editorial_sources" not in g["vans"]  # metadata stripped


def test_merge_invalid_skipped(tmp_path):
    staging, graph = tmp_path / "s.jsonl", tmp_path / "g.jsonl"
    _write(staging, [_staged("bad", tier="mythical")])
    graph.write_text("", encoding="utf-8")
    report = merge_staging(staging, graph)
    assert report["counts"]["invalid"] == 1 and report["counts"]["merged"] == 0


def test_merge_dup_skipped(tmp_path):
    staging, graph = tmp_path / "s.jsonl", tmp_path / "g.jsonl"
    _write(staging, [_staged("uniqlo")])
    graph.write_text(json.dumps({"brand": "uniqlo"}) + "\n", encoding="utf-8")
    report = merge_staging(staging, graph)
    assert report["counts"]["dup"] == 1 and report["counts"]["merged"] == 0


def test_dry_run_writes_nothing(tmp_path):
    staging, graph = tmp_path / "s.jsonl", tmp_path / "g.jsonl"
    _write(staging, [_staged("vans")])
    graph.write_text("", encoding="utf-8")
    report = merge_staging(staging, graph, dry_run=True)
    assert report["counts"]["merged"] == 1  # would merge
    assert _read(graph) == [] and len(_read(staging)) == 1  # but nothing written


def test_backup_written_before_graph_change(tmp_path):
    staging, graph = tmp_path / "s.jsonl", tmp_path / "g.jsonl"
    _write(staging, [_staged("vans")])
    graph.write_text(json.dumps({"brand": "old"}) + "\n", encoding="utf-8")
    merge_staging(staging, graph)
    assert (tmp_path / "g.jsonl.bak").exists()


# --- stage_report: Eura's take rides onto each staged record; user_take blank -----


def test_stage_report_carries_eura_take_blank_user_take(tmp_path):
    staging = tmp_path / "s.jsonl"
    report = {
        "rows": [
            _row("filson", "add", eura_take="Heritage waxed canvas, buy once."),
            {"status": "NEW", "brand": "junk", "candidate": {"brand": "junk"}, "judgment": {"is_real": False}},
        ]
    }
    out = stage_report(report, staging_path=staging)
    assert out["brands"] == ["filson"]  # not-real skipped
    rec = _read(staging)[0]
    assert rec["eura_take"] == "Heritage waxed canvas, buy once."  # Eura's own take
    assert rec.get("user_take", "") == ""  # yours stays blank


# --- vouch (user_take): three cases -------------------------------------------


def test_add_user_take_in_place(tmp_path):
    graph = tmp_path / "g.jsonl"
    _write(graph, [{"brand": "vans", "full_name": "Vans", "eura_take": "Eura on vans."}])
    out = add_user_take("vans", "I skate in these, they last a season.", graph_path=graph)
    assert out["ok"] is True
    g = _read(graph)[0]
    assert g["user_take"].startswith("I skate") and g["eura_take"] == "Eura on vans."  # both present, separate


def test_add_user_take_no_clobber(tmp_path):
    graph = tmp_path / "g.jsonl"
    _write(graph, [{"brand": "vans", "user_take": "old note"}])
    blocked = add_user_take("vans", "new note", graph_path=graph)
    assert blocked["ok"] is False and "force" in blocked["reason"]
    forced = add_user_take("vans", "new note", graph_path=graph, force=True)
    assert forced["ok"] is True and _read(graph)[0]["user_take"] == "new note"


def test_vouch_staged_adds_user_take_and_merges(tmp_path):
    staging, graph = tmp_path / "s.jsonl", tmp_path / "g.jsonl"
    _write(staging, [_staged("filson")])
    graph.write_text("", encoding="utf-8")
    out = vouch_staged("filson", "My everyday jacket.", staging_path=staging, graph_path=graph)
    assert out["ok"] is True
    g = _read(graph)[0]
    assert g["user_take"] == "My everyday jacket." and g["eura_take"] == "Eura on filson."


def test_vouch_staged_not_in_staging_returns_error(tmp_path):
    staging, graph = tmp_path / "s.jsonl", tmp_path / "g.jsonl"
    staging.write_text("", encoding="utf-8")
    graph.write_text("", encoding="utf-8")
    out = vouch_staged("nope", "x", staging_path=staging, graph_path=graph)
    assert "error" in out  # caller falls through to the brand-new path


def test_merge_record_appends_new(tmp_path):
    graph = tmp_path / "g.jsonl"
    graph.write_text("", encoding="utf-8")
    rec = _staged("drakes")
    rec["user_take"] = "Best knit I own."
    out = merge_record(rec, graph_path=graph)
    assert out["ok"] is True
    g = _read(graph)[0]
    assert g["brand"] == "drakes" and g["user_take"] == "Best knit I own."
    assert "_review" not in g  # metadata stripped


# --- list_brands ---------------------------------------------------------------


def test_list_brands_names_and_user_take_flag(tmp_path):
    graph = tmp_path / "g.jsonl"
    _write(
        graph,
        [
            {"brand": "vans", "full_name": "Vans", "tier": "accessible", "user_take": "I skate."},
            {"brand": "filson", "full_name": "Filson", "tier": "premium"},
        ],
    )
    names = {b["brand"]: b for b in list_brands(graph_path=graph)}
    assert names["vans"]["has_user_take"] is True
    assert names["filson"]["has_user_take"] is False
