"""Unit tests for the Mart surface object + the mart_surface tool (CD #200).

The mart is FEEDBACK-ONLY (no ask). Four signals under test:
  - apply_feedback(text)            -> typed taste nudge (broad compounds; specific = hard), regen
  - apply_signal("positive", ref)   -> affinity + Saved Collection, regen
  - apply_signal("negative", ref)   -> taste rejection, regen
  - apply_signal("interest", ref)   -> weak aggregate, NO regen
Plus: saved-collection persistence, the snapshot()/load_state contract (the app seam),
card resolution (look-as-unit), and the mart_surface MCP tool.

All offline + deterministic: fake feedback completer, fake need completer, fake search_fn,
with_taste off — no LLM, no SerpAPI. Mirrors test_feed_blend's seams.

Run:  cd backend && pytest tests/test_mart_surface.py -q
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.mart.harness.mart import (
    INTEREST_THRESHOLD,
    PROMOTE_THRESHOLD,
    TERM_MAX_LEN,
    W_SOFT,
    Feedback,
    Mart,
    build_feedback_prompt,
    classify_feedback,
    feed_delta,
)

# --------------------------------------------------------------------------- #
# fakes
# --------------------------------------------------------------------------- #


def _const(content: str):
    async def fn(prompt: str) -> str:
        return content

    return fn


def _raw(title, source="brand.com", price="$80.00"):
    return {
        "product_id": title,
        "title": title,
        "brand": title.split()[0],
        "price": price,
        "currency": "USD",
        "image_url": "",
        "product_url": f"https://{source}/{title}",
        "source": source,
        "extensions": [],
    }


def _query_search(query, brands, max_results, start, max_price=None):
    # A few candidates per need so L1 rotation (CD #229) has somewhere to go when the top pick is
    # in the no-repeat window — real SerpAPI returns many. Each variant keeps the query in its
    # title (so substring refs still resolve) but has a distinct source -> a distinct product id.
    cands = [
        _raw(f"{query} item", source="brand-a.com"),
        _raw(f"{query} alt", source="brand-b.com"),
        _raw(f"{query} pick", source="brand-c.com"),
    ]
    start = start or 0
    return cands[start : start + max_results] if max_results else cands[start:]


_NEEDS = json.dumps(
    [
        {"category": "sneakers", "query": "white sneakers", "intent": "open", "origin": "gap", "rationale": "x"},
        {"category": "outerwear", "query": "field jacket", "intent": "open", "origin": "affinity", "rationale": "x"},
        {"category": "knitwear", "query": "wool sweater", "intent": "open", "origin": "enhancement", "rationale": "x"},
    ]
)


def _profile_aware_needs():
    """Standard needs, but once the user leans toward old-money the belt becomes loafers —
    so a feedback regen produces a VISIBLE delta."""

    async def _fn(p: str) -> str:
        jacket = {"category": "outerwear", "query": "field jacket", "intent": "open", "origin": "gap", "rationale": "x"}
        belt = {
            "category": "accessories",
            "query": "leather belt",
            "intent": "open",
            "origin": "affinity",
            "rationale": "x",
        }
        loafers = {
            "category": "boots",
            "query": "penny loafers",
            "intent": "open",
            "origin": "affinity",
            "rationale": "x",
        }
        third = loafers if "old-money" in p else belt
        return json.dumps([jacket, third])

    return _fn


_PROFILE = {
    "gender": "men",
    "taste_identity": "rugged-casual menswear",
    "preferences": ["earthy tones"],
    "rejections": ["flashy"],
    "owns": ["denim jacket"],
}


def _mart(*, feedback_completer=None, need_completer=None, **kw):
    return Mart(
        dict(_PROFILE),
        looks=[],
        config="raw_serpapi",
        with_taste=False,
        grade_looks=False,
        resolve_links=False,
        use_vision=False,
        standalone_count=3,
        search_fn=_query_search,
        need_completer=need_completer or _const(_NEEDS),
        feedback_completer=feedback_completer or _const(json.dumps({})),
        **kw,
    )


# --------------------------------------------------------------------------- #
# feedback classifier
# --------------------------------------------------------------------------- #


def test_classify_feedback_extracts_leans_and_targets():
    async def go():
        fb = await classify_feedback(
            "less streetwear, more old money",
            completer=_const(json.dumps({"toward": ["old-money"], "away": ["streetwear"]})),
        )
        assert (fb.toward, fb.away) == (["old-money"], ["streetwear"])
        sp = await classify_feedback(
            "I don't like that jacket", completer=_const(json.dumps({"target_negative": ["jacket"]}))
        )
        assert sp.target_negative == ["jacket"]

    asyncio.run(go())


def test_classify_feedback_bad_json_is_noop():
    fb = asyncio.run(classify_feedback("???", completer=_const("not json")))
    assert fb.toward == [] and fb.away == [] and fb.target_negative == []


def test_classify_feedback_parses_fence_and_array():
    async def go():
        fenced = await classify_feedback("x", completer=_const('```json\n{"away": ["logos"]}\n```'))
        arr = await classify_feedback("x", completer=_const('[{"toward": ["earth tones"]}]'))
        return fenced, arr

    fenced, arr = asyncio.run(go())
    assert fenced.away == ["logos"]
    assert arr.toward == ["earth tones"]


def test_feedback_prompt_includes_feed_brands():
    assert "Filson" in build_feedback_prompt("don't like that", feed_brands=["Filson"])


# --------------------------------------------------------------------------- #
# state projection (the conservative nudge)
# --------------------------------------------------------------------------- #


def test_effective_profile_soft_then_promote():
    """R3 validation (CD board id 23 item 1b): the SUBJECT is unchanged — a dial-down renders as
    "less X" and an elimination as a rejection — but the trigger is no longer a repetition COUNT.
    A count could not tell -3 from -10, so two soft dial-downs told this prompt the user had
    rejected a lane the gate was only demoting. The band is what promotes now."""
    m = _mart()
    m.away["streetwear"] = 1
    eff = m.effective_profile()
    assert "less streetwear" in eff["preferences"] and "streetwear" not in eff["rejections"]

    m.away["streetwear"] = PROMOTE_THRESHOLD  # saying it twice is NOT saying "never"
    eff = m.effective_profile()
    assert "less streetwear" in eff["preferences"] and "streetwear" not in eff["rejections"]

    m.eliminated.append("streetwear")  # "no more streetwear" — the eliminate band
    eff = m.effective_profile()
    assert "streetwear" in eff["rejections"] and "less streetwear" not in eff["preferences"]


def test_effective_profile_toward_and_hard_rejection():
    m = _mart()
    m.toward["old-money"] = 1
    m.hard_rejections.append("Nike")
    eff = m.effective_profile()
    assert "old-money" in eff["preferences"]
    assert "Nike" in eff["rejections"]


def test_effective_profile_interest_needs_threshold():
    m = _mart()
    m.interest["loafers"] = 1
    assert "loafers" not in m.effective_profile()["preferences"]
    m.interest["loafers"] = INTEREST_THRESHOLD
    assert "loafers" in m.effective_profile()["preferences"]


def test_base_profile_never_mutated():
    m = _mart()
    m.toward["x"] = 3
    m.hard_rejections.append("y")
    m.effective_profile()
    assert m.profile["preferences"] == ["earthy tones"]
    assert m.profile["rejections"] == ["flashy"]


# --------------------------------------------------------------------------- #
# feed_delta
# --------------------------------------------------------------------------- #


def test_feed_delta_counts():
    v0 = {"feed": [{"type": "item", "title": "A", "source": "x"}, {"type": "item", "title": "B", "source": "x"}]}
    v1 = {"feed": [{"type": "item", "title": "A", "source": "x"}, {"type": "item", "title": "C", "source": "x"}]}
    d = feed_delta(v0, v1)
    assert (d["kept"], d["new"], d["dropped"]) == (1, 1, 1)
    assert d["new_items"] == [["item", "c", "x"]] and d["dropped_items"] == [["item", "b", "x"]]


# --------------------------------------------------------------------------- #
# signal 1 — typed feedback
# --------------------------------------------------------------------------- #


def test_feedback_reshapes_and_regens_with_delta():
    m = _mart(
        feedback_completer=_const(json.dumps({"toward": ["old-money"], "away": ["streetwear"]})),
        need_completer=_profile_aware_needs(),
    )

    turn = asyncio.run(m.apply_feedback("less streetwear, more old money"))
    assert turn["kind"] == "feedback" and turn["regenerated"] is True
    assert m.toward["old-money"] == 1 and m.away["streetwear"] == 1
    new = " ".join(k[1] for k in turn["delta"]["new_items"])
    drop = " ".join(k[1] for k in turn["delta"]["dropped_items"])
    assert "penny loafers" in new and "leather belt" in drop
    assert "old-money" in turn["reply"]


def test_feedback_specific_dislike_is_hard_rejection():
    # A SPECIFIC item/attribute (not a whole brand) stays a terminal hard rejection (CD #229 D3
    # keeps brand-negatives soft — those route to `away` via the classifier prompt).
    m = _mart(feedback_completer=_const(json.dumps({"target_negative": ["no logos"]})))
    asyncio.run(m.apply_feedback("no logos please"))
    assert "no logos" in m.hard_rejections
    assert "no logos" in m.effective_profile()["rejections"]


def test_feedback_prompt_routes_brand_negative_to_away_not_target_negative():
    # CD #229 D3: explicit brand-negative language is the SOLE brand-demote trigger, and the prompt
    # sends it to `away` rather than the `target_negative` bucket (which is for a specific ITEM or
    # attribute). That half is unchanged and is what this pins.
    #
    # The other half of this test — that such language is SOFT — was superseded by R3 Pass E and
    # Marcus's ruling (board id 8). "stop showing me Nike" and "less Nike" produced byte-identical
    # state, which is precisely the defect the magnitude ladder exists to fix; absolute language now
    # earns the elimination weight. Asserting on the ROUTING rather than on a literal phrase from
    # one revision of the prompt, so a reworded prompt that keeps the contract still passes.
    p = build_feedback_prompt("x")
    assert "stop showing me Nike" in p
    assert "target_negative" in p and "NOT a whole brand" in p


def test_repeated_feedback_compounds_the_magnitude_without_becoming_an_avoid():
    """R3 validation (CD board id 23 item 1). This asserted "two = promoted" until Marcus ruled
    that "less" must not become "none" by repetition — and board id 21 proved a DUPLICATE TOOL CALL
    can supply the second "less" on its own, so any count a double-send can reach produces phantom
    eliminations. Repetition still compounds; what it no longer does is cross the door.

    The two messages differ deliberately: identical back-to-back text is now caught by the item-3
    duplicate guard, which is a different mechanism and has its own tests.
    """
    m = _mart(feedback_completer=_const(json.dumps({"away": ["streetwear"]})))

    async def go():
        await m.apply_feedback("less streetwear")
        eff1 = m.effective_profile()
        await m.apply_feedback("really, less streetwear")
        return eff1, m.effective_profile()

    eff1, eff2 = asyncio.run(go())
    assert "less streetwear" in eff1["preferences"]  # one = soft
    assert "less streetwear" in eff2["preferences"]  # two = still a dial-down, louder
    assert "streetwear" not in eff2["rejections"]
    assert m.away["streetwear"] == 2, "the count still records that they said it twice"
    assert m.score_for("tag", "streetwear") == -2 * W_SOFT, "and the magnitude still compounds"


def test_regen_now_false_marks_dirty_without_rebuild():
    m = _mart(feedback_completer=_const(json.dumps({"away": ["streetwear"]})))

    async def go():
        await m.ensure_feed()
        before = m.feed
        turn = await m.apply_feedback("less streetwear", regen_now=False)
        return turn, before

    turn, before = asyncio.run(go())
    assert turn["regenerated"] is False and m.dirty is True
    assert m.feed is before and "delta" not in turn


# --------------------------------------------------------------------------- #
# signals 2-4 — explicit positive / negative / implicit interest
# --------------------------------------------------------------------------- #


def _a_real_card(m) -> str:
    """The title of a card actually IN the feed.

    These tests used to hardcode "white sneakers". That silently became an UNMATCHED ref
    whenever the Shopify local-index flags were on, because the local index displaces the
    fixture card — and the assertions then failed for a reason that had nothing to do with what
    they were testing. Worse, it hid the real defect for two board rounds: the positive path was
    answering "Saved — more X like this" over an empty shelf (board #6 P1(b)), and that was
    written off as flag noise. Resolving the ref from the live feed makes these tests
    config-independent and keeps them pointed at the contract they actually assert.
    """
    return next(e["title"] for e in m.feed["feed"] if e.get("type") != "look")


def test_positive_adds_affinity_saves_and_accumulates():
    # CD #207 P0-B: a gesture ACCUMULATES — state (affinity + saved) lands immediately, but
    # the feed does NOT regen per-tap (the drop folds signals in later).
    m = _mart()

    async def go():
        await m.ensure_feed()
        ref = _a_real_card(m)
        return await m.apply_signal("positive", ref), ref

    turn, ref = asyncio.run(go())
    assert turn["kind"] == "positive" and turn["regenerated"] is False
    assert len(m.saved_collection) == 1
    assert m.saved_collection[0]["title"] == ref  # the card tapped is the card saved
    assert m.toward  # affinity strengthened on the card's brand
    assert m.dirty is True  # marked for the next drop


# --------------------------------------------------------------------------- #
# board #6 P1 — ledger write guard (A2.1) + read-time sanitizer (A2.2)
# --------------------------------------------------------------------------- #

# The shape observed in the Richard run: HTML entity + truncation, straight off a card string.
_DIRTY_REF = "Levi&#39;s 501 Original Fit Jeans - Medium Stonewash - 32x3"
# A REAL look palette from the sim logs, 54 chars. The length bound must clear it — 27 of the 27
# over-40-char ledger keys on disk were this one legitimate string, so a round bound at 40 would
# mangle taste terms rather than pollution, and a truncated palette still looks plausible.
_REAL_PALETTE = "earthy / muted / warm — rust, faded olive, ecru, amber"


def test_typed_feedback_terms_are_entity_decoded_and_bounded():
    m = _mart(feedback_completer=_const(json.dumps({"toward": [_DIRTY_REF], "away": ["  less   flashy \n"]})))
    asyncio.run(m.apply_feedback("whatever"))
    (toward_key,) = m.toward
    assert "&#39;" not in toward_key and "Levi's" in toward_key  # decoded, not stored raw
    assert len(toward_key) <= TERM_MAX_LEN
    assert "less flashy" in m.away  # whitespace collapsed, not a distinct key


def test_the_length_bound_clears_a_real_look_palette():
    m = _mart(feedback_completer=_const(json.dumps({"toward": [_REAL_PALETTE]})))
    asyncio.run(m.apply_feedback("whatever"))
    assert _REAL_PALETTE in m.toward  # untouched — the bound protects terms, it doesn't trim them
    assert len(_REAL_PALETTE) > 40  # the naive bound would have cut it


def test_a_term_that_normalizes_to_empty_is_skipped_not_stored_blank():
    m = _mart(feedback_completer=_const(json.dumps({"toward": ["   "], "away": ["&#32;"]})))
    asyncio.run(m.apply_feedback("whatever"))
    assert m.toward == {} and m.away == {}  # no blank keys — a "" key matches everything downstream


def test_load_state_sanitizes_a_ledger_written_before_the_guard():
    # A2.2: the guard is useless on the write path alone — rows persisted before it shipped keep
    # feeding the rerank while LOOKING fixed. load_state is also an external-input boundary.
    m = _mart()
    m.load_state(
        {
            "toward": {"Levi&#39;s 501": 3},
            "away": {"  streetwear  ": 1},
            "hard_rejections": ["Nike&amp;Co", "nike&amp;co", "  "],
            "interest": {"x" * (TERM_MAX_LEN + 40): 2},
        }
    )
    assert m.toward == {"Levi's 501": 3}  # decoded, count preserved
    assert m.away == {"streetwear": 1}
    assert m.hard_rejections == ["Nike&Co"]  # decoded, case-dedup, blank dropped
    assert all(len(k) <= TERM_MAX_LEN for k in m.interest)


def test_load_state_sums_counts_when_two_keys_normalize_to_one():
    # An escaped and an unescaped copy of the same term must COMPOUND, not last-write-wins.
    # Dropping one would silently lower a term that had already earned its weight.
    m = _mart()
    m.load_state({"away": {"Levi&#39;s": 1, "Levi's": 1}})
    assert m.away == {"Levi's": 2}
    # R3 validation (item 1b): the summed COUNT no longer promotes — the recorded band does. The
    # normalizer is the subject here, so what is pinned is that both copies fold onto one key and
    # that the folded key is the one the promotion door reads.
    assert m.state_view()["rejected"] == []
    m.eliminated.append("Levi's")
    assert m.state_view()["rejected"] == ["Levi's"], "the folded key is the one that promotes"


# --------------------------------------------------------------------------- #
# board #12 — report wiring: one run document, no silent overwrites (B2/B3)
# --------------------------------------------------------------------------- #


def test_report_filenames_do_not_collide_within_one_second(tmp_path, monkeypatch):
    # Filenames are stamped at SECOND resolution. Three offline drops landed three writes on ONE
    # name and destroyed the first two; a live run only escaped it because SerpAPI is slower than
    # a second. Same evidence loss as Problem 18, worse on the path the simulator runs on.
    import mart_mcp.server as server

    monkeypatch.setattr(server, "_BACKEND", tmp_path / "backend")
    paths = {server._write_blend_report([{"profile": {}}], "dev") for _ in range(3)}
    assert len(paths) == 3


def test_three_drops_produce_ONE_run_document_named_for_the_persona(tmp_path, monkeypatch):
    # CD's exact validation scenario (board #12): three weekly drops with report=True used to
    # write three indistinguishable feed_report_blend_inline_<ts>.html files — the failure that
    # made Richard's Phase 1 run unrecoverable, still live on the primary tool path.
    import mart_mcp.server as server

    monkeypatch.setattr(server, "_BACKEND", tmp_path / "backend")
    mart = _seed_tool_session(server, "dev")
    server._MART_RUNS.pop(server._session_key("dev", None, "cold", "eura_mart_looks"), None)

    async def go():
        await mart.ensure_feed()
        out1 = await server.mart_surface(signal="positive", card=_a_real_card(mart), persona_id="dev", report=True)
        out2 = await server.mart_surface(regen=True, persona_id="dev", report=True)
        out3 = await server.mart_surface(regen=True, persona_id="dev", report=True)
        return out1, out2, out3

    o1, o2, o3 = asyncio.run(go())
    assert o1["report_path"] == o2["report_path"] == o3["report_path"]  # ONE document
    # A WEEK IS A DROP. The gesture before the first drop is a PROVISIONAL week that the drop
    # replaces — two drops after it must read as 2 weeks, not 3, or a 3-drop slice renders as 4.
    assert (o1["run_weeks"], o2["run_weeks"], o3["run_weeks"]) == (1, 1, 2)
    path = Path(o3["report_path"])
    assert path.name.startswith("feed_report_run_dev_")  # findable by WHO, not just when
    body = path.read_text(encoding="utf-8")
    for w in (1, 2):
        assert f"week {w}" in body
    assert "week 3" not in body  # the gesture did not manufacture a week


def test_two_runs_in_the_same_second_get_different_ids():
    """A run document overwrites in place by design, addressed by run_id. So if two runs
    started inside one second shared an id, the second silently took over the first's
    document and the reports merged — Problem 18's evidence loss in different clothes.

    Forces the collision rather than hoping for it: freezes the clock so both calls land
    on the identical second, which is what made test_reset_starts_a_new_run_document
    flake in CI with `assert 'X' != 'X'` on two identical paths.
    """
    import datetime as real_datetime

    import mart_mcp.server as server

    frozen = real_datetime.datetime(2026, 8, 20, 20, 10, 57)

    class _FrozenDatetime(real_datetime.datetime):
        @classmethod
        def now(cls, tz=None):
            return frozen

    import unittest.mock as mock

    with mock.patch.object(real_datetime, "datetime", _FrozenDatetime):
        server._LAST_RUN_STAMP["stamp"] = ""
        server._LAST_RUN_STAMP["n"] = 1
        stamps = [server._run_stamp() for _ in range(4)]

    assert stamps[0] == "20260820-201057", "the readable single-run case must not change"
    assert len(set(stamps)) == 4, f"same-second runs collided: {stamps}"


def test_reset_starts_a_new_run_document_instead_of_appending_to_the_old_one(tmp_path, monkeypatch):
    # _MART_RUNS is keyed like _MART_SESSIONS and must be cleared by the same reset. If it is
    # not, a fresh run's week 1 lands in the PREVIOUS run's document — the two runs silently
    # merge into one file and the report is unreadable in exactly the way P18 exists to fix.
    import mart_mcp.server as server

    monkeypatch.setattr(server, "_BACKEND", tmp_path / "backend")
    key = server._session_key("dev", None, "cold", "eura_mart_looks")
    server._MART_RUNS.pop(key, None)

    # Stub need generation at the MODULE seam, not via the session registry.
    #
    # The `reset=True` call below deliberately drops the session and REBUILDS, so a Mart seeded in
    # the registry cannot survive it — the rebuild uses live seams by construction. That reached
    # Anthropic for a feed this test never asserts on: green locally on a real key, 401 in CI. The
    # assertion is about run-document bookkeeping, so no model call belongs anywhere in it.
    import services.mart.harness.looks_grader as looks_grader
    import services.mart.harness.need_generator as needgen

    async def _needs(_prompt):
        return json.dumps(
            [{"category": "outerwear", "query": "field jacket", "intent": "open", "origin": "gap", "rationale": "r"}]
        )

    async def _judge(_prompt):
        return json.dumps({"score": 0.8, "reasoning": "stub"})

    monkeypatch.setattr(needgen, "_default_completer", _needs)
    # The looks grader is the one that actually reached Anthropic here — `grade_looks` defaults
    # to True on mart_surface, so a regen judges every resolved look. Both seams are stubbed so
    # the path is exercised end to end without a model call.
    monkeypatch.setattr(looks_grader, "_default_completer", _judge)

    async def go():
        _seed_tool_session(server, "dev")
        first = await server.mart_surface(regen=True, persona_id="dev", report=True)
        await server.mart_surface(persona_id="dev", reset=True)
        # Re-seed IMMEDIATELY after the reset, before any call that could build a feed.
        #
        # The reset drops the session, and the next mart_surface with no feedback/signal builds
        # and returns the current feed — with a LIVE Mart, because the fake went with the session.
        # That reached need generation and hit Anthropic: green locally on a real key, 401 in CI
        # where the key is a placeholder. The re-seed was already here but sat one line too late.
        _seed_tool_session(server, "dev")
        second = await server.mart_surface(regen=True, persona_id="dev", report=True)
        return first, second

    first, second = asyncio.run(go())
    assert first["report_path"] != second["report_path"]  # a NEW document
    assert second["run_weeks"] == 1  # counting from one, not continuing the old run


def test_a_gesture_on_a_LOOK_renders_its_card_in_the_report():
    # A look reacts as a UNIT (CD #200) and is a first-class signal target, but it carries
    # look_id/name rather than title — so the signal-card renderer has to fall back to `name` or
    # every look gesture shows up in the activity panel as an unlabelled blank.
    import mart_mcp.server as server

    m = _mart()
    m.feed = {
        "feed": [{"type": "look", "look_id": "lk1", "name": "Rugged Fall", "taste_lane": "rugged-casual"}],
        "size": 1,
    }

    async def go():
        await m.ensure_feed()
        m.feed = {
            "feed": [{"type": "look", "look_id": "lk1", "name": "Rugged Fall", "taste_lane": "rugged-casual"}],
            "size": 1,
        }
        return await m.apply_signal("negative", "lk1")

    turn = asyncio.run(go())
    assert turn["card"] is not None, "a look gesture must carry its card like an item gesture"
    assert "Rugged Fall" in server._signal_card_html(turn["card"])


def test_a_gesture_after_a_drop_does_not_erase_that_weeks_change_rate(tmp_path, monkeypatch):
    # Drop-then-gesture is the ORDINARY pattern: the drop lands, the user reacts to it. A gesture
    # turn carries no delta, so refreshing the week's panel used to overwrite change_rate with
    # None and drop it from the document entirely. The ratified protocol (board #12) gates
    # signal-persistence fixes on this report PLUS coherence and change_rate — so the acceptance
    # instrument was quietly losing one of its two gating metrics in normal use.
    import mart_mcp.server as server

    monkeypatch.setattr(server, "_BACKEND", tmp_path / "backend")
    mart = _seed_tool_session(server, "dev")
    key = server._session_key("dev", None, "cold", "eura_mart_looks")
    server._MART_RUNS.pop(key, None)

    async def go():
        await mart.ensure_feed()
        await server.mart_surface(regen=True, persona_id="dev", report=True)
        after_drop = server._MART_RUNS[key]["weeks"][-1]["change_rate"]
        out = await server.mart_surface(signal="negative", card=_a_real_card(mart), persona_id="dev", report=True)
        return after_drop, server._MART_RUNS[key]["weeks"][-1]["change_rate"], out

    after_drop, after_gesture, out = asyncio.run(go())
    assert after_drop is not None
    assert after_gesture == after_drop  # preserved, not blanked
    assert "change_rate" in Path(out["report_path"]).read_text(encoding="utf-8")


def test_the_run_document_is_written_from_week_one_not_only_at_the_end(tmp_path, monkeypatch):
    # The tool cannot know which drop is final — a session just stops. Writing only on a "final"
    # drop would leave an abandoned run with nothing on disk at all.
    import mart_mcp.server as server

    monkeypatch.setattr(server, "_BACKEND", tmp_path / "backend")
    mart = _seed_tool_session(server, "theo")
    server._MART_RUNS.pop(server._session_key("theo", None, "cold", "eura_mart_looks"), None)
    out = asyncio.run(server.mart_surface(regen=True, persona_id="theo", report=True))
    assert Path(out["report_path"]).exists() and out["run_weeks"] == 1
    assert "week 1" in Path(out["report_path"]).read_text(encoding="utf-8")
    assert mart is not None


def test_each_week_carries_its_own_signals_with_their_cards(tmp_path, monkeypatch):
    # P18's acceptance: every signal traceable to the product card it was applied to.
    import mart_mcp.server as server

    monkeypatch.setattr(server, "_BACKEND", tmp_path / "backend")
    mart = _seed_tool_session(server, "cole")
    server._MART_RUNS.pop(server._session_key("cole", None, "cold", "eura_mart_looks"), None)

    async def go():
        await mart.ensure_feed()
        ref = _a_real_card(mart)
        out = await server.mart_surface(signal="negative", card=ref, persona_id="cole", report=True)
        return out, ref

    out, ref = asyncio.run(go())
    body = Path(out["report_path"]).read_text(encoding="utf-8")
    assert "signal-card" in body  # the card is rendered, not just the brand label
    assert ref in body


# --------------------------------------------------------------------------- #
# board #12 — entity-encoded refs must still match (B1)
# --------------------------------------------------------------------------- #

_ABER = "Abercrombie & Fitch Premium Heavyweight"
_ABER_ENC = "Abercrombie &amp; Fitch Premium Heavyweight"


def _one_item(m, title):
    m.feed = {
        "feed": [{"type": "item", "title": title, "brand": "Abercrombie", "source": "abercrombie.com"}],
        "size": 1,
    }
    return m


def test_an_entity_encoded_ref_resolves_against_a_clean_title():
    # The reported defect: matching happened before any decoding, so an encoded ref could never
    # resolve. Post-A2.4 it no-opped honestly instead of polluting — but the gesture was lost.
    m = _one_item(_mart(), _ABER)
    assert m._resolve_card(_ABER_ENC)[2]["title"] == _ABER


def test_a_clean_ref_resolves_against_an_entity_encoded_title():
    # The half a ref-only unescape would have missed. The feed pipeline emits encoded titles —
    # that is where the Phase 1 contamination string came from — and in an app the client sends
    # back what it was rendered, so which side carries the encoding is arbitrary.
    m = _one_item(_mart(), _ABER_ENC)
    assert m._resolve_card(_ABER)[2]["title"] == _ABER_ENC


def test_encoded_on_both_sides_still_matches():
    m = _one_item(_mart(), _ABER_ENC)
    assert m._resolve_card(_ABER_ENC)[2]["title"] == _ABER_ENC


def test_an_encoded_ref_now_lands_the_gesture_end_to_end():
    m = _one_item(_mart(), _ABER)

    async def go():
        await m.ensure_feed()
        _one_item(m, _ABER)
        return await m.apply_signal("negative", _ABER_ENC)

    turn = asyncio.run(go())
    assert turn["reply"] == "Got it — I won't show that one again."
    assert m.disliked_items == [[_ABER.lower(), "abercrombie.com"]]


def test_the_match_key_never_truncates():
    # _clean_term bounds at TERM_MAX_LEN to protect the LEDGER. A MATCH key must not: two long
    # titles sharing an 80-char prefix would collapse to one key and re-introduce the P2
    # mis-target class through the back door.
    prefix = "Taylor Stitch The Long Haul Jacket in Heather Coffee Melange Selvage Denim Edition"
    assert len(prefix) > TERM_MAX_LEN
    m = _mart()
    m.feed = {
        "feed": [
            {"type": "item", "title": f"{prefix} Alpha", "brand": "Taylor Stitch", "source": "ts.com"},
            {"type": "item", "title": f"{prefix} Omega", "brand": "Taylor Stitch", "source": "ts.com"},
        ],
        "size": 2,
    }
    assert m._resolve_card(f"{prefix} Omega")[2]["title"].endswith("Omega")
    assert m._resolve_card(f"{prefix} Alpha")[2]["title"].endswith("Alpha")


def test_remove_saved_accepts_an_encoded_ref():
    m = _one_item(_mart(), _ABER)

    async def go():
        await m.ensure_feed()
        _one_item(m, _ABER)
        await m.apply_signal("positive", _ABER)

    asyncio.run(go())
    assert len(m.saved_collection) == 1
    assert m.remove_saved(_ABER_ENC) is True  # same defect, same surface


# --------------------------------------------------------------------------- #
# board #6 P18 — a signal is traceable to the card it was applied to (A2.6)
# --------------------------------------------------------------------------- #


def test_a_turn_carries_the_card_the_signal_was_applied_to():
    # The turn used to keep only `ref` — which is the item's BRAND, so the activity panel read
    # "not my style: <brand>" and every same-brand mis-target (P2) was invisible in the report.
    m = _mart()

    async def go():
        await m.ensure_feed()
        ref = _a_real_card(m)
        return await m.apply_signal("negative", ref), ref

    turn, ref = asyncio.run(go())
    assert turn["card"]["title"] == ref  # the ITEM, not just its brand
    assert m.history[-1]["card"]["title"] == ref  # and it survives into the history the report reads


def test_the_turn_card_is_a_copy_not_the_live_feed_entry():
    # The turn is serialized into snapshot(); aliasing the feed entry would balloon the blob and
    # let a later regen mutate what the report claims was shown at signal time.
    m = _mart()

    async def go():
        await m.ensure_feed()
        ref = _a_real_card(m)
        return await m.apply_signal("negative", ref)

    turn = asyncio.run(go())
    entry = next(e for e in m.feed["feed"] if e.get("type") != "look")
    assert turn["card"] is not entry
    entry["title"] = "MUTATED AFTER THE FACT"
    assert turn["card"]["title"] != "MUTATED AFTER THE FACT"


def test_an_unresolved_gesture_carries_no_card():
    m = _mart()
    turn = asyncio.run(m.apply_signal("negative", _DIRTY_REF))
    assert turn.get("card") is None


def test_the_activity_panel_renders_the_signalled_card_as_a_thumbnail():
    import mart_mcp.server as server

    html = server._signal_card_html(
        {"title": "Nautica Crew Tee", "brand": "Nautica", "price": "$45", "image_url": "https://x/y.jpg"}
    )
    assert "Nautica Crew Tee" in html and "$45" in html
    assert f"width:{server._SIGNAL_THUMB_PX}px" in html  # thumbnail, not a full-size card
    assert "data:image" not in html  # and never a second inlined data URL — that is the size blowup
    assert server._signal_card_html(None) == ""


def test_a_missing_price_renders_as_nothing_not_the_string_none():
    import mart_mcp.server as server

    html = server._signal_card_html({"title": "X", "brand": "Y"})  # locally-injected items often lack price
    assert "None" not in html


def test_the_blend_report_shows_prefers_and_avoids():
    # R2 Problem 8: _feed_report_html rendered all three taste fields; the BLEND report — the one
    # the 10-week persona runs use — showed taste_identity only.
    import mart_mcp.server as server

    html = server._blend_report_html(
        [{"profile": {"taste_identity": "workwear", "preferences": ["earth tones"], "rejections": ["logos"]}}]
    )
    assert "earth tones" in html and "logos" in html


def test_a_run_report_is_one_document_named_for_the_persona(tmp_path, monkeypatch):
    # 10 weeks used to be 11 timestamp-only files, and inline runs all collapsed to
    # feed_report_blend_inline_<ts>.html — which is why Richard's Phase 1 run was unrecoverable.
    import mart_mcp.server as server

    monkeypatch.setattr(server, "_BACKEND", tmp_path / "backend")
    weeks = [{"week": w, "change_rate": 1.5, "profile": {"taste_identity": "t"}, "items": []} for w in range(1, 11)]
    path = Path(server.write_run_report(weeks, "richard", run_id="RUN1"))
    assert path.name == "feed_report_run_richard_RUN1.html"  # findable by WHO, not only when
    body = path.read_text(encoding="utf-8")
    for w in range(1, 11):
        assert f"week {w}" in body  # all ten weeks in ONE scrollable document
    assert body.count("change_rate 1.5") == 10


# --------------------------------------------------------------------------- #
# board #6 P2 — card resolution targets the right card (A2.3)
# --------------------------------------------------------------------------- #


def _two_nautica(m):
    """The observed feed: two same-brand items, the WRONG one earlier in feed order."""
    m.feed = {
        "feed": [
            {"type": "item", "title": "Nautica Linen Deck Short", "brand": "Nautica", "source": "nautica.com"},
            {"type": "item", "title": "Nautica Crew Tee", "brand": "Nautica", "source": "nautica.com"},
        ],
        "size": 2,
    }
    return m


def test_a_partial_title_resolves_to_that_item_not_the_first_of_its_brand():
    # The reported failure: thumbs-down on the crew tee rejected the deck short. The brand token
    # is shared by both, so it can only ever identify a card by accident — the title must win.
    m = _two_nautica(_mart())
    asyncio.run(m.ensure_feed())
    _two_nautica(m)
    for ref in ("Nautica crew", "Crew Tee", "Nautica Crew Tee"):
        _kind, _terms, payload = m._resolve_card(ref)
        assert payload["title"] == "Nautica Crew Tee", f"{ref!r} mis-targeted to {payload['title']!r}"


def test_the_best_match_wins_across_the_whole_feed_not_the_first_hit():
    # Feed order must not decide. The deck short is at index 0 and still loses on a deck-short
    # ref only if the resolver ranks; on a crew ref it must lose despite being first.
    m = _two_nautica(_mart())
    asyncio.run(m.ensure_feed())
    _two_nautica(m)
    assert m._resolve_card("Linen Deck")[2]["title"] == "Nautica Linen Deck Short"
    assert m._resolve_card("Crew")[2]["title"] == "Nautica Crew Tee"


def test_mis_targeting_is_fixed_on_all_three_signals_not_just_negative():
    # _resolve_card is shared, so the bug hit positive (saved the wrong card) and interest too.
    def fresh():
        mm = _mart()
        asyncio.run(mm.ensure_feed())
        return _two_nautica(mm)

    m = fresh()
    asyncio.run(m.apply_signal("negative", "Nautica crew"))
    assert m.disliked_items == [["nautica crew tee", "nautica.com"]]

    m = fresh()
    asyncio.run(m.apply_signal("positive", "Nautica crew"))
    assert [s["title"] for s in m.saved_collection] == ["Nautica Crew Tee"]


def test_a_brand_only_ref_still_resolves_when_it_names_exactly_one_card():
    # Brand match survives as the LAST resort — removing it outright would break the forgiving pass.
    # UNAMBIGUOUS case: one Nautica card in the feed, so the brand names exactly one thing.
    m = _mart()
    asyncio.run(m.ensure_feed())
    m.feed = {
        "feed": [
            {"type": "item", "title": "Nautica Crew Tee", "brand": "Nautica", "source": "nautica.com"},
            {"type": "item", "title": "Taylor Stitch Oxford", "brand": "Taylor Stitch", "source": "ts.com"},
        ],
        "size": 2,
    }
    kind, terms, payload = m._resolve_card("Nautica")
    assert kind == "item" and terms == ["Nautica"] and payload["title"] == "Nautica Crew Tee"


def test_a_brand_ref_that_names_two_cards_resolves_to_nothing():
    """R3 Pass C (C4). This REPLACES the old assertion that a brand ref against `_two_nautica`
    resolved to an item — CD's ruling, on the 19.5 evidence.

    A bare brand scores identically against every card of that brand, so the old strictly-greater
    tie-break handed the gesture to whichever card sat first in feed order. Replaying Richard's
    10-drop arc through this resolver, that turned four "Nautica" taps into ONE tee exclusion and
    one sport-coat mis-target, while the activity panel read "not my style: Nautica" four times.
    Deterministic-looking, and a coin flip in substance. An ambiguous ref now identifies nothing."""
    m = _two_nautica(_mart())
    asyncio.run(m.ensure_feed())
    _two_nautica(m)
    kind, terms, payload = m._resolve_card("Nautica")
    assert kind == "ambiguous" and payload is None and terms == ["Nautica"]


def test_an_ambiguous_gesture_changes_no_state_and_says_which_nothing_it_was():
    m = _two_nautica(_mart())
    asyncio.run(m.ensure_feed())
    _two_nautica(m)
    was_dirty = m.dirty
    turn = asyncio.run(m.apply_signal("negative", "Nautica"))
    assert turn["unresolved"] is True and turn["ambiguous"] is True
    assert "more than one card" in turn["reply"]
    assert m.disliked_items == [] and not m.hard_rejections and not m.away  # D3: no brand-level leak
    # A no-op must not ARM the next drop either — otherwise it burns a SerpAPI pull and advances
    # the no-repeat window on the strength of nothing (the `dirties=False` contract).
    assert m.dirty is was_dirty

    # ...and the miss is distinguishable from a ref that matched no card at all.
    missing = asyncio.run(m.apply_signal("negative", "a product that is not in this feed"))
    assert missing["unresolved"] is True and "ambiguous" not in missing
    assert "couldn't find" in missing["reply"]


def test_an_identity_ref_pins_the_exact_card_even_when_the_brand_is_ambiguous():
    """The contract prod inherits: a real card tap carries identity, so it never needs matching."""
    m = _two_nautica(_mart())
    asyncio.run(m.ensure_feed())
    _two_nautica(m)
    kind, _terms, payload = m._resolve_card({"title": "Nautica Crew Tee", "source": "nautica.com"})
    assert kind == "item" and payload["title"] == "Nautica Crew Tee"
    # Entity-encoded on either side still pins it (C3's shared normalizer under C4's identity path).
    _k, _t, enc = m._resolve_card({"title": "Nautica  Crew  Tee", "source": "NAUTICA.com"})
    assert enc["title"] == "Nautica Crew Tee"


def test_negative_hard_excludes_the_item_not_the_brand():
    # CD #229 D3: a gesture on a card is an ITEM dislike -> hard-exclude the EXACT item
    # (terminal), and it NEVER touches the brand (no 'said no to one Nike tee, never Nike again').
    m = _mart()
    turn = asyncio.run(m.apply_signal("negative", "field jacket"))
    assert turn["kind"] == "negative" and turn["regenerated"] is False
    assert m.disliked_items  # the exact item is now a terminal exclude
    assert any("field jacket" in x[0] for x in m.disliked_items)
    assert not m.hard_rejections  # the brand is UNtouched
    assert not m.saved_collection
    assert m.dirty is True


# --------------------------------------------------------------------------- #
# board #6 P1 case (i) — an unmatched card writes NOTHING, on all three signals (A2.4)
# --------------------------------------------------------------------------- #


def test_case_i_unmatched_card_writes_to_no_ledger_on_any_signal():
    # The board's acceptance criterion, verbatim: a gesture on an unmatched card string produces
    # no change to toward, away, disliked or interest. An invented taste term is worse than a
    # lost gesture — it is unfalsifiable downstream AND it compounds past PROMOTE_THRESHOLD.
    for sig in ("negative", "positive", "interest"):
        m = _mart()
        turn = asyncio.run(m.apply_signal(sig, _DIRTY_REF))
        assert m.toward == {}, sig
        assert m.away == {}, sig
        assert m.interest == {}, sig
        assert m.disliked_items == [], sig
        assert m.hard_rejections == [], sig
        assert m.saved_collection == [], sig
        assert turn["unresolved"] is True, sig


def test_the_reply_distinguishes_not_found_from_wont_show_that_again():
    # Also the board's criterion. A harness/debug string, but it must not be the same sentence
    # as a real suppression or the two outcomes are indistinguishable in the activity panel.
    m = _mart()
    missing = asyncio.run(m.apply_signal("negative", _DIRTY_REF))
    found = asyncio.run(m.apply_signal("negative", "field jacket"))
    assert missing["reply"] == "I couldn't find that card."
    assert found["reply"] == "Got it — I won't show that one again."
    assert missing["reply"] != found["reply"]


def test_a_positive_on_an_unmatched_card_no_longer_claims_a_save():
    # THE worst of the three, and the defect the flags-on suite was detecting all along: it
    # answered "Saved — more X like this" over an empty saved collection.
    m = _mart()
    turn = asyncio.run(m.apply_signal("positive", "white sneakers that are not in this feed"))
    assert m.saved_collection == []
    assert "Saved" not in turn["reply"]


def test_an_unresolved_gesture_does_not_dirty_the_feed():
    # Nothing changed, so there is nothing to rebuild — regenerating here would burn a SerpAPI
    # pull and advance the no-repeat window on a gesture that recorded nothing.
    m = _mart()
    asyncio.run(m.ensure_feed())
    m.dirty = False
    asyncio.run(m.apply_signal("negative", _DIRTY_REF))
    assert m.dirty is False


def test_negative_item_dislike_is_visible_in_the_state_view():
    # CD board id 2 / P1: the item ledger has its own bucket in state_view. The bug report was
    # "negative writes nothing" — it wrote to disliked_items, which the view never surfaced, so
    # a correct write read as a dropped one (away/rejected are brand/term buckets and stay empty
    # by design, CD #229 D3). The reply and the ledger must agree.
    m = _mart()
    turn = asyncio.run(m.apply_signal("negative", "field jacket"))
    assert turn["reply"] == "Got it — I won't show that one again."
    state = m.state_view()
    assert any("field jacket" in d for d in state["disliked"])  # the claim is now evidenced
    assert state["away"] == {} and state["rejected"] == []  # brand buckets untouched (D3)
    assert turn["changed"]["disliked"] == state["disliked"]  # the turn report carries it too


def test_case_ii_unpinnable_item_records_nothing_but_leaves_a_trace():
    # board #6 P1 case (ii), ruled at board #10: a resolvable item with no complete
    # (title, source) key records NOTHING — not the exclusion, and not the old away-fallback,
    # which leaked brand-level demotion out of a single tap (CD #229 D3). The counter is the
    # only trace, so a first real occurrence surfaces instead of vanishing.
    m = _mart()

    async def go():
        await m.ensure_feed()
        for e in m.feed["feed"]:
            if e.get("type") != "look":
                e["source"] = ""  # resolvable by title/brand, but not keyable for exclusion
        return await m.apply_signal("negative", "field jacket")

    turn = asyncio.run(go())
    assert not m.disliked_items  # the exclusion genuinely did not land
    assert "won't show that one again" not in turn["reply"]  # so it is not claimed
    assert m.away == {} and m.toward == {}  # and nothing leaks into the brand buckets
    assert m.unpinnable_gestures == 1  # but it is counted, not silent


def test_repeat_negative_on_one_card_never_leaks_into_brand_demotion():
    # CD #229 D3 guard on the P2 fallback: a second tap on the SAME card is already excluded,
    # so it must stay on the pinned path. Routing "already recorded" into the away fallback
    # would let two gestures on ONE product cross PROMOTE_THRESHOLD and hard-reject its brand.
    m = _mart()

    async def go():
        first = await m.apply_signal("negative", "field jacket")
        second = await m.apply_signal("negative", "field jacket")
        return first, second

    first, second = asyncio.run(go())
    assert first["reply"] == second["reply"] == "Got it — I won't show that one again."
    assert len(m.disliked_items) == 1  # deduped, not re-appended
    assert m.away == {} and not m.hard_rejections  # the brand survived two taps
    assert m.state_view()["rejected"] == []


def test_commit_drop_folds_accumulated_signals_and_returns_delta():
    # CD #207 P0-B: the DROP is the batch regen — accumulate gestures, then one rebuild that
    # folds them in and returns a delta.
    m = _mart(need_completer=_profile_aware_needs())

    async def go():
        await m.ensure_feed()
        # accumulate without regenerating
        await m.apply_signal("negative", "field jacket")
        before = m.feed
        turn = await m.commit_drop()
        return turn, before

    turn, before = asyncio.run(go())
    assert turn["kind"] == "drop" and turn["regenerated"] is True
    assert "delta" in turn
    assert m.feed is not before  # the drop rebuilt the feed
    assert m.dirty is False  # regen cleared the dirty flag


def test_interest_accumulates_and_does_not_regen():
    m = _mart()

    async def go():
        await m.ensure_feed()
        before = m.feed
        turn = await m.apply_signal("interest", _a_real_card(m))
        return turn, before

    turn, before = asyncio.run(go())
    assert turn["kind"] == "interest" and turn["regenerated"] is False
    assert m.feed is before  # implicit interest never regens (CD #200)
    assert m.interest  # but it accumulated


def test_interest_tracks_category_not_retailer():
    # CD #207 P1-B: a tap logs the garment CATEGORY (overcoat/outerwear), not the retailer.
    m = _mart()
    m.feed = {
        "feed": [
            {
                "type": "item",
                "title": "Wool Cashmere Overcoat",
                "brand": "The Suit Spot",
                "source": "suitspot.com",
                "category": "outerwear",
            }
        ]
    }
    m.dirty = False
    asyncio.run(m.apply_signal("interest", "Wool Cashmere Overcoat"))
    assert "outerwear" in m.interest  # the category, not the retailer
    assert not any("suit spot" in k.lower() for k in m.interest)


def test_invalid_signal_raises():
    m = _mart()
    try:
        asyncio.run(m.apply_signal("bogus", "x"))
        raise AssertionError("expected ValueError")
    except ValueError:
        pass


# --------------------------------------------------------------------------- #
# saved collection
# --------------------------------------------------------------------------- #


def test_saved_collection_dedups_and_removes():
    m = _mart()

    async def go():
        await m.ensure_feed()
        ref = _a_real_card(m)
        await m.apply_signal("positive", ref)
        await m.apply_signal("positive", ref)  # same card -> no dup
        return ref

    ref = asyncio.run(go())
    assert len(m.saved_collection) == 1
    assert m.remove_saved(ref) is True
    assert m.saved_collection == []


# --------------------------------------------------------------------------- #
# card resolution (look reacts as a unit; item -> brand; unresolved -> term)
# --------------------------------------------------------------------------- #


def test_resolve_card_look_item_and_unresolved():
    m = _mart()
    m.feed = {
        "feed": [
            {
                "type": "look",
                "look_id": "lk1",
                "name": "Rugged Fall",
                "taste_lane": "rugged-casual",
                "palette": "earthy",
                "items": [],
            },
            {"type": "item", "title": "Filson Jacket", "brand": "Filson", "source": "filson.com"},
        ]
    }
    kind, terms, payload = m._resolve_card("lk1")  # look as a unit -> its taste_lane
    assert kind == "look" and "rugged-casual" in terms and payload["name"] == "Rugged Fall"
    kind, terms, payload = m._resolve_card("Filson")  # item -> brand
    assert kind == "item" and terms == ["Filson"]
    kind, terms, payload = m._resolve_card("Patagonia")  # not in feed -> raw term, no payload
    assert kind == "term" and terms == ["Patagonia"] and payload is None


# --------------------------------------------------------------------------- #
# the snapshot/load_state contract (the app persistence seam)
# --------------------------------------------------------------------------- #


def test_snapshot_contract_and_hydrate_roundtrip():
    m = _mart(feedback_completer=_const(json.dumps({"toward": ["old-money"]})))

    async def go():
        await m.apply_feedback("more old money")
        await m.apply_signal("positive", "white sneakers")
        return m.snapshot()

    snap = asyncio.run(go())
    assert set(snap) >= {"profile", "effective_profile", "state", "feed", "saved", "history", "ledger"}
    assert snap["state"]["toward"]["old-money"] == 1
    assert len(snap["saved"]) == 1
    # hydrate a fresh Mart from the serialized ledger — the app persistence seam.
    m2 = _mart(state=snap["ledger"])
    assert m2.toward == {"old-money": 1, **{k: v for k, v in m2.toward.items() if k != "old-money"}}
    assert m2.toward.get("old-money") == 1
    assert len(m2.saved_collection) == 1


def test_dataclasses_smoke():
    assert isinstance(Feedback().toward, list)


def test_signal_regen_now_false_marks_dirty_without_rebuild():
    # cadence (#182) applies to signals too: a gesture dirties the feed; the next drop
    # rebuilds it. State still mutates immediately.
    m = _mart()

    async def go():
        await m.ensure_feed()
        before = m.feed
        turn = await m.apply_signal("negative", "field jacket", regen_now=False)
        return turn, before

    turn, before = asyncio.run(go())
    assert turn["regenerated"] is False and m.dirty is True
    assert m.feed is before and "delta" not in turn
    assert m.disliked_items  # the item terminal-exclude still landed (CD #229 D3)


def test_positive_on_a_look_saves_the_whole_look_and_nudges_lane():
    # CD #200: a LOOK reacts as a UNIT — positive saves the whole look + leans into its
    # taste_lane, not a single product's brand.
    m = _mart()
    m.feed = {
        "feed": [
            {
                "type": "look",
                "look_id": "lk1",
                "name": "Rugged Fall",
                "taste_lane": "rugged-casual",
                "palette": "earthy",
                "items": [{"title": "Flannel", "brand": "Filson", "source": "f.com"}],
            }
        ]
    }
    m.dirty = False  # keep the hand-set feed (regen_now=False below won't rebuild it)
    turn = asyncio.run(m.apply_signal("positive", "lk1", regen_now=False))
    assert turn["kind"] == "positive"
    assert m.toward.get("rugged-casual") == 1  # the look's lane, not a product brand
    assert any(s.get("name") == "Rugged Fall" for s in m.saved_collection)  # whole look saved


def test_negative_on_a_look_soft_demotes_lane_not_hard_reject():
    # CD #229 D3: a LOOK reacts as a UNIT — a negative gesture SOFT-demotes its lane (away),
    # NOT a hard rejection and NOT an item exclude (a look isn't one product to pin/exclude).
    m = _mart()
    m.feed = {
        "feed": [
            {
                "type": "look",
                "look_id": "lk1",
                "name": "Rugged Fall",
                "taste_lane": "rugged-casual",
                "palette": "earthy",
                "items": [{"title": "Flannel", "brand": "Filson", "source": "f.com"}],
            }
        ]
    }
    m.dirty = False
    asyncio.run(m.apply_signal("negative", "lk1", regen_now=False))
    assert m.away.get("rugged-casual") == 1  # soft demote of the look's lane
    assert not m.hard_rejections  # never a hard brand/lane kill from one gesture
    assert not m.disliked_items  # not an item exclude (no single product)


def test_resolve_card_accepts_dict_ref():
    m = _mart()
    m.feed = {"feed": [{"type": "item", "title": "Filson Jacket", "brand": "Filson", "source": "f.com"}]}
    kind, terms, _ = m._resolve_card({"brand": "Filson"})
    assert kind == "item" and terms == ["Filson"]


def test_remove_saved_miss_returns_false():
    assert _mart().remove_saved("nothing-here") is False


def test_load_state_hydrates_partial_and_empty():
    # the persistence seam (app contract): hydrate from a full, partial, or empty ledger
    # without crashing; missing keys default clean.
    assert _mart(state={}).toward == {}
    m = _mart(state={"toward": {"x": 2}, "hard_rejections": ["Nike"], "saved": [{"title": "A", "source": "s"}]})
    assert m.toward == {"x": 2} and "Nike" in m.hard_rejections
    assert len(m.saved_collection) == 1
    assert m.away == {} and m.interest == {}  # absent keys -> empty, not KeyError


def test_mart_surface_flag_exists_and_defaults_off():
    # CD #202: the prod-facing mart surface is gated like EURA_SHOP_ENABLED — mergeable to
    # main, dark in prod until validated. The harness MCP tool ignores it (test surface).
    import importlib

    import utils.config as cfg

    importlib.reload(cfg)
    assert hasattr(cfg, "EURA_MART_SURFACE_ENABLED")
    assert cfg.EURA_MART_SURFACE_ENABLED is False  # default OFF when the env var is unset


# --------------------------------------------------------------------------- #
# the mart_surface MCP tool
# --------------------------------------------------------------------------- #


def _seed_tool_session(server, persona_id, *, feedback_completer=None, need_completer=None, **kw):
    """Pre-create the offline Mart the tool will REUSE (the tool builds its own Mart with
    live seams; stashing one in the registry under the same key injects the fakes)."""
    mart = _mart(feedback_completer=feedback_completer, need_completer=need_completer, **kw)
    server._MART_SESSIONS[server._session_key(persona_id, None, "cold", "eura_mart_looks")] = mart
    return mart


def test_tool_feedback_then_positive_are_stateful():
    import mart_mcp.server as server

    mart = _seed_tool_session(server, "dev", feedback_completer=_const(json.dumps({"away": ["streetwear"]})))

    async def go():
        await server.mart_surface(feedback="less streetwear", persona_id="dev")
        # R3 validation: DIFFERENT text on purpose. Two byte-identical sends through this tool is
        # exactly the board-21 event, and the item-3 guard now makes the second inert — so the
        # statefulness this test is about would be asserted against a call that did nothing.
        await server.mart_surface(feedback="honestly, less streetwear", persona_id="dev")  # compounds
        # Resolve the card off the LIVE feed, not a hardcoded title (see _a_real_card).
        return await server.mart_surface(signal="positive", card=_a_real_card(mart), persona_id="dev")

    out = asyncio.run(go())
    assert out["signal"] == "positive"
    # Item 1b: two dial-downs compound the MAGNITUDE and no longer promote. State carried across
    # three tool calls is still the subject — it is now read off the score, which is the door that
    # decides anything.
    assert out["state"]["away"]["streetwear"] == 2
    assert out["state"]["away_scores"]["streetwear"]["tag:streetwear"] == -2 * W_SOFT
    assert out["state"]["rejected"] == []
    assert out["saved"]  # the positive saved a card


def test_tool_signal_accumulates_then_regen_drops(monkeypatch):
    # CD #207 P0-B via the tool: a gesture accumulates (no regen); regen=True is the drop.
    import mart_mcp.server as server

    _seed_tool_session(server, "dev", need_completer=_profile_aware_needs())

    async def go():
        await server.mart_surface(persona_id="dev")  # build v0
        sig = await server.mart_surface(signal="negative", card="field jacket", persona_id="dev")
        drop = await server.mart_surface(persona_id="dev", regen=True)
        return sig, drop

    sig, drop = asyncio.run(go())
    assert sig["regenerated"] is False  # the gesture did not regen
    assert drop["regenerated"] is True and "delta" in drop  # the drop did


def test_tool_bad_signal_returns_error():
    import mart_mcp.server as server

    _seed_tool_session(server, "dev")
    out = asyncio.run(server.mart_surface(signal="love-it", card="x", persona_id="dev"))
    assert "error" in out


def test_tool_unknown_persona_returns_roster():
    import mart_mcp.server as server

    out = asyncio.run(server.mart_surface(feedback="hi", persona_id="nobody"))
    assert "error" in out and "personas" in out


def test_tool_no_input_builds_feed():
    import mart_mcp.server as server

    _seed_tool_session(server, "theo")
    out = asyncio.run(server.mart_surface(persona_id="theo"))
    assert out["signal"] is None
    assert out["feed_digest"]["size"] is not None


def test_tool_reset_starts_fresh(monkeypatch):
    import mart_mcp.server as server
    from services.mart.harness import feed_blend

    async def _stub_build(profile, looks=None, **kw):
        return {"feed": [], "ratio": "0:0", "size": 0, "looks_available": 0}

    monkeypatch.setattr(feed_blend, "build_blended_feed", _stub_build)
    _seed_tool_session(server, "dev", feedback_completer=_const(json.dumps({"toward": ["old-money"]})))

    async def go():
        first = await server.mart_surface(feedback="more old money", persona_id="dev")
        assert first["state"]["toward"] == {"old-money": 1}
        return await server.mart_surface(persona_id="dev", reset=True)

    out = asyncio.run(go())
    assert out["state"]["toward"] == {}


# --------------------------------------------------------------------------- #
# the surface render (activity panel + feed, in the report template family)
# --------------------------------------------------------------------------- #


def test_activity_panel_renders_signals_and_delta():
    from mart_mcp.server import _activity_panel_html

    history = [
        {
            "kind": "feedback",
            "message": "less streetwear",
            "reply": "Got it, dialing back the streetwear.",
            "delta": {
                "kept": 1,
                "new": 1,
                "dropped": 1,
                "moved": 0,
                "new_items": [["item", "penny loafers item", "x.com"]],
                "dropped_items": [["item", "leather belt item", "y.com"]],
            },
        },
        {"kind": "positive", "ref": "Filson", "reply": "Saved — more Filson like this."},
        {"kind": "interest", "ref": "white sneakers", "reply": ""},
    ]
    html = _activity_panel_html(history)
    assert "class='chatpanel'" in html
    assert "i-feedback" in html and "i-positive" in html and "i-interest" in html
    assert "feed regenerated" in html and "penny loafers item" in html  # delta block
    assert "liked" in html  # positive glyph


def test_activity_panel_empty_is_blank():
    from mart_mcp.server import _activity_panel_html

    assert _activity_panel_html([]) == ""


def test_surface_report_round_trips_through_parser():
    from mart_mcp.server import _activity_panel_html, _blend_report_html, _parse_report

    result = {
        "who": {"name": "Dev", "tier": "cold"},
        "profile": {"taste_identity": "streetwear", "owns": []},
        "ratio": "0:1",
        "looks_included": 0,
        "looks_requested": 2,
        "standalone_included": 1,
        "size": 1,
        "thin": True,
        "origins": {"looks": 0, "affinity": 1},
        "looks_note": None,
        "looks": [],
        "items": [
            {
                "origin": "affinity",
                "title": "penny loafers item",
                "brand": "Acme",
                "price": "$120",
                "url": "https://x.com/p",
                "source": "x.com",
            }
        ],
        "chat_html": _activity_panel_html([{"kind": "feedback", "message": "more old money", "reply": "Got it."}]),
    }
    html = _blend_report_html([result])
    assert "class='chatpanel'" in html
    parsed = _parse_report(html)
    assert [c["title"] for c in parsed[0]["items"]] == ["penny loafers item"]


def test_tool_report_writes_surface_with_activity_panel():
    import mart_mcp.server as server

    _seed_tool_session(server, "dev", feedback_completer=_const(json.dumps({"away": ["streetwear"]})))

    async def go():
        await server.mart_surface(feedback="less streetwear", persona_id="dev")
        await server.mart_surface(signal="positive", card="white sneakers", persona_id="dev")
        return await server.mart_surface(persona_id="dev", report=True)

    out = asyncio.run(go())
    assert "report_path" in out
    html = Path(out["report_path"]).read_text(encoding="utf-8")
    assert "class='chatpanel'" in html
    assert "i-feedback" in html and "i-positive" in html


def test_mart_signals_contract():
    # CD #207 P0-C: the search-rerank contract. toward = boost (+interest>=threshold);
    # away = demote (ALL of it, even once promoted in the prompt — never a hard block here);
    # drop = the explicit-rejection hard block.
    m = _mart()
    m.toward["old-money"] = 1
    m.away["streetwear"] = PROMOTE_THRESHOLD + 1  # promoted for the prompt, still only demote in search
    m.hard_rejections.append("Nike")
    m.interest["loafers"] = INTEREST_THRESHOLD
    m.interest["belts"] = 1  # below threshold -> not yet a signal
    sig = m.mart_signals()
    assert "old-money" in sig["toward"]
    assert "belts" not in sig["toward"]
    assert sig["away"] == ["streetwear"]  # demote even when promoted
    assert sig["drop"] == ["Nike"]
    # R4 Pass D (D3) CHANGES ONE ASSERTION HERE, deliberately: `loafers` used to ride this dict and
    # no longer does. It resolves to the canonical category `dress_shoes`, and the gate reads toward
    # terms through `_parse_taste`, where NO category term resolves — so it arrived inert. The
    # resolved form of a category is the `cat` score channel; the raw word keeps the one channel
    # that reads raw language. Both halves asserted, so neither can drift.
    assert "loafers" not in sig["toward"], "a category term is inert at the gate — it rides `cat` now"
    assert "loafers" in m.effective_profile()["preferences"], "and it must still reach the prompt"


def test_interest_on_look_keeps_lane_not_category():
    # CD #207 P1-B: a look reacts as a UNIT — interest on a look leans into its taste_lane,
    # not a garment category (only ITEM taps map to category).
    m = _mart()
    m.feed = {
        "feed": [
            {
                "type": "look",
                "look_id": "lk1",
                "name": "Old Money",
                "taste_lane": "old-money",
                "palette": "navy",
                "items": [],
            }
        ]
    }
    m.dirty = False
    asyncio.run(m.apply_signal("interest", "lk1"))
    assert "old-money" in m.interest


def test_ensure_feed_does_not_rebuild_a_dirty_feed():
    # CD #210/#212 cadence fix: a stale (dirty) feed is shown AS-IS; gestures only LOAD the
    # next drop, they don't silently rebuild on the next touch. Only an explicit drop rebuilds.
    m = _mart()

    async def go():
        f0 = await m.ensure_feed()
        await m.apply_signal("negative", "field jacket")  # accumulate -> dirty, no rebuild
        assert m.dirty is True
        f1 = await m.ensure_feed()  # must NOT rebuild a dirty-but-present feed
        f2 = await m.commit_drop()  # the explicit drop DOES rebuild
        return f0, f1, f2

    f0, f1, f2 = asyncio.run(go())
    assert f1 is f0  # no silent rebuild between the gesture and the next look
    assert f2 is not f0 and m.dirty is False  # the drop rebuilt + cleared dirty


# --- R4 Pass A validation gaps -------------------------------------------------------------


def test_a_gesture_does_not_rewrite_the_run_manifest(tmp_path, monkeypatch):
    """The manifest carries every week's baked base64 (~1 MB/week), and a run is mostly gestures.
    Writing it on every report call made the cost quadratic in the most frequent event. Persist on
    DROPS. Nothing else pins this, so a refactor could silently restore the old behaviour."""
    import mart_mcp.server as server

    monkeypatch.setattr(server, "_BACKEND", tmp_path / "backend")
    mart = _seed_tool_session(server, "dev")
    key = server._session_key("dev", None, "cold", "eura_mart_looks")
    server._MART_RUNS.pop(key, None)

    async def go():
        await server.mart_surface(persona_id="dev", report=True)  # first call claims the run_id
        first = server._manifest_path(key).stat().st_mtime_ns
        await server.mart_surface(signal="positive", card=_a_real_card(mart), persona_id="dev", report=True)
        after_gesture = server._manifest_path(key).stat().st_mtime_ns
        await server.mart_surface(regen=True, persona_id="dev", report=True)
        after_drop = server._manifest_path(key).stat().st_mtime_ns
        return first, after_gesture, after_drop

    first, after_gesture, after_drop = asyncio.run(go())
    assert after_gesture == first, "a gesture must not rewrite the manifest"
    assert after_drop != first, "a drop must"


def test_the_first_report_claims_the_run_id_before_any_drop(tmp_path, monkeypatch):
    """Without this, build -> restart -> drop starts a SECOND run and orphans week one — exactly
    the file sprawl 6a exists to remove."""
    import mart_mcp.server as server

    monkeypatch.setattr(server, "_BACKEND", tmp_path / "backend")
    _seed_tool_session(server, "dev")
    key = server._session_key("dev", None, "cold", "eura_mart_looks")
    server._MART_RUNS.pop(key, None)
    asyncio.run(server.mart_surface(persona_id="dev", report=True))
    assert server._manifest_path(key).exists()


def test_two_restarts_render_two_seams_at_their_own_weeks(tmp_path, monkeypatch):
    """A long arc can cross more than one restart. `by_index` buckets seams per week, and a second
    one must not overwrite the first."""
    import mart_mcp.server as server

    monkeypatch.setattr(server, "_BACKEND", tmp_path / "backend")
    weeks = [{"who": {"name": "R"}, "items": [{"title": f"W{i} Coat"}], "week": i} for i in (1, 2, 3, 4)]
    seams = [
        {"after_week": 1, "before_state": {"toward": {"a": 1}}, "after_state": {}},
        {"after_week": 3, "before_state": {"toward": {"b": 2}}, "after_state": {}},
    ]
    html = Path(server.write_run_report(weeks, "richard", run_id="T2", seams=seams)).read_text(encoding="utf-8")
    assert html.count("STATE RESET") == 2
    assert html.index("W1 Coat") < html.index("STATE RESET") < html.index("W2 Coat")


def test_get_report_digest_mode_is_the_tool_contract(tmp_path, monkeypatch):
    """6c is a TOOL parameter, not just a helper. The response has to report which mode ran, or a
    caller cannot tell a stripped read from a report that happened to have no images."""
    import mart_mcp.server as server

    monkeypatch.setattr(server, "_BACKEND", tmp_path / "backend")
    evals = tmp_path / "evals"
    evals.mkdir(parents=True, exist_ok=True)
    (evals / "feed_report_run_x_T3.html").write_text(
        "<div class='card'><img src='data:image/jpeg;base64," + ("A" * 8000) + "'>"
        "<div class='title'>Filson Cruiser</div></div>",
        encoding="utf-8",
    )
    full = server.get_report("feed_report_run_x_T3.html")
    digest = server.get_report("feed_report_run_x_T3.html", images=False)
    assert full["images"] is True and digest["images"] is False
    assert "Filson Cruiser" in digest["html"]
    assert digest["kb"] < full["kb"]


# --------------------------------------------------------------------------- #
# R5 Pass A (Problem 12) — a week renders ITS OWN signals, in causal order
# --------------------------------------------------------------------------- #


def test_a_gesture_renders_in_the_week_whose_feed_it_reacted_to(tmp_path, monkeypatch):
    """CD board id 7, the placement ruling — and the THIRD arrangement this pass has had, so why
    each earlier one was wrong is recorded here rather than in a commit nobody re-reads.

    Cut 1 rendered the whole run in every week. Cut 2 closed a week at the NEXT drop's history
    length, which reopened a closed week and relocated the cumulative defect from the last week to
    the first (id 5). Cut 3 froze each week at its own creating drop, which moved gestures one week
    FORWARD of the feed they reacted to and contradicted the panel heading (id 7).

    The rule that survives: a negative on a card in week N's feed is a reaction to week N and
    belongs in week N's panel; the drop that commits it closes week N and opens week N+1.
    """
    import mart_mcp.server as server

    monkeypatch.setattr(server, "_BACKEND", tmp_path / "backend")
    mart = _seed_tool_session(server, "dev")
    server._MART_RUNS.pop(server._session_key("dev", None, "cold", "eura_mart_looks"), None)

    async def go():
        await mart.ensure_feed()
        await server.mart_surface(regen=True, persona_id="dev", report=True)  # -> wk1
        await server.mart_surface(feedback="on wk1", persona_id="dev", regen_now=False, report=True)
        await server.mart_surface(regen=True, persona_id="dev", report=True)  # -> wk2
        await server.mart_surface(feedback="on wk2", persona_id="dev", regen_now=False, report=True)
        return await server.mart_surface(regen=True, persona_id="dev", report=True)  # -> wk3

    out = asyncio.run(go())
    assert out["run_weeks"] == 3
    weeks = Path(out["report_path"]).read_text(encoding="utf-8").split("<div class='persona'>")[1:]
    body = "".join(weeks)

    assert body.count("on wk1") == 1 and body.count("on wk2") == 1, "each turn lives in exactly one week"
    assert "on wk1" in weeks[0], "a gesture on week 1's cards belongs to week 1"
    assert "on wk2" in weeks[1]
    assert "on wk1" not in weeks[1] + weeks[2]


def test_each_drop_names_the_week_it_actually_produced(tmp_path, monkeypatch):
    """CD board id 5: "Two drops cannot both produce week 2. The suffix is being computed from the
    week count at render time rather than at drop time."

    Each drop now stamps the week it made as it makes it — a value that cannot change afterwards.
    Asserted across the whole document, so a label that is right in one week and duplicated in
    another still fails."""
    import mart_mcp.server as server

    monkeypatch.setattr(server, "_BACKEND", tmp_path / "backend")
    mart = _seed_tool_session(server, "dev")
    server._MART_RUNS.pop(server._session_key("dev", None, "cold", "eura_mart_looks"), None)

    async def go():
        await mart.ensure_feed()
        for _ in range(3):
            await server.mart_surface(regen=True, persona_id="dev", report=True)
        return await server.mart_surface(persona_id="dev", report=True)

    out = asyncio.run(go())
    body = Path(out["report_path"]).read_text(encoding="utf-8")
    assert body.count("feed regenerated") == 3, "three drops, three drop turns, none lost or doubled"
    for wk in (1, 2, 3):
        assert body.count(f"&rarr; wk{wk}") == 1, f"exactly one drop claims to have produced wk{wk}"


def test_signals_render_below_the_grid_not_above_it(tmp_path, monkeypatch):
    """Problem 12b. Signals above the grid implied they produced the feed beneath them. They did
    not — the user sees the feed, reacts to cards in it, and the NEXT drop reflects those
    reactions. The template order is the causal claim."""
    import mart_mcp.server as server

    monkeypatch.setattr(server, "_BACKEND", tmp_path / "backend")
    mart = _seed_tool_session(server, "dev")
    server._MART_RUNS.pop(server._session_key("dev", None, "cold", "eura_mart_looks"), None)

    async def go():
        await mart.ensure_feed()
        await server.mart_surface(regen=True, persona_id="dev", report=True)
        return await server.mart_surface(feedback="a reaction", persona_id="dev", regen_now=False, report=True)

    out = asyncio.run(go())
    body = Path(out["report_path"]).read_text(encoding="utf-8")
    assert body.index("class='grid'") < body.index("class='chatpanel'")
    assert "shape the NEXT drop" in body


def test_the_seam_banner_stays_at_the_top_of_its_week(tmp_path, monkeypatch):
    """The seam banner rode `chat_html` because that slot already existed. Moving the chat panel
    below the grid would have carried it down with it — and a banner reading "this run crosses a
    state reset" is only useful before the reader has read the week."""
    import mart_mcp.server as server

    monkeypatch.setattr(server, "_BACKEND", tmp_path / "backend")
    week = {"who": {"name": "dev"}, "profile": {}, "items": [], "looks": [], "chat_html": "<i>panel</i>"}
    html = server.write_run_report(
        [week], "dev", run_id="t", seams=[{"after_week": 0, "before_state": {}, "after_state": {}}]
    )
    body = Path(html).read_text(encoding="utf-8")
    assert "RUN CONTINUES ACROSS A STATE RESET" in body
    assert body.index("RUN CONTINUES ACROSS A STATE RESET") < body.index("<i>panel</i>")


def test_no_drop_turn_falls_between_two_weeks(tmp_path, monkeypatch):
    """CAUGHT IN SELF-REVIEW, and it is the defect this pass exists to remove wearing the fix's
    clothes.

    The watermark advanced to `len(history)` on EVERY drop. On the first one there is no previous
    week to close, so the drop that CREATED week 1 — the turn carrying its v0->v1 delta — landed
    past week 1's slice and inside no week at all. Measured on a two-drop run before the fix: week
    1 rendered drop 2 and drop 1 appeared nowhere in the document.

    Every drop turn must live in exactly one week. Asserted as a count over the whole document, so
    a turn that is dropped AND a turn that is duplicated both fail.
    """
    import mart_mcp.server as server

    monkeypatch.setattr(server, "_BACKEND", tmp_path / "backend")
    mart = _seed_tool_session(server, "dev")
    server._MART_RUNS.pop(server._session_key("dev", None, "cold", "eura_mart_looks"), None)

    async def go():
        await mart.ensure_feed()
        for _ in range(3):
            await server.mart_surface(regen=True, persona_id="dev", report=True)
        return await server.mart_surface(persona_id="dev", report=True)

    out = asyncio.run(go())
    body = Path(out["report_path"]).read_text(encoding="utf-8")
    assert body.count("feed regenerated") == 3, "three drops, three drop turns, none lost or doubled"


def test_an_earlier_week_is_never_recomputed(tmp_path, monkeypatch):
    """The structural guarantee behind every arrangement this pass has tried: only `weeks[-1]` is
    ever written. The CURRENT week is open and accumulates its reactions; a week that a later drop
    has closed is never touched again.

    That is what makes the relocation at id 5 impossible rather than merely absent — that cut was
    still deriving a closed week's panel from live history at render time."""
    import mart_mcp.server as server

    monkeypatch.setattr(server, "_BACKEND", tmp_path / "backend")
    mart = _seed_tool_session(server, "dev")
    server._MART_RUNS.pop(server._session_key("dev", None, "cold", "eura_mart_looks"), None)
    key = server._session_key("dev", None, "cold", "eura_mart_looks")

    async def go():
        await mart.ensure_feed()
        await server.mart_surface(regen=True, persona_id="dev", report=True)
        await server.mart_surface(regen=True, persona_id="dev", report=True)  # wk1 is now closed
        closed = server._MART_RUNS[key]["weeks"][0]["chat_html"]
        await server.mart_surface(feedback="later", persona_id="dev", regen_now=False, report=True)
        await server.mart_surface(regen=True, persona_id="dev", report=True)
        await server.mart_surface(persona_id="dev", report=True)
        return closed, server._MART_RUNS[key]["weeks"][0]["chat_html"]

    closed, after = asyncio.run(go())
    assert after == closed, "week 1's panel must be byte-identical after three later calls"
    assert "later" not in after


def test_an_unnamed_product_is_dropped_and_attributed_through_a_real_blend(monkeypatch):
    """R5 Pass A (Problem 15). The counter only helps if it survives the trip to
    `standalone_meta["short_reasons"]`, where `_short_line` renders it — and that dict is an
    EXPLICIT KEY LIST, which is exactly how `signal_effect` was silently dropped at this layer for
    a full round while `build_feed` emitted it correctly.

    Driven through a real `build_blended_feed` with one bare-SKU product in the candidate pool, so
    a key dropped anywhere between the filter and the meta fails here."""
    import mart_mcp.server as server
    from services.mart.harness import feed_blend

    def _search_with_a_bare_sku(query, brands, max_results, start, max_price=None):
        cands = [
            _raw("8438", source="schott.com"),  # names nothing — must not ship
            _raw(f"{query} alt", source="brand-b.com"),
            _raw(f"{query} pick", source="brand-c.com"),
        ]
        start = start or 0
        return cands[start : start + max_results] if max_results else cands[start:]

    mart = _mart()
    mart.search_fn = _search_with_a_bare_sku
    monkeypatch.setattr(feed_blend, "_RESERVE_PER_NEED", 2)
    server._MART_SESSIONS[server._session_key("dev", None, "cold", "eura_mart_looks")] = mart

    asyncio.run(mart.ensure_feed())
    meta = mart.feed.get("standalone_meta") or {}

    titles = [it.get("title") for it in (mart.feed.get("items") or [])]
    assert "8438" not in titles, "a product whose whole title is a SKU must never reach the feed"
    assert meta["short_reasons"].get("unnamed_dropped"), "and the drop must be attributable, not silent"
    assert "unnamed_dropped" in server._short_line({"standalone_meta": meta})


def test_the_catalog_block_survives_the_blend_layer(monkeypatch):
    """R5 Pass A (Problem 13). `standalone_meta` is an EXPLICIT KEY LIST, and that is how
    `signal_effect` was silently dropped at this layer for a full round while `build_feed` emitted
    it correctly — a clean absence that read as "the feature never ran".

    Written because deleting the carry-up line broke NOTHING in the suite. `build_feed`'s own
    output was covered; the fifteen lines between it and the report were not.
    """
    from collections import Counter

    import mart_mcp.server as server
    import utils.config as config

    class _FakeRetriever:
        def __init__(self):
            self.stats = Counter()

    r = _FakeRetriever()
    monkeypatch.setattr(config, "EURA_RETRIEVAL_ENGINE", "hybrid", raising=False)
    monkeypatch.setattr("services.mart.retrieval.factory.get_retriever", lambda **_kw: r)

    def _search(query, brands, max_results, start, max_price=None):
        # what a Catalog-served need does to the counters
        r.stats.update({"needs": 1, "served_by_catalog": 1, "tier2_calls": 1, "tier2_served_branch_b": 0})
        return _query_search(query, brands, max_results, start, max_price)

    mart = _mart()
    mart.search_fn = _search
    asyncio.run(mart.ensure_feed())

    meta = mart.feed.get("standalone_meta") or {}
    assert "catalog" in meta, "the block reached build_feed and must survive to the report"
    assert meta["catalog"]["needs"] > 0
    assert "catalog {" in server._short_line({"standalone_meta": meta})


def test_the_seed_weeks_turns_survive_into_the_week_that_absorbed_them(tmp_path, monkeypatch):
    """CD's harness pattern, which none of the tests above actually exercised: `report=True` from
    SESSION CREATION, so the run opens with a provisional week that the first drop replaces.

    Turns made before that first drop reacted to the seed feed, and the entry holding it is gone
    (entries == drops, R4 Pass B). Without an explicit prologue they are recomputed away by the
    next gesture's watermark slice — taking the FIRST DROP'S DELTA out of the document, which is
    the loss `test_no_drop_turn_falls_between_two_weeks` exists to prevent, arriving through a
    different door.

    Verified by deletion: removing the prologue carry leaves 177 tests passing, which is why this
    one is here.
    """
    import mart_mcp.server as server

    monkeypatch.setattr(server, "_BACKEND", tmp_path / "backend")
    _seed_tool_session(server, "dev")
    server._MART_RUNS.pop(server._session_key("dev", None, "cold", "eura_mart_looks"), None)

    async def go():
        await server.mart_surface(persona_id="dev", report=True)  # provisional week
        await server.mart_surface(feedback="seed reaction", persona_id="dev", regen_now=False, report=True)
        await server.mart_surface(regen=True, persona_id="dev", report=True)  # -> wk1, absorbs the seed
        await server.mart_surface(feedback="wk1 reaction", persona_id="dev", regen_now=False, report=True)
        return await server.mart_surface(regen=True, persona_id="dev", report=True)  # -> wk2

    out = asyncio.run(go())
    assert out["run_weeks"] == 2, "entries == drops: the provisional week is replaced, not appended after"
    body = Path(out["report_path"]).read_text(encoding="utf-8")
    weeks = body.split("<div class='persona'>")[1:]

    assert body.count("feed regenerated") == 2, "both drops are in the document; neither fell between weeks"
    assert "seed reaction" in weeks[0], "the pre-drop turn rides with the week that absorbed its feed"
    assert "wk1 reaction" in weeks[0]
    assert body.count("&rarr; wk1") == 1 and body.count("&rarr; wk2") == 1
    # The prologue is carried forward on every refresh of the OPEN week, so a leak would make it
    # reappear in week 2 — the cumulative defect returning through the one field exempt from the
    # watermark.
    assert body.count("seed reaction") == 1, "the prologue belongs to one week and must not follow the run"
    assert "seed reaction" not in weeks[1]


def test_both_run_creation_paths_produce_the_same_document(tmp_path, monkeypatch):
    """A run reported from session creation and one first reported at its opening drop take
    different branches, and they diverged silently through two of this pass's three arrangements.
    The reader should not be able to tell which door a run came through."""
    import mart_mcp.server as server

    def _run(tag, pre_report):
        # tag/backend, not just tag: the manifest dir is `_BACKEND.parent / evals / run_state`, so
        # two _BACKENDs sharing a parent share a manifest directory — and the second run loads the
        # first's manifest and appends to it. Caught by this test failing 4 weeks vs 2.
        monkeypatch.setattr(server, "_BACKEND", tmp_path / tag / "backend")
        server._MART_SESSIONS.clear()
        server._MART_RUNS.clear()
        mart = _seed_tool_session(server, "dev")

        async def go():
            if pre_report:
                await server.mart_surface(persona_id="dev", report=True)
            else:
                await mart.ensure_feed()
            await server.mart_surface(feedback="a reaction", persona_id="dev", regen_now=False, report=True)
            await server.mart_surface(regen=True, persona_id="dev", report=True)
            return await server.mart_surface(regen=True, persona_id="dev", report=True)

        out = asyncio.run(go())
        body = Path(out["report_path"]).read_text(encoding="utf-8")
        # Strip the run stamp, which is a timestamp and legitimately differs.
        return out["run_weeks"], body.count("feed regenerated"), body.count("&rarr; wk1"), body.count("&rarr; wk2")

    assert _run("seeded", True) == _run("unseeded", False)


def test_regenerate_keeps_the_gesture_on_the_grid_and_off_the_look_half():
    """AMENDED. R5 Pass D (31a) added `terminal_exclude` so the LOOK half could honour a
    gesture-rejected product without inheriting the neutral N-week window (looks are never
    windowed — CD #229 D2). The look half no longer takes per-card channels at all, so the
    parameter is REMOVED rather than passed and ignored — which is the silent no-op the original
    version of this test was written to catch, and the reason it has to be amended rather than
    deleted.

    What it pins now is the half that still matters: a thumbs-down is GRID feedback, so it must
    still reach the standalone half, merged with the window. `Mart._terminal_excludes()` stays live
    for exactly that.

    Captures the kwargs `build_blended_feed` is called with rather than asserting on the feed, so a
    silent no-op fails here."""
    import services.mart.harness.feed_blend as fb

    seen: dict = {}
    real = fb.build_blended_feed

    async def _capture(*a, **kw):
        seen.update(kw)
        return await real(*a, **kw)

    async def go():
        m = _mart()
        await m.ensure_feed()
        # A gesture dislike is a TERMINAL exclude; the drop just recorded is the NEUTRAL window.
        item = m.feed["items"][0]
        await m.apply_signal("negative", (item["title"], item["source"]))
        fb.build_blended_feed = _capture
        try:
            await m.regenerate()
        finally:
            fb.build_blended_feed = real
        return item

    item = asyncio.run(go())
    terminal = {(item["title"], item["source"])}
    assert "terminal_exclude" not in seen, "the look half takes no per-card channel any more"
    assert seen["exclude"] >= terminal, "the grid still gets terminal + window"
    assert seen["exclude"] - terminal, "and the window is genuinely wider — or this pins nothing"
    assert "soft_demote_brands" in seen and seen.get("demote_keys") is not None


# --------------------------------------------------------------------------- #
# F-018 — the digest is for people, `cards` is for machines
# --------------------------------------------------------------------------- #


class _FakeMart:
    """Minimal stand-in for a live Mart: one look with two items, two standalones,
    and one entry carrying no commerce data at all."""

    feed = {
        "ratio": "1:2",
        "size": 3,
        "looks_included": 1,
        "standalone_included": 2,
        "feed": [
            {
                "type": "look",
                "look_id": "L1",
                "name": "Rugged-Casual  Fall",
                "item_count": 2,
                "items": [
                    {
                        "title": "Filson Mackinaw Cruiser",
                        "brand": "Filson",
                        "price": "$350",
                        "retailer_url": "https://filson.example/x",
                    },
                    {"title": "Levi's 501", "brand": "Levi's", "price": "$98", "url": "https://levi.example/y"},
                ],
            },
            {
                "type": "item",
                "title": "ALD  /  New   Balance    475",
                "brand": "New Balance",
                "price": "$140",
                "product_url": "https://nb.example/475",
                "engine": "openweb",
            },
            {
                "type": "item",
                "title": "Drake's Games Blazer",
                "brand": "Drake's",
                "price": "$795",
                "retailer_url": "https://drakes.example/b",
            },
            {"type": "item", "title": "Unpriced Mystery Thing"},
        ],
    }
    saved_collection: list = []

    def state_view(self):
        return {}


def test_turn_view_emits_structured_cards_beside_the_digest():
    """F-018. `feed_digest.items` is display strings truncated to 48 chars, so anything
    GRADING a drop got `[item] ALD / New Balance 475` and could not name the price, the
    brand or the retailer. `cards` carries the same feed unabbreviated. Additive: the
    digest is asserted unchanged here so the human-facing surface cannot regress."""
    from mart_mcp.server import _turn_view

    view = _turn_view(_FakeMart(), None)

    assert view["feed_digest"]["items"][0] == "[look] Rugged-Casual Fall"
    assert view["feed_digest"]["items"][1] == "[item] ALD / New Balance 475"

    cards = view["cards"]
    assert [c["type"] for c in cards] == ["look", "item", "item", "item"]
    nb = cards[1]
    assert nb["title"] == "ALD / New Balance 475"  # normalised, and NOT truncated
    assert (nb["brand"], nb["price"], nb["url"]) == ("New Balance", "$140", "https://nb.example/475")


def test_a_look_carries_no_commerce_keys_and_a_bare_entry_carries_none_either():
    """The rows are SPARSE, and that is load-bearing rather than tidiness.

    The harness's `_looks_like_card` tests key PRESENCE for the commerce fields
    (`"brand" in row`), not truthiness. Emitting `"brand": None` on a look would make an
    outfit read as a purchasable product with no price, no brand and no url — the exact
    false card F-018 exists to prevent. A look's ITEMS are real products and were on
    screen, so they ride along nested."""
    from mart_mcp.server import _turn_view

    cards = _turn_view(_FakeMart(), None)["cards"]
    look, bare = cards[0], cards[3]

    for key in ("brand", "price", "url", "image_url", "engine", "seller_domain"):
        assert key not in look, f"look must not carry {key}"
        assert key not in bare, f"an entry with no commerce data must not carry {key}"

    assert look["look_id"] == "L1"
    assert [i["title"] for i in look["items"]] == ["Filson Mackinaw Cruiser", "Levi's 501"]
    assert look["items"][0]["url"] == "https://filson.example/x"


def test_the_harness_reads_the_cards_the_digest_could_not_give_it():
    """The seam this exists to close, asserted against the REAL harness predicate rather
    than a local copy of it — a duplicated rule drifts and then agrees with itself.

    `extract_cards` looks for a `cards` key first, so nothing on the harness side changed
    and `_looks_like_card` was not loosened. Skipped when the harness deps are absent:
    CI runs pytest from `backend/`, and `harness/` is not part of that install."""
    import sys
    from pathlib import Path

    import pytest

    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    pytest.importorskip("mcp", reason="harness MCP client deps not installed")
    from harness.mart_loop import extract_cards

    from mart_mcp.server import _turn_view

    cards = extract_cards(_turn_view(_FakeMart(), None))

    assert [c["title"] for c in cards] == ["ALD / New Balance 475", "Drake's Games Blazer"]
    assert all(c.get("price") and c.get("url") for c in cards)
