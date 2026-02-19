-- Migration 002: Add layer_position to closet_items, layer_role to outfit_items
-- Part of the layering system implementation.
-- Safe to run multiple times (uses IF NOT EXISTS / checks before altering).

BEGIN;

-- ============================================
-- 1. Add layer_position to closet_items
-- ============================================
ALTER TABLE closet_items
ADD COLUMN IF NOT EXISTS layer_position VARCHAR(20)
    CHECK (layer_position IN (
        'under', 'base', 'mid', 'outer',
        'bottom', 'full', 'feet', 'accent'
    ));

-- Index for layer-aware candidate fetching (WHERE user_id = X AND layer_position = Y)
CREATE INDEX IF NOT EXISTS idx_closet_items_layer
    ON closet_items(user_id, layer_position);

-- ============================================
-- 2. Add layer_role to outfit_items
-- ============================================
ALTER TABLE outfit_items
ADD COLUMN IF NOT EXISTS layer_role VARCHAR(20)
    CHECK (layer_role IN (
        'under', 'base', 'mid', 'outer',
        'bottom', 'bottom_under', 'full', 'feet', 'accent'
    ));

-- ============================================
-- 3. Backfill layer_position for existing items
--    Derived deterministically from (category, subcategory).
--    Items with no matching subcategory get the category-level default.
-- ============================================

-- Tops: under layer (tanks, camisoles, underlayers)
UPDATE closet_items SET layer_position = 'under'
WHERE layer_position IS NULL
  AND category = 'top'
  AND subcategory IN ('tanks', 'underlayers');

-- Tops: base layer (tees, shirts — primary visible top)
UPDATE closet_items SET layer_position = 'base'
WHERE layer_position IS NULL
  AND category = 'top'
  AND subcategory IN ('tees', 'shirts');

-- Tops: mid layer (knitwear — sweaters, hoodies, cardigans)
UPDATE closet_items SET layer_position = 'mid'
WHERE layer_position IS NULL
  AND category = 'top'
  AND subcategory = 'knitwear';

-- Tops: outer layer (outerwear — blazers, jackets, coats)
UPDATE closet_items SET layer_position = 'outer'
WHERE layer_position IS NULL
  AND category = 'top'
  AND subcategory = 'outerwear';

-- Tops: fallback — any remaining tops default to base
UPDATE closet_items SET layer_position = 'base'
WHERE layer_position IS NULL
  AND category = 'top';

-- Bottoms (pants, skirts)
UPDATE closet_items SET layer_position = 'bottom'
WHERE layer_position IS NULL
  AND category IN ('pants', 'skirt');

-- Full body (dresses, jumpsuits)
UPDATE closet_items SET layer_position = 'full'
WHERE layer_position IS NULL
  AND category = 'dress';

-- Feet (all shoes)
UPDATE closet_items SET layer_position = 'feet'
WHERE layer_position IS NULL
  AND category = 'shoes';

-- Accents (accessories, bags)
UPDATE closet_items SET layer_position = 'accent'
WHERE layer_position IS NULL
  AND category IN ('accessories', 'bag');

-- ============================================
-- 4. Verify backfill — log counts per layer_position
--    (informational only, does not block migration)
-- ============================================
DO $$
DECLARE
    unset_count INTEGER;
BEGIN
    SELECT COUNT(*) INTO unset_count
    FROM closet_items
    WHERE layer_position IS NULL;

    IF unset_count > 0 THEN
        RAISE WARNING 'Migration 002: % closet_items still have NULL layer_position after backfill. Check for unknown categories.', unset_count;
    ELSE
        RAISE NOTICE 'Migration 002: All closet_items have layer_position set. Backfill complete.';
    END IF;
END;
$$;

COMMIT;
