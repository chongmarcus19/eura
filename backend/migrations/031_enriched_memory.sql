-- Enriched memory: richer distillation schema + accumulating identity facts.
-- Per-session episodic memory gets three new JSONB columns so distillation
-- can capture what a friend would actually remember: stable preferences
-- ("I hate skinny jeans"), life context ("sister's wedding in May"), and
-- specific outcomes ("got compliments on the blazer"). Identity facts go to
-- users.known_facts so they accumulate across sessions rather than living
-- on the most-recent-session row.

-- Distilled session enrichment
ALTER TABLE distilled_sessions
    ADD COLUMN IF NOT EXISTS preference_facts JSONB DEFAULT '[]';
ALTER TABLE distilled_sessions
    ADD COLUMN IF NOT EXISTS life_facts JSONB DEFAULT '[]';
ALTER TABLE distilled_sessions
    ADD COLUMN IF NOT EXISTS what_worked JSONB DEFAULT '[]';

-- Accumulating identity/life facts on users. Merged from distillation output
-- with last-write-wins semantics (occupation can change, preferences evolve).
-- Structure is flat object: {"name": "Marcus", "occupation": "engineer", ...}
-- Tier 1 loads this; the coaching prompt surfaces it as "Known facts."
ALTER TABLE users
    ADD COLUMN IF NOT EXISTS known_facts JSONB DEFAULT '{}';
