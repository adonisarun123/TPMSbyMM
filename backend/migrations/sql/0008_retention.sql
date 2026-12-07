-- Retention: a call whose recording was deleted after the retention period is marked "expired".
ALTER TABLE calls DROP CONSTRAINT calls_recording_status_check;
ALTER TABLE calls ADD CONSTRAINT calls_recording_status_check
    CHECK (recording_status IN ('none', 'pending', 'stored', 'failed', 'expired'));
-- The daily job looks these up by age.
CREATE INDEX otp_challenges_created ON otp_challenges (created_at);
CREATE INDEX webhook_events_received ON webhook_events (received_at);
