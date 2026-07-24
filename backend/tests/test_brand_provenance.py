"""Unit tests for brand provenance: nothing lands in the curated graph unlabelled,
and the by-hand vetting pass is recordable and resumable.

All file I/O is against tmp_path — the real brand_graph.jsonl is never touched.

Run:  cd backend && pytest tests/test_brand_provenance.py -q
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.fashion.brand_graph_merge import add_user_take, list_brands, merge_record, merge_staging
from services.fashion.brand_graph_normalize import normalize_entry
from services.fashion.brand_provenance import (
    FIELD,
    SOURCES,
    assert_stamped,
    backfill,
    is_vetted,
    mark_vetted,
    report,
    source_of,
    stamp,
)


def _rec(slug, **over):
    r = {
        "brand": slug,
        "full_name": slug.replace("_", " ").title(),
        "tier": "premium",
        "price_range": "$100-300",
        "taste_directions": ["classic"],
        "best_categories": ["boots"],
        "eura_take": f"Eura on {slug}.",
        "user_take": "",
    }
    r.update(over)
    return r


def _write(path, records):
    path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in records) + "\n", encoding="utf-8")


def _read(path):
    return [json.loads(ln) for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]


# --- the writer stamps: a brand cannot land unlabelled --------------------------


def test_merge_staging_stamps_every_merged_row(tmp_path):
    staging, graph = tmp_path / "staging.jsonl", tmp_path / "graph.jsonl"
    _write(staging, [_rec("alden"), _rec("viberg")])
    graph.write_text("", encoding="utf-8")

    merge_staging(staging, graph)

    rows = _read(graph)
    assert len(rows) == 2
    for row in rows:
        assert row[FIELD]["source"] == "auto_imported"
        assert row[FIELD]["added_at"]  # dated on the way in
        assert not is_vetted(row)  # the writer never claims a human looked


def test_merge_record_stamps_and_honours_explicit_source(tmp_path):
    graph = tmp_path / "graph.jsonl"
    graph.write_text("", encoding="utf-8")

    assert merge_record(_rec("drakes"), graph_path=graph, source="cc_generated")["ok"]

    assert _read(graph)[0][FIELD]["source"] == "cc_generated"


def test_human_authored_take_is_labelled_founder_authored(tmp_path):
    """A record carrying a user_take was written by a person — that is an observation
    about the record in hand, not an inference about history."""
    staging, graph = tmp_path / "staging.jsonl", tmp_path / "graph.jsonl"
    _write(staging, [_rec("alden", user_take="I wear these."), _rec("viberg")])
    graph.write_text("", encoding="utf-8")

    merge_staging(staging, graph)

    by_slug = {r["brand"]: source_of(r) for r in _read(graph)}
    assert by_slug == {"alden": "founder_authored", "viberg": "auto_imported"}


def test_intake_cannot_forge_a_vouch(tmp_path):
    """Provenance is decided by the writer, not by the payload: a staged record that
    arrives pre-stamped founder_authored + vetted is overwritten on the way in."""
    staging, graph = tmp_path / "staging.jsonl", tmp_path / "graph.jsonl"
    forged = _rec("sketchy")
    forged[FIELD] = {"source": "founder_authored", "added_at": "1999-01-01", "vetted_by": "nobody", "vetted_at": "x"}
    _write(staging, [forged])
    graph.write_text("", encoding="utf-8")

    merge_staging(staging, graph)

    row = _read(graph)[0]
    assert source_of(row) == "auto_imported"
    assert not is_vetted(row)


def test_assert_stamped_rejects_an_unlabelled_record():
    with pytest.raises(ValueError):
        assert_stamped(_rec("nolabel"))
    with pytest.raises(ValueError):
        assert_stamped({**_rec("bogus"), FIELD: {"source": "made_up"}})


def test_stamp_rejects_a_source_outside_the_vocabulary():
    with pytest.raises(ValueError):
        stamp(_rec("x"), "vibes")


def test_provenance_survives_normalization(tmp_path):
    """brand_edge_merge normalizes every entry and rewrites the graph in place — the
    block must not be dropped on the way through."""
    stamped = stamp(_rec("alden"), "auto_imported")
    assert normalize_entry(stamped)[FIELD] == stamped[FIELD]


# --- the backfill: all existing rows are `unvetted`, nothing else changes -------


def test_backfill_stamps_every_row_unvetted_and_touches_nothing_else(tmp_path):
    graph = tmp_path / "graph.jsonl"
    before = [_rec("uniqlo"), _rec("hm"), _rec("cos")]
    _write(graph, before)

    res = backfill(graph)

    assert res == {"total": 3, "stamped": 3, "brands": ["uniqlo", "hm", "cos"], "dry_run": False}
    for original, row in zip(before, _read(graph), strict=True):
        assert row[FIELD] == {"source": "unvetted", "added_at": "", "vetted_by": "", "vetted_at": ""}
        assert {k: v for k, v in row.items() if k != FIELD} == original  # every other field verbatim


def test_backfill_leaves_already_stamped_rows_alone(tmp_path):
    graph = tmp_path / "graph.jsonl"
    labelled = stamp(_rec("alden"), "cc_generated")
    _write(graph, [labelled, _rec("viberg")])

    res = backfill(graph)

    assert res["stamped"] == 1 and res["brands"] == ["viberg"]
    assert _read(graph)[0][FIELD] == labelled[FIELD]


def test_backfill_dry_run_writes_nothing(tmp_path):
    graph = tmp_path / "graph.jsonl"
    _write(graph, [_rec("uniqlo")])
    original = graph.read_text(encoding="utf-8")

    assert backfill(graph, dry_run=True)["stamped"] == 1
    assert graph.read_text(encoding="utf-8") == original


# --- the human pass: recordable, resumable, auditable ---------------------------


def test_mark_vetted_records_who_and_when(tmp_path):
    graph = tmp_path / "graph.jsonl"
    _write(graph, [_rec("uniqlo")])
    backfill(graph)

    res = mark_vetted("uniqlo", "wahab", at="2026-07-24", graph_path=graph)

    assert res["ok"]
    row = _read(graph)[0]
    assert is_vetted(row)
    assert row[FIELD]["vetted_by"] == "wahab" and row[FIELD]["vetted_at"] == "2026-07-24"
    # A founder who read it and kept it has vouched for it: unvetted -> founder_authored.
    assert source_of(row) == "founder_authored"


def test_mark_vetted_honours_a_declared_origin_and_keeps_a_known_one(tmp_path):
    graph = tmp_path / "graph.jsonl"
    _write(graph, [_rec("uniqlo"), stamp(_rec("alden"), "cc_generated")])
    backfill(graph)

    mark_vetted("uniqlo", "marcus", source="auto_imported", graph_path=graph)
    mark_vetted("alden", "marcus", graph_path=graph)

    by_slug = {r["brand"]: source_of(r) for r in _read(graph)}
    assert by_slug == {"uniqlo": "auto_imported", "alden": "cc_generated"}
    assert all(is_vetted(r) for r in _read(graph))


def test_mark_vetted_needs_a_human_and_a_real_brand(tmp_path):
    graph = tmp_path / "graph.jsonl"
    _write(graph, [_rec("uniqlo")])

    with pytest.raises(ValueError):
        mark_vetted("uniqlo", "  ", graph_path=graph)
    with pytest.raises(ValueError):
        mark_vetted("uniqlo", "wahab", source="vibes", graph_path=graph)
    assert mark_vetted("nope", "wahab", graph_path=graph) == {"ok": False, "reason": "'nope' not in the graph"}


def test_report_tracks_progress_and_the_worklist(tmp_path):
    graph = tmp_path / "graph.jsonl"
    _write(graph, [_rec("uniqlo"), _rec("hm"), _rec("cos")])
    backfill(graph)
    mark_vetted("hm", "wahab", graph_path=graph)

    rep = report(graph)

    assert rep["total"] == 3 and rep["vetted"] == 1 and rep["pending"] == 2
    assert rep["unstamped"] == 0
    assert rep["pending_brands"] == ["uniqlo", "cos"]
    assert rep["by_source"] == {"founder_authored": 1, "auto_imported": 0, "cc_generated": 0, "unvetted": 2}


def test_an_unstamped_row_reads_as_unvetted_never_as_vouched(tmp_path):
    graph = tmp_path / "graph.jsonl"
    _write(graph, [_rec("uniqlo"), {**_rec("hm"), FIELD: "not-a-block"}])

    rep = report(graph)

    assert rep["unstamped"] == 2 and rep["vetted"] == 0
    assert rep["by_source"]["unvetted"] == 2


def test_add_user_take_can_record_the_vetting_pass(tmp_path):
    graph = tmp_path / "graph.jsonl"
    _write(graph, [_rec("uniqlo"), _rec("hm")])
    backfill(graph)

    add_user_take("uniqlo", "I live in their oxfords.", graph_path=graph, vetted_by="wahab")
    add_user_take("hm", "Fine for a season.", graph_path=graph)

    by_slug = {r["brand"]: r for r in _read(graph)}
    assert is_vetted(by_slug["uniqlo"]) and by_slug["uniqlo"]["user_take"]
    assert not is_vetted(by_slug["hm"]) and by_slug["hm"]["user_take"]  # opt-in, not automatic


def test_list_brands_surfaces_the_vetting_state(tmp_path):
    graph = tmp_path / "graph.jsonl"
    _write(graph, [_rec("uniqlo"), _rec("hm")])
    backfill(graph)
    mark_vetted("hm", "marcus", graph_path=graph)

    rows = {r["brand"]: r for r in list_brands(graph_path=graph)}

    assert rows["uniqlo"]["provenance"] == "unvetted" and rows["uniqlo"]["vetted"] is False
    assert rows["hm"]["provenance"] == "founder_authored" and rows["hm"]["vetted"] is True


def test_source_vocabulary_is_the_agreed_four():
    assert set(SOURCES) == {"founder_authored", "auto_imported", "cc_generated", "unvetted"}
