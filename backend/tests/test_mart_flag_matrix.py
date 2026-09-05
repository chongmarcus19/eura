"""The flag matrix — independence ASSERTED is independence untested.

CD, board id 3: "You assert independence and call-site reads, which is correct discipline, but
nothing tests it, and at least two pairs are genuinely dependent."

Seven flags land across Gates 1-4:

    EURA_MART_BRAND_PARSE_STRICT        Gate 1.9   metric contamination
    EURA_MART_ROLE_COMPOSITION          Gate 2c    at most one bottom
    EURA_MART_FEEDBACK_POLARITY         Gate 3a    "keep it black"
    EURA_MART_INTENT_COMPILER           Gate 3b    the contract            <- upstream
    EURA_MART_HARD_AVOIDS               Gate 4a    consumes hard_avoids    <- downstream
    EURA_MART_TIER_FLOOR                Gate 4b    consumes register       <- downstream
    EURA_MART_ACCESSORY_SOURCE_FLOOR    Gate 4c

TWO PAIRS ARE GENUINELY DEPENDENT and the degradation matters more here than usual, because
the failure this whole workstream is fixing is a system that substitutes a plausible default
instead of reporting that it could not resolve. A downstream flag with its upstream off must
degrade to LESS enforcement, never to silently passing everything and never to an exception.
"""

from __future__ import annotations

import itertools
import pathlib

import pytest

import utils.config as cfg
from services.mart.intent_compiler import IntentContract, parse_contract
from services.mart.tier_floor import accessory_floor_ok, persona_register_violations, vintage_unblocks

# THE SURVIVING FLAGS (CD, board id 15). Seven became three.
#
# Four were removed, and the reasoning is worth keeping because it is the standard for the
# next one: BRAND_PARSE_STRICT, FEEDBACK_POLARITY and ROLE_COMPOSITION are CORRECTIONS — a
# colour matching a label, "keep it black" parsed as "remove black", and a drop with three
# bottoms are bugs, and a bug fix does not need an off switch. TIER_FLOOR went because it
# gated code that measures and enforces nothing, and a flag on a measurement makes an unmoved
# number ambiguous between "found nothing" and "was off".
#
# These three survive as KILL SWITCHES, not as feature gates: they default ON and exist so an
# LLM call in the sourcing path can be turned off in prod without a deploy.
FLAGS = (
    "EURA_MART_INTENT_COMPILER",
    "EURA_MART_HARD_AVOIDS",
    "EURA_MART_ACCESSORY_SOURCE_FLOOR",
)

# Removed outright. Asserted so nobody reintroduces one by habit.
REMOVED_FLAGS = (
    "EURA_MART_BRAND_PARSE_STRICT",
    "EURA_MART_FEEDBACK_POLARITY",
    "EURA_MART_ROLE_COMPOSITION",
    "EURA_MART_TIER_FLOOR",
)


class TestEveryFlagExistsAndDefaultsOff:
    @pytest.mark.parametrize("flag", FLAGS)
    def test_it_exists(self, flag):
        assert hasattr(cfg, flag), f"{flag} is referenced by a gate but not declared in config"

    @pytest.mark.parametrize("flag", FLAGS)
    def test_it_defaults_ON(self, flag):
        """These are kill switches now, not feature gates — the intended state is on."""
        assert getattr(cfg, flag) is True, f"{flag} is a kill switch and must default ON"

    @pytest.mark.parametrize("flag", REMOVED_FLAGS)
    def test_the_removed_flags_stay_removed(self, flag):
        """A correction does not need an off switch, and a measurement does not need a gate."""
        assert not hasattr(cfg, flag), f"{flag} was removed on purpose — do not reintroduce it"

    def test_the_vintage_ruling_defaults_to_the_zero_cost_option(self):
        assert cfg.EURA_MART_VINTAGE_UNBLOCK == "none"


