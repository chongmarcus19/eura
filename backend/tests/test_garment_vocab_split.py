"""Unit tests for split_shop_requests — the multi-item shop-request splitter (board Problem 5).

Pure function, no LLM/DB/network. Pins that only a conjunction/comma separates items, so a
compound single garment ("chelsea boots", "trench coat") never false-splits, while a genuine
two-item request ("shirt and some pants") yields two segments.

Run:  cd backend && pytest tests/test_garment_vocab_split.py -q
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from services.mart.garment_vocab import split_shop_requests


@pytest.mark.parametrize(
    "text,expected_len",
    [
        # genuine multi-item -> 2+ segments
        ("find me a shirt and some pants", 2),
        ("find me a shirt and some slim chinos", 2),
        ("a jacket plus a scarf", 2),
        ("jacket, scarf, and boots", 3),
        ("i want a tee and also a cap", 2),
        # every declared separator splits (regression guard on _CONJ_SPLIT_RE)
        ("a shirt & some pants", 2),
        ("grab a hoodie then some boots", 2),
        ("a blazer as well as a belt", 2),
        # single item / compound single garment -> 1 segment (NO false split)
        ("chelsea boots", 1),
        ("trench coat", 1),
        ("a navy blazer", 1),
        ("find me a heavyweight overshirt", 1),
        ("black and navy overshirt", 1),  # color conjunction, one garment
        # no garment at all -> 0 segments
        ("what should i wear tonight", 0),
        ("black and navy", 0),
        ("", 0),
    ],
)
def test_split_shop_requests_len(text, expected_len):
    assert len(split_shop_requests(text)) == expected_len


def test_split_shop_requests_preserves_second_segment_phrase():
    """The second segment keeps its style adjectives (full phrase, not a bare noun)."""
    segs = split_shop_requests("find me a shirt and some slim chinos")
    assert segs[0] == "find me a shirt"
    assert segs[1] == "some slim chinos"
