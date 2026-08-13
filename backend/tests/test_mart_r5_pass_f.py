"""R5 Pass F — the routing indicator (F0), and brand adjacency heard as brand affinity (F1).

F0 — A ROUTED TERM AND A MISSED TERM STOP RENDERING IDENTICALLY.

THE DEFECT. `classify_directions` has written `route` and `route_categories` on every toward term
since Pass C §22b. `_record_taste_resolution` copied five keys out of that dict and dropped both, so
the report could not say where a term went. OBSERVED in Pass C: the resolution line rendered
`scarves` as ✗ UNRESOLVED (in lane) across three consecutive drops that each served a scarf. The
term had routed to the scarves slot and the instrument said it had resolved to nothing.

Three outcomes were printed as one string:
    routed to a SLOT          "scarves"   -> the scarves slot
    routed as a MODIFIER      "linen"     -> shirts, trousers, knitwear
    routed NOWHERE            "cottagecore" -> nothing   (was "elevated basics"; board 73)

A SECOND COLLAPSE, found while enumerating the first and not in CD's framing. `in_lane` is
`counted AND t in toward[:_LANE_MAX_TERMS]` (cap 4), so `(not in lane)` covered BOTH "routed
nowhere" and "routed, counted, and truncated out of the lane string by the cap". A routed fifth
term printed exactly what an unroutable term printed, which would have silently corrupted any Pass
F probe running five or more toward terms.

WHAT IS NOT HERE. The reply half — splitting `RES_PROMPT` so a routed term stops being told "that's
not a lane I can pin down yet" — is F0b, because its clause is founder-authored and id 27 sequences
Pass E's step 34 behind F0. F0a is code-only so the seam is never blocked on a sentence.

Fully offline + deterministic. No LLM, no SerpAPI, no DB.
Run:  cd backend && pytest tests/test_mart_r5_pass_f.py -q
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from mart_mcp.server import _toward_resolution_line, _unresolved_how
from services.mart.harness.need_generator import _LANE_MAX_TERMS, _record_taste_resolution

# ---------------------------------------------------------------------------------------------
# fixtures — one term per outcome, each asserted to BE that outcome below rather than assumed
# ---------------------------------------------------------------------------------------------

_SLOT = "scarves"  # the Pass C defect term, verbatim
_MODIFIER = "linen"  # reaches the 3-category cap, the widest modifier fan-out in the vocabulary
# Board 73: was "elevated basics" until the vocabulary expansion gave `staples` its aliases, at
# which point it resolved to a TAG and this file's own guard below caught it — which is exactly what
# that guard was written for. Re-pointed, not deleted.
_UNROUTED = "cottagecore"  # resolves to nothing and names nothing


def _line(toward: list[str]) -> str:
    """The rendered resolution line for a toward list, through the real trace writer."""
    trace: dict = {}
    _record_taste_resolution({"mart_signals": {"toward": toward, "away": []}}, trace)
    return _toward_resolution_line({"taste_resolution": trace["taste_resolution"]})


def _terms(toward: list[str]) -> dict:
    trace: dict = {}
    _record_taste_resolution({"mart_signals": {"toward": toward, "away": []}}, trace)
    return trace["taste_resolution"]["terms"]


# ---------------------------------------------------------------------------------------------
# the three outcomes UNRESOLVED used to cover
# ---------------------------------------------------------------------------------------------


def test_a_slot_routed_term_names_its_slot():
    """The Pass C defect, closed. `scarves` served a scarf on three drops while the line called it
    unresolved."""
    assert f"{_SLOT} → slot scarves (in lane)" in _line([_SLOT])
    assert "UNRESOLVED" not in _line([_SLOT])


def test_a_modifier_routed_term_names_its_bounded_category_set():
    """OUTCOME 5, which had no named test term until CD asked for one — and it is the outcome F1's
    adjacency and budget probes are most likely to hit, because a material word is the commonest
    thing a user says that resolves to no tag. `linen` is the widest case in the vocabulary: three
    categories, the measured cap over all 31 `_MATERIAL_ROUTES` entries."""
    line = _line([_MODIFIER])
    assert f"{_MODIFIER} → modifier on shirts,trousers,knitwear (in lane)" in line
    assert "UNRESOLVED" not in line


def test_a_term_that_routes_nowhere_still_renders_unresolved():
    """The tell is KEPT, and now it means what it says. It also drops the lane suffix: an unrouted
    term cannot be counted (§22b), so `(not in lane)` could only ever restate the ✗ beside it."""
    line = _line([_UNROUTED])
    assert f"{_UNROUTED} ✗ UNRESOLVED" in line
    assert "in lane" not in line
    assert "0 counted" in line


def test_the_three_outcomes_are_mutually_distinguishable_on_one_line():
    """The acceptance criterion in one assertion: a reviewer reading the line can tell which of the
    three happened to each term, without opening the ledger."""
    line = _line([_SLOT, _MODIFIER, _UNROUTED])
    assert "scarves → slot scarves" in line
    assert "linen → modifier on shirts,trousers,knitwear" in line
    assert f"{_UNROUTED} ✗ UNRESOLVED" in line


# ---------------------------------------------------------------------------------------------
# the second collapse — the 4-term lane cap
# ---------------------------------------------------------------------------------------------


def test_a_routed_term_truncated_out_of_the_lane_is_not_an_unroutable_one():
    """THE COLLAPSE THAT WAS NOT IN THE FRAMING. Five routed terms; the fifth is counted and routed
    but truncated out of the lane string by `_LANE_MAX_TERMS`. Before F0a it rendered
    `✗ UNRESOLVED (not in lane)` — byte-identical to a term that reached nothing. It must now name
    its route and carry the suffix as a LANE statement rather than a routing one."""
    five = ["scarves", "chelsea boots", "running shoes", "linen", "selvedge"]
    assert len(five) > _LANE_MAX_TERMS
    terms = _terms(five)
    assert terms["selvedge"]["route"] == "modifier" and terms["selvedge"]["in_lane"] is False

    line = _line(five)
    assert "selvedge → modifier on denim (not in lane)" in line
    # ...and the truncated term is still visibly different from one that routed nowhere.
    assert "UNRESOLVED" not in line
    assert "5 counted, narrowed tightly" in line


# ---------------------------------------------------------------------------------------------
# present-only — an archived report must not acquire a claim it never rendered
# ---------------------------------------------------------------------------------------------


def test_a_pre_f0_trace_renders_byte_identically_to_what_it_rendered_before():
    """LOAD-BEARING, not defensive. Every report on disk predates F0a and carries no `route` key.
    Rendering one as a routing outcome would make an archived report state a measurement that never
    ran — the same PRESENT vs ZERO rule `_register_resolution_line` states for `register_demoted`,
    and it matters here specifically because the id 28 call-site audit reads reports."""
    assert _unresolved_how({"in_lane": True}) == "✗ UNRESOLVED (in lane)"
    assert _unresolved_how({"in_lane": False}) == "✗ UNRESOLVED (not in lane)"


def test_an_unrecognised_route_value_never_renders_as_unresolved():
    """A newer harness against an older renderer. Saying "routed somewhere, name unknown" is wrong
    in a way a reviewer can see; printing UNRESOLVED over a routed term is wrong in exactly the way
    F0 exists to stop."""
    how = _unresolved_how({"route": "future_kind", "route_categories": ["denim"], "in_lane": True})
    assert "UNRESOLVED" not in how
    assert "future_kind" in how and "(in lane)" in how


# ---------------------------------------------------------------------------------------------
# the mirrored constants
# ---------------------------------------------------------------------------------------------


def test_the_report_route_constants_mirror_the_harness():
    """`server` mirrors `need_generator.ROUTE_*` rather than importing them, so the renderer keeps
    its small import graph — the same treatment and the same reason as `_NARROW_AT_FOR_REPORT`.
    That convention is only safe if a pin holds the two ends together."""
    from mart_mcp.server import (
        _ROUTE_MODIFIER_FOR_REPORT,
        _ROUTE_NONE_FOR_REPORT,
        _ROUTE_SLOT_FOR_REPORT,
    )
    from services.mart.harness.need_generator import ROUTE_MODIFIER, ROUTE_NONE, ROUTE_SLOT

    assert _ROUTE_SLOT_FOR_REPORT == ROUTE_SLOT
    assert _ROUTE_MODIFIER_FOR_REPORT == ROUTE_MODIFIER
    assert _ROUTE_NONE_FOR_REPORT == ROUTE_NONE


# ---------------------------------------------------------------------------------------------
# F0b — the reply half
# ---------------------------------------------------------------------------------------------


def test_a_tag_term_can_never_reach_the_routing_branch():
    """SETTLES THE HYPOTHESIS F0's plan flagged as unmeasured, and it is load-bearing for the split
    rather than adjacent to it: if a `class=tag` term could reach `RES_PROMPT`, then after F0b it
    would sit in the bucket carrying the under-claiming hedge while having fully resolved — the
    under-claim arriving on the one outcome that already worked.

    It cannot. `_score_targets` resolves tags through the same `brand_gate._parse_taste` that
    `classify_directions` uses, so a tag term always returns non-empty targets and `_resolution`
    returns RES_SCORE at its first branch, never reaching `classify_directions` at all. Pinned
    because the two functions are separate and could drift apart silently."""
    from services.mart.harness.mart import _score_targets
    from services.mart.harness.need_generator import classify_directions

    for term in ("tailored", "refined", "old-money"):
        assert classify_directions({"toward": [term]})[term]["class"] == "tag", term
        assert _score_targets(term), f"{term} classifies as a tag but reaches no score target"


def test_a_routed_term_is_no_longer_told_its_lane_cannot_be_pinned_down():
    """THE UNDER-CLAIM, closed. `scarves` routed to the scarves slot and the reply said the lane
    could not be pinned down while a scarf was being served."""
    from services.mart.harness.mart import RES_ROUTED, _feedback_reply

    reply = _feedback_reply([_SLOT], [], {_SLOT: RES_ROUTED})
    assert "scarves" in reply
    assert "pin down" not in reply
    assert "not a lane" not in reply


def test_the_routed_bucket_still_claims_a_steer():
    """THE PASS B CRITERION THIS SPLIT COULD REOPEN FROM THE OTHER SIDE. Bucket three's sentence is
    load-bearing for "no reply denies a steer for a term that is carried". A routed term moving to
    a new clause must keep claiming one, or F0b trades an under-claim for a silence."""
    from services.mart.harness.mart import RES_ROUTED, _feedback_reply
    from services.mart.harness.need_generator import classify_directions

    reply = _feedback_reply([_SLOT], [], {_SLOT: RES_ROUTED}, routes=classify_directions({"toward": [_SLOT]}))
    assert reply != "I can't handle a request like that just yet."
    assert "I'll find some scarves" in reply


def test_an_unrouted_term_keeps_its_honest_miss_and_a_carried_one_keeps_its_hedge():
    """The split must not drain the buckets either side of it. Bucket four (the honest miss) and
    bucket three (the carried hedge) are unchanged for the populations that still belong there."""
    from services.mart.harness.mart import RES_NONE, RES_PROMPT, _feedback_reply

    missed = _feedback_reply([_UNROUTED], [], {_UNROUTED: RES_NONE})
    assert "isn't something I can act on yet" in missed

    carried = _feedback_reply([], ["fast fashion"], {"fast fashion": RES_PROMPT})
    assert "ease off fast fashion" in carried and "pin to a category" in carried


def test_a_routed_and_a_missed_term_in_one_message_read_differently():
    """The two outcomes a single message can carry at once. Before F0b both rendered as the same
    hedge or the same bare acknowledgment depending on the term, which is what made a probe reply
    unreadable."""
    from services.mart.harness.mart import RES_NONE, RES_ROUTED, _feedback_reply

    reply = _feedback_reply([_SLOT, _UNROUTED], [], {_SLOT: RES_ROUTED, _UNROUTED: RES_NONE})
    assert "I'll find some scarves" in reply
    assert _UNROUTED in reply and "isn't something I can act on yet" in reply


def test_the_resolution_read_routes_the_three_toward_outcomes_to_three_buckets():
    """`_resolution` is the read behind the reply, and it is PURE — this asserts the mapping without
    touching the ledger. The routed / carried / missed split comes off `classify_directions`, which
    this function has always called and only ever read `counted` from."""
    from services.mart.harness.mart import RES_NONE, RES_ROUTED, Mart

    m = Mart.__new__(Mart)
    assert m._resolution(_SLOT, [], toward=True) == RES_ROUTED
    assert m._resolution(_MODIFIER, [], toward=True) == RES_ROUTED
    assert m._resolution(_UNROUTED, [], toward=True) == RES_NONE


def test_the_fixture_terms_really_are_the_outcomes_they_are_named_for():
    """The guard on the fixture comments above. It DID fire: board 73's vocabulary expansion
    resolved the old `elevated basics` fixture to a tag, and this caught it. If a later pass resolves
    the current one to a tag,
    or moves `linen` into a category tuple, this fails loudly here rather than silently converting
    three outcome tests into tests of one outcome."""
    terms = _terms([_SLOT, _MODIFIER, _UNROUTED])
    assert terms[_SLOT]["route"] == "slot" and terms[_SLOT]["route_categories"] == ["scarves"]
    assert terms[_MODIFIER]["route"] == "modifier"
    assert terms[_MODIFIER]["route_categories"] == ["shirts", "trousers", "knitwear"]
    assert terms[_UNROUTED]["route"] == "none" and terms[_UNROUTED]["route_categories"] == []
    assert all(t["class"] == "unresolved" for t in terms.values())


# ---------------------------------------------------------------------------------------------
# F1 — Problem 23, brand adjacency heard as brand affinity
#
# OBSERVED, Pass C probe on Cole: "who else makes stuff like Filson" -> toward Filson 1, the reply
# confirmed leaning into Filson with no hedge, and the next drop served a Filson Bear Trucker Cap.
# The user asked who ELSE makes this and got more of the same brand. Both steps were correct for the
# term as classified; the defect was upstream, where no intent class distinguished an adjacency
# QUESTION from an affinity STATEMENT. 861 authored edges were unreachable from typed feedback.
# ---------------------------------------------------------------------------------------------

_FILSON_LATERAL = ["Patagonia", "Taylor Stitch", "Red Wing", "Timberland"]


def _classify(payload: str):
    """`classify_feedback` with the model replaced by a fixed payload — the classifier's PARSE is
    what F1 changed, so the tests drive the parse rather than the model."""
    import asyncio
    import json as _json

    from services.mart.harness.mart import classify_feedback

    async def _c(_prompt: str) -> str:
        return payload if isinstance(payload, str) else _json.dumps(payload)

    return asyncio.run(classify_feedback("m", completer=_c))


def test_the_graph_exposes_all_three_edge_types_and_defaults_to_lateral():
    """F1 item 2. `get_adjacencies` walked `adjacencies` only; the budget and aspiration sets were
    authored and unreachable. The default is unchanged, so every pre-F1 caller is byte-identical."""
    from services.fashion.brand_graph import get_brand_graph

    g = get_brand_graph()
    lateral = [b["brand"] for b in g.get_adjacencies("filson", edge="lateral")]
    assert lateral == [b["brand"] for b in g.get_adjacencies("filson")]
    assert [b["brand"] for b in g.get_adjacencies("filson", edge="budget")] != lateral
    assert [b["brand"] for b in g.get_adjacencies("filson", edge="aspiration")] != lateral
    # An unknown edge returns nothing rather than silently answering a different question.
    assert g.get_adjacencies("filson", edge="nonsense") == []


def test_an_adjacency_ask_does_not_write_the_brand_to_toward():
    """ACCEPTANCE 1, and the guard is DETERMINISTIC rather than a prompt rule. The prompt is told
    the brand goes in `adjacent_to` and nowhere else; a model that emits it in both lists would
    write a standing Filson preference off a question about Filson, which is the defect itself."""
    fb = _classify(
        {"toward": [{"term": "Filson", "strength": "strong"}], "adjacent_to": [{"brand": "Filson", "edge": "lateral"}]}
    )
    assert fb.toward == []
    assert fb.adjacent == [{"brand": "Filson", "edge": "lateral"}]


def test_a_plain_brand_positive_still_routes_to_toward():
    """ACCEPTANCE 4 — the unregression. "more Filson" is a preference and must be untouched by the
    new slot, or F1 trades one misread for another."""
    fb = _classify({"toward": [{"term": "Filson", "strength": "strong"}]})
    assert fb.toward == ["Filson"]
    assert fb.adjacent == []


def test_the_seed_guard_matches_on_the_slug_not_the_string():
    """ "filson" in one list and "Filson" in the other are the same brand, and a casing difference
    must not smuggle the seed back into toward."""
    fb = _classify(
        {"toward": [{"term": "filson", "strength": "soft"}], "adjacent_to": [{"brand": "Filson", "edge": "lateral"}]}
    )
    assert fb.toward == []


def test_the_guard_drops_only_the_seed_and_leaves_real_preferences_alone():
    """The blast radius. A message can carry both an adjacency ask and a genuine preference."""
    fb = _classify(
        {
            "toward": [{"term": "Filson", "strength": "strong"}, {"term": "tailored", "strength": "strong"}],
            "adjacent_to": [{"brand": "Filson", "edge": "lateral"}],
        }
    )
    assert fb.toward == ["tailored"]


def test_an_unknown_or_missing_edge_falls_back_to_lateral():
    """LATERAL IS THE FALLBACK because it is the least-committal answer to a mis-labelled ask.
    Showing a same-level neighbour when the user wanted a cheaper one is a weak answer; showing a
    luxury house to someone who asked for a budget option is a wrong one."""
    assert _classify({"adjacent_to": [{"brand": "Filson"}]}).adjacent[0]["edge"] == "lateral"
    assert _classify({"adjacent_to": [{"brand": "Filson", "edge": "sideways"}]}).adjacent[0]["edge"] == "lateral"
    # ...and a bare string still yields a usable ask rather than nothing.
    assert _classify({"adjacent_to": ["Filson"]}).adjacent == [{"brand": "Filson", "edge": "lateral"}]


def test_resolve_adjacency_returns_display_names_not_slugs():
    """The only consumer is a brand allowlist interpolated into the generation prompt, and a slug
    reaches it as "taylor_stitch" — a string no merchant uses and no search matches."""
    from services.mart.harness.mart import resolve_adjacency

    assert resolve_adjacency("Filson", "lateral") == _FILSON_LATERAL
    assert "Carhartt WIP" in resolve_adjacency("Filson", "budget")
    assert resolve_adjacency("Some Indie Co", "lateral") == []
    assert resolve_adjacency("Filson", "nonsense") == []


def test_the_reply_names_the_adjacency_and_claims_no_preference():
    """ACCEPTANCE 3. The Pass C reply said "leaning into Filson", unhedged, over a question."""
    from services.mart.harness.mart import _feedback_reply, resolve_adjacency

    ask = {"brand": "Filson", "edge": "lateral", "neighbours": resolve_adjacency("Filson", "lateral")}
    reply = _feedback_reply([], [], {}, adjacency=[ask])
    assert "Filson" in reply
    assert "leaning more into" not in reply
    assert reply != "I can't handle a request like that just yet."


def test_each_edge_type_earns_a_different_sentence():
    """A budget ask and an aspiration ask are different questions and must not read identically."""
    from services.mart.harness.mart import _feedback_reply, resolve_adjacency

    def _r(edge):
        ask = {"brand": "Filson", "edge": edge, "neighbours": resolve_adjacency("Filson", edge)}
        return _feedback_reply([], [], {}, adjacency=[ask])

    assert len({_r("lateral"), _r("budget"), _r("aspiration")}) == 3


def test_an_off_graph_seed_says_so_rather_than_acknowledging():
    """The honest miss on this channel, and it needs its own sentence for the same reason bucket
    four does: a bare acknowledgment over a question the user asked reads as an answer."""
    from services.mart.harness.mart import _feedback_reply

    reply = _feedback_reply([], [], {}, adjacency=[{"brand": "Some Indie Co", "edge": "lateral", "neighbours": []}])
    assert "Some Indie Co" in reply
    assert "I'll pull" not in reply
    assert reply != "I can't handle a request like that just yet."


def test_the_neighbours_reach_the_generation_prompt_as_an_allowlist():
    """ACCEPTANCE 2, offline half. The live half — the next drop actually containing one of these —
    needs a restarted MCP and is a Marcus action."""
    from services.mart.harness.need_generator import build_generation_prompt

    prof = {"gender": "men", "taste_identity": "rugged", "adjacency_brands": _FILSON_LATERAL}
    prompt = build_generation_prompt(prof)
    for brand in _FILSON_LATERAL:
        assert brand in prompt
    assert "NOT a stated preference" in prompt


def test_a_profile_with_no_adjacency_ask_produces_a_byte_identical_prompt():
    """`build_generation_prompt` is documented AND tested as a cache key, so the new line has to be
    absent-key rather than defaulted."""
    from services.mart.harness.need_generator import build_generation_prompt

    prof = {"gender": "men", "taste_identity": "rugged"}
    assert build_generation_prompt(prof) == build_generation_prompt({**prof, "adjacency_brands": []})


def test_the_allowlist_never_contains_the_brand_that_was_asked_about():
    """ "who else" excludes the brand asked about. A list containing Filson is how the observed
    defect comes back through the new channel."""
    from services.mart.harness.mart import Mart

    # CONSTRUCTED, NOT `__new__`-ed. The hand-seeded variant broke three times as new ledger fields
    # landed (budget_ceilings, then now_fn) — each break a test-only maintenance cost for no coverage.
    m = Mart({"gender": "men"}, looks=[])
    m.adjacency_asks = [{"brand": "Filson", "edge": "lateral", "neighbours": ["Filson", *_FILSON_LATERAL]}]
    prof = m.effective_profile()
    assert "Filson" not in prof["adjacency_brands"]
    assert prof["adjacency_brands"] == _FILSON_LATERAL
    # ...and it did NOT land in preferences, where it would read as four standing affinities.
    assert not any(b in prof["preferences"] for b in _FILSON_LATERAL)


def test_a_persisted_ask_survives_a_round_trip_and_a_junk_row_does_not():
    """`load_state` is an external-input boundary — prod hands it a DB blob — so it defends itself
    regardless of what wrote the row. An ask whose edge cannot be read is dropped rather than
    coerced: guessing `lateral` for it would silently answer a different question."""
    from services.mart.harness.mart import _clean_adjacency_asks

    good = {"brand": "Filson", "edge": "budget", "neighbours": ["Dickies"]}
    assert _clean_adjacency_asks([good]) == [good]
    assert _clean_adjacency_asks([{"brand": "Filson", "edge": "sideways"}]) == []
    assert _clean_adjacency_asks([{"edge": "lateral"}]) == []
    assert _clean_adjacency_asks(None) == []


# ---------------------------------------------------------------------------------------------
# F2 — Problem 21, budget asks write strings not numbers
#
# OBSERVED, Pass C probe on Cole: "nothing over 100 dollars please" put the LITERAL STRING into the
# rejection ledger. No numeric enforcement followed and items over the stated ceiling kept serving.
# The ceiling machinery already existed and was already per-category (`resolve_budget_ceiling`,
# since #66, "boots != tee"); it had no way to hear a user say a number.
# ---------------------------------------------------------------------------------------------


def test_a_stated_ceiling_parses_as_a_number_not_a_rejection():
    """The defect in one assertion: the away bucket is where the phrase used to land."""
    fb = _classify({"away": ["nothing over 100 dollars"], "budget": [{"ceiling": 100, "category": ""}]})
    assert fb.budget == [{"ceiling": 100.0, "category": ""}]
    assert fb.away == []


def test_the_price_phrase_guard_is_deterministic_not_a_prompt_rule():
    """Third guard of this shape, after `_drop_contentless` and `_drop_adjacency_seeds`. The cost of
    the prompt rule failing is not a missed filter but a WRONG LEDGER — the activity panel reads the
    away bucket back to the user, so the phrase persisted as a standing taste rejection."""
    from services.mart.harness.mart import _drop_price_phrases

    for phrase in ("nothing over 100 dollars", "$250 max", "under 80 bucks", "no more than 300"):
        assert _drop_price_phrases([phrase]) == [], phrase


def test_the_price_guard_does_not_touch_taste_terms():
    """ZERO OVER-REACH, the Pass B line. The guard is anchored on a number plus a money word, so the
    terms Pass B measured as correctly-resolving-to-nothing are untouched."""
    from services.mart.harness.mart import _drop_price_phrases

    intact = ["flashy sneakers", "logo tees", "boring jeans", "basic denim jacket", "fast fashion jeans"]
    assert _drop_price_phrases(intact) == intact
    # ...and a garment that merely contains a number survives, because it names no money.
    assert _drop_price_phrases(["501 jeans", "1950s workwear"]) == ["501 jeans", "1950s workwear"]


def test_a_phrase_with_no_number_is_not_a_budget():
    """ "nothing too expensive" is a taste statement, not a ceiling. Emitting a made-up number for it
    would enforce a cap the user never set."""
    assert _classify({"budget": [{"ceiling": "expensive", "category": ""}]}).budget == []
    assert _classify({"budget": [{"ceiling": 0, "category": ""}]}).budget == []
    assert _classify({"budget": [{"ceiling": True, "category": ""}]}).budget == []


def test_the_tighter_ceiling_wins_not_the_users():
    """ "Nothing over 100" is a CEILING, not a target. It must pull a $600 boots band DOWN to 100,
    and must NOT push a $70 tees band UP to 100 — the user did not ask for pricier tees."""
    from services.mart.harness.need_generator import _user_ceiling

    prof = {"budget_ceilings": {"": 100.0}}
    assert _user_ceiling(prof, "boots") == 100.0
    assert _user_ceiling(prof, "tees") == 100.0  # the min() happens at the stamp, against the band


def test_a_named_category_overrides_the_global_ceiling():
    """PER-CATEGORY FIRST. The more specific statement is the later thought, and per-category is
    what the ceiling architecture has resolved on since #66."""
    from services.mart.harness.need_generator import _user_ceiling

    prof = {"budget_ceilings": {"": 100.0, "boots": 300.0}}
    assert _user_ceiling(prof, "boots") == 300.0
    assert _user_ceiling(prof, "tees") == 100.0
    assert _user_ceiling({}, "boots") is None


