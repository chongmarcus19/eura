"""R5 Pass C — the register axis, and the terms that route to a slot instead of to the whole feed.

Pass C's two problems share one shape: a signal that reaches only part of what it should.

PROBLEM 1 — the away steer reaches only the graph, and INVERTS across it. `_candidate_score` has a
    brand axis (dict-miss on an empty `_score_slug` -> 0.0 off-graph) and a tag axis (`dirs` comes
    only from `_graph_brand_index` -> empty off-graph). So "less rugged workwear" demoted Filson and
    Taylor Stitch to tier -2 and left 5.11 Tactical at tier 0, above them. The register axis reads
    the PRODUCT, so it acts identically on a vouched brand and on a merchant nobody has vouched.

PROBLEM 7 — the underfill is the GENERATOR. Measured: every need had 3-9 candidates and 6 of 7 were
    covered, and the feed still shipped 4, because `lane_terms` fell back to raw strings for four
    unresolved toward terms and the FEED FOCUS line told the model to propose only things living
    inside "Japanese raw denim, men's running shoes, running shoes, scarves".

Fully offline + deterministic. No LLM, no SerpAPI, no DB.
Run:  cd backend && pytest tests/test_mart_r5_pass_c.py -q
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.fashion.register_lexicon import RegisterLexicon, resolve_registers

# ---------------------------------------------------------------------------------------------
# The fixture lexicon. The REAL rows live on the data branch (curated-data guard: data travels
# alone), so every test here injects its own — which is also what keeps these tests honest when
# Marcus revises the authored tokens.
# ---------------------------------------------------------------------------------------------

FIXTURE_ROWS = [
    {
        "register": "tactical",
        "triggers": ["rugged workwear", "rugged work wear", "tactical", "military", "army surplus"],
        "tokens": ["tactical", "duty belt", "garrison belt", "chest rig", "combat boot", "recon"],
        "provenance": {"source": "cc_generated"},
    },
    {
        "register": "western",
        "triggers": ["rugged workwear", "rugged work wear", "western", "cowboy", "ranch"],
        "tokens": ["western", "cowboy", "roper", "ranch", "square toe", "cattleman"],
        "provenance": {"source": "cc_generated"},
    },
    {
        "register": "workwear_safety",
        "triggers": ["rugged workwear", "rugged work wear", "workwear", "work gear"],
        "tokens": ["work boot", "work pant", "workwear", "moc toe", "steel toe", "soft toe"],
        "provenance": {"source": "cc_generated"},
    },
    {
        "register": "outdoor_technical",
        "triggers": ["outdoorsy", "technical", "hiking gear"],
        "tokens": ["barefoot", "zero drop", "softshell", "gore tex", "hiking boot"],
        "provenance": {"source": "cc_generated"},
    },
]


@pytest.fixture
def lex(tmp_path: Path) -> RegisterLexicon:
    p = tmp_path / "register_lexicon.jsonl"
    p.write_text("\n".join(json.dumps(r) for r in FIXTURE_ROWS) + "\n")
    return RegisterLexicon(p)


# ---------------------------------------------------------------------------------------------
# Step 21 — the pre-registered routing freeze
#
# Frozen BEFORE any code read the file, exactly as Pass B's canonicalisation freeze was, because
# the failure mode this guards against is authoring tokens until a number goes green.
# ---------------------------------------------------------------------------------------------


def test_the_pivot_phrase_selects_the_three_registers_it_was_authored_for(lex):
    assert lex.registers_for("rugged workwear") == ["tactical", "western", "workwear_safety"]


@pytest.mark.parametrize(
    "phrasing",
    [
        "rugged workwear",
        "Rugged Workwear",
        "rugged  workwear",
        "rugged work wear",
        "the rugged workwear",
        "rugged workwear stuff",
        "no rugged workwear",
    ],
)
def test_the_trigger_lookup_forgives_phrasing(lex, phrasing):
    """CANONICALISATION AT THE LOOKUP, reusing `rejection_lexicon._canon` — the same identity, not a
    second one that can drift from it. Pass B measured the cost of a literal lookup: 8 of 25
    realistic phrasings resolved against six authored rows, and the CONTENT was fine.

    `less rugged workwear` is deliberately NOT in this list. The classifier already separates the
    target span from the modifier (P2 Case A, shipped in Pass B and re-measured 6 of 6 in Pass C),
    so what reaches the ledger is `rugged workwear` — see the test below. Widening
    `_WRAPPER_LEAD` to strip `less` would change REJECTION resolution too, and zero over-reach on
    canonicalisation is on the Pass B do-not-regress list.
    """
    assert lex.registers_for(phrasing) == ["tactical", "western", "workwear_safety"]


@pytest.mark.parametrize(
    "term",
    [
        "flashy sneakers",
        "logo tees",
        "boring jeans",
        "basic denim jacket",
        "fast fashion jeans",
        "slim fits",
        "tight",
        "trendy",
        "Uniqlo",
        "navy",
    ],
)
def test_the_terms_pass_b_pinned_as_unresolved_select_no_register(lex, term):
    """THE OVER-REACH GUARD, and the reason it is a parametrized list rather than a comment.

    Pass B's do-not-regress list names these as terms that must keep resolving to nothing. A new
    resolver is exactly how that quietly stops being true — `flashy sneakers` must not reach a
    register any more than it reaches the `flashy` lexicon row, because the user constrained their
    rejection to a category and expanding it would prune far more than they asked for.
    """
    assert lex.registers_for(term) == []


# ---------------------------------------------------------------------------------------------
# Token matching — measured over the real corpus (evals/run_state/ + the live post-pivot pool)
# ---------------------------------------------------------------------------------------------

ALL = ["tactical", "western", "workwear_safety", "outdoor_technical"]


@pytest.mark.parametrize(
    "source,title,expected",
    [
        # OFF-GRAPH rows Marcus's post-pivot feed actually served, or that sat in its pool.
        ("Blue Collar Mercantile", "5.11 Tactical 74512 Men's ABR Pro Cargo Pant", ["tactical"]),
        ("VAQUERO BOOTS", "Besserro Men's Tan Chelsea Boots Square Toe", ["western"]),
        ("Ak'kin Footwear", "ESTABLO Men's Moc soft Toe Work Boot, Tan", ["workwear_safety"]),
        ("Lems Shoes", "Men's Chelsea Suede Barefoot Boot", ["outdoor_technical"]),
        ("Johnston & Murphy", "Johnston & Murphy Men's Western Pebbled Leather Belt", ["western"]),
        # ON-GRAPH rows from the same corpus that must NOT be caught. These are the over-reach
        # cases: an off-graph row is not the same thing as an off-register one, and conflating the
        # two is the merchant-tiering direction Marcus's graph deferral rules out.
        ("Alex Mill", "Alex Mill Double Pleated Pant In Vintage Twill", []),
        ("Alex Mill", "Painter Pant In Recycled Denim", []),
        ("Folk", "Assembly Utility Trouser - Light Olive Chunky Ripstop", []),
        ("Beckett Simonon", "Bolton Chelsea Boots - Men's", []),
        ("Billings Army Navy", "Filson Leather Belt", []),
    ],
)
def test_tokens_match_the_product_not_the_seller(lex, source, title, expected):
    """`Billings Army Navy | Filson Leather Belt` is the row that decided two authored tokens.

    `army navy` would catch it — and it is a FILSON belt. The brand axis already handles Filson;
    demoting it on the strength of who happened to stock it is the axis doing damage. Same for
    `painter` against Alex Mill's Painter Pant. Both were excluded on suspicion when the lexicon was
    drafted and are now excluded on a measurement: they were the only two real false positives in
    144 on-graph rows.
    """
    assert lex.matches((source, source, title), ALL) == expected


def test_a_product_advertising_the_absence_is_never_matched(lex):
    """The negation guard, inherited free by matching through `domains.matches_attribute` rather
    than by substring. 7 of 8 negation cases false-dropped when number agreement was tried without
    it. A product that says it is NOT the thing is the best possible match for someone who rejected
    the thing, and dropping it is the worst possible failure."""
    assert lex.matches(("X", "X", "Non-Tactical Relaxed Trouser"), ALL) == []
    assert lex.matches(("X", "X", "Tactical-Free Wool Trouser"), ALL) == []


def test_number_agreement_holds_in_both_directions(lex):
    """Users say "work boots"; product copy says "Work Boot"."""
    assert lex.matches(("X", "X", "Heritage Work Boot"), ALL) == ["workwear_safety"]
    assert lex.matches(("X", "X", "Heritage Work Boots"), ALL) == ["workwear_safety"]


def test_one_product_can_claim_two_registers_and_order_follows_the_caller(lex):
    hits = lex.matches(("X", "X", "Tactical Ranch Work Boot"), ALL)
    assert hits == ["tactical", "western", "workwear_safety"]
    assert lex.matches(("X", "X", "Tactical Ranch Work Boot"), ["workwear_safety", "tactical"]) == [
        "workwear_safety",
        "tactical",
    ]


# ---------------------------------------------------------------------------------------------
# Degradation — the code branch ships without the data file, by design
# ---------------------------------------------------------------------------------------------


def test_a_missing_data_file_degrades_to_no_registers(tmp_path):
    """The curated-data guard forces the loader and the rows onto separate branches, so "file
    absent" is a REAL state on main between the two merges — not a defensive hypothetical. It must
    be byte-identical to pre-Pass-C behaviour."""
    empty = RegisterLexicon(tmp_path / "does_not_exist.jsonl")
    assert empty.registers_for("rugged workwear") == []
    assert empty.matches(("X", "X", "5.11 Tactical Cargo Pant"), ALL) == []


def test_a_register_with_no_tokens_is_not_indexed(tmp_path):
    """A register that can never match a product would let an away term report itself resolved
    while enforcing nothing — Problem 7's failure mode one lane over."""
    p = tmp_path / "r.jsonl"
    p.write_text(json.dumps({"register": "hollow", "triggers": ["x"], "tokens": []}) + "\n")
    assert RegisterLexicon(p).registers_for("x") == []


