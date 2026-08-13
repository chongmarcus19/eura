"""R3 Pass G (Option C) — an unresolved POSITIVE reaches the generation prompt, and says so.

THE REGRESSION THIS EXISTS FOR. `_style_directions` filtered BOTH toward and away through
`brand_gate._parse_taste`, and `_focus_directive` needs >= 2 survivors to emit a FEED FOCUS line at
all. Marcus's week-4 pivot — "less rugged workwear, I want more tailored and refined pieces now" —
resolved to ONE surviving signal, because `tailored` and `refined` are not in the tag vocabulary. So
the pivot that visibly failed is the pivot where the vocabulary miss ALSO silenced the generation
prompt, and nothing on disk said so. Dev's week-4 pivot, whose words happen to be in the table,
narrowed normally — which is why the harness had a "known-good comparator" that could not see this.

THE FIX IS NOT "STOP FILTERING", and half these tests exist to hold that line: a colour term and a
brand term also fail `_parse_taste`, and each already has its own channel (CD #223 / the score
ledger). Only a term that resolves to NOTHING is newly counted.

Fully offline + deterministic. No LLM, no SerpAPI, no DB.
Run:  cd backend && pytest tests/test_needgen_unresolved_toward.py -q
"""

from __future__ import annotations

import asyncio
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.mart.harness.need_generator import (
    _LANE_MAX_CHARS,
    _LANE_MAX_TERMS,
    build_generation_prompt,
    classify_directions,
    generate_needs,
)

_BASE = {
    "gender": "men",
    "taste_identity": "rugged-casual menswear, muted earthy tones, considered not fussy",
    "preferences": [],
    "rejections": [],
    "owns": ["denim jacket"],
}

# Marcus's week-4 state, verbatim from evals/pass_e_c1/c1_marcus_arc.json::post_pivot_signals —
# the drop this whole pass was written against. Not paraphrased: `Todd Snyder` appears in that
# arc as a brand that SHIPPED, never as a ledger toward term, and seeding it here would test a
# drop that never happened.
_MARCUS_WK4 = {
    "toward": ["tailored", "refined"],
    "away": ["rugged workwear"],
    "drop": [],
    "drop_exact": ["nothing flashy"],
}

# R4 Pass B (B2) CLOSED THE VOCABULARY HOLE THIS SUITE WAS WRITTEN AROUND. `tailored` and `refined`
# are now aliases for {classic} and {classic, minimalist}, so Marcus's wk4 terms classify as `tag`
# and no longer exercise the `unresolved` path at all.
#
# The mechanism is unchanged and still needed — `STYLE_CLASSES` still counts `unresolved`, because
# any user phrasing outside a ten-tag vocabulary lands there — so the tests that cover that class
# are re-pointed at terms that are still genuinely unresolved rather than deleted. `_MARCUS_WK4`
# stays verbatim: it is the real arc state and it is still the right fixture for the tests about
# NARROWING (a counted term narrows whether it resolved or not), which is most of this file.
#
# Chosen from real user phrasing and asserted-unresolved below, so this comment cannot rot into a
# claim the code stopped honouring.
# BGX: `elevated basics` was the other half of this pair and it RESOLVES now — the vocabulary went
# 10 -> 22 tokens (45e034a7) and it lands on a real tag, so it silently converted the tests below
# from `unresolved` tests into `tag` tests. That is the tenth firing of the revocation pattern this
# comment block already names, and `test_the_replacement_fixtures_are_actually_unresolved` is what
# caught it — the guard doing exactly its job.
#
# `well-made` replaces it, chosen to be DURABLE rather than merely currently-unresolved: the 22
# tokens are aesthetic lanes, and this is a construction-quality claim, so it is not the kind of
# word a future vocabulary pass adds. Both terms are asserted unresolved below, not assumed.
_STILL_UNRESOLVED = ["well-made", "investment pieces"]

