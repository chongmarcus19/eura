-- Eura Closet Database Schema
-- Complete schema including API extensions for authentication, conversations, and scheduling
-- Version: 2.0.0

-- Enable required extensions
CREATE EXTENSION IF NOT EXISTS "uuid-ossp";
CREATE EXTENSION IF NOT EXISTS vector;

-- ============================================
-- USERS TABLE
-- ============================================
CREATE TABLE IF NOT EXISTS users (
    user_id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    name VARCHAR(255) NOT NULL,
    email VARCHAR(255) UNIQUE,
    password_hash VARCHAR(255),
    avatar TEXT,
    preferences JSONB DEFAULT '{}',
    
    -- Styling Profile System (V1.5)
    style_dials JSONB DEFAULT '{"structured_relaxed": 5.0, "minimal_maximal": 5.0, "quiet_loud": 5.0, "classic_experimental": 5.0, "contrast": 5.0}',
    color_palette JSONB,                          -- From color analyzer (seasonal colors)
    colors_i_like JSONB,                          -- User's manually selected favorite colors
    dials_initialized_at TIMESTAMP,               -- When dials were last auto-set
    dials_source VARCHAR(50),                     -- 'pinterest' | 'manual' | 'default'
    outfit_feedback_count INTEGER DEFAULT 0,      -- Number of feedback events (for learning)
    
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

-- Note: style_preferences and color_preferences moved to user_style_dna table

-- Onboarding tracking columns (added for v1.5 onboarding flow)
ALTER TABLE users ADD COLUMN IF NOT EXISTS onboarding_completed_at TIMESTAMPTZ;
ALTER TABLE users ADD COLUMN IF NOT EXISTS color_palette_completed_at TIMESTAMPTZ;
ALTER TABLE users ADD COLUMN IF NOT EXISTS pinterest_connected_at TIMESTAMPTZ;

CREATE INDEX IF NOT EXISTS idx_users_email ON users(email);

-- ============================================
-- CLOSET ITEMS TABLE
-- ============================================
CREATE TABLE IF NOT EXISTS closet_items (
    item_id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    user_id UUID NOT NULL,
    
    -- Basic attributes
    name VARCHAR(255),
    category VARCHAR(50) NOT NULL,
    subcategory VARCHAR(100),
    item_type VARCHAR(100),            -- Specific type (e.g., hoodie, jeans, puffer_jacket)
    formality INTEGER,                 -- Formality score 1-10
    color VARCHAR(50),
    style VARCHAR(50),
    season VARCHAR(20),
    material VARCHAR(100),
    brand VARCHAR(100),
    size VARCHAR(20),
    
    -- Image data
    image_data BYTEA,
    display_image_data BYTEA,
    
    -- ML embeddings (FashionCLIP 512-dim)
    image_embedding vector(512),
    text_embedding vector(512),
    
    -- Semantic analysis data from CV pipeline
    semantic_data JSONB DEFAULT '{}',
    
    -- Purchase info
    purchase_date DATE,
    purchase_price DECIMAL(10, 2),
    
    -- Usage tracking
    wear_count INTEGER DEFAULT 0,
    last_worn_date DATE,
    is_favorite BOOLEAN DEFAULT FALSE,
    
    -- Layer system
    layer_position VARCHAR(20)
        CHECK (layer_position IN (
            'under', 'base', 'mid', 'outer',
            'bottom', 'full', 'feet', 'accent'
        )),

    -- Lifecycle state
    lifecycle_state VARCHAR(20) DEFAULT 'ACTIVE'
        CHECK (lifecycle_state IN ('ACTIVE', 'ARCHIVED', 'OFFBOARDING', 'REMOVED')),

    -- Notes
    notes TEXT,

    -- Timestamps
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT fk_user FOREIGN KEY (user_id)
        REFERENCES users(user_id)
        ON DELETE CASCADE
);

-- ============================================
-- OUTFITS TABLE
-- ============================================
CREATE TABLE IF NOT EXISTS outfits (
    outfit_id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    user_id UUID NOT NULL,
    
    -- Basic info
    name VARCHAR(255),
    
    -- AI scoring
    score DECIMAL(3, 1) CHECK (score >= 0 AND score <= 10),
    rating INTEGER CHECK (rating >= 1 AND rating <= 5),
    reasoning TEXT,
    
    -- Context
    event VARCHAR(255),
    season VARCHAR(50),
    weather VARCHAR(50),
    context JSONB DEFAULT '{}',
    notes TEXT,
    
    -- Usage tracking
    wear_count INTEGER DEFAULT 0,
    last_worn_date DATE,
    is_favorite BOOLEAN DEFAULT FALSE,
    is_generated BOOLEAN DEFAULT FALSE,
    
    -- Tags for organization
    tags TEXT[],
    
    -- Preview image (composite of outfit items)
    preview_image BYTEA,
    
    -- Timestamps
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    
    CONSTRAINT fk_user_outfit FOREIGN KEY (user_id) 
        REFERENCES users(user_id) 
        ON DELETE CASCADE
);

-- ============================================
-- OUTFIT ITEMS JUNCTION TABLE (many-to-many)
-- ============================================
CREATE TABLE IF NOT EXISTS outfit_items (
    outfit_id UUID NOT NULL,
    item_id UUID NOT NULL,
    position INTEGER NOT NULL,
    layer_role VARCHAR(20)
        CHECK (layer_role IN (
            'under', 'base', 'mid', 'outer',
            'bottom', 'bottom_under', 'full', 'feet', 'accent'
        )),
    
    PRIMARY KEY (outfit_id, item_id),
    
    CONSTRAINT fk_outfit FOREIGN KEY (outfit_id) 
        REFERENCES outfits(outfit_id) 
        ON DELETE CASCADE,
    
    -- CASCADE: deleting a closet item removes its outfit_items references.
    -- The outfit itself remains (may have fewer items).
    CONSTRAINT fk_item FOREIGN KEY (item_id)
        REFERENCES closet_items(item_id)
        ON DELETE CASCADE
);

-- ============================================
-- OUTFIT FEEDBACK TABLE (Styling Profile Learning)
-- ============================================
CREATE TABLE IF NOT EXISTS outfit_feedback (
    id SERIAL PRIMARY KEY,
    user_id UUID NOT NULL,
    outfit_id UUID NOT NULL,
    action VARCHAR NOT NULL,                      -- 'save' | 'reject' | 'like' | 'dislike'
    context VARCHAR,                              -- 'office' | 'date' | 'casual' | null
    user_dials_snapshot JSONB,                    -- Snapshot of user's style dials at time of feedback
    outfit_traits JSONB,                          -- Outfit traits (populated in Phase 3)
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT fk_user_feedback FOREIGN KEY (user_id)
        REFERENCES users(user_id)
        ON DELETE CASCADE
);

-- ============================================
-- SCHEDULED OUTFITS TABLE
-- ============================================
CREATE TABLE IF NOT EXISTS scheduled_outfits (
    schedule_id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    user_id UUID NOT NULL,
    outfit_id UUID NOT NULL,
    scheduled_date DATE NOT NULL,
    occasion VARCHAR(255),
    notes TEXT,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    
    CONSTRAINT fk_user_scheduled FOREIGN KEY (user_id)
        REFERENCES users(user_id)
        ON DELETE CASCADE,
    
    CONSTRAINT fk_outfit_scheduled FOREIGN KEY (outfit_id)
        REFERENCES outfits(outfit_id)
        ON DELETE CASCADE
);

-- ============================================
-- REFRESH TOKENS TABLE (Authentication)
-- ============================================
CREATE TABLE IF NOT EXISTS refresh_tokens (
    token_id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    user_id UUID NOT NULL,
    token_hash VARCHAR(64) NOT NULL UNIQUE,
    expires_at TIMESTAMP WITH TIME ZONE NOT NULL,
    revoked BOOLEAN DEFAULT FALSE,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    
    CONSTRAINT fk_user_refresh FOREIGN KEY (user_id)
        REFERENCES users(user_id)
        ON DELETE CASCADE
);

-- ============================================
-- PASSWORD RESET TOKENS TABLE
-- ============================================
CREATE TABLE IF NOT EXISTS password_reset_tokens (
    token_id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    user_id UUID NOT NULL,
    token_hash VARCHAR(64) NOT NULL UNIQUE,
    expires_at TIMESTAMP WITH TIME ZONE NOT NULL,
    used BOOLEAN DEFAULT FALSE,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    
    CONSTRAINT fk_user_reset FOREIGN KEY (user_id)
        REFERENCES users(user_id)
        ON DELETE CASCADE
);

-- ============================================
-- CONVERSATIONS TABLE
-- ============================================
CREATE TABLE IF NOT EXISTS conversations (
    conversation_id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    user_id UUID NOT NULL,
    context JSONB DEFAULT '{}',
    started_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    ended_at TIMESTAMP WITH TIME ZONE,
    
    CONSTRAINT fk_user_conversation FOREIGN KEY (user_id)
        REFERENCES users(user_id)
        ON DELETE CASCADE
);

-- ============================================
-- CONVERSATION MESSAGES TABLE
-- ============================================
CREATE TABLE IF NOT EXISTS conversation_messages (
    message_id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    conversation_id UUID NOT NULL,
    role VARCHAR(20) NOT NULL CHECK (role IN ('user', 'assistant')),
    content TEXT NOT NULL,
    attachments JSONB,
    suggestions JSONB,
    actions JSONB,
    timestamp TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    
    CONSTRAINT fk_conversation_message FOREIGN KEY (conversation_id)
        REFERENCES conversations(conversation_id)
        ON DELETE CASCADE
);

-- ============================================
-- INDEXES FOR PERFORMANCE
-- ============================================

-- User indexes
CREATE INDEX IF NOT EXISTS idx_users_email ON users(email);

-- Closet item indexes
CREATE INDEX IF NOT EXISTS idx_closet_user_id ON closet_items(user_id);
CREATE INDEX IF NOT EXISTS idx_closet_category ON closet_items(category);
CREATE INDEX IF NOT EXISTS idx_closet_subcategory ON closet_items(subcategory);
CREATE INDEX IF NOT EXISTS idx_closet_item_type ON closet_items(item_type);
CREATE INDEX IF NOT EXISTS idx_closet_color ON closet_items(color);
CREATE INDEX IF NOT EXISTS idx_closet_style ON closet_items(style);
CREATE INDEX IF NOT EXISTS idx_closet_favorite ON closet_items(is_favorite);
CREATE INDEX IF NOT EXISTS idx_closet_items_layer ON closet_items(user_id, layer_position);

-- Outfit indexes
CREATE INDEX IF NOT EXISTS idx_outfit_user_id ON outfits(user_id);
CREATE INDEX IF NOT EXISTS idx_outfit_score ON outfits(score);
CREATE INDEX IF NOT EXISTS idx_outfit_created ON outfits(created_at);
CREATE INDEX IF NOT EXISTS idx_outfit_favorite ON outfits(is_favorite);

-- Junction table indexes
CREATE INDEX IF NOT EXISTS idx_outfit_items_outfit ON outfit_items(outfit_id);
CREATE INDEX IF NOT EXISTS idx_outfit_items_item ON outfit_items(item_id);

-- Scheduled outfits indexes
CREATE INDEX IF NOT EXISTS idx_scheduled_user ON scheduled_outfits(user_id);
CREATE INDEX IF NOT EXISTS idx_scheduled_date ON scheduled_outfits(scheduled_date);
CREATE UNIQUE INDEX IF NOT EXISTS idx_scheduled_unique ON scheduled_outfits(user_id, scheduled_date, outfit_id);

-- Authentication indexes
CREATE INDEX IF NOT EXISTS idx_refresh_tokens_user ON refresh_tokens(user_id);
CREATE INDEX IF NOT EXISTS idx_refresh_tokens_hash ON refresh_tokens(token_hash);
CREATE INDEX IF NOT EXISTS idx_refresh_tokens_expires ON refresh_tokens(expires_at);
CREATE INDEX IF NOT EXISTS idx_password_reset_user ON password_reset_tokens(user_id);
CREATE INDEX IF NOT EXISTS idx_password_reset_hash ON password_reset_tokens(token_hash);

-- Outfit feedback indexes (Styling Profile)
CREATE INDEX IF NOT EXISTS idx_outfit_feedback_user ON outfit_feedback(user_id);
CREATE INDEX IF NOT EXISTS idx_outfit_feedback_action ON outfit_feedback(action);
CREATE INDEX IF NOT EXISTS idx_outfit_feedback_created ON outfit_feedback(created_at);

-- Conversation indexes
CREATE INDEX IF NOT EXISTS idx_conversations_user ON conversations(user_id);
CREATE INDEX IF NOT EXISTS idx_conversations_started ON conversations(started_at DESC);
CREATE INDEX IF NOT EXISTS idx_messages_conversation ON conversation_messages(conversation_id);
CREATE INDEX IF NOT EXISTS idx_messages_timestamp ON conversation_messages(timestamp);

-- ============================================
-- TRIGGERS FOR AUTO-UPDATE TIMESTAMPS
-- ============================================

-- Generic updated_at trigger function
CREATE OR REPLACE FUNCTION update_updated_at_column()
RETURNS TRIGGER AS $$
BEGIN
    NEW.updated_at = CURRENT_TIMESTAMP;
    RETURN NEW;
END;
$$ language 'plpgsql';

-- Apply to users table
DROP TRIGGER IF EXISTS update_users_updated_at ON users;
CREATE TRIGGER update_users_updated_at 
    BEFORE UPDATE ON users
    FOR EACH ROW 
    EXECUTE FUNCTION update_updated_at_column();

-- Apply to closet_items table
DROP TRIGGER IF EXISTS update_closet_items_updated_at ON closet_items;
CREATE TRIGGER update_closet_items_updated_at 
    BEFORE UPDATE ON closet_items
    FOR EACH ROW 
    EXECUTE FUNCTION update_updated_at_column();

-- Apply to outfits table
DROP TRIGGER IF EXISTS update_outfits_updated_at ON outfits;
CREATE TRIGGER update_outfits_updated_at
    BEFORE UPDATE ON outfits
    FOR EACH ROW
    EXECUTE FUNCTION update_updated_at_column();

-- ============================================
-- CLEANUP FUNCTION FOR EXPIRED TOKENS
-- ============================================
CREATE OR REPLACE FUNCTION cleanup_expired_tokens()
RETURNS void AS $$
BEGIN
    DELETE FROM refresh_tokens WHERE expires_at < CURRENT_TIMESTAMP OR revoked = true;
    DELETE FROM password_reset_tokens WHERE expires_at < CURRENT_TIMESTAMP OR used = true;
END;
$$ LANGUAGE plpgsql;

-- ============================================
-- MART BOOKMARKS TABLE
-- ============================================
CREATE TABLE IF NOT EXISTS mart_bookmarks (
    user_id UUID NOT NULL,
    product_id TEXT NOT NULL,
    product_data JSONB NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,

    PRIMARY KEY (user_id, product_id),

    CONSTRAINT fk_user_bookmark FOREIGN KEY (user_id)
        REFERENCES users(user_id)
        ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_mart_bookmarks_user_date
    ON mart_bookmarks(user_id, created_at DESC);

-- ============================================
-- MART ANALYTICS EVENTS TABLE
-- ============================================
CREATE TABLE IF NOT EXISTS mart_events (
    event_id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    user_id UUID NOT NULL,
    event_type VARCHAR(50) NOT NULL CHECK (event_type IN ('impression', 'card_click', 'modal_open', 'like', 'unlike', 'buy_click')),
    product_id TEXT NOT NULL,
    gap_id TEXT,
    session_id VARCHAR(255),                      -- Track user session for funnel analysis
    metadata JSONB DEFAULT '{}',
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT fk_user_mart_event FOREIGN KEY (user_id)
        REFERENCES users(user_id)
        ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_mart_events_user_type
    ON mart_events(user_id, event_type);
CREATE INDEX IF NOT EXISTS idx_mart_events_product
    ON mart_events(product_id);
CREATE INDEX IF NOT EXISTS idx_mart_events_created
    ON mart_events(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_mart_events_session 
    ON mart_events(session_id) WHERE session_id IS NOT NULL;

-- ============================================
-- OUTFIT GENERATION TRACKING TABLE
-- AI Quality Improvement: Tracks every outfit generated and user responses
-- ============================================
CREATE TABLE IF NOT EXISTS outfit_generations (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    user_id UUID NOT NULL,
    outfit_items JSONB NOT NULL,                 -- Array of closet_item_ids
    generation_context JSONB DEFAULT '{}',       -- {occasion, weather, anchor_item, etc}
    outfit_metadata JSONB DEFAULT '{}',          -- {formality, color_harmony_score, etc}
    shown_at TIMESTAMP DEFAULT NOW(),
    user_action VARCHAR(50) CHECK (user_action IS NULL OR user_action IN ('saved', 'dismissed', 'ignored', 'worn', 'regenerated', 'item_swapped')),
    action_at TIMESTAMP,                         -- When user took action
    saved_outfit_id UUID,                        -- Links to saved outfit if applicable

    CONSTRAINT fk_user_outfit_gen FOREIGN KEY (user_id)
        REFERENCES users(user_id)
        ON DELETE CASCADE,
    CONSTRAINT fk_saved_outfit FOREIGN KEY (saved_outfit_id)
        REFERENCES outfits(outfit_id)
        ON DELETE SET NULL
);

CREATE INDEX IF NOT EXISTS idx_outfit_gen_user_time 
    ON outfit_generations(user_id, shown_at DESC);
CREATE INDEX IF NOT EXISTS idx_outfit_gen_action 
    ON outfit_generations(user_action) WHERE user_action IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_outfit_gen_saved 
    ON outfit_generations(saved_outfit_id) WHERE saved_outfit_id IS NOT NULL;

-- ============================================
-- STYLE DNA SNAPSHOTS (Taste Evolution Tracking)
-- ============================================
CREATE TABLE IF NOT EXISTS style_dna_snapshots (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    user_id UUID NOT NULL,
    
    -- Snapshot data
    style_dials JSONB NOT NULL,                  -- Current dial positions
    color_palette JSONB,                         -- Current color preferences
    colors_i_like JSONB,                         -- User's favorite colors at this time
    
    -- Context
    trigger_event VARCHAR(100) CHECK (trigger_event IN ('weekly', 'closet_change', 'manual', 'onboarding')),
    items_count INTEGER,                         -- Number of items in closet
    outfits_created INTEGER,                     -- Total outfits created
    
    -- Metadata
    snapshot_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    notes TEXT,                                  -- Optional context notes
    
    CONSTRAINT fk_style_dna_user FOREIGN KEY (user_id)
        REFERENCES users(user_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_style_dna_user_time 
    ON style_dna_snapshots(user_id, snapshot_at DESC);
CREATE INDEX IF NOT EXISTS idx_style_dna_trigger 
    ON style_dna_snapshots(trigger_event);

-- ============================================
-- GAP RESOLUTION EVENTS (ROI Tracking)
-- ============================================
CREATE TABLE IF NOT EXISTS gap_resolution_events (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    user_id UUID NOT NULL,
    
    -- Gap reference
    gap_id UUID,                                 -- ID from closet_gaps if exists
    gap_category VARCHAR(100),                   -- What type of gap was identified
    gap_context JSONB,                           -- Details about the gap
    
    -- Resolution
    product_id VARCHAR(255),                     -- Product that filled the gap
    resolution_type VARCHAR(50) CHECK (resolution_type IN ('mart_purchase', 'manual_add', 'gift')),
    mart_event_id UUID,                          -- Links to mart_events if from Mart
    
    -- Timing
    gap_identified_at TIMESTAMP WITH TIME ZONE,  -- When gap was detected
    resolved_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    days_to_resolve INTEGER,                     -- Time from gap to resolution
    
    -- Metadata
    metadata JSONB DEFAULT '{}',
    
    CONSTRAINT fk_gap_resolution_user FOREIGN KEY (user_id)
        REFERENCES users(user_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_gap_resolution_user 
    ON gap_resolution_events(user_id, resolved_at DESC);
CREATE INDEX IF NOT EXISTS idx_gap_resolution_type 
    ON gap_resolution_events(resolution_type);
CREATE INDEX IF NOT EXISTS idx_gap_resolution_category 
    ON gap_resolution_events(gap_category);

-- ============================================
-- BRANDS TABLE (Migration 012)
-- ============================================
CREATE TABLE IF NOT EXISTS brands (
    brand_id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    name VARCHAR(100) NOT NULL UNIQUE,
    name_lower VARCHAR(100) NOT NULL UNIQUE,
    logo_url TEXT,
    category VARCHAR(50),
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_brands_name_lower ON brands(name_lower);

-- Seed known brands
INSERT INTO brands (name, name_lower, category) VALUES
    ('Nike', 'nike', 'sportswear'),
    ('Adidas', 'adidas', 'sportswear'),
    ('Uniqlo', 'uniqlo', 'fast-fashion'),
    ('Levi''s', 'levi''s', 'denim'),
    ('Calvin Klein', 'calvin klein', 'contemporary'),
    ('H&M', 'h&m', 'fast-fashion'),
    ('Zara', 'zara', 'fast-fashion'),
    ('Gap', 'gap', 'casual'),
    ('Old Navy', 'old navy', 'casual'),
    ('Banana Republic', 'banana republic', 'business-casual'),
    ('J.Crew', 'j.crew', 'preppy'),
    ('Champion', 'champion', 'sportswear'),
    ('Converse', 'converse', 'footwear'),
    ('Vans', 'vans', 'streetwear'),
    ('Puma', 'puma', 'sportswear'),
    ('Reebok', 'reebok', 'sportswear'),
    ('Under Armour', 'under armour', 'sportswear'),
    ('The North Face', 'the north face', 'outdoor'),
    ('Ralph Lauren', 'ralph lauren', 'classic'),
    ('Tommy Hilfiger', 'tommy hilfiger', 'classic'),
    ('Carhartt', 'carhartt', 'workwear'),
    ('New Balance', 'new balance', 'footwear'),
    ('ASOS', 'asos', 'fast-fashion'),
    ('Shein', 'shein', 'fast-fashion'),
    ('Gucci', 'gucci', 'luxury'),
    ('Louis Vuitton', 'louis vuitton', 'luxury'),
    ('Prada', 'prada', 'luxury'),
    ('Balenciaga', 'balenciaga', 'luxury'),
    ('Acne Studios', 'acne studios', 'contemporary'),
    ('COS', 'cos', 'minimalist'),
    ('Patagonia', 'patagonia', 'outdoor'),
    ('Everlane', 'everlane', 'minimalist'),
    ('Abercrombie & Fitch', 'abercrombie & fitch', 'casual'),
    ('Mango', 'mango', 'fast-fashion'),
    ('AllSaints', 'allsaints', 'contemporary'),
    ('Theory', 'theory', 'contemporary'),
    ('Stussy', 'stussy', 'streetwear'),
    ('Supreme', 'supreme', 'streetwear'),
    ('Off-White', 'off-white', 'luxury'),
    ('Versace', 'versace', 'luxury')
ON CONFLICT (name_lower) DO NOTHING;

-- Per-user favorite brands
CREATE TABLE IF NOT EXISTS user_favorite_brands (
    user_id UUID NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    brand_id UUID NOT NULL REFERENCES brands(brand_id) ON DELETE CASCADE,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (user_id, brand_id)
);

CREATE INDEX IF NOT EXISTS idx_user_fav_brands_user ON user_favorite_brands(user_id);

-- ============================================
-- USER MEMORIES TABLE (Migration 013)
-- ============================================
CREATE TABLE IF NOT EXISTS user_memories (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    memory_type VARCHAR(50) NOT NULL
        CHECK (memory_type IN ('preference', 'event', 'feedback', 'fact')),
    content TEXT NOT NULL,
    source VARCHAR(50) NOT NULL
        CHECK (source IN ('conversation', 'fit_prompt', 'rejection_pattern', 'explicit', 'onboarding')),
    confidence FLOAT DEFAULT 1.0,
    metadata JSONB,
    created_at TIMESTAMP DEFAULT NOW(),
    updated_at TIMESTAMP DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_user_memories_user ON user_memories(user_id);
CREATE INDEX IF NOT EXISTS idx_user_memories_type ON user_memories(user_id, memory_type);
CREATE UNIQUE INDEX IF NOT EXISTS idx_user_memories_dedup
    ON user_memories(user_id, memory_type, md5(content));

-- ============================================
-- RATE LIMIT BUCKETS TABLE (Migration 014)
-- ============================================
CREATE TABLE IF NOT EXISTS rate_limit_buckets (
    key        TEXT NOT NULL,
    bucket_ts  TIMESTAMPTZ NOT NULL,
    hit_count  INTEGER NOT NULL DEFAULT 1,
    PRIMARY KEY (key, bucket_ts)
);

-- ============================================
-- DAILY SNAPS TABLE (Migration 015)
-- ============================================
CREATE TABLE IF NOT EXISTS daily_snaps (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    items_added INTEGER NOT NULL DEFAULT 0,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_daily_snaps_user_created ON daily_snaps(user_id, created_at DESC);

-- ============================================
-- OUTFIT DETAIL IMAGE (Migration 016)
-- ============================================
ALTER TABLE outfits ADD COLUMN IF NOT EXISTS detail_image BYTEA;

-- ============================================
-- CLOSET ITEM TAGS (Migration 019)
-- ============================================
ALTER TABLE closet_items ADD COLUMN IF NOT EXISTS tags TEXT[] DEFAULT '{}';
CREATE INDEX IF NOT EXISTS idx_closet_items_tags ON closet_items USING GIN (tags);

-- ============================================
-- CLOSET COMPOSITE INDEXES (Migration 021)
-- ============================================
CREATE INDEX IF NOT EXISTS idx_closet_items_user_category
    ON closet_items(user_id, category);
CREATE INDEX IF NOT EXISTS idx_closet_items_user_created
    ON closet_items(user_id, created_at DESC);

-- ============================================
-- VECTOR SIMILARITY SEARCH INDEXES
-- ============================================
-- These use inner product for normalized FashionCLIP embeddings
-- Note: Run AFTER data is inserted for better index performance

-- For image-based similarity search (HNSW: works well for small-to-medium closets)
CREATE INDEX IF NOT EXISTS idx_closet_image_embedding
    ON closet_items
    USING hnsw (image_embedding vector_ip_ops)
    WITH (m = 16, ef_construction = 64);

-- For text-based similarity search (HNSW: works well for small-to-medium closets)
CREATE INDEX IF NOT EXISTS idx_closet_text_embedding
    ON closet_items
    USING hnsw (text_embedding vector_ip_ops)
    WITH (m = 16, ef_construction = 64);
