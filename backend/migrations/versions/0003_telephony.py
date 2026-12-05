"""Phase 2: calls, recordings, staff phones and break-glass grants.

Revision ID: 0003
Revises: 0002
"""

from pathlib import Path

from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

SQL_FILE = Path(__file__).resolve().parent.parent / "sql" / "0003_telephony.sql"


def upgrade() -> None:
    op.get_bind().connection.driver_connection.execute(SQL_FILE.read_text(encoding="utf-8"))
    # New tables get the runtime role's access (default privileges cover tables made by the owner;
    # this also covers environments where the owner is a different role).
    op.get_bind().connection.driver_connection.execute(
        """
        DO $grant$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'mmpms_app') THEN
                GRANT SELECT, INSERT, UPDATE ON calls, access_grants TO mmpms_app;
            END IF;
        END
        $grant$;
        """
    )


def downgrade() -> None:
    op.get_bind().connection.driver_connection.execute(
        """
        DROP TABLE IF EXISTS access_grants;
        DROP FUNCTION IF EXISTS access_grants_review_only();
        ALTER TABLE scheduled_jobs DROP COLUMN IF EXISTS call_id;
        DROP TABLE IF EXISTS calls;
        ALTER TABLE staff_users DROP COLUMN IF EXISTS phone, DROP COLUMN IF EXISTS telephony_agent_id,
            DROP COLUMN IF EXISTS department_id;
        -- Rows of the kinds this phase added can't stay once its checks are restored.
        DELETE FROM scheduled_jobs WHERE kind NOT IN ('booking_confirmation', 'send_reminder', 'fallback_check');
        ALTER TABLE scheduled_jobs DROP CONSTRAINT scheduled_jobs_kind_check;
        ALTER TABLE scheduled_jobs ADD CONSTRAINT scheduled_jobs_kind_check
            CHECK (kind IN ('booking_confirmation', 'send_reminder', 'fallback_check'));
        DELETE FROM call_tasks WHERE reason NOT IN ('reminder_unreached', 'reschedule_request');
        ALTER TABLE call_tasks DROP CONSTRAINT call_tasks_reason_check;
        ALTER TABLE call_tasks ADD CONSTRAINT call_tasks_reason_check
            CHECK (reason IN ('reminder_unreached', 'reschedule_request'));
        """
    )