# R5 PASS C (22b) SPLIT `unresolved` IN TWO, and this suite's fixtures had to move again — the
# fixture-revocation pattern firing a ninth time, in a new direction.
#
# Pass G's premise was "an unresolved positive reaches the generation prompt". CD board id 5,
# Ruling 3 amendment 1 narrows that: it reaches the prompt only if it ROUTES to a slot it names.
# The reason is measured — Richard's four unresolved terms were three garment nouns and a fabric,
# they rendered into a FEED FOCUS line instructing the model to propose only things living inside
# them, and the drop that followed put seven slots on three garment families and shipped 4 of 8.
#
# So `unresolved` is now two populations and this file needs one fixture for each:
#   ROUTED   — genuinely unresolved, names a garment -> still counts, still reaches the prompt.
#              These inherit every test Pass G wrote about counting, narrowing and rendering.
#   UNROUTED — resolves to nothing and names nothing -> counts for nothing, by ruling.
# The `_STILL_UNRESOLVED` pair are UNROUTED, so they keep their name and change their job: they now
# pin the half that must NOT count.
_UNROUTED = list(_STILL_UNRESOLVED)
_ROUTED_UNRESOLVED = ["running shoes", "chelsea boots"]
_UNRESOLVED_WK4 = {**_MARCUS_WK4, "toward": list(_ROUTED_UNRESOLVED)}


def test_the_replacement_fixtures_are_actually_unresolved():
    """The guard on the comment above. If B-something later resolves these as well, this fails
    LOUDLY here rather than silently converting four `unresolved` tests into `tag` tests."""
    got = classify_directions(_sig(toward=_STILL_UNRESOLVED + _ROUTED_UNRESOLVED))
    assert all(got[t]["class"] == "unresolved" for t in _STILL_UNRESOLVED + _ROUTED_UNRESOLVED), got
    # ...and the terms B2 resolved really did move, which is B2's whole point.
    moved = classify_directions(_sig(toward=["tailored", "refined"]))
    assert moved["tailored"]["class"] == "tag" and moved["refined"]["class"] == "tag"


def test_the_two_unresolved_populations_are_split_by_routing_not_by_resolution():
    """R5 Pass C 22b. Both pairs resolve to nothing; only one pair names somewhere to steer."""
    got = classify_directions(_sig(toward=_UNROUTED + _ROUTED_UNRESOLVED))
    assert [got[t]["counted"] for t in _UNROUTED] == [False, False]
    assert [got[t]["counted"] for t in _ROUTED_UNRESOLVED] == [True, True]


def _sig(toward=None, away=None):
    return {"toward": toward or [], "away": away or []}


class _EmptyGraph:
    brands: dict = {}


def _fake(payload: str):
    async def _c(_prompt: str) -> str:
        return payload

    return _c


# --------------------------------------------------------------------------- #
# the acceptance case
# --------------------------------------------------------------------------- #


def test_marcus_wk4_pivot_now_produces_a_feed_focus_line():
    """THE regression. Pre-Pass-G this profile emitted no FEED FOCUS at all: `tailored` and
    `refined` were filtered out, leaving one signal, below _NARROW_AT."""
    p = build_generation_prompt({**_BASE, "mart_signals": _MARCUS_WK4})
    assert "FEED FOCUS" in p
    # R4 Pass C (C2) renamed the lane to its RESOLVED TAGS. `tailored` -> {classic} and `refined` ->
    # {classic, minimalist} (B2's vocabulary), so his pivot still reaches the prompt — through the
    # tags it resolves to rather than through his wording. The Pass G regression this test exists
    # for is that a FEED FOCUS line EXISTS at all, and it still does.
    assert "classic" in p and "minimalist" in p  # the lane he actually asked for, resolved
    assert "tightly" in p.lower()  # 2 toward + 1 away = 3 signals -> full intensity
    assert "and you MUST include a MIX, not only gaps:" not in p  # exploratory line replaced


def test_marcus_wk4_still_holds_the_away_side():
    """The away half already worked. Widening the toward side must not disturb it."""
    p = build_generation_prompt({**_BASE, "mart_signals": _MARCUS_WK4})
    assert "KEEP DIALING DOWN" in p and "rugged workwear" in p


# --------------------------------------------------------------------------- #
# the classifier — the three classes that must NOT start counting
# --------------------------------------------------------------------------- #


def test_classifier_assigns_the_four_classes():
    got = classify_directions(
        _sig(toward=["old-money", "earth tones", "Rogue Territory", "well-made", "running shoes"])
    )
    assert got["old-money"]["class"] == "tag"
    assert got["old-money"]["tags"] == ["classic", "prep"]
    assert got["earth tones"]["class"] == "color"
    assert got["Rogue Territory"]["class"] == "brand"
    assert got["Rogue Territory"]["brand_slug"] == "rogue_territory"
    # `tailored` was the original example here and B2 turned it into a `tag`. The CLASS is what this
    # test is for, so it takes a term that still lands in it.
    assert got["well-made"]["class"] == "unresolved"  # BGX: was "elevated basics", which resolves now
    assert got["running shoes"]["class"] == "unresolved"
    # R5 Pass C 22b: `unresolved` no longer implies counted. Both terms above resolve to nothing;
    # only `running shoes` names a slot to steer, so only it survives into the count.
    assert [t for t, r in got.items() if r["counted"]] == ["old-money", "running shoes"]


