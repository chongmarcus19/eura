# Backend Services — Mart (the shopping surface)
<!-- Last verified: 2026-09-08 -->

Product discovery and recommendation. ~9,100 lines in the package itself plus `harness/` and
`retrieval/`; `backend/mart_mcp/server.py` is the MCP front end and one of the largest files in
the repo. Mounted at `api/routes/mart.py`.

## Layout
```
services/mart/
├── reference_card.py  (largest) — the reference card model
├── recommend.py       (large)   — the recommendation path
├── garment_vocab.py             — garment vocabulary
├── mart_factory.py              — builds a Mart
├── search_service.py            — open-web-primary shop path
├── app_feed.py / first_party.py — feed assembly
├── tier_floor.py, intent_compiler.py — currently test-only importers, but touched recently;
│                                       not dead, check git log before removing
├── harness/                     — mart.py is the sim/eval harness (very large),
│                                  feed_calibration.py APPENDS to evals/feed_calibration.jsonl
└── retrieval/
```

## Things that will mislead you
- **Metric variance is metric-dependent.** Identical-state reruns swing `graph_brand_share` by
  SD 0.16 but `feed_coherence` by only SD 0.02. Never gate a decision on a single-run
  brand-provenance number.
- **Shopify Catalog is merchants, not retail.** 57% of brand-graph brands are absent from it.
  Ungated search returns resellers and fails *confidently*, so a thinness fallback never fires.
  `services/fashion/brand_gid_resolve.py` is the CLI that measures reachability.
- **Flag state differs between prod and the test defaults.** Railway runs
  brand-unreachable/constraint/openweb ON; the shop suites default them OFF. Run both states.
  `pytest` does not load `.env`, so a local `.env` that enables local-index flags will not affect
  a test run but will affect a manually started server.
- `evals/run_state/` is live persistence for harness runs, read by four backend tests — one of
  which cites a specific run file by name. It is not scratch output.

## Cron
`scripts/build_daily_marts.py` runs on `railway.mart-cron.json` (daily refresh, migration 067).
`scripts/sync_shopify_products.py` runs on `railway.cron.json` and via
`.github/workflows/shopify-sync.yml`, populating `local_products` (migration 054).
