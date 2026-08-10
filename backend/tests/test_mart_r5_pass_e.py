"""R5 Pass E — the decay seam and accumulated brand-demotion magnitude.

E0 — THE ARC HAD NO INSTRUMENT, AND THE ABSENCE LOOKED LIKE A MEASUREMENT.

`register_demoted` rendered on 0 of 4 drops of the Pass D Marcus arc, on the persona whose entire
arc is a register demotion. CD's hypothesis was a Pass C-style split — the counter existing on disk
while the renderer did not. It is not that. Both are gated on the same value:

    counter    engine.py     `if counters is not None and register_resolution:`
    renderer   server.py     `if not resolution: return ""`

The real gate sits upstream of both. `build_blended_feed(diagnostics=False)` by default — off
because the blend is persisted to `users.mart_state` and `per_need` is the only unbounded part of
that row — and the harness `surface` tool never passed it. So `standalone_diag.per_need` was never
populated and every per-need counter starved before reaching the report.

MEASURED on feed_report_run_r5passd_val_marcus_20260810-012242.html: `per_need`, `taste_sourcing`
and `register_resolution` occur ZERO times in the whole document, while `tasteres` occurs four
times — the toward line travels needgen_trace -> blend -> result, a route not behind the flag.

Fully offline + deterministic. No LLM, no SerpAPI, no DB.
Run:  cd backend && pytest tests/test_mart_r5_pass_e.py -q
"""

from __future__ import annotations

import inspect
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))


def test_production_keeps_diagnostics_off():
    """The default is load-bearing, not an oversight. `per_need` is the only unbounded part of the
    row `users.mart_state` persists, so the production door must not turn it on."""
    from services.mart.harness.mart import Mart

    assert inspect.signature(Mart.__init__).parameters["diagnostics"].default is False
    from services.mart.harness.feed_blend import build_blended_feed

    assert inspect.signature(build_blended_feed).parameters["diagnostics"].default is False


def test_the_harness_surface_opts_in():
    """E0's ruling. The harness arc path constructs its Mart with diagnostics on, at ONE call site,
    so the per-need counters reach the report that judges them."""
    import mart_mcp.server as server

    src = inspect.getsource(server)
    call = src.split("mart = build_mart(")[1].split(")\n")[0]
    assert "diagnostics=True" in call


def test_build_mart_does_not_force_diagnostics_on():
    """The opt-in must NOT live in `build_mart` — that function is shared with
    `build_mart_for_user`, the production door."""
    from services.mart import mart_factory

    src = inspect.getsource(mart_factory.build_mart)
    assert "diagnostics=True" not in src
    assert "diagnostics=True" not in inspect.getsource(mart_factory.build_mart_for_user)


def test_the_register_axis_is_term_driven_not_score_driven():
    """THE SECOND E0 FINDING, and it is load-bearing for E2's replay design rather than for E0.

    Tag scores supply the MAGNITUDE of a register demotion; they never supply the TRIGGER. With no
    away TERM in `mart_signals` this turn the axis produces nothing — it is not that the demotion
    goes unreported, there is no demotion. A constructed replay fixture that seeds `mart_scores` and
    walks a magnitude curve will therefore have no register axis at all, silently."""
    from services.mart.harness.engine import _resolve_register_scores

    tags = {"outdoor": -5.0, "workwear": -5.0}
    scores, resolution = _resolve_register_scores(["rugged workwear"], tags)
    assert scores and resolution, "an away term present should drive the axis"

    scores, resolution = _resolve_register_scores([], tags)
    assert scores == {} and resolution == {}, "carried tag scores alone must not fabricate a trigger"


def test_the_two_axes_cannot_combine_without_a_term():
    """E3.1, answered early. A brand demotion and a register demotion can only apply to the same
    candidate on a turn where an away term exists — otherwise only one axis is present."""
    from services.mart.harness.engine import _resolve_register_scores

    brand_scores = {"filson": -8.0}
    register_scores, _ = _resolve_register_scores([], {"workwear": -5.0})
    assert brand_scores and not register_scores


# ---------------------------------------------------------------------------------------------
# E4 finding 4 — the rejections panel contradicted the signals block on the same drop
#
# Pass C §24 taught the rollup the ELIMINATE band: a term whose slug appears in `eliminated_brands`
# renders "enforced via score" instead of "NOT ENFORCEABLE". The same disagreement came back one
# band lower. `eliminated_brands` is written only when a score crosses SCORE_DROP_AT, so a brand
# carrying a live accumulated demotion matched nothing and rendered "resolves to nothing" while the
# same drop's signals block rendered `scores {brand:filson -7}`.
#
# THE FIX IS NOT TO MARK IT RESOLVED. The E4 arc measured Filson SERVING at -3, -6 and -7 — only the
# eliminate assignment removed it. Calling an accumulated demotion "enforced" would trade this
# under-claim for the over-claim Pass B exists to prevent, one band lower.
# ---------------------------------------------------------------------------------------------


def _drop(taste_sourcing=None, scores=None, term="Filson"):
    return {
        "per_need": [{"rejection_resolution": {term: {"resolved": False}}, "taste_sourcing": taste_sourcing or {}}],
        **({"signal_effect": {"scores": scores}} if scores else {}),
    }


def test_an_accumulated_demotion_is_neither_enforced_nor_unenforceable():
    """The three states, and the middle one is the new one."""
    from mart_mcp.server import _rejection_line

    line = _rejection_line(_drop(scores={"brand:filson": -7.0}))
    assert "NOT ENFORCEABLE" not in line
    assert "demoted via score (-7)" in line
    assert "still serving" in line