def test_resolve_registers_reports_a_miss_rather_than_omitting_it(lex):
    """A term selecting nothing is PRESENT with an empty list. The caller has to be able to say
    "this away term reached no register" rather than infer it from absence — the same
    resolved-vs-silent distinction `expand_rejections` exists to preserve."""
    got = resolve_registers(["rugged workwear", "trendy"], lexicon=lex)
    assert got["trendy"] == []
    assert got["rugged workwear"] == ["tactical", "western", "workwear_safety"]


# ---------------------------------------------------------------------------------------------
# 22a — the register axis on the sort, and the band that drops when a demote cannot reach
# ---------------------------------------------------------------------------------------------

from types import SimpleNamespace  # noqa: E402

from services.mart.harness.engine import (  # noqa: E402
    Product,
    _apply_taste_sourcing,
    _resolve_register_scores,
)


def _p(title: str, source: str) -> Product:
    return Product(
        product_id=title[:10],
        title=title,
        brand=source,
        raw_price="$120.00",
        price_amount=120.0,
        price_currency="USD",
        image_url="",
        product_url=f"https://{source.lower().replace(' ', '')}.com/x",
        source=source,
        domain=f"{source.lower().replace(' ', '')}.com",
        engine="serpapi",
    )


def _spec(away, tags, brands=None):
    return SimpleNamespace(
        query="tapered trouser",
        category="trousers",
        user_context={
            "mart_signals": {"toward": [], "away": list(away)},
            "mart_scores": {"brand": dict(brands or {}), "tag": dict(tags)},
        },
    )


@pytest.fixture
def wired(lex, monkeypatch):
    """Point the engine's lazily-loaded singleton at the fixture rows."""
    import services.fashion.register_lexicon as rl

    monkeypatch.setattr(rl, "_singleton", lex)
    return lex


# Marcus post-pivot, verbatim from the observed ledger: "less rugged workwear" is `strong`, so the
# tags it resolves to sit at -5. This is the exact state the R4 arc ran under.
MARCUS_PIVOT_TAGS = {"classic": 10.0, "minimalist": 5.0, "outdoor": -5.0, "workwear": -5.0}


def test_the_measured_inversion_is_gone(wired):
    """THE ACCEPTANCE READ FOR PROBLEM 1, replayed against the pool that produced it.

    Before: 5.11 Tactical sorted at tier 0, ABOVE Filson at tier -2, because an off-graph candidate
    misses both graph-keyed axes and therefore scores a neutral 0.0 rather than an unknown. The
    demote inverted across the graph edge.

    WHAT THE FIX ACTUALLY DOES, stated precisely because the ordering alone would over-claim it: the
    register axis moves the tactical cargo pant from tier 0 into tier -2, the same band as the
    demoted graph brands. It does not invent an ordering below them — the existing `not in_graph`
    tiebreak does that, and correctly, once the two candidates are finally in the same band. The
    defect was never the tiebreak; it was a rejected product reading as neutral.
    """
    pool = [
        _p("5.11 Tactical Defender-Flex Cargo Pant", "5.11 Tactical"),
        _p("Filson Dry Tin Cloth Utility Pant", "Filson"),
        _p("Ami Paris Pleated Wool Trouser", "Ami Paris"),
    ]
    spec = _spec(["rugged workwear"], MARCUS_PIVOT_TAGS, brands={"filson": -5.0})
    out = _apply_taste_sourcing(list(pool), spec, _graph())
    tiers = {p.source: p.taste_tier for p in out}
    assert tiers["5.11 Tactical"] == -2, "the off-graph tactical pant must no longer score as neutral"
    assert tiers["Ami Paris"] == 2
    titles = [p.title for p in out]
    assert titles.index("Filson Dry Tin Cloth Utility Pant") < titles.index("5.11 Tactical Defender-Flex Cargo Pant"), (
        "the tactical cargo pant must no longer outrank the brand the user was actually shown"
    )
    assert titles[0].startswith("Ami Paris")


def test_without_the_register_axis_the_same_pool_still_inverts(lex, monkeypatch):
    """The control. Same pool, same ledger, empty lexicon — the defect reproduces, which is what
    makes the assertion above a measurement rather than a coincidence of sort order."""
    import services.fashion.register_lexicon as rl

    monkeypatch.setattr(rl, "_singleton", RegisterLexicon(Path("/nonexistent/x.jsonl")))
    pool = [
        _p("5.11 Tactical Defender-Flex Cargo Pant", "5.11 Tactical"),
        _p("Filson Dry Tin Cloth Utility Pant", "Filson"),
    ]
    spec = _spec(["rugged workwear"], MARCUS_PIVOT_TAGS, brands={"filson": -5.0})
    out = _apply_taste_sourcing(list(pool), spec, _graph())
    assert [p.source for p in out] == ["5.11 Tactical", "Filson"]
    assert out[0].taste_tier == 0


def test_a_strong_away_demotes_but_does_not_drop_while_separation_exists(wired):
    """ "Less" keeps meaning less wherever there is something left to outrank the demoted class.
    Board id 22/23's ratified rule, unchanged by this axis."""
    pool = [
        _p("5.11 Tactical Defender-Flex Cargo Pant", "5.11 Tactical"),
        _p("Ami Paris Pleated Wool Trouser", "Ami Paris"),
    ]
    counters: dict = {}
    out = _apply_taste_sourcing(list(pool), _spec(["rugged workwear"], MARCUS_PIVOT_TAGS), _graph(), counters=counters)
    assert len(out) == 2, "nothing is dropped — the demote had somewhere to sink it to"
    assert out[0].source == "Ami Paris"
    assert "register_dropped" not in (counters.get("taste_sourcing") or {})


def test_a_strong_away_escalates_to_a_drop_when_the_register_is_the_whole_pool(wired):
    """CD Ruling 2, and the case that motivated it. Marcus's `boots` and `trousers` pools came back
    100% off-graph and wholly tactical; a rerank there can only order tactical against tactical."""
    pool = [
        _p("5.11 Tactical Defender-Flex Cargo Pant", "5.11 Tactical"),
        _p("Ariat Rebar Tactical Work Pant", "Centre Boot Company"),
    ]
    counters: dict = {}
    out = _apply_taste_sourcing(list(pool), _spec(["rugged workwear"], MARCUS_PIVOT_TAGS), _graph(), counters=counters)
    assert out == []
    ts = counters["taste_sourcing"]
    assert ts["register_pool_wipe"] is True
    assert ts["register_dropped"] == 2
    assert ts["floor_fired"] is True


def test_the_register_wipe_is_scoped_to_the_grid_and_spares_the_look_half(wired):
    """The same pool, the same signal, two surfaces — and only the grid may be emptied by it.

    The wipe fires when a SOFT-negative register matches EVERY candidate for a role. On the grid
    that is correct: the need ships short rather than serving what the user leaned away from. On
    the look half it empties a ROLE, which leaves the look incomplete, and an incomplete look no
    longer ships at all — so an accumulated soft signal could delete a whole outfit. Wrong
    severity for an editorial surface.

    What is NOT spared is the hard band: a candidate driven to `_REGISTER_DROP_AT` is still cut on
    both halves, which is what "hard signals still reach looks" means concretely."""
    pool = [
        _p("5.11 Tactical Defender-Flex Cargo Pant", "5.11 Tactical"),
        _p("Ariat Rebar Tactical Work Pant", "Centre Boot Company"),
    ]
    spec = _spec(["rugged workwear"], MARCUS_PIVOT_TAGS)

    grid: dict = {}
    assert _apply_taste_sourcing(list(pool), spec, _graph(), counters=grid) == []
    assert grid["taste_sourcing"]["register_pool_wipe"] is True

    look: dict = {}
    kept = _apply_taste_sourcing(list(pool), spec, _graph(), counters=look, register_wipe=False)
    assert kept, "the look half keeps a role rather than losing the whole outfit to a soft lean"
    assert look.get("taste_sourcing", {}).get("register_pool_wipe") is not True


