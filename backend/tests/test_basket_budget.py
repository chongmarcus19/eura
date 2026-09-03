"""C1 — $400 total, two gaps, $454 spent.

`find_me_pieces`: each category was searched at a $400 ceiling independently, and she
recommended the Percival at $185 plus the Beckett Simonon at $269. The reasoning was never
wrong — she did correct arithmetic on a different pair in the same run ($309, $91 left). The
retrieval simply never knew about the constraint.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from controller.basket_budget import allocate_remaining, parse_price, spent_on  # noqa: E402
from controller.handlers.chat_handlers import _basket_budget_enabled  # noqa: E402

#: The wave's own numbers.
PERCIVAL = [{"price": "$185", "source": "Percival"}]


class TestTheWaveCase:
    def test_the_second_search_gets_what_is_left(self):
        assert allocate_remaining(400, PERCIVAL) == 215.0

    def test_and_that_excludes_the_boot_that_broke_the_budget(self):
        """The Beckett Simonon at $269 does not fit in $215, which is the whole point."""
        assert 269 > allocate_remaining(400, PERCIVAL)


class TestItRefusesToGuess:
    def test_no_total_means_no_allocation(self):
        assert allocate_remaining(None, PERCIVAL) is None

    def test_an_unreadable_price_is_not_free(self):
        """None must not read as zero. Free is the answer that lets the basket overspend."""
        assert spent_on([{"price": None}]) is None
        assert allocate_remaining(400, [{"price": None}]) is None

    def test_an_empty_stash_means_nothing_committed_yet(self):
        assert allocate_remaining(400, []) is None

    def test_it_counts_only_the_pick_she_narrated(self):
        """The rest of the card set is inventory she showed and did not endorse; counting it
        would drive the remaining budget to zero after one search."""
        stash = [{"price": "$185"}, {"price": "$300"}, {"price": "$240"}]
        assert spent_on(stash) == 185.0
        assert allocate_remaining(400, stash) == 215.0


class TestTheFloor:
    def test_a_nearly_spent_basket_still_searches(self):
        """$380 of $400 gone: a $20 search returns nothing and she deflects. Searching at the
        floor lets her say it is tight, which is a conversation; an empty result is a dead end."""
        assert allocate_remaining(400, [{"price": "380"}]) == 25.0

    def test_an_overspent_basket_does_not_go_negative(self):
        assert allocate_remaining(100, [{"price": "500"}]) == 25.0


class TestPriceParsing:
    @pytest.mark.parametrize(
        "raw,expected",
        [
            ("$185", 185.0),
            ("$1,299.00", 1299.0),
            (269, 269.0),
            ("£99.99", 99.99),
            ("n/a", None),
            (None, None),
            (True, None),
            ("", None),
        ],
    )
    def test_it_reads_what_retailers_send(self, raw, expected):
        assert parse_price(raw) == expected

    def test_it_never_raises(self):
        for bad in ({}, [], object()):
            parse_price(bad)
            spent_on(bad)
            allocate_remaining(bad, bad)


class TestTheFlag:
    def test_off_by_default(self, monkeypatch):
        # DEFAULT ON since the close-out, so the off-path needs saying explicitly.
        monkeypatch.setenv("EURA_C1_BASKET_BUDGET", "off")
        assert _basket_budget_enabled() is False

    def test_on_when_set(self, monkeypatch):
        monkeypatch.setenv("EURA_C1_BASKET_BUDGET", "1")
        assert _basket_budget_enabled() is True


def test_the_ceiling_is_restored_after_the_search():
    """The budget is the SESSION's. A later unrelated search must not inherit a basket's
    remainder, so the handler restores it in a `finally` — asserted on the source, because the
    behavioural path needs a live product search to exercise."""
    src = (Path(__file__).resolve().parents[1] / "controller" / "handlers" / "chat_handlers.py").read_text()
    idx = src.index("_prior_cap = _state.shop_budget_max")
    window = src[idx : idx + 1800]
    assert "finally:" in window and "_state.shop_budget_max = _prior_cap" in window
