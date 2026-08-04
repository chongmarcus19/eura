# Brand-graph audit worklist — R3 Pass G

**Status:** produced 2026-08-04 from the Pass G investigation (spec Problem 16, steps 41–46). CD board id 5.
**Audience:** Marcus. These are **candidate worklists, not changes.**

> **CANDIDATES ONLY — CC EDITS NO DATA FILE.**
> `brand_graph.jsonl`, `entries.jsonl` and `rejection_lexicon.jsonl` are founder-authored by rule.
> CC proposes, Marcus vouches, and the file moves only on a `brand-graph-update-*` /
> `rejection-lexicon-update-*` branch (`.githooks/pre-commit` + the CI **Curated Data Guard**).
> Nothing in this document has been applied.

---

## Provenance

Every row below is drawn from the **33 Phase 1 reports CD named** (board id 5, Answer 1) — all 33
verified present on disk:

| persona | reports | file pattern |
|---|---|---|
| Dev | 11 | `evals/feed_report_blend_dev_20260730-{205248,205405,205545,205748,205840,210038,210349,210603,210649,210832,210924}.html` |
| Marcus | 11 | `evals/feed_report_blend_marcus_20260730-{213022,213126,213242,213405,213508,213659,213902,214101,214310,214353,214526}.html` |
| Richard | 11 | `evals/feed_report_blend_inline_20260730-{222259,222445,222643,223016,223440,223732,224031,224335,224439,224534,224635}.html` |

Excluded per CD: `221822`, `221915`, `222037` (discarded first attempt).
This narrows the 66-report / 97-brand superset in the Pass G board post to the real arc.

**Totals: 395 cards · 75 distinct feed brands · 44 on-graph · 31 off-graph.**

Extraction reads the `<div class='meta'>` block per card (`data-source` where present, else the token
before the `$price`), HTML-unescaped. Mock sources (`brand-a/b/c.com`) excluded.

---

## (a0) PRIORITY — the `workwear` word-sense collision

**Added 2026-08-04 from CD board id 10 §2, then re-measured.** This is the top of the worklist: it has
a measured consequence attached, not a tidiness argument.

**What happened.** On the live Marcus wk4 run, `away: rugged workwear` resolved to `{outdoor, workwear}`
and the gate's pool exclusion removed 35 brands. Measured on the `suits` shelf, before and after the
same sentence:

| | steered brands for a `suits` need |
|---|---|
| before the pivot | `suitsupply`, `indochino`, `suitshop`, `charles_tyrwhitt` |
| after "more tailored and refined" | `todd_snyder`, `bottega_veneta`, `burberry`, `balenciaga`, `banana_republic`, `spier_mackay` |

The user asked for **more tailored** and the gate deleted all four affordable made-to-measure suiting
houses, leaving three luxury houses the budget ceiling then can't reach. That is the causal chain to
H&M / Abercrombie / Banana Republic in the post-pivot feed.

**The cause is a word collision, and the rows say so themselves.** The graph vocabulary uses `workwear`
in the *heritage-rugged* sense (Carhartt, Filson, Stan Ray, Dickies). Four rows use it in the
*office-attire* sense, in their own authored prose:

| slug | tags | the row's own words | verdict |
|---|---|---|---|
| `suitsupply` | classic, workwear | "treats the suit as a **daily uniform**" | **collision** |
| `indochino` | classic, workwear | "its point of view is **classic workwear** dressed up" | **collision** |
| `charles_tyrwhitt` | classic, prep, workwear | "treats **classic workwear** as a starting point"; "reliable choice for **workwear**" | **collision** |
| `suitshop` | classic, workwear | "those who want **classic workwear** that doesn't break the bank"; "**professionals**" | **collision** |

All four are `provenance.source = unvetted`, i.e. already in the 105-row re-vetting backlog
(`python -m services.fashion.brand_provenance --list`).

**CD's other two named brands are different cases — I would not treat them the same:**

| slug | the row's own words | verdict |
|---|---|---|
| `buck_mason` | "American basics with a **slight workwear lean**. Heavier fabrics, more structured fits" | **defensible.** Correct sense. The question is whether *slight* should earn a tag that hard-excludes, not whether the tag means the right thing. |
| `corridor` | "Camp collar shirts with original prints, interesting knits" — no workwear signal anywhere in the row | **unsupported**, but not a sense collision. Different defect, lower stakes. |

