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
    # R5 Pass D (31d): `budget_max` IS now stamped, per category. This assertion used to read
    # `not in` and that absence was the whole defect — `_apply_constraint_filter` returns the pool
    # untouched when the spec carries neither a colour nor a budget, so the look half had no price
    # enforcement at all while the grader printed "over-ceiling" on every drop. 44 of 118 priced
    # look-role items on disk shipped over their ceiling, one at 3.49x.
    #
    # The original note this replaces ("no flat budget_max — the gate resolves a PER-CATEGORY
    # ceiling") is honoured rather than overridden: this IS the per-category ceiling. outerwear is
    # 300 in `_CATEGORY_PRICE_BAND`, and a tees role on the same look would be 70.
    assert spec.constraints["budget_max"] == 300
    assert spec.user_context == {"taste_identity": "rugged-casual", "budget_tier": "accessible", "gender": "men"}
    assert spec.rationale == "heavy"


def test_role_to_spec_stamps_the_ceiling_per_category_not_one_flat_budget():
    """R5 Pass D (31d). The reason the ceiling was never stamped was a concern about a FLAT budget
    across roles ("boots != tee"). That concern is real and this is not that: every role resolves
    its own category band, so one look carries several different ceilings."""
    lk = _look(
        roles=[
            {"slot": "outer", "canonical_category": "outerwear", "descriptor": "overshirt", "required": True},
            {"slot": "base", "canonical_category": "tees", "descriptor": "tee", "required": True},
            {"slot": "feet", "canonical_category": "boots", "descriptor": "boot", "required": True},
        ]
    )
    caps = [role_to_spec(lk, r, taste_identity="x", tier="accessible").constraints.get("budget_max") for r in lk.roles]
    assert caps == [300, 70, 280], "each role takes its OWN category ceiling"
    assert len(set(caps)) == len(caps), "a flat budget across roles is the thing this must not be"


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
    #
    # R6 C1: the role is DROPPED after the enrichment (an unresolved Google link no longer ships),
    # so the token is asserted through `_summary` directly. The plumbing this test exists to guard
    # is `_summary`'s field whitelist, which is upstream of the drop and unchanged by it.
    from services.mart.harness.looks_resolver import _summary

    assert _summary(_raw_tok("Heavyweight Tee", "TOK"))["immersive_token"] == "TOK"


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
    # R6 C1 (board id 6, ruling 2). This test used to assert that an unresolved role KEEPS its
    # Google interstitial — which is precisely the defect C1 removes, so the assertion is inverted
    # rather than deleted. What it still guards is unchanged: with resolve_links=False the
    # enrichment does not run. What changed is what happens next — the role is dropped instead of
    # shipping a dead link that also renders the brand allowlist in its query string.
    assert res["roles"][0]["product"] is None
    assert res["roles"][0]["covered"] is False
    assert res["roles"][0]["pool_trace"]["dropped"] == "unresolved_link"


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
    # R6 C1: the enrichment still degrades gracefully (that is what this test guards); the role
    # that it could not resolve is now dropped rather than shipped with a Google link.
    assert res["roles"][0]["product"] is None
    assert res["roles"][0]["covered"] is False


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
    # R6 C1: the enrichment still degrades gracefully (that is what this test guards); the role
    # that it could not resolve is now dropped rather than shipped with a Google link.
    assert res["roles"][0]["product"] is None
    assert res["roles"][0]["covered"] is False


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
    #
    # TITLES MATCH THE ROLE (a `feet`/`boots` role) DELIBERATELY. They used to be coats, which
    # this test got away with only because nothing on the look path checked the garment. The
    # hard-gate pass added 2026-08-28 flags them `guard:flag_silhouette` and empties the role — a
    # correct drop for a reason this test is not about. Testing the SOURCE floor with a
    # wrong-garment fixture makes the assertion depend on the absence of a garment check.
    fake = _fake_search(
        [
            _raw("Kapital Moc Toe Boot", brand="Kapital", source="grailed.com"),
            _raw("Kapital Work Boot", brand="Kapital", source="poshmark.com"),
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
# R6 parity D2 — the look half had a lower floor than the drop it ships inside.
#
# The standalone half of a drop drops `low_credibility` (R4 Pass A 7a, `drop_low_credibility=True`
# on the ship config); the look path never passed the flag, so a look ROLE could carry a source the
# pieces beside it in that very drop were removed for. These pin both halves of the fix, including
# the one that costs something: NO FLOOR, so a role with nothing else goes uncovered.
# ---------------------------------------------------------------------------


def test_resolve_look_drops_low_credibility_pick():
    """SHEIN and a clean retailer for the same role.

    The pick assertion alone would NOT prove this fix: the retailer-rank demote has always sunk
    low_credibility below a clean source, so filson would lead either way. `pool_trace` is what
    separates a demote from a drop — it records the pool at each narrowing stage, and 2 -> 1 says
    the row left the pool rather than the top of it."""
    fake = _fake_search(
        [
            _raw("Flannel Overshirt", brand="Acme", source="shein.com"),
            _raw("Flannel Overshirt Heavy", brand="Filson", source="filson.com"),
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
    role = res["roles"][0]
    assert role["product"]["source"] == "filson.com"
    assert role["pool_trace"]["arrived"] == 2
    assert role["pool_trace"]["after_taste"] == 1  # dropped from the pool, not demoted within it
    assert all(a.get("source") != "shein.com" for a in role.get("alternatives") or [])


def test_resolve_look_leaves_role_uncovered_when_only_low_credibility():
    """THE COST OF THE RULING, pinned deliberately.

    Unlike the junk-resale drop above it, `drop_low_credibility` carries NO floor (board id 10
    ruling 1 — "a floor here would re-admit SHEIN in the only situation the ruling was written
    about"). So a role whose entire pool is low-credibility is OMITTED, and the look ships with
    fewer pieces — the same outcome C1 produces for a role that cannot resolve. If this test ever
    needs changing, the ruling is what changed, not the code.

    Both sources are low_credibility BY DOMAIN. An earlier draft of this test used temu.com for the
    second row and failed: temu is `junk`, a different tier that `_apply_source_quality` does not
    touch at all (the legitimacy filter owns it, and `raw_serpapi` runs without one). Worth keeping
    in the comment — "obviously bad merchant" is not one tier, and the tiers drop on different
    passes."""
    fake = _fake_search(
        [
            _raw("Flannel Overshirt", brand="Acme", source="shein.com"),
            _raw("Flannel Overshirt Two", brand="Acme", source="pillarsusa.com"),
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
    assert res["roles"][0]["product"] is None  # no pick beats a junk pick, on this tier too


def test_resolve_look_source_quality_off_keeps_low_credibility():
    # The rollback path is untouched: with the look path's own gate off, nothing is dropped.
    fake = _fake_search(
        [
            _raw("Flannel Overshirt", brand="Acme", source="shein.com"),
            _raw("Flannel Overshirt Heavy", brand="Filson", source="filson.com"),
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
    assert res["roles"][0]["product"]["source"] == "shein.com"  # engine-first, not dropped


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


# === R5 Pass D (31a / 31b) — the negative rotation channel reaches the look half ==============


def _one_role_look(category="boots", descriptor="leather boot", palette=""):
    return Look.from_dict(
        {
            "look_id": "rot_look",
            "name": "Rot",
            "taste_lane": "rugged-casual",
            "taste_tags": ["outdoor", "workwear"],
            "palette": palette,
            "roles": [
                {
                    "slot": "feet",
                    "canonical_category": category,
                    "descriptor": descriptor,
                    "required": True,
                    "eura_pov": "x",
                }
            ],
        }
    )


def _resolve(lk, fake, **kw):
    # `config` defaults to raw_serpapi (this file's offline convention) but is overridable — the
    # 31d ceiling tests need SHIP_CONFIG, which is the only one carrying constraint_filter.
    kw.setdefault("config", "raw_serpapi")
    return asyncio.run(resolve_look(lk, taste_identity="x", tier="accessible", search_fn=fake, with_taste=False, **kw))


def test_a_terminal_exclude_reaches_the_look_half():
    """R5 Pass D (31a). `build_blended_feed` has always computed the rotation lists and handed them
    only to `build_feed`; `resolve_look` did not accept them, so a product a gesture had explicitly
    rejected could still fill a look role while the standalone half of the same drop dropped it."""
    lk = _one_role_look()
    fake = _fake_search([_raw("rejected boot", brand="Acme"), _raw("fresh boot", brand="Other")])
    baseline = _resolve(lk, fake)
    assert baseline["roles"][0]["product"]["title"] == "rejected boot"

    got = _resolve(lk, fake, exclude={("rejected boot", "huckberry.com")})
    assert got["roles"][0]["product"]["title"] == "fresh boot", "the excluded product must leave the look"
    assert got["roles"][0]["pool_trace"]["after_rotation"] == 1


def test_an_exclusion_that_empties_a_role_leaves_it_uncovered_and_says_so():
    """No floor, matching the `allow_backfill=False` convention this path already uses. The role
    goes uncovered rather than shipping the rejected product — and `pool_trace` records that the
    ROTATION is where the pool went, so the loss is attributable."""
    lk = _one_role_look()
    fake = _fake_search([_raw("rejected boot")])
    got = _resolve(lk, fake, exclude={("rejected boot", "huckberry.com")})
    role = got["roles"][0]
    assert role["covered"] is False and role["product"] is None
    assert got["set"]["complete"] is False, "an uncovered required role clamps the look at ranking"
    assert role["pool_trace"] == {"arrived": 1, "after_taste": 1, "after_rotation": 0}
    assert role["rotation"]["excluded"] == 1


def test_the_demote_key_matches_an_OFF_GRAPH_brand():
    """R5 Pass D (31b) — THE CASE THAT WOULD HAVE FAILED SILENTLY.

    `_rotate_picks` keys the demote on the raw `brand` field, which is correct on the standalone
    path (build_feed passes resolve_brands=True) and wrong here, where the field still holds the
    RETAILER. So the look path passes `normalize_key(resolve_brand(p))`.

    It must NOT be `engine._score_slug`: that returns "" for anything off-graph, so every off-graph
    demote key would normalise to the empty string and match nothing — and off-graph is precisely
    the merchant class these keys exist for. This fixture is deliberately a brand the curated graph
    does not know."""
    from services.fashion.brand_graph import brand_slug
    from services.mart.harness.brands import resolve_brand

    off_graph = _raw("Kettlewell moc toe boot", brand="Kettlewell Trading Co")
    assert not brand_slug(resolve_brand(off_graph)), "fixture must be OFF-GRAPH or this tests nothing"

    lk = _one_role_look()
    fake = _fake_search([off_graph, _raw("fresh boot", brand="Other")])
    assert _resolve(lk, fake)["roles"][0]["product"]["title"] == "Kettlewell moc toe boot"

    # A rejection of (that brand, boot) must sink it below the fresh candidate.
    from services.mart.garment_vocab import canonical_garment
    from services.mart.harness.identity import normalize_key

    key = (normalize_key(resolve_brand(off_graph)), canonical_garment("Kettlewell moc toe boot"))
    assert key[1], "fixture title must carry a garment noun"
    got = _resolve(lk, fake, demote_keys={key})
    assert got["roles"][0]["product"]["title"] == "fresh boot", "an off-graph demote key must actually match"


def test_the_look_half_is_byte_identical_with_no_rotation_inputs():
    """Absent exclude/demote_keys the rotation pass does not run at all, so every frozen look
    measurement and the grader tuning are untouched."""
    lk = _one_role_look()
    fake = _fake_search([_raw("boot a"), _raw("boot b")])
    a = _resolve(lk, fake)
    b = _resolve(lk, fake, exclude=set(), demote_keys=set())
    assert a["roles"][0]["product"] == b["roles"][0]["product"]
    assert a["roles"][0]["pool_trace"] == b["roles"][0]["pool_trace"]


def test_pool_trace_records_the_stage_upstream_of_the_exclusion():
    """31d's ceiling runs INSIDE the engine, before `run_spec` returns, because it works by stamping
    `budget_max` on the spec. So it is always UPSTREAM of the exclusion and the two cannot be
    reordered. `arrived` is therefore post-ceiling: a role the ceiling narrowed and the exclusion
    then emptied is attributable to both, instead of reading as a pure exclusion failure."""
    lk = _one_role_look()
    # boots ceiling is 280; the 2x backfill cap is 560. The $900 boot is beyond both.
    fake = _fake_search([_raw("gold boot", price="$900"), _raw("plain boot", price="$120")])
    got = asyncio.run(
        resolve_look(
            lk,
            taste_identity="x",
            tier="accessible",
            config=SHIP_CONFIG,  # the real look config — constraint_filter on
            search_fn=fake,
            with_taste=False,
            exclude={("plain boot", "huckberry.com")},
        )
    )
    role = got["roles"][0]
    assert role["pool_trace"]["arrived"] == 1, "the ceiling dropped the $900 boot before the loop saw it"
    assert role["pool_trace"]["after_rotation"] == 0, "the exclusion then took the only survivor"
    assert role["covered"] is False


def test_an_uncovered_role_carries_its_reason_into_the_feed_entry():
    """R5 Pass D (31a). `pool_trace` is computed per role and `look_to_feed_entry` copies a FIXED
    field set off each role and skips roles with no product — which is exactly the role the trace
    exists to explain. So the diagnostic existed and reached no reader, which is the same
    number-with-no-audience defect this whole pass keeps finding.

    Present-only: a fully-covered look must carry no key at all, because this entry is persisted
    into `users.mart_state`."""
    from services.mart.harness.feed_blend import look_to_feed_entry

    lk = _one_role_look()
    fake = _fake_search([_raw("rejected boot")])

    covered = look_to_feed_entry(_resolve(lk, fake), None)
    assert "role_diag" not in covered, "a healthy look must not pay for this"

    lost = look_to_feed_entry(_resolve(lk, fake, exclude={("rejected boot", "huckberry.com")}), None)
    assert lost["role_diag"] == [
        {
            "slot": "feet",
            "pool": {"arrived": 1, "after_taste": 1, "after_rotation": 0},
            "rotation": {"excluded": 1, "considered": 1},
        }
    ]


def test_two_looks_sharing_an_id_do_not_collapse_onto_one_score():
    """R5 Pass D (30a). `feed_blend.assemble_blend` carries its taste scores POSITIONALLY and says
    why: a {look_id: score} dict used as the SORT's lookup collapses two looks sharing an id onto
    one key, and both then sort on whichever was computed last. That was measured there — an
    eliminated look at -10 read as 0.0 and led the feed — and look_id uniqueness is enforced
    nowhere. The selector must not reintroduce it.

    Both looks score POSITIVE here so both are eligible and the ORDER is the discriminator: with
    scores collapsed onto the shared id both read the last-written value, tie, and fall through to
    file order — which is the reverse of the input. Scored positionally they order on their own
    numbers (minimalist +0.50 capped, streetwear +0.40)."""
    from services.mart.mart_factory import _select

    def _mk(tags):
        return Look.from_dict(
            {
                "look_id": "dupe",
                "name": "Dupe",
                "taste_lane": "x",
                "taste_tags": tags,
                "palette": "",
                "roles": [{"slot": "feet", "canonical_category": "boots", "descriptor": "b", "required": True}],
            }
        )

    minimal, street = _mk(["minimalist"]), _mk(["streetwear"])
    got, trace = _select([street, minimal], "", 2, None, {"minimalist": 10.0, "streetwear": 2.0})
    assert [lk.taste_tags for lk in got] == [["minimalist"], ["streetwear"]], (
        "each look must sort on its OWN score, not on the last one written to its id"
    )
    # The REPORT dict is still keyed by id and therefore still lossy — the same accepted trade-off
    # `look_buckets` makes. What matters is that nothing DECIDES on it.
    assert set(trace["selection_scores"]) == {"dupe"}


def test_the_ceiling_serves_the_aspirational_band_and_ships_short_beyond_it():
    """R5 Pass D (31d) — MARCUS'S RULED MULTIPLIER, on the look path.

    Stamping `budget_max` hands the role to `engine._apply_constraint_filter`, whose whole point is
    that it is NOT a hard cut: with nothing in budget it re-admits the CHEAPEST violations up to
    `_BACKFILL_CEILING_MULTIPLE` (2.0 — "$600 on a $300 budget is aspirational, $1,195 is a
    different customer") and ships short past it. Enforcement that only ever dropped would delete
    the 36 measured items sitting between 1.12x and 1.73x, which is not the ruling.

    boots ceiling is 280, so the band ends at 560."""
    from services.mart.harness.engine import _BACKFILL_CEILING_MULTIPLE

    assert _BACKFILL_CEILING_MULTIPLE == 2.0, "the band this pins is Marcus's number from R4 Pass B"
    lk = _one_role_look()

    in_band = _resolve(lk, _fake_search([_raw("aspirational boot", price="$400")]), config=SHIP_CONFIG)
    assert in_band["roles"][0]["covered"] is True, "1.43x with nothing in budget is the band, not a violation"
    assert in_band["roles"][0]["product"]["title"] == "aspirational boot"

    beyond = _resolve(lk, _fake_search([_raw("gold boot", price="$900")]), config=SHIP_CONFIG)
    assert beyond["roles"][0]["covered"] is False, "3.2x is a different customer — the role ships short"
    assert beyond["roles"][0]["pool_trace"]["arrived"] == 0, "the ceiling drops it inside the engine"


def test_an_in_budget_candidate_beats_an_over_ceiling_one():
    """The control for the test above: the backfill only fires when NOTHING is in budget. With a
    compliant candidate present the over-ceiling one must not be chosen."""
    lk = _one_role_look()
    got = _resolve(
        lk,
        _fake_search([_raw("gold boot", price="$900"), _raw("plain boot", price="$120")]),
        config=SHIP_CONFIG,
    )
    assert got["roles"][0]["product"]["title"] == "plain boot"


def test_explain_look_selection_still_matches_selection_when_a_ledger_is_present():
    """`explain_look_selection` and `select_looks_for_taste` are two views of ONE computation, and
    that invariant is the reason `_select` exists. 30a added a parameter to both — a caller that
    threads the ledger into one and not the other would resurrect exactly the
    report-disagrees-with-production defect the single implementation was built to prevent."""
    from services.mart.harness.looks import get_look_set
    from services.mart.mart_factory import MART_LOOK_SET, explain_look_selection, select_looks_for_taste

    looks = get_look_set(MART_LOOK_SET)
    pivot = {"classic": 10.0, "minimalist": 5.0, "outdoor": -5.0, "workwear": -5.0}
    taste = "rugged-casual menswear, muted earthy tones, considered not fussy"
    explained = explain_look_selection(looks, taste, tag_scores=pivot)
    selected = select_looks_for_taste(looks, taste, tag_scores=pivot)
    assert explained["candidates"] == [lk.look_id for lk in selected]
    assert explained["selection_scores"]["rugged_casual_fall"] == -0.5


def test_role_diag_omits_the_rotation_key_when_rotation_was_not_what_took_the_role():
    """The present-only branch on the other side. A role lost to the source-quality drop carries its
    pool trace and NO rotation key — so a reader can tell which stage took it rather than seeing a
    rotation block of zeros on every uncovered role."""
    from services.mart.harness.feed_blend import look_to_feed_entry

    lk = _one_role_look()
    junk_only = _fake_search([_raw("secondhand boots", source="ebay.com")])
    entry = look_to_feed_entry(_resolve(lk, junk_only), None)
    assert entry["role_diag"] == [{"slot": "feet", "pool": {"arrived": 1, "after_taste": 0, "after_rotation": 0}}]


# ---------------------------------------------------------------------------
# S1b/S1c — look items carry provenance, and a retailer-as-brand gets resolved
# ---------------------------------------------------------------------------


def test_summary_forwards_provenance_fields():
    """`engine` and `seller_domain` are stamped by the retriever and were dropped here, so every
    look item serialized `engine: ""` and a look piece's origin was unknowable. That is the field
    that separates 'Catalog's ships_to filter failed' from 'the SerpAPI fallback has no geography
    gate' — two opposite fixes."""
    from services.mart.harness.looks_resolver import _summary

    out = _summary({"title": "x", "brand": "b", "engine": "serpapi", "seller_domain": "valmontwear.com"})
    assert out["engine"] == "serpapi"
    assert out["seller_domain"] == "valmontwear.com"


def test_look_feed_entry_forwards_the_review_signal():
    """The two whitelists were near-exact complements — `_summary` kept rating/reviews/price_amount
    and dropped engine/seller_domain, `look_to_feed_entry` did the reverse — so nothing survived
    both and every look item reached the caller missing all five."""
    from services.mart.harness.feed_blend import look_to_feed_entry

    resolved = {
        "look_id": "lk",
        "roles": [
            {
                "slot": "feet",
                "category": "boots",
                "product": {
                    "title": "Moc Toe",
                    "brand": "Drew's Boots",
                    "rating": 4.9,
                    "reviews": 27,
                    "price_amount": 189.0,
                    "engine": "serpapi",
                },
            }
        ],
    }
    item = look_to_feed_entry(resolved)["items"][0]
    assert item["rating"] == 4.9 and item["reviews"] == 27
    assert item["price_amount"] == 189.0
    assert item["engine"] == "serpapi"


def test_look_path_resolves_a_retailer_as_brand():
    """The standalone path has resolved retailer-as-brand since R2 Pass D2; the look path never
    has, so a third of every drop's cards named a merchant instead of a maker."""
    from services.mart.harness.brands import resolve_brand

    row = {"title": "Brunello Cucinelli Wool Trouser", "brand": "Lord & Taylor", "source": "Lord & Taylor"}
    assert resolve_brand(row) == "Brunello Cucinelli"


def test_look_path_does_not_overwrite_a_brand_that_was_already_right():
    """The bug the suite caught on the first cut. `resolve_brand`'s last resort returns the RAW
    SOURCE, which is correct when the incoming brand is a retailer and strictly worse when it is
    already a real maker — it turned brand='Timberland' into 'huckberry.com' on a title carrying
    no brand token. The rewrite is gated on the condition it is named for."""
    lk = _look(roles=_BOOT_ROLE)
    fake = _fake_search([_raw("6-inch premium boot", brand="Timberland")])
    res = asyncio.run(
        resolve_look(lk, taste_identity="x", tier="accessible", config="raw_serpapi", search_fn=fake, with_taste=False)
    )
    assert res["roles"][0]["product"]["brand"] == "Timberland"


# ---------------------------------------------------------------------------
# Hard gates on look roles (CD ruling, option b)
# ---------------------------------------------------------------------------


def _boot_pool(*rows):
    return _fake_search(list(rows))


def test_geography_gate_drops_an_eu_only_merchant_from_a_look_role():
    """The Valmont class. It reached a US persona as the footwear in a look, cleared first-party,
    price band and silhouette, and shipped — because the standalone admission bar never runs on
    this path. A `.nl` seller on the SerpAPI path is now dropped."""
    good = _raw("Drew's Moc Toe Boot", brand="Drew's Boots", source="drewsboots.com")
    eu = _raw("Valmont Moc Toe Boot", brand="Valmont Wear", source="valmontwear.nl")
    eu["engine"] = "serpapi"
    good["engine"] = "serpapi"
    res = asyncio.run(
        resolve_look(
            _one_role_look(),
            taste_identity="workwear",
            tier="accessible",
            config="raw_serpapi",
            search_fn=_boot_pool(eu, good),
            with_taste=False,
            resolve_links=False,
            use_vision=False,
        )
    )
    role = res["roles"][0]
    assert role["product"] is not None, "the gate must not empty a role that had a good candidate"
    assert "Valmont" not in str(role["product"]["brand"])
    assert "geography" in role["pool_trace"].get("hard_gate_reasons", "")


def test_a_good_off_graph_bootmaker_still_ships():
    """Drew's Boots clears all three hard gates and must survive — the ruling is that hard gates
    remove impossibilities, not brands we have not curated."""
    good = _raw("Drew's Moc Toe Boot", brand="Drew's Boots", source="drewsboots.com")
    good["engine"] = "serpapi"
    res = asyncio.run(
        resolve_look(
            _one_role_look(),
            taste_identity="workwear",
            tier="accessible",
            config="raw_serpapi",
            search_fn=_boot_pool(good),
            with_taste=False,
            resolve_links=False,
            use_vision=False,
        )
    )
    assert res["roles"][0]["product"]["brand"] == "Drew's Boots"
    assert "hard_gate_reasons" not in res["roles"][0]["pool_trace"]


def test_the_gate_can_empty_a_role_and_says_so():
    """The completeness risk, made visible rather than silent. `allow_backfill=False` is this
    path's convention, so an emptied REQUIRED role can drop the whole look — a reader has to be
    able to see that a gate did it, which is what `pool_trace` is for."""
    eu = _raw("Valmont Moc Toe Boot", brand="Valmont Wear", source="valmontwear.nl")
    eu["engine"] = "serpapi"
    res = asyncio.run(
        resolve_look(
            _one_role_look(),
            taste_identity="workwear",
            tier="accessible",
            config="raw_serpapi",
            search_fn=_boot_pool(eu),
            with_taste=False,
            resolve_links=False,
            use_vision=False,
        )
    )
    role = res["roles"][0]
    assert role["product"] is None
    assert role["pool_trace"]["after_hard_gates"] == 0
    assert "geography" in role["pool_trace"]["hard_gate_reasons"]


def test_a_curated_brand_is_not_subjected_to_the_gate():
    """Scoped to off-graph, matching the standalone bar rather than quietly widening past it. A
    human vouched for a graph brand; a heuristic geography check must not second-guess that."""
    from services.mart.harness.admission import hard_gates
    from services.mart.harness.engine import _score_slug

    row = {"title": "Filson Boot", "brand": "Filson", "source": "filson.nl", "engine": "serpapi"}
    assert _score_slug(row), "Filson must resolve on the graph, or this asserts nothing"
    ok, _ = hard_gates(row, category="boots")
    assert ok is False, "the gate itself would drop it — the look path is what exempts graph brands"
