"""Gate 3b — the structured intent compiler.

THE FAILURE IT REPLACES. `brand_gate._parse_taste` is a substring scan over a hardcoded alias
table. Ten of sixteen personas in the 2026-09-04 sweep resolved to no lane at all, and the six
that resolved are the six whose wording happened to match the graph's own tags.

But the deeper failure is the MODIFIER, not the vocabulary. arthur resolves at on-lane share
1.0000 and receives Stan Ray painter pants against a British-countryside brief. A lane tag
cannot carry "British", so the contract keeps lineage and material as their own fields for the
item-level filters in Gate 4 to enforce.

Two behaviours are non-negotiable and most of these tests are about them:
  1. An unmappable value is REPORTED, never snapped to the nearest enum.
  2. No resolve NEVER produces a default lane.
"""

from __future__ import annotations

import json

import pytest

from services.mart.intent_compiler import (
    CHANNEL_CONDITIONS,
    REGISTERS,
    SILHOUETTES,
    IntentContract,
    build_prompt,
    compile_intent,
    parse_contract,
)


def _completer(payload: dict | str):
    async def _fn(_prompt: str) -> str:
        return payload if isinstance(payload, str) else json.dumps(payload)

    return _fn


class TestTheRosterPersonas:
    """The seven briefs whose modifier died. Each asserts the field that carries it."""

    @pytest.mark.asyncio
    async def test_arthur_keeps_british_and_his_fabrics(self):
        c = await compile_intent(
            "British heritage countryside, tweed and waxed cotton, traditional",
            completer=_completer(
                {
                    "lineage": "British countryside",
                    "lanes": ["heritage", "classic"],
                    "material": ["tweed", "waxed cotton"],
                    "hard_avoids": ["technical"],
                }
            ),
        )
        assert c.lineage == "British countryside"
        assert c.material == ("tweed", "waxed cotton")
        assert c.resolved

    @pytest.mark.asyncio
    async def test_luca_keeps_italian(self):
        c = await compile_intent(
            "Italian sprezzatura, soft tailoring",
            completer=_completer({"lineage": "Italian", "lanes": ["tailored"], "silhouette": ["unstructured"]}),
        )
        assert c.lineage == "Italian" and c.silhouette == ("unstructured",)

    @pytest.mark.asyncio
    async def test_nina_gets_a_condition_not_a_lane(self):
        """ "secondhand and vintage finds" is a CHANNEL, and the graph has no tag for it —
        which is why she resolved to no lane and free-fell."""
        c = await compile_intent(
            "downtown vintage, thrifted eclectic",
            completer=_completer({"lanes": [], "channel_condition": "vintage"}),
        )
        assert c.channel_condition == "vintage"
        assert not c.resolved
        assert c.usable is False  # no lane, no material, no avoid — genuinely nothing to steer by

    @pytest.mark.asyncio
    async def test_richard_gets_a_register_without_a_price(self):
        """ "investment pieces" is a quality tier with no figure attached — the distinction
        the contract keeps and a budget field cannot."""
        c = await compile_intent(
            "investment pieces, premium fabrics",
            completer=_completer({"lanes": ["classic"], "register": "premium", "price_ceiling": None}),
        )
        assert c.register == "premium" and c.price_ceiling is None


class TestClosedEnums:
    """Finding B: the old extractor fragmented an identical sentence into near-synonyms across
    doses, so no key reached three. Free text cannot be an allowed output of this stage."""

    def test_an_unmappable_lane_is_reported_not_snapped(self):
        c = parse_contract({"lanes": ["british-heritage", "heritage"]})
        assert c.lanes == ("heritage",)
        assert "british-heritage" in c.unresolved

    def test_an_invented_silhouette_is_rejected(self):
        c = parse_contract({"silhouette": ["flowy", "relaxed"]})
        assert c.silhouette == ("relaxed",) and "flowy" in c.unresolved

    @pytest.mark.parametrize("v", SILHOUETTES)
    def test_every_declared_silhouette_is_accepted(self, v):
        assert parse_contract({"silhouette": [v]}).silhouette == (v,)

    @pytest.mark.parametrize("v", CHANNEL_CONDITIONS)
    def test_every_declared_condition_is_accepted(self, v):
        assert parse_contract({"channel_condition": v}).channel_condition == v

    @pytest.mark.parametrize("v", REGISTERS)
    def test_every_declared_register_is_accepted(self, v):
        assert parse_contract({"register": v}).register == v

    def test_an_invented_register_does_not_become_the_nearest_one(self):
        c = parse_contract({"register": "mid"})
        assert c.register == "" and "mid" in c.unresolved

    def test_duplicates_collapse(self):
        assert parse_contract({"lanes": ["heritage", "heritage"]}).lanes == ("heritage",)


class TestNeverSubstitutesADefault:
    """The single most important behaviour here. hana, elena and nina fell through to an
    emergent heritage-Americana default on every drop of the run and it looked plausible,
    which is why it survived a full sweep and two reviews."""

    def test_no_lane_means_unresolved_not_a_fallback(self):
        c = parse_contract({"lanes": [], "lineage": "Japanese avant-garde"})
        assert c.lanes == () and c.resolved is False

    @pytest.mark.asyncio
    async def test_a_model_failure_returns_empty_not_a_guess(self):
        async def _boom(_p):
            raise RuntimeError("upstream down")

        c = await compile_intent("anything", completer=_boom)
        assert c.lanes == () and c.unresolved == ("compile_failed",)

    @pytest.mark.asyncio
    async def test_unparsable_output_returns_empty_not_a_guess(self):
        c = await compile_intent("anything", completer=_completer("not json at all"))
        assert not c.resolved

    @pytest.mark.asyncio
    async def test_empty_input_is_reported(self):
        c = await compile_intent("   ")
        assert c.unresolved == ("empty_input",)

    def test_a_non_dict_response_is_reported(self):
        assert parse_contract(["heritage"]).unresolved == ("unparsable_response",)


class TestUsability:
    """`usable` is deliberately broader than `resolved`: item-level constraints can steer
    sourcing in Gate 4 even when the graph has no lane to offer."""

    def test_material_alone_is_usable(self):
        assert parse_contract({"lanes": [], "material": ["tweed"]}).usable

    def test_a_hard_avoid_alone_is_usable(self):
        assert parse_contract({"lanes": [], "hard_avoids": ["slim"]}).usable

    def test_nothing_at_all_is_not_usable(self):
        assert IntentContract().usable is False


class TestPrompt:
    def test_the_prompt_lists_the_graph_vocabulary(self):
        p = build_prompt("x")
        assert "heritage" in p and "japanese-workwear" in p

    def test_the_prompt_states_the_keep_rule(self):
        """Gate 3a fixed this deterministically downstream; the compiler must not reintroduce
        it upstream."""
        assert "keep it X" in build_prompt("x")

    def test_the_prompt_prefers_empty_over_a_guess(self):
        assert "Prefer [] over a guess" in build_prompt("x")


class TestPriceCeiling:
    @pytest.mark.parametrize("v,want", [(100, 100.0), ("250", 250.0), (None, None), ("lots", None), ({}, None)])
    def test_only_a_real_figure_survives(self, v, want):
        assert parse_contract({"price_ceiling": v}).price_ceiling == want
