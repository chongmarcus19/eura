# Eura Mart — Slice 1 Response Contract (§4.1c)

**Status:** Step-0 deliverable (CD hard gate 2). This is the mapping table the build
must land + get reviewed **before any feed code**. It is enforced by the shape-contract
test `backend/tests/test_mart_app_contract.py`, which locks the mapping against the
frozen frontend type (`frontend/src/services/api/mart.types.ts`) — the guardrail that
stops the drift class that killed `cv_gate`.

**Scope:** how the harness's blended-feed dict (`services/mart/harness/feed_blend.py::
build_blended_feed`) serializes into the app's REST `GET /mart/feed` `data` payload, under
`api/CLAUDE.md`'s **never-remove-response-fields** rule.

**Non-goal:** wiring the route (that's Slice 1a) or reworking `MartScreen` copy (1d). This
doc + its test fix the *shape*; 1a/1d consume it.

---

## 0. The two shapes

**Harness side** — a blended-feed dict. The relevant substructure:

```
blend = {
  "feed":  [ <entry>, ... ],   # ordered: look containers LEAD, then standalone items (CD #189)
  "looks": [ <look entry> ],   # the look containers only
  "items": [ <item entry> ],   # the standalone pieces only (== non-look entries of feed)
  "origins": {...}, "size": N, "ratio": "2:7", "thin": bool, ...
}
```

- **standalone item entry** (`feed_blend._item_entry` over `feed._flat`):
  `{type:"item", category, need, origin, rationale, score, product_id, title, brand,
    price, price_currency, rating, reviews, source, url, image_url, retailer_url}`
  *(product_id / price_currency / rating / reviews are ADDED by the §1 propagation fix.)*
- **look container entry** (`feed_blend.look_to_feed_entry`):
  `{type:"look", look_id, name, taste_lane, palette, silhouette, eura_pov, items[],
    item_count, role_total, covered, complete, set_score, set_coherence, grade?}` where
  each look item is `{slot, category, descriptor, eura_pov, role_score, on_color,
  product_id, title, brand, price, source, url, image_url, retailer_url}`
  *(product_id ADDED by the §1 propagation fix.)*

**App side** — `data` must remain a superset of `MartFeedResponse` + `MartProduct`
(`mart.types.ts`), because the never-remove rule forbids dropping a field any shipped
client reads.

The serializer lives in `services/mart/app_feed.py` (`build_app_feed_response(blend, …)`),
a pure function 1a calls after `Mart.ensure_feed()`.

---

## 1. `product_id` propagation (the BLOCKER, §4.1c)

SerpAPI returns `product_id` (`search_service.py:249`); `engine.Product.to_dict()`
carries it (`engine.py:90`); `runner.run_spec` returns `[p.to_dict() …]`. It is present on
`_flat`'s input `p` and simply **dropped** at `feed.py:53-64`. Fix = additive:

- `feed._flat`: add `product_id`, `price_currency`, `rating`, `reviews`.
- `looks_resolver._summary`: add `product_id`, `price_currency`, `rating`, `reviews` — this is
  the hop that builds each look role's `product` dict, and it **whitelists** fields, so it drops
  `product_id` one hop *before* `look_to_feed_entry` can carry it. Without this, every look
  piece falls to a synthetic id on the real pipeline (its docstring claims it "mirrors
  `feed._flat`" — that broke when `_flat` gained the id).
- `feed_blend.look_to_feed_entry` items: add `product_id` **and `price_currency`** (else a look
  piece's currency stays hardwired to `"USD"` in the serializer).

Additive only — every existing consumer reads by key, and no test asserts an exact key-set
on a feed item (verified against `test_mart_feed.py`, `test_feed_blend.py`,
`test_mart_frozen.py`). Selection/scoring/order untouched → the frozen A/B measurement is
unaffected.

**Why it's load-bearing:** `mart_bookmarks` PK is `(user_id, product_id)`; analytics
(`/mart/events`) and the frontend `keyExtractor` key on it. Without a stable id, save /
un-save / impression-dedup all break.

**Fallback for a missing id** (mock/dev path, or a SerpAPI row with no `product_id`):
synthesize a **stable** id `syn_<sha1(title|source)[:16]>`. Stable so the same product keys
the same bookmark across drops. Real SerpAPI id always wins when present.

**Diff-able persistence (CD #7):** the response keeps `items[]` in feed order (position =
index) and every entry carries `product_id`. The full ordered drop also persists in the
ledger `feed` (`Mart.snapshot()["ledger"]["feed"]`). So the later delta surface
(kept/new/dropped/moved) is a READ over (product_id, index) — no persistence re-architecture.

---

## 2. `MartProduct` field mapping (standalone `items[]`)

Rule key: **KEEP** = real value from harness · **DERIVE** = computed/renamed ·
**DEPRECATE-KEEP** = no harness equivalent, retained non-breaking per never-remove.

| `MartProduct` field | req? | Disposition | Source |
|---|---|---|---|
| `product_id` | ✓ | **KEEP** | `entry.product_id` or `syn_<hash(title\|source)>` |
| `title` | ✓ | KEEP | `entry.title` |
| `brand` | ✓ | KEEP | `entry.brand` |
| `price` | ✓ | KEEP | `entry.price` (raw string, e.g. `"$120"`) |
| `currency` | ✓ | DERIVE | `entry.price_currency or "USD"` |
| `image_url` | ✓ | KEEP | `entry.image_url` |
| `product_url` | ✓ | DERIVE | `entry.retailer_url or entry.url` (resolved retailer link wins) |
| `source` | ✓ | KEEP | `entry.source` |
| `rating` | ✓ | KEEP | `entry.rating` (null ok) |
| `reviews` | ✓ | KEEP | `entry.reviews` (null ok) |
| `gap_id` | ✓ | **DEPRECATE-KEEP** | `entry.origin or "affinity"` — kept non-null for keyExtractor/analytics; **semantics retired** (was closet-gap type). 1d stops branching UI copy on it. |
| `gap_title` | ✓ | DEPRECATE-KEEP | `entry.rationale or ""` |
| `mode` | ✓ | **DEPRECATE-KEEP** | constant `"starter"` — the SAFE member of the frozen `"starter"\|"gap"` union. `"gap"` would make shipped clients fire the retired `/mart/feed/item` scoring fetch on every card tap (`MartScreen.handleItemPress`), rendering a fabricated 0% "Closet Integration" block on zero-closet users and a permanent error once that endpoint is retired. `"starter"` renders only benign essential copy. 1d still reworks the detail modal to read `origin`/`rationale` and drops the mode branch. |
| `integration_score` | ✓ | DEPRECATE-KEEP | `null` (frontend hides the score block when null) |
| `outfit_unlock_count` | ✓ | DEPRECATE-KEEP | `null` (`(x ?? 0) > 0` → skipped) |
| `best_pairings` | ✓ | DEPRECATE-KEEP | `[]` (`.length > 0` guards) |
| `gap_category` | – | DERIVE | `entry.category or ""` (real harness category!) |
| `gap_severity` | – | DEPRECATE | omit (optional) |
| `viable_outfits` | – | DEPRECATE | omit (optional) |
| `verdict` | – | DEPRECATE | omit (optional) |
| `confidence` | – | DEPRECATE | omit (optional) |
| `is_favorite_brand` | – | **DEPRECATE** | omit. Optional, and **never rendered** by the app (type-only). It was fed by `user_favorite_brands`, whose only write path is a manual brand-picker UI — hand-curation is the closet-first friction the product rejects. Eura learns brand affinity **implicitly**: a positive signal on a card resolves to the item's brand and increments the ledger's `toward` (`mart.py::_resolve_card` / `apply_signal`), which `effective_profile()` projects into the engine's graph-prefer boost. That is the one brand channel; it lands with Slice 2. Retiring the picker UI + `/mart/brands*` + `user_favorite_brands` is a follow-up deletion PR. |

**Additive harness-native fields** (new, safe — clients ignore unknown keys; 1d renders
them): `origin`, `rationale`, `category`, `need`, `score`, `retailer_url`.

> The six DEPRECATE-KEEP fields the kickoff named — `gap_id`, `gap_title`, `mode`,
> `integration_score`, `best_pairings`, `outfit_unlock_count` — are all **kept present with
> safe defaults**, never removed. Their old closet-gap semantics are dead; 1d reworks the
> `MartScreen` copy that reads them (`getBadgeText`, `getDetailText`, the detail modal's
> integration section) to read `origin`/`rationale`/`category` instead.

---

## 3. Look container serialization (`MartLook`, NEW)

The grid has no outfit-container concept (1d adds a Look card). A look serializes as a
**new additive `data.looks[]` array** — it is NOT flattened into `items[]` (flattening
destroys the set entity, CD #188) and NOT force-fit into `MartProduct`.

```jsonc
{
  "type": "look",
  "look_id": "old_money_weekend",
  "product_id": "look:old_money_weekend",   // synthetic, for bookmark/analytics keying of a saved look
  "name": "...", "taste_lane": "...", "palette": "...",
  "silhouette": "...", "eura_pov": "...",
  "item_count": 4, "role_total": 5, "covered": 4, "complete": false,
  "set_score": 0.82, "set_coherence": 0.88,
  "items": [ {                              // MartLookItem — a piece inside the look
    "product_id": "...",                    // real SerpAPI id or syn_<hash>
    "title": "...", "brand": "...", "price": "...", "currency": "USD",
    "image_url": "...", "product_url": "...", "source": "...",
    "slot": "...", "category": "...", "descriptor": "...",
    "eura_pov": "...", "role_score": 0.8, "on_color": true
  } ]
}
```

**A saved look** gets `product_id = "look:<look_id>"` — a stable synthetic distinct from any
piece id, so `mart_bookmarks` / `/mart/events` key a look as one entity (a look reacts as a
unit, CD #200). Its `product_data` blob is the whole `MartLook`.

`data.items[]` stays exactly `MartProduct[]` (the standalone pieces), so the **existing
product grid renders with zero change**; the Look card (1d) is a separate section fed by
`data.looks[]`.

---

## 4. `MartFeedResponse` (top-level `data`) mapping

| field | req? | Disposition | Value |
|---|---|---|---|
| `mode` | ✓ | DEPRECATE-KEEP | `"starter"` (feed-level starter/gap banner is retired; the safe union member — 1d reworks `renderHeader`) |
| `item_count` | ✓ | DERIVE | `len(items)` (standalone pieces) |
| `closet_size` | ✓ | KEEP | `db.count_active_items(user_id)` (still meaningful; closet is optional enrichment, never a gate) |
| `items` | ✓ | KEEP | serialized standalone pieces, in feed order |
| `message` | ✓ | DERIVE | a short drop line (e.g. `"Your drop — 2 looks and 7 pieces."`) |
| `page` | ✓ | **DEPRECATE-KEEP** | `1` |
| `has_more` | ✓ | **DEPRECATE-KEEP** | `false` |
| `gap_count` | – | DEPRECATE-KEEP | `len(items)` (feeds the header count; optional) |
| `overall_score` | – | DEPRECATE | omit (optional) |
| `looks` | – | **NEW** | serialized `MartLook[]` (§3) |
| `feed_meta` | – | **NEW** | `{size, ratio, origins, thin}` — drop provenance (additive) |

### Pagination decision — **one drop, no pages**

The feed is a **stable drop** (CD #207 P0-B), not a paged search. `page` / `has_more` are
**kept present and inert** (`page:1`, `has_more:false`) so no client breaks; the frontend's
`loadNextPage` guards on `has_more` and simply never paginates. Retiring pagination as a
real behavior is a spec'd frontend simplification for 1d, not a field removal.

---

## 5. What the contract test locks

`backend/tests/test_mart_app_contract.py`:

1. Parses `mart.types.ts` for `MartProduct` + `MartFeedResponse` **required** fields
   (non-`?`), falling back to a frozen list if the file is absent (CI backend-only). If the
   TS file is present, the frozen list must be a subset of it (so the two can't silently
   diverge).
2. Asserts `build_app_feed_response(blend)` output contains **every required** top-level
   field and every required `MartProduct` field on each `items[]` entry.
3. Asserts `product_id` propagation: a SerpAPI id survives; a missing id yields a **stable**
   `syn_…` id (same `(title, source)` → same id).
4. Asserts a look serializes to the §3 `MartLook` shape with `product_id == "look:<id>"`
   and each look item carrying a non-empty `product_id`.
5. Asserts `page==1 / has_more==False` (the one-drop contract) and that the six named
   DEPRECATE-KEEP fields are present with their safe defaults.

Nothing else in Slice 1 starts until this table + test are landed and reviewed.
