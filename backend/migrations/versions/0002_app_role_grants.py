"""Least-privilege grants for the runtime database role.

The api and worker connect as mmpms_app, which can read and write data but can't change the
schema, and can only add to (never change or delete) the audit log, consent history and audit
exports. Migrations run as mmpms_owner. Both roles are created when the database cluster is
first set up (infra/database/post-bootstrap.sh). Where the role doesn't exist, such as local
development and tests, this migration does nothing.

Revision ID: 0002
Revises: 0001
"""

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

GRANTS = """
DO $grant$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'mmpms_app') THEN
        GRANT USAGE ON SCHEMA public TO mmpms_app;
        GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO mmpms_app;
        REVOKE UPDATE, DELETE, TRUNCATE ON audit_logs, consent_events, audit_exports FROM mmpms_app;
        GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO mmpms_app;
        -- Tables added by later migrations get the same access automatically.
        ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO mmpms_app;
        ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT USAGE, SELECT ON SEQUENCES TO mmpms_app;
    END IF;
END
$grant$;
"""


def upgrade() -> None:
    op.get_bind().connection.driver_connection.execute(GRANTS)


def downgrade() -> None:
    op.get_bind().connection.driver_connection.execute(
        """
        DO $revoke$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'mmpms_app') THEN
                REVOKE ALL ON ALL TABLES IN SCHEMA public FROM mmpms_app;
                REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM mmpms_app;
            END IF;
        END
        $revoke$;
        """
    )
