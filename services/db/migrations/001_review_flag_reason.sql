-- M4-16: record why a message was flagged for the clinician (crisis check or long session).
-- For databases created before PR #120. A new volume already gets this from init.sql.
-- Safe to run more than once. Existing flags all came from the crisis check, therefore they
-- get reason 'crisis' through the column default.
BEGIN;

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_type WHERE typname = 'review_reason') THEN
        CREATE TYPE review_reason AS ENUM ('crisis', 'long_session');
    END IF;
END
$$;

ALTER TABLE review_flags
    ADD COLUMN IF NOT EXISTS reason review_reason NOT NULL DEFAULT 'crisis';

COMMIT;
