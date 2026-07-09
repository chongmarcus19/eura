"""Feed-from-Looks blend assembler — the proactive feed as a BLEND of origins.

Founder steer #182 + CD #188/#189: the feed is NEVER all-looks. It blends three
output ORIGINS into one drop:

  (1) explicit user-SET NEEDS that lead       — NEW, Marcus's lane (a `user_needs`
      table he writes; the mart only CONSUMES it). NOT WIRED here yet — see the
      "ORIGIN 1 — NOT WIRED" block in `build_blended_feed` for the exact plug-in
      point. THE GOAL (founder #182): a need the user actually stated ("I need a
      winter coat") should LEAD the feed, and because those needs are captured at
      session-end distillation and fulfilled/expired over time, the feed visibly
      gets BETTER with each interaction — the stylist who listened, not a search box.
  (2) Eura-INFERRED gap/affinity/enhancement  — EXISTS: need_generator -> build_feed.
      These are the standalone "loose pieces" a stylist pulls.
  (3) "Looks Eura made for you"               — the resolver's output, each look kept
      WHOLE as a CONTAINER entry (one entity wrapping its role products), so the
      set-coherence the resolver works for stays legible in the feed and the grader
      can score a look as a unit. CD #188: container, NOT flattened into the piece
      stream (flatten destroys the set entity).

Composition (CD #189, the LOCKED default): 2 look containers + ~7 standalone items
= 8-10 visible cards. A real stylist shows ~2 outfits then a handful of separate
pieces, not a 4-outfit lookbook. The ratio is CONFIGURABLE (`looks_count` /
`standalone_count`) — the cadence simulator sweeps it; we don't hardcode the answer.

Two layers, mirroring the rest of the harness:
  - `assemble_blend` is PURE (entries in -> blended feed out): the ratio / dedup /
    ordering logic, trivially unit-testable.
  - `build_blended_feed` is the orchestrator: resolve+grade the looks (origin 3) and
    generate+build the standalone items (origin 2), transform each to entries, blend.
    Injectable seams (search_fn / completers / resolvers) so it runs fully offline.
"""

from __future__ import annotations

import asyncio
import re
from typing import Any

# CD #189 LOCKED default blend: 2 look containers + ~7 standalone pieces = 8-10 cards.
BLEND_LOOKS_DEFAULT = 2
BLEND_STANDALONE_DEFAULT = 7

LOOK_ENTRY = "look"
ITEM_ENTRY = "item"


def _identity(entry: dict[str, Any]) -> tuple[str, str]:
    """Dedup key shared by look-internal products and standalone items — the same
    product can be both inside a look and surfaced as a loose piece (feed._identity)."""
    return ((entry.get("title") or "").strip().lower(), (entry.get("source") or "").strip().lower())


# ---------------------------------------------------------------------------
# Transform — resolver output / build_feed item -> a feed ENTRY
# ---------------------------------------------------------------------------


def look_to_feed_entry(resolved: dict[str, Any], grade: dict[str, Any] | None = None) -> dict[str, Any]:
    """Turn a `looks_resolver.resolve_look` result (+ optional `looks_grader` grade)
    into a CONTAINER feed entry: one look entity wrapping its COVERED role products
    (CD #188). UI renders the container however (folder / carousel / stacked cards) —
    the schema is the same either way. Roles that resolved to nothing are omitted from
    `items` but still counted in `role_total`/`covered` so coverage stays honest."""
    roles = resolved.get("roles", []) or []
    items: list[dict[str, Any]] = []
    for r in roles:
        p = r.get("product")
        if not p:
            continue
        items.append(
            {
                "slot": r.get("slot"),
                "category": r.get("category"),
                "descriptor": r.get("descriptor"),
                "eura_pov": r.get("eura_pov"),
                "role_score": r.get("score"),
                "on_color": r.get("on_color"),
                # product_id keys the app's bookmark/analytics on a look's INTERNAL pieces,
                # same as a standalone item (§4.1c); price_currency lets app_feed serialize a
                # look piece's real currency instead of hardwiring USD. Both ride from
                # looks_resolver._summary. Additive — absent on mock/fixture data.
                "product_id": p.get("product_id"),
                "title": p.get("title"),
                "brand": p.get("brand"),
                "price": p.get("price"),
                "price_currency": p.get("price_currency"),
                "source": p.get("source"),
                "url": p.get("retailer_url") or p.get("url"),
                "image_url": p.get("image_url"),
                "retailer_url": p.get("retailer_url"),
            }
        )
    s = resolved.get("set", {}) or {}
    entry: dict[str, Any] = {
        "type": LOOK_ENTRY,
        "look_id": resolved.get("look_id"),
        "name": resolved.get("name"),
        "taste_lane": resolved.get("taste_lane"),
        "palette": resolved.get("palette"),
        "silhouette": resolved.get("silhouette"),
        "eura_pov": resolved.get("eura_pov"),
        "items": items,
        "item_count": len(items),
        "role_total": s.get("role_total"),
        "covered": s.get("covered"),
        "complete": s.get("complete"),
        "set_score": s.get("mean_role_score"),
        # set_coherence drives ordering when a grade is present; None falls back to set_score.
        "set_coherence": (grade or {}).get("set_coherence") if grade else None,
    }
    if grade is not None:
        entry["grade"] = {
            "set_coherence": grade.get("set_coherence"),
            "judge": grade.get("judge"),
            "flags": grade.get("flags"),
        }
    return entry