def test_accumulation_can_never_reach_the_drop_band(wired):
    """ACCUM_FLOOR caps accumulated dial-downs at -7, one full band short of -8. The register axis
    inherits that for free by reading the magnitude off the tags the term already deposited on,
    rather than carrying a second ladder that could disagree."""
    accumulated = {"outdoor": -7.0, "workwear": -7.0}
    scores, _ = _resolve_register_scores(["rugged workwear"], accumulated)
    assert scores and all(s > -8.0 for s in scores.values())


def test_an_eliminate_reaches_the_drop_band_on_its_own(wired):
    """An assigned -10 is the user saying something absolute, and only that opens the door."""
    scores, resolution = _resolve_register_scores(["rugged workwear"], {"outdoor": -10.0, "workwear": -10.0})
    assert scores["tactical"] == -10.0
    assert resolution["rugged workwear"] == ["tactical", "western", "workwear_safety"]


def test_a_term_that_deposited_nothing_falls_back_to_the_soft_tier(wired):
    """Under-reacting costs the user one more sentence; over-reacting removes something they never
    asked to lose. Same rule `apply_feedback` uses for a term with no parsed strength."""
    scores, _ = _resolve_register_scores(["tactical"], {})
    assert scores == {"tactical": -3.0}


def test_the_axis_is_inert_when_the_lexicon_has_no_rows(monkeypatch):
    """Main between the code merge and the data merge. Must be byte-identical to today."""
    import services.fashion.register_lexicon as rl

    monkeypatch.setattr(rl, "_singleton", RegisterLexicon(Path("/nonexistent/register_lexicon.jsonl")))
    pool = [_p("5.11 Tactical Defender-Flex Cargo Pant", "5.11 Tactical"), _p("Ami Paris Wool Trouser", "Ami Paris")]
    out = _apply_taste_sourcing(list(pool), _spec(["rugged workwear"], MARCUS_PIVOT_TAGS), _graph())
    assert len(out) == 2


def test_no_away_terms_means_no_register_scores(wired):
    assert _resolve_register_scores([], MARCUS_PIVOT_TAGS) == ({}, {})


def _graph():
    from services.fashion.brand_graph import get_brand_graph

    return get_brand_graph()


# ---------------------------------------------------------------------------------------------
# 22a — THE FLOOR. A register wipe re-queries before it is allowed to ship short.
#
# The filter and the floor are one change (CD board id 5, Ruling 3). The wipe fires exactly where
# the pool was measured 100% off-graph — Marcus's boots and trousers — so absorbing M1's ship-short
# as the default would take a full 7-card post-pivot feed to 5 and call it a fix.
# ---------------------------------------------------------------------------------------------

from services.mart.harness.engine import run_spec_through_engine  # noqa: E402
from services.mart.harness.specs import ProductSpec  # noqa: E402


def _raw(title: str, source: str) -> dict:
    return {
        "product_id": title[:10],
        "title": title,
        "brand": source,
        "price": "$120.00",
        "extracted_price": 120.0,
        "source": source,
        "product_link": f"https://{source.lower().replace(' ', '')}.com/x",
        "thumbnail": "",
    }


def _wipe_spec():
    return ProductSpec(
        spec_id="n1",
        category="trousers",
        query="straight leg trouser",
        intent="vouched",
        user_context={
            "gender": "men",
            "mart_signals": {"toward": [], "away": ["rugged workwear"]},
            "mart_scores": {"brand": {}, "tag": MARCUS_PIVOT_TAGS},
        },
    )


def test_a_wipe_requeries_the_open_web_and_is_rescued_by_it(wired):
    """The measured shape: tier 2's ungated Catalog call was the door the tactical class came
    through, so tier 3 with no brand constraint is a genuinely different index, not a retry."""
    calls: list[tuple] = []

    def search_fn(query, brands, max_results, start, max_price=None):
        calls.append((query, brands))
        if len(calls) == 1:  # the gated pull — wholly tactical, exactly what Marcus's boots need was
            return [
                _raw("5.11 Tactical Defender-Flex Cargo Pant", "5.11 Tactical"),
                _raw("Ariat Rebar Tactical Work Pant", "Centre Boot Company"),
            ]
        return [_raw("Ami Paris Pleated Wool Trouser", "Ami Paris")]

    counters: dict = {}
    out = run_spec_through_engine(_wipe_spec(), "brand_gate_filtered_sourced", search_fn, counters=counters)
    assert len(calls) >= 2, "the wipe must ask a second time before shipping short"
    assert [p.source for p in out] == ["Ami Paris"]
    rq = counters["taste_sourcing"]["register_requery"]
    assert rq["fired"] is True and rq["rescued"] == 1
    assert any(q.get("fallback") == "register_wipe" for q in counters.get("queries") or [])


def test_a_wipe_the_requery_cannot_rescue_still_ships_short(wired):
    """The floor is not an excuse to serve the register anyway. The axis is re-applied to the second
    pool, and a second wholly-register pool ships short under M1 exactly as before."""

    def search_fn(query, brands, max_results, start, max_price=None):
        return [_raw("5.11 Tactical Defender-Flex Cargo Pant", "5.11 Tactical")]

    counters: dict = {}
    out = run_spec_through_engine(_wipe_spec(), "brand_gate_filtered_sourced", search_fn, counters=counters)
    assert out == []
    rq = counters["taste_sourcing"]["register_requery"]
    assert rq["fired"] is True and rq["rescued"] == 0


def test_no_wipe_means_no_extra_call(wired):
    """Cost control: the requery is bounded by the number of wipes, not by the number of needs."""
    calls: list[tuple] = []

    def search_fn(query, brands, max_results, start, max_price=None):
        calls.append((query, brands))
        return [
            _raw("5.11 Tactical Defender-Flex Cargo Pant", "5.11 Tactical"),
            _raw("Ami Paris Pleated Wool Trouser", "Ami Paris"),
        ]

    counters: dict = {}
    out = run_spec_through_engine(_wipe_spec(), "brand_gate_filtered_sourced", search_fn, counters=counters)
    assert len(out) == 2
    assert len(calls) == 1
    assert "register_requery" not in (counters.get("taste_sourcing") or {})


# ---------------------------------------------------------------------------------------------
# 22b — where an unresolved toward term is allowed to steer
#
# The lane string used to carry the raw term, over a sentence telling the model to propose only
# things living INSIDE it. Richard's four unresolved terms were three garment nouns and a fabric,
# and the drop that followed was denim, denim, sneakers, sneakers, accessories x3 — seven slots on
# three garment families, every need covered with 3-9 candidates, shipping 4 of 8.
# ---------------------------------------------------------------------------------------------

from services.mart.harness.need_generator import (  # noqa: E402
    ROUTE_MODIFIER,
    ROUTE_NONE,
    ROUTE_SLOT,
    _focus_directive,
    classify_directions,
    lane_terms,
    requested_slots,
    route_toward_term,
)

# The four terms in Richard's ledger on the drop that collapsed, verbatim.
RICHARD_TOWARD = ["Japanese raw denim", "men's running shoes", "running shoes", "scarves"]


@pytest.mark.parametrize(
    "term,kind,categories",
    [
        # SLOT — the term names a garment or a category.
        ("Japanese raw denim", ROUTE_SLOT, ["denim"]),
        ("men's running shoes", ROUTE_SLOT, ["sneakers"]),
        ("chelsea boots", ROUTE_SLOT, ["boots"]),
        # `scarves` is the regression guard. It routes through the PLURAL index entry: `_words`
        # singularises by stripping one trailing 's', which turns "scarves" into "scarve" and never
        # meets the authored "scarf". Scarves is also one of the two asks that demonstrably WORKED
        # on the observed run, so losing it would have been a regression introduced by the fix.
        # R5 Pass C §23 landed and the DERIVED index self-healed: this routed to `accessories`
        # before the split and to `scarves` after it, with no change to the router. That is the
        # ordering dependency 22b was built to dissolve, observed rather than argued.
        ("scarves", ROUTE_SLOT, ["scarves"]),
        # MODIFIER — names a material or a craft, so it steers a bounded set of slots and no more.
        ("linen", ROUTE_MODIFIER, ["shirts", "trousers", "knitwear"]),
        ("goodyear welted", ROUTE_MODIFIER, ["boots"]),
        ("selvedge", ROUTE_MODIFIER, ["denim"]),
        # NONE — names neither. Amendment 1: no third path.
        ("elevated basics", ROUTE_NONE, []),
        ("Danner", ROUTE_NONE, []),
    ],
)
def test_a_toward_term_routes_to_a_slot_a_modifier_or_nowhere(term, kind, categories):
    route = route_toward_term(term)
    assert route["kind"] == kind
    assert route["categories"] == categories


