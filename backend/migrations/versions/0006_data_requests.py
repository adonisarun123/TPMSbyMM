"""Phase 4: data-principal requests (access, correction, erasure) and grievances.

Revision ID: 0006
Revises: 0005
"""

from pathlib import Path

from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None

SQL_FILE = Path(__file__).resolve().parent.parent / "sql" / "0006_data_requests.sql"


def upgrade() -> None:
    op.get_bind().connection.driver_connection.execute(SQL_FILE.read_text(encoding="utf-8"))
    # Tables get mmpms_app's access through the default privileges set in 0002; said again here
    # so a database whose defaults were changed by hand still works.
    op.get_bind().connection.driver_connection.execute(
        """
        DO $grant$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'mmpms_app') THEN
                GRANT SELECT, INSERT, UPDATE ON data_requests TO mmpms_app;
                GRANT USAGE, SELECT ON SEQUENCE data_request_ref_seq TO mmpms_app;
            END IF;
        END
        $grant$;
        """
    )


def downgrade() -> None:
    op.get_bind().connection.driver_connection.execute(
        "DROP TABLE IF EXISTS data_requests; DROP SEQUENCE IF EXISTS data_request_ref_seq;"
    )
