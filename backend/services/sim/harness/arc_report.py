"""Arc report — make a persistent-sandbox evolution arc REVIEWABLE after the chat closes (CD #305/#307).

The sandbox verbs mutate a per-user local store; CD ran a 3-session arc (create -> feed -> react ->
coach -> feed -> ...) and watched the feed converge (change_rate 1.78 -> 1.56 -> 1.44), but the whole
narrative lived in the chat and died when it closed. This module turns the persisted store into:

  - a self-contained HTML report (5 sections: seed / per-SESSION blocks / convergence / flags /
    signal-latency), the founder's rich visual artifact — opened in a browser, 0 LLM tokens;
  - a compact text `digest` (convergence + signal-latency + top flags), CD's cheap read;
  - a per-drop image GALLERY spec the MCP renders as a downscaled board (eyes on the clothing).

EVERYTHING here is a PURE READ over the persisted store (delta_history / coaching_history / the
ledger's interaction history) — it NEVER re-runs a feed, so the report generation is deterministic
(~0 tokens) and the CD #307 `wait='auto'` regen-timeout gotcha never applies. The store appends that
feed this module live in `sandbox.py` (feed/react/coach); this is the read + render half.

SESSION model (CD #307): founders think in sessions, not drops. A session = the interactions since
the last drop + that drop's results; a session ends when a drop (regen) fires. Session 1 is closed by
the first regen, Session 2 by the second, and so on. The SEED feed (the first, delta-less build) is the
starting line shown in the seed card. Ordering is by the monotonic `seq` the sandbox stamps on every
timeline event — bulletproof where a wall-clock merge of two append-only lists could tie.
"""

from __future__ import annotations

import datetime
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

from services.mart.harness.identity import product_identity
from services.sim.harness.render import DEFAULT_REPORT_DIR, _card, _e, bake_images

BrandClassifier = Callable[[str, str], str]

# Marketplaces / resale where "brand" is unreliable and source quality is a known flag (CD #305:
# Poshmark/resale penalty). Bare host tokens, matched as substrings of the item source.
_RESALE_HOSTS = ("poshmark", "ebay", "etsy", "grailed", "mercari", "depop", "therealreal", "vinted", "vestiaire")


# --------------------------------------------------------------------------- #
# Brand-graph register indicator (CD #307 build-time verify)                  #
# --------------------------------------------------------------------------- #
def _norm(s: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(s or "").lower())


def _host(source: Any) -> str:
    """Bare host token from an item `source` ('b.com' / 'Nordstrom Rack' / a url)."""
    raw = str(source or "").strip().lower()
    if raw.startswith(("http://", "https://")):
        from urllib.parse import urlparse

        raw = urlparse(raw).netloc
    raw = raw[4:] if raw.startswith("www.") else raw
    return raw


def classify_brand(brand: Any, source: Any, *, is_vouched: Callable[[str], bool] | None = None) -> str:
    """Classify a picked product's brand register (CD #305 headline: 'Filson positive registered as
    Billings Army Navy the seller'):
      - 'vouched'            -> the brand resolves in the curated brand graph (a real, known brand);
      - 'retailer-as-brand'  -> the 'brand' is really the seller/retailer name (it matches the item
                                source host), not a garment brand — the ref-match failure mode;
      - 'unknown'            -> a brand we can't place (small label, open-web find, or no graph).
    `is_vouched` is injected (a graph lookup); absent -> never vouched (offline/no-graph)."""
    b = str(brand or "").strip()
    if not b:
        return "unknown"
    if is_vouched is not None and is_vouched(b):
        return "vouched"
    nb, host = _norm(b), _norm(_host(source))
    if nb and host and (nb in host or host in nb):
        return "retailer-as-brand"
    return "unknown"


def default_brand_classifier() -> BrandClassifier:
    """A graph-backed classifier. Loads the curated brand graph ONCE (cached singleton); a load
    failure degrades to a keyless classifier that can only spot retailer-as-brand (never crashes)."""
    is_vouched: Callable[[str], bool] | None = None
    try:
        from services.fashion.brand_graph import get_brand_graph

        graph = get_brand_graph()
        is_vouched = lambda name: graph.get_brand(name) is not None  # noqa: E731
    except Exception:
        is_vouched = None

    def classify(brand: str, source: str) -> str:
        return classify_brand(brand, source, is_vouched=is_vouched)

    return classify


