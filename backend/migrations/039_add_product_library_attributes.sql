-- Migration 033: Add structured attributes to product_library
--
-- Architectural shift from cross-modal CLIP similarity → structured
-- attribute filtering for inspo discovery. Per-product attributes are
-- extracted ONCE at Mart cache time via Gemini Vision (image+title
-- → structured tags) and stored as JSONB.
--
-- Inspo discovery becomes:
--   SELECT * FROM product_library
--    WHERE attributes->>'aesthetic' = ANY(user.aesthetics)
--      AND attributes->'colors' ?| user.preferred_colors
--      AND active = TRUE
--    ORDER BY times_shown DESC
--
-- Higher precision than CLIP cross-modal scoring, explainable to users
-- ("matched your aesthetic + colors"), and avoids the clone-matching
-- failure mode of image-similarity-based inspo (users want variety
-- within their style, not 50 of what they already own).

ALTER TABLE product_library
    ADD COLUMN IF NOT EXISTS attributes JSONB DEFAULT '{}';

-- Expected attribute shape (extracted by Gemini Vision):
--   {
--     "aesthetic": "minimalist",          -- single string from a fixed taxonomy
--     "colors": ["navy", "white"],         -- array of dominant colors
--     "vibe": ["clean", "monochrome"],     -- array of vibe descriptors
--     "formality": 5,                      -- int 1-10 (matches closet_items.formality)
--     "pattern": "solid",                  -- single string
--     "season": ["spring", "summer"],      -- array of season tags
--     "fit": "relaxed"                     -- garment fit descriptor
--   }
-- All fields nullable / partial — Gemini may not confidently tag every
-- attribute. Service layer treats missing fields as "no constraint."

-- GIN index on the whole JSONB for general containment queries.
-- Supports: WHERE attributes @> '{"aesthetic": "minimalist"}'
CREATE INDEX IF NOT EXISTS idx_product_library_attributes
    ON product_library USING GIN (attributes);

-- Partial expression index on the common path: aesthetic alone.
-- Supports the hot path: WHERE attributes->>'aesthetic' = ANY(...)
CREATE INDEX IF NOT EXISTS idx_product_library_attributes_aesthetic
    ON product_library ((attributes->>'aesthetic'))
    WHERE active = TRUE;