def test_the_ceiling_reaches_the_need_and_is_labelled_as_user_stated():
    """ACCEPTANCE: the ceiling renders as a user-stated constraint DISTINCT from the graph-derived
    one. None of `resolve_budget_ceiling_with_source`'s rungs mean "the user said so" — `explicit`
    means a per-query budget on the spec."""
    import asyncio

    from services.mart.harness.need_generator import generate_needs

    class _G:
        brands: dict = {}

    async def _c(_p):
        return '[{"category":"boots","query":"leather boots","origin":"affinity","rationale":"r"}]'

    prof = {"gender": "men", "taste_identity": "rugged", "budget_ceilings": {"": 100.0}}
    needs = asyncio.run(generate_needs(prof, completer=_c, graph=_G(), n=1))
    assert needs, "fixture produced no need"
    assert needs[0].constraints["budget_max"] == 100
    assert needs[0].constraints["budget_ceiling_source"] == "user_stated"


def test_without_a_stated_ceiling_the_graph_band_is_untouched():
    """The unregression. A profile that states nothing stays on exactly the graph-derived path."""
    import asyncio

    from services.mart.harness.need_generator import generate_needs

    class _G:
        brands: dict = {}

    async def _c(_p):
        return '[{"category":"boots","query":"leather boots","origin":"affinity","rationale":"r"}]'

    needs = asyncio.run(generate_needs({"gender": "men", "taste_identity": "rugged"}, completer=_c, graph=_G(), n=1))
    assert needs[0].constraints["budget_max"] > 100  # the boots band, not a user number
    assert "budget_ceiling_source" not in needs[0].constraints


