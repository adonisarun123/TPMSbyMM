"""Review fixes: audit check checkpoint, webhook retry counter.

Revision ID: 0005
Revises: 0004
"""

from pathlib import Path

from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None

SQL_FILE = Path(__file__).resolve().parent.parent / "sql" / "0005_review_fixes.sql"


def upgrade() -> None:
    op.get_bind().connection.driver_connection.execute(SQL_FILE.read_text(encoding="utf-8"))
    op.get_bind().connection.driver_connection.execute(
        """
        DO $grant$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'mmpms_app') THEN
                GRANT SELECT, INSERT, UPDATE ON audit_verify_state TO mmpms_app;
            END IF;
        END
        $grant$;
        """
    )


def downgrade() -> None:
    op.get_bind().connection.driver_connection.execute(
        """
        DROP TABLE IF EXISTS audit_verify_state;
        ALTER TABLE webhook_events DROP COLUMN IF EXISTS attempts;
        """
    )
