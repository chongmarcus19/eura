"""Shopify Local Product Index (board #1 — CD → CC).

Ingests product catalogs from vouched DTC brands' public Shopify /products.json
endpoints into the `local_products` table, and mixes those brand-direct candidates
into the per-need feed candidate pool alongside SerpAPI results — without touching any
post-retrieval pipeline stage (brand gate, fit guard, source quality, grader, feed
judge, max_per_brand, category dedup).

Modules:
  brand_config  — the 8 vouched brands + their store URLs / canonical brand / gender default
  normalize     — a raw Shopify product -> the SerpAPI-compatible output dict + persistence row
  query         — query_local_products(spec): matching local rows in SerpAPI shape (feed path)
  feed_hook     — the single feed integration seam (wraps the injected search_fn, flag-gated)

The standalone sync job lives at backend/scripts/sync_shopify_products.py (Railway cron).
"""