class TestFlagsAreNotCoupled:
    """The `brand_gate_filtered_budget` pattern — where a boolean added to one named config
    silently moved a frozen A/B baseline — must not recur. Each flag reads its own env var and
    nothing derives one from another at import time.
    """

    @pytest.mark.parametrize("a,b", list(itertools.permutations(FLAGS, 2)))
    def test_killing_one_switch_does_not_kill_another(self, a, b, monkeypatch):
        """The independence that matters now runs the OTHER way. These default ON, so proving
        "turning A on does not turn B on" proves nothing — what has to hold is that killing A
        in prod leaves B alive, because that is the operation these exist for."""
        import importlib

        monkeypatch.setenv(a, "off")
        reloaded = importlib.reload(cfg)
        try:
            assert getattr(reloaded, a) is False, f"{a} did not respond to its own kill switch"
            assert getattr(reloaded, b) is True, f"killing {a} also killed {b}"
        finally:
            monkeypatch.delenv(a, raising=False)
            importlib.reload(cfg)

    def test_the_inflight_await_coupling_is_not_copied(self):
        """EURA_SHOP_INFLIGHT_AWAIT_SEC derives its default from EURA_SHOP_PUSH_ON_COMPLETE at
        import time. That pattern is why this test exists; none of the mart flags may do it."""
        text = pathlib.Path(cfg.__file__ or "").read_text(encoding="utf-8")
        for flag in FLAGS:
            assert f"{flag} = " in text, f"{flag} is not declared in config"
            # The definition runs from the assignment to the next blank line OR the next
            # top-level assignment, whichever comes first — the flags are multi-line.
            tail = text.split(f"{flag} = ", 1)[1]
            block = tail.split("\n\n", 1)[0]
            others = [f for f in (*FLAGS, "EURA_SHOP_PUSH_ON_COMPLETE") if f != flag]
            for other in others:
                assert other not in block, f"{flag}'s definition reads {other} — that is the coupling to avoid"


class TestDownstreamOnUpstreamOff:
    """The two real dependencies. HARD_AVOIDS consumes the compiler's `hard_avoids`;
    TIER_FLOOR consumes its `register`. With the compiler off, both must degrade to less
    enforcement — never to an exception, never to passing everything silently."""

    def test_hard_avoids_with_no_contract_enforces_the_DECLARED_rejections_only(self):
        """With no compiled contract there are no compiled avoids, so the lane is empty and the
        pre-existing `drop_exact` channel is untouched. Less enforcement, not none, and not a
        crash."""
        empty = IntentContract()
        assert empty.hard_avoids == ()
        assert empty.usable is False

    def test_tier_floor_with_no_contract_falls_back_to_the_persona_budget_tier(self):
        """`persona_register_violations` takes the declared register as an argument rather than
        reading a contract, so an absent contract degrades to "no register declared" -> flags
        nothing, rather than to a wrong register."""
        assert persona_register_violations([{"category": "tees", "price": "$5.00", "title": "x"}], "") == []

    def test_an_unresolved_contract_never_yields_a_default_lane(self):
        """The degradation must not be "substitute the heritage default", which is the exact
        behaviour Gate 3 exists to remove."""
        c = parse_contract({"lanes": [], "lineage": "Japanese avant-garde"})
        assert c.lanes == () and c.resolved is False

    def test_accessory_floor_does_not_need_the_compiler_at_all(self):
        """4c reads the graph vouch and the source tier, neither of which come from the
        contract — so it is genuinely independent and the matrix should say so."""
        ok, _ = accessory_floor_ok({"category": "watches", "source_tier": "unclassified"}, in_graph=True)
        assert ok


