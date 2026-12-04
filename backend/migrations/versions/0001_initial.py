"""Phase 1 schema.

Revision ID: 0001
Revises:
"""

from pathlib import Path

from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

SQL_FILE = Path(__file__).resolve().parent.parent / "sql" / "0001_initial.sql"


def upgrade() -> None:
    # Run through the driver directly: the file holds several statements and a
    # function body, which SQLAlchemy's text() parsing would get in the way of.
    op.get_bind().connection.driver_connection.execute(SQL_FILE.read_text(encoding="utf-8"))


def downgrade() -> None:
    op.get_bind().connection.driver_connection.execute(
        """
        DROP TABLE IF EXISTS audit_exports, audit_logs, webhook_events, call_tasks, scheduled_jobs,
            messages, message_templates, otp_challenges, consent_events, appointments,
            patient_contacts, contact_points, patients, staff_users, doctor_schedules, doctors,
            departments, branches CASCADE;
        DROP VIEW IF EXISTS current_consents;
        DROP SEQUENCE IF EXISTS patient_mrn_seq;
        DROP FUNCTION IF EXISTS forbid_change();
        """
    )