def test_a_user_ceiling_activates_the_currency_guard_rather_than_bypassing_it():
    """CD's F2 item 4 — whether the input-side hole and the comparison-side hole can reopen each
    other. They cannot: `price_uncomparable` gates on `constraints["budget_max"] is not None`, which
    is the SAME field a user-stated ceiling writes. So stating a ceiling turns the currency
    exclusion ON for that need; it can never turn it off."""
    from services.mart.harness.engine import price_uncomparable

    class _P:
        price_amount = 87.0
        price_currency = "GBP"

    assert price_uncomparable(_P(), {"budget_max": 100, "currency": "USD"}) is True
    assert price_uncomparable(_P(), {"currency": "USD"}) is False


def test_the_reply_names_the_number_rather_than_echoing_a_rejection():
    """A number is the thing the user can check us on."""
    from services.mart.harness.mart import _feedback_reply

    reply = _feedback_reply([], [], {}, budget=[{"ceiling": 100.0, "category": ""}])
    assert "$100" in reply
    assert "dialing back" not in reply
    assert reply != "I can't handle a request like that just yet."

    scoped = _feedback_reply([], [], {}, budget=[{"ceiling": 200.0, "category": "shoes"}])
    assert "shoes" in scoped and "$200" in scoped


def test_a_junk_ceiling_from_persistence_is_dropped_not_coerced():
    """A ceiling that cannot be compared to a price filters nothing while making the report state a
    cap that never applied — the silent-wrong-state class this round keeps finding."""
    from services.mart.harness.mart import _clean_ceilings

    assert _clean_ceilings({"": 100, "boots": "300"}) == {"": 100.0, "boots": 300.0}
    assert _clean_ceilings({"": "nothing much"}) == {}
    assert _clean_ceilings({"": -5}) == {}
    assert _clean_ceilings({"": True}) == {}
    assert _clean_ceilings(None) == {}


