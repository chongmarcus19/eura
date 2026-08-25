-- Migration 062: T1 predication axes on closet_items (2026-08-25).
--
-- WHAT THIS IS FOR. The item-state model held two axes — ownership and stance — and
-- seven distinct things can be true of a garment, so every fact landed on the nearest
-- axis that existed. Measured in the 08-25 batch:
--
--     "make sure the overshirt isn't too boxy"    -> the overshirt marked REJECTED
--     "these chinos are shot"                     -> read as an absence, not a condition
--
-- T1 splits those onto their own fields. This migration is the half that makes them
-- SURVIVE, and it is not optional: without it every new axis evaporates at session end,
-- and a fit concern the user raised in session 1 is a question she asks again in
-- session 10. That is the moat leaking, not a schema nicety.
--
-- THE LINE BETWEEN DURABLE AND SESSION, applied here rather than assumed. A fact about
-- the GARMENT is durable; a fact about THIS OCCASION is not. So `stance` and
-- `rejection_scope` are deliberately ABSENT from this table — they live in session
-- state and expire with the conversation. That is CLAUDE.md's rule that a preference
-- must never be inferred from an occasion request, and it is only enforceable if the
-- two are stored in different places. `general_dislike` is the durable half of the same
-- split and IS here. `shopping_interest` is session-scoped and is not.
--
-- ADD-ONLY and idempotent, following 042: every ALTER uses ADD COLUMN IF NOT EXISTS,
-- nothing is rewritten, and re-running is safe. No defaults on the text columns, so
-- pre-existing rows read NULL — an honest "he never said" rather than a manufactured
-- "no concern". The two booleans default FALSE because absence and false are the same
-- claim for a flag, which is not true for a free-text axis.

-- An attribute of the fit he has flagged: "boxy", "tight", "long". He still WANTS the
-- garment; this records how he wants it worn. Short by design — the write path trims to
-- a phrase, because this renders into the coaching prompt as a fact about his garment
-- and an unbounded string there would print a sentence and read as something he said.
ALTER TABLE closet_items ADD COLUMN IF NOT EXISTS fit_concern VARCHAR(32);

-- Worn out, stained, scuffed. Distinct from not owning it and from declining it: a
-- condition issue is a reason to REPLACE, which is a different conversation from either.
ALTER TABLE closet_items ADD COLUMN IF NOT EXISTS condition_issue VARCHAR(32);

-- He wants a new one of THIS. Implies he still has the old one, which is exactly what
-- separates it from lifecycle_state ARCHIVED.
ALTER TABLE closet_items ADD COLUMN IF NOT EXISTS wants_replacement BOOLEAN DEFAULT FALSE;

-- He wants a DIFFERENT KIND of this — a bolder graphic, a slimmer cut, another colour.
-- Holds the attributes he named. This is the column J1's purchase gate reads to tell a
-- legitimate variant purchase from a duplicate one: run da569574 flagged "buy a bold
-- graphic tee" as buying what he owns, because he owns a plain tee and the gate compared
-- categories. Longer than the other text axes because it holds a phrase, not a word.
ALTER TABLE closet_items ADD COLUMN IF NOT EXISTS wants_variant VARCHAR(64);

-- A standing preference against the garment or its category — "I don't wear loafers".
-- NOT the same as declining it tonight, and the whole reason the two are separate
-- fields: one expires with the occasion and one is a fact about him.
ALTER TABLE closet_items ADD COLUMN IF NOT EXISTS general_dislike BOOLEAN DEFAULT FALSE;

-- Read path: the heard/seen loader selects these per user and they are folded back into
-- item state by seed_from_wardrobe, so a session opens knowing what the last one learned.
-- Partial index because the overwhelming majority of rows carry none of these — the
-- query that matters is "which of this user's rows have a predication fact at all".
CREATE INDEX IF NOT EXISTS idx_closet_predication
    ON closet_items (user_id)
    WHERE fit_concern IS NOT NULL
       OR condition_issue IS NOT NULL
       OR wants_variant IS NOT NULL
       OR wants_replacement
       OR general_dislike;