def test_the_lane_no_longer_carries_a_garment_noun():
    """The acceptance read for Problem 7's headline case. A lane is for lanes."""
    assert lane_terms(RICHARD_TOWARD) == []


def test_the_request_reaches_one_slot_instead_of_seven():
    """P5-RETRIEVAL, and it is confinement rather than extension: the material term always DID reach
    the query. Measured, it reached all seven — including "Japanese raw denim belt vegetable tanned
    leather", which is a worse belt query than the one it replaced."""
    got = requested_slots(RICHARD_TOWARD)
    assert got["denim"] == ["Japanese raw denim"]
    assert "Japanese raw denim" not in str(got.get("accessories") or [])


def test_richards_focus_line_names_slots_and_not_a_lane():
    focus, mix = _focus_directive({"mart_signals": {"toward": RICHARD_TOWARD, "away": []}})
    assert "keeps pulling toward" not in focus, "there is no lane here — four garment asks are not a lane"
    assert "denim: Japanese raw denim" in focus
    assert "sneakers: men's running shoes, running shoes" in focus
    assert "inside classic" not in mix and "DEEPEN" not in mix


def test_a_real_lane_still_renders_alongside_a_request():
    """The two channels coexist. `tailored`/`refined` resolve to graph tags and stay a lane; the
    denim ask is a request; the away half is untouched.

    BOARD 73: the lane rendered as "classic, minimalist" until `tailored` became a token of its own.
    It now renders "classic, tailored, minimalist" — the SAME two channels, with the lane naming
    itself more precisely, which is the entire point of the expansion. The generation prompt reads
    this string, so this is a live prompt change for any user whose toward ledger carries one of the
    new terms; it does not wait for the re-tagging pass."""
    focus, mix = _focus_directive(
        {"mart_signals": {"toward": ["tailored", "refined", "Japanese raw denim"], "away": ["rugged workwear"]}}
    )
    assert "keeps pulling toward classic, tailored, minimalist" in focus
    assert "denim: Japanese raw denim" in focus
    assert "KEEP DIALING DOWN" in focus
    assert "inside classic, tailored, minimalist" in mix


def test_the_focus_line_is_never_rendered_with_a_hole_in_it():
    """`lane_terms` returning [] used to interpolate as "he keeps pulling toward ." — the `if toward`
    predicate was written when a non-empty toward list guaranteed a non-empty lane."""
    focus, _ = _focus_directive({"mart_signals": {"toward": RICHARD_TOWARD, "away": []}})
    assert "toward ." not in focus and "INSIDE ." not in focus


def test_an_unrouted_term_does_not_count_toward_narrowing():
    """Pure harm otherwise: it pushes the signal count past `_NARROW_AT`, so the feed narrows on a
    term that supplies no direction to narrow toward."""
    # "elevated basics" was this test's unrouted example until board 73 gave `staples` its aliases —
    # it ROUTES now, which is the vocabulary hole that expansion exists to close. The claim here is
    # about the MECHANISM, not about that phrase, so the example is re-pointed and the claim stands.
    got = classify_directions({"toward": ["cottagecore", "Danner"]})
    assert [v["counted"] for v in got.values()] == [False, False]
    focus, mix = _focus_directive({"mart_signals": {"toward": ["cottagecore", "Danner"], "away": []}})
    assert focus == ""
    assert "MUST include a MIX" in mix


def test_a_routed_term_does_count():
    got = classify_directions({"toward": RICHARD_TOWARD})
    assert all(v["counted"] for v in got.values())
    assert got["scarves"]["route"] == ROUTE_SLOT


def test_the_category_map_is_derived_so_the_accessories_split_cannot_break_it(monkeypatch):
    """Step 23 splits the umbrella `accessories` into belts/scarves/hats. A hardcoded map would keep
    routing "scarves" at a category that no longer exists; a derived one self-heals, which is what
    removes the ordering dependency between the two steps entirely."""
    import services.mart.harness.need_generator as ng

    # Exactly what step 23 does: the noun moves OUT of the umbrella and into its own category.
    monkeypatch.setitem(ng._CATEGORY_TERMS, "scarves", ("scarf",))
    monkeypatch.setitem(ng._CATEGORY_TERMS, "accessories", ("belt", "bag", "hat", "cap"))
    ng._category_index.cache_clear()
    try:
        assert route_toward_term("scarves")["categories"] == ["scarves"]
    finally:
        ng._category_index.cache_clear()


# ---------------------------------------------------------------------------------------------
# 22b — the user-facing half. The engine-facing routing and the reply are one fix, not two.
# ---------------------------------------------------------------------------------------------

from services.mart.harness.mart import RES_NONE, RES_PROMPT, _feedback_reply  # noqa: E402


def test_a_term_that_routes_nowhere_is_named_rather_than_bare_acknowledged():
    """Bucket four is the honest MISS. `RES_NONE`'s only rendering was "Got it, noted." — copy
    authored for a message carrying no terms at all — and §22b moves a real population into it. A
    bare acknowledgment for a term the user actually named reads as confirmation, which is ruling
    A1's over-claim arriving from the other direction."""
    got = _feedback_reply(["elevated basics"], [], {"elevated basics": RES_NONE})
    assert "elevated basics" in got
    # R5 Pass F, board id 32 ruling 1: the verb was "steer", which is pipeline vocabulary and is
    # banned by `eura_persona._PHRASE_SUPPRESSION_TAIL`. The PROPERTY is unchanged — the sentence
    # names the term and makes a claim about it — so only the wording moved.
    assert "act on" in got
    assert got != "I can't handle a request like that just yet."


def test_the_miss_sentence_does_not_reveal_what_kind_of_thing_the_term_was():
    """Same invariant as the RES_PROMPT hedge: an off-graph brand and an unresolved style phrase are
    indistinguishable here, so one sentence has to be true of both — including its casing."""
    brandish = _feedback_reply(["Danner"], [], {"Danner": RES_NONE})
    phrase = _feedback_reply(["elevated basics"], [], {"elevated basics": RES_NONE})
    assert brandish.replace("Danner", "X") == phrase.replace("elevated basics", "X")


def test_a_routed_term_keeps_its_carried_sentence():
    """`scarves` routes, so it is genuinely carried and must not be told it did nothing."""
    got = _feedback_reply(["scarves"], [], {"scarves": RES_PROMPT})
    # Wording moved at board id 32 ruling 1; the carried-not-denied property is unchanged.
    assert "keep an eye out for scarves" in got


def test_a_message_with_no_terms_at_all_is_unchanged():
    assert _feedback_reply([], []) == "I can't handle a request like that just yet."


# ---------------------------------------------------------------------------------------------
# 22c — hold the SIZE of the shape, not its membership
#
# R4 Pass B's Issue 2 pinned the drop's categories so a nudge re-plans queries, not the spread. The
# unmeasured consequence: a slot the SEED drop did not choose can never exist. Richard's seed chose
# denim/shirts/knitwear/accessories/outerwear/sneakers/tees and all six drops carry the same seven,
# so his declared suede chelseas were unreachable — while "running shoes" (sneakers slot) and
# "scarves" (accessories slot) both worked. Same mechanism, different luck.
# ---------------------------------------------------------------------------------------------

RICHARD_SHAPE = ["denim", "shirts", "knitwear", "accessories", "outerwear", "sneakers", "tees"]


def _mart_with_shape(shape, toward, *, scores=None, cat_scores=None):
    from services.mart.harness.mart import Mart

    m = Mart({"gender": "men", "taste_identity": "minimalist", "preferences": [], "rejections": [], "owns": []})
    m.feed = {
        "standalone_diag": {
            "per_need": [{"category": c, "overall": (scores or {}).get(c, 0.8)} for c in shape],
        }
    }
    for t in toward:
        m.toward[t] = 1
    for c, v in (cat_scores or {}).items():
        m.cat_scores[c] = {"score": v, "ts": None}
    return m


