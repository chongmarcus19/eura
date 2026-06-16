"""Unit tests for brand-graph intake (generate->vet tooling).

Dedup runs against the real (read-only) graph singleton; validation + staging are
pure. No data is written to the live graph.

Run:  cd backend && pytest tests/test_brand_graph_intake.py -q
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.fashion.brand_graph_intake import (
    build_generation_prompt,
    dedup_check,
    review_batch,
    review_candidate,
    to_staging_record,
)

# A clearly-synthetic brand guaranteed never to be in the real graph, so dedup
# stays "new" regardless of how many brands the live graph happens to hold.
_NEW = {
    "brand": "zzztest_madeup_brand",
    "full_name": "ZZZ Test Madeup Brand",
    "tier": "premium",
    "price_range": "$150-400",
    "taste_directions": ["classic", "prep"],
    "best_categories": ["knitwear", "shirts", "accessories"],
    "skip_categories": ["streetwear"],
    "adjacencies": ["our_legacy"],
    "url": "https://www.zzztest-madeup-brand.example",
    "source_why": "synthetic fixture; never a real brand in the graph",
    "confidence": "high",
}

_GOOD = {
    "brand": "drakes",
    "full_name": "Drake's",
    "tier": "premium",
    "price_range": "$150-400",
    "taste_directions": ["classic", "prep"],
    "best_categories": ["knitwear", "shirts", "accessories"],
    "skip_categories": ["streetwear"],
    "adjacencies": ["our_legacy"],
    "url": "https://www.drakes.com",
    "source_why": "London heritage maker; the reference point for old-money knit + ties",
    "confidence": "high",
}


def _graph():
    from services.fashion.brand_graph import get_brand_graph

    return get_brand_graph()


def test_dedup_flags_existing_brand():
    verdict, _ = dedup_check({"brand": "uniqlo", "full_name": "Uniqlo"}, _graph())
    assert verdict == "duplicate"


def test_dedup_passes_new_brand():
    verdict, _ = dedup_check(_NEW, _graph())
    assert verdict == "new"


def test_review_candidate_new_is_clean():
    r = review_candidate(_NEW, _graph())
    assert r["status"] == "NEW"
    assert r["errors"] == []


def test_review_candidate_invalid_category_is_flagged():
    bad = {**_GOOD, "brand": "madeupco", "best_categories": ["space_suits"]}
    r = review_candidate(bad, _graph())
    assert r["status"] == "INVALID"
    assert any("space_suits" in e for e in r["errors"])


def test_review_candidate_existing_is_dup():
    dup = {**_GOOD, "brand": "uniqlo", "full_name": "Uniqlo"}
    r = review_candidate(dup, _graph())
    assert r["status"] == "DUP"


def test_review_batch_summary_counts():
    bad = {**_GOOD, "brand": "madeupco", "best_categories": ["space_suits"]}
    dup = {**_GOOD, "brand": "uniqlo"}
    out = review_batch([_NEW, bad, dup], _graph())
    assert out["summary"] == {"total": 3, "new": 1, "dup": 1, "invalid": 1}


def test_staging_record_blanks_voice_fields_and_keeps_intake():
    rec = to_staging_record(_GOOD)
    assert rec["eura_take"] == "" and rec["quality_note"] == ""  # author on acceptance
    assert rec["url"] == "https://www.drakes.com"
    assert rec["confidence"] == "high"
    assert rec["brand"] == "drakes"
    # voice fields land last so a merged line reads like an existing entry.
    assert list(rec)[-2:] == ["eura_take", "quality_note"]


def test_generation_prompt_carries_vocab_and_guardrails():
    prompt = build_generation_prompt("old-money heritage", count=40, graph=_graph())
    assert "knitwear" in prompt  # canonical category vocab inline
    assert "casual-default" in prompt  # taste vocab inline
    assert "uniqlo" in prompt  # existing slugs to avoid duplicating
    assert "eura_take" in prompt and "authored by a human" in prompt
    assert "40 menswear brand candidates" in prompt