# ---------------------------------------------------------------------------------------------
# Board id 32 / id 33 rulings — copy register, persistence, depth, and the two confirmations
# ---------------------------------------------------------------------------------------------


def test_the_reply_never_speaks_the_pipelines_own_vocabulary():
    """RULING 1, and it is a SPEC violation rather than a taste call. `eura_persona`'s
    _PHRASE_SUPPRESSION_TAIL names "in your lane" / "fit your lane" on the never-say list and states
    the principle plainly: internal names for how a read was computed are not words a stylist says.
    The old bucket-three hedge said "that's not a lane I can pin down yet" — pipeline vocabulary in
    the user's ear. Marcus flagged the verb; the spec condemns the noun too."""
    from services.mart.harness.mart import RES_NONE, RES_PROMPT, RES_ROUTED, _feedback_reply
    from services.mart.harness.need_generator import classify_directions

    routes = classify_directions({"toward": [_SLOT, _UNROUTED]})
    replies = [
        _feedback_reply([_SLOT], [], {_SLOT: RES_ROUTED}, routes=routes),
        _feedback_reply([_UNROUTED], [], {_UNROUTED: RES_NONE}, routes=routes),
        _feedback_reply([], ["fast fashion"], {"fast fashion": RES_PROMPT}),
        _feedback_reply([], [], {}, adjacency=[{"brand": "Filson", "edge": "lateral", "neighbours": ["Patagonia"]}]),
    ]
    for r in replies:
        assert "steer" not in r.lower(), r
        assert "lane" not in r.lower(), r


def test_the_routed_reply_matches_the_shape_marcus_gave():
    """The target shape from id 32, verbatim: "Got it, I'll find some scarves." """
    from services.mart.harness.mart import RES_ROUTED, _feedback_reply
    from services.mart.harness.need_generator import classify_directions

    reply = _feedback_reply([_SLOT], [], {_SLOT: RES_ROUTED}, routes=classify_directions({"toward": [_SLOT]}))
    assert reply == "Got it. I'll find some scarves."


def test_the_category_is_named_only_where_it_adds_something():
    """RULING 1's REVERSAL — naming the category is now wanted where `route_categories` is in hand.
    A MODIFIER route is where it adds: "linen" alone does not say which garments. A SLOT route is
    where it does not: the term IS the garment, so naming the slot restates the word, and for a
    two-word term it produces "chelsea boots boots"."""
    from services.mart.harness.mart import RES_ROUTED, _feedback_reply
    from services.mart.harness.need_generator import classify_directions

    def _r(term):
        return _feedback_reply([term], [], {term: RES_ROUTED}, routes=classify_directions({"toward": [term]}))

    assert _r(_MODIFIER) == "Got it. I'll find some linen shirts, trousers and knitwear."
    assert _r("chelsea boots") == "Got it. I'll find some chelsea boots."
    assert _r(_SLOT) == "Got it. I'll find some scarves."


def test_only_one_too_per_reply():
    """The compound case Marcus flagged as reading like a system reporting its own state. "too"
    marks a clause as an addition to something firmer; said twice it marks nothing."""
    from services.mart.harness.mart import RES_PROMPT, RES_ROUTED, RES_SCORE, _feedback_reply
    from services.mart.harness.need_generator import classify_directions

    reply = _feedback_reply(
        [_SLOT],
        ["rugged workwear", "fast fashion"],
        {_SLOT: RES_ROUTED, "rugged workwear": RES_SCORE, "fast fashion": RES_PROMPT},
        routes=classify_directions({"toward": [_SLOT]}),
    )
    assert reply.count(" too") == 1, reply


def test_the_f2_budget_copy_is_unchanged():
    """Marcus approved F2's copy as drafted and said explicitly not to change it. This pins that the
    register rewrite of the other buckets did not drift it."""
    from services.mart.harness.mart import _feedback_reply

    assert _feedback_reply([], [], {}, budget=[{"ceiling": 100.0, "category": ""}]) == (
        "Got it. Keeping everything under $100."
    )


def test_adjacency_depth_is_one():
    """RULING 3. A stylist answering "who else makes stuff like Filson" names three or four brands,
    not fifteen; at 356 lateral edges a depth-2 walk fans out fast and dilutes the relationship."""
    import inspect

    from services.fashion.brand_graph import BrandGraph

    assert inspect.signature(BrandGraph.get_adjacencies).parameters["depth"].default == 1
    # ...and `resolve_adjacency` does not override it.
    from services.mart.harness import mart as _m

    assert "depth" not in inspect.getsource(_m.resolve_adjacency).split("get_adjacencies")[1].split(")")[0]


def test_a_scoped_user_ceiling_replaces_the_global_rather_than_min_ing_it():
    """CONFIRMATION 5b. "Nothing over a hundred" then "actually up to two hundred on boots" must
    give a $200 boots ceiling. The tighter-of-the-two rule is correct for USER vs GRAPH and must not
    also apply between two USER-stated ceilings, where the later and more specific one wins."""
    from services.mart.harness.need_generator import _user_ceiling

    prof = {"budget_ceilings": {"": 100.0, "boots": 200.0}}
    assert _user_ceiling(prof, "boots") == 200.0
    assert _user_ceiling(prof, "tees") == 100.0


# ---------------------------------------------------------------------------------------------
# F5 — the adjacency instrument (board id 36)
#
# The first live F1 probe asked "who else makes stuff like Filson" and the next drop served Taylor
# Stitch and Red Wing. Both are in Filson's authored lateral set, so the mechanism looks like it
# worked. Both are ALSO in the persona's rugged lane, whose baseline had already served a Taylor
# Stitch crew — so the lane pool producing them unaided looks identical. Criterion 2 could not be
# filed either way. That is R4's Sunspel error: a drop that AGREES with a mechanism is not evidence
# the mechanism ran.
# ---------------------------------------------------------------------------------------------


def _adj_trace(asks, allowlist=None):
    from services.mart.harness.need_generator import _record_adjacency_resolution

    trace: dict = {}
    brands = allowlist if allowlist is not None else [n for a in asks for n in a.get("neighbours", [])]
    _record_adjacency_resolution({"adjacency_asks": asks, "adjacency_brands": brands}, trace)
    return trace


def test_the_adjacency_line_names_the_seed_the_edge_and_the_neighbours():
    """The reading that was impossible at id 36: which seed, which edge, what the graph returned."""
    from mart_mcp.server import _adjacency_resolution_line
    from services.mart.harness.mart import resolve_adjacency

    asks = [{"brand": "Filson", "edge": "lateral", "neighbours": resolve_adjacency("Filson", "lateral")}]
    line = _adjacency_resolution_line(_adj_trace(asks))
    assert "Filson (lateral)" in line
    for brand in _FILSON_LATERAL:
        assert brand in line
    assert "allowlist 4" in line


def test_an_ask_that_resolved_to_nothing_renders_rather_than_vanishing():
    """The honest miss must be VISIBLE. An off-graph seed and a seed with no authored edges of that
    type both land here, and either way the drop that follows owes nothing to the ask — which is
    exactly what a reader would otherwise attribute to it."""
    from mart_mcp.server import _adjacency_resolution_line

    line = _adjacency_resolution_line(_adj_trace([{"brand": "Some Indie Co", "edge": "lateral", "neighbours": []}]))
    assert "Some Indie Co (lateral)" in line
    assert "NO NEIGHBOURS" in line


def test_the_gap_between_resolved_and_allowlisted_is_visible():
    """A seed that survived exclusion, or a neighbour lost to dedup, shows up here and nowhere else.
    This is the case that would otherwise reintroduce the id 36 defect through the new channel."""
    from mart_mcp.server import _adjacency_resolution_line

    asks = [{"brand": "Filson", "edge": "budget", "neighbours": ["Dickies", "Filson"]}]
    line = _adjacency_resolution_line(_adj_trace(asks, allowlist=["Dickies"]))
    assert "allowlist 1 (of 2 resolved)" in line