def test_a_named_request_creates_the_slot_by_displacing_the_weakest():
    m = _mart_with_shape(RICHARD_SHAPE, ["chelsea boots"], scores={"tees": 0.41})
    trace: dict = {}
    held = m._held_categories(trace=trace)
    assert "boots" in held
    assert "tees" not in held
    assert len(held) == len(RICHARD_SHAPE), "the SIZE holds — one slot moved, six did not"
    assert trace["slot_substitution"]["added"] == "boots"
    assert trace["slot_substitution"]["displaced"] == "tees"


def test_a_slot_he_has_reacted_well_in_is_never_the_one_displaced():
    """Taste Ledger integrity, not ranking. A grader score is a machine's opinion about one pick; a
    live positive `cat` score is written by his own gestures and decayed at read time."""
    m = _mart_with_shape(RICHARD_SHAPE, ["chelsea boots"], scores={"tees": 0.41}, cat_scores={"tees": 1.0})
    trace: dict = {}
    held = m._held_categories(trace=trace)
    assert "tees" in held, "he keeps saving from this slot — a low grade must not evict it"
    assert trace["slot_substitution"]["displaced"] != "tees"
    assert "tees" in trace["slot_substitution"]["protected"]


def test_a_material_term_shades_slots_and_never_creates_one():
    """ "more linen" is not a request for a knitwear slot. Letting a MODIFIER substitute would
    rebuild 22b's smear out of a different part."""
    m = _mart_with_shape(RICHARD_SHAPE, ["linen"])
    assert m._held_categories() == tuple(RICHARD_SHAPE)


def test_a_request_already_in_the_shape_changes_nothing():
    """`running shoes` routes to `sneakers`, which Richard already has — this is the case that
    always worked, and it must keep working by re-planning the query rather than moving a slot."""
    m = _mart_with_shape(RICHARD_SHAPE, ["running shoes"])
    assert m._held_categories() == tuple(RICHARD_SHAPE)


def test_only_one_slot_moves_even_when_two_are_asked_for():
    m = _mart_with_shape(RICHARD_SHAPE, ["chelsea boots", "sweatpants"], scores={"tees": 0.41})
    held = m._held_categories()
    assert len(held) == len(RICHARD_SHAPE)
    assert ("boots" in held) and ("sweatpants" not in held)


def test_no_prior_scores_appends_rather_than_refusing_the_request():
    """A restored or post-reset state has no `per_need` to score. Refusing a named request because
    the diagnostics are missing would be the worst of both."""
    from services.mart.harness.mart import Mart

    m = Mart({"gender": "men", "taste_identity": "minimalist", "preferences": [], "rejections": [], "owns": []})
    m.feed = {"standalone_diag": {"per_need": [{"category": c} for c in RICHARD_SHAPE]}}
    m.toward["chelsea boots"] = 1
    trace: dict = {}
    held = m._held_categories(trace=trace)
    assert held == (*RICHARD_SHAPE, "boots")
    assert trace["slot_substitution"]["displaced"] is None


def test_no_prior_shape_is_left_alone():
    """The first build has nothing to hold, and `hold_shape` is False there anyway."""
    m = _mart_with_shape([], ["chelsea boots"])
    m.feed = {}
    assert m._held_categories() == ()


# ---------------------------------------------------------------------------------------------
# 22d — the caps can see what the look already placed
#
# `in_looks` crossed the boundary carrying IDENTITY only. `per_brand` / `per_garment` / `per_cat`
# were seeded empty, so a garment the look had already used was invisible to the cap. Measured on
# four separate arcs, including three consecutive drops serving ALD/New Balance inside the look AND
# as a standalone.
# ---------------------------------------------------------------------------------------------

from services.mart.harness.feed_blend import ITEM_ENTRY, LOOK_ENTRY, assemble_blend  # noqa: E402


def _look(*items):
    return {
        "type": LOOK_ENTRY,
        "look_id": "lk1",
        "name": "Look",
        "items": [{"title": t, "brand": b, "category": c, "url": f"u/{t}"} for t, b, c in items],
        "set_coherence": 0.9,
    }


def _item(title, brand, category, garment):
    return {
        "type": ITEM_ENTRY,
        "title": title,
        "brand": brand,
        "category": category,
        "garment": garment,
        "url": f"u/{title}",
        "score": 0.9,
        "need": f"n_{title}",
    }


def test_a_belt_in_the_look_no_longer_blocks_a_belt_in_the_standalone_mix():
    """AMENDED — this asserted the opposite, and the opposite is what starved the grid.

    §22d seeded the garment cap with the look's pieces so a Filson belt in the look barred a belt
    in the grid. Measured on the prod config that cost four of seven grid slots for one look card,
    with nothing able to refill them. The halves are now independent on FAMILY: both belts ship."""
    out = assemble_blend(
        [_look(("Filson Leather Belt", "Filson", "accessories"))],
        [
            _item("Braided Leather Belt", "Anderson's", "accessories", "belt"),
            _item("Merino Crew", "Sunspel", "knitwear", "sweater"),
        ],
        looks_count=1,
        standalone_count=2,
        max_per_garment=1,
    )
    titles = [e["title"] for e in out["feed"] if e["type"] == ITEM_ENTRY]
    assert titles == ["Braided Leather Belt", "Merino Crew"], "the grid fills; the look costs it nothing"
    assert not out["short_reasons"], "no slot was lost, so nothing to attribute"
    assert "look_seeded" not in out, "the telemetry goes with the mechanism it measured"


def test_the_garment_cap_still_binds_within_the_standalone_mix():
    """The cap is decoupled from the LOOK, not switched off. Two belts in the grid is still one
    belt too many — that half of §22d's intent is the half worth keeping."""
    out = assemble_blend(
        [],
        [
            _item("Braided Leather Belt", "Anderson's", "accessories", "belt"),
            _item("Woven Leather Belt", "Filson", "accessories", "belt"),
        ],
        looks_count=0,
        standalone_count=2,
        max_per_garment=1,
    )
    titles = [e["title"] for e in out["feed"] if e["type"] == ITEM_ENTRY]
    assert titles == ["Braided Leather Belt"]
    assert out["short_reasons"].get("garment_cap") == 1


def test_the_brand_cap_no_longer_sees_the_look():
    """AMENDED, same reversal as the garment cap above. The look's five pieces used to consume
    five brand slots; the grid is now capped only against itself."""
    out = assemble_blend(
        [_look(("ALD / New Balance 650R", "Aimé Leon Dore", "sneakers"))],
        [
            _item("ALD / New Balance RC56", "Aimé Leon Dore", "sneakers", "cat:sneakers"),
            _item("Oxford Shirt", "Sunspel", "shirts", "shirt"),
        ],
        looks_count=1,
        standalone_count=2,
        max_per_brand=1,
    )
    brands = [e["brand"] for e in out["feed"] if e["type"] == ITEM_ENTRY]
    assert brands == ["Aimé Leon Dore", "Sunspel"]
    assert not out["short_reasons"]


def test_the_backfill_agrees_with_the_main_pass_about_the_look():
    """The backfill rebuilds `per_cat`/`per_garment` from `chosen`. It used to be handed the look
    seed explicitly so the two halves of one cap agreed; with neither half seeded, an empty start
    is what keeps them agreeing. The reserve is admitted because the LOOK does not block it — the
    brand cap is what decides, exactly as it does in the main pass."""
    out = assemble_blend(
        [_look(("Filson Leather Belt", "Filson", "accessories"))],
        [_item("Sunspel Belt A", "Sunspel", "accessories", "belt")],
        looks_count=1,
        standalone_count=2,
        max_per_garment=1,
        max_per_brand=1,
        backfill=True,
        reserves=[_item("Anderson Belt B", "Anderson's", "accessories", "belt")],
    )
    titles = [e["title"] for e in out["feed"] if e["type"] == ITEM_ENTRY]
    assert "Sunspel Belt A" in titles, "the look's belt no longer bars the grid's belt"
    # ...and the grid's OWN garment cap still refuses the second belt from the reserve pool.
    assert "Anderson Belt B" not in titles


def test_a_feed_with_no_looks_is_byte_identical():
    """Every non-look caller — and every frozen measurement — must be untouched."""
    items = [
        _item("Merino Crew", "Sunspel", "knitwear", "sweater"),
        _item("Oxford Shirt", "Sunspel", "shirts", "shirt"),
    ]
    out = assemble_blend([], items, looks_count=0, standalone_count=2, max_per_garment=1)
    assert [e["title"] for e in out["feed"]] == ["Merino Crew", "Oxford Shirt"]
    assert "look_seeded" not in out


