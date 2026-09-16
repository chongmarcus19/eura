# Shopify Local Index — recurring sync (step 7)

> **ACTIVE PATH: GitHub Actions** — [.github/workflows/shopify-sync.yml](../../.github/workflows/shopify-sync.yml)
> runs the daily sync. `backend/railway.cron.json` (below) is an **unused fallback**, kept for
> reference; do not wire it while the Actions workflow is live. Marcus's only step: add the
> `DATABASE_URL` repo secret, then trigger a manual `workflow_dispatch` run to verify.

Refreshes `local_products` daily from the 8 vouched brands' `/products.json`. Runs as a
**standalone Railway cron service** (a separate service from the web app — the sync is a heavy
~90s job and must not run inside the FastAPI worker; this is the design in `EURA_SHOPIFY_LOCAL_INDEX_SPEC.md`).

The sync is idempotent (upsert on `(shopify_id, store_url)`) and marks products no longer in a
store's feed `available = FALSE`, so stale prices/sold-out items age out on their own.

## One-time setup (Railway dashboard — requires project access)

Create a **new service in the same Railway project** as the backend, from the same repo:

1. **New Service → GitHub repo** → this repo.
2. **Settings → Root Directory:** `backend`
3. **Settings → Config-as-code / Railway Config File:** `railway.cron.json`
   (this repo's [backend/railway.cron.json](../railway.cron.json) — builds the same Dockerfile,
   sets the cron schedule + start command, and `restartPolicyType: NEVER` so it doesn't relaunch
   after the job exits).
4. **Variables:** add `DATABASE_URL` (same value as the web service — reference the shared Postgres),
   plus `SERPAPI_KEY` is **not** needed (the sync only hits Shopify, not SerpAPI).
5. Deploy. Railway will run `python scripts/sync_shopify_products.py` on the cron schedule
   (`0 7 * * *` — daily 07:00 UTC) and keep the service otherwise idle.

Cadence: daily is ample — DTC catalogs turn slowly. Adjust `cronSchedule` in `railway.cron.json`
if needed.

## Manual run (workstation or `railway run`)

```bash
cd backend
python scripts/sync_shopify_products.py                    # all 8 brands
python scripts/sync_shopify_products.py --only stussy,noah # subset
python scripts/sync_shopify_products.py --dry-run          # fetch + normalize, no writes
```

Reads `DATABASE_URL` (or `DB_*`) from `backend/.env` via `utils.config`. Per-brand errors are
isolated (one store failing doesn't abort the run); exit code = number of brands that errored.

## Verifying a run

```sql
SELECT brand, COUNT(*) FILTER (WHERE available) AS in_stock, COUNT(*) AS total,
       MAX(synced_at) AS last_synced
FROM local_products GROUP BY brand ORDER BY total DESC;
```

## Outfit-visual readiness (after migration 075)

After the first full sync that follows `075_enrich_local_products_for_outfits.sql`, run the read-only coverage report before enabling either outfit-retrieval flag:

```bash
cd backend
.venv311/bin/python scripts/report_outfit_visual_coverage.py --output reports/outfit-coverage.json
```

The report groups usable imagery by presentation scope, rendered board slot, and garment category. It also reports color coverage, metadata completeness, image-quality distribution, deduplicated product depth, and any supplied visual-miss telemetry. A `schema_ready: false` result means the migration has not yet landed; do not treat that report as an enriched-catalog measurement.

Recommended sequence:

1. Deploy migration 075 with `EURA_OUTFIT_BATCH_RETRIEVAL_ENABLED` and `EURA_OUTFIT_CATALOG_FILL_ENABLED` still off.
2. Run the complete sync once; this backfills metadata, color-image bindings, and stale category corrections.
3. Generate the report and use measured thin core slots—not total product count—to choose future brand additions.
4. Run the Sol-owned live MCP validation before enabling either flag outside internal traffic.