def test_source_renders_only_when_a_row_carries_one():
    """F4 is not built and no row carries a `source` yet. Stamping "graph" on every row now would
    make a pre-F4 report claim a graph-vs-Catalog distinction it never measured — the same PRESENT
    vs ZERO rule as `register_demoted` and F0a's `route`."""
    from mart_mcp.server import _adjacency_resolution_line

    plain = _adjacency_resolution_line(
        _adj_trace([{"brand": "Filson", "edge": "lateral", "neighbours": ["Patagonia"]}])
    )
    assert "[" not in plain
    stamped = _adjacency_resolution_line(
        _adj_trace([{"brand": "Filson", "edge": "lateral", "neighbours": ["Patagonia"], "source": "catalog"}])
    )
    assert "[catalog]" in stamped


def test_a_profile_with_no_adjacency_ask_records_nothing_at_all():
    """PRESENT-ONLY. This dict rides `blend` into `Mart.feed`, which prod persists to
    `users.mart_state`, so a profile carrying no ask must produce a byte-identical blob."""
    from mart_mcp.server import _adjacency_resolution_line
    from services.mart.harness.need_generator import _record_adjacency_resolution

    trace: dict = {}
    _record_adjacency_resolution({"gender": "men"}, trace)
    assert trace == {}
    assert _adjacency_resolution_line({}) == ""


def test_the_ask_reaches_the_profile_with_its_provenance_intact():
    """`adjacency_brands` is the flat list the prompt consumes; the report needs the structure. Both
    must be projected, or the line has nothing to name."""
    from services.mart.harness.mart import Mart

    m = Mart({"gender": "men"}, looks=[])
    m.adjacency_asks = [{"brand": "Filson", "edge": "lateral", "neighbours": list(_FILSON_LATERAL)}]
    prof = m.effective_profile()
    assert prof["adjacency_asks"][0]["edge"] == "lateral"
    assert prof["adjacency_brands"] == _FILSON_LATERAL


# ---------------------------------------------------------------------------------------------
# Symptom 4 (board ids 51-53) — the ceiling was enforced and then relaxed, twice over
#
# CD's F2 probe on Cole stated $100 and was served $125 on the ask drop, then $120, $135 and $155 on
# the next. Every one inside 2 x 100. The pool was thin on all three drops (standalone 5, 4, 4
# against target 7), and a thin pool is exactly the condition that fires the constraint backfill.
#
# 4a  the backfill relaxed a USER-STATED ceiling by the same 2x it relaxes a cold-start band
# 4b  the look half never received the ceiling at all — a regression from F2, which applied it in
#     `need_generator.generate_needs` and nowhere else
# ---------------------------------------------------------------------------------------------


def test_a_user_stated_ceiling_is_not_stretched_by_the_backfill():
    """4a. Marcus's 2x ruling was about a cold-start BAND — a figure the system inferred, where
    "$600 against a $300 budget is aspirational". A number a person said is not an inference."""
    from services.mart.harness.engine import _BACKFILL_CEILING_MULTIPLE, _backfill_price_cap

    assert _BACKFILL_CEILING_MULTIPLE == 2.0, "the band this pins is Marcus's number from R4 Pass B"
    assert _backfill_price_cap(100) == 200.0, "a graph-derived band still stretches"
    assert _backfill_price_cap(100, source="explicit") == 200.0, "a per-query budget is not a user statement"
    assert _backfill_price_cap(100, source="user_stated") == 100.0, "the user's own number does not stretch"


def test_the_backfill_cap_still_degrades_safely():
    """Unchanged: a junk or zero budget means no cap rather than a cap of 0.0 that empties every
    backfill. `budget_max` reaches this from a caller-supplied dict on every non-feed path."""
    from services.mart.harness.engine import _backfill_price_cap

    assert _backfill_price_cap("nonsense", source="user_stated") is None
    assert _backfill_price_cap(0, source="user_stated") is None
    assert _backfill_price_cap(None) is None


def test_every_price_cd_observed_is_inside_the_old_band_and_outside_the_new_one():
    """The diagnosis, as an assertion. This is why the leaks were invisible to the existing cap."""
    from services.mart.harness.engine import _backfill_price_cap

    old, new = _backfill_price_cap(100), _backfill_price_cap(100, source="user_stated")
    for price in (125.0, 120.0, 135.0, 155.0):  # the F2 probe's four violations, verbatim
        assert price <= old, f"{price} was re-admitted under the 2x cap"
        assert price > new, f"{price} must now ship short instead"


def test_the_look_role_receives_the_users_ceiling():
    """4b. The look spec resolved its ceiling from the GRAPH alone, so a stated number never reached
    it. OBSERVED on CD's probe: the look stayed byte-identical across all three drops, carrying a
    $279.30 Filson Cruiser at 2.8x a $100 ceiling, permanently."""
    from services.mart.harness.looks import get_look_set
    from services.mart.harness.looks_resolver import role_to_spec

    looks = get_look_set("eura_mart_looks") or []
    if not looks:  # the looks data file is owned by an unmerged PR on some checkouts
        import pytest

        pytest.skip("no look set in this checkout")
    look = looks[0]
    role = look.roles[0]

    graph_only = role_to_spec(look, role, taste_identity="rugged-casual", tier="cold")
    stated = role_to_spec(look, role, taste_identity="rugged-casual", tier="cold", budget_ceilings={"": 100.0})

    assert graph_only.constraints.get("budget_ceiling_source") is None
    assert stated.constraints["budget_max"] == 100
    assert stated.constraints["budget_ceiling_source"] == "user_stated"
    # THE TIGHTER OF THE TWO WINS, on the same terms the feed half applies it — a ceiling is not a
    # target, so it pulls a band down and never pushes one up.
    assert stated.constraints["budget_max"] <= graph_only.constraints["budget_max"]


def test_the_look_ceiling_is_per_category_first_then_global():
    """Same resolution order as the feed half: "keep boots under $300" binds the boots role only."""
    from services.mart.harness.looks import get_look_set
    from services.mart.harness.looks_resolver import role_to_spec

    looks = get_look_set("eura_mart_looks") or []
    if not looks:
        import pytest

        pytest.skip("no look set in this checkout")
    look = looks[0]
    role = look.roles[0]
    cat = role.canonical_category
    spec = role_to_spec(look, role, taste_identity="rugged", tier="cold", budget_ceilings={"": 50.0, cat: 220.0})
    assert spec.constraints["budget_max"] == 220, "the named category overrides the global"


def test_the_two_halves_of_symptom_four_compose():
    """Which half closes which class of leak, pinned so neither is mistaken for sufficient.

    4b makes the look half SEE a ceiling at all; 4a stops the backfill handing a violation straight
    back. They close different populations:

      $279.30 Filson Cruiser   outside even the OLD 2x cap -> 4b is load-bearing. It served only
                               because the look spec carried no ceiling to violate.
      $120 / $135 / $155       inside the old 2x cap -> 4a is load-bearing. They were caught by the
                               filter and re-admitted by the backfill.
      $125 Kith on the ask drop  same class as the second, which is why the leak appeared at the
                               moment of application and not only afterwards.
    """
    from services.mart.harness.engine import _backfill_price_cap

    old_cap = _backfill_price_cap(100)
    new_cap = _backfill_price_cap(100, source="user_stated")
    assert old_cap < 279.30, "the look item was never re-admitted by the backfill — it had no ceiling"
    assert all(new_cap < p <= old_cap for p in (120.0, 135.0, 155.0, 125.0)), "the backfill class"


# ---------------------------------------------------------------------------------------------
# Symptoms 1 and 3 — the allowlist binds retrieval, and the query says the brand's name
# ---------------------------------------------------------------------------------------------


def _spec(**uc):
    from dataclasses import dataclass, field

    @dataclass
    class _S:
        category: str = "outerwear"
        query: str = "waxed jacket"
        constraints: dict = field(default_factory=dict)
        user_context: dict = field(default_factory=dict)

    return _S(user_context={"taste_identity": "old money tailored", "gender": "men", **uc})


def test_the_allowlist_reaches_the_need_that_the_gate_reads():
    """Symptom 1, first half. Until now `adjacency_brands` had two readers — the generation prompt
    and the F5 report line — and neither could bind retrieval."""
    import asyncio

    from services.mart.harness.need_generator import generate_needs

    class _G:
        brands: dict = {}

    async def _c(_p):
        return '[{"category":"outerwear","query":"waxed jacket","origin":"affinity","rationale":"r"}]'

    prof = {"gender": "men", "taste_identity": "rugged", "adjacency_brands": _FILSON_LATERAL}
    need = asyncio.run(generate_needs(prof, completer=_c, graph=_G(), n=1))[0]
    assert need.user_context["adjacency_brands"] == _FILSON_LATERAL

    plain = asyncio.run(generate_needs({"gender": "men"}, completer=_c, graph=_G(), n=1))[0]
    assert "adjacency_brands" not in plain.user_context, "no ask -> byte-identical user_context"