def test_the_eliminate_band_still_reads_as_enforced():
    """Pass C §24's fix must survive. A brand past the drop threshold was genuinely removed."""
    from mart_mcp.server import _rejection_line

    line = _rejection_line(_drop({"eliminated_brands": ["filson"]}, {"brand:filson": -10.0}))
    assert "✓ eliminated via score" in line


def test_a_term_that_reaches_no_channel_still_reads_as_unenforceable():
    """The Problem 7 failure must stay visible. Widening the enforced set until nothing reads as a
    miss would retire the instrument this line exists to be."""
    from mart_mcp.server import _rejection_line

    assert "✗ NOT ENFORCEABLE" in _rejection_line(_drop(term="vintage vibes"))


def test_a_zero_score_is_not_a_demotion():
    """A brand present in the score dict at 0.0 has not been demoted. Rendering it as demoted would
    be a fabricated result of exactly the kind the PRESENT vs ZERO rule exists to prevent."""
    from mart_mcp.server import _rejection_line

    assert "✗ NOT ENFORCEABLE" in _rejection_line(_drop(scores={"brand:filson": 0.0}))


def test_the_panel_says_the_brand_is_still_eligible():
    """A founder reading the panel concluded the demote never fired. It now says what happened AND
    what it did not do — the demote is real and it does not suppress."""
    from mart_mcp.server import _rejection_panel

    panel = _rejection_panel(_drop(scores={"brand:filson": -7.0}))
    assert "demoted via the score channel (-7)" in panel
    assert "still eligible" in panel
    assert "only an eliminate removes it" in panel


def test_the_panel_and_the_line_read_the_same_source_as_the_signals_block():
    """The two channels disagreed because they read different places. They now read one value —
    `signal_effect.scores`, which is exactly what the signals block prints."""
    from mart_mcp.server import _rejection_line

    # `standalone_meta` takes precedence, mirroring how the signals block resolves its own source.
    drop = _drop()
    drop["standalone_meta"] = {"signal_effect": {"scores": {"brand:filson": -6.0}}}
    assert "demoted via score (-6)" in _rejection_line(drop)


# ---------------------------------------------------------------------------------------------
# E1 — the decay seam (spec step 34)
#
# `decay_score` and `score_for` have taken a `now` since Step 5. `mart_scores()` — which the gate
# and rerank actually read — did not, and the write side had no seam at all. So
# EURA_MART_DISABLE_SCORE_DECAY=1 was the only way to get comparable runs, and it buys comparability
# by removing the thing step 35 needs to measure.
# ---------------------------------------------------------------------------------------------

from datetime import datetime, timedelta, timezone  # noqa: E402

_BASE = datetime(2026, 8, 10, 12, 0, 0, tzinfo=timezone.utc)


def _mart(now=None, **kw):
    from services.mart.harness.mart import Mart

    return Mart({"gender": "men"}, looks=[], now_fn=(lambda: now) if now else None, **kw)


def test_an_explicit_now_decays_at_the_simulated_instant():
    """The measurement step 35 exists to take. Numbers are the arithmetic, not a fixture: a -10 at a
    56-day half-life reads -5.946 at 42 days and -3.2825 at 90."""
    # UNCLOCKED — this exercises the PARAMETER seam. A Mart with a now_fn plus an explicit now is
    # forbidden (board id 48 item 2a), and the guard caught this test the moment it landed.
    # R5 Pass E (36d): driven on the TAG channel. The brand channel no longer decays at all
    # (Marcus, board id 59), so a brand exemplar would assert the curve against a constant and
    # pass for the wrong reason. The clock seam under test is unchanged.
    m = _mart()
    m._score("workwear", -10.0, assign=True)
    written = datetime.fromisoformat(m.tag_scores["workwear"]["ts"])
    assert m.mart_scores(now=written)["tag"] == {"workwear": -10.0}
    assert m.mart_scores(now=written + timedelta(days=42))["tag"] == {"workwear": -5.946}
    assert m.mart_scores(now=written + timedelta(days=90))["tag"] == {"workwear": -3.2825}


def test_a_faded_target_stops_appearing_rather_than_shipping_a_near_zero():
    """SCORE_EPSILON 0.25 — the existing contract, now reachable at a simulated instant."""
    m = _mart()
    m._score("workwear", -10.0, assign=True)  # tag channel — brand does not decay (36d)
    written = datetime.fromisoformat(m.tag_scores["workwear"]["ts"])
    assert m.mart_scores(now=written + timedelta(days=400))["tag"] == {}


def test_the_replay_path_advances_one_clock_and_every_reader_agrees():
    """PIN ONE of the pair CD asked for at id 42. The risk is a replay path that SHOULD pass a clock
    and forgets, reading wall clock and producing a confidently wrong number with no tell.

    A replay ADVANCES the clock — it writes at week 0 and reads at week N. A fixed clock writes and
    reads at the same instant and correctly shows no decay, which is why this drives a moving one."""
    from services.mart.harness.mart import Mart

    clock = [_BASE]
    m = Mart({"gender": "men"}, looks=[], now_fn=lambda: clock[0])
    # TAG channel (36d): the brand channel is decay-exempt, so every assertion below would hold
    # trivially on a brand target and the pin would stop testing the clock.
    m._score("workwear", -10.0, assign=True)
    assert m.mart_scores()["tag"] == {"workwear": -10.0}, "written and read at the same instant"

    clock[0] = _BASE + timedelta(days=90)
    # Every read-time consumer inside the Mart agrees on the one advanced clock.
    assert m.mart_scores()["tag"] == {"workwear": -3.2825}
    assert m.effective_profile()["mart_scores"]["tag"] == {"workwear": -3.2825}
    assert m.demotions() == {"tag:workwear": -3.2825}
    assert m.score_for("tag", "workwear") == -3.2825


