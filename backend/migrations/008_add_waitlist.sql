-- Migration 008: Add waitlist_subscribers table for email collection
CREATE TABLE IF NOT EXISTS waitlist_subscribers (
    id SERIAL PRIMARY KEY,
    email VARCHAR(255) UNIQUE NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_waitlist_email ON waitlist_subscribers(email);