def test_an_allowlist_brand_enters_the_or_filter_it_would_not_have_made():
    """SYMPTOM 1's ACCEPTANCE CRITERION, and it is an ATTRIBUTION test rather than an outcome one
    (board id 50). Id 31's criterion — "the next drop contains a brand from the lateral set" — was
    satisfiable by a brand the lane already served, which is exactly what happened on both personas
    at id 41 and why criterion 2 was never closed.

    This can only pass if the allowlist BOUND retrieval: the brand must be in the returned filter,
    must be recorded as promoted, and its fit WITHOUT the bonus must have left it outside the cut."""
    from services.mart.harness.brand_gate import select_brands
    from services.mart.harness.engine import _safe_graph

    graph = _safe_graph()
    base, _ = select_brands(_spec(), graph)
    with_adj, debug = select_brands(_spec(adjacency_brands=_FILSON_LATERAL), graph)

    promoted = {r["brand"]: r for r in debug["promoted_by_adjacency"]}
    assert promoted, "the allowlist promoted nothing"
    entered = [b for b in with_adj if b not in base]
    assert entered, "no allowlist brand entered the OR-filter"
    for slug in entered:
        assert slug in promoted, f"{slug} entered without being attributed"
        # The counterfactual: without the bonus it ranked below the cut.
        assert promoted[slug]["fit_without"] < promoted[slug]["bonus"] + promoted[slug]["fit_without"]
        assert slug not in base, "it was already in the filter — the bonus proved nothing"


def test_the_adjacency_bonus_is_suppressed_on_a_demoted_brand():
    """The same rule `_toward_verdict` and `_category_verdict` carry, for the same reason: asking who
    else is like Filson is not consent to re-admit a brand the user has dialled down."""
    from services.mart.harness.brand_gate import select_brands
    from services.mart.harness.engine import _safe_graph

    spec = _spec(
        adjacency_brands=["Patagonia"],
        mart_signals={"toward": [], "away": ["outdoor"], "drop": [], "drop_exact": []},
        mart_scores={"brand": {}, "tag": {"outdoor": -5.0}},
    )
    _sel, debug = select_brands(spec, _safe_graph())
    demoted = {r["brand"] for r in debug["demoted_by_rejection"]}
    promoted = {r["brand"] for r in debug["promoted_by_adjacency"]}
    assert not (demoted & promoted), "a demoted brand was lifted back by an adjacency answer"


def test_no_ask_leaves_the_gate_byte_identical():
    """The whole point of the conditional. A profile with no adjacency ask must rank exactly as it
    did before symptom 1."""
    from services.mart.harness.brand_gate import select_brands
    from services.mart.harness.engine import _safe_graph

    graph = _safe_graph()
    a, da = select_brands(_spec(), graph)
    b, db = select_brands(_spec(adjacency_brands=[]), graph)
    assert a == b
    assert da["promoted_by_adjacency"] == db["promoted_by_adjacency"] == []


def test_the_query_carries_brand_names_not_slugs():
    """Symptom 3. `search_service` interpolates these verbatim as `"carhartt_wip" OR ...`, and the
    card link on an unresolved item IS that query — one string, two symptoms."""
    from services.mart.harness.engine import _search_brand_names

    sent = _search_brand_names(["carhartt_wip", "buck_mason", "ll_bean", "filson"])
    assert sent == ["Carhartt WIP", "Buck Mason", "L.L. Bean", "Filson"]
    assert not any("_" in name for name in sent)


def test_an_off_graph_slug_still_reaches_the_query_as_words():
    """A brand missing from the graph must not be sent as a token no merchant uses."""
    from services.mart.harness.engine import _search_brand_names

    assert _search_brand_names(["not_a_graph_brand"]) == ["not a graph brand"]
    assert _search_brand_names(None) is None
    assert _search_brand_names([]) == []


def test_the_expansion_preserves_membership_and_order():
    """The OR-filter's MEMBERSHIP is what reaches SerpAPI — this changes how each member is spelled,
    not who they are, and not how many."""
    from services.mart.harness.engine import _search_brand_names

    slugs = ["filson", "patagonia", "red_wing", "timberland"]
    sent = _search_brand_names(slugs)
    assert len(sent) == len(slugs)
    assert sent[0] == "Filson" and sent[2] == "Red Wing"


# ======================================================================================
# F4 — OFF-GRAPH ADJACENCY VIA THE CATALOG (board id 33 design, id 62 hedge ruling)
#
# The seed is off-graph, so the graph path is the DECLINE and every test below is about
# replacing that decline with an answer whose names are still founder-authored.
# ======================================================================================


class _FakeCatalogClient:
    """A Catalog that returns what the test says it returns. `configured` is True because the
    real client's False is the keyless-env no-op path, which has its own test."""

    configured = True

    def __init__(self, products=None, raise_on_search=False):
        self._products = products or []
        self._raise = raise_on_search
        self.queries: list[str] = []

    def search(self, query, *, shops=None, taxonomy_ids=None, limit=10, country="US", gender=None):
        self.queries.append(query)
        if self._raise:
            raise RuntimeError("transport exploded")
        return self._products


def _catalog_product(title: str, price_minor: int) -> dict:
    """A raw Catalog product, in the shape `map_products` consumes. Prices are MINOR UNITS."""
    return {
        "id": f"gid://{title}",
        "title": title,
        "variants": [
            {
                "id": f"v/{title}",
                "price": {"amount": price_minor, "currency": "USD"},
                "url": f"https://someindieco.com/{title.replace(' ', '-').lower()}",
                "seller": {"name": "Some Indie Co", "url": "https://someindieco.com"},
                "checkout_url": f"https://someindieco.com/cart/{title.replace(' ', '-').lower()}",
            }
        ],
    }


_RUGGED_PREMIUM = [
    _catalog_product("Heavyweight Workwear Chore Jacket", 18000),
    _catalog_product("Rugged Canvas Utility Pant", 14000),
    _catalog_product("Minimalist Leather Boot", 22000),
    _catalog_product("Waxed Outdoor Field Coat", 24000),
]


def test_the_lane_is_read_off_the_joined_corpus_not_per_product():
    """One title resolves to a taste tag about a third of the time; the set resolves reliably.
    This is a property of the alias table being written for taste STRINGS, not product names."""
    from services.mart.harness.brand_gate import _parse_taste
    from services.mart.harness.catalog_adjacency import read_lane
    from services.mart.retrieval.catalog_mapper import map_products

    products = map_products(_RUGGED_PREMIUM)
    lane = read_lane(products)
    assert lane is not None
    # The corpus resolves directions that NO single title in it resolves alone.
    assert set(lane["directions"]) > set(_parse_taste(products[0]["title"]))
    assert "workwear" in lane["directions"]


def test_the_price_band_is_the_median_not_the_mean():
    """A merchant's catalogue routinely carries one outlier beside twenty staples, and the mean
    would file that merchant a tier and a half above where a shopper would place it."""
    from services.mart.harness.catalog_adjacency import _tier_for_price, read_lane
    from services.mart.retrieval.catalog_mapper import map_products

    staples = [_catalog_product(f"Minimalist Cotton Tee {i}", 4000) for i in range(5)]
    lane = read_lane(map_products([*staples, _catalog_product("Minimalist Grail Coat", 900000)]))
    assert lane["price"] == 40.0  # the mean is ~1476, which is off the top of the scale
    # The band the OUTLIER would have bought, versus the one the merchant actually sits in.
    assert _tier_for_price(1476.0) == "luxury"
    # THE CLAIM IS THE MEDIAN, NOT A PARTICULAR BAND (board 92). `_tier_calibration` is the MEDIAN
    # `price_min` of the graph's own rows per tier, so authoring 14 women's brands moved the
    # `accessible` anchor from 50.0 to 57.5 and a $40 merchant now files entry_plus. That is the
    # calibration doing its job on a graph that genuinely changed, not this test breaking — so it
    # asserts the median behaviour and stays consistent with the calibration instead of pinning a
    # band literal that any authoring pass can move.
    assert lane["tier"] == _tier_for_price(40.0)
    assert lane["tier"] != "luxury", "the outlier must not drag the merchant's band"


def test_the_tier_calibration_comes_from_the_graphs_own_authored_rows():
    """Not a table of invented thresholds — the mapping has to move when the curation moves,
    and there must be no second source of truth about what 'premium' costs."""
    from services.mart.harness.catalog_adjacency import _tier_calibration, _tier_for_price

    calib = _tier_calibration()
    assert set(calib) == {"entry", "entry_plus", "accessible", "premium", "luxury"}
    # Monotonic, which is the property the nearest-match depends on.
    assert sorted(calib.values()) == [calib[t] for t in ("entry", "entry_plus", "accessible", "premium", "luxury")]
    # Nearest in LOG space: $300 belongs with luxury's 500, not premium's 100, on a
    # multiplicative scale — the linear answer here is the wrong one.
    assert _tier_for_price(300) == "luxury"


def test_the_neighbours_are_founder_authored_brands_in_both_paths():
    """The whole safety argument. A Catalog-derived LANE never invents a brand — it selects
    among the 109 the graph already vouches for, and nothing writes a graph row."""
    from services.fashion.brand_graph import get_brand_graph
    from services.mart.harness.catalog_adjacency import neighbours_for_lane, read_lane
    from services.mart.retrieval.catalog_mapper import map_products

    lane = read_lane(map_products(_RUGGED_PREMIUM))
    names = neighbours_for_lane(lane, "lateral", "Some Indie Co")
    assert names
    graph = get_brand_graph()
    for name in names:
        assert graph.get_brand(name) is not None


def test_each_edge_selects_a_different_tier_relative_to_the_seed():
    """Edge semantics are the graph's own, transposed onto the price scale: lateral is the same
    level, budget is the same idea for less, aspiration is a step up."""
    from services.fashion.brand_graph import get_brand_graph
    from services.mart.harness.catalog_adjacency import _tier_ordinal, neighbours_for_lane, read_lane
    from services.mart.retrieval.catalog_mapper import map_products

    lane = read_lane(map_products(_RUGGED_PREMIUM))
    seed = _tier_ordinal(lane["tier"])
    graph = get_brand_graph()

    def _tiers(edge):
        return [_tier_ordinal(graph.get_brand(n).get("tier")) for n in neighbours_for_lane(lane, edge, "Some Indie Co")]

    assert all(t < seed for t in _tiers("budget"))
    assert all(t > seed for t in _tiers("aspiration"))
    assert all(abs(t - seed) <= 1.0 for t in _tiers("lateral"))