def test_a_different_garment_in_the_look_does_not_block():
    """Held from §22d unchanged. It passed under the seed and passes without it — which is the
    point: nothing the look carries bars a different garment, then or now."""
    out = assemble_blend(
        [_look(("Waxed Field Jacket", "Barbour", "outerwear"))],
        [_item("Braided Leather Belt", "Anderson's", "accessories", "belt")],
        looks_count=1,
        standalone_count=1,
        max_per_garment=1,
    )
    assert "Braided Leather Belt" in [e["title"] for e in out["feed"] if e["type"] == ITEM_ENTRY]


# ---------------------------------------------------------------------------------------------
# Step 23 — the accessories split, and why it is a RETRIEVAL fix rather than taxonomy hygiene
#
# `NEED_TAXONOMY` already carried belts (aa-2-6), scarves (aa-2-26) and hats/caps (aa-2-17) —
# mapped, and never once used, because the generator only ever emitted the umbrella. `accessories`
# is deliberately unmapped, so every accessory need took `tier2_skipped_unmapped` and never reached
# tier 2. Measured on Richard: that counter fired 1-4 times on every one of six drops and was his
# ONLY tier-2 blocker.
# ---------------------------------------------------------------------------------------------

from services.mart.harness.brand_gate import _CATEGORY_NOUN, _CATEGORY_TO_GRAPH, has_price_band  # noqa: E402
from services.mart.harness.need_generator import _BASE_CATEGORIES  # noqa: E402
from services.mart.retrieval.taxonomy import taxonomy_ids_for  # noqa: E402


@pytest.mark.parametrize("category", ["belts", "scarves", "hats"])
def test_the_three_new_categories_reach_every_table_keyed_on_a_category(category):
    """A category that reaches the generator but not these tables is worse than one that never
    reaches it: an unbanded category resolves to ceiling=None, which is NO ceiling rather than a
    default, and the same query then admits a $2,995 coat."""
    assert category in _BASE_CATEGORIES
    assert has_price_band(category)
    assert category in _CATEGORY_TO_GRAPH
    assert category in _CATEGORY_NOUN
    assert taxonomy_ids_for(category), "the whole point — this is what retires tier2_skipped_unmapped"


def test_the_umbrella_leaves_the_pool_but_stays_reachable_as_the_fallback():
    """`_coerce_need` folds every off-pool category into `accessories`, so removing it outright
    would leave an invented category with no band at all."""
    assert "accessories" not in _BASE_CATEGORIES
    assert has_price_band("accessories")
    assert not taxonomy_ids_for("accessories"), "still unmapped on purpose — 3 of 3 measured feed failures"


def test_every_generator_emittable_garment_category_now_maps():
    """Coverage was 11 of 15 and the four misses were accessories, sweatpants, watches, jewelry.
    Three of those four were one category wearing an umbrella."""
    emittable = [*_BASE_CATEGORIES, "watches", "jewelry"]
    unmapped = [c for c in emittable if not taxonomy_ids_for(c)]
    assert unmapped == ["sweatpants", "watches", "jewelry"], (
        "sweatpants is unmeasured and watches/jewelry are documented weakest-precision — all three "
        "were recommended unchanged in the step-20 report"
    )


# ---------------------------------------------------------------------------------------------
# Step 24 — two correctness items that move no measured number
# ---------------------------------------------------------------------------------------------

from services.mart.retrieval.catalog_client import CatalogError  # noqa: E402
from services.mart.retrieval.catalog_retriever import CatalogRetriever  # noqa: E402


class _FailingClient:
    """Tier 1 raises; tier 2 (a different call to a different endpoint) succeeds."""

    def __init__(self):
        self.calls = []

    def search(self, query, shops=None, taxonomy_ids=None, limit=10, gender=None, max_price=None):
        self.calls.append({"shops": shops, "taxonomy_ids": taxonomy_ids})
        if shops:  # the gated tier-1 call
            raise CatalogError("500 from Catalog")
        return [
            {
                "id": "p1",
                "title": "Woven Leather Belt",
                "variants": [
                    {
                        "seller": {"name": "Anderson's", "url": "https://andersons.com"},
                        "url": "https://x/1",
                        "price": {"amount": 12000, "currency": "USD"},
                    }
                ],
            }
        ]


class _GraphWithGid:
    """Minimal graph so the router takes the CATALOG branch and a tier-1 call is actually spent —
    with `graph=None` the router short-circuits to Branch A and this test would pass vacuously."""

    brands = {"andersons": {"shopify_gid": "gid://shopify/Shop/1"}}


def _retriever(client, monkeypatch):
    import utils.config as cfg

    monkeypatch.setattr(cfg, "EURA_CATALOG_TIER2_UNGATED", True, raising=False)
    r = CatalogRetriever(client=client, graph=_GraphWithGid())
    r._serpapi = type("S", (), {"search": staticmethod(lambda *a, **k: [{"title": "serp fallback"}])})()
    return r


def test_a_tier1_transport_failure_now_reaches_tier2_before_the_open_web(monkeypatch):
    """This was the ONE fallback route that skipped `_tier2`. Every other route reaches it, so a
    tier-1 TRANSPORT failure degraded the need by two tiers where every other cause degrades it by
    one — and a tier-1 failure says nothing about whether a different endpoint would have worked."""
    client = _FailingClient()
    r = _retriever(client, monkeypatch)
    out = r.search("woven leather belt", ["andersons"], 10, 0, need_category="belts")
    assert [row["title"] for row in out] == ["Woven Leather Belt"], "tier 2 served it, not SerpAPI"
    assert [c["shops"] for c in client.calls] == [["gid://shopify/Shop/1"], None], (
        "the gated tier-1 call happened and raised, then the ungated tier-2 call served it"
    )
    assert r.stats["tier2_served_after_catalog_error"] == 1
    assert r.stats["catalog_error"] == 1, "the DECISION still happened and is still counted once"
    assert r.stats_summary()["served_by_catalog_tier2"] == 1, "a tier-2 rescue is Catalog-served"


def test_an_unmapped_category_still_falls_through_to_the_open_web(monkeypatch):
    """The safety argument for tier 2 is unchanged: unmapped means no ungated call at all."""
    client = _FailingClient()
    r = _retriever(client, monkeypatch)
    out = r.search("wool gloves", ["andersons"], 10, 0, need_category="accessories")
    assert [row["title"] for row in out] == ["serp fallback"]
    assert r.stats["tier2_skipped_unmapped"] == 1


def test_a_term_enforced_through_the_score_channel_is_not_called_unenforceable():
    """Both channels were right about their own and neither knew the other existed: the rejection
    block printed "Uniqlo ✗ NOT ENFORCEABLE" while the same drop's signals printed
    `brand:uniqlo -10`. A reviewer read the first as a failure on a working system."""
    from mart_mcp.server import _rejection_line, _rejection_panel, _rejection_rollup

    drop = {
        "standalone_diag": {
            "per_need": [
                {
                    "taste_sourcing": {
                        "drop_resolution": {"Uniqlo": {"resolved": False, "matched": 0}},
                        "eliminated_brands": ["uniqlo"],
                        "eliminated_dropped": 2,
                    }
                }
            ]
        }
    }
    terms, _ = _rejection_rollup(drop)
    assert terms["Uniqlo"]["resolved"] is True
    assert terms["Uniqlo"]["enforced_by"] == "score"
    assert "NOT ENFORCEABLE" not in _rejection_line(drop)
    assert "eliminated via score" in _rejection_line(drop)
    assert "score channel" in _rejection_panel(drop)


def test_a_genuinely_unresolved_term_still_reads_as_unenforceable():
    """The C3 worklist depends on this line staying honest — it is how a vocabulary hole is found."""
    from mart_mcp.server import _rejection_line

    drop = {
        "standalone_diag": {
            "per_need": [{"taste_sourcing": {"drop_resolution": {"vintage vibes": {"resolved": False, "matched": 0}}}}]
        }
    }
    assert "vintage vibes ✗ NOT ENFORCEABLE" in _rejection_line(drop)


# ---------------------------------------------------------------------------------------------
# Board id 16, Ruling 1 — the counter that was missing, and the renderer that never existed
#
# The Marcus validation arc carried register_resolution on four of four post-pivot drops and the
# report showed the away term resolving through the OLD rejection path with "no offender". The
# counters were on disk; nothing read them. A passing outcome and a no-op were indistinguishable.
# ---------------------------------------------------------------------------------------------


