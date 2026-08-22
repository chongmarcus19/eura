# Design Log

Short, dated notes on decisions and non-obvious history that a future reader (or `git bisect`)
would otherwise have to reverse-engineer. Newest first.

---

## 2026-08-22 — STANDING TASTE DECISION: she does not sell you something

Board #775/#776, Wahab's call, Marcus ratified. Recorded here rather than in a docstring because
its reach is well past the branch that surfaced it.

**The rule.** Eura does not turn a compliment into a purchase. When an outfit is working, the move
is to finish the look with what the user ALREADY OWNS — "take a proper wallet or a bag" — never to
name something to buy. On a casual turn she does not even do that much: he is done, grab his wallet
and keys, nothing to check and nothing to add.

**What surfaced it.** The reasoner's `fit_block.enhancement` is a real, populated field, and on the
first live review run it held *"add a slim, unbranded leather card holder so the tailored trouser
line stays clean"* — offered to a man who had asked how his jacket looked. Technically a good
styling note. In a conversation it is a sales pitch, and the first cut of the clean-yes answer
(#775) spoke it verbatim.

**Where it binds.** Every surface `enhancement` can reach: the clean-yes coaching branch, the mart,
proactive outreach. The distinction is not "is the suggestion good" but "is she being asked to
shop". Elevation as a *styling move with what he owns* stays welcome; elevation as an *acquisition*
does not, unless the user opened that door.

**Not covered by this.** I2-almost-verdict — the 30-word displacement problem on near-misses — is
still its own open item. This ruling closed I2 only for the clean-yes branch, which is now merged
into F-021 (#776 ruling 1).

---

## 2026-07-29 — 12-brand expansion, and why expansion alone can't fix an off-lane regression

Added 12 recon-confirmed brands to `brand_config.py` (board id 48/49): Fear of God, Kith, Drake's,
Sunspel, Filson, Belstaff, Schott NYC, Stan Ray, Rowing Blazers, WTAPS, Needles, Corridor. All were
already in `brand_graph.jsonl` (Marcus authored nothing). `canonical_brand` is the exact graph
full_name so the lane gate and max_per_brand key on it. The sync's browser UA is global, so
Corridor/Kith (which 503'd on a bot UA) needed no per-brand config.

Non-obvious result: the expansion did NOT fix the ava/claire regressions, and the reason is **issue
461 (dead cold-start taste)**. Sunspel (`minimalist`) and Rowing Blazers (`prep`) ARE truer on-lane
brands for ava/claire than Sporty & Rich — but with cold-start taste at 0 they TIE Sporty & Rich
in-graph, and the positional/retailer tiebreak lets Sporty & Rich win the slot anyway. Adding a better
brand does nothing when the ranker can't tell it's better. Measured across 4 fixtures: ava 8/8 local
still Sporty & Rich after expansion. The only lever that expresses "S&R is not minimalist" is the
`taste_directions` TAG, not the pool. In-memory sim: dropping `minimalist` fixes ava (0/4 regressed);
dropping `minimalist`+`prep` fixes claire (Rowing Blazers finally wins her slots, 1/4). That tag edit
is curated founder data (Marcus's lane) and is tracked separately, not in this diff.

Data flag: `schott_nyc` normalized only 20 of 427 fetched — worth a look at Schott's product_type mix.

---

## 2026-07-29 — PATTERN: the Shopify workstream keeps SURFACING latent bugs, not introducing them

Three times now, adding the local index has made a PRE-EXISTING defect visible rather than creating
a new one (CD, board id 43). Worth naming as a pattern so the next one is recognized faster:

1. **F1 — budget bypass.** `resolve_budget_ceiling` let `budget_cap=False` reach the query as
   `cap=None`; local injection just made the un-capped path produce visibly wrong-price candidates.
2. **461 — dead cold-start taste.** Taste is 0 for every candidate cold-start (74% ties, measured),
   so the taste axis does no sorting work. Local injection made the downstream tiebreak visible.
3. **in_graph-as-taste (board id 42/43).** `_apply_taste_sourcing` sorts `(not in_graph, -taste, …)`
   — `in_graph` is a brand-VOUCHING signal used as a proxy for taste-FIT. With cold-start taste dead
   (see 461), `in_graph` does ALL the sorting above the positional tiebreak: a vouched brand that is
   WRONG for the user outranks an unvouched brand that is RIGHT. A SerpAPI-sourced Rogue Territory
   jacket would leapfrog on techwear-Kai too — local injection didn't create it, it just guaranteed
   in-graph products are always present, which made it show up in the sweep.

The lesson: when the local index "causes" a regression, first ask whether it EXPOSED something that
was always latent. Fork A (the taste-lane gate, `SHOPIFY_LANE_GATE_ENABLED`) filters on taste fit at
INJECTION time — before a sort that cannot express it — rather than trying to fix the sort. It also
surfaced a FOURTH latent issue: over-broad brand `taste_directions` (Sporty & Rich carries 5 tags
incl. `minimalist`+`prep`), which lets a brand clear the gate for lanes it doesn't really serve — the
in-index instance of the Nautica/Red Wing/Wrangler mis-tagging, a brand-graph data-quality gap.

---

## 2026-07-28 — Looks policy = serp_leads is CONDITIONED ON A ~4-BRAND POOL

The looks A/B (board id 38) selected `SHOPIFY_LOOKS_LOCAL_POLICY="serp_leads"` (SerpAPI leads, local
appended) over `local_leads`. That result is **conditioned on the current local pool**, which in
practice is only ~4 productive brands (of the 8 configured — the rest returned no in-budget,
in-category rows for the test personas). serp_leads won because a thin local pool cannot reliably fill
every look role (a look needs the right PIECE per role — narrow-on-PRICE is not narrow-on-ROLE-FIT).

**If the brand count grows materially, this measurement is STALE and must be RE-RUN, not inherited.**
A denser, more role-diverse pool could flip the result toward `local_leads`. The full-graph recon
(board id 40) found ~15 additional working Shopify endpoints beyond the 8, so this is a live risk the
moment the config expands. Caveat also written next to the flag in `backend/utils/config.py`.

---

## 2026-07-28 — Full-graph Shopify recon (board id 40)

Probed all 105 `brand_graph.jsonl` brands' `/products.json` with a browser UA (script-only, no code /
no pool touched). Result: **20 working, 15 new** beyond the 8-brand config. Corridor works at
`corridornyc.com` (250) — the graph row has no `url`, which is why the graph sweep skipped it, not a
block. Kith works with a browser UA (250) — the prior 403 was UA-gated. Sweep is url-coverage-limited:
31 graph rows have no `url` (incl. Stüssy/ALD, which ARE Shopify and in-config), so this undercounts.
Config NOT expanded yet — report-first per CD; expansion gated on the taste/vouch review + a re-run of
the looks A/B against the denser pool.

---

## 2026-07-28 — PR #454 squash bundles the mcp pin AND Shopify Phase 1

`fix(ci): pin mcp<2` (#454, commit `53b9432`) also contains the **Shopify Phase 1 pool-hygiene**
diff (defects 4/5/7 — `services/shopify/{normalize,query,feed_hook}.py`, its tests, sysmodel regen),
which was meant to land as its own PR #453. A branch-management slip during the `mcp 2.0.0` CI
fire-fight bundled the two. #453 was closed as superseded.

**Bisectability warning:** reverting #454 to drop the `mcp<2` pin will ALSO revert Shopify pool
hygiene. To remove only the pin, cherry-pick out just the `backend/requirements-mcp.txt` change.
Not re-split after the fact (per CD) because the code is correct and main was green — re-splitting
risked more than the attribution was worth.

Follow-up: the `mcp<2` pin is a stopgap; the 2.x migration is tracked as its own issue (mcp.server.fastmcp
moved in 2.0 — eura_mcp / sandbox_mcp / mart_mcp / sysmodel_mcp import the old path).
