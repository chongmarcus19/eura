"""C3 — he asked for slim, not chunky, and she endorsed a wedge boot as "nothing bulky".

The Thursday Diplomat is a moc-toe with a substantial wedge. She returned it and called it
"slim profile, nothing bulky about it" — same class as last wave's Lyrical Lemonade miss:
**a product claim made from a title and a price.**

THE ASYMMETRY IS THE WHOLE ADDITION, and it is why this does not contradict
`constraint_modifiers`. That function deliberately excludes silhouette words and its reasoning
is measured and right: REQUIRING "chunky" in a title drops "chunky sneaker" entirely, because no
product title contains the word. That decision stands and is not touched.

This is the negation, which runs the other way. EXCLUDING a title that actively contradicts an
explicit constraint cannot drop everything — it only ever removes products whose own words argue
against the advice, and a query with no silhouette language in it is untouched.

The second half of C3 — no construction or quality claims about a product she has only text for
— is G3 in the commerce lane and is covered by `mechanism.py`, not here.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from services.mart.garment_vocab import (  # noqa: E402
    constraint_modifiers,
    contradicts_silhouette,
    excluded_silhouettes,
)


class TestTheWaveCase:
    ASK = "i want something slim, nothing bulky"

    def test_the_thursday_diplomat_is_excluded(self):
        assert contradicts_silhouette("Thursday Diplomat Moc Toe Wedge Boot", self.ASK)

    def test_a_slim_boot_is_not(self):
        assert not contradicts_silhouette("Thursday Chelsea Slim Boot", self.ASK)

    def test_the_negation_is_read_from_his_words(self):
        assert "bulky" in excluded_silhouettes(self.ASK)

    def test_a_stated_preference_implies_its_antonyms(self):
        """ "I want slim" and "I don't want chunky" are the same instruction, and a user says
        only one of them."""
        assert {"chunky", "wedge", "oversized"} <= excluded_silhouettes("something slim please")


class TestItCannotDropEverything:
    def test_a_query_with_no_silhouette_language_is_untouched(self):
        assert excluded_silhouettes("what boots should i get") == frozenset()
        assert not contradicts_silhouette("Thursday Diplomat Moc Toe Wedge Boot", "what boots should i get")

    def test_asking_FOR_a_silhouette_does_not_exclude_it(self):
        """The failure `constraint_modifiers` measured, in reverse: a request for chunky must
        not exclude the chunky product."""
        assert not contradicts_silhouette("Chunky Knit Jumper", "i want a chunky knit")

    def test_it_still_does_not_REQUIRE_a_silhouette_word(self):
        """`constraint_modifiers`' decision is untouched — silhouette words stay out of the
        must-match set, so "chunky sneaker" still cards an ordinary sneaker rather than nothing."""
        assert constraint_modifiers(["chunky", "oversized", "boxy", "relaxed"]) == []
        assert constraint_modifiers(["navy"]) == ["navy"]

    def test_the_opposite_direction_works_too(self):
        assert contradicts_silhouette("Slim Fit Oxford", "i want something oversized")

    @pytest.mark.parametrize("bad", [None, "", 12345])
    def test_it_never_raises(self, bad):
        assert excluded_silhouettes(bad) == frozenset()
        assert contradicts_silhouette(bad, bad) is False


# ---------------------------------------------------------------------------
# THE WIRE. Board #171: "contradicts_silhouette is built and tested and never connected to
# retrieval. I built the predicate and stopped."
#
# A right predicate proves nothing about whether retrieval can reach it — the same lesson
# `test_g2_invention_reroll::TestTheArmActuallyRerolls` records, and the reason O1's
# instrument-without-a-gate cost three more funerals.
# ---------------------------------------------------------------------------

from dataclasses import dataclass, field  # noqa: E402
from typing import Any  # noqa: E402

import pytest  # noqa: E402

import services.mart.recommend as rec  # noqa: E402
import utils.config as cfg  # noqa: E402


@dataclass
class _P:
    title: str
    brand: str = ""
    source: str = "thursdayboots.com"
    price: Any = "199"
    image_url: str = "http://x/i.png"
    product_url: str = "http://x/p"
    extras: dict = field(default_factory=dict)


UTTERANCE = "slim, not those big lug sole things everyone has"

CHUNKY = _P(title="Mens Chunky Lug Sole Boot", brand="Doc")
SLIM = _P(title="Major Slim Profile Leather Boot", brand="Thursday")
PLAIN = _P(title="Captain Service Boot", brand="Thursday")


@pytest.fixture
def c3_on(monkeypatch):
    monkeypatch.setattr(cfg, "EURA_C3_SILHOUETTE_FILTER", True, raising=False)


@pytest.fixture
def c3_off(monkeypatch):
    monkeypatch.setattr(cfg, "EURA_C3_SILHOUETTE_FILTER", False, raising=False)


def _drop(products, utterance=UTTERANCE):
    """THE FUNCTION PRODUCTION CALLS, not a re-implementation of it. A test that rebuilds the
    filter it is checking passes over an unreachable branch, which is the shape this round has
    paid for three times."""
    return rec._drop_contradicting_silhouettes(list(products), utterance)


class TestTheFilterIsReachable:
    def test_the_flag_defaults_off(self):
        """Every Phase I flag defaults off, and this one is no different."""
        import os

        assert os.getenv("EURA_C3_SILHOUETTE_FILTER") in (None, "", "off", "0", "false")

    def test_with_the_flag_off_nothing_changes(self, c3_off):
        assert _drop([CHUNKY, SLIM, PLAIN]) == [CHUNKY, SLIM, PLAIN]

    def test_the_contradicting_title_is_dropped(self, c3_on):
        assert [p.title for p in _drop([CHUNKY, SLIM, PLAIN])] == [SLIM.title, PLAIN.title]

    def test_it_never_empties_the_result(self, c3_on):
        """The `_drop_age` convention: an empty result is a dead end and a slightly-wrong pick
        is a conversation. If everything contradicts him, show them and let her say so."""
        assert _drop([CHUNKY]) == [CHUNKY]

    def test_an_utterance_with_no_silhouette_language_leaves_retrieval_alone(self, c3_on):
        assert _drop([CHUNKY, SLIM], utterance="find me a boot") == [CHUNKY, SLIM]

    def test_the_call_site_reads_the_flag_at_call_time(self):
        """An import-time binding cannot be flipped by a test, and a flag a test cannot flip is
        a flag nobody verifies."""
        assert rec._cfg_c3().__name__ == "utils.config"

    def test_recommend_products_actually_calls_it(self):
        """The wire itself. `recommend_products` is async and network-bound, so this asserts the
        call SITE by source rather than by running it -- the same static check
        `test_call_sites` uses, and it is what distinguishes a wired predicate from a built one."""
        import inspect

        src = inspect.getsource(rec.recommend_products)
        assert "_drop_contradicting_silhouettes(products, query)" in src


def test_the_asymmetry_with_constraint_modifiers_still_holds():
    """READ `constraint_modifiers`' DOCSTRING FIRST, per the handoff. It deliberately keeps
    silhouette words OUT of the must-match set, because REQUIRING `slim` in a title drops real
    recommendations -- no product title contains the word "chunky".

    C3 is the EXCLUSION direction. Requiring a word and refusing a word are different asks, and
    this asserts the first is still not happening."""
    from services.mart.garment_vocab import constraint_modifiers

    assert "slim" not in constraint_modifiers(["black", "slim", "leather"])
    # ...and the exclusion direction still works on the same utterance.
    from services.mart.garment_vocab import contradicts_silhouette

    assert contradicts_silhouette("Chunky Lug Boot", "i want something slim")
    assert not contradicts_silhouette("Slim Leather Boot", "i want something slim")