def test_the_production_read_path_does_not(monkeypatch):
    """PIN TWO. An unconfigured Mart is byte-identical to before — `_clock()` returns None, which is
    exactly what `decay_score` already means by "no now given"."""
    m = _mart()
    assert m.now_fn is None
    assert m._clock() is None
    m._score("workwear", -10.0, assign=True)  # tag channel: on brand this would hold regardless (36d)
    # With the determinism switch set (as it is in the working .env) an un-clocked read is undecayed.
    monkeypatch.setattr("services.mart.harness.mart._decay_disabled", lambda: True)
    assert m.mart_scores()["tag"] == {"workwear": -10.0}


def test_an_explicit_now_overrides_the_determinism_switch(monkeypatch):
    """The switch exists because read-time decay makes output a function of the WALL CLOCK. An
    injected clock removes the wall clock, so the reason it exists does not apply to a caller that
    supplied one. Without this the seam is inert wherever the flag is set — which is the working
    .env, so a replay would thread a clock through four layers and still read undecayed scores."""
    monkeypatch.setattr("services.mart.harness.mart._decay_disabled", lambda: True)
    m = _mart()
    m._score("workwear", -10.0, assign=True)  # tag channel — brand is decay-exempt (36d)
    written = datetime.fromisoformat(m.tag_scores["workwear"]["ts"])
    assert m.mart_scores(now=written + timedelta(days=90))["tag"] == {"workwear": -3.2825}
    assert m.mart_scores()["tag"] == {"workwear": -10.0}, "no clock -> the switch keeps full force"


def test_the_write_side_stamps_at_the_simulated_instant():
    """BOTH HALVES OR NEITHER. A replay that reads at a simulated time but stamps at wall clock
    measures the interval between two different clocks."""
    m = _mart(now=_BASE)
    m._score("Filson", -5.0)
    assert m.brand_scores["filson"]["ts"] == _BASE.isoformat()
    # ...and zero elapsed means zero decay, which is the check that the two halves agree. Asserted
    # on the TAG channel, because on brand it would hold with no clock at all (36d).
    m._score("workwear", -5.0)
    assert m.tag_scores["workwear"]["ts"] == _BASE.isoformat()
    assert m.mart_scores()["tag"] == {"workwear": -5.0}


def test_an_unclocked_mart_stamps_wall_clock():
    """The default write path is unchanged."""
    m = _mart()
    m._score("Filson", -5.0)
    ts = m.brand_scores["filson"]["ts"]
    assert ts and abs((datetime.now(timezone.utc) - datetime.fromisoformat(ts)).total_seconds()) < 60


def test_the_clock_lives_on_the_instance_so_one_call_cannot_mix_two():
    """WHY THE CLOCK IS A PROPERTY AND NOT ONLY A PARAMETER. `effective_profile` reads scores through
    `mart_scores()` AND through `mart_signals()` -> `_withdrawn` -> `score_for`. Threading `now` into
    only the first would make ONE call decay two ways, half at simulated time and half at wall clock
    — the silent-failure class this round has hit repeatedly."""
    # TAG channel (36d): on brand both reads are undecayed, so they would agree even if the two
    # consumers were on different clocks — the pin would survive the defect it exists to catch.
    m = _mart(now=_BASE + timedelta(days=90))
    m._score("workwear", 2.0)
    m._score("workwear", -6.0)
    prof = m.effective_profile()
    # `_withdrawn` reads the same decayed value the score dict reports, on the same clock.
    assert m.score_for("tag", "workwear") == prof["mart_scores"]["tag"]["workwear"]


def test_the_state_a_replay_actually_runs_in(monkeypatch):
    """BOARD ID 48 ITEM 2c. The two original pins covered a moving clock, and an unconfigured Mart
    with the switch on. The state a replay ACTUALLY runs in is the third: switch ON, `now_fn`
    CONFIGURED, and no explicit `now` anywhere. If that combination did not decay, the seam would be
    inert in the only configuration it exists for."""
    from services.mart.harness.mart import Mart

    monkeypatch.setattr("services.mart.harness.mart._decay_disabled", lambda: True)
    clock = [_BASE]
    m = Mart({"gender": "men"}, looks=[], now_fn=lambda: clock[0])
    m._score("workwear", -10.0, assign=True)  # tag channel — brand is decay-exempt (36d)
    clock[0] = _BASE + timedelta(days=90)
    assert m.mart_scores()["tag"] == {"workwear": -3.2825}
    assert m.effective_profile()["mart_scores"]["tag"] == {"workwear": -3.2825}


def test_two_clocks_in_one_read_is_a_loud_failure():
    """BOARD ID 48 ITEM 2a. Forbidden rather than given a documented precedence: once the object has
    a clock, a caller disagreeing with it is a bug. An instance at +42 with a call passing +90 would
    read two instants in one chain — the split-clock hazard the instance clock removed, one level up."""
    import pytest

    from services.mart.harness.mart import Mart

    m = Mart({"gender": "men"}, looks=[], now_fn=lambda: _BASE)
    m._score("Filson", -5.0)
    for call in (
        lambda: m.mart_scores(now=_BASE + timedelta(days=90)),
        lambda: m.effective_profile(now=_BASE + timedelta(days=90)),
        lambda: m.score_for("brand", "filson", now=_BASE + timedelta(days=90)),
    ):
        with pytest.raises(ValueError, match="two clocks"):
            call()
    # An UNCLOCKED Mart still accepts an explicit now — that is the whole read-side seam.
    plain = Mart({"gender": "men"}, looks=[])
    plain._score("Filson", -5.0)
    assert plain.mart_scores(now=_BASE + timedelta(days=90)) is not None