def test_a_strong_away_records_how_many_candidates_it_demoted(wired):
    """The number that moves on a `strong` away. `dropped` and `pool_wipe` stay silent here — they
    only fire on an eliminate or a whole-pool escalation — so without this the report could say the
    trigger resolved and could not say what it moved."""
    pool = [
        _p("5.11 Tactical Defender-Flex Cargo Pant", "5.11 Tactical"),
        _p("Ariat Rebar Work Pant", "Centre Boot Company"),
        _p("Ami Paris Pleated Wool Trouser", "Ami Paris"),
    ]
    counters: dict = {}
    _apply_taste_sourcing(list(pool), _spec(["rugged workwear"], MARCUS_PIVOT_TAGS), _graph(), counters=counters)
    ts = counters["taste_sourcing"]
    assert ts["register_demoted"] == 2, "the tactical pant and the work pant, not the wool trouser"
    assert ts["register_pool"] == 3
    assert "register_dropped" not in ts and "register_pool_wipe" not in ts


def test_a_clean_pool_records_zero_demoted_rather_than_nothing_at_all(wired):
    """THE CLOSURE ARC'S GAP. The counter was guarded `if demoted:`, so a drop where the axis found
    nothing off-register left to demote wrote no key — and the renderer, whose whole purpose is to
    separate absent from zero, correctly reported "not measured". Observed on weeks 2, 3 and 4 of a
    run that POSTDATES the counter.

    The suppressed value was the GOOD news: zero demoted on a late drop means the pool came back
    with nothing on the rejected register at all, which is the outcome Problem 1 exists to produce.
    `feed.py`'s coverage block already states the rule — a measurement of zero is a result.

    TAKES `wired` LIKE EVERY OTHER TEST THAT TOUCHES THE AXIS. Without it this reads the real
    singleton, which finds `register_lexicon.jsonl` in a local working tree and finds NOTHING on
    CI — the file lives on the data branch by the curated-data guard. It passed locally and failed
    in CI for exactly the reason this pass has been warning about all round: a green run against a
    lexicon that is not on the branch is a false read."""
    counters: dict = {}
    _apply_taste_sourcing(
        [_p("Ami Paris Pleated Wool Trouser", "Ami Paris"), _p("Sunspel Merino Crew", "Sunspel")],
        _spec(["rugged workwear"], MARCUS_PIVOT_TAGS),
        _graph(),
        counters=counters,
    )
    ts = counters["taste_sourcing"]
    assert ts["register_demoted"] == 0
    assert ts["register_pool"] == 2

    from mart_mcp.server import _register_line

    line = _register_line({"standalone_diag": {"per_need": [{"taste_sourcing": ts}]}})
    assert "demoted 0/2" in line
    assert "not measured" not in line


def test_the_counter_reads_zero_when_the_axis_had_no_opinion(wired):
    """Zero is a RESULT here, unlike `dropped` and `pool_wipe` which are genuinely sparse: those
    describe events, this describes a measurement taken over the pool."""
    counters: dict = {}
    _apply_taste_sourcing(
        [_p("Ami Paris Pleated Wool Trouser", "Ami Paris")],
        _spec(["rugged workwear"], MARCUS_PIVOT_TAGS),
        _graph(),
        counters=counters,
    )
    assert counters["taste_sourcing"]["register_demoted"] == 0, "computed as zero, not absent"


def test_the_report_renders_what_the_axis_resolved_and_moved():
    from mart_mcp.server import _register_line

    drop = {
        "standalone_diag": {
            "per_need": [
                {
                    "taste_sourcing": {
                        "register_resolution": {"rugged workwear": ["tactical", "western", "workwear_safety"]},
                        "register_demoted": 2,
                        "register_pool": 7,
                    }
                }
            ]
        }
    }
    line = _register_line(drop)
    assert "rugged workwear → tactical,western,workwear_safety" in line
    assert "demoted 2/7" in line
    assert "dropped" not in line and "wiped" not in line, "sparse — silence is the correct reading"


def test_the_report_renders_the_escalation_and_the_floor_when_they_fire():
    from mart_mcp.server import _register_line

    drop = {
        "standalone_diag": {
            "per_need": [
                {
                    "taste_sourcing": {
                        "register_resolution": {"rugged workwear": ["tactical"]},
                        "register_demoted": 10,
                        "register_pool": 10,
                        "register_dropped": 10,
                        "register_pool_wipe": True,
                        "register_requery": {"fired": True, "fetched": 4, "rescued": 1},
                    }
                }
            ]
        }
    }
    line = _register_line(drop)
    assert "dropped 10" in line and "pool wiped x1" in line
    assert "requery fired, rescued 1 of 4" in line


def test_a_drop_with_no_away_term_renders_nothing():
    """Richard's arc carries no away term; the block must stay silent rather than print a zero."""
    from mart_mcp.server import _register_line

    assert _register_line({"standalone_diag": {"per_need": [{"taste_sourcing": {"dropped": 0}}]}}) == ""


# ---------------------------------------------------------------------------------------------
# Board id 18 ruling — the currency bug. Option (b) EXCLUDE with the (c) STAMP as instrumentation.
#
# `need_generator` stamps constraints={"currency": "USD"} on every feed need and `catalog_mapper`
# carries the seller's real currency onto the row, so the old "an uncomparable currency is not a
# violation" rule skipped the budget check for EVERY non-USD candidate in the system.
# ---------------------------------------------------------------------------------------------

from services.mart.harness.engine import (  # noqa: E402
    _apply_constraint_filter,
    _violates_constraints,
    price_uncomparable,
)
from services.mart.retrieval.catalog_mapper import _price_string  # noqa: E402


def _priced(title, amount, currency):
    p = _p(title, "Italian Shoes Company")
    p.price_amount, p.price_currency = amount, currency
    return p


USD_BUDGET = {"budget_max": 280, "currency": "USD"}


@pytest.mark.parametrize(
    "amount,currency,uncomparable",
    [
        (34976.0, "INR", True),  # Richard wk5, the served card
        (52798.40, "INR", True),  # Marcus wk4, the served card
        (87.0, "GBP", True),  # Cordners — a SENSIBLE price, and it bypassed by the same route
        (155.0, "USD", False),  # the control
        (155.0, None, False),  # SerpAPI rows carry no ISO code; unchanged, still comparable
    ],
)
def test_an_uncomparable_currency_is_now_a_violation(amount, currency, uncomparable):
    p = _priced("Chelsea Boots", amount, currency)
    assert price_uncomparable(p, USD_BUDGET) is uncomparable
    if uncomparable:
        assert _violates_constraints(p, USD_BUDGET) is True


def test_a_missing_price_keeps_its_existing_treatment():
    """Unknown is still not a violation — only the currency rule changed."""
    p = _priced("Chelsea Boots", None, "INR")
    assert price_uncomparable(p, USD_BUDGET) is False
    assert _violates_constraints(p, USD_BUDGET) is False


def test_no_budget_means_nothing_to_compare_against():
    p = _priced("Chelsea Boots", 34976.0, "INR")
    assert price_uncomparable(p, {"currency": "USD"}) is False


def test_the_backfill_cannot_re_admit_an_uncomparable_price():
    """THE HALF A NAIVE FIX WOULD MISS. Marking it a violation alone closes the hole for 34976 INR
    (which fails 2x280) and leaves it open for 87 GBP (which passes). Same bug, one stage later."""
    spec = SimpleNamespace(constraints=dict(USD_BUDGET), query="q", category="boots", user_context={})
    products = [
        _priced("Cordners Chelsea Boot", 87.0, "GBP"),
        _priced("Italian Shoes Chelsea Boot", 34976.0, "INR"),
        _priced("In-Budget Chelsea Boot", 240.0, "USD"),
    ]
    counters: dict = {}
    kept = _apply_constraint_filter(products, spec, min_results=3, counters=counters)
    assert [p.price_currency for p in kept] == ["USD"], "both non-USD rows excluded, backfill included"
    assert counters["price_uncomparable"] == {"excluded": 2, "pool": 3, "currencies": ["GBP", "INR"]}


def test_a_usd_only_pool_is_untouched():
    """Every existing caller and every frozen fixture must be byte-identical."""
    spec = SimpleNamespace(constraints=dict(USD_BUDGET), query="q", category="boots", user_context={})
    products = [_priced("A", 100.0, "USD"), _priced("B", 240.0, "USD"), _priced("C", 260.0, "USD")]
    counters: dict = {}
    assert len(_apply_constraint_filter(products, spec, min_results=3, counters=counters)) == 3
    assert "price_uncomparable" not in counters


@pytest.mark.parametrize(
    "amount,currency,rendered",
    [
        (3497600, "INR", "34976.00 INR"),  # the Richard card
        (5279840, "INR", "52798.40 INR"),  # the Marcus card
        (8700, "GBP", "87.00 GBP"),
        (15500, "USD", "$155.00"),  # USD unchanged — every consumer and fixture depends on it
    ],
)
def test_the_display_half_names_the_currency(amount, currency, rendered):
    """Cosmetic, and named as cosmetic: the budget hole keys on `price_currency`, not on this
    string, and would have stayed open behind a perfectly formatted symbol."""
    assert _price_string({"amount": amount, "currency": currency})[0] == rendered


