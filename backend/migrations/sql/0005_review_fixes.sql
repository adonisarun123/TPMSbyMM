-- Fixes from the code review.

-- The daily audit check verifies only batches added since the last good check (plus a random sample
-- of older ones), instead of re-reading the whole archive every day.
CREATE TABLE audit_verify_state (
    id             smallint PRIMARY KEY DEFAULT 1 CHECK (id = 1),
    last_batch_no  bigint NOT NULL,
    last_sha256    text NOT NULL,
    verified_at    timestamptz NOT NULL
);

-- Webhook events that keep failing stop being retried after a few attempts.
ALTER TABLE webhook_events ADD COLUMN attempts smallint NOT NULL DEFAULT 0;