# ======================================================================================
# E-a — THE TWO PER-CHANNEL SPLITS (Marcus, board id 59; CD rulings 2b/2c at id 66)
#
# Permanence is per-channel: a taste direction evolves, a brand preference is durable.
# ======================================================================================


def test_a_brand_score_does_not_decay_and_a_tag_score_does():
    """The ruling in one assertion. Under the 56-day half-life a -10 decays past the -8 drop
    threshold in about 18 days — the user rejects a brand four times and it is back in three
    weeks, which would feel broken."""
    from datetime import timedelta

    from services.mart.harness.mart import Mart

    clock = [_BASE]
    m = Mart({"gender": "men"}, looks=[], now_fn=lambda: clock[0])
    m._score("Filson", -10.0, assign=True)
    m._score("workwear", -10.0, assign=True)

    clock[0] = _BASE + timedelta(days=90)
    assert m.mart_scores()["brand"] == {"filson": -10.0}, "a brand rejection is durable"
    assert m.mart_scores()["tag"] == {"workwear": -3.2825}, "a taste direction still evolves"


def test_the_18_day_regression_the_ruling_names_is_gone():
    """Marcus's specific number, pinned as the thing that must not happen: at 18 days a -10 brand
    score used to read above the drop threshold and the brand shipped again unasked."""
    from datetime import timedelta

    from services.mart.harness.mart import SCORE_DROP_AT, Mart

    clock = [_BASE]
    m = Mart({"gender": "men"}, looks=[], now_fn=lambda: clock[0])
    m._score("Filson", -10.0, assign=True)
    clock[0] = _BASE + timedelta(days=18)
    assert m.score_for("brand", "filson") <= SCORE_DROP_AT
    # And still, a year on. Only the user reverses this.
    clock[0] = _BASE + timedelta(days=365)
    assert m.score_for("brand", "filson") <= SCORE_DROP_AT


def test_the_epsilon_cutoff_still_applies_to_brand_with_decay_off():
    """CD ruling 2c: decay being off does not take the noise floor off with it. Without this a
    residual -0.2 would persist for the life of the account and the bucket would only ever grow —
    the cutoff lived inside the decay path by accident of where it was written."""
    from services.mart.harness.mart import SCORE_EPSILON, Mart

    m = Mart({"gender": "men"}, looks=[])
    m._score("Filson", -0.2)  # below epsilon
    assert abs(-0.2) < SCORE_EPSILON
    assert m.score_for("brand", "filson") == 0.0
    assert "filson" not in m.mart_scores()["brand"]
    # The ledger itself is not mutated — same contract the decayed path carries.
    assert m.brand_scores["filson"]["score"] == -0.2


def test_accumulation_reaches_removal_on_brand_and_still_cannot_on_a_lane():
    """36a for brand, and the R3 ruling it does NOT overturn for lanes. "Less rugged workwear" must
    still not become "none" by repetition — a lane is a direction, four statements about one brand
    are four statements about one brand."""
    from services.mart.harness.mart import ACCUM_FLOOR, ACCUM_FLOOR_BRAND, SCORE_DROP_AT, Mart

    m = Mart({"gender": "men"}, looks=[])
    for _ in range(10):
        m._score("Filson", -3.0)
        m._score("workwear", -3.0)

    assert m.score_for("brand", "filson") == ACCUM_FLOOR_BRAND <= SCORE_DROP_AT
    assert m.score_for("tag", "workwear") == ACCUM_FLOOR > SCORE_DROP_AT


def test_the_write_stamp_still_lands_on_a_brand_even_though_nothing_reads_it_for_decay():
    """The stamp is not removed with the decay. It is how a report says WHEN the user last spoke
    about a brand, and dropping it would lose that for no gain."""
    from services.mart.harness.mart import Mart

    m = Mart({"gender": "men"}, looks=[], now_fn=lambda: _BASE)
    m._score("Filson", -5.0)
    assert m.brand_scores["filson"]["ts"] == _BASE.isoformat()


# ======================================================================================
# E-b — THE PER-NEGATIVE WEIGHT (36d, at -2.7 per board id 62)
# ======================================================================================


def test_the_graduated_ladder_36d_specifies():
    """THE RULING, AS ARITHMETIC. This is the behaviour the fresh curve validates, and it is the
    reason the weight needed its own constant rather than a retune of W_GESTURE."""
    from services.mart.harness.mart import SCORE_DROP_AT, SCORE_FLOOR, W_BRAND_DISLIKE, Mart

    m = Mart({"gender": "men"}, looks=[])
    seen = []
    for _ in range(4):
        m._score("Filson", -W_BRAND_DISLIKE, brand_only=True)
        seen.append(m.score_for("brand", "filson"))

    assert seen == [-2.7, -5.4, -8.1, SCORE_FLOOR]
    assert seen[0] > SCORE_DROP_AT and seen[1] > SCORE_DROP_AT, "1-2 dislikes: ranked lower, still eligible (D3)"
    assert seen[2] <= SCORE_DROP_AT, "3 dislikes: the brand starts disappearing from retrieval"
    assert seen[3] == SCORE_FLOOR, "4 dislikes: matches the typed eliminate band"


def test_2_7_not_2_5_because_2_5_does_not_cross():
    """Board id 59 specified -2.5 AND stated that three dislikes cross the -8 threshold. Both could
    not be true: 3 x -2.5 is -7.5, the predicate is `score <= SCORE_DROP_AT`, and -7.5 does not
    cross. Nothing would have failed — suppression would simply have begun at the fourth dislike
    and the ruling's own third row would not have happened. Flagged at id 61, 2.7 approved at 62."""
    from services.mart.harness.mart import SCORE_DROP_AT, W_BRAND_DISLIKE

    as_ruled_at_59 = 3 * -2.5
    as_shipped = 3 * -W_BRAND_DISLIKE
    assert as_ruled_at_59 > SCORE_DROP_AT, "the number the ruling first named does NOT cross"
    assert as_shipped <= SCORE_DROP_AT, "the number it ships at does"


