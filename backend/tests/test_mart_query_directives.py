"""Lineage and footwear reach the QUERY, which is the only place either can act.

TWO FAILURES THAT LOOKED DIFFERENT AND WERE THE SAME SHAPE.

arthur's compiler produced the right contract — lineage "British countryside", material tweed
and waxed cotton — and his feed got LESS British: 5 of 12 drops carrying a lineage token at
baseline, 3 of 12 with every flag on. The contract reached `mart_signals` and `mart_signals`
never reached query construction, so the compiler steered nothing.

Half the drops shipped with nothing on the feet, and neither the bottom cap nor the
blend-level swap moved it, because the candidate pool contained no footwear at all — the
generator never asked. `boots` and `sneakers` were in `_category_pool` the whole time.

Both are REQUEST problems. `plan_brand_gate_query` returns `spec.query` unchanged on every
branch, so a brand allowlist cannot express "British" and no downstream filter can conjure a
shoe. The query text is written by the generator, so that is where both belong.
"""

from __future__ import annotations

import importlib

import pytest

import utils.config as cfg
from services.mart.harness import need_generator as ng

PROFILE = {
    "gender": "men",
    "taste_identity": "British heritage countryside",
    "intent_contract": {"lineage": "British countryside", "material": ["tweed", "waxed cotton"]},
}


@pytest.fixture
def flags(monkeypatch):
    def _set(**kw):
        for k, v in kw.items():
            monkeypatch.setenv(k, v)
        importlib.reload(cfg)
        importlib.reload(ng)

    yield _set
    for k in ("EURA_MART_INTENT_COMPILER",):
        monkeypatch.delenv(k, raising=False)
    importlib.reload(cfg)
    importlib.reload(ng)


class TestLineage:
    def test_it_is_on_by_default_now(self, flags):
        """INTENT_COMPILER is a kill switch defaulting ON (CD, board id 15), so the directive
        ships unless someone turns it off."""
        flags(EURA_MART_INTENT_COMPILER="on")
        assert "British countryside" in ng._lineage_directive(PROFILE)

    def test_the_kill_switch_still_silences_it(self, flags):
        flags(EURA_MART_INTENT_COMPILER="off")
        assert ng._lineage_directive(PROFILE) == ""

    def test_the_lineage_reaches_the_prompt(self, flags):
        flags(EURA_MART_INTENT_COMPILER="1")
        out = ng._lineage_directive(PROFILE)
        assert "British countryside" in out

    def test_the_named_fabrics_reach_the_prompt(self, flags):
        flags(EURA_MART_INTENT_COMPILER="1")
        out = ng._lineage_directive(PROFILE)
        assert "tweed" in out and "waxed cotton" in out

    def test_it_is_a_directive_not_a_prefix(self, flags):
        """Stapling "British countryside" onto every query gives "British countryside
        heavyweight cotton tee", which retrieves worse than either half."""
        flags(EURA_MART_INTENT_COMPILER="1")
        out = ng._lineage_directive(PROFILE)
        assert "would actually type" in out

    def test_an_empty_contract_adds_nothing(self, flags):
        flags(EURA_MART_INTENT_COMPILER="1")
        assert ng._lineage_directive({"gender": "men", "intent_contract": {}}) == ""

    def test_a_contract_with_only_material_still_speaks(self, flags):
        flags(EURA_MART_INTENT_COMPILER="1")
        out = ng._lineage_directive({"gender": "men", "intent_contract": {"material": ["linen"]}})
        assert "linen" in out


class TestFootwear:
    def test_it_is_unconditional_now(self):
        """The ROLE_COMPOSITION flag is gone: the bottom cap and the footwear floor are two
        halves of one correction, and a correction does not need an off switch."""
        assert "exactly one footwear need" in ng._footwear_directive(PROFILE)

    def test_it_asks_for_exactly_one(self):
        out = ng._footwear_directive(PROFILE)
        assert "exactly one footwear need" in out and "boots or sneakers" in out

    def test_footwear_was_always_requestable(self):
        """The categories were in the pool the whole time. This was never a filtering problem
        and could not have been fixed by one."""
        pool = ng._category_pool({"gender": "men"})
        assert "boots" in pool and "sneakers" in pool


class TestTheyRideTheSamePrompt:
    def test_both_lines_are_interpolated(self):
        import pathlib

        src = pathlib.Path(ng.__file__).read_text(encoding="utf-8")
        assert 'f"{lineage_line}"' in src and 'f"{footwear_line}"' in src

    def test_a_profile_with_no_contract_still_adds_no_lineage_line(self, flags):
        """The frozen A/B baseline and every non-Mart caller pass no contract, so they stay
        byte-identical on the lineage half without needing a flag to protect them."""
        flags(EURA_MART_INTENT_COMPILER="on")
        assert ng._lineage_directive({"gender": "men"}) == ""

    def test_the_kill_switch_silences_the_lineage_half(self, flags):
        flags(EURA_MART_INTENT_COMPILER="off")
        assert ng._lineage_directive(PROFILE) == ""
