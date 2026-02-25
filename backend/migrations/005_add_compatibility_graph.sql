-- Compatibility edges between item pairs within a user's closet.
-- Canonical ordering: item_a_id < item_b_id (avoids duplicate edges).

CREATE TABLE IF NOT EXISTS item_compatibility (
    item_a_id       UUID NOT NULL,
    item_b_id       UUID NOT NULL,
    user_id         UUID NOT NULL,

    -- Dimensional compatibility scores (0.0 = clash, 1.0 = perfect)
    tone_compat         REAL NOT NULL DEFAULT 0.5,
    formality_compat    REAL NOT NULL DEFAULT 0.5,
    pattern_compat      REAL NOT NULL DEFAULT 1.0,
    boldness_compat     REAL NOT NULL DEFAULT 1.0,
    visual_similarity   REAL NOT NULL DEFAULT 0.0,
    style_fit           REAL NOT NULL DEFAULT 0.5,
    occasion_overlap    REAL NOT NULL DEFAULT 0.0,
    co_occurrence       REAL NOT NULL DEFAULT 0.0,

    -- Pre-computed weighted composite for fast queries
    composite_score     REAL NOT NULL DEFAULT 0.0,

    -- Layer info for slot-scoped queries
    layer_a             VARCHAR(20),
    layer_b             VARCHAR(20),
    same_layer          BOOLEAN NOT NULL DEFAULT FALSE,

    -- User/Eura override: when TRUE, this edge was explicitly set by the user
    -- (e.g., "never pair these") and should not be overwritten by recomputation.
    user_override       BOOLEAN NOT NULL DEFAULT FALSE,

    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    PRIMARY KEY (item_a_id, item_b_id),
    CONSTRAINT fk_compat_item_a FOREIGN KEY (item_a_id)
        REFERENCES closet_items(item_id) ON DELETE CASCADE,
    CONSTRAINT fk_compat_item_b FOREIGN KEY (item_b_id)
        REFERENCES closet_items(item_id) ON DELETE CASCADE
);

-- Fast lookups: "what goes with item X in layer slot Y?"
CREATE INDEX IF NOT EXISTS idx_compat_a_layer
    ON item_compatibility(item_a_id, layer_b, composite_score DESC);
CREATE INDEX IF NOT EXISTS idx_compat_b_layer
    ON item_compatibility(item_b_id, layer_a, composite_score DESC);

-- Per-user queries (orphan detection, stats)
CREATE INDEX IF NOT EXISTS idx_compat_user
    ON item_compatibility(user_id);
