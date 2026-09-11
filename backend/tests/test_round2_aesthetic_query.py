"""Round 2 (L7) — an aesthetic label maps to the garments it means, not to workwear vocabulary.

Prod 2026-09-10: "can you find me some old money tops" became the query "heritage prep tailored
top"; the catalog answered with flannels and western shirts, and she rejected her own results
("flannels and western shirts aren't old money territory"). "Heritage" is workwear to retrieval.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.mart.aesthetic_vocab import AESTHETIC_VOCAB, apply_aesthetic_vocab  # noqa: E402


@pytest.mark.parametrize(
    "query, utterance, want",
    [
        ("top", "can you find me some old money tops", "fine knit polo"),
        ("shirts", "old money shirts", "oxford cloth button-down shirt"),
        ("pants", "some old money pants", "pleated wool trousers"),
    ],
)
def test_old_money_generic_garments_map_to_what_it_means(query, utterance, want):
    assert apply_aesthetic_vocab(query, utterance) == want


def test_the_general_old_money_term_is_not_workwear():
    assert "heritage" not in AESTHETIC_VOCAB["old money"]["product_terms"][0]
    # And the workwear aesthetic still owns "heritage".
    assert "heritage" in AESTHETIC_VOCAB["workwear"]["product_terms"][0]


def test_a_colour_still_survives_the_rewrite():
    assert apply_aesthetic_vocab("navy top", "old money navy top") == "navy fine knit polo"
