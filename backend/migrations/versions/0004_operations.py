"""Phase 3: reminder calls, admin, front desk outcomes, patient merge and sign-in tracking.

Revision ID: 0004
Revises: 0003
"""

from pathlib import Path

from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

SQL_FILE = Path(__file__).resolve().parent.parent / "sql" / "0004_operations.sql"


def upgrade() -> None:
    op.get_bind().connection.driver_connection.execute(SQL_FILE.read_text(encoding="utf-8"))


def downgrade() -> None:
    op.get_bind().connection.driver_connection.execute(
        """
        ALTER TABLE appointments DROP COLUMN IF EXISTS attended_at,
            DROP COLUMN IF EXISTS status_changed_by_staff_id;
        DELETE FROM scheduled_jobs WHERE kind = 'voice_reminder';
        ALTER TABLE scheduled_jobs DROP CONSTRAINT scheduled_jobs_kind_check;
        ALTER TABLE scheduled_jobs ADD CONSTRAINT scheduled_jobs_kind_check
            CHECK (kind IN ('booking_confirmation', 'send_reminder', 'fallback_check', 'fetch_recording'));
        DROP INDEX IF EXISTS calls_by_appointment;
        ALTER TABLE calls DROP COLUMN IF EXISTS purpose, DROP COLUMN IF EXISTS appointment_id,
            DROP COLUMN IF EXISTS keypress, DROP COLUMN IF EXISTS attempt;
        ALTER TABLE patients DROP CONSTRAINT IF EXISTS patients_not_merged_into_self,
            DROP COLUMN IF EXISTS merged_into_id, DROP COLUMN IF EXISTS merged_at;
        ALTER TABLE staff_users DROP COLUMN IF EXISTS last_auth_time;
        """
    )