# ---------------------------------------------------------------------------------------------
# Board id 18, Item 2 — the filler-noun guard
#
# "I've got a wedding in September, show me things for that" put `things` into Cole's toward
# ledger permanently. Not wedding, not September — the filler noun out of "show me things".
# ---------------------------------------------------------------------------------------------

import asyncio  # noqa: E402

from services.mart.harness.mart import _drop_contentless, classify_feedback  # noqa: E402


@pytest.mark.parametrize("term", ["things", "thing", "stuff", "that", "those", "some things", "pieces", "items"])
def test_a_contentless_term_never_reaches_the_ledger(term):
    assert _drop_contentless([term]) == []


@pytest.mark.parametrize(
    "term",
    [
        "chelsea boots",  # routes
        "looser fits",  # unroutable, but a real ask — bucket four's job, not this guard's
        "over $100",  # unroutable, and Pass F's budget gap — still a real term
        "Filson",  # a brand
        "navy",  # a colour
        "elevated basics",  # an unresolved style phrase
    ],
)
def test_every_real_term_survives(term):
    """The line this guard must not cross. An unroutable term is a MISS and earns bucket four; a
    contentless one was never a term. Only one of the two is worth telling the user about."""
    assert _drop_contentless([term]) == [term]


def test_coles_wedding_probe_no_longer_writes_a_filler_noun():
    """The probe verbatim, through the real classifier boundary with the observed parse."""

    async def _fake(_prompt: str) -> str:
        return json.dumps({"toward": [{"term": "things", "strength": "strong"}], "away": [], "target_negative": []})

    fb = asyncio.run(classify_feedback("I've got a wedding in September, show me things for that", completer=_fake))
    assert fb.toward == []
    assert fb.away == [] and fb.target_negative == []


def test_the_guard_applies_to_every_channel():
    """A filler noun is no more meaningful as a rejection than as an affinity."""

    async def _fake(_prompt: str) -> str:
        return json.dumps({"toward": ["denim"], "away": ["stuff"], "target_negative": ["that"]})

    fb = asyncio.run(classify_feedback("less of that stuff", completer=_fake))
    assert fb.toward == ["denim"]
    assert fb.away == [] and fb.target_negative == []


# ---------------------------------------------------------------------------------------------
# Pre-PR review — two defects this branch introduced and then fixed. Both pinned.
# ---------------------------------------------------------------------------------------------

from services.mart.harness.mart import _is_contentless  # noqa: E402


@pytest.mark.parametrize("term", ["loud", "big", "excessive", "too loud", "nothing loud", "overly bold"])
def test_an_intensifier_is_a_real_rejection_and_survives_the_filler_guard(term):
    """THE BUG THE FIRST CUT OF THE GUARD SHIPPED WITH. It tested `_canon(term) == ""`, and
    `_WRAPPER_LEAD` carries intensifiers as well as determiners — so `_canon("loud")` is '' and a
    user rejecting loud clothing was deleted in silence.

    `_canon` normalises for a LOOKUP, where over-stripping costs a miss and the term still enforces
    literally. As an EMPTINESS TEST, over-stripping costs the whole term. Same function, opposite
    blast radius."""
    assert _is_contentless(term) is False
    assert _drop_contentless([term]) == [term]


@pytest.mark.parametrize("term", ["things", "thing", "stuff", "that", "those", "some things", "pieces", "items", ""])
def test_the_guard_still_catches_what_it_was_built_for(term):
    assert _is_contentless(term) is True


def test_both_rejection_rollups_agree_about_a_score_enforced_term():
    """THE OTHER ONE. Step 24 taught the REPORT to read `eliminated_brands`, so a term enforced by
    crossing SCORE_DROP_AT stopped printing "NOT ENFORCEABLE". Teaching only the report left
    `feed.py`'s `rejections_unresolved` warning naming the same term as unresolved on the same
    drop — the two-channels-disagreeing defect step 24 exists to close, one layer up."""
    from mart_mcp.server import _rejection_rollup

    row = {
        "taste_sourcing": {
            "drop_resolution": {"Uniqlo": {"resolved": False, "matched": 0}},
            "eliminated_brands": ["uniqlo"],
        }
    }
    report_terms, _ = _rejection_rollup({"standalone_diag": {"per_need": [row]}})

    # feed.py's rollup, exercised through the same inputs it reads.
    from services.fashion.brand_graph import brand_slug

    resolved_any: dict[str, bool] = {}
    eliminated: set[str] = set()
    for r in [row]:
        ts = r["taste_sourcing"]
        eliminated.update(ts.get("eliminated_brands") or [])
        for term, d in (ts.get("drop_resolution") or {}).items():
            resolved_any[term] = bool(d.get("resolved"))
    for term, ok in list(resolved_any.items()):
        if not ok and brand_slug(term) in eliminated:
            resolved_any[term] = True

    assert report_terms["Uniqlo"]["resolved"] == resolved_any["Uniqlo"] is True


def test_a_term_enforced_nowhere_is_still_unresolved_in_both():
    """The line that keeps the C3 authoring worklist honest."""
    from mart_mcp.server import _rejection_rollup

    row = {"taste_sourcing": {"drop_resolution": {"vintage vibes": {"resolved": False, "matched": 0}}}}
    terms, _ = _rejection_rollup({"standalone_diag": {"per_need": [row]}})
    assert terms["vintage vibes"]["resolved"] is False


# ---------------------------------------------------------------------------------------------
# Validation pass — three branches the unit tests reach around rather than through.
# ---------------------------------------------------------------------------------------------

from services.mart.retrieval.router import route  # noqa: E402


class _GraphGid:
    brands = {"andersons": {"shopify_gid": "gid://shopify/Shop/1"}}


@pytest.mark.parametrize(
    "category,engine",
    [
        ("belts", "catalog"),
        ("scarves", "catalog"),
        ("hats", "catalog"),
        # The umbrella keeps its own measured rule — 3 of 3 feed failures — and must NOT follow the
        # three out of the precall.
        ("accessories", "serpapi_precall"),
    ],
)
def test_the_accessories_split_actually_changes_where_the_need_is_ROUTED(category, engine):
    """STEP 23's ENTIRE MECHANISM, and nothing else pinned it.

    The split is only worth anything because `router.route` short-circuits `accessories` to SerpAPI
    before a Catalog call is spent, so an accessory need never reached tier 2 — measured on Richard
    as `tier2_skipped_unmapped` 1-4 times on every one of six drops, his only tier-2 blocker. If a
    later tidy-up folded belts/scarves/hats back into that precall rule, every existing test would
    still pass and step 23 would be a silent no-op."""
    assert route(["andersons"], category, graph=_GraphGid()).engine == engine


def test_a_register_wipe_on_the_voice_path_ships_short_without_a_second_call(wired):
    """`recommend.py` passes allow_requery=False to stay inside its latency budget. The floor must
    respect that: record the wipe, spend no second call, and let the caller handle zero
    conversationally — which is the shop path's documented contract."""
    calls: list = []

    def search_fn(query, brands, max_results, start, max_price=None):
        calls.append(query)
        return [_raw("5.11 Tactical Defender-Flex Cargo Pant", "5.11 Tactical")]

    counters: dict = {}
    out = run_spec_through_engine(
        _wipe_spec(), "brand_gate_filtered_sourced", search_fn, counters=counters, allow_requery=False
    )
    assert out == []
    assert len(calls) == 1, "no requery on the voice path"
    assert counters["taste_sourcing"]["register_pool_wipe"] is True
    assert "register_requery" not in counters["taste_sourcing"]


def test_the_waterfall_fix_rolls_back_cleanly_when_tier2_is_flagged_off(monkeypatch):
    """`EURA_CATALOG_TIER2_UNGATED` is the rollback switch for the whole tier-2 change. With it off,
    a tier-1 CatalogError must fall to SerpAPI exactly as it did before step 24 — the new branch
    adds a tier, it does not replace the one underneath it."""
    import utils.config as cfg

    monkeypatch.setattr(cfg, "EURA_CATALOG_TIER2_UNGATED", False, raising=False)
    client = _FailingClient()
    r = CatalogRetriever(client=client, graph=_GraphWithGid())
    r._serpapi = type("S", (), {"search": staticmethod(lambda *a, **k: [{"title": "serp fallback"}])})()
    out = r.search("woven leather belt", ["andersons"], 10, 0, need_category="belts")
    assert [row["title"] for row in out] == ["serp fallback"]
    assert r.stats["tier2_served_after_catalog_error"] == 0