**Two brands I checked and am NOT proposing**, recorded so they are not audited twice: `taylor_stitch`
("workwear durability… a life lived **outside the office**") and `engineered_garments` ("mid-century U.S.
**workwear**", chore coats, fatigue pants) both use the correct rugged sense. They surfaced in my scan
only as false positives — a substring hit on "office", and a suiting shelf respectively. `taylor_stitch`
remains on the (a) list for its five-tag breadth, which is a separate question.

**The mechanism note that survives even a perfect audit** — a ruling question for Marcus, not a change
I am proposing. The `away` pool exclusion (`brand_gate.py:505`, board #31 item 3a, R2-shipped and
explicitly left untouched by Pass B) is a **hard drop on a taste tag**, and E4/G9 ratified the opposite
for the score model: *tags demote, never drop*. It is also **magnitude-blind** — measured, the exclusion
set is byte-identical at no-score, soft (−3), strong (−5) and eliminate (−10). So one dial-down removes
37% of the graph (39 of 105) however gently it was phrased, and correcting these six rows shrinks the
blast radius without changing that shape.

---

## (a) `taste_directions` review — 44 on-graph brands, by card count

Tag-count distribution: **1 tag ×3 · 2 ×15 · 3 ×19 · 4 ×5 · 5 ×1**. Graph-wide mean is 2.42.

**Where I would start, and why.** The recurring defect is a tag set broad enough to clear lanes the
brand does not really serve — the 2026-07-29 DESIGN_LOG entry recorded it on Sporty & Rich
(`minimalist` + `prep` let it beat Sunspel and Rowing Blazers for ava/claire). The same shape is
visible here on the high-volume rows:

- **`taylor_stitch` (5 tags: classic, creative, outdoor, prep, workwear)** — the broadest row in the
  graph. It clears essentially every men's lane, which is how it shipped to both Marcus (rugged) and
  Richard (refined-casual) in the same arc. `creative` and `prep` are the two I would question.
- **`new_balance` (4: streetwear, casual-default, minimalist, workwear)** — `workwear` on a sneaker
  brand is doing work it probably should not.
- **`levis` (4: casual-default, workwear, classic, streetwear)** — same question, and it is 19 cards.
- **`nike` (3: streetwear, casual-default, athletic)** — surfaced to **all three personas**, including
  Richard, whose feed it should arguably never enter. This is the row Pass E's Marcus pivot was
  fighting.
- **`rogue_territory` (4)** and **`todd_snyder` (4)** — flagged for completeness. Note
  `todd_snyder` carries `fashion-forward`, which is **load-bearing and must not be pruned**: the Pass C
  measurement showed pruning on it cost Todd Snyder, Our Legacy, A.P.C. and Acne Studios.

| cards | feed brand | slug | tier | taste_directions | n | url | personas |
|---|---|---|---|---|---|---|---|
| 31 | Stüssy | `stussy` | accessible | streetwear, casual-default | 2 | ❌ | dev |
| 24 | Nike | `nike` | entry_to_accessible | streetwear, casual-default, athletic | 3 | ❌ | dev, marcus, richard |
| 23 | Taylor Stitch | `taylor_stitch` | premium | classic, creative, outdoor, prep, workwear | 5 | ✅ | marcus, richard |
| 20 | Nautica | `nautica` | entry_plus | outdoor, prep, casual-default | 3 | ✅ | marcus, richard |
| 19 | Levi's | `levis` | entry_plus | casual-default, workwear, classic, streetwear | 4 | ❌ | dev, richard |
| 18 | Rogue Territory | `rogue_territory` | premium | casual-default, creative, streetwear, workwear | 4 | ✅ | dev, marcus |
| 15 | Noah | `noah` | premium | streetwear, creative | 2 | ✅ | dev |
| 14 | Aimé Leon Dore | `aime_leon_dore` | premium | streetwear, prep, creative | 3 | ❌ | dev, richard |
| 13 | Filson | `filson` | premium | outdoor, workwear | 2 | ✅ | marcus |
| 11 | H&M | `hm` | entry | casual-default | 1 | ❌ | dev, marcus, richard |
| 11 | J.Crew | `jcrew` | accessible | classic, prep, casual-default | 3 | ❌ | marcus, richard |
| 9 | Champion | `champion` | entry_plus | athletic, casual-default, streetwear | 3 | ✅ | marcus |
| 7 | New Balance | `new_balance` | entry_to_premium | streetwear, casual-default, minimalist, workwear | 4 | ❌ | dev, richard |
| 7 | Red Wing | `red_wing` | premium | classic, outdoor, workwear | 3 | ✅ | marcus |
| 7 | Flint and Tinder | `flint_and_tinder` | accessible | casual-default, outdoor, workwear | 3 | ✅ | marcus, richard |
| 6 | Abercrombie & Fitch | `abercrombie` | entry_plus | classic, casual-default, prep | 3 | ❌ | dev, richard |
| 6 | Belstaff | `belstaff` | premium | outdoor, classic | 2 | ✅ | marcus |
| 6 | Todd Snyder | `todd_snyder` | premium | classic, creative, fashion-forward, prep | 4 | ✅ | marcus, richard |
| 6 | Banana Republic | `banana_republic` | accessible | classic, prep | 2 | ✅ | marcus, richard |
| 5 | Gap | `gap` | entry | casual-default, classic | 2 | ❌ | dev, marcus |
| 5 | Carhartt WIP | `carhartt_wip` | accessible | streetwear, workwear, casual-default | 3 | ❌ | dev |
| 5 | Ralph Lauren | `ralph_lauren` | entry_plus_to_premium | classic, prep, casual-default | 3 | ❌ | marcus, richard |
| 4 | Fear of God | `fear_of_god` | premium | fashion-forward, streetwear | 2 | ✅ | dev |
| 4 | Uniqlo | `uniqlo` | entry | minimalist, casual-default | 2 | ❌ | dev, richard |
| 4 | Quince | `quince` | accessible | minimalist, classic | 2 | ✅ | richard |
| 3 | Sporty & Rich | `sporty_and_rich` | premium | athletic, casual-default, streetwear | 3 | ✅ | dev |
| 3 | Wrangler | `wrangler` | entry_plus | casual-default, outdoor, workwear | 3 | ✅ | dev, marcus |
| 3 | Timberland | `timberland` | accessible | outdoor, workwear | 2 | ✅ | dev, marcus |
| 3 | Buck Mason | `buck_mason` | accessible | classic, casual-default, workwear | 3 | ❌ | marcus |
| 3 | Stan Ray | `stan_ray` | entry_plus | workwear, casual-default | 2 | ✅ | marcus |
| 3 | Spier & Mackay | `spier_mackay` | premium | classic, prep | 2 | ✅ | marcus, richard |
| 2 | Kith | `kith` | premium | streetwear, fashion-forward | 2 | ✅ | dev |
| 2 | Carhartt | `carhartt` | entry_plus | workwear | 1 | ❌ | marcus |
| 1 | Adidas | `adidas` | entry_to_accessible | streetwear, casual-default, athletic | 3 | ❌ | dev |
| 1 | Salomon | `salomon` | accessible_to_premium | outdoor, fashion-forward, streetwear | 3 | ❌ | dev |
| 1 | 3sixteen | `3sixteen` | premium | classic, streetwear | 2 | ✅ | dev |
| 1 | A Bathing Ape | `bape` | premium | streetwear, creative, fashion-forward | 3 | ✅ | dev |
| 1 | Clarks | `clarks` | accessible | classic, outdoor | 2 | ✅ | marcus |
| 1 | Patagonia | `patagonia` | accessible_to_premium | outdoor, casual-default, workwear | 3 | ❌ | marcus |
| 1 | Jordan Brand | `jordan_brand` | premium | athletic, streetwear | 2 | ✅ | marcus |
| 1 | Rowing Blazers | `rowing_blazers` | premium | prep, classic, creative | 3 | ✅ | marcus |
| 1 | SuitShop | `suitshop` | accessible | classic, workwear | 2 | ✅ | richard |
| 1 | Vans | `vans` | entry_plus | casual-default, streetwear, creative | 3 | ✅ | richard |
| 1 | Essentials | `essentials` | entry_plus | casual-default, streetwear | 2 | ✅ | richard |

**Do not re-litigate** the deliberate index exclusions (BAPE, Dickies, Champion, Reebok) — they appear
here because they *shipped in the feed*, which is a different question from index membership.

---

## (b) Missing graph rows

### b1 — Named by the Pass G detection work (these cause a real collapse today)

| candidate slug | why | evidence |
|---|---|---|
| `blundstone` | "Filson x Blundstone 500 Chelsea Boot" detects as `filson` alone | Pass G §1a |
| `banana_republic_factory` | collapses to `banana_republic`, inheriting the mainline's tags | Pass G §1b |
| `gap_factory` | collapses to `gap` | Pass G §1b |
| `red_wing_worx` | collapses to `red_wing`, inheriting premium-heritage tags on a work line | Pass G §1b |
| `alex_mill` | the only one of the 20 index brands with no graph record — 388 rows, 339 available (3.1% of the available index). A spoken positive on it is dropped today. | already E14 |

`carhartt` / `carhartt_wip` is the **control** and it passes — both rows exist and detection separates
them correctly. That is what the four above should look like.

### b2 — Off-graph brands the Phase 1 arc surfaced (31)

Most of this list is **retailers, marketplaces, or display-name noise, not brands** — `Straight Fit` is
the display-name guesser emitting an adjective, which is the failure E9 names. The genuine authoring
candidates are narrow:

**Worth a row:** L.L.Bean · American Eagle Outfitters · BEAMS · Marine Layer · Cole Haan · mnml ·
Bronson Mfg Co · Shaka Wear

**Retailer / marketplace / noise — no row:** DeepSea Locker (11) · BareBones WorkWear (11) ·
Roderer Shoe Center (7) · Huckberry (7) · Bluefly (7) · **Straight Fit (5)** · Sierra (4) ·
FrankyFashion.com (4) · trendxparc.com (2) · joesplacefarms (2) · Jamin Leather (2) ·
desertcart.co.za · Etsy - Seller · The Stockist · Slam Jam · American Bench Craft · Nordstrom ·
Kohl's · Vestiaire Collective · sezane.com · Old Navy · Dillard's · Banana Republic Factory (→ b1) ·
Praesidus Watch Co

---

## (c) `rejection_lexicon.jsonl` candidates

Pass G Item 5 answered **spec step 46 is MOOT** — no price/market tier field is needed. Six of the ten
Phase 1 offenders are already recognised by `domains.classify_source` (Nordstrom Rack → `off_price`;
Banana Republic Factory / Gap Factory → `outlet`; Kohl's / Old Navy → `mass`; Walmart → `marketplace`),
all of which carry a `retailer_rank` demote. The residue **no mechanism touches today** is three names,
all of which classify as `ok`:

| candidate | slug | tier | note |
|---|---|---|---|
| Abercrombie & Fitch | `abercrombie` | entry_plus | on-graph; 6 cards in the arc, reached Dev **and** Richard |
| Vans | `vans` | entry_plus | on-graph |
| Comfort Colors | — | off-graph | merchant-name entry, no graph row |

A tier field cannot reach four of the six lexicon misses at all — Banana Republic Factory, Kohl's,
Comfort Colors and Nordstrom Rack have **no graph row**, which is the same finding that killed the field
the first time (board #3 D2, recorded at `rejection_lexicon.py:16-21`). The two on-graph misses reproduce
the shein/uniqlo collision exactly: `abercrombie` and `vans` are both `entry_plus`, `uniqlo` is `entry`.
No tier boundary separates the two Eura rejects from the one it vouches hardest.

**Also for your eye, an authoring-form question not a code change:** the `fast fashion` row lists the
merchant as `kohls`, and the live display name is `Kohl's`. Measured with the production matcher
(`_matches_name_set`), the apostrophe form does not hit.

**Not a miss, do not add:** UNIQLO shipping to Richard is ratified editorial divergence — deliberately
excluded because the `eura_take` vouches it.

---

## (d) `url` backfill — the 31 rows carrying `url: ""`

The `url` key already exists on every row; this fills a value, it does not add a field. Count matches
the 2026-07-28 DESIGN_LOG recon exactly. 18 of the 31 are brands the Phase 1 arc actually surfaced, so
this is not a dormant list — and the recon itself was **url-coverage-limited by these very rows**, which
is why it undercounted working Shopify endpoints.

Probed 2026-08-04 from a residential connection with the sync job's browser UA
(`scripts/sync_shopify_products._BROWSER_UA`). **A `403`/`404` at the root is an edge bot-block, not a
wrong domain** — nine of the eleven `BLOCKED` rows returned `403`, which is Cloudflare refusing a
non-browser client, and Patagonia/Target serve a soft `404` to the same. Founder review is the
verification step for those.

### LIVE Shopify — `/products.json` returned a catalog (7)

These are directly actionable, and each is also a **candidate for `shopify/brand_config.py`** beyond the
current 20 stores.

| slug | proposed url | probe |
|---|---|---|
| `aime_leon_dore` | https://www.aimeleondore.com | root 200 · products.json 200 |
| `ami_paris` | https://www.amiparis.com | root 200 · products.json 200 |
| `apc` | https://www.apc.fr | root 200 · products.json 200 |
| `corridor` | https://corridornyc.com | root 200 · products.json 200 |
| `everlane` | https://www.everlane.com | root 200 · products.json 200 |
| `percival` | https://www.percivalclo.com | root 200 · products.json 200 |
| `stussy` | https://www.stussy.com | root 200 · products.json 200 |

`aime_leon_dore`, `corridor` and `stussy` are **already in `brand_config.py`** and working — their graph
rows simply never carried the url, which is the recon undercount in one line.

### RESOLVES — domain confirmed, not a Shopify catalog (13)

| slug | proposed url | probe |
|---|---|---|
| `acne_studios` | https://www.acnestudios.com | root 200 |
| `arcteryx` | https://arcteryx.com | root 200 |
| `asket` | https://www.asket.com | root 200 |
| `bonobos` | https://bonobos.com | root 200 |
| `buck_mason` | https://www.buckmason.com | root 200 |
| `carhartt_wip` | https://www.carhartt-wip.com | root 200 |
| `gap` | https://www.gap.com | root 200 |
| `nike` | https://www.nike.com | root 200 |
| `our_legacy` | https://www.ourlegacy.com | root 200 |
| `ralph_lauren` | https://www.ralphlauren.com | root 307 → 200 |
| `uniqlo` | https://www.uniqlo.com | root 200 |
| `zara` | https://www.zara.com | root 200 |
| `amazon_essentials` | https://www.amazon.com/stores/AmazonEssentials/page/1D2E4E7A | root 200 — **a storefront page, not a brand domain. Marcus may prefer to leave this one empty.** |

### BLOCKED — edge refused the probe; domain is proposed, unverified (11)

| slug | proposed url | probe |
|---|---|---|
| `abercrombie` | https://www.abercrombie.com | 403 |
| `adidas` | https://www.adidas.com | 403 |
| `carhartt` | https://www.carhartt.com | 403 |
| `cos` | https://www.cos.com | 403 |
| `hm` | https://www2.hm.com | 403 |
| `jcrew` | https://www.jcrew.com | 403 |
| `levis` | https://www.levi.com | 403 |
| `new_balance` | https://www.newbalance.com | 403 |
| `patagonia` | https://www.patagonia.com | 404 (soft block — every path 404s to a non-browser) |
| `salomon` | https://www.salomon.com | 403 |
| `target_goodfellow` | https://www.target.com/b/goodfellow-co/-/N-q643l3v6q9d | 404 — **a Target house brand with no own domain. Deep-link path unconfirmed; may be better left empty.** |

---

## Observation, not an action item

Several of the url-less rows carry the **short aliases** behind the P-G1 substring collisions —
`adi` (adidas), `ami` (ami_paris), `arct` (arcteryx), `ald` (aime_leon_dore), `af` (abercrombie),
`501` (levis), `cos` (cos). Filed as **P-G1** in `planning/DESIGN_LOG.md` at severity P2 and
**deliberately not fixed in Pass G**; recorded here only so the two lists are not audited twice.