def _feed_products(feed: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Every product in a feed — standalone item entries + the products inside look containers."""
    out: list[dict[str, Any]] = []
    for e in (feed or {}).get("feed", []) or []:
        if e.get("type") == "look":
            out.extend(e.get("items") or [])
        else:
            out.append(e)
    return out


def annotate_brand_match(feed: dict[str, Any] | None, classifier: BrandClassifier) -> int:
    """Stamp `brand_graph_match` on every product in a feed (in place). Returns the count stamped.
    Idempotent — an item already carrying the field is left as-is."""
    n = 0
    for it in _feed_products(feed):
        if it.get("brand_graph_match"):
            continue
        it["brand_graph_match"] = classifier(it.get("brand") or "", it.get("source") or "")
        n += 1
    return n


# --------------------------------------------------------------------------- #
# Image baking (network — injected + optional)                                #
# --------------------------------------------------------------------------- #
def default_fetch():
    """The live image fetcher (reuses render.py's, which reuses the mart preview helpers)."""
    from services.sim.harness.render import _default_fetch

    return _default_fetch()


def bake_arc_images(arc: dict[str, Any], fetch_fn) -> int:
    """Bake product images into every drop feed the report renders (seed + each session's drop),
    so the HTML shows the actual clothing. Returns the count baked. Network via `fetch_fn`."""
    baked = 0
    feeds: list[dict[str, Any]] = []
    if arc.get("seed_feed"):
        feeds.append(arc["seed_feed"])
    for s in arc.get("sessions") or []:
        if s.get("feed"):
            feeds.append(s["feed"])
    for feed in feeds:
        baked += bake_images(feed.get("items") or [], fetch_fn)
        for le in feed.get("looks") or []:
            baked += bake_images(le.get("items") or [], fetch_fn)
    return baked


# --------------------------------------------------------------------------- #
# Matching helpers (signal <-> feed, static looks)                            #
# --------------------------------------------------------------------------- #
def _product_text(it: dict[str, Any]) -> str:
    return _norm(f"{it.get('brand') or ''} {it.get('title') or ''}")


def _look_text(le: dict[str, Any]) -> str:
    return _norm(f"{le.get('name') or ''} {le.get('taste_lane') or ''} {le.get('palette') or ''}")


def _count_matches(feed: dict[str, Any] | None, term: str) -> int:
    """How many feed cards a term touches — standalone items (brand/title) + looks (as a unit, by
    lane/name/palette). The substrate for the signal-latency 'did the feed respond' read."""
    t = _norm(term)
    if not t:
        return 0
    n = 0
    for e in (feed or {}).get("feed", []) or []:
        text = _look_text(e) if e.get("type") == "look" else _product_text(e)
        if (t in text) or (text and text in t):
            n += 1
    return n


def _identity(it: dict[str, Any]) -> tuple[str, str]:
    """R3 Pass C (C3): one shared normalizer across every identity site — see
    `services.mart.harness.identity`. This one resolves a delta key back to a full item record for
    the report, so drifting from the others renders blanks rather than raising."""
    return product_identity(it)


def _feed_index(feed: dict[str, Any] | None) -> dict[tuple[str, str], dict[str, Any]]:
    """Identity -> item, over every product in the feed (looks + standalone) so a delta's
    (title, source) key resolves back to the full item record for the report."""
    return {_identity(it): it for it in _feed_products(feed)}


def _look_signature(le: dict[str, Any]) -> tuple[str, ...]:
    """The set of product identities inside a look — the substrate for static-look detection."""
    return tuple(sorted(f"{_identity(it)[0]}|{_identity(it)[1]}" for it in (le.get("items") or [])))


def _look_key(le: dict[str, Any]) -> str:
    return str(le.get("look_id") or le.get("name") or "")


# --------------------------------------------------------------------------- #
# Assembly — persisted store -> a structured arc                              #
# --------------------------------------------------------------------------- #
def _reactions(ledger: dict[str, Any]) -> list[dict[str, Any]]:
    """Reaction + drop turns live in the ledger history; reactions are the non-'drop' kinds."""
    return [h for h in (ledger.get("history") or []) if h.get("kind") != "drop"]


def _timeline(reactions: list[dict[str, Any]], coaching: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Merge reactions + coaching turns into ONE chronological timeline, ordered by `seq` (a stamped
    monotonic counter; ts is a fallback for pre-seq legacy records)."""
    events: list[dict[str, Any]] = []
    for r in reactions:
        events.append({"_type": "reaction", "seq": r.get("seq"), "ts": r.get("ts"), **r})
    for c in coaching:
        events.append({"_type": "coaching", "seq": c.get("seq"), "ts": c.get("ts"), **c})
    return sorted(events, key=lambda e: (e.get("seq") is None, e.get("seq") or 0, str(e.get("ts") or "")))


def _session_windows(regens: list[dict[str, Any]]) -> list[tuple[float, float]]:
    """(low_exclusive, high_inclusive) seq bounds per session. Session k is closed by regen k; it
    holds every event with seq <= regen_k.seq and > regen_{k-1}.seq (Session 1 has no lower bound)."""
    windows: list[tuple[float, float]] = []
    lo = float("-inf")
    for r in regens:
        hi = r.get("seq")
        hi = float(hi) if hi is not None else float("inf")
        windows.append((lo, hi))
        lo = hi
    return windows


def assemble_arc(payload: dict[str, Any]) -> dict[str, Any]:
    """Turn a persisted sandbox payload into the structured arc the digest + HTML + gallery render.
    Tolerant of a thin/empty store (a user with no drops yet -> an arc with 0 sessions)."""
    meta = payload.get("meta") or {}
    ledger = payload.get("ledger") or {}
    slug = payload.get("slug") or meta.get("persona_id") or "user"

    delta_history: list[dict[str, Any]] = list(meta.get("delta_history") or [])
    coaching: list[dict[str, Any]] = list(meta.get("coaching_history") or [])
    reactions = _reactions(ledger)
    timeline = _timeline(reactions, coaching)

    seed_drop = next((d for d in delta_history if d.get("first")), None)
    regens = [d for d in delta_history if not d.get("first")]
    seed_feed = (seed_drop or {}).get("feed")

    # --- per-session blocks (interactions bucketed by the regen that folds them) ----------------
    windows = _session_windows(regens)
    sessions: list[dict[str, Any]] = []
    prev_feed = seed_feed
    for k, (regen, (lo, hi)) in enumerate(zip(regens, windows, strict=False), start=1):
        events = [e for e in timeline if lo < float(e.get("seq") or 0) <= hi]
        sessions.append(
            {
                "n": k,
                "events": events,
                "feed": regen.get("feed"),
                "delta": regen.get("delta"),
                "effective_profile": regen.get("effective_profile"),
                "turn": regen.get("turn"),
                "ts": regen.get("ts"),
                "new_detail": _new_item_detail(regen, prev_feed),
                "dropped_detail": _dropped_item_detail(regen, prev_feed),
            }
        )
        prev_feed = regen.get("feed")

    # --- trailing events past the last drop -> an open (pending) session ------------------------
    last_seq = float(regens[-1].get("seq") or 0) if regens else float("-inf")
    pending = [e for e in timeline if float(e.get("seq") or 0) > last_seq]
    if pending:
        sessions.append({"n": len(regens) + 1, "events": pending, "feed": None, "delta": None, "pending": True})

    return {
        "slug": slug,
        "meta": meta,
        "seed": _seed_card(meta, seed_drop),
        "seed_feed": seed_feed,
        "sessions": sessions,
        "convergence": _convergence(regens, seed_feed, ledger),
        "static_looks": _static_looks(delta_history),
        "signal_latency": _signal_latency(reactions, seed_feed, regens),
        "flags": _flags(delta_history, _static_looks(delta_history)),
        "counts": {
            "drops": len(delta_history),
            "regens": len(regens),
            "reactions": len(reactions),
            "coaching": len(coaching),
        },
    }


def _seed_card(meta: dict[str, Any], seed_drop: dict[str, Any] | None) -> dict[str, Any]:
    """The starting line — how Eura saw the user at creation. Prefers the create-time seed snapshot
    (taste/facts/owns/occasion); falls back to the first drop's effective profile."""
    seed = dict(meta.get("seed") or {})
    eff = (seed_drop or {}).get("effective_profile") or {}
    return {
        "persona_id": meta.get("persona_id"),
        "variant": meta.get("variant"),
        "taste_identity": seed.get("taste_identity") or eff.get("taste_identity"),
        "known_facts": seed.get("known_facts"),
        "owns": seed.get("owns") or eff.get("owns"),
        "occasion": seed.get("occasion"),
        "preferences": eff.get("preferences"),
        "rejections": eff.get("rejections"),
    }


def _looks_index(feed: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    return {_look_key(le): le for le in (feed or {}).get("looks", []) or []}


def _resolve_entry_key(
    key: Any, items_idx: dict[tuple[str, str], dict[str, Any]], looks_idx: dict[str, dict[str, Any]]
) -> tuple[str, dict[str, Any] | None]:
    """Resolve a `mart._entry_key` tuple back to its feed entry. Item keys are
    ('item', title, source); look keys are ('look', look_id_or_name)."""
    if not key:
        return "?", None
    kind = str(key[0])
    if kind == "look" and len(key) >= 2:
        return "look", looks_idx.get(str(key[1]))
    if kind == "item" and len(key) >= 3:
        return "item", items_idx.get((str(key[1]).strip().lower(), str(key[2]).strip().lower()))
    return kind, None


def _new_item_detail(regen: dict[str, Any], prev_feed: dict[str, Any] | None) -> list[dict[str, Any]]:
    """For each NEW entry in a drop, the need-gen rationale/origin, the SerpAPI query Eura fired, the
    brand register, score + source — joined from the item + the standalone_diag per_need. A NEW look
    is surfaced too (as a container), not just standalone pieces."""
    feed = regen.get("feed") or {}
    items_idx, looks_idx = _feed_index(feed), _looks_index(feed)
    per_need = {r.get("need"): r for r in ((feed.get("standalone_diag") or {}).get("per_need") or [])}
    detail: list[dict[str, Any]] = []
    for key in (regen.get("delta") or {}).get("new_items", []) or []:
        kind, entry = _resolve_entry_key(key, items_idx, looks_idx)
        if kind == "look":
            detail.append(
                {
                    "is_look": True,
                    "title": (entry or {}).get("name") or (key[1] if len(key) > 1 else "look"),
                    "taste_lane": (entry or {}).get("taste_lane"),
                }
            )
            continue
        if not entry:
            detail.append(
                {"title": key[1] if len(key) > 1 else "?", "source": key[2] if len(key) > 2 else "", "missing": True}
            )
            continue
        pn = per_need.get(entry.get("need")) or {}
        detail.append(
            {
                "title": entry.get("title"),
                "brand": entry.get("brand"),
                "price": entry.get("price"),
                "source": entry.get("source"),
                "origin": entry.get("origin"),
                "rationale": entry.get("rationale"),
                "score": entry.get("score"),
                "query": entry.get("query") or (pn.get("fired_queries") or [None])[0] or pn.get("query"),
                "brand_graph_match": entry.get("brand_graph_match"),
                "image_b64": entry.get("image_b64"),
                "url": entry.get("url"),
            }
        )
    return detail


def _dropped_item_detail(regen: dict[str, Any], prev_feed: dict[str, Any] | None) -> list[dict[str, Any]]:
    """For each DROPPED entry, resolve it back in the PREVIOUS feed so the report can say what left
    (as far as the persisted data allows — rotated out of the no-repeat window / de-emphasized)."""
    items_idx, looks_idx = _feed_index(prev_feed), _looks_index(prev_feed)
    detail: list[dict[str, Any]] = []
    for key in (regen.get("delta") or {}).get("dropped_items", []) or []:
        kind, entry = _resolve_entry_key(key, items_idx, looks_idx)
        if kind == "look":
            detail.append({"is_look": True, "title": (entry or {}).get("name") or (key[1] if len(key) > 1 else "look")})
            continue
        detail.append(
            {
                "title": (entry or {}).get("title") or (key[1] if len(key) > 1 else "?"),
                "brand": (entry or {}).get("brand"),
                "source": (entry or {}).get("source") or (key[2] if len(key) > 2 else ""),
                "origin": (entry or {}).get("origin"),
            }
        )
    return detail


def _static_looks(delta_history: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Detect looks whose RESOLVED PRODUCTS never change across drops — the CD #307 headline (the
    Old-Money/Rugged looks kept the SAME Timberland watch/Castaway Shetland across all 4 drops, so a
    user's repeated anti-Timberland signals never removed it). For each look present in >= 2 drops
    with an identical product signature throughout, flag it + list the frozen products."""
    per_look: dict[str, list[dict[str, Any]]] = {}
    for d in delta_history:
        for le in (d.get("feed") or {}).get("looks", []) or []:
            per_look.setdefault(_look_key(le), []).append(le)
    out: list[dict[str, Any]] = []
    for key, appearances in per_look.items():
        if len(appearances) < 2:
            continue
        sigs = {_look_signature(le) for le in appearances}
        if len(sigs) == 1 and appearances[0].get("items"):
            out.append(
                {
                    "look_key": key,  # matches _look_key(le) used in the HTML renderer
                    "look": appearances[0].get("name") or key,
                    "drops": len(appearances),
                    "products": [
                        {"title": it.get("title"), "brand": it.get("brand"), "slot": it.get("slot")}
                        for it in (appearances[0].get("items") or [])
                    ],
                }
            )
    return out


def _convergence(
    regens: list[dict[str, Any]], seed_feed: dict[str, Any] | None, ledger: dict[str, Any]
) -> dict[str, Any]:
    """Cross-session summary: the change-rate trend, look stability, ledger growth, saved shelf."""
    trend = [{"drop": i + 1, "change_rate": (r.get("delta") or {}).get("change_rate")} for i, r in enumerate(regens)]
    # look stability: which looks appeared in EVERY drop (seed + regens)
    all_feeds = ([seed_feed] if seed_feed else []) + [r.get("feed") for r in regens]
    look_appearances: dict[str, int] = {}
    for feed in all_feeds:
        for le in (feed or {}).get("looks", []) or []:
            look_appearances[le.get("name") or _look_key(le)] = (
                look_appearances.get(le.get("name") or _look_key(le), 0) + 1
            )
    stable = [name for name, c in look_appearances.items() if c == len(all_feeds) and len(all_feeds) > 1]
    ledger_growth = [
        {
            "drop": i + 1,
            "toward": len((r.get("effective_profile") or {}).get("state", {}).get("toward") or {}),
            "away": len((r.get("effective_profile") or {}).get("state", {}).get("away") or {}),
            "rejected": len((r.get("effective_profile") or {}).get("state", {}).get("rejected") or []),
        }
        for i, r in enumerate(regens)
    ]
    return {
        "change_rate_trend": trend,
        "converging": _is_monotonic_down([t["change_rate"] for t in trend]),
        "stable_looks": stable,
        "ledger_growth": ledger_growth,
        "saved": [s.get("title") or s.get("name") for s in (ledger.get("saved") or [])],
    }


def _is_monotonic_down(vals: list[Any]) -> bool | None:
    import itertools

    nums = [v for v in vals if isinstance(v, (int, float))]
    if len(nums) < 2:
        return None
    return all(b <= a for a, b in itertools.pairwise(nums))


def _signal_latency(
    reactions: list[dict[str, Any]], seed_feed: dict[str, Any] | None, regens: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """For each user signal, how many DROPS between the signal being sent and the feed responding to
    it (CD #305 S5). A signal is a NEW toward/away term the reaction introduced (diffed from the
    running ledger `changed` state, so gestures and typed feedback are handled uniformly).

    Response read: a TOWARD term responds when its feed-match count rises above the pre-signal feed;
    an AWAY term responds when its count falls. 'never' = honored in the ledger but never reflected in
    product selection (the Taylor-Stitch headline gap); 'n/a' = the away target wasn't present to remove."""
    rows: list[dict[str, Any]] = []
    prev_toward: set[str] = set()
    prev_awayrej: set[str] = set()
    for r in reactions:
        changed = r.get("changed") or {}
        cur_toward = {str(t).lower() for t in (changed.get("toward") or {})}
        cur_awayrej = {str(t).lower() for t in (changed.get("away") or {})} | {
            str(t).lower() for t in (changed.get("rejected") or [])
        }
        for term in sorted(cur_toward - prev_toward):
            rows.append(_latency_row(term, "toward", r.get("seq"), seed_feed, regens))
        for term in sorted(cur_awayrej - prev_awayrej):
            rows.append(_latency_row(term, "away", r.get("seq"), seed_feed, regens))
        prev_toward, prev_awayrej = cur_toward, cur_awayrej
    return rows


def _latency_row(
    term: str, direction: str, signal_seq: Any, seed_feed: dict[str, Any] | None, regens: list[dict[str, Any]]
) -> dict[str, Any]:
    s = float(signal_seq) if signal_seq is not None else float("-inf")
    # the first regen that could fold this signal (its seq is after the signal)
    i = next((idx for idx, r in enumerate(regens) if float(r.get("seq") or 0) > s), None)
    if i is None:
        return {
            "term": term,
            "direction": direction,
            "sent_before_drop": None,
            "responded_drop": None,
            "latency": "pending",
            "note": "no drop after this signal yet",
        }
    baseline = seed_feed if i == 0 else regens[i - 1].get("feed")
    pre = _count_matches(baseline, term)
    for j in range(i, len(regens)):
        c = _count_matches(regens[j].get("feed"), term)
        responded = c > pre if direction == "toward" else c < pre
        if responded:
            return {
                "term": term,
                "direction": direction,
                "sent_before_drop": i + 1,
                "responded_drop": j + 1,
                "latency": (j - i) + 1,
                "note": "",
            }
    if direction == "away" and pre == 0:
        return {
            "term": term,
            "direction": direction,
            "sent_before_drop": i + 1,
            "responded_drop": None,
            "latency": "n/a",
            "note": "not present in the feed to remove",
        }
    return {
        "term": term,
        "direction": direction,
        "sent_before_drop": i + 1,
        "responded_drop": None,
        "latency": "never",
        "note": "honored in the ledger but never reflected in product selection",
    }


def _flags(delta_history: list[dict[str, Any]], static_looks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Source-quality / brand-register / static-look issues the report should surface (CD #305 S4).
    De-duplicated across drops so a recurring item is one flag, not one-per-drop."""
    flags: list[dict[str, Any]] = []
    for sl in static_looks:
        prods = ", ".join(f"{p.get('brand') or '?'} {p.get('title') or ''}".strip() for p in sl["products"])
        flags.append(
            {
                "kind": "static-look",
                "severity": 3,
                "detail": f"Look '{sl['look']}' resolved to the SAME products across all {sl['drops']} drops "
                f"— repeated signals never changed it: {prods}",
            }
        )
    seen_retailer: set[tuple[str, str]] = set()
    seen_resale: set[tuple[str, str]] = set()
    for d in delta_history:
        for it in _feed_products(d.get("feed")):
            ident = _identity(it)
            if it.get("brand_graph_match") == "retailer-as-brand" and ident not in seen_retailer:
                seen_retailer.add(ident)
                flags.append(
                    {
                        "kind": "retailer-as-brand",
                        "severity": 2,
                        "detail": f"'{it.get('brand')}' looks like the seller ({it.get('source')}), "
                        f"not a garment brand — on '{it.get('title')}'",
                    }
                )
            host = _host(it.get("source"))
            if any(rh in host for rh in _RESALE_HOSTS) and ident not in seen_resale:
                seen_resale.add(ident)
                flags.append(
                    {
                        "kind": "source-quality",
                        "severity": 1,
                        "detail": f"resale/marketplace source ({it.get('source')}) — '{it.get('title')}'",
                    }
                )
    return sorted(flags, key=lambda f: -f["severity"])


def gallery_for_drop(payload: dict[str, Any], drop: int) -> dict[str, Any]:
    """The full feed for drop `drop` (1-indexed over regens; drop 0 = the seed feed), for the MCP
    image-board renderer. Returns {found, drop, label, feed}."""
    meta = payload.get("meta") or {}
    delta_history: list[dict[str, Any]] = list(meta.get("delta_history") or [])
    seed = next((d for d in delta_history if d.get("first")), None)
    regens = [d for d in delta_history if not d.get("first")]
    if drop <= 0:
        rec = seed
        label = "Seed feed (initial drop)"
    elif drop <= len(regens):
        rec = regens[drop - 1]
        label = f"Session {drop} — drop {drop}"
    else:
        return {
            "found": False,
            "drop": drop,
            "available_drops": len(regens),
            "note": f"drop {drop} not found — {len(regens)} regen drops recorded (0 = seed feed)",
        }
    if not rec:
        return {"found": False, "drop": drop, "note": "no feed recorded for this drop"}
    return {"found": True, "drop": drop, "label": label, "delta": rec.get("delta"), "feed": rec.get("feed")}


# --------------------------------------------------------------------------- #
# Digest — the compact text read (CD's cheap channel)                         #
# --------------------------------------------------------------------------- #
def arc_digest(arc: dict[str, Any]) -> str:
    """A few-hundred-token text summary: convergence + signal-latency + top flags. This is the read
    CD gets back inline from the tool (the HTML is for the browser; the gallery for eyes)."""
    c = arc.get("convergence") or {}
    counts = arc.get("counts") or {}
    lines: list[str] = []
    seed = arc.get("seed") or {}
    who = seed.get("persona_id") or arc.get("slug")
    lines.append(f"ARC — {who} ({seed.get('taste_identity') or 'taste eliciting'})")
    lines.append(
        f"{counts.get('regens', 0)} drops · {counts.get('reactions', 0)} reactions · "
        f"{counts.get('coaching', 0)} coaching turns · {len(arc.get('sessions') or [])} sessions"
    )
    trend = [t.get("change_rate") for t in (c.get("change_rate_trend") or [])]
    conv = c.get("converging")
    verdict = "converging" if conv else ("thrashing" if conv is False else "n/a")
    lines.append(f"CONVERGENCE: change_rate {' -> '.join(str(t) for t in trend) or 'n/a'}  [{verdict}]")
    if c.get("stable_looks"):
        lines.append(f"stable looks (every drop): {', '.join(c['stable_looks'])}")
    lines.append("")
    lines.append("SIGNAL LATENCY (drops from signal -> feed responded):")
    sl = arc.get("signal_latency") or []
    if not sl:
        lines.append("  (no signals sent)")
    for row in sl:
        lines.append(
            f"  {row['direction']} '{row['term']}': sent@drop {row.get('sent_before_drop')} -> "
            f"{row['latency']}"
            + (f" (drop {row['responded_drop']})" if row.get("responded_drop") else "")
            + (f"  — {row['note']}" if row.get("note") else "")
        )
    flags = arc.get("flags") or []
    lines.append("")
    lines.append(f"FLAGS ({len(flags)}):")
    for f in flags[:8]:
        lines.append(f"  [{f['kind']}] {f['detail']}")
    if not flags:
        lines.append("  (none)")
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
# HTML report (self-contained; 5 sections)                                    #
# --------------------------------------------------------------------------- #
_ARC_STYLE = """
*{box-sizing:border-box} body{margin:0;font:15px/1.45 -apple-system,Segoe UI,Roboto,sans-serif;color:#1a1a1a;background:#faf9f7}
.wrap{max-width:1080px;margin:0 auto;padding:28px 20px 72px}
h1{font-size:26px;margin:0 0 4px} h2{font-size:17px;margin:34px 0 12px;padding-bottom:6px;border-bottom:2px solid #e6e2db;text-transform:uppercase;letter-spacing:.05em;color:#4a453d}
h3{font-size:15px;margin:0 0 8px;color:#4a453d} h4{font-size:13px;margin:14px 0 6px;text-transform:uppercase;letter-spacing:.04em;color:#8a8175}
.meta{color:#6b6459;font-size:13px}
.seed{background:#fff;border:1px solid #eae5dd;border-radius:12px;padding:18px}
.seed .row{margin:4px 0;font-size:14px} .seed b{color:#4a453d}
.session{background:#fff;border:1px solid #eae5dd;border-radius:12px;padding:18px;margin:16px 0}
.session.pending{border-style:dashed;opacity:.9}
.badge{display:inline-block;border-radius:20px;padding:2px 10px;font-size:12px;font-weight:600;margin-left:8px}
.badge.conv{background:#e3f0e3;color:#2f6b2f} .badge.thrash{background:#f6e3e0;color:#9b3b2f}
.tl{border-left:3px solid #d9d2c6;padding:6px 0 6px 14px;margin:8px 0}
.tl.coach{border-left-color:#b9c4d9} .tl .who{font-weight:600;font-size:13px} .tl .body{font-size:13px;color:#4a453d}
.tl .sub{font-size:12px;color:#8a8175;margin-top:2px}
.delta{font-size:13px;color:#4a453d;margin:10px 0;padding:8px 12px;background:#f4f1ec;border-radius:8px}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(180px,1fr));gap:14px;margin-top:8px}
.card{display:block;text-decoration:none;color:inherit;border:1px solid #e6e2db;border-radius:10px;overflow:hidden;background:#fff}
.card img,.ph{width:100%;height:180px;object-fit:cover;display:block} .ph{background:#f1eee9}
.ct{padding:9px 11px} .ct b{font-weight:600;font-size:14px} .cm{color:#8a8175;font-size:12px;margin-top:3px}
.slot{display:inline-block;background:#efe9df;border-radius:4px;padding:1px 6px;font-size:11px;color:#6b6459;margin-right:4px}
.look{border:1px solid #eae5dd;border-radius:10px;padding:12px;margin:10px 0;background:#fcfbf9}
.look .sub{color:#6b6459;font-size:12px;margin:-2px 0 8px}
.static{border:2px solid #d98b2f;background:#fdf6ec} .static .tag{display:inline-block;background:#d98b2f;color:#fff;border-radius:4px;padding:1px 7px;font-size:11px;font-weight:700;margin-left:6px}
.new{border-left:3px solid #2f6b2f;padding:6px 10px;margin:6px 0;background:#f5f9f5;font-size:13px}
.dropped{border-left:3px solid #b0a89c;padding:4px 10px;margin:4px 0;font-size:13px;color:#6b6459}
.q{font-family:ui-monospace,Menlo,monospace;font-size:12px;background:#efe9df;border-radius:4px;padding:1px 5px}
.reg{display:inline-block;border-radius:4px;padding:0 6px;font-size:11px;font-weight:600}
.reg.vouched{background:#e3f0e3;color:#2f6b2f} .reg.retailer-as-brand{background:#f6e3e0;color:#9b3b2f} .reg.unknown{background:#eee;color:#777}
table{border-collapse:collapse;width:100%;font-size:13px;margin-top:8px} th,td{text-align:left;padding:6px 10px;border-bottom:1px solid #eee} th{color:#8a8175;font-weight:600}
.flag{border-left:4px solid #b0a89c;padding:8px 12px;margin:8px 0;font-size:13px;background:#fff;border-radius:0 8px 8px 0}
.flag.s3{border-left-color:#d98b2f;background:#fdf6ec} .flag.s2{border-left-color:#c25b4a} .flag.s1{border-left-color:#c9a94a}
.prof{font-size:12px;color:#6b6459;margin-top:8px} .prof code{background:#f1eee9;padding:1px 5px;border-radius:4px}
.lat-never{color:#9b3b2f;font-weight:600} .lat-ok{color:#2f6b2f;font-weight:600} .lat-na{color:#8a8175}
"""


def _reg_badge(match: Any) -> str:
    m = str(match or "unknown")
    return f"<span class='reg {_e(m)}'>{_e(m)}</span>"


def _new_item_html(d: dict[str, Any]) -> str:
    if d.get("is_look"):
        lane = f" <span class='meta'>({_e(d.get('taste_lane'))})</span>" if d.get("taste_lane") else ""
        return f"<div class='new'>+ 👔 <b>{_e(d.get('title'))}</b> look rotated in{lane}</div>"
    if d.get("missing"):
        return f"<div class='new'><b>{_e(d.get('title'))}</b> <span class='meta'>(detail not persisted)</span></div>"
    q = f" · query <span class='q'>{_e(d['query'])}</span>" if d.get("query") else ""
    sc = f" · score {_e(round(d['score'], 3))}" if isinstance(d.get("score"), (int, float)) else ""
    return (
        f"<div class='new'>+ <b>{_e(d.get('title'))}</b> — {_e(d.get('brand') or '?')} · {_e(d.get('price') or '?')} "
        f"{_reg_badge(d.get('brand_graph_match'))}<br>"
        f"<span class='meta'>[{_e(d.get('origin') or '?')}] {_e(d.get('rationale') or '')}{q}{sc} · via {_e(d.get('source') or '?')}</span></div>"
    )


def _look_block(le: dict[str, Any], static_keys: set[str]) -> str:
    is_static = _look_key(le) in static_keys
    cls = "look static" if is_static else "look"
    tag = "<span class='tag'>UNCHANGED ACROSS DROPS</span>" if is_static else ""
    cards = "".join(_card(it, label=it.get("slot") or "") for it in (le.get("items") or []))
    sub = f"{_e(le.get('taste_lane'))} · palette {_e(le.get('palette'))} · {_e(le.get('covered'))}/{_e(le.get('role_total'))} roles"
    return f"<div class='{cls}'><h3>👔 {_e(le.get('name') or _look_key(le))}{tag}</h3><div class='sub'>{sub}</div><div class='grid'>{cards}</div></div>"


def _event_html(e: dict[str, Any]) -> str:
    if e.get("_type") == "coaching":
        kf = e.get("knowledge_fired")
        kf_txt = f" · knowledge: {_e(', '.join(kf) if isinstance(kf, list) else kf)}" if kf else ""
        lat = f" · {_e(e.get('latency_ms'))}ms" if e.get("latency_ms") else ""
        return (
            f"<div class='tl coach'><div class='who'>💬 coaching · {_e(e.get('intent') or 'chat')}</div>"
            f"<div class='body'>“{_e(e.get('user_text'))}”</div>"
            f"<div class='sub'>Eura: {_e(e.get('response'))}{kf_txt}{lat}</div></div>"
        )
    kind = str(e.get("kind") or "feedback")
    glyph = {
        "positive": "👍 liked",
        "negative": "👎 not my style",
        "interest": "👁 opened",
        "feedback": "✎ feedback",
    }.get(kind, kind)
    act = _e(e.get("message")) if kind == "feedback" else f"{glyph}: {_e(e.get('ref') or '')}"
    reply = f"<div class='sub'>Eura: {_e(e.get('reply'))}</div>" if e.get("reply") else ""
    return f"<div class='tl'><div class='who'>{glyph if kind != 'feedback' else '✎ feedback'}</div><div class='body'>{act}</div>{reply}</div>"


def _profile_html(prof: dict[str, Any] | None) -> str:
    if not prof:
        return ""
    state = prof.get("state") or {}

    def _fmt(v):
        if isinstance(v, dict):
            return ", ".join(f"{k}" for k in v) or "—"
        return ", ".join(str(x) for x in (v or [])) or "—"

    return (
        f"<div class='prof'>profile Eura used: toward <code>{_e(_fmt(state.get('toward')))}</code> · "
        f"away <code>{_e(_fmt(state.get('away')))}</code> · rejected <code>{_e(_fmt(state.get('rejected')))}</code> · "
        f"prefs <code>{_e(_fmt(prof.get('preferences')))}</code></div>"
    )


def _session_html(s: dict[str, Any], static_keys: set[str]) -> str:
    n = s.get("n")
    if s.get("pending"):
        events = "".join(_event_html(e) for e in s.get("events") or [])
        return (
            f"<section class='session pending'><h3>Session {n} <span class='meta'>(open — no drop yet)</span></h3>"
            f"<h4>Interactions</h4>{events or '<div class=meta>—</div>'}"
            f"<div class='meta'>These signals are in the ledger; the next drop will fold them.</div></section>"
        )
    delta = s.get("delta") or {}
    cr = delta.get("change_rate")
    badge = ""
    if isinstance(cr, (int, float)):
        badge = f"<span class='badge {'conv' if cr < 1.0 else 'thrash'}'>change_rate {cr}</span>"
    events = "".join(_event_html(e) for e in s.get("events") or [])
    new_html = "".join(_new_item_html(d) for d in s.get("new_detail") or [])
    dropped_html = "".join(
        f"<div class='dropped'>&minus; {_e(d.get('title'))} <span class='meta'>({_e(d.get('brand') or '?')}, was {_e(d.get('origin') or '?')})</span></div>"
        for d in s.get("dropped_detail") or []
    )
    feed = s.get("feed") or {}
    looks_html = "".join(_look_block(le, static_keys) for le in feed.get("looks") or [])
    std = feed.get("items") or []
    std_html = f"<div class='grid'>{''.join(_card(it) for it in std)}</div>" if std else ""
    delta_line = (
        f"<div class='delta'>Drop {n}: kept {_e(delta.get('kept'))} · new {_e(delta.get('new'))} · "
        f"dropped {_e(delta.get('dropped'))} · moved {_e(delta.get('moved'))} · change_rate {_e(cr)}</div>"
        if delta
        else ""
    )
    return (
        f"<section class='session'><h3>Session {n}{badge}</h3>"
        f"<h4>Interactions this session</h4>{events or '<div class=meta>—</div>'}"
        f"{delta_line}"
        f"{('<h4>New this drop</h4>' + new_html) if new_html else ''}"
        f"{('<h4>Dropped</h4>' + dropped_html) if dropped_html else ''}"
        f"<h4>The drop</h4>{looks_html}{std_html}"
        f"{_profile_html(s.get('effective_profile'))}</section>"
    )


def _seed_html(seed: dict[str, Any], seed_feed: dict[str, Any] | None, static_keys: set[str]) -> str:
    def _row(label, val):
        if not val:
            return ""
        v = (
            ", ".join(str(x) for x in val)
            if isinstance(val, list)
            else (", ".join(f"{k}: {v}" for k, v in val.items()) if isinstance(val, dict) else str(val))
        )
        return f"<div class='row'><b>{_e(label)}:</b> {_e(v)}</div>"

    rows = (
        _row("taste", seed.get("taste_identity"))
        + _row("occasion", seed.get("occasion"))
        + _row("owns", seed.get("owns"))
        + _row("known facts", seed.get("known_facts"))
        + _row("preferences", seed.get("preferences"))
        + _row("rejections", seed.get("rejections"))
    )
    feed_html = ""
    if seed_feed:
        looks = "".join(_look_block(le, static_keys) for le in seed_feed.get("looks") or [])
        std = seed_feed.get("items") or []
        std_html = f"<div class='grid'>{''.join(_card(it) for it in std)}</div>" if std else ""
        feed_html = f"<h4>Starting feed (seed drop)</h4>{looks}{std_html}"
    return f"<div class='seed'>{rows or '<div class=meta>blank start — eliciting</div>'}{feed_html}</div>"


def _convergence_html(c: dict[str, Any]) -> str:
    trend = c.get("change_rate_trend") or []
    conv = c.get("converging")
    badge = (
        f"<span class='badge {'conv' if conv else 'thrash'}'>{'converging' if conv else 'thrashing'}</span>"
        if conv is not None
        else ""
    )
    trend_rows = "".join(f"<tr><td>Drop {t['drop']}</td><td>{_e(t.get('change_rate'))}</td></tr>" for t in trend)
    growth = c.get("ledger_growth") or []
    growth_rows = "".join(
        f"<tr><td>Drop {g['drop']}</td><td>{_e(g['toward'])}</td><td>{_e(g['away'])}</td><td>{_e(g['rejected'])}</td></tr>"
        for g in growth
    )
    stable = ", ".join(c.get("stable_looks") or []) or "—"
    saved = ", ".join(str(s) for s in (c.get("saved") or [])) or "—"
    return (
        f"<div>Change-rate trend {badge}<table><tr><th>Drop</th><th>change_rate</th></tr>{trend_rows}</table></div>"
        f"<h4>Ledger growth</h4><table><tr><th>Drop</th><th>toward</th><th>away</th><th>rejected</th></tr>{growth_rows}</table>"
        f"<div class='prof'>Looks stable across every drop: <b>{_e(stable)}</b> · Saved shelf: {_e(saved)}</div>"
    )


def _latency_html(rows: list[dict[str, Any]]) -> str:
    if not rows:
        return "<div class='meta'>No signals sent this arc.</div>"
    body = ""
    for r in rows:
        lat = r.get("latency")
        cls = "lat-never" if lat in ("never", "pending") else ("lat-na" if lat == "n/a" else "lat-ok")
        resp = f"drop {r['responded_drop']}" if r.get("responded_drop") else "—"
        body += (
            f"<tr><td>{_e(r['direction'])} <b>{_e(r['term'])}</b></td><td>{_e(r.get('sent_before_drop'))}</td>"
            f"<td>{_e(resp)}</td><td class='{cls}'>{_e(lat)}</td><td class='meta'>{_e(r.get('note'))}</td></tr>"
        )
    return f"<table><tr><th>Signal</th><th>Sent @ drop</th><th>Responded</th><th>Latency</th><th>Note</th></tr>{body}</table>"


def _flags_html(flags: list[dict[str, Any]]) -> str:
    if not flags:
        return "<div class='meta'>No flags — clean run.</div>"
    return "".join(
        f"<div class='flag s{_e(f['severity'])}'><b>[{_e(f['kind'])}]</b> {_e(f['detail'])}</div>" for f in flags
    )


def render_arc_html(arc: dict[str, Any]) -> str:
    """Render the structured arc to a self-contained HTML report (5 sections; no external refs)."""
    seed = arc.get("seed") or {}
    who = seed.get("persona_id") or arc.get("slug")
    static_keys = {sl["look_key"] for sl in arc.get("static_looks") or []}
    variant = f" · <span class='meta'>{_e(seed.get('variant'))}</span>" if seed.get("variant") else ""
    counts = arc.get("counts") or {}
    sessions_html = "".join(_session_html(s, static_keys) for s in arc.get("sessions") or [])
    return (
        f"<!doctype html><html><head><meta charset='utf-8'>"
        f"<meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"<title>Eura arc — {_e(who)}</title><style>{_ARC_STYLE}</style></head><body><div class='wrap'>"
        f"<h1>Evolution arc — {_e(who)}{variant}</h1>"
        f"<div class='meta'>{_e(counts.get('regens'))} drops · {_e(counts.get('reactions'))} reactions · "
        f"{_e(counts.get('coaching'))} coaching turns · {_e(len(arc.get('sessions') or []))} sessions</div>"
        f"<h2>1 · Seed</h2>{_seed_html(seed, arc.get('seed_feed'), static_keys)}"
        f"<h2>2 · Sessions</h2>{sessions_html or '<div class=meta>no drops yet</div>'}"
        f"<h2>3 · Convergence</h2>{_convergence_html(arc.get('convergence') or {})}"
        f"<h2>4 · Flags</h2>{_flags_html(arc.get('flags') or [])}"
        f"<h2>5 · Signal latency</h2>{_latency_html(arc.get('signal_latency') or [])}"
        f"</div></body></html>"
    )


def write_arc_report(html: str, slug: str, *, out_dir: str | Path | None = None) -> str:
    """Write the report to `evals/sandbox/arc_<slug>_<ts>.html` (or `out_dir`); return the path."""
    d = Path(out_dir) if out_dir is not None else DEFAULT_REPORT_DIR
    d.mkdir(parents=True, exist_ok=True)
    ts = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    path = d / f"arc_{slug}_{ts}.html"
    path.write_text(html, encoding="utf-8")
    return str(path)