def test_the_weight_is_brand_only_and_a_card_like_is_untouched():
    """CD ruling 2a. W_GESTURE is also the positive like and is used on the tag channel; retuning it
    globally would have made a card LIKE worth 2.7 and moved a channel that was not on the ruling
    set. Spoken negatives keep routing through W_SOFT / W_DIRECTION / W_ELIMINATION."""
    from services.mart.harness.mart import W_BRAND_DISLIKE, W_DIRECTION, W_GESTURE, W_SOFT, Mart

    assert W_GESTURE == 1.0, "a card LIKE is unchanged"
    assert (W_SOFT, W_DIRECTION) == (3.0, 5.0), "the spoken ladder is unchanged"

    # A lane term reached by the card path no-ops rather than dialling a direction down by 2.7 —
    # that is what `brand_only=True` buys at the call site.
    m = Mart({"gender": "men"}, looks=[])
    assert m._score("rugged workwear", -W_BRAND_DISLIKE, brand_only=True) == []
    assert m.mart_scores()["tag"] == {}


# ======================================================================================
# E-c — SYMPTOM 2: accumulated brand demotion reaches RETRIEVAL (36a)
#
# Acceptance is ATTRIBUTION, not outcome (board id 51). "The brand is absent from the
# filter" was satisfiable without the mechanism doing anything — it may never have been
# in the cut. Every test below names the debug record AND the counterfactual.
# ======================================================================================


def _gate_spec(**uc):
    from dataclasses import dataclass, field

    @dataclass
    class _S:
        category: str = "outerwear"
        query: str = "waxed jacket"
        constraints: dict = field(default_factory=dict)
        user_context: dict = field(default_factory=dict)

    return _S(user_context={"taste_identity": "rugged workwear outdoor", "gender": "men", **uc})


def test_a_floored_brand_score_removes_the_brand_from_the_or_filter():
    """SYMPTOM 2, and the attribution is both halves: the brand WAS in the baseline filter, and it
    is recorded in `eliminated_by_brand_score` rather than merely absent."""
    from services.mart.harness.brand_gate import select_brands
    from services.mart.harness.engine import _safe_graph

    graph = _safe_graph()
    baseline, _ = select_brands(_gate_spec(), graph)
    assert baseline, "fixture must produce a non-empty filter or it pins nothing"
    victim = baseline[0]

    after, debug = select_brands(_gate_spec(mart_scores={"brand": {victim: -10.0}}), graph)
    assert victim not in after, "an eliminated brand still reached the search"
    assert victim in {r["brand"] for r in debug["eliminated_by_brand_score"]}, "and it is attributed"


def test_the_pre_fix_behaviour_is_the_thing_that_changed():
    """The defect as an assertion. Before this, `select_brands` read `tag` and `cat` and never
    `brand`, so a brand at -10 sat in the OR-filter at full strength and what removed it was the
    engine's POST-FETCH exclude — after the search had already spent a slot on it."""
    from services.mart.harness.brand_gate import select_brands
    from services.mart.harness.engine import _safe_graph

    graph = _safe_graph()
    victim = select_brands(_gate_spec(), graph)[0][0]

    # A TAG score at the same magnitude is the channel that always worked; the BRAND score is the
    # one that did not. Both must now remove, or the fix is only half wired.
    _, debug = select_brands(_gate_spec(mart_scores={"brand": {victim: -8.0}}), graph)
    assert victim in {r["brand"] for r in debug["eliminated_by_brand_score"]}


def test_a_brand_above_the_threshold_is_left_completely_alone_at_the_gate():
    """36d's middle band, as Marcus ruled it at board id 71/74. The gate is an OR-filter with no
    ranking semantics that reach the user, so "ranked lower but eligible" is not expressible here
    at ANY magnitude — the brand must be returned untouched and ranked down post-fetch instead.

    RECORDED THOUGH, in `below_brand_gate`. An unrecorded third state is indistinguishable from the
    channel not running, which is exactly what cost the first curve attempt."""
    from services.mart.harness.brand_gate import select_brands
    from services.mart.harness.engine import _safe_graph

    graph = _safe_graph()
    baseline, _ = select_brands(_gate_spec(), graph)
    victim = baseline[0]

    after, debug = select_brands(_gate_spec(mart_scores={"brand": {victim: -5.4}}), graph)
    assert after == baseline, "two dislikes must not change the filter at all"
    assert victim in {r["brand"] for r in debug["below_brand_gate"]}
    assert victim not in {r["brand"] for r in debug["eliminated_by_brand_score"]}


def test_the_score_is_read_signed_so_a_correction_ends_the_demote():
    """The same rule `_away_verdict` carries: the drop is a threshold on a LIVE value, never a
    latch. A user who talked their way back in must not still be demoted."""
    from services.mart.harness.brand_gate import _brand_verdict

    assert _brand_verdict("filson", {"filson": -9.0}, drop_at=-8.0) == ("drop", 9.0)
    assert _brand_verdict("filson", {"filson": -8.0}, drop_at=-8.0) == ("drop", 8.0), "at the door"
    # NO DEMOTE BAND (board id 74). Below the threshold the gate returns the brand untouched — the
    # soft band lives post-fetch at `_candidate_score`, where ranking means something.
    assert _brand_verdict("filson", {"filson": -3.0}, drop_at=-8.0) == ("keep", 0.0)
    assert _brand_verdict("filson", {"filson": 4.0}, drop_at=-8.0) == ("keep", 0.0)
    assert _brand_verdict("filson", {"filson": 0.0}, drop_at=-8.0) == ("keep", 0.0)
    # ABSENCE IS NOT EVIDENCE — the one asymmetry with `_away_verdict`, which defaults a penalty.
    # A default here would invent a demote for every brand in the graph.
    assert _brand_verdict("filson", {}, drop_at=-8.0) == ("keep", 0.0)


