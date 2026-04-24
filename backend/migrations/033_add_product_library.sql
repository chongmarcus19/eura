-- Migration 027: Product library — shared catalog of shoppable fashion items
--
-- NOT the user's personal closet. This is a curated catalog of purchasable
-- products Eura recommends from (affiliate URLs → monetization).
--
-- Populates via manual seed, admin tools, or scraper (future). Used by:
--   1. Celebrity style visualization (JSON style → matching products → collage)
--   2. "Complete the look" suggestions during coaching
--   3. Inspo feed outfits (mix closet + product_library items)
--
-- Keep schema loosely consistent with closet_items where it makes sense so
-- FashionCLIP embeddings compose cleanly for unified outfit generation.

CREATE TABLE IF NOT EXISTS product_library (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),

    -- Basic attributes (mirrors closet_items where applicable)
    name VARCHAR(255) NOT NULL,
    brand VARCHAR(100),
    category VARCHAR(50) NOT NULL,          -- top / pants / shoes / outerwear / dress / accessory ...
    subcategory VARCHAR(100),
    item_type VARCHAR(100),                 -- Specific type (e.g., hoodie, chinos, chelsea_boots)
    formality INTEGER,                      -- 1-10, matches closet_items scale
    color VARCHAR(50),
    style VARCHAR(50),
    season VARCHAR(20),
    material VARCHAR(100),

    -- Commerce fields (unique to product library)
    price DECIMAL(10, 2),
    currency VARCHAR(3) DEFAULT 'USD',
    image_url TEXT NOT NULL,                -- external CDN — we don't host product images
    affiliate_url TEXT NOT NULL,            -- where to buy (monetization)
    merchant VARCHAR(100),                  -- "Lyst", "Net-a-Porter", "Nordstrom", etc.

    -- ML embeddings (FashionCLIP 512-dim — same dim as closet_items)
    image_embedding vector(512),
    text_embedding vector(512),

    -- Freeform tags for filtering ("sustainable", "in_stock", "bestseller", etc.)
    tags TEXT[] DEFAULT '{}',

    -- Semantic analysis output from CV pipeline (same shape as closet_items.semantic_data)
    semantic_data JSONB DEFAULT '{}',

    -- Soft-delete / availability flag (keep history; just hide from search)
    active BOOLEAN DEFAULT TRUE,

    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
);

-- Indexes for common filters and vector search
CREATE INDEX IF NOT EXISTS idx_product_library_active ON product_library(active);
CREATE INDEX IF NOT EXISTS idx_product_library_category ON product_library(category);
CREATE INDEX IF NOT EXISTS idx_product_library_brand ON product_library(brand);
CREATE INDEX IF NOT EXISTS idx_product_library_category_active
    ON product_library(category, active);
CREATE INDEX IF NOT EXISTS idx_product_library_tags
    ON product_library USING GIN (tags);

-- HNSW vector indexes for FashionCLIP similarity search (matches closet_items pattern)
-- vector_ip_ops: inner product for normalized FashionCLIP embeddings
CREATE INDEX IF NOT EXISTS idx_product_library_image_embedding
    ON product_library
    USING hnsw (image_embedding vector_ip_ops)
    WITH (m = 16, ef_construction = 64);

CREATE INDEX IF NOT EXISTS idx_product_library_text_embedding
    ON product_library
    USING hnsw (text_embedding vector_ip_ops)
    WITH (m = 16, ef_construction = 64);

-- Auto-update timestamp on modify (same trigger pattern as closet_items)
DROP TRIGGER IF EXISTS update_product_library_updated_at ON product_library;
CREATE TRIGGER update_product_library_updated_at
    BEFORE UPDATE ON product_library
    FOR EACH ROW
    EXECUTE FUNCTION update_updated_at_column();
