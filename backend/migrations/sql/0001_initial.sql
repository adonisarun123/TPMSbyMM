-- Phase 1 schema: hospital setup, staff, patients, appointments, consent, messaging,
-- scheduled jobs, webhooks and the append-only audit log.
-- All timestamps are timestamptz (UTC). Text columns with CHECK constraints are used
-- instead of PostgreSQL enums so new values only need a constraint change.

-- ---------------------------------------------------------------- hospital setup
CREATE TABLE branches (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    code        text NOT NULL UNIQUE,
    name        text NOT NULL,
    created_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE departments (
    id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    branch_id           uuid NOT NULL REFERENCES branches (id),
    name                text NOT NULL,
    -- What patients see in messages. Sensitive departments use a neutral name.
    public_name         text NOT NULL,
    is_sensitive        boolean NOT NULL DEFAULT false,
    is_bookable_online  boolean NOT NULL DEFAULT true,
    UNIQUE (branch_id, name)
);

CREATE TABLE doctors (
    id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    branch_id      uuid NOT NULL REFERENCES branches (id),
    department_id  uuid NOT NULL REFERENCES departments (id),
    full_name      text NOT NULL,
    is_active      boolean NOT NULL DEFAULT true
);

CREATE TABLE doctor_schedules (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    doctor_id     uuid NOT NULL REFERENCES doctors (id),
    weekday       smallint NOT NULL CHECK (weekday BETWEEN 0 AND 6),  -- Monday = 0
    start_time    time NOT NULL,
    end_time      time NOT NULL,
    slot_minutes  smallint NOT NULL CHECK (slot_minutes BETWEEN 5 AND 120),
    CHECK (end_time > start_time)
);

-- ---------------------------------------------------------------- staff
CREATE TABLE staff_users (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    external_sub  text UNIQUE,  -- Cognito "sub"
    email         text NOT NULL UNIQUE,
    full_name     text NOT NULL,
    role          text NOT NULL CHECK (role IN ('ADMIN', 'SUPERVISOR', 'AGENT', 'FRONT_DESK', 'DOCTOR', 'AUDITOR')),
    branch_id     uuid REFERENCES branches (id),
    is_active     boolean NOT NULL DEFAULT true,
    created_at    timestamptz NOT NULL DEFAULT now(),
    updated_at    timestamptz NOT NULL DEFAULT now()
);

-- ---------------------------------------------------------------- patients and contact points
CREATE SEQUENCE patient_mrn_seq START 100001;

CREATE TABLE patients (
    id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    mrn                 text NOT NULL UNIQUE DEFAULT ('P' || nextval('patient_mrn_seq')),
    full_name           text NOT NULL,
    date_of_birth       date,
    sex                 text NOT NULL DEFAULT 'unknown' CHECK (sex IN ('female', 'male', 'other', 'unknown')),
    preferred_language  text NOT NULL DEFAULT 'en' CHECK (preferred_language IN ('en', 'hi')),
    home_branch_id      uuid REFERENCES branches (id),
    created_at          timestamptz NOT NULL DEFAULT now(),
    updated_at          timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX patients_name ON patients (lower(full_name));

-- A phone number is a contact point, not an identity: several patients can share one.
CREATE TABLE contact_points (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    kind         text NOT NULL CHECK (kind IN ('phone', 'email')),
    value        text NOT NULL,
    verified_at  timestamptz,
    created_at   timestamptz NOT NULL DEFAULT now(),
    UNIQUE (kind, value)
);

CREATE TABLE patient_contacts (
    patient_id        uuid NOT NULL REFERENCES patients (id) ON DELETE CASCADE,
    contact_point_id  uuid NOT NULL REFERENCES contact_points (id),
    relation          text NOT NULL CHECK (relation IN ('self', 'guardian', 'family', 'caretaker')),
    is_primary        boolean NOT NULL DEFAULT false,
    created_at        timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (patient_id, contact_point_id)
);
CREATE INDEX patient_contacts_by_contact ON patient_contacts (contact_point_id);

-- ---------------------------------------------------------------- appointments
CREATE TABLE appointments (
    id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    patient_id          uuid NOT NULL REFERENCES patients (id),
    doctor_id           uuid NOT NULL REFERENCES doctors (id),
    department_id       uuid NOT NULL REFERENCES departments (id),
    branch_id           uuid NOT NULL REFERENCES branches (id),
    contact_point_id    uuid NOT NULL REFERENCES contact_points (id),  -- where reminders go
    starts_at           timestamptz NOT NULL,
    ends_at             timestamptz NOT NULL,
    status              text NOT NULL CHECK (status IN ('booked', 'confirmed', 'cancelled', 'completed', 'no_show')),
    source              text NOT NULL CHECK (source IN ('web', 'agent', 'desk', 'whatsapp', 'ivr')),
    booked_by_staff_id  uuid REFERENCES staff_users (id),
    cancel_reason       text,
    confirmed_at        timestamptz,
    cancelled_at        timestamptz,
    created_at          timestamptz NOT NULL DEFAULT now(),
    updated_at          timestamptz NOT NULL DEFAULT now(),
    CHECK (ends_at > starts_at)
);
-- One active booking per doctor per slot: double booking fails at the database.
CREATE UNIQUE INDEX appointments_one_active_per_slot
    ON appointments (doctor_id, starts_at) WHERE status IN ('booked', 'confirmed');
CREATE INDEX appointments_by_day ON appointments (branch_id, starts_at);
CREATE INDEX appointments_by_patient ON appointments (patient_id, starts_at DESC);

-- ---------------------------------------------------------------- consent (append-only)
CREATE TABLE consent_events (
    id                    bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    contact_point_id      uuid NOT NULL REFERENCES contact_points (id),
    patient_id            uuid REFERENCES patients (id),
    channel               text NOT NULL CHECK (channel IN ('whatsapp', 'sms', 'voice', 'email')),
    purpose               text NOT NULL CHECK (purpose IN ('appointment_reminders', 'service_updates', 'marketing')),
    action                text NOT NULL CHECK (action IN ('granted', 'withdrawn')),
    source                text NOT NULL CHECK (source IN ('web', 'whatsapp', 'sms_link', 'phone', 'desk', 'ivr')),
    given_by              text NOT NULL DEFAULT 'self' CHECK (given_by IN ('self', 'guardian')),
    recorded_by_staff_id  uuid REFERENCES staff_users (id),
    notice_language       text,
    evidence              jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at            timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX consent_events_lookup ON consent_events (contact_point_id, channel, purpose, id DESC);

-- The latest event per contact point, channel and purpose is the current state.
CREATE VIEW current_consents AS
SELECT DISTINCT ON (contact_point_id, channel, purpose)
       contact_point_id, channel, purpose, action, created_at, id AS event_id
  FROM consent_events
 ORDER BY contact_point_id, channel, purpose, id DESC;

-- ---------------------------------------------------------------- patient OTP
CREATE TABLE otp_challenges (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    phone        text NOT NULL,
    purpose      text NOT NULL CHECK (purpose IN ('booking', 'manage')),
    code_hash    text NOT NULL,
    attempts     smallint NOT NULL DEFAULT 0,
    expires_at   timestamptz NOT NULL,
    consumed_at  timestamptz,
    request_ip   text,
    created_at   timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX otp_challenges_by_phone ON otp_challenges (phone, created_at DESC);

-- ---------------------------------------------------------------- messaging
CREATE TABLE message_templates (
    id                    uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    key                   text NOT NULL,
    channel               text NOT NULL CHECK (channel IN ('whatsapp', 'sms')),
    language              text NOT NULL CHECK (language IN ('en', 'hi')),
    -- WhatsApp: the approved template name. SMS: the DLT template ID.
    provider_template_id  text NOT NULL,
    body                  text NOT NULL,
    -- Ordered allowlist of typed variables; nothing else can be sent.
    variables             jsonb NOT NULL,
    buttons               jsonb NOT NULL DEFAULT '[]'::jsonb,
    is_active             boolean NOT NULL DEFAULT true,
    UNIQUE (key, channel, language)
);

CREATE TABLE messages (
    id                   uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    direction            text NOT NULL CHECK (direction IN ('outbound', 'inbound')),
    channel              text NOT NULL CHECK (channel IN ('whatsapp', 'sms')),
    contact_point_id     uuid NOT NULL REFERENCES contact_points (id),
    patient_id           uuid REFERENCES patients (id),
    appointment_id       uuid REFERENCES appointments (id),
    template_id          uuid REFERENCES message_templates (id),
    purpose              text,
    status               text NOT NULL CHECK (status IN ('queued', 'sent', 'delivered', 'read', 'failed', 'undelivered', 'received')),
    provider_message_id  text,
    context_message_id   text,  -- inbound replies: the provider ID of the message being answered
    variables            jsonb NOT NULL DEFAULT '{}'::jsonb,
    body_text            text,
    button_payload       text,
    fallback_state       text NOT NULL DEFAULT 'none' CHECK (fallback_state IN ('none', 'pending', 'sms_sent', 'not_needed')),
    needs_attention      boolean NOT NULL DEFAULT false,
    handled_by_staff_id  uuid REFERENCES staff_users (id),
    handled_at           timestamptz,
    error_code           text,
    created_at           timestamptz NOT NULL DEFAULT now(),
    updated_at           timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX messages_provider_id ON messages (channel, provider_message_id) WHERE provider_message_id IS NOT NULL;
CREATE INDEX messages_by_appointment ON messages (appointment_id);
CREATE INDEX messages_by_patient ON messages (patient_id, created_at DESC);
CREATE INDEX messages_inbox ON messages (created_at) WHERE needs_attention;

-- ---------------------------------------------------------------- scheduled jobs and call tasks
CREATE TABLE scheduled_jobs (
    id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    kind            text NOT NULL CHECK (kind IN ('booking_confirmation', 'send_reminder', 'fallback_check')),
    run_at          timestamptz NOT NULL,
    status          text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'done', 'skipped', 'cancelled', 'failed')),
    appointment_id  uuid REFERENCES appointments (id),
    message_id      uuid REFERENCES messages (id),
    payload         jsonb NOT NULL DEFAULT '{}'::jsonb,
    attempts        smallint NOT NULL DEFAULT 0,
    result          text,  -- why a job was skipped or cancelled
    last_error      text,
    dedupe_key      text UNIQUE,
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX scheduled_jobs_due ON scheduled_jobs (run_at) WHERE status = 'pending';
CREATE INDEX scheduled_jobs_by_appointment ON scheduled_jobs (appointment_id);

CREATE TABLE call_tasks (
    id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    appointment_id      uuid REFERENCES appointments (id),
    patient_id          uuid NOT NULL REFERENCES patients (id),
    reason              text NOT NULL CHECK (reason IN ('reminder_unreached', 'reschedule_request')),
    status              text NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'done')),
    closed_by_staff_id  uuid REFERENCES staff_users (id),
    closed_at           timestamptz,
    created_at          timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX call_tasks_one_open ON call_tasks (appointment_id, reason) WHERE status = 'open';

-- ---------------------------------------------------------------- provider webhooks (stored once)
CREATE TABLE webhook_events (
    id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    provider      text NOT NULL,
    event_key     text NOT NULL,
    payload       jsonb NOT NULL,
    received_at   timestamptz NOT NULL DEFAULT now(),
    processed_at  timestamptz,
    error         text,
    UNIQUE (provider, event_key)
);

-- ---------------------------------------------------------------- audit log (append-only)
CREATE TABLE audit_logs (
    id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    occurred_at  timestamptz NOT NULL DEFAULT now(),
    -- The writing transaction's ID. The export reads by transaction, not by row ID,
    -- so rows from a slow transaction are never skipped.
    txid         xid8 NOT NULL DEFAULT pg_current_xact_id(),
    actor_type   text NOT NULL CHECK (actor_type IN ('staff', 'patient', 'system', 'provider')),
    actor_id     text,
    action       text NOT NULL,
    entity_type  text,
    entity_id    text,
    patient_id   uuid,
    grant_id     uuid,
    ip           text,
    user_agent   text,
    details      jsonb NOT NULL DEFAULT '{}'::jsonb
);
CREATE INDEX audit_logs_txid ON audit_logs (txid);
CREATE INDEX audit_logs_patient ON audit_logs (patient_id, occurred_at DESC);
CREATE INDEX audit_logs_occurred ON audit_logs (occurred_at DESC);

CREATE TABLE audit_exports (
    batch_no       bigint PRIMARY KEY,
    xid_from       xid8 NOT NULL,
    xid_to         xid8 NOT NULL,
    row_count      integer NOT NULL,
    first_id       bigint,
    last_id        bigint,
    sha256         text NOT NULL,
    prev_sha256    text NOT NULL,
    s3_key         text NOT NULL,
    s3_version_id  text,
    created_at     timestamptz NOT NULL DEFAULT now()
);

CREATE FUNCTION forbid_change() RETURNS trigger LANGUAGE plpgsql AS $fn$
BEGIN
    RAISE EXCEPTION USING
        MESSAGE = TG_TABLE_NAME || ' is append-only',
        ERRCODE = 'insufficient_privilege';
END
$fn$;

CREATE TRIGGER audit_logs_append_only BEFORE UPDATE OR DELETE ON audit_logs
    FOR EACH ROW EXECUTE FUNCTION forbid_change();
CREATE TRIGGER audit_logs_no_truncate BEFORE TRUNCATE ON audit_logs
    FOR EACH STATEMENT EXECUTE FUNCTION forbid_change();

CREATE TRIGGER consent_events_append_only BEFORE UPDATE OR DELETE ON consent_events
    FOR EACH ROW EXECUTE FUNCTION forbid_change();
CREATE TRIGGER consent_events_no_truncate BEFORE TRUNCATE ON consent_events
    FOR EACH STATEMENT EXECUTE FUNCTION forbid_change();

CREATE TRIGGER audit_exports_append_only BEFORE UPDATE OR DELETE ON audit_exports
    FOR EACH ROW EXECUTE FUNCTION forbid_change();
CREATE TRIGGER audit_exports_no_truncate BEFORE TRUNCATE ON audit_exports
    FOR EACH STATEMENT EXECUTE FUNCTION forbid_change();