def test_there_is_no_brand_demote_left_to_suppress_a_bonus_with():
    """CD ruling 2d asked whether a brand demote must join the suppression predicate. With the
    threshold at BRAND_GATE_AT the question dissolves: a brand is dropped outright or untouched, so
    there is no half-state that could be lifted back. The cancellation class cannot arrive through
    this door because the door no longer exists — which is why the dead branch was REMOVED rather
    than left unreachable."""
    from services.mart.harness.brand_gate import select_brands
    from services.mart.harness.engine import _safe_graph

    graph = _safe_graph()
    victim = select_brands(_gate_spec(), graph)[0][0]
    rec = graph.get_brand(victim) or {}
    tag = next(iter(rec.get("taste_directions") or []), None)
    assert tag, "fixture brand must carry a taste direction or the cancellation cannot be built"

    _, debug = select_brands(
        _gate_spec(
            mart_scores={"brand": {victim: -5.4}, "tag": {tag: 5.0}},
            mart_signals={"toward": [tag], "away": [], "drop": [], "drop_exact": []},
            adjacency_brands=[str(rec.get("full_name") or victim)],
        ),
        graph,
    )
    # Below the gate: recorded, untouched, and the bonuses apply normally — the user has not
    # rejected this brand hard enough for the gate to act. That is the ruling, not a regression.
    assert victim in {r["brand"] for r in debug["below_brand_gate"]}
    assert "demoted_by_brand_score" not in debug, "the dead verdict must be gone, not merely unused"

    # Past the gate there is nothing left to lift: the brand is not in the pool at all.
    after, debug2 = select_brands(
        _gate_spec(
            mart_scores={"brand": {victim: -8.1}, "tag": {tag: 5.0}},
            mart_signals={"toward": [tag], "away": [], "drop": [], "drop_exact": []},
            adjacency_brands=[str(rec.get("full_name") or victim)],
        ),
        graph,
    )
    assert victim not in after
    lifted = (
        {r["brand"] for r in debug2["promoted_by_direction"]}
        | {r["brand"] for r in debug2["promoted_by_adjacency"]}
        | {r["brand"] for r in debug2["promoted_by_category"]}
    )
    assert victim not in lifted


def test_the_two_axes_no_longer_compound_at_the_gate():
    """36c said the two axes compound additively and that it was not being changed. Still true of
    `_candidate_score` post-fetch, where both axes live. No longer true at the GATE, because the
    brand axis contributes no penalty there at all — a consequence of the board id 74 threshold
    rather than a reversal of 36c, and pinned so the next reader does not hunt for it here."""
    from services.mart.harness.brand_gate import select_brands
    from services.mart.harness.engine import _safe_graph

    graph = _safe_graph()
    victim = select_brands(_gate_spec(), graph)[0][0]
    rec = graph.get_brand(victim) or {}
    tag = next(iter(rec.get("taste_directions") or []), None)

    _, debug = select_brands(
        _gate_spec(
            mart_scores={"brand": {victim: -3.0}, "tag": {tag: -5.0}},
            mart_signals={"toward": [], "away": [tag], "drop": [], "drop_exact": []},
        ),
        graph,
    )
    assert victim in {r["brand"] for r in debug["demoted_by_rejection"]}, "the LANE still demotes"
    assert victim in {r["brand"] for r in debug["below_brand_gate"]}, "the brand axis records only"


def test_a_profile_with_no_brand_scores_leaves_the_gate_byte_identical():
    """The degeneracy guarantee that bounds the blast radius to signalled users. Every frozen A/B
    arm and every non-Mart caller carries no brand ledger."""
    from services.mart.harness.brand_gate import select_brands
    from services.mart.harness.engine import _safe_graph

    graph = _safe_graph()
    a, da = select_brands(_gate_spec(), graph)
    b, db = select_brands(_gate_spec(mart_scores={"brand": {}, "tag": {}}), graph)
    assert a == b
    assert da["eliminated_by_brand_score"] == db["eliminated_by_brand_score"] == []
    assert da["below_brand_gate"] == db["below_brand_gate"] == []


def test_three_card_dislikes_end_to_end_remove_the_brand_from_retrieval():
    """THE WHOLE OF PASS E IN ONE TEST: the gesture writes W_BRAND_DISLIKE, the floor lets it reach
    -8.1, decay never lifts it, and the gate now reads the channel it never read. Any one of E-a,
    E-b or E-c missing and this fails."""
    from services.mart.harness.brand_gate import select_brands
    from services.mart.harness.engine import _safe_graph
    from services.mart.harness.mart import W_BRAND_DISLIKE, Mart

    graph = _safe_graph()
    victim = select_brands(_gate_spec(), graph)[0][0]
    display = (graph.get_brand(victim) or {}).get("full_name") or victim

    m = Mart({"gender": "men"}, looks=[])
    for _ in range(3):
        m._score(display, -W_BRAND_DISLIKE, brand_only=True)

    after, debug = select_brands(_gate_spec(mart_scores=m.mart_scores()), graph)
    assert victim not in after
    assert victim in {r["brand"] for r in debug["eliminated_by_brand_score"]}

    # And two dislikes do NOT — the D3 band, end to end on the same path.
    m2 = Mart({"gender": "men"}, looks=[])
    for _ in range(2):
        m2._score(display, -W_BRAND_DISLIKE, brand_only=True)
    after2, debug2 = select_brands(_gate_spec(mart_scores=m2.mart_scores()), graph)
    # AND THE 1-2 BAND NOW HOLDS ON A DEEP SHELF, which is the whole of the board id 74 fix. Before
    # the threshold this assertion was false, and the comment here said so rather than pretending.
    assert victim in after2, "two dislikes leave the served feed alone"
    assert victim in {r["brand"] for r in debug2["below_brand_gate"]}
    assert victim not in {r["brand"] for r in debug2["eliminated_by_brand_score"]}