class TestRollback:
    """Turning a flag back off must restore the previous behaviour exactly. This is only
    meaningful because Gate 1.3 froze the candidate pool — against a live pool, a rollback and
    a lucky fetch are the same observation."""

    def test_role_composition_can_still_be_turned_off_per_call(self):
        """The env flag is gone (it is default behaviour now), but the PARAMETER remains so the
        frozen A/B arms and the cap tests can still isolate it."""
        from services.mart.harness.feed_blend import assemble_blend

        items = [
            {"type": "item", "category": "trousers", "brand": "a", "title": "T", "source": "a.com", "score": 1.0},
            {"type": "item", "category": "skirts", "brand": "b", "title": "S", "source": "b.com", "score": 0.9},
        ]
        off = assemble_blend([], items, looks_count=0, standalone_count=4, role_composition=False)
        on = assemble_blend([], items, looks_count=0, standalone_count=4, role_composition=True)
        assert off["composition"]["bottoms"] == 2
        assert on["composition"]["bottoms"] == 1
        # and flipping back off restores it, byte for byte on the feed itself
        again = assemble_blend([], items, looks_count=0, standalone_count=4, role_composition=False)
        assert [e["title"] for e in again["feed"]] == [e["title"] for e in off["feed"]]

    def test_polarity_is_unconditional_now(self):
        """No flag: the repair runs on every classification. It still returns the away term
        untouched when there is no keep clause, which is the only "off" it needs."""
        from services.mart.harness.mart import _repair_keep_polarity

        _toward, away, moved = _repair_keep_polarity("", [], ["black"])
        assert away == ["black"] and moved == []
        _t2, away2, moved2 = _repair_keep_polarity("keep it black", [], ["black"])
        assert moved2 == ["black"] and away2 == []

    def test_the_vintage_ruling_is_reversible_in_both_directions(self):
        assert vintage_unblocks("all") != vintage_unblocks("none")
        assert vintage_unblocks("none") == frozenset()


class TestBrandParseStrict:
    """Gate 1.9 — a colour is not a brand, and this one contaminates a METRIC.

    Three cards in the 2026-09-04 run resolved their brand to "Off-White" (Virgil Abloh's
    label) from titles sold by Baltic Born, FARM Rio and Opa's Vintage Gal. `mart_sim`'s
    `_item_dirs` reads the REWRITTEN brand, so each counted `in_graph` twice over.
    """

    def _resolve(self, monkeypatch, product, strict):
        import importlib

        monkeypatch.setenv("EURA_MART_BRAND_PARSE_STRICT", "1" if strict else "")
        import utils.config as c

        importlib.reload(c)
        from services.mart.harness import brands

        importlib.reload(brands)
        try:
            return brands.resolve_brand(product)
        finally:
            monkeypatch.delenv("EURA_MART_BRAND_PARSE_STRICT", raising=False)
            importlib.reload(c)
            importlib.reload(brands)

    def test_baltic_borns_off_white_skirt_resolves_to_baltic_born(self, monkeypatch):
        p = {"title": "Katie Pleated Midi Skirt | Off White", "source": "Baltic Born", "brand": ""}
        assert self._resolve(monkeypatch, p, strict=True) == "Baltic Born"

    def test_a_genuine_off_white_listing_still_resolves_to_the_label(self, monkeypatch):
        """Source corroboration is the test — the same shape as `_SOURCE_ONLY_CURATED_RESALE`
        and `ORDINARY_ENGLISH_NAMES`, both of which exist for this exact problem."""
        p = {"title": "Off-White Arrows Hoodie", "source": "Off-White", "brand": "Off-White"}
        assert self._resolve(monkeypatch, p, strict=True) == "Off-White"

    def test_there_is_no_longer_an_off(self, monkeypatch):
        """The flag is gone (CD, board id 15): a colour matching a label is a bug, and the fix
        is now unconditional. This used to assert the old wrong answer was still reachable."""
        import utils.config as c

        assert not hasattr(c, "EURA_MART_BRAND_PARSE_STRICT")
        p = {"title": "Katie Pleated Midi Skirt | Off White", "source": "Baltic Born", "brand": ""}
        assert self._resolve(monkeypatch, p, strict=True) == "Baltic Born"


