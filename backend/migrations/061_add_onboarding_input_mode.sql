-- How each onboarding answer arrived: spoken or typed.
--
-- She always speaks; the user answers however they can. Voice is the path the
-- product is built around, but a denied microphone permission, a train carriage,
-- or a user who cannot speak into a phone must not dead-end the flow — so
-- `POST /onboarding/turn` accepts a `transcript` as well as an audio file, on the
-- SAME endpoint through the SAME pipeline.
--
-- WHY THIS COLUMN EXISTS AT ALL: without it, typed answers hide inside runs
-- labelled `onboarding_voice` and the voice-vs-quiz comparison this whole
-- workstream exists to run quietly stops meaning anything. That is the same
-- mistake reusing the `onboarding_quiz` taste source would have been (board #138
-- Q4) — provenance you didn't record is provenance you can't recover.
--
-- It also makes a real question answerable from data we already keep: typed
-- answers are shorter and flatter than spoken ones, so do they extract worse?
-- `input_mode` alongside `extraction_status` and `extraction_confidence` is that
-- query, not a study.
--
-- NULLABLE on purpose. NULL means no answer arrived at all — a skip, or a
-- transcription that failed — which is distinct from "arrived by voice". A
-- DEFAULT of 'voice' would have every skipped turn assert it was spoken, and the
-- mix stats would be quietly wrong in the direction that flatters us.

ALTER TABLE onboarding_accumulator
    ADD COLUMN IF NOT EXISTS input_mode TEXT
    CHECK (input_mode IS NULL OR input_mode IN ('voice', 'text'));