def test_colour_term_still_does_not_advance_the_threshold():
    """CD #223: colour is an orthogonal axis with its own channel (`_color_guidance`). A naive
    'stop filtering' would make old-money + earth tones read as two style signals."""
    p = build_generation_prompt({**_BASE, "mart_signals": _sig(toward=["old-money", "earth tones"])})
    assert "FEED FOCUS" not in p


def test_brand_term_still_does_not_advance_the_threshold():
    """A brand is not a lane — `mart._score_targets` already routes it to a brand score."""
    p = build_generation_prompt({**_BASE, "mart_signals": _sig(toward=["old-money", "Rogue Territory"])})
    assert "FEED FOCUS" not in p


def test_two_unresolved_terms_alone_are_enough():
    """No tag anywhere in the ledger, and the user has still clearly shaped a direction.

    R5 Pass C 22b re-points this at ROUTED terms and changes what it asserts is in the prompt. The
    threshold behaviour is Pass G's and is unchanged — two counted signals still narrow. What moved
    is the CHANNEL: the terms arrive named against the slot each one asked for, not smeared into a
    lane sentence telling the model to stay inside them."""
    p = build_generation_prompt({**_BASE, "mart_signals": _sig(toward=_ROUTED_UNRESOLVED)})
    assert "HE ASKED FOR THESE SPECIFICALLY" in p
    assert "sneakers: running shoes" in p and "boots: chelsea boots" in p


def test_two_UNROUTED_terms_are_not_enough(caplog):
    """The other side of the split, and the reason it is not merely cosmetic: a term that
    contributes no direction must not push the count past `_NARROW_AT`, or the feed narrows on a
    lane it has nothing to narrow toward."""
    p = build_generation_prompt({**_BASE, "mart_signals": _sig(toward=_UNROUTED)})
    assert "FEED FOCUS" not in p and "HE ASKED FOR THESE" not in p
    assert "and you MUST include a MIX, not only gaps:" in p


def test_resolved_only_behaviour_is_unchanged():
    """The pre-Pass-G path, pinned: one tag toward + one tag away still narrows at 'noticeably'."""
    p = build_generation_prompt({**_BASE, "mart_signals": _sig(toward=["old-money"], away=["streetwear"])})
    assert "FEED FOCUS" in p and "classic" in p and "prep" in p  # C2: named by resolved tags
    assert "KEEP DIALING DOWN" in p and "streetwear" in p
    assert "noticeably" in p.lower()


def test_classifier_dedupes_and_strips():
    got = classify_directions(_sig(toward=["  tailored  ", "tailored", ""]))
    assert list(got) == ["tailored"]


# --------------------------------------------------------------------------- #
# the prompt boundary — unvalidated language is the accepted cost, unbounded length is not
# --------------------------------------------------------------------------- #


def test_lane_string_is_bounded_in_both_length_and_count():
    """`mart._clean_term` bounds a term on the way into the LEDGER, but it only runs inside
    `Mart._bump` — a hand-authored profile dict (this test, the harness, mart_variance_probe)
    never passes through it, and reaches the prompt directly.

    R5 Pass C 22b: the LANE no longer carries raw user text at all, so the bypass moved with the
    text — onto the per-slot request line, which does. Re-pointed there, and it earned its keep: the
    request line shipped unbounded until this test failed on it. The bound and its reason are
    unchanged — an unbounded list of unbounded strings interpolated into a prompt is a different
    failure from an unhelpful one.
    """
    sig = _sig(
        toward=[
            "sneakers " + "x" * 500,
            "boots " + "a" * 500,
            "denim " + "b" * 500,
            "tees " + "c" * 500,
            "shorts " + "d" * 500,
            "chinos " + "e" * 500,
        ]
    )
    p = build_generation_prompt({**_BASE, "mart_signals": sig})
    assert "HE ASKED FOR THESE SPECIFICALLY" in p
    assert "x" * (_LANE_MAX_CHARS - len("sneakers ")) in p
    assert "x" * (_LANE_MAX_CHARS + 1) not in p  # truncated, not passed through
    assert "e" * (_LANE_MAX_CHARS - len("chinos ")) not in p  # the 6th slot never renders