def test_the_1_2_band_is_no_longer_shelf_depth_dependent():
    """THE DEFECT BOARD ID 74 FIXED, pinned from the other side.

    Before the threshold, a demote was a fit PENALTY and `select_brands` then took the top
    `max_brands`, so whether a once-disliked brand survived depended on what it was competing
    against. MEASURED at the time, and the reason Marcus ruled:

        outerwear / boots / belts (6 in the cut)   ONE dislike dropped it from the filter
        sweatpants (1 candidate)                   TWO dislikes and it was still there

    A gate penalty is invisible on a thin lane and total on a deep one, at any magnitude — which is
    why no change to W_BRAND_DISLIKE could have fixed it and why the threshold had to move instead.

    NOW the 1-2 band is identical everywhere: the gate is untouched, and the ranking effect the
    ruling asks for happens post-fetch at `_candidate_score`, which is the layer that has ranking
    semantics in the first place."""
    from services.mart.harness.brand_gate import select_brands
    from services.mart.harness.engine import _safe_graph

    graph = _safe_graph()
    for category in ("outerwear", "boots", "belts", "sweatpants"):
        spec = _gate_spec()
        spec.category = category
        baseline, _ = select_brands(spec, graph)
        if not baseline:
            continue
        victim = baseline[0]
        for score in (-2.7, -5.4):
            after_spec = _gate_spec(mart_scores={"brand": {victim: score}})
            after_spec.category = category
            after, _ = select_brands(after_spec, graph)
            assert after == baseline, f"{category} at {score}: the 1-2 band must not touch the gate"


# ======================================================================================
# THE BRAND LEDGER ON THE REPORT (board id 72)
#
# E-c computed `eliminated_by_brand_score` / `below_brand_gate` specifically so the
# accumulation curve would be readable, and did not carry them out of the gate debug.
# Third instance of the shape this round, and the first inside a commit whose stated
# purpose was making a measurement possible.
# ======================================================================================


def test_the_gate_debug_keys_reach_the_per_need_row():
    """The layer the value stopped at. `_signal_effect_rollup` reads the ROW, not the gate debug."""
    from services.mart.harness.feed import _signal_effect_rollup

    rollup = _signal_effect_rollup(
        [
            {
                "eliminated_by_brand_score": [{"brand": "carhartt", "score": -10.0}],
                "below_brand_gate": [{"brand": "filson", "score": -5.4}],
            }
        ]
    )
    assert rollup["brand_eliminated"] == {"carhartt": -10.0}
    assert rollup["brand_below_gate"] == {"filson": -5.4}


def test_the_brand_ledger_renders_on_the_signals_block():
    """CD id 72: "I cannot separate demotion from churn." A monotonic 2-1-0 in the served feed is
    suggestive and is not evidence — the ledger line is."""
    from mart_mcp.server import _short_line

    line = _short_line(
        {
            "standalone_meta": {
                "signal_effect": {
                    "needs": 7,
                    "scores": {"brand:carhartt": -8.1},
                    "brand_eliminated": {"carhartt": -8.1},
                }
            }
        }
    )
    assert "brand-eliminated" in line and "carhartt" in line


def test_a_brand_the_gate_left_alone_is_absent_from_both_lines():
    """THE THIRD STATE, and the one the threshold ruling turns on: a brand carrying a score that the
    gate deliberately ignored. Present in `scores`, absent from both outcome lines."""
    from mart_mcp.server import _short_line

    line = _short_line({"standalone_meta": {"signal_effect": {"needs": 7, "scores": {"brand:carhartt": -2.7}}}})
    assert "carhartt" in line, "the score it holds is still visible"
    assert "brand-eliminated" not in line
    assert "brand-demoted" not in line


def test_the_two_channels_stay_separable_on_the_page():
    """A lane exclusion and a brand rejection are different facts. Rolling them together is what
    would make the curve unreadable again."""
    from services.mart.harness.feed import _signal_effect_rollup

    rollup = _signal_effect_rollup(
        [
            {
                "eliminated_by_rejection": ["patagonia"],
                "eliminated_by_brand_score": [{"brand": "carhartt", "score": -10.0}],
            }
        ]
    )
    assert rollup["pool_excluded"] == ["patagonia"]
    assert rollup["brand_eliminated"] == {"carhartt": -10.0}


def test_a_drop_with_no_brand_ledger_activity_renders_neither_key():
    """Present-only, the contract every instrument in this file follows. A fabricated zero here
    would read as "the channel ran and did nothing", which is the ambiguity being closed."""
    from services.mart.harness.feed import _signal_effect_rollup

    rollup = _signal_effect_rollup([{"graph_prefer": {"reordered": False}}])
    assert "brand_eliminated" not in rollup
    assert "brand_demoted" not in rollup


# ======================================================================================
# OPTION A — the Catalog exemption narrowed to GATED rows (Marcus, board id 74)
#
# R4 Pass B's tier 2 removed the premise the exemption rests on. The exemption's own
# docstring states it: "the router only gates to vouched shop GIDs". Tier 2 does not.
# ======================================================================================