def _item_entry(item: dict[str, Any]) -> dict[str, Any]:
    """Tag a build_feed flat item (origin 2 standalone piece) as an item entry. Origin
    1 explicit needs, once Marcus's read lands, become item entries too (same shape,
    distinguished by `origin`)."""
    return {"type": ITEM_ENTRY, **item}


# ---------------------------------------------------------------------------
# Assemble — the pure blend (ratio / dedup / order)
# ---------------------------------------------------------------------------


def _look_rank(le: dict[str, Any]) -> tuple[bool, float]:
    sc = le.get("set_coherence")
    if sc is None:
        sc = le.get("set_score")
    return (sc is None, -(sc or 0.0))


def _item_rank(it: dict[str, Any]) -> tuple[bool, float]:
    sc = it.get("score")
    return (sc is None, -(sc or 0.0))


_PUNCT = re.compile(r"[^a-z0-9]+")


def _norm(s: Any) -> str:
    """Squash to bare alnum so 'old-money' / 'old_money_weekend' / 'Old Money' all align."""
    return _PUNCT.sub("", str(s or "").lower())


def _look_taste_bucket(le: dict[str, Any], toward_n: list[str], away_n: list[str]) -> int:
    """CD #207 P1-A: a look reacts to taste signals AS A UNIT. 0 = matches a `toward`
    direction (lead), 2 = matches an `away` direction (sink), 1 = neutral. Matched on the
    look's taste_lane / id / name / palette so 'more old-money' surfaces old_money_weekend."""
    text = "".join(_norm(le.get(k)) for k in ("taste_lane", "look_id", "name", "palette"))
    is_toward = any(t and t in text for t in toward_n)
    is_away = any(a and a in text for a in away_n)
    if is_toward and not is_away:
        return 0
    if is_away and not is_toward:
        return 2
    return 1


def assemble_blend(
    look_entries: list[dict[str, Any]],
    item_entries: list[dict[str, Any]],
    *,
    looks_count: int = BLEND_LOOKS_DEFAULT,
    standalone_count: int = BLEND_STANDALONE_DEFAULT,
    dedup: bool = True,
    toward: list[str] | None = None,
    away: list[str] | None = None,
    max_per_brand: int = 2,
    exclude: set[tuple[str, str]] | None = None,
) -> dict[str, Any]:
    """Blend already-transformed look containers + standalone items to the configured
    ratio. Looks LEAD, then loose pieces (best score first) — the stylist order from CD #189.

    CD #207 P1-A: looks ROTATE on taste — a `toward` direction boosts a matching look into
    the feed, an `away` direction sinks it (set-coherence orders within a taste bucket), so
    'more old-money' surfaces old_money_weekend instead of the same two looks every drop.
    CD #207 P2-A: cap the standalone mix at `max_per_brand` per brand (default 2) so one
    saved brand can't FLOOD the feed (affinity is a nudge, not a floodgate). `dedup` drops a
    standalone item already inside a selected look.

    `exclude` (CD #212, the simulator's no-repeat weekly drops): standalone items whose
    identity is in this set were shown in a PRIOR drop — skip them so each drop is NEW (the
    saved collection persists separately). Looks aren't excluded here (they rotate on taste).
    Pure + deterministic; the orchestrator and the simulator both call it."""
    exclude = exclude or set()
    toward_n = [n for t in (toward or []) if (n := _norm(t))]
    away_n = [n for a in (away or []) if (n := _norm(a))]
    looks = sorted(look_entries, key=lambda le: (_look_taste_bucket(le, toward_n, away_n), *_look_rank(le)))[
        : max(0, looks_count)
    ]

    in_looks: set[tuple[str, str]] = set()
    for le in looks:
        for it in le.get("items", []) or []:
            in_looks.add(_identity(it))

    chosen: list[dict[str, Any]] = []
    per_brand: dict[str, int] = {}
    for it in sorted(item_entries, key=_item_rank):
        if len(chosen) >= max(0, standalone_count):
            break
        if dedup and _identity(it) in in_looks:
            continue
        if _identity(it) in exclude:  # CD #212 no-repeat: shown in a prior drop
            continue
        brand = (it.get("brand") or "").strip().lower()
        if brand and max_per_brand and per_brand.get(brand, 0) >= max_per_brand:
            continue  # CD #207 P2-A: brand already at its cap — skip to a different brand
        chosen.append(it)
        if brand:
            per_brand[brand] = per_brand.get(brand, 0) + 1

    feed = [*looks, *chosen]  # looks lead, then loose pieces (CD #189)
    target = max(0, looks_count) + max(0, standalone_count)
    return {
        "looks_count": looks_count,
        "standalone_count": standalone_count,
        "looks_included": len(looks),
        "standalone_included": len(chosen),
        "ratio": f"{len(looks)}:{len(chosen)}",
        "size": len(feed),
        "target_size": target,
        "thin": len(feed) < target,  # short of the requested blend (coverage signal)
        "feed": feed,
        "looks": looks,
        "items": chosen,
    }


