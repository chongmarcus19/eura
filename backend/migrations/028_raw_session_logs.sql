-- Every turn, every session. Append-only. No UPDATE. No DELETE. Ever.
-- Exists for future model training and re-distillation.
CREATE TABLE IF NOT EXISTS raw_session_logs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    session_id UUID NOT NULL,
    user_id UUID NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    turn_number INTEGER NOT NULL,
    user_turn TEXT,
    eura_response TEXT,
    frame_reference TEXT,
    fsm_state TEXT,
    camera_active BOOLEAN DEFAULT FALSE,
    cv_context JSONB DEFAULT '{}',
    timestamp TIMESTAMP WITH TIME ZONE DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_raw_logs_session ON raw_session_logs(session_id);
CREATE INDEX IF NOT EXISTS idx_raw_logs_user ON raw_session_logs(user_id);
