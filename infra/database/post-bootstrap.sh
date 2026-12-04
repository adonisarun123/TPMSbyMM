#!/bin/bash
# Runs once, on the first primary, right after the cluster is created.
#   mmpms_owner: owns the schema; used only by the migrate task
#   mmpms_app:   used by the api and worker; can't change the schema or the append-only tables
set -euo pipefail

if [ "${RESTORE_FROM_BACKUP:-false}" = "true" ]; then
  # The roles and data came back with the backup. Give them this environment's passwords,
  # then start a fresh backup chain on the new timeline.
  psql -v ON_ERROR_STOP=1 -U postgres -d postgres <<SQL
ALTER ROLE postgres PASSWORD '${MMPMS_SUPERUSER_PASSWORD}';
ALTER ROLE replicator PASSWORD '${MMPMS_REPLICATION_PASSWORD}';
ALTER ROLE mmpms_owner PASSWORD '${MMPMS_OWNER_PASSWORD}';
ALTER ROLE mmpms_app PASSWORD '${MMPMS_APP_PASSWORD}';
SQL
  pgbackrest --stanza=main --type=full backup
  exit 0
fi

psql -v ON_ERROR_STOP=1 -U postgres -d postgres <<SQL
CREATE ROLE mmpms_owner LOGIN PASSWORD '${MMPMS_OWNER_PASSWORD}';
CREATE ROLE mmpms_app LOGIN PASSWORD '${MMPMS_APP_PASSWORD}';
CREATE DATABASE mmpms OWNER mmpms_owner;
REVOKE ALL ON DATABASE mmpms FROM PUBLIC;
GRANT CONNECT ON DATABASE mmpms TO mmpms_owner, mmpms_app;
SQL

psql -v ON_ERROR_STOP=1 -U postgres -d mmpms <<SQL
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT USAGE, CREATE ON SCHEMA public TO mmpms_owner;
GRANT USAGE ON SCHEMA public TO mmpms_app;
SQL

pgbackrest --stanza=main stanza-create
pgbackrest --stanza=main --type=full backup
