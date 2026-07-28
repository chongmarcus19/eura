-- Shopify Local Product Index (board #1 — CD → CC).
-- Ingests product catalogs from 8 vouched DTC brands' public Shopify /products.json
-- endpoints into a local table, so the feed can mix brand-direct candidates into the
-- per-need pool alongside SerpAPI results WITHOUT touching any post-retrieval stage.
--
-- A NEW table (not product_library): product_library is the Mart/inspo FashionCLIP store;
-- this is a plain relational catalog keyed for feed retrieval + idempotent re-sync.
--
-- source = data PROVENANCE ('shopify' now, 'affiliate_feed' later), NOT a domain. The
-- feed-facing display name is derived at query time from `brand`. Classification/legitimacy
-- key on product_url's domain + the brand graph, so brand-direct rows pass through as 'ok'.
CREATE TABLE IF NOT EXISTS local_products (
    id                 SERIAL PRIMARY KEY,
    shopify_id         BIGINT NOT NULL,               -- Shopify product id (per store)
    store_url          TEXT   NOT NULL,               -- store base, scopes the unique key + stale-mark
    source             TEXT   NOT NULL DEFAULT 'shopify',  -- data provenance
    brand              TEXT   NOT NULL,               -- resolved brand, graph full_name form (e.g. "Stüssy")
    title              TEXT   NOT NULL,
    product_type       TEXT   DEFAULT '',             -- raw Shopify product_type
    canonical_category TEXT,                          -- canonical_garment(title) | umbrella map | NULL
    colors             TEXT[] DEFAULT '{}',           -- 3-source extract (tags / title / variant options)
    gender             TEXT   NOT NULL DEFAULT 'unisex',  -- 'men' | 'women' | 'unisex'
    price_cents        INTEGER,                       -- variants[0].price * 100 (NULL if unpriced)
    currency           TEXT   NOT NULL DEFAULT 'USD',
    image_url          TEXT   DEFAULT '',
    product_url        TEXT   NOT NULL,               -- brand-direct URL (real domain for classification)
    handle             TEXT   DEFAULT '',
    available          BOOLEAN NOT NULL DEFAULT TRUE,
    tags               TEXT[] DEFAULT '{}',
    created_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    synced_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_local_products_store_product UNIQUE (shopify_id, store_url)
);

-- S5 query paths: category + availability is the primary filter; brand/gender narrow it;
-- GIN over colors backs the `colors && ARRAY[...]` overlap filter.
CREATE INDEX IF NOT EXISTS idx_local_products_category_available
    ON local_products (canonical_category, available);
CREATE INDEX IF NOT EXISTS idx_local_products_brand   ON local_products (brand);
CREATE INDEX IF NOT EXISTS idx_local_products_gender  ON local_products (gender);
CREATE INDEX IF NOT EXISTS idx_local_products_colors  ON local_products USING GIN (colors);
