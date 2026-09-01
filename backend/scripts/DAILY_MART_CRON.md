# Daily Mart cron

Create a separate Railway cron service rooted at `backend/` and configure it from
`railway.mart-cron.json`. Do not replace `railway.cron.json`; that service owns the Shopify sync.

The schedule is `0 10 * * *` UTC (4 AM CST / 5 AM CDT). The runner assigns release dates in
`America/Chicago`, takes a global PostgreSQL advisory lock, and exits cleanly if another run owns it.

Required environment:

- The same database and Mart provider secrets as the API service.
- `EURA_DAILY_MART_REFRESH_ENABLED=on`.
- `MART_DAILY_LIMIT` and `MART_DAILY_CONCURRENCY`, set from the measured 20-account cost/latency
  probe. Initial code defaults are deliberately conservative (`20` and `2`). The JSON summary
  reports actual retrieval and retailer-link calls; the engine does not yet expose provider billing,
  so dollar cost must be reconciled from provider dashboards during the probe.
- Optional lifecycle windows documented in `utils/config.py`.

Before enabling paid builds:

```bash
python scripts/build_daily_marts.py --dry-run --limit 20
python scripts/build_daily_marts.py --user-id <uuid>
```

The first command performs selection only. The second is the controlled single-user build seam.
