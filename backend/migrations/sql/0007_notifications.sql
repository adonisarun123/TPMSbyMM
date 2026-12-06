-- Phase 4: template maker-checker, manual and bulk sends, post-visit follow-up.

-- ---------------------------------------------------------------- follow-up consent
-- A separate purpose, asked for separately: a patient can take reminders without follow-ups.
ALTER TABLE consent_events DROP CONSTRAINT consent_events_purpose_check;
ALTER TABLE consent_events ADD CONSTRAINT consent_events_purpose_check
    CHECK (purpose IN ('appointment_reminders', 'service_updates', 'marketing', 'follow_up_care'));

-- ---------------------------------------------------------------- template versions and approval
-- Each row is one version of a template for one channel and language. An ADMIN drafts it, an
-- AUDITOR approves it, then it is registered with Meta or on DLT and the ADMIN turns it on with
-- the provider's reference. Turning a version on retires the one it replaces.
ALTER TABLE message_templates
    ADD COLUMN version               smallint NOT NULL DEFAULT 1 CHECK (version >= 1),
    ADD COLUMN status                text NOT NULL DEFAULT 'draft'
        CHECK (status IN ('draft', 'in_review', 'approved', 'active', 'retired', 'discarded')),
    -- The consent a patient must have given before this template can be sent to them.
    ADD COLUMN purpose               text NOT NULL DEFAULT 'appointment_reminders'
        CHECK (purpose IN ('appointment_reminders', 'service_updates', 'follow_up_care', 'authentication')),
    ADD COLUMN category              text NOT NULL DEFAULT 'utility' CHECK (category IN ('utility', 'authentication')),
    -- Staff roles that may send it by hand from a patient's record. Empty: only the system sends it.
    ADD COLUMN send_roles            text[] NOT NULL DEFAULT '{}'
        CHECK (send_roles <@ ARRAY['SUPERVISOR', 'AGENT', 'FRONT_DESK', 'DOCTOR']::text[]),
    ADD COLUMN description           text,
    ADD COLUMN drafted_by_staff_id   uuid REFERENCES staff_users (id),
    ADD COLUMN submitted_at          timestamptz,
    ADD COLUMN reviewed_by_staff_id  uuid REFERENCES staff_users (id),
    ADD COLUMN reviewed_at           timestamptz,
    ADD COLUMN review_note           text,
    ADD COLUMN activated_at          timestamptz,
    ADD COLUMN retired_at            timestamptz,
    ADD COLUMN created_at            timestamptz NOT NULL DEFAULT now(),
    ADD COLUMN updated_at            timestamptz NOT NULL DEFAULT now(),
    ALTER COLUMN provider_template_id DROP NOT NULL;

-- Templates that were already in use become version 1, active.
UPDATE message_templates
   SET status = CASE WHEN is_active THEN 'active' ELSE 'retired' END,
       activated_at = CASE WHEN is_active THEN now() END;
UPDATE message_templates SET purpose = 'service_updates' WHERE key = 'conversation_followup';
UPDATE message_templates SET purpose = 'authentication', category = 'authentication' WHERE key = 'otp';
UPDATE message_templates SET send_roles = '{SUPERVISOR,AGENT,FRONT_DESK}'
 WHERE key IN ('booking_confirmation', 'appointment_reminder');
ALTER TABLE message_templates DROP COLUMN is_active;

ALTER TABLE message_templates DROP CONSTRAINT message_templates_key_channel_language_key;
ALTER TABLE message_templates ADD CONSTRAINT message_templates_version_key UNIQUE (key, channel, language, version);
-- At most one version in use, and one being worked on, per template, channel and language.
CREATE UNIQUE INDEX message_templates_one_active ON message_templates (key, channel, language)
    WHERE status = 'active';
CREATE UNIQUE INDEX message_templates_one_in_progress ON message_templates (key, channel, language)
    WHERE status IN ('draft', 'in_review', 'approved');
ALTER TABLE message_templates
    ADD CONSTRAINT message_templates_active_has_provider_id
        CHECK (status <> 'active' OR provider_template_id IS NOT NULL),
    -- Maker-checker: nobody approves their own draft.
    ADD CONSTRAINT message_templates_checker_is_not_maker
        CHECK (reviewed_by_staff_id <> drafted_by_staff_id);

