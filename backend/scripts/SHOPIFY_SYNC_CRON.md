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