def test_the_away_list_is_bounded_too():
    """Same writer bypass, same guard — the away line interpolates user text as well. The term has
    to lead with a real tag word to survive the away filter, so assert on the rendered LENGTH."""
    away = "streetwear " + "z" * 500
    p = build_generation_prompt({**_BASE, "mart_signals": _sig(toward=["old-money"], away=[away])})
    rendered = p.split("creep back as the feed evolves): ", 1)[1].split(".\n", 1)[0]
    assert rendered == away[:_LANE_MAX_CHARS]
    assert len(rendered) == _LANE_MAX_CHARS


def test_the_count_is_over_the_full_list_not_the_rendered_one():
    """A user with more signals than fit in the sentence is still at full intensity.

    R5 Pass C 22b: `polished`/`structured`/`considered`/`elevated` are UNROUTED and no longer count,
    so the fixture takes six terms that do — four tags plus two routed garment asks."""
    sig = _sig(toward=["tailored", "refined", "old-money", "streetwear", "running shoes", "chelsea boots"])
    p = build_generation_prompt({**_BASE, "mart_signals": sig})
    assert "tightly" in p.lower()  # 6 counted, not the 4 rendered


def test_lane_max_chars_agrees_with_the_ledger_bound():
    """Pinned rather than imported, so the duplicate cannot drift silently — same treatment (and
    same reason) as engine._SCORE_DROP_AT vs mart.SCORE_DROP_AT."""
    from services.mart.harness.mart import TERM_MAX_LEN

    assert _LANE_MAX_CHARS == TERM_MAX_LEN


def test_prompt_stays_pure_with_unresolved_terms_present():
    sig = {**_BASE, "mart_signals": _MARCUS_WK4}
    assert build_generation_prompt(sig) == build_generation_prompt(sig)  # cache-key safe


# --------------------------------------------------------------------------- #
# the instrument
# --------------------------------------------------------------------------- #


def _run_generate(profile, trace=None):
    return asyncio.run(generate_needs(profile, completer=_fake("[]"), graph=_EmptyGraph(), trace=trace))


def test_trace_records_every_term_and_the_narrowing_decision():
    trace: dict = {}
    _run_generate({**_BASE, "mart_signals": _UNRESOLVED_WK4}, trace=trace)
    tr = trace["taste_resolution"]
    assert tr["n_toward"] == 2 and tr["n_unresolved"] == 2
    assert tr["counted_signals"] == 3 and tr["narrowed"] is True and tr["intensity"] == "tightly"
    # R5 Pass F (F0a) adds `route` / `route_categories`. Kept as an EXACT-EQUALITY assertion rather
    # than relaxed to key-by-key: this row is the trace contract, it rides into `users.mart_state`,
    # and a test that stops noticing new keys stops being the thing that made F0's lossy copy
    # visible in the first place. "running shoes" routes via the `shoe` family bridge to sneakers.
    assert tr["terms"]["running shoes"] == {
        "class": "unresolved",
        "tags": [],
        "brand_slug": "",
        "counted": True,
        "in_lane": True,
        "route": "slot",
        "route_categories": ["sneakers"],
    }


def test_the_trace_still_records_marcus_wk4_now_that_it_resolves():
    """The same drop after B2. It narrows identically — 3 counted, tightly — which is the point:
    Pass G made an unresolved term COUNT, and B2 additionally made these two STEER. The narrowing
    half must not have regressed while the resolution half improved."""
    trace: dict = {}
    _run_generate({**_BASE, "mart_signals": _MARCUS_WK4}, trace=trace)
    tr = trace["taste_resolution"]
    assert tr["n_toward"] == 2 and tr["n_unresolved"] == 0
    assert tr["counted_signals"] == 3 and tr["narrowed"] is True and tr["intensity"] == "tightly"
    assert tr["terms"]["tailored"]["class"] == "tag" and tr["terms"]["tailored"]["counted"] is True


def test_unresolved_positive_warns_even_without_a_trace(caplog):
    """The log is the half that reaches production, where nobody holds a trace dict."""
    with caplog.at_level(logging.WARNING, logger="services.mart.harness.need_generator"):
        _run_generate({**_BASE, "mart_signals": _UNRESOLVED_WK4})
    warned = [rec.getMessage() for rec in caplog.records if "resolves to no taste tag" in rec.getMessage()]
    assert len(warned) == 2
    assert any("running shoes" in m for m in warned) and any("chelsea boots" in m for m in warned)


