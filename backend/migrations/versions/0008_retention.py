"""Retention: calls whose recording was deleted after the retention period, and age indexes.

Revision ID: 0008
Revises: 0007
"""

from pathlib import Path

from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None

SQL_FILE = Path(__file__).resolve().parent.parent / "sql" / "0008_retention.sql"


def upgrade() -> None:
    op.get_bind().connection.driver_connection.execute(SQL_FILE.read_text(encoding="utf-8"))


def downgrade() -> None:
    op.get_bind().connection.driver_connection.execute(
        """
        DROP INDEX IF EXISTS webhook_events_received;
        DROP INDEX IF EXISTS otp_challenges_created;
        -- The audio is gone either way; before this migration such a call simply had none.
        UPDATE calls SET recording_status = 'none' WHERE recording_status = 'expired';
        ALTER TABLE calls DROP CONSTRAINT calls_recording_status_check;
        ALTER TABLE calls ADD CONSTRAINT calls_recording_status_check
            CHECK (recording_status IN ('none', 'pending', 'stored', 'failed'));
        """
    )
