-- Phase 3: reminder calls, admin, front desk and sign-in tracking.

-- When each staff member last signed in with password and MFA (each new sign-in is audited).
ALTER TABLE staff_users ADD COLUMN last_auth_time timestamptz;

-- Duplicate records (often from shared phones) are merged into one. The old record stays,
-- pointing at the one it was merged into, because consent history can never be rewritten.
ALTER TABLE patients
    ADD COLUMN merged_into_id uuid REFERENCES patients (id),
    ADD COLUMN merged_at      timestamptz,
    ADD CONSTRAINT patients_not_merged_into_self CHECK (merged_into_id IS DISTINCT FROM id);

-- Automated reminder calls are calls too, linked to the appointment they're about.
ALTER TABLE calls
    ADD COLUMN purpose        text NOT NULL DEFAULT 'conversation' CHECK (purpose IN ('conversation', 'reminder')),
    ADD COLUMN appointment_id uuid REFERENCES appointments (id),
    ADD COLUMN keypress       text,
    ADD COLUMN attempt        smallint NOT NULL DEFAULT 1;
CREATE INDEX calls_by_appointment ON calls (appointment_id) WHERE appointment_id IS NOT NULL;

ALTER TABLE scheduled_jobs DROP CONSTRAINT scheduled_jobs_kind_check;
ALTER TABLE scheduled_jobs ADD CONSTRAINT scheduled_jobs_kind_check
    CHECK (kind IN ('booking_confirmation', 'send_reminder', 'fallback_check', 'fetch_recording', 'voice_reminder'));

-- Front desk outcomes.
ALTER TABLE appointments
    ADD COLUMN attended_at                timestamptz,
    ADD COLUMN status_changed_by_staff_id uuid REFERENCES staff_users (id);