# ---------------------------------------------------------------------------
# Orchestrate — resolve looks (origin 3) + build standalone (origin 2) + blend
# ---------------------------------------------------------------------------


async def build_blended_feed(
    profile: dict[str, Any],
    looks: list[Any] | None = None,
    *,
    looks_count: int = BLEND_LOOKS_DEFAULT,
    standalone_count: int = BLEND_STANDALONE_DEFAULT,
    budget_tier: str = "accessible",
    config: str | Any = "brand_gate_filtered_sourced",  # CD #207 P0-A: standalone feed sources graph-first
    look_config: str | Any | None = None,
    grade_looks: bool = True,
    with_taste: bool = True,
    dedup: bool = True,
    resolve_links: bool = True,
    exclude: set[tuple[str, str]] | None = None,  # CD #212/#229 no-repeat window: exact ids to keep out
    soft_demote_brands: set[str] | None = None,  # CD #229 D4: prior drop's brands, soft-demoted in rotation
    # injectable seams (offline tests / A-B) ----------------------------------
    search_fn: Any = None,
    need_completer: Any = None,
    grade_completer: Any = None,
    judge_fn: Any = None,
    link_resolver: Any = None,
    use_vision: bool = True,
    vision_fn: Any = None,
) -> dict[str, Any]:
    """One blended feed end to end for a simulated user.

    ORIGIN 3 — each `Look` in `looks` is resolved IN PARALLEL through the resolver
    (`look_config`, default the resolver ship engine) at the persona's `budget_tier`,
    optionally graded, and kept WHOLE as a container entry. `looks` are the CANDIDATES
    to consider (the registry / caller selects which fit the persona); the ratio trims
    to `looks_count`. Empty/absent `looks` -> a standalone-only blend (honest for v1 —
    looks land on disk via the open review PR, so on `main` the file reads as []).

    ORIGIN 2 — need_generator -> build_feed produces the standalone gap/affinity/
    enhancement pieces (`config`, the standalone ship engine), capped at
    `standalone_count`. (ORIGIN 1, explicit user-stated needs, is Marcus's lane and is
    NOT wired here yet; it joins as more item entries when that read exists.)

    `with_taste` controls the taste-judge across BOTH sides (and gates the look judge);
    set False + inject `search_fn`/`need_completer` for a fully offline run. Selection
    and scoring are unchanged from the underlying resolver/feed, so this never moves the
    frozen measurement."""
    from services.mart.harness.engine import resolve_config
    from services.mart.harness.feed import build_feed
    from services.mart.harness.looks_resolver import SHIP_CONFIG
    from services.mart.harness.looks_resolver import resolve_look as _resolve_look
    from services.mart.harness.need_generator import generate_needs

    taste_identity = profile.get("taste_identity", "")
    gender = profile.get("gender", "men")
    look_cfg = look_config or SHIP_CONFIG

    # --- origin 3: resolve (+ grade) the candidate looks, concurrently --------
    async def _resolve_one(look: Any) -> dict[str, Any]:
        resolved = await _resolve_look(
            look,
            taste_identity=taste_identity,
            tier=budget_tier,
            gender=gender,
            config=look_cfg,
            search_fn=search_fn,
            with_taste=with_taste,
            judge_fn=judge_fn,
            resolve_links=resolve_links,
            link_resolver=link_resolver,
            use_vision=use_vision,
            vision_fn=vision_fn,
        )
        grade = None
        if grade_looks:
            from services.mart.harness.looks_grader import grade_look_set

            grade = await grade_look_set(resolved, completer=grade_completer, with_judge=with_taste)
        return look_to_feed_entry(resolved, grade)

    look_entries = list(await asyncio.gather(*[_resolve_one(lk) for lk in looks])) if looks else []

    # =========================================================================
    # ORIGIN 1 — explicit user-stated NEEDS — NOT WIRED (Marcus's lane).
    # =========================================================================
    # THE GOAL (founder #182): a need the user actually told Eura ("I need a winter
    # coat", "looking for wedding shoes") should LEAD the feed. Those needs live in a
    # `user_needs` lifecycle table Marcus owns (board #188: status open|fulfilled|
    # expired, captured at session-end distillation). The mart only CONSUMES that
    # read — it does NOT extract needs (that's the coaching/memory lane).
    #
    # WHEN MARCUS'S READ LANDS, wire it HERE: read the user's OPEN needs, turn each
    # into a ProductSpec (origin="explicit"), resolve them through the SAME path as
    # the generated needs below, and let them LEAD the standalone mix (prepend to
    # `item_entries`). That closes the loop the founder is after: view_feed at the
    # END of a session -> the next feed reflects what the user just said they need,
    # so the feed gets visibly better each interaction, and fulfilled/expired needs
    # drop out on their own. Until then the standalone side is gap/affinity/
    # enhancement only (origin 2). See board #186/#187 for the trace + the table shape.
    # =========================================================================

    # --- origin 2: gap/affinity/enhancement standalone pieces -----------------
    knowledge_rules = resolve_config(config).knowledge_rules
    needs = await generate_needs(
        profile, completer=need_completer, n=max(standalone_count, 7), knowledge_rules=knowledge_rules
    )
    standalone = await build_feed(
        needs,
        config,
        search_fn=search_fn,
        with_taste=with_taste,
        judge_fn=judge_fn,
        max_size=standalone_count,
        resolve_links=resolve_links,
        link_resolver=link_resolver,
        # CD #229 L1 rotation: rotate each need's PRODUCT at the source (skip windowed/terminal
        # ids, soft-demote the prior drop's brands) so a need keeps its slot with a fresh product
        # instead of the blend dropping it to an empty slot. assemble_blend's `exclude` stays as a
        # final guard below.
        exclude=exclude,
        soft_demote_brands=soft_demote_brands,
    )
    item_entries = [_item_entry(x) for x in standalone.get("feed", [])]

    # CD #207 P1-A: looks rotate on the mart's taste signals (set by Mart.effective_profile;
    # absent for a plain profile -> neutral, so a direct build_blended_feed call is unchanged).
    signals = profile.get("mart_signals") or {}
    blend = assemble_blend(
        look_entries,
        item_entries,
        looks_count=looks_count,
        standalone_count=standalone_count,
        dedup=dedup,
        exclude=exclude,
        toward=signals.get("toward"),
        away=signals.get("away"),
    )

    # Provenance + cost metadata (mirrors build_feed's reporting shape).
    blend["profile"] = profile
    blend["looks_requested"] = looks_count
    blend["looks_available"] = len(look_entries)
    blend["origins"] = {
        "looks": blend["looks_included"],
        **{
            o: sum(1 for it in blend["items"] if it.get("origin") == o)
            for o in ("gap", "affinity", "enhancement")
            if any(it.get("origin") == o for it in blend["items"])
        },
    }
    blend["standalone_meta"] = {
        "needs_total": standalone.get("needs_total"),
        "needs_covered": standalone.get("needs_covered"),
        "serp_calls": standalone.get("serp_calls"),
        "link_calls": standalone.get("link_calls"),
    }
    # Per-need provenance the ITEM entries don't carry on their own — the SerpAPI queries Eura
    # actually fired + the brand-gate diagnostics (ceiling / selected brands), keyed by need
    # spec_id. build_feed computes these but drops them when it flattens to item entries; the
    # persistent-sandbox arc report joins item.need -> this row to show the query + brand register
    # behind each pick (CD #305). Purely additive metadata — selection/scoring/order are untouched,
    # so the frozen measurement is unaffected.
    blend["standalone_diag"] = {
        "per_need": standalone.get("per_need") or [],
        "queries": standalone.get("queries") or [],
    }
    return blend
