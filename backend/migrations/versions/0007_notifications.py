"""Phase 4: template maker-checker, manual and bulk sends, post-visit follow-up.

Revision ID: 0007
Revises: 0006
"""

from pathlib import Path

from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None

SQL_FILE = Path(__file__).resolve().parent.parent / "sql" / "0007_notifications.sql"


def upgrade() -> None:
    op.get_bind().connection.driver_connection.execute(SQL_FILE.read_text(encoding="utf-8"))
    op.get_bind().connection.driver_connection.execute(
        """
        DO $grant$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'mmpms_app') THEN
                GRANT SELECT, INSERT, UPDATE ON message_batches TO mmpms_app;
            END IF;
        END
        $grant$;
        """
    )


def downgrade() -> None:
    op.get_bind().connection.driver_connection.execute(
        """
        DELETE FROM scheduled_jobs WHERE kind = 'post_visit_follow_up';
        ALTER TABLE scheduled_jobs DROP CONSTRAINT scheduled_jobs_kind_check;
        ALTER TABLE scheduled_jobs ADD CONSTRAINT scheduled_jobs_kind_check
            CHECK (kind IN ('booking_confirmation', 'send_reminder', 'fallback_check', 'fetch_recording',
                            'voice_reminder'));

        ALTER TABLE messages DROP COLUMN IF EXISTS batch_id, DROP COLUMN IF EXISTS sent_by_staff_id;
        DROP TABLE IF EXISTS message_batches;

        DROP TRIGGER IF EXISTS message_templates_guard ON message_templates;
        DROP FUNCTION IF EXISTS message_templates_guard();
        ALTER TABLE message_templates ADD COLUMN is_active boolean NOT NULL DEFAULT true;
        UPDATE message_templates SET is_active = (status = 'active');
        -- Versions that are not in use keep their rows (messages point at them) under a unique key.
        UPDATE message_templates SET key = key || '__v' || version WHERE status <> 'active';
        UPDATE message_templates SET provider_template_id = 'none' WHERE provider_template_id IS NULL;
        DROP INDEX IF EXISTS message_templates_one_active;
        DROP INDEX IF EXISTS message_templates_one_in_progress;
        ALTER TABLE message_templates
            DROP CONSTRAINT message_templates_version_key,
            DROP CONSTRAINT message_templates_active_has_provider_id,
            DROP CONSTRAINT message_templates_checker_is_not_maker,
            ALTER COLUMN provider_template_id SET NOT NULL,
            DROP COLUMN version, DROP COLUMN status, DROP COLUMN purpose, DROP COLUMN category,
            DROP COLUMN send_roles, DROP COLUMN description, DROP COLUMN drafted_by_staff_id,
            DROP COLUMN submitted_at, DROP COLUMN reviewed_by_staff_id, DROP COLUMN reviewed_at,
            DROP COLUMN review_note, DROP COLUMN activated_at, DROP COLUMN retired_at, DROP COLUMN created_at,
            DROP COLUMN updated_at;
        ALTER TABLE message_templates ADD CONSTRAINT message_templates_key_channel_language_key
            UNIQUE (key, channel, language);

        -- Consent history can't be deleted, so follow-up consents already given stay; the restored
        -- check applies to new rows only.
        ALTER TABLE consent_events DROP CONSTRAINT consent_events_purpose_check;
        ALTER TABLE consent_events ADD CONSTRAINT consent_events_purpose_check
            CHECK (purpose IN ('appointment_reminders', 'service_updates', 'marketing')) NOT VALID;
        """
    )
