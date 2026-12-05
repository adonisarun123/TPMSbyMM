-- Phase 4: requests from patients exercising their rights under the DPDP Act (access, correction,
-- erasure) and grievances. Each has a due date; the history of every change is in audit_logs.

CREATE SEQUENCE data_request_ref_seq START 1001;

CREATE TABLE data_requests (
    id                   uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    reference            text NOT NULL UNIQUE DEFAULT ('DR' || nextval('data_request_ref_seq')),
    kind                 text NOT NULL CHECK (kind IN ('access', 'correction', 'erasure', 'grievance')),
    status               text NOT NULL DEFAULT 'open'
                         CHECK (status IN ('open', 'in_progress', 'done', 'rejected')),
    -- The patient the request is about. A grievance may be about no one record in particular.
    patient_id           uuid REFERENCES patients(id),
    -- The verified phone that made the request (or the patient's phone, for one logged at the desk).
    contact_point_id     uuid NOT NULL REFERENCES contact_points(id),
    channel              text NOT NULL CHECK (channel IN ('web', 'desk')),
    details              text NOT NULL CHECK (length(details) BETWEEN 1 AND 2000),
    received_at          timestamptz NOT NULL,
    due_at               timestamptz NOT NULL,
    raised_by_staff_id   uuid REFERENCES staff_users(id),
    handled_by_staff_id  uuid REFERENCES staff_users(id),
    -- Shown to the patient: what was done, or why the request was refused.
    resolution           text CHECK (resolution IS NULL OR length(resolution) <= 2000),
    resolved_at          timestamptz,
    created_at           timestamptz NOT NULL DEFAULT now(),
    updated_at           timestamptz NOT NULL DEFAULT now(),
    CHECK (kind = 'grievance' OR patient_id IS NOT NULL),
    CHECK ((status IN ('done', 'rejected')) = (resolved_at IS NOT NULL AND resolution IS NOT NULL))
);

CREATE INDEX data_requests_open_idx ON data_requests (due_at) WHERE status IN ('open', 'in_progress');
CREATE INDEX data_requests_contact_idx ON data_requests (contact_point_id, received_at DESC);
CREATE INDEX data_requests_patient_idx ON data_requests (patient_id);