-- What the checker approved is what gets sent. Once a version leaves draft, its wording, settings
-- and author can't change; once approved, neither can its review. A version only moves forward:
--   draft -> in_review -> approved -> active -> retired
--   in_review -> draft (sent back), and draft / in_review / approved -> discarded
-- so an approved or active version can never be reopened for editing, and approval needs a
-- review of the current submission (not one left over from an earlier send-back).
CREATE FUNCTION message_templates_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.status <> 'draft' AND
       (NEW.key, NEW.channel, NEW.language, NEW.version, NEW.body, NEW.variables, NEW.buttons, NEW.purpose,
        NEW.category, NEW.send_roles, NEW.drafted_by_staff_id)
       IS DISTINCT FROM
       (OLD.key, OLD.channel, OLD.language, OLD.version, OLD.body, OLD.variables, OLD.buttons, OLD.purpose,
        OLD.category, OLD.send_roles, OLD.drafted_by_staff_id) THEN
        RAISE EXCEPTION 'template % v%: wording and settings are fixed once sent for review', OLD.key, OLD.version;
    END IF;
    IF OLD.status IN ('approved', 'active', 'retired') AND
       (NEW.submitted_at, NEW.reviewed_by_staff_id, NEW.reviewed_at, NEW.review_note)
       IS DISTINCT FROM (OLD.submitted_at, OLD.reviewed_by_staff_id, OLD.reviewed_at, OLD.review_note) THEN
        RAISE EXCEPTION 'template % v%: the review is fixed once approved', OLD.key, OLD.version;
    END IF;
    IF NEW.status IS DISTINCT FROM OLD.status THEN
        IF NEW.status = 'active' AND OLD.status <> 'approved' THEN
            RAISE EXCEPTION 'template % v%: only an approved version can be turned on', OLD.key, OLD.version;
        END IF;
        IF NOT ((OLD.status = 'draft' AND NEW.status IN ('in_review', 'discarded'))
             OR (OLD.status = 'in_review' AND NEW.status IN ('approved', 'draft', 'discarded'))
             OR (OLD.status = 'approved' AND NEW.status IN ('active', 'discarded'))
             OR (OLD.status = 'active' AND NEW.status = 'retired')) THEN
            RAISE EXCEPTION 'template % v%: a version that is % can''t become %; draft a new version instead',
                OLD.key, OLD.version, OLD.status, NEW.status;
        END IF;
        IF NEW.status = 'approved' AND (NEW.reviewed_by_staff_id IS NULL OR NEW.reviewed_at IS NULL
                                        OR NEW.submitted_at IS NULL OR NEW.reviewed_at < NEW.submitted_at) THEN
            RAISE EXCEPTION 'template % v%: approval needs a review of this submission', OLD.key, OLD.version;
        END IF;
    END IF;
    RETURN NEW;
END
$$;
CREATE TRIGGER message_templates_guard BEFORE UPDATE ON message_templates
    FOR EACH ROW EXECUTE FUNCTION message_templates_guard();

-- ---------------------------------------------------------------- bulk sends
-- One row per "doctor is running late" notice to a doctor's session. Used for the rate limit
-- and for the counts in the audit log.
CREATE TABLE message_batches (
    id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    kind              text NOT NULL CHECK (kind IN ('doctor_delay')),
    doctor_id         uuid NOT NULL REFERENCES doctors (id),
    session_day       date NOT NULL,
    session_start     time NOT NULL,
    session_end       time NOT NULL,
    delay_minutes     smallint NOT NULL CHECK (delay_minutes BETWEEN 5 AND 240),
    sent_by_staff_id  uuid NOT NULL REFERENCES staff_users (id),
    recipients        smallint NOT NULL,
    sent              smallint NOT NULL,
    not_reached       smallint NOT NULL,
    failed            smallint NOT NULL,
    created_at        timestamptz NOT NULL DEFAULT now(),
    CHECK (session_end > session_start)
);
CREATE INDEX message_batches_by_session ON message_batches (doctor_id, session_day, session_start, created_at DESC);

ALTER TABLE messages
    ADD COLUMN sent_by_staff_id uuid REFERENCES staff_users (id),  -- set on messages staff sent by hand
    ADD COLUMN batch_id         uuid REFERENCES message_batches (id);
CREATE INDEX messages_by_batch ON messages (batch_id) WHERE batch_id IS NOT NULL;

-- ---------------------------------------------------------------- post-visit follow-up
ALTER TABLE scheduled_jobs DROP CONSTRAINT scheduled_jobs_kind_check;
ALTER TABLE scheduled_jobs ADD CONSTRAINT scheduled_jobs_kind_check
    CHECK (kind IN ('booking_confirmation', 'send_reminder', 'fallback_check', 'fetch_recording', 'voice_reminder',
                    'post_visit_follow_up'));