def test_the_seed_is_never_in_the_allowlist_on_the_catalog_path_either():
    """The same rule the graph path carries. A list containing the seed is how the observed F1
    defect would come back through the new channel."""
    from services.mart.harness.catalog_adjacency import neighbours_for_lane, read_lane
    from services.mart.retrieval.catalog_mapper import map_products

    lane = read_lane(map_products(_RUGGED_PREMIUM))
    # Seed the exclusion with a name the graph DOES carry, which is the only way this can fire.
    assert "Filson" not in neighbours_for_lane(lane, "lateral", "Filson")
    assert "Filson" in neighbours_for_lane(lane, "lateral", "Some Indie Co")


def test_the_allowlist_is_deterministic_for_one_lane():
    """A non-deterministic allowlist would make every validation arc unrepeatable."""
    from services.mart.harness.catalog_adjacency import neighbours_for_lane, read_lane
    from services.mart.retrieval.catalog_mapper import map_products

    lane = read_lane(map_products(_RUGGED_PREMIUM))
    runs = {tuple(neighbours_for_lane(lane, "lateral", "Some Indie Co")) for _ in range(5)}
    assert len(runs) == 1


def test_depth_one_bounds_the_catalog_path_too():
    """Depth 1 is ruled (board id 32) and the cap ALSO bounds crowding: a catalog lane can match
    far more brands than an author would ever list, and CD's id 57 crowding measurement was taken
    on a four-brand allowlist."""
    from services.mart.harness.catalog_adjacency import _MAX_NEIGHBOURS, neighbours_for_lane, read_lane
    from services.mart.retrieval.catalog_mapper import map_products

    lane = read_lane(map_products(_RUGGED_PREMIUM))
    assert _MAX_NEIGHBOURS == 4
    assert len(neighbours_for_lane(lane, "lateral", "Some Indie Co")) <= _MAX_NEIGHBOURS


def test_an_unreadable_lane_declines_rather_than_guessing():
    """The SECOND decline floor, new with F4 (board id 34, question 4): products came back and
    said nothing a lane can be read from. Distinct from 'the Catalog returned nothing'."""
    from services.mart.harness.catalog_adjacency import read_lane, resolve_adjacency_via_catalog
    from services.mart.retrieval.catalog_mapper import map_products

    # No taste word, no register, no usable price.
    blank = [{"id": "1", "title": "Item", "variants": [{"id": "v", "url": "https://x.com/p", "seller": {"name": "X"}}]}]
    assert read_lane(map_products(blank)) is None

    names, diag = resolve_adjacency_via_catalog("Some Indie Co", "lateral", client=_FakeCatalogClient(blank))
    assert names == []
    assert diag["reason"] == "no_lane"


def test_every_failure_path_is_a_named_reason_and_never_an_exception():
    """The reply has a sentence for the empty case, which is the same reason `resolve_adjacency`
    returns a list rather than raising. A transport failure is not a curation finding."""
    from services.mart.harness.catalog_adjacency import resolve_adjacency_via_catalog as _r

    assert _r("", "lateral", client=_FakeCatalogClient())[1]["reason"] == "no_brand"
    assert _r("X", "lateral", client=_FakeCatalogClient([]))[1]["reason"] == "no_products"
    assert _r("X", "lateral", client=_FakeCatalogClient(raise_on_search=True))[1]["reason"] == "lookup_failed"

    class _Unconfigured:
        configured = False

    assert _r("X", "lateral", client=_Unconfigured())[1]["reason"] == "client_unconfigured"


def test_the_latency_is_stamped_on_every_call_including_the_failures():
    """Board id 34 named the Catalog call's latency as the one thing the plan could not settle on
    paper, and it gates the inline-versus-deferred choice. Measured by the mechanism's own arc."""
    from services.mart.harness.catalog_adjacency import resolve_adjacency_via_catalog as _r

    for client in (
        _FakeCatalogClient(_RUGGED_PREMIUM),
        _FakeCatalogClient([]),
        _FakeCatalogClient(raise_on_search=True),
    ):
        _, diag = _r("Some Indie Co", "lateral", client=client)
        assert isinstance(diag["latency_ms"], float)


def test_the_query_sent_to_the_catalog_is_the_brand_the_user_named():
    """Ungated and uncategorised — the user named a BRAND, and an adjacency ask has no category,
    which is exactly why `CatalogRetriever._tier2` cannot serve this question."""
    from services.mart.harness.catalog_adjacency import resolve_adjacency_via_catalog

    client = _FakeCatalogClient(_RUGGED_PREMIUM)
    resolve_adjacency_via_catalog("Some Indie Co", "lateral", client=client)
    assert client.queries == ["Some Indie Co"]


def test_an_on_graph_seed_never_takes_the_catalog_path():
    """Founder-authored adjacency outranks an inferred lane every time. An on-graph brand with no
    authored edge of that type is a CURATION gap — its row already carries a better lane than any
    product titles could infer, so sending it to the Catalog would answer a worse question."""
    from services.mart.harness.mart import _is_off_graph, resolve_adjacency_with_source

    assert _is_off_graph("Filson") is False
    assert _is_off_graph("Some Indie Co") is True

    names, source, diag = resolve_adjacency_with_source("Filson", "lateral")
    assert names and source == "graph" and diag["reason"] == "graph"


def test_the_source_stamp_follows_the_answer_not_the_attempt():
    """A Catalog call that resolved nothing leaves the row unstamped, so its reply takes the plain
    decline rather than a hedged sentence about brands it does not have."""
    from services.mart.harness.mart import _clean_adjacency_asks

    answered = _clean_adjacency_asks([{"brand": "X", "edge": "lateral", "neighbours": ["Filson"], "source": "catalog"}])
    assert answered[0]["source"] == "catalog"

    # PRESENT-ONLY across persistence: a pre-F4 row must not acquire a source it never had.
    legacy = _clean_adjacency_asks([{"brand": "X", "edge": "lateral", "neighbours": ["Filson"]}])
    assert "source" not in legacy[0]

    # An unknown source is DROPPED, not kept — it would otherwise select the unhedged copy.
    junk = _clean_adjacency_asks([{"brand": "X", "edge": "lateral", "neighbours": ["Filson"], "source": "wat"}])
    assert "source" not in junk[0]


def test_a_catalog_derived_reply_hedges_and_a_graph_one_does_not():
    """Marcus, board id 62: yes, light hedge. The NAMES are equally vouched; the RELATIONSHIP
    CLAIM is not, and that is the half the sentence actually asserts."""
    from services.mart.harness.mart import _feedback_reply, resolve_adjacency

    graph_ask = {"brand": "Filson", "edge": "lateral", "neighbours": resolve_adjacency("Filson", "lateral")}
    cat_ask = {"brand": "Some Indie Co", "edge": "lateral", "neighbours": ["Filson"], "source": "catalog"}

    graph_reply = _feedback_reply([], [], {}, adjacency=[graph_ask])
    cat_reply = _feedback_reply([], [], {}, adjacency=[cat_ask])

    assert "From what I can see of" in cat_reply
    assert "From what I can see of" not in graph_reply
    assert graph_reply != cat_reply
    # LIGHT: the promise itself is unchanged, and she does not apologise for it.
    assert "I'll find you" in cat_reply
    for word in ("sorry", "might", "not sure", "guess"):
        assert word not in cat_reply.lower()


def test_the_hedged_copy_never_speaks_the_pipeline_vocabulary():
    """`eura_persona._PHRASE_SUPPRESSION_TAIL` is explicit that internal names for how a read was
    computed are not words a stylist says. F3 was the pass that removed the last of them."""
    from services.mart.harness.mart import _ADJACENCY_PHRASING_CATALOG

    for line in _ADJACENCY_PHRASING_CATALOG.values():
        low = line.lower()
        for banned in ("catalog", "index", "lane", "graph", "database", "search", "retriev", "infer"):
            assert banned not in low


def test_each_catalog_edge_earns_a_different_sentence_too():
    """The same property the graph path carries: a budget ask and an aspiration ask are different
    questions and must not read identically."""
    from services.mart.harness.mart import _feedback_reply

    def _r(edge):
        ask = {"brand": "Some Indie Co", "edge": edge, "neighbours": ["Filson"], "source": "catalog"}
        return _feedback_reply([], [], {}, adjacency=[ask])

    assert len({_r("lateral"), _r("budget"), _r("aspiration")}) == 3


def test_f4_disabled_falls_back_to_the_honest_decline():
    """The flag exists for the latency question, so turning it off must restore pre-F4 behaviour
    exactly rather than erroring."""
    import utils.config as cfg
    from services.mart.harness.mart import resolve_adjacency_with_source

    original = getattr(cfg, "EURA_MART_F4_CATALOG_ADJACENCY", True)
    try:
        cfg.EURA_MART_F4_CATALOG_ADJACENCY = False
        names, source, diag = resolve_adjacency_with_source("Some Indie Co", "lateral")
        assert names == [] and source == "graph" and diag["reason"] == "f4_disabled"
    finally:
        cfg.EURA_MART_F4_CATALOG_ADJACENCY = original