_CARHARTT_VIA_RETAILER = {
    "title": "Carhartt Men's Canvas Mesh Back Patch Cap",
    "brand": "Work N Gear",
    "source": "Work N Gear",
}


def _cat_row(**kw):
    from services.mart.retrieval.base import ENGINE_CATALOG

    return {**_CARHARTT_VIA_RETAILER, "engine": ENGINE_CATALOG, **kw}


def test_a_tier_2_row_recovers_the_brand_and_a_tier_1_row_keeps_the_seller():
    """THE FIX. On a gated row the seller IS the brand and re-deriving it can only make it worse
    (the Alex Mill "Jordan" case). On an ungated row the seller is whoever stocks the item."""
    from services.mart.harness.brands import resolve_brand

    assert resolve_brand(_cat_row(catalog_tier=2)) == "Carhartt"
    assert resolve_brand(_cat_row(catalog_tier=1)) == "Work N Gear"


def test_a_catalog_row_with_no_tier_stamp_keeps_the_exemption():
    """Every pre-existing caller and fixture is byte-identical. The narrowing is opt-in via a
    stamped field, so nothing that does not say which tier it is changes behaviour."""
    from services.mart.harness.brands import resolve_brand

    assert resolve_brand(_cat_row()) == "Work N Gear"


def test_the_tier_is_a_stamped_field_and_not_an_inference():
    """CD's condition: "an inference about which tier served a row is exactly the kind of thing
    that will be wrong six months from now with nothing to catch it." Stamped where the row is
    built, and named on the Product contract because `from_raw` reads a FIXED field list."""
    from services.mart.harness.engine import Product
    from services.mart.retrieval import PRODUCT_FIELDS
    from services.mart.retrieval.catalog_mapper import map_products

    assert "catalog_tier" in PRODUCT_FIELDS
    raw = [
        {
            "id": "gid://1",
            "title": "Carhartt Cap",
            "variants": [
                {
                    "id": "v1",
                    "price": {"amount": 3500, "currency": "USD"},
                    "url": "https://x.com/p",
                    "seller": {"name": "Work N Gear", "url": "https://x.com"},
                }
            ],
        }
    ]
    assert map_products(raw, tier=2)[0]["catalog_tier"] == 2
    assert map_products(raw, tier=1)[0]["catalog_tier"] == 1
    # And it SURVIVES the Product boundary, which is where the three sibling fields were lost once.
    assert Product.from_raw(map_products(raw, tier=2)[0]).catalog_tier == 2


def test_the_dead_accumulation_channel_is_alive():
    """THE WHOLE POINT. `_resolve_card` uses the entry's brand as the gesture term, so before this
    a tier-2 card dislike wrote `_score("Work N Gear", brand_only=True)` -> brand_slug "" ->
    off-graph -> DROPPED. No score at any magnitude, and the ledger line was empty because there
    was nothing in it. OBSERVED on CD's r5e_curve27_cole, where tier 2 served 8 of 7 needs."""
    from services.fashion.brand_graph import brand_slug
    from services.mart.harness.brands import resolve_brand
    from services.mart.harness.mart import W_BRAND_DISLIKE, Mart

    assert brand_slug("Work N Gear") == "", "the retailer is off-graph — this is why it vanished"

    m = Mart({"gender": "men"}, looks=[])
    resolved = resolve_brand(_cat_row(catalog_tier=2))
    assert m._score(resolved, -W_BRAND_DISLIKE, brand_only=True) == [("brand", "carhartt")]
    assert m.mart_scores()["brand"] == {"carhartt": -W_BRAND_DISLIKE}


def test_the_signal_card_stops_naming_the_retailer():
    """Falls out for free and is pinned so it cannot silently regress (CD's ask). The panel and the
    ledger read the SAME value — that identity is why the display defect was the correctness one."""
    from services.mart.harness.brands import resolve_brand

    assert "Work N Gear" not in resolve_brand(_cat_row(catalog_tier=2))


def test_max_per_brand_can_now_count_tier_2_rows():
    """The second free consequence. Two Carhartt items from two different retailers used to read as
    two different brands, so the cap could not see them."""
    from services.mart.harness.brands import resolve_brand

    a = resolve_brand(_cat_row(catalog_tier=2))
    b = resolve_brand(_cat_row(catalog_tier=2, brand="Blain's Farm & Fleet", source="Blain's Farm & Fleet"))
    assert a == b == "Carhartt", "one brand, two retailers — the cap sees one brand"


def test_a_graph_failure_declines_instead_of_raising_into_the_feedback_path():
    """`resolve_adjacency` states the rule one module over: "a graph load failure must not take the
    feedback path down with it". `neighbours_for_lane` walks the graph through `_graph_rows`, which
    does not guard itself, so an unloadable graph raised out of `apply_feedback` on a user's turn
    while the graph path next door degraded to an honest decline."""
    from services.mart.harness import catalog_adjacency as ca

    class _Boom:
        configured = True

        def search(self, *a, **kw):
            return [
                {
                    "id": "1",
                    "title": "Heavyweight Workwear Chore Jacket",
                    "variants": [
                        {
                            "id": "v",
                            "price": {"amount": 18000, "currency": "USD"},
                            "url": "https://x.com/p",
                            "seller": {"name": "Some Indie Co"},
                        }
                    ],
                }
            ]

    original = ca._graph_rows
    try:
        ca._graph_rows = lambda: (_ for _ in ()).throw(RuntimeError("graph unreadable"))
        ca._TIER_CALIBRATION = None
        names, diag = ca.resolve_adjacency_via_catalog("Some Indie Co", "lateral", client=_Boom())
        assert names == []
        assert diag["reason"] in ("no_lane", "lane_failed"), diag
    finally:
        ca._graph_rows = original
        ca._TIER_CALIBRATION = None
