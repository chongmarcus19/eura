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
    m = _mart()
    m.away["streetwear"] = 1
    eff = m.effective_profile()
    assert "less streetwear" in eff["preferences"] and "streetwear" not in eff["rejections"]
    m.away["streetwear"] = PROMOTE_THRESHOLD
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


def test_feedback_prompt_routes_brand_negative_to_soft_away():
    # CD #229 D3: explicit brand-negative language is the SOLE brand-demote trigger, and it's
    # SOFT — the prompt sends it to `away`, not the hard `target_negative` bucket.
    p = build_feedback_prompt("x")
    assert "brand-negative" in p and "stop showing me Nike" in p


def test_repeated_feedback_compounds_to_hard_avoid():
    m = _mart(feedback_completer=_const(json.dumps({"away": ["streetwear"]})))

    async def go():
        await m.apply_feedback("less streetwear")
        eff1 = m.effective_profile()
        await m.apply_feedback("less streetwear")
        return eff1, m.effective_profile()

    eff1, eff2 = asyncio.run(go())
    assert "less streetwear" in eff1["preferences"]  # one = soft
    assert "streetwear" in eff2["rejections"]  # two = promoted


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


def test_positive_adds_affinity_saves_and_accumulates():
    # CD #207 P0-B: a gesture ACCUMULATES — state (affinity + saved) lands immediately, but
    # the feed does NOT regen per-tap (the drop folds signals in later).
    m = _mart()
    turn = asyncio.run(m.apply_signal("positive", "white sneakers"))
    assert turn["kind"] == "positive" and turn["regenerated"] is False
    assert len(m.saved_collection) == 1
    assert "white sneakers" in m.saved_collection[0]["title"]
    assert m.toward  # affinity strengthened on the card's brand
    assert m.dirty is True  # marked for the next drop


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
        turn = await m.apply_signal("interest", "white sneakers")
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
        await m.apply_signal("positive", "white sneakers")
        await m.apply_signal("positive", "white sneakers")  # same card -> no dup

    asyncio.run(go())
    assert len(m.saved_collection) == 1
    assert m.remove_saved("white sneakers") is True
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

    _seed_tool_session(server, "dev", feedback_completer=_const(json.dumps({"away": ["streetwear"]})))

    async def go():
        await server.mart_surface(feedback="less streetwear", persona_id="dev")
        await server.mart_surface(feedback="less streetwear", persona_id="dev")  # compounds
        return await server.mart_surface(signal="positive", card="white sneakers", persona_id="dev")

    out = asyncio.run(go())
    assert out["signal"] == "positive"
    assert "streetwear" in out["state"]["rejected"]  # two feedbacks promoted it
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
    assert "Mart activity" in html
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
    assert "Mart activity" in html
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
    assert "Mart activity" in html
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
    assert "old-money" in sig["toward"] and "loafers" in sig["toward"]
    assert "belts" not in sig["toward"]
    assert sig["away"] == ["streetwear"]  # demote even when promoted
    assert sig["drop"] == ["Nike"]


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