def test_the_f5_instrument_already_reads_the_source_it_was_built_before():
    """F5 shipped the `source` passthrough before F4 existed, PRESENT-ONLY so a pre-F4 report
    could not claim a distinction it never measured. This is that pin, now from the other side."""
    from services.mart.harness.need_generator import _record_adjacency_resolution

    trace: dict = {}
    _record_adjacency_resolution(
        {
            "adjacency_asks": [
                {"brand": "Some Indie Co", "edge": "lateral", "neighbours": ["Filson"], "source": "catalog"}
            ],
            "adjacency_brands": ["Filson"],
        },
        trace,
    )
    assert trace["adjacency_resolution"]["asks"][0]["source"] == "catalog"
    assert trace["adjacency_resolution"]["n_resolved"] == 1


# ======================================================================================
# F4 INSTRUMENT (board id 66) — the reason reached the log and not the page
# ======================================================================================


def test_the_failure_reason_renders_rather_than_one_string_for_nine_paths():
    """CD's F4 probe could not be filed. "F4 never ran", "Shopify has no such brand", "our lexicons
    could not read its products" and "the graph had nothing on that lane" are four different
    findings with four different owners, and they all rendered as `✗ NO NEIGHBOURS`."""
    from mart_mcp.server import _adjacency_resolution_line

    def _line(reason):
        ask = {"brand": "Samuel Zelig", "edge": "lateral", "neighbours": []}
        if reason:
            ask["reason"] = reason
        return _adjacency_resolution_line({"adjacency_resolution": {"asks": [ask], "allowlist": []}})

    rendered = {r: _line(r) for r in ("no_products", "no_lane", "no_candidates", "f4_disabled")}
    # Every path is distinguishable from every other, which is the whole ask.
    assert len(set(rendered.values())) == 4
    for reason, line in rendered.items():
        assert reason in line
        assert "NO NEIGHBOURS" in line


def test_the_catalog_latency_renders_and_the_graph_path_carries_none():
    """Board id 34's inline-versus-deferred question, answered off a real arc. A graph lookup is
    in-memory and a number beside it would invite comparison with a network call."""
    from mart_mcp.server import _adjacency_resolution_line

    def _line(ask):
        return _adjacency_resolution_line({"adjacency_resolution": {"asks": [ask], "allowlist": ask["neighbours"]}})

    catalog = _line(
        {"brand": "X", "edge": "lateral", "neighbours": ["Filson"], "source": "catalog", "latency_ms": 412.0}
    )
    graph = _line({"brand": "Filson", "edge": "lateral", "neighbours": ["Patagonia"], "source": "graph"})

    assert "412ms" in catalog
    assert "ms" not in graph.replace("allowlist", "")


def test_a_pre_f4_row_renders_exactly_as_it_did_before():
    """PRESENT-ONLY across all three new keys. A row written before F4 must not be made to look as
    though it measured provenance, a round trip, or a failure path."""
    from mart_mcp.server import _adjacency_resolution_line

    line = _adjacency_resolution_line(
        {"adjacency_resolution": {"asks": [{"brand": "Filson", "edge": "lateral", "neighbours": []}], "allowlist": []}}
    )
    assert line.endswith("Filson (lateral) ✗ NO NEIGHBOURS · allowlist 0</span>")


def test_the_reason_survives_persistence_and_the_trace():
    """The ask persists across drops and keeps rendering — CD observed the Rogue Territory
    allowlist still live in week 2. Without this the reason is readable on the drop the ask was
    made and lost on every drop after, degrading the line back to the string it replaced."""
    from services.mart.harness.mart import _clean_adjacency_asks
    from services.mart.harness.need_generator import _record_adjacency_resolution

    raw = [{"brand": "X", "edge": "lateral", "neighbours": [], "reason": "no_products", "latency_ms": 412.0}]
    cleaned = _clean_adjacency_asks(raw)
    assert cleaned[0]["reason"] == "no_products"
    assert cleaned[0]["latency_ms"] == 412.0

    trace: dict = {}
    _record_adjacency_resolution({"adjacency_asks": cleaned, "adjacency_brands": []}, trace)
    row = trace["adjacency_resolution"]["asks"][0]
    assert row["reason"] == "no_products" and row["latency_ms"] == 412.0


def test_an_unreadable_latency_is_dropped_never_coerced():
    """`_clean_adjacency_asks` is an external-input boundary — prod hands it a DB blob. Same rule
    `_clean_ceilings` follows: a value that cannot be compared is dropped, not guessed."""
    from services.mart.harness.mart import _clean_adjacency_asks

    for bad in ("soon", None, True, [1]):
        row = _clean_adjacency_asks([{"brand": "X", "edge": "lateral", "neighbours": [], "latency_ms": bad}])[0]
        assert "latency_ms" not in row


def test_the_reason_is_stamped_on_the_row_by_the_resolver_not_only_logged():
    """The id 63 claim was that the resolution "logs it". It did. The report reads the PROFILE, so
    the value stopped one layer short — this is the pin that it no longer does."""
    import utils.config as cfg
    from services.mart.harness.mart import resolve_adjacency_with_source

    original = getattr(cfg, "EURA_MART_F4_CATALOG_ADJACENCY", True)
    try:
        cfg.EURA_MART_F4_CATALOG_ADJACENCY = False
        _, _, diag = resolve_adjacency_with_source("Samuel Zelig", "lateral")
        assert diag["reason"] == "f4_disabled"
    finally:
        cfg.EURA_MART_F4_CATALOG_ADJACENCY = original


# ======================================================================================
# THE WRITE PATH AND THE ROUND TRIP (validation gap, found at the ship gate)
#
# `_clean_adjacency_asks` and the resolvers were pinned directly, but nothing exercised
# `apply_feedback` actually STAMPING the row, nor the row surviving persistence — and the
# ask persists across drops and keeps rendering (CD observed it live at board id 66).
# ======================================================================================


def _adjacency_mart(monkeypatch=None):
    """A Mart whose classifier returns one adjacency ask and whose regen is a no-op."""
    from services.mart.harness.mart import Mart

    m = Mart({"gender": "men", "preferences": [], "rejections": []}, looks=[])
    m.feed = {"feed": []}

    async def _ensure():
        return None

    async def _commit(turn, regen_now=False, dirties=True):
        m.history.append(turn)
        return turn

    async def _regen(**_kw):
        return m.feed

    m.ensure_feed = _ensure
    m._commit_turn = _commit
    m.regenerate = _regen
    return m


def test_apply_feedback_stamps_source_and_reason_on_the_row():
    """The write path end to end. Every earlier pin drove the resolver or the cleaner directly, so
    a break between `resolve_adjacency_with_source` and the ledger write would not have shown."""
    import asyncio

    m = _adjacency_mart()

    async def completer(_p):
        return (
            '{"toward": [], "away": [], "target_negative": [], "adjacent_to": [{"brand": "Filson", "edge": "lateral"}]}'
        )

    m.feedback_completer = completer
    asyncio.run(m.apply_feedback("who else makes stuff like Filson", regen_now=False))

    assert len(m.adjacency_asks) == 1
    row = m.adjacency_asks[0]
    assert row["brand"] == "Filson" and row["edge"] == "lateral"
    assert row["neighbours"], "the graph path must have answered"
    assert row["source"] == "graph", "an answered ask carries its provenance"
    assert row["reason"] == "graph"


def test_an_unanswered_ask_is_left_unstamped_by_the_write_path():
    """`source` follows the ANSWER, not the attempt — so the reply takes the plain decline rather
    than a hedged sentence about brands it does not have. Pinned through `apply_feedback`, which is
    where the rule is actually applied."""
    import asyncio

    import utils.config as cfg

    m = _adjacency_mart()

    async def completer(_p):
        return '{"toward": [], "away": [], "target_negative": [], "adjacent_to": [{"brand": "Nonesuch Supply Co", "edge": "lateral"}]}'

    m.feedback_completer = completer
    original = getattr(cfg, "EURA_MART_F4_CATALOG_ADJACENCY", True)
    try:
        cfg.EURA_MART_F4_CATALOG_ADJACENCY = False  # keep the test offline and deterministic
        asyncio.run(m.apply_feedback("who else is like Nonesuch Supply Co", regen_now=False))
    finally:
        cfg.EURA_MART_F4_CATALOG_ADJACENCY = original

    row = m.adjacency_asks[0]
    assert row["neighbours"] == []
    assert "source" not in row, "an unanswered ask must not claim provenance"
    assert row["reason"] == "f4_disabled", "but it must still say WHY — that is the id 72 fix"


def test_the_ask_survives_a_persistence_round_trip_with_its_reason():
    """The ask PERSISTS and keeps rendering on later drops. A reason readable only on the drop it
    was made would degrade the report line back to the single string CD could not read."""
    import asyncio

    from services.mart.harness.mart import Mart

    m = _adjacency_mart()

    async def completer(_p):
        return (
            '{"toward": [], "away": [], "target_negative": [], "adjacent_to": [{"brand": "Filson", "edge": "lateral"}]}'
        )

    m.feedback_completer = completer
    asyncio.run(m.apply_feedback("who else makes stuff like Filson", regen_now=False))

    reloaded = Mart({"gender": "men"}, looks=[], state=m.snapshot()["ledger"])
    assert reloaded.adjacency_asks == m.adjacency_asks, "the row must survive the DB round trip whole"
    assert reloaded.adjacency_asks[0]["source"] == "graph"
    assert reloaded.adjacency_asks[0]["reason"] == "graph"
    # And it still reaches the prompt allowlist after the reload — the consumer that binds retrieval.
    assert reloaded.effective_profile()["adjacency_brands"]