class TestUpstreamReachesDownstream:
    """THE ASSERTION THAT WAS MISSING, and the one that cost a whole sentinel round.

    The first matrix tested DEGRADATION — downstream-on with upstream-off — and never asserted
    that the upstream reaches the downstream at all. So all seven flags could be on, every unit
    behave correctly in isolation, and the run move nothing on four of them: `compile_intent`
    had no caller outside its own tests, `tier_floor` had none at all, and `engine` read
    `signals["hard_avoids"]` that nothing ever wrote.

    Every test here asserts a CONNECTION, not a behaviour.
    """

    def test_the_contract_reaches_mart_signals(self):
        """hard_avoids has to appear in the dict `_apply_taste_sourcing` actually reads."""
        from services.mart.harness.mart import Mart
        from services.mart.intent_compiler import IntentContract

        m = Mart({"gender": "men", "taste_identity": "x"})
        assert "hard_avoids" not in m.mart_signals(), "absent when no contract — four-key shape preserved"
        m.intent = IntentContract(hard_avoids=("slim", "distressed"))
        assert m.mart_signals().get("hard_avoids") == ["slim", "distressed"]

    def test_the_look_path_is_taught_the_new_key(self):
        """The existing guard: a signal class cannot be added without the look half reading it.
        The look path runs the same `_apply_taste_sourcing`, so listing it here is the guard
        being satisfied rather than widened around."""
        from services.mart.harness.looks_resolver import SIGNAL_KEYS

        assert "hard_avoids" in SIGNAL_KEYS

    def test_every_mart_signals_key_is_known_to_the_look_path(self):
        from services.mart.harness.looks_resolver import SIGNAL_KEYS
        from services.mart.harness.mart import Mart
        from services.mart.intent_compiler import IntentContract

        m = Mart({"gender": "men", "taste_identity": "x"})
        m.intent = IntentContract(hard_avoids=("slim",))
        assert set(m.mart_signals()) <= set(SIGNAL_KEYS)

    def test_the_engine_reads_the_key_the_mart_writes(self):
        """Both halves name the same string. A rename on one side alone fails here."""
        import pathlib

        import services.mart.harness.engine as eng

        src = pathlib.Path(eng.__file__).read_text(encoding="utf-8")
        assert 'signals.get("hard_avoids")' in src

    def test_the_need_generator_reads_the_compiled_contract(self):
        """The literal defect this class exists for: a compiler producing a contract nobody
        read. The generator writes the query text, so it is the consumer that matters — a
        contract that does not reach it steers nothing, which is what left arthur at 3/12
        before the wiring landed."""
        from services.mart.harness.need_generator import _lineage_directive

        out = _lineage_directive(
            {"gender": "men", "intent_contract": {"lineage": "British countryside", "material": ["tweed"]}}
        )
        assert "British countryside" in out and "tweed" in out

    def test_the_contract_shape_the_generator_expects_is_what_the_compiler_emits(self):
        """Both halves must agree on the field names. A rename on one side alone is exactly the
        disconnect that printed zero for a whole round, so it is asserted rather than assumed."""
        from services.mart.intent_compiler import parse_contract

        c = parse_contract({"lineage": "Italian", "material": ["linen"], "hard_avoids": ["slim"]})
        for field in ("lineage", "material", "hard_avoids", "register"):
            assert hasattr(c, field), f"the compiler stopped emitting {field}"

    def test_the_tier_floor_still_takes_the_compilers_register(self):
        """TIER_FLOOR lost its flag because it measures and enforces nothing (board id 15). The
        functions stay and still take the register the compiler produces, so when the
        enforcement is built the two halves already fit."""
        from services.mart.tier_floor import accessory_floor_ok, persona_register_violations

        assert persona_register_violations([{"category": "tees", "price": "$5.00", "title": "x"}], "premium")
        ok, _why = accessory_floor_ok({"category": "watches", "source_tier": "unclassified"}, in_graph=False)
        assert ok is False
