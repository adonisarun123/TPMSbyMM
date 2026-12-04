-- Phase 2: telephony, recordings and break-glass access.

-- Staff phones for click-to-call (Exotel rings this number first) and the provider's agent ID.
-- Doctors are linked to a department, which decides whose sensitive records they can open.
ALTER TABLE staff_users
    ADD COLUMN phone             text,
    ADD COLUMN telephony_agent_id text UNIQUE,
    ADD COLUMN department_id     uuid REFERENCES departments (id);

-- ---------------------------------------------------------------- calls
CREATE TABLE calls (
    id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    direction         text NOT NULL CHECK (direction IN ('inbound', 'outbound')),
    provider          text NOT NULL,
    provider_call_id  text,
    contact_point_id  uuid REFERENCES contact_points (id),  -- the patient's side of the call
    patient_id        uuid REFERENCES patients (id),         -- set only when the match is certain
    agent_staff_id    uuid REFERENCES staff_users (id),
    status            text NOT NULL CHECK (status IN ('initiated', 'ringing', 'in_progress', 'completed',
                                                       'no_answer', 'busy', 'failed', 'cancelled')),
    ivr_choice        text,
    started_at        timestamptz NOT NULL,
    answered_at       timestamptz,
    ended_at          timestamptz,
    duration_seconds  integer,
    recording_status  text NOT NULL DEFAULT 'none' CHECK (recording_status IN ('none', 'pending', 'stored', 'failed')),
    recording_key     text,
    recording_sha256  text,
    recording_bytes   bigint,
    created_at        timestamptz NOT NULL DEFAULT now(),
    updated_at        timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX calls_provider_id ON calls (provider, provider_call_id) WHERE provider_call_id IS NOT NULL;
CREATE INDEX calls_by_patient ON calls (patient_id, started_at DESC);
CREATE INDEX calls_by_agent ON calls (agent_staff_id, started_at DESC);
CREATE INDEX calls_by_contact ON calls (contact_point_id, started_at DESC);

ALTER TABLE scheduled_jobs DROP CONSTRAINT scheduled_jobs_kind_check;
ALTER TABLE scheduled_jobs ADD CONSTRAINT scheduled_jobs_kind_check
    CHECK (kind IN ('booking_confirmation', 'send_reminder', 'fallback_check', 'fetch_recording'));
ALTER TABLE scheduled_jobs ADD COLUMN call_id uuid REFERENCES calls (id);

ALTER TABLE call_tasks DROP CONSTRAINT call_tasks_reason_check;
ALTER TABLE call_tasks ADD CONSTRAINT call_tasks_reason_check
    CHECK (reason IN ('reminder_unreached', 'reschedule_request', 'outbound_unanswered'));

-- ---------------------------------------------------------------- break-glass access
-- A grant lets one staff member open one restricted patient record for 30 minutes.
-- Grants are reviewed afterwards; the review is the only change ever made to a grant.
CREATE TABLE access_grants (
    id                    uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    staff_id              uuid NOT NULL REFERENCES staff_users (id),
    patient_id            uuid NOT NULL REFERENCES patients (id),
    reason_code           text NOT NULL CHECK (reason_code IN ('emergency_treatment', 'patient_on_line',
                                                                'clinical_handover', 'other')),
    reason_text           text NOT NULL,
    granted_at            timestamptz NOT NULL,
    expires_at            timestamptz NOT NULL,
    auth_time             timestamptz NOT NULL,  -- when the staff member last signed in with MFA
    ip                    text,
    user_agent            text,
    review_status         text NOT NULL DEFAULT 'pending' CHECK (review_status IN ('pending', 'justified',
                                                                                    'not_justified')),
    reviewed_by_staff_id  uuid REFERENCES staff_users (id),
    reviewed_at           timestamptz,
    review_note           text,
    created_at            timestamptz NOT NULL DEFAULT now(),
    CHECK (expires_at > granted_at)
);
CREATE INDEX access_grants_active ON access_grants (staff_id, patient_id, expires_at DESC);
CREATE INDEX access_grants_review ON access_grants (review_status, granted_at);

CREATE FUNCTION access_grants_review_only() RETURNS trigger LANGUAGE plpgsql AS $fn$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION USING MESSAGE = 'access_grants is append-only', ERRCODE = 'insufficient_privilege';
    END IF;
    IF (NEW.staff_id, NEW.patient_id, NEW.reason_code, NEW.reason_text, NEW.granted_at, NEW.expires_at,
        NEW.auth_time, NEW.ip) IS DISTINCT FROM
       (OLD.staff_id, OLD.patient_id, OLD.reason_code, OLD.reason_text, OLD.granted_at, OLD.expires_at,
        OLD.auth_time, OLD.ip) THEN
        RAISE EXCEPTION USING MESSAGE = 'only the review of a grant can change', ERRCODE = 'insufficient_privilege';
    END IF;
    RETURN NEW;
END
$fn$;

CREATE TRIGGER access_grants_guard BEFORE UPDATE OR DELETE ON access_grants
    FOR EACH ROW EXECUTE FUNCTION access_grants_review_only();
