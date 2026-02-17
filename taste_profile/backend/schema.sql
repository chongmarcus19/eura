-- Taste Profile Database Schema
-- Tables for style cards, style signals, and DNA history

-- Style Cards (MVP: single card per user, P2: multiple profiles)
CREATE TABLE IF NOT EXISTS style_cards (
    card_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL,
    name VARCHAR(100) NOT NULL DEFAULT 'My Style',
    is_active BOOLEAN DEFAULT TRUE,
    is_default BOOLEAN DEFAULT TRUE,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    
    CONSTRAINT fk_user FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_style_cards_user ON style_cards(user_id);
CREATE INDEX IF NOT EXISTS idx_style_cards_active ON style_cards(user_id, is_active);


-- Style Signals (reference images with extracted attributes)
CREATE TABLE IF NOT EXISTS style_signals (
    signal_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL,
    card_id UUID NOT NULL,
    
    -- GPT-4V extracted attributes (JSONB)
    attributes JSONB NOT NULL,
    -- Example structure:
    -- {
    --   "source": "upload" | "pinterest_onboard" | "pinterest",
    --   "pin_id": "abc123" (Pinterest only),
    --   "board_id": "board_1" (pinterest_onboard only), 
    --   "board_name": "Street Style" (pinterest_onboard only),
    --   "colors": ["olive", "cream", "black"],
    --   "formality": 5,
    --   "vibes": ["minimalist", "casual"],
    --   "tone": "warm",
    --   "season": "fall",
    --   "patterns": ["solid", "plaid"],
    --   "aesthetic_notes": "Relaxed streetwear with neutral palette"
    -- }
    
    -- Compressed thumbnail (~30KB)
    thumbnail BYTEA NOT NULL,
    
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    
    CONSTRAINT fk_user FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE,
    CONSTRAINT fk_card FOREIGN KEY (card_id) REFERENCES style_cards(card_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_style_signals_card ON style_signals(card_id);
CREATE INDEX IF NOT EXISTS idx_style_signals_user ON style_signals(user_id);
CREATE INDEX IF NOT EXISTS idx_style_signals_created ON style_signals(created_at DESC);


-- Style DNA History (track how taste profile evolves)
CREATE TABLE IF NOT EXISTS style_dna_history (
    snapshot_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    card_id UUID NOT NULL,
    
    -- Computed DNA at this point in time (JSONB)
    dna JSONB NOT NULL,
    -- Example structure:
    -- {
    --   "colors": {"olive": 15, "black": 12, "cream": 8},
    --   "formality_avg": 5.2,
    --   "formality_range": [3, 7],
    --   "vibes": {"minimalist": 45, "casual": 30, "streetwear": 25},
    --   "tone_distribution": {"warm": 60, "cool": 25, "neutral": 15},
    --   "seasonal_preference": {"fall": 40, "spring": 30, "all-season": 30}
    -- }
    
    -- Counts at snapshot time
    closet_count INT NOT NULL,
    signal_count INT NOT NULL,
    
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    
    CONSTRAINT fk_card FOREIGN KEY (card_id) REFERENCES style_cards(card_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_style_dna_history_card ON style_dna_history(card_id);
CREATE INDEX IF NOT EXISTS idx_style_dna_history_created ON style_dna_history(created_at DESC);


-- Pinterest Connections (OAuth and sync state)
CREATE TABLE IF NOT EXISTS pinterest_connections (
    connection_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL UNIQUE,
    
    -- Pinterest account info
    pinterest_user_id VARCHAR(255),
    pinterest_username VARCHAR(255),
    access_token TEXT NOT NULL,
    refresh_token TEXT,
    token_expires_at TIMESTAMP,
    
    -- The Mira-created board (living sync source)
    mira_board_id VARCHAR(255),
    mira_board_name VARCHAR(255) DEFAULT 'My Mira Style',
    mira_board_url TEXT,
    
    -- Onboarding state
    onboarding_completed BOOLEAN DEFAULT FALSE,
    boards_scanned JSONB,          -- Array of scanned board IDs for reference
    pins_scanned_count INT DEFAULT 0,
    
    -- Sync state
    last_synced_at TIMESTAMP,
    sync_enabled BOOLEAN DEFAULT TRUE,
    
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    
    CONSTRAINT fk_user FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_pinterest_connections_user ON pinterest_connections(user_id);
CREATE INDEX IF NOT EXISTS idx_pinterest_connections_board ON pinterest_connections(mira_board_id);