def test_a_resolved_positive_does_not_warn(caplog):
    with caplog.at_level(logging.WARNING, logger="services.mart.harness.need_generator"):
        _run_generate({**_BASE, "mart_signals": _sig(toward=["old-money"], away=["streetwear"])})
    assert not [r for r in caplog.records if "resolves to no taste tag" in r.getMessage()]


def test_trace_is_absent_without_toward_terms():
    """PRESENT-ONLY. This dict rides `blend` into `Mart.feed`, and `ledger["feed"]` is what prod
    persists to `users.mart_state` — a signal-less profile must produce a byte-identical blob."""
    trace: dict = {}
    _run_generate(dict(_BASE), trace=trace)
    assert trace == {}
    trace2: dict = {}
    _run_generate({**_BASE, "mart_signals": _sig(away=["streetwear"])}, trace=trace2)
    assert trace2 == {}  # away-only is not a positive-resolution event


def test_generate_needs_without_a_trace_is_unchanged():
    """`trace` is optional and additive — the `query_local_products(trace=...)` contract."""
    assert _run_generate({**_BASE, "mart_signals": _MARCUS_WK4}) == []


# --------------------------------------------------------------------------- #
# the render
# --------------------------------------------------------------------------- #


def test_report_line_names_the_unresolved_terms_and_the_narrowing():
    """R5 Pass F (F0a) CHANGED WHAT THIS ASSERTS, and the change is the point. Both terms route to
    a garment slot, and the line used to print ✗ UNRESOLVED over them — the same string it printed
    over a term that reached nothing. It now names the slot. The narrowing half is untouched, which
    is what keeps this a rendering change rather than a behaviour one."""
    from mart_mcp.server import _toward_resolution_line

    trace: dict = {}
    _run_generate({**_BASE, "mart_signals": _UNRESOLVED_WK4}, trace=trace)
    line = _toward_resolution_line({"taste_resolution": trace["taste_resolution"]})
    assert "running shoes → slot sneakers (in lane)" in line
    assert "chelsea boots → slot boots (in lane)" in line
    assert "UNRESOLVED" not in line
    assert "3 counted, narrowed tightly" in line
    assert line.startswith(" · <span class='tasteres'>")


def test_report_line_shows_a_resolved_term_as_resolved():
    """The other half of the same instrument, and the one B2 turned live for Marcus. The report used
    to render his pivot as two ✗ UNRESOLVED terms; it now names what they resolved TO, which is what
    a reviewer needs in order to tell a vocabulary miss from a working steer."""
    from mart_mcp.server import _toward_resolution_line

    trace: dict = {}
    _run_generate({**_BASE, "mart_signals": _MARCUS_WK4}, trace=trace)
    line = _toward_resolution_line({"taste_resolution": trace["taste_resolution"]})
    assert "tailored ✓ classic" in line and "refined ✓ classic,minimalist" in line
    assert "UNRESOLVED" not in line
    assert "3 counted, narrowed tightly" in line


def test_report_line_calls_out_a_feed_that_did_NOT_narrow():
    """The Problem 3 failure, on the face of the report: signals present, threshold not reached."""
    from mart_mcp.server import _toward_resolution_line

    trace: dict = {}
    _run_generate({**_BASE, "mart_signals": _sig(toward=["earth tones"])}, trace=trace)
    line = _toward_resolution_line({"taste_resolution": trace["taste_resolution"]})
    assert "earth tones → colour" in line and "NOT narrowed" in line


def test_report_line_is_empty_without_a_trace():
    from mart_mcp.server import _toward_resolution_line

    assert _toward_resolution_line({}) == ""


def test_lane_max_terms_is_what_in_lane_reports():
    """`in_lane` must mean 'rendered in the prompt', not 'counted' — otherwise the report claims a
    term steered a lane it was truncated out of."""
    trace: dict = {}
    # R5 Pass C 22b: unrouted terms no longer count, so the over-cap fixture takes five that do.
    sig = _sig(toward=["tailored", "refined", "old-money", "streetwear", "running shoes"])
    _run_generate({**_BASE, "mart_signals": sig}, trace=trace)
    in_lane = [t for t, r in trace["taste_resolution"]["terms"].items() if r["in_lane"]]
    assert len(in_lane) == _LANE_MAX_TERMS
    assert "running shoes" not in in_lane
