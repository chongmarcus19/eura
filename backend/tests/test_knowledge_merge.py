"""Offline tests for the knowledge-rule merge — the mirror of test_brand_graph_merge.

Proves a staged rule lands in entries.jsonl (intake metadata stripped), invalid/dup
records stay behind in staging, and dry_run writes nothing. No network, no LLM.

Run:  cd backend && pytest tests/test_knowledge_merge.py -q
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.fashion.knowledge_merge import merge_knowledge_staging

_VALID_RULE = {
    "type": "directive",
    "domain": "fit",
    "rule": "mens_jeans_default_straight_not_skinny",
    "insight": "straight default",
    "mart_rule": {
        "applies_to": {"categories": ["jeans"], "gender_scope": "men"},
        "fit_default": "straight",
        "query_hint": "straight fit",
        "exclude_terms": ["skinny", "slim"],
    },
    "_review": {"status": "staged", "approved_by": None},
}


def _write(path: Path, records: list[dict]) -> None:
    path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records), encoding="utf-8")


def _read(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def test_merges_valid_rule_strips_review_and_empties_staging(tmp_path):
    staging, entries = tmp_path / "staging.jsonl", tmp_path / "entries.jsonl"
    _write(staging, [_VALID_RULE])
    _write(entries, [])  # empty corpus
    rep = merge_knowledge_staging(staging, entries)
    assert rep["counts"] == {"merged": 1, "invalid": 0, "dup": 0}
    landed = _read(entries)
    assert len(landed) == 1
    assert landed[0]["rule"] == "mens_jeans_default_straight_not_skinny"
    assert "_review" not in landed[0]  # intake metadata stripped
    assert landed[0]["mart_rule"]["fit_default"] == "straight"  # mart block preserved
    assert _read(staging) == []  # merged record left staging


def test_dup_rule_id_stays_in_staging(tmp_path):
    staging, entries = tmp_path / "staging.jsonl", tmp_path / "entries.jsonl"
    _write(staging, [_VALID_RULE])
    _write(entries, [{"rule": "mens_jeans_default_straight_not_skinny", "type": "directive"}])
    rep = merge_knowledge_staging(staging, entries)
    assert rep["counts"]["dup"] == 1 and rep["counts"]["merged"] == 0
    assert len(_read(entries)) == 1  # nothing appended
    assert len(_read(staging)) == 1  # the dup is kept in staging


def test_invalid_rule_without_id_stays_behind(tmp_path):
    staging, entries = tmp_path / "staging.jsonl", tmp_path / "entries.jsonl"
    _write(staging, [{"type": "directive", "insight": "no rule id"}])
    _write(entries, [])
    rep = merge_knowledge_staging(staging, entries)
    assert rep["counts"]["invalid"] == 1 and rep["counts"]["merged"] == 0
    assert _read(entries) == []
    assert len(_read(staging)) == 1


def test_malformed_mart_rule_is_invalid(tmp_path):
    staging, entries = tmp_path / "staging.jsonl", tmp_path / "entries.jsonl"
    bad = {**_VALID_RULE, "mart_rule": {"applies_to": {"categories": [], "gender_scope": "men"}}}
    _write(staging, [bad])  # empty categories -> _coerce_rule returns None
    _write(entries, [])
    rep = merge_knowledge_staging(staging, entries)
    assert rep["counts"]["invalid"] == 1 and rep["counts"]["merged"] == 0


def test_dry_run_writes_nothing(tmp_path):
    staging, entries = tmp_path / "staging.jsonl", tmp_path / "entries.jsonl"
    _write(staging, [_VALID_RULE])
    _write(entries, [])
    rep = merge_knowledge_staging(staging, entries, dry_run=True)
    assert rep["counts"]["merged"] == 1 and rep["dry_run"] is True
    assert _read(entries) == []  # nothing written
    assert len(_read(staging)) == 1  # staging untouched
