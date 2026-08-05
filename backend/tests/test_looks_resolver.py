"""Unit tests for the set-aware look resolver (piece 2, board #149).

Offline + deterministic: a fake search_fn is injected and the resolver runs through
`raw_serpapi` with with_taste=False, so there's no SerpAPI, no LLM, no brand graph.
That's the right boundary — the engine itself is covered by test_mart_harness; here we
test the RESOLVER's own logic: role -> spec mapping, palette -> color, parallel resolve,
and SET assembly. (Real runs use brand_gate_filtered; that's the live eyeball step.)

Run:  cd backend && pytest tests/test_looks_resolver.py -q
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import pytest

from services.mart.harness import looks as looks_mod
from services.mart.harness.engine import resolve_config
from services.mart.harness.looks import Look, append_look_records
from services.mart.harness.looks_intake import to_look_record
from services.mart.harness.looks_resolver import (
    COLOR_TERMS,
    SHIP_CONFIG,
    color_match,
    engine_color,
    primary_color,
    resolve_look,
    resolve_look_by_id,
    role_to_spec,
)


# R4 Pass A (7b): nordstrom.com moved ok -> mass on Marcus's ruling, and `_apply_source_quality`
# retailer-ranks mass below clean. Every fixture here used it as a NEUTRAL retailer, so the whole
# file was silently testing the tier instead of the resolver. huckberry.com is the clean stand-in.
def _raw(title, brand="Acme", price="$50", source="huckberry.com", extensions=None):
    return {
        "product_id": "p",
        "title": title,
        "brand": brand,
        "price": price,
        "currency": "USD",
        "source": source,
        "product_url": f"https://{source}/p",
        "image_url": "",
        "extensions": extensions or [],
    }


def _fake_search(results):
    def _fn(query, brands, max_results, start, max_price=None):
        return results[:max_results]

    return _fn


def _query_aware_empty(marker):
    """Returns a product per call EXCEPT when `marker` is in the query (-> empty)."""

    def _fn(query, brands, max_results, start, max_price=None):
        if marker in query.lower():
            return []
        return [_raw(f"{query} item")]

    return _fn


def _look(roles=None, palette="earthy warm rust olive"):
    return Look.from_dict(
        {
            "look_id": "test_look",
            "name": "Test",
            "taste_lane": "rugged-casual",
            "taste_tags": ["outdoor", "workwear"],  # R3 Pass F item 6: required in a set FILE
            "palette": palette,
            "roles": roles
            or [
                {
                    "slot": "outer",
                    "canonical_category": "outerwear",
                    "descriptor": "flannel overshirt",
                    "palette_hint": "rust olive",
                    "required": True,
                    "eura_pov": "heavy",
                },
                {
                    "slot": "base",
                    "canonical_category": "tees",
                    "descriptor": "heavyweight tee",
                    "palette_hint": "ecru",
                    "required": True,
                    "eura_pov": "plain",
                },
                {
                    "slot": "feet",
                    "canonical_category": "boots",
                    "descriptor": "moc-toe boots",
                    "palette_hint": "amber leather",
                    "required": True,
                    "eura_pov": "amber",
                },
                {
                    "slot": "accent",
                    "canonical_category": "accessories",
                    "descriptor": "leather belt",
                    "palette_hint": "brown",
                    "required": False,
                    "eura_pov": "match boot",
                },
            ],
            "eura_pov": "the look",
        }
    )


_ROLE_TEE = {
    "slot": "base",
    "canonical_category": "tees",
    "descriptor": "heavyweight tee",
    "palette_hint": "ecru",
    "required": True,
    "eura_pov": "plain",
}


# === primary_color ==============================================================


def test_primary_color_first_match():
    assert primary_color("rust / faded olive plaid") == "rust"


def test_primary_color_fallback_to_second_text():
    assert primary_color("", "earthy warm navy") == "navy"


def test_primary_color_none_when_no_color_word():
    assert primary_color("nothing recognizable here") is None


def test_color_terms_are_lowercase_single_tokens():
    assert all(c == c.lower() and " " not in c for c in COLOR_TERMS)


# === role_to_spec ===============================================================


def test_role_to_spec_folds_color_into_query_not_constraints():
    lk = _look()
    spec = role_to_spec(lk, lk.roles[0], taste_identity="rugged-casual", tier="accessible", color="brown")
    assert spec.intent == "vouched"
    assert spec.category == "outerwear"
    assert spec.query == "brown flannel overshirt"  # color biases the query (#163)
    assert "color" not in spec.constraints  # NOT a hard constraint anymore — post-hoc re-rank handles it
    assert "budget_max" not in spec.constraints
    assert spec.user_context == {"taste_identity": "rugged-casual", "budget_tier": "accessible", "gender": "men"}
    assert spec.rationale == "heavy"


def test_role_to_spec_no_color_leaves_query_plain():
    lk = _look()
    spec = role_to_spec(lk, lk.roles[0], taste_identity="x", tier="accessible", color=None)
    assert spec.query == "flannel overshirt"
    assert "color" not in spec.constraints


def test_engine_color_palette_band_fallback():
    # role has no recognizable color, but the look's palette band does -> use it
    lk = _look(
        roles=[
            {
                "slot": "base",
                "canonical_category": "tees",
                "descriptor": "tee",
                "palette_hint": "soft",
                "required": True,
                "eura_pov": "x",
            }
        ],
        palette="muted navy and cream",
    )
    assert engine_color(lk.roles[0], lk) == "navy"


# === engine_color normalization + override (Fix 1) ==============================


def test_engine_color_normalizes_exotic_tokens():
    # rust/ecru/amber rarely appear in titles -> normalized to a common color.
    lk = _look(
        roles=[
            {
                "slot": "outer",
                "canonical_category": "outerwear",
                "descriptor": "x",
                "palette_hint": "rust",
                "required": True,
                "eura_pov": "p",
            }
        ]
    )
    assert engine_color(lk.roles[0], lk) == "brown"
    lk2 = _look(
        roles=[
            {
                "slot": "base",
                "canonical_category": "tees",
                "descriptor": "x",
                "palette_hint": "ecru",
                "required": True,
                "eura_pov": "p",
            }
        ]
    )
    assert engine_color(lk2.roles[0], lk2) == "cream"


def test_engine_color_passes_common_tokens_through():
    lk = _look(
        roles=[
            {
                "slot": "base",
                "canonical_category": "tees",
                "descriptor": "x",
                "palette_hint": "navy",
                "required": True,
                "eura_pov": "p",
            }
        ]
    )
    assert engine_color(lk.roles[0], lk) == "navy"  # already title-friendly, unchanged


def test_search_color_override_wins():
    lk = _look(
        roles=[
            {
                "slot": "outer",
                "canonical_category": "outerwear",
                "descriptor": "x",
                "palette_hint": "rust",
                "required": True,
                "eura_pov": "p",
                "search_color": "burnt orange",
            }
        ]
    )
    # explicit override beats the derived+normalized token
    assert engine_color(lk.roles[0], lk) == "burnt orange"
    spec = role_to_spec(lk, lk.roles[0], taste_identity="x", tier="accessible", color="burnt orange")
    assert spec.query.startswith("burnt orange ")
    assert "color" not in spec.constraints


# === color_match (post-hoc, #163) ===============================================


def test_color_match_via_extensions_when_title_has_no_color():
    assert color_match({"title": "AE Laidback Luxe Hoodie", "extensions": ["Black"]}, "black") is True


def test_color_match_via_title():
    assert color_match({"title": "navy merino crew", "extensions": []}, "navy") is True


def test_color_match_family_widens_recall():
    assert color_match({"title": "tan suede chukka", "extensions": []}, "brown") is True  # tan in the brown family


def test_color_match_miss():
    assert color_match({"title": "black combat boots", "extensions": []}, "brown") is False


def test_color_match_no_target_is_true():
    assert color_match({"title": "anything"}, None) is True


# === ship config has the budget cap (Fix 3) =====================================


def test_ship_config_is_filtered_plus_budget_cap():
    assert SHIP_CONFIG == "brand_gate_filtered_budget"
    cfg = resolve_config(SHIP_CONFIG)
    # keeps ALL ship behavior (substitution is the taste!=budget routing looks need) AND adds the cap
    assert cfg.budget_cap is True
    assert cfg.budget_substitution is True
    assert cfg.knowledge_rules is True
    assert cfg.brand_gate is True and cfg.constraint_filter is True


# === resolve_look (offline) =====================================================


def test_resolve_look_assembles_full_set():
    lk = _look()
    res = asyncio.run(
        resolve_look(
            lk,
            taste_identity="rugged-casual",
            tier="accessible",
            config="raw_serpapi",
            search_fn=_fake_search([_raw("an item")]),
            with_taste=False,
        )
    )
    assert [r["slot"] for r in res["roles"]] == ["outer", "base", "feet", "accent"]  # parallel, all present
    assert all(r["covered"] for r in res["roles"])
    assert res["set"]["role_total"] == 4 and res["set"]["covered"] == 4
    assert res["set"]["required_total"] == 3 and res["set"]["required_covered"] == 3
    assert res["set"]["complete"] is True
    assert res["set"]["mean_role_score"] is not None
    outer = next(r for r in res["roles"] if r["slot"] == "outer")
    assert outer["product"]["title"] == "an item"
    assert outer["color_target"] == "brown"  # normalized from "rust"; biased the query + re-rank
    assert outer["on_color"] is False  # "an item" has no brown signal -> flagged downstream
    assert outer["eura_pov"] == "heavy"


_BOOT_ROLE = [
    {
        "slot": "feet",
        "canonical_category": "boots",
        "descriptor": "boots",
        "palette_hint": "amber",
        "required": True,
        "eura_pov": "x",
    }
]


def test_resolve_look_drops_rejected_brand_from_role():
    """Re-audit board #330: a look role is now reaction-signal aware. With the user's 'Timberland'
    rejection in mart_signals, the Timberland candidate is dropped and the role resolves to the
    other brand — the look reshapes on the reaction instead of shipping a rejected brand."""
    lk = _look(roles=_BOOT_ROLE)
    fake = _fake_search([_raw("6-inch premium boot", brand="Timberland"), _raw("iron ranger boot", brand="Red Wing")])
    res = asyncio.run(
        resolve_look(
            lk,
            taste_identity="x",
            tier="accessible",
            config="raw_serpapi",
            search_fn=fake,
            with_taste=False,
            mart_signals={"drop": ["Timberland"]},
        )
    )
    assert res["roles"][0]["product"]["brand"] == "Red Wing", "rejected Timberland must leave the look role"


def test_resolve_look_without_signals_is_unchanged():
    """No signals -> the taste-sourcing pass is skipped, so resolution is byte-identical to today
    (the engine-first pick stays). This is what keeps the frozen look measurement untouched."""
    lk = _look(roles=_BOOT_ROLE)
    fake = _fake_search([_raw("6-inch premium boot", brand="Timberland"), _raw("iron ranger boot", brand="Red Wing")])
    res = asyncio.run(
        resolve_look(lk, taste_identity="x", tier="accessible", config="raw_serpapi", search_fn=fake, with_taste=False)
    )
    assert res["roles"][0]["product"]["brand"] == "Timberland", "no signal -> engine-first pick, unchanged"


def test_resolve_look_reranks_to_color_match_over_engine_first():
    # feet wants amber -> normalized brown. Engine returns a BLACK boot first, a TAN boot
    # second; the post-hoc re-rank should pick the TAN (brown family), not the engine-first black.
    lk = _look(
        roles=[
            {
                "slot": "feet",
                "canonical_category": "boots",
                "descriptor": "boots",
                "palette_hint": "amber",
                "required": True,
                "eura_pov": "x",
            }
        ]
    )
    fake = _fake_search([_raw("black combat boots"), _raw("tan leather boots")])
    res = asyncio.run(
        resolve_look(lk, taste_identity="x", tier="accessible", config="raw_serpapi", search_fn=fake, with_taste=False)
    )
    feet = res["roles"][0]
    assert feet["color_target"] == "brown"
    assert feet["on_color"] is True
    assert "tan" in feet["product"]["title"]  # matched pick, not the engine-first black


def test_resolve_look_color_match_via_extensions():
    # title has NO color, but the extensions chip does -> still matches (the #163 unlock)
    lk = _look(
        roles=[
            {
                "slot": "base",
                "canonical_category": "tees",
                "descriptor": "tee",
                "palette_hint": "navy",
                "required": True,
                "eura_pov": "x",
            }
        ]
    )
    fake = _fake_search([_raw("AE Heavyweight Tee", extensions=["Navy", "Cotton"])])
    res = asyncio.run(
        resolve_look(lk, taste_identity="x", tier="accessible", config="raw_serpapi", search_fn=fake, with_taste=False)
    )
    assert res["roles"][0]["on_color"] is True


def test_resolve_look_uncovered_required_role_marks_incomplete():
    lk = _look()
    lk.roles[2].descriptor = "zzz nothing"  # feet (required) -> forced empty
    res = asyncio.run(
        resolve_look(
            lk,
            taste_identity="x",
            tier="accessible",
            config="raw_serpapi",
            search_fn=_query_aware_empty("zzz"),
            with_taste=False,
        )
    )
    feet = next(r for r in res["roles"] if r["slot"] == "feet")
    assert feet["covered"] is False and feet["product"] is None
    assert res["set"]["complete"] is False
    assert res["set"]["required_covered"] == 2 and res["set"]["required_total"] == 3


def test_resolve_look_junk_resale_only_role_goes_uncovered():
    # CD Pass C (C3): a role whose ONLY candidate is a random-reseller P2P listing (eBay) must
    # go UNCOVERED, not ship a stranger's secondhand listing (the R1 eBay-watch leak). Look roles
    # resolve with allow_backfill=False, so the source-quality DROP is hard — no floor re-admit.
    lk = _look(
        roles=[
            {
                "slot": "feet",
                "canonical_category": "boots",
                "descriptor": "boots",
                "required": True,
                "eura_pov": "x",
            }
        ]
    )
    fake = _fake_search([_raw("secondhand boots", source="ebay.com")])
    res = asyncio.run(
        resolve_look(lk, taste_identity="x", tier="accessible", config="raw_serpapi", search_fn=fake, with_taste=False)
    )
    feet = res["roles"][0]
    assert feet["covered"] is False and feet["product"] is None  # dropped, not floor-backfilled
    assert res["set"]["complete"] is False


def test_apply_source_quality_backfill_divergence():
    # CD Pass C: the look path passes allow_backfill=False (hard drop); the feed/shop paths keep
    # the default allow_backfill=True (floor keeps a slot filled). Pin BOTH on the same junk-only
    # pool so flipping either default is caught. Junk = an eBay P2P listing.
    from services.mart.harness.engine import Product, _apply_source_quality

    junk_only = [Product.from_raw(_raw("secondhand watch", source="ebay.com"))]
    assert _apply_source_quality(junk_only, min_results=1, allow_backfill=False) == []  # look path
    assert len(_apply_source_quality(junk_only, min_results=1)) == 1  # default (feed/shop): floor keeps it


def test_resolve_look_keeps_clean_source_over_junk_resale():
    # C3 control: when a clean retailer coexists with the junk resale, the clean one is picked
    # (the junk is dropped) — the role stays covered.
    lk = _look(
        roles=[
            {
                "slot": "feet",
                "canonical_category": "boots",
                "descriptor": "boots",
                "required": True,
                "eura_pov": "x",
            }
        ]
    )
    fake = _fake_search([_raw("resale boots", source="ebay.com"), _raw("clean boots", source="huckberry.com")])
    res = asyncio.run(
        resolve_look(lk, taste_identity="x", tier="accessible", config="raw_serpapi", search_fn=fake, with_taste=False)
    )
    feet = res["roles"][0]
    assert feet["covered"] is True
    assert "clean" in feet["product"]["title"]


def test_resolve_look_optional_role_uncovered_still_complete():
    lk = _look()
    lk.roles[3].descriptor = "zzz belt"  # accent is OPTIONAL -> empty shouldn't break completeness
    res = asyncio.run(
        resolve_look(
            lk,
            taste_identity="x",
            tier="accessible",
            config="raw_serpapi",
            search_fn=_query_aware_empty("zzz"),
            with_taste=False,
        )
    )
    accent = next(r for r in res["roles"] if r["slot"] == "accent")
    assert accent["covered"] is False
    assert res["set"]["complete"] is True  # all REQUIRED roles still filled


# === vision color deep-check (board #166) =======================================


def _raw_img(title, image_url="https://img/p.jpg", extensions=None):
    """A search result with an image_url and a bare title (no color word) so TEXT
    color_match fails and the vision deep-check is the only thing that can confirm."""
    r = _raw(title, extensions=extensions)
    r["image_url"] = image_url
    return r


def _vision_fn(color, *, wash="n/a", logo="none", confidence=0.9):
    """Injected fake gpt-4o-mini checker: ignores bytes, reports a fixed garment read."""

    def _fn(image_bytes, target_color):
        return {"color": color, "wash": wash, "logo_loudness": logo, "confidence": confidence}

    return _fn


_ROLE_FEET_BROWN = {
    "slot": "feet",
    "canonical_category": "boots",
    "descriptor": "boots",
    "palette_hint": "amber",  # -> normalized "brown"
    "required": True,
    "eura_pov": "x",
}


def test_resolve_look_vision_flips_on_color_when_text_fails(monkeypatch):
    # Pick FAILS text color_match (bare title "leather boots", no extensions) but the image
    # vision-confirms an on-family color (target brown, vision "cognac") -> on_color flips,
    # provenance is "vision", and the vision metadata block is attached. Selection unchanged.
    import services.mart.harness.vision_color as vc

    monkeypatch.setattr(vc, "_fetch_image", lambda url, **k: b"IMG")
    lk = _look(roles=[_ROLE_FEET_BROWN])
    fake = _fake_search([_raw_img("leather boots")])
    res = asyncio.run(
        resolve_look(
            lk,
            taste_identity="x",
            tier="accessible",
            config="raw_serpapi",
            search_fn=fake,
            with_taste=False,
            resolve_links=False,
            use_vision=True,
            vision_fn=_vision_fn("cognac", wash="rich brown", logo="subtle", confidence=0.88),
        )
    )
    feet = res["roles"][0]
    assert feet["color_target"] == "brown"
    assert feet["on_color"] is True  # text said no, vision flipped it
    assert feet["color_confirmed_by"] == "vision"
    assert feet["vision"] == {
        "vision_color": "cognac",
        "wash": "rich brown",
        "logo_loudness": "subtle",
        "confidence": 0.88,
    }
    assert feet["product"]["title"] == "leather boots"  # SAME pick — vision never re-selects


def test_resolve_look_vision_off_family_keeps_off_but_captures_meta(monkeypatch):
    # Vision runs but sees an off-family color -> on_color stays False, provenance stays
    # "unconfirmed", but the wash/logo metadata is still captured for the later board item.
    import services.mart.harness.vision_color as vc

    monkeypatch.setattr(vc, "_fetch_image", lambda url, **k: b"IMG")
    lk = _look(roles=[_ROLE_FEET_BROWN])
    res = asyncio.run(
        resolve_look(
            lk,
            taste_identity="x",
            tier="accessible",
            config="raw_serpapi",
            search_fn=_fake_search([_raw_img("leather boots")]),
            with_taste=False,
            resolve_links=False,
            use_vision=True,
            vision_fn=_vision_fn("black", logo="loud"),
        )
    )
    feet = res["roles"][0]
    assert feet["on_color"] is False
    assert feet["color_confirmed_by"] == "unconfirmed"
    assert feet["vision"]["vision_color"] == "black" and feet["vision"]["logo_loudness"] == "loud"


def test_resolve_look_vision_off_is_text_only_no_vision_key():
    # use_vision=False -> byte-for-byte current behavior: on_color from text only, no
    # vision key, provenance reflects text (unconfirmed here since text fails).
    lk = _look(roles=[_ROLE_FEET_BROWN])
    res = asyncio.run(
        resolve_look(
            lk,
            taste_identity="x",
            tier="accessible",
            config="raw_serpapi",
            search_fn=_fake_search([_raw_img("leather boots")]),
            with_taste=False,
            resolve_links=False,
            use_vision=False,
        )
    )
    feet = res["roles"][0]
    assert feet["on_color"] is False
    assert feet["color_confirmed_by"] == "unconfirmed"
    assert feet["vision"] is None


def test_resolve_look_text_match_marks_text_provenance_skips_vision(monkeypatch):
    # When text already confirms color, vision must NOT fire (no wasted call) and the
    # provenance is "text". We monkeypatch confirm_color to blow up if called.
    import services.mart.harness.vision_color as vc

    def _explode(*a, **k):
        raise AssertionError("vision should not fire when text already confirmed")

    monkeypatch.setattr(vc, "confirm_color", _explode)
    lk = _look(roles=[_ROLE_FEET_BROWN])
    # extensions chip carries the color -> text color_match succeeds
    fake = _fake_search([_raw_img("leather boots", extensions=["Tan"])])
    res = asyncio.run(
        resolve_look(
            lk,
            taste_identity="x",
            tier="accessible",
            config="raw_serpapi",
            search_fn=fake,
            with_taste=False,
            resolve_links=False,
            use_vision=True,
            vision_fn=_vision_fn("whatever"),
        )
    )
    feet = res["roles"][0]
    assert feet["on_color"] is True
    assert feet["color_confirmed_by"] == "text"
    assert feet["vision"] is None


def test_resolve_look_vision_and_links_compose_on_same_role(monkeypatch):
    # #166 vision + #167 retailer-link are BOTH post-assembly passes over the same role.
    # Run them together: the role must end up with the vision flip (on role dict) AND the
    # real PDP (on product dict) — neither pass clobbers the other's fields.
    import services.mart.harness.vision_color as vc

    monkeypatch.setattr(vc, "_fetch_image", lambda url, **k: b"IMG")
    lk = _look(roles=[_ROLE_FEET_BROWN])
    fake = _fake_search([_raw_tok("leather boots", "TOK")])  # bare title -> text color fails; has token+image
    resolver = _link_resolver({"TOK": {"link": "https://realstore.com/pdp", "thumbnails": []}})
    res = asyncio.run(
        resolve_look(
            lk,
            taste_identity="x",
            tier="accessible",
            config="raw_serpapi",
            search_fn=fake,
            with_taste=False,
            use_vision=True,
            vision_fn=_vision_fn("cognac", wash="rich brown", logo="none", confidence=0.9),
            link_resolver=resolver,
        )
    )
    role = res["roles"][0]
    # vision (#166) survives:
    assert role["on_color"] is True and role["color_confirmed_by"] == "vision"
    assert role["vision"]["vision_color"] == "cognac"
    # retailer link (#167) survives on the SAME role's product:
    assert role["product"]["retailer_url"] == "https://realstore.com/pdp"
    assert role["product"]["url"] == "https://realstore.com/pdp"


def test_resolve_look_vision_noop_when_confirm_returns_none(monkeypatch):
    # use_vision=True but confirm_color can't help (keyless checker / no usable image) -> it
    # returns None. on_color stays the text value, provenance "unconfirmed", vision=None, no
    # crash. The prod-without-OpenAI-key / unfetchable-image degradation path.
    import services.mart.harness.vision_color as vc

    monkeypatch.setattr(vc, "confirm_color", lambda *a, **k: None)
    lk = _look(roles=[_ROLE_FEET_BROWN])
    res = asyncio.run(
        resolve_look(
            lk,
            taste_identity="x",
            tier="accessible",
            config="raw_serpapi",
            search_fn=_fake_search([_raw_img("leather boots")]),
            with_taste=False,
            resolve_links=False,
            use_vision=True,
            vision_fn=_vision_fn("cognac"),
        )
    )
    feet = res["roles"][0]
    assert feet["on_color"] is False
    assert feet["color_confirmed_by"] == "unconfirmed"
    assert feet["vision"] is None


# === resolve_look_by_id =========================================================


def test_resolve_by_id_unknown_raises(tmp_path, monkeypatch):
    monkeypatch.setattr(looks_mod, "_LOOKS_DIR", tmp_path)
    with pytest.raises(ValueError, match="unknown look_id"):
        asyncio.run(
            resolve_look_by_id(
                "nope",
                taste_identity="x",
                tier="accessible",
                config="raw_serpapi",
                search_fn=_fake_search([]),
                with_taste=False,
            )
        )


def test_resolve_by_id_loads_and_resolves(tmp_path, monkeypatch):
    monkeypatch.setattr(looks_mod, "_LOOKS_DIR", tmp_path)
    append_look_records([to_look_record(_look().to_dict())], set_id="eura_mart_looks")
    res = asyncio.run(
        resolve_look_by_id(
            "test_look",
            taste_identity="rugged-casual",
            tier="accessible",
            set_id="eura_mart_looks",
            config="raw_serpapi",
            search_fn=_fake_search([_raw("y")]),
            with_taste=False,
        )
    )
    assert res["look_id"] == "test_look" and res["set"]["role_total"] == 4


# === retailer-link enrichment (board #167) ======================================


def _raw_tok(title, token, source="huckberry.com"):
    """A search result carrying an immersive_token + a Google-Shopping interstitial url."""
    return {
        "product_id": "p",
        "title": title,
        "brand": "Acme",
        "price": "$50",
        "currency": "USD",
        "source": source,
        "product_url": f"https://google.com/search?ibp=oshop&{title.replace(' ', '')}",
        "image_url": "front.jpg",
        "extensions": [],
        "immersive_token": token,
    }


def _link_resolver(mapping):
    """token -> {'link':..,'thumbnails':[..]} ; missing token -> None (mirrors the SerpAPI resolver)."""

    def _fn(token):
        return mapping.get(token)

    return _fn


def test_summary_carries_immersive_token_for_enrichment():
    # _summary must surface the token (else enrichment is a silent no-op on every role).
    lk = _look(roles=[_ROLE_TEE])
    res = asyncio.run(
        resolve_look(
            lk,
            taste_identity="x",
            tier="accessible",
            config="raw_serpapi",
            search_fn=_fake_search([_raw_tok("Heavyweight Tee", "TOK")]),
            with_taste=False,
            resolve_links=False,  # isolate the token-plumbing assertion
        )
    )
    assert res["roles"][0]["product"]["immersive_token"] == "TOK"


def test_resolve_look_enriches_role_links_with_real_pdp():
    # Stub resolver returns real PDPs -> every role's google interstitial is repointed and
    # retailer_url is populated (no longer null), exactly as retailer_links does for feed.
    lk = _look()
    fake = _fake_search([_raw_tok("an item", "TOK")])
    resolver = _link_resolver({"TOK": {"link": "https://realstore.com/pdp", "thumbnails": []}})
    res = asyncio.run(
        resolve_look(
            lk,
            taste_identity="rugged-casual",
            tier="accessible",
            config="raw_serpapi",
            search_fn=fake,
            with_taste=False,
            link_resolver=resolver,
        )
    )
    for r in res["roles"]:
        p = r["product"]
        assert p["url"] == "https://realstore.com/pdp", f"{r['slot']} url not repointed"
        assert p["retailer_url"] == "https://realstore.com/pdp", f"{r['slot']} retailer_url still null"
        assert "google.com/search?ibp=oshop" not in (p["url"] or "")


def test_resolve_look_link_resolution_off_keeps_google_interstitial():
    lk = _look(roles=[_ROLE_TEE])
    res = asyncio.run(
        resolve_look(
            lk,
            taste_identity="x",
            tier="accessible",
            config="raw_serpapi",
            search_fn=_fake_search([_raw_tok("Tee", "TOK")]),
            with_taste=False,
            resolve_links=False,
        )
    )
    p = res["roles"][0]["product"]
    assert "google.com/search?ibp=oshop" in p["url"]
    assert p["retailer_url"] is None  # unresolved -> stays null


def test_resolve_look_no_resolver_is_graceful_noop():
    # Default-on enrichment with a None resolver (keyless env) must degrade to current
    # behavior: Google links kept, retailer_url null, no error.
    lk = _look(roles=[_ROLE_TEE])
    res = asyncio.run(
        resolve_look(
            lk,
            taste_identity="x",
            tier="accessible",
            config="raw_serpapi",
            search_fn=_fake_search([_raw_tok("Tee", "TOK")]),
            with_taste=False,
            resolve_links=True,
            link_resolver=None,  # no key -> default_link_resolver() is None -> no-op
        )
    )
    p = res["roles"][0]["product"]
    assert "google.com/search?ibp=oshop" in p["url"]
    assert p["retailer_url"] is None


def test_resolve_look_untokened_role_is_left_untouched():
    # A role whose pick has no immersive_token keeps its Google link even when others resolve.
    lk = _look(roles=[_ROLE_TEE])
    res = asyncio.run(
        resolve_look(
            lk,
            taste_identity="x",
            tier="accessible",
            config="raw_serpapi",
            search_fn=_fake_search([_raw_tok("Tee", "")]),  # empty token
            with_taste=False,
            link_resolver=_link_resolver({"TOK": {"link": "https://realstore.com/pdp"}}),
        )
    )
    p = res["roles"][0]["product"]
    assert "google.com/search?ibp=oshop" in p["url"]
    assert p["retailer_url"] is None


# --- CD #233 item 1: look-resolution source quality (floor-backed resale drop) ---


def _one_role_look():
    return _look(
        roles=[
            {
                "slot": "outer",
                "canonical_category": "outerwear",
                "descriptor": "flannel overshirt",
                "palette_hint": "",  # no color target -> isolate the source-quality effect
                "required": True,
                "eura_pov": "heavy",
            }
        ],
        palette="",
    )


def test_resolve_look_drops_resale_pick():
    # A Poshmark reseller listing must not become a role's pick when a clean retailer of the
    # same product is available (the #216 Todd Snyder/Poshmark case; looks had zero handling).
    fake = _fake_search(
        [
            _raw("Filson Mackinaw", brand="Filson", source="poshmark.com"),
            _raw("Filson Mackinaw Cruiser", brand="Filson", source="filson.com"),
        ]
    )
    res = asyncio.run(
        resolve_look(
            _one_role_look(),
            taste_identity="workwear",
            tier="accessible",
            config="raw_serpapi",
            search_fn=fake,
            with_taste=False,
            resolve_links=False,
            use_vision=False,
        )
    )
    pick = res["roles"][0]["product"]
    assert pick is not None
    assert pick["source"] == "filson.com"  # resale dropped, clean pick chosen


def test_resolve_look_floor_keeps_resale_when_only_source():
    # Every candidate is resale -> the floor keeps the slot filled rather than empty.
    fake = _fake_search(
        [
            _raw("Kapital Ring Coat", brand="Kapital", source="grailed.com"),
            _raw("Kapital Boro", brand="Kapital", source="poshmark.com"),
        ]
    )
    res = asyncio.run(
        resolve_look(
            _one_role_look(),
            taste_identity="workwear",
            tier="accessible",
            config="raw_serpapi",
            search_fn=fake,
            with_taste=False,
            resolve_links=False,
            use_vision=False,
        )
    )
    assert res["roles"][0]["product"] is not None  # never emptied when resale is all there is


def test_resolve_look_source_quality_off_keeps_resale():
    # source_quality=False -> today's behavior: the resale listing can lead.
    fake = _fake_search(
        [
            _raw("Filson Mackinaw", brand="Filson", source="poshmark.com"),
            _raw("Filson Mackinaw Cruiser", brand="Filson", source="filson.com"),
        ]
    )
    res = asyncio.run(
        resolve_look(
            _one_role_look(),
            taste_identity="workwear",
            tier="accessible",
            config="raw_serpapi",
            search_fn=fake,
            with_taste=False,
            resolve_links=False,
            use_vision=False,
            source_quality=False,
        )
    )
    assert res["roles"][0]["product"]["source"] == "poshmark.com"  # engine-first, not dropped


# ---------------------------------------------------------------------------
# R3 Pass F (item 7, defect N1) — the continuous ledger reaches look ROLES.
# ---------------------------------------------------------------------------


def test_an_eliminated_brand_does_not_ship_inside_a_look():
    """N1: `role_to_spec` built `user_context` with taste_identity / budget_tier / gender /
    mart_signals and NOT `mart_scores` — the key `engine._apply_taste_sourcing` actually reads. So
    inside a look, brand_scores and tag_scores were both empty, the elimination predicate could
    never fire, and `_taste_tier` degenerated to the shipped ternary.

    The user-visible shape of that: the standalone half of a drop correctly dropped a brand the
    user had eliminated, while the look half shipped it as a piece of an outfit."""
    lk = _look(roles=_BOOT_ROLE)
    # The brand rides in the TITLE, as it does in real SerpAPI rows — `brand` there is the
    # retailer, which is why `_score_slug` resolves through `resolve_brand` rather than reading it.
    fake = _fake_search(
        [
            # "Huckberry", not "Nordstrom": the point is a RETAILER sitting in the brand field, and
            # nordstrom is a MASS name since R4 Pass A (7b), which would demote both rows and make
            # this test about tiering rather than about elimination.
            _raw("Timberland 6-inch premium boot", brand="Huckberry"),
            _raw("Red Wing iron ranger boot", brand="Huckberry"),
        ]
    )
    res = asyncio.run(
        resolve_look(
            lk,
            taste_identity="x",
            tier="accessible",
            config="raw_serpapi",
            search_fn=fake,
            with_taste=False,
            mart_scores={"brand": {"timberland": -10.0}, "tag": {}},
        )
    )
    assert "Red Wing" in res["roles"][0]["product"]["title"], "an eliminated brand must not ship as a look piece"


def test_a_scores_only_ledger_still_opens_the_taste_sourcing_gate():
    """THE TRAP THIS PASS WAS TOLD TO EXPECT. `_apply_signals` tested `mart_signals` alone, so a
    user whose ledger is scores-only — everything typed, nothing in the legacy free-text buckets —
    read as signal-less. The pass would never run and item 7's whole wiring would report a clean
    zero indistinguishable from working correctly.

    Same class as the `drop_exact` hole the SIGNAL_KEYS comment documents, one level up."""
    lk = _look(roles=_BOOT_ROLE)
    fake = _fake_search(
        [
            # "Huckberry", not "Nordstrom": the point is a RETAILER sitting in the brand field, and
            # nordstrom is a MASS name since R4 Pass A (7b), which would demote both rows and make
            # this test about tiering rather than about elimination.
            _raw("Timberland 6-inch premium boot", brand="Huckberry"),
            _raw("Red Wing iron ranger boot", brand="Huckberry"),
        ]
    )
    res = asyncio.run(
        resolve_look(
            lk,
            taste_identity="x",
            tier="accessible",
            config="raw_serpapi",
            search_fn=fake,
            with_taste=False,
            mart_signals={},  # EMPTY — the whole point
            mart_scores={"brand": {"timberland": -10.0}},
        )
    )
    assert "Red Wing" in res["roles"][0]["product"]["title"]


def test_role_specs_carry_both_taste_channels():
    """The wiring itself, at the seam: whatever the engine reads has to be ON the spec."""
    lk = _look(roles=_BOOT_ROLE)
    spec = role_to_spec(
        lk,
        lk.roles[0],
        taste_identity="x",
        tier="accessible",
        mart_signals={"away": ["streetwear"]},
        mart_scores={"tag": {"workwear": -5.0}},
    )
    assert spec.user_context["mart_signals"] == {"away": ["streetwear"]}
    assert spec.user_context["mart_scores"] == {"tag": {"workwear": -5.0}}


def test_the_look_carries_its_taste_tags_through_resolution():
    """R3 Pass F (item 6): `assemble_blend` orders on the look's graph tags, so they have to
    survive resolution. Without this the blend would fall back to matching the free-text lane —
    the N2 defect the tags exist to remove."""
    lk = _look(roles=_BOOT_ROLE)
    res = asyncio.run(
        resolve_look(
            lk,
            taste_identity="x",
            tier="accessible",
            config="raw_serpapi",
            search_fn=_fake_search([_raw("boot")]),
            with_taste=False,
        )
    )
    assert res["taste_tags"] == ["outdoor", "workwear"]
