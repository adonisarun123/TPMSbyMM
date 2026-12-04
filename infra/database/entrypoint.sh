#!/bin/bash
# Writes the pgBackRest settings from the environment, then hands over to Patroni.
set -euo pipefail

# On AWS backups go to S3. PGBACKREST_REPO_TYPE=posix (a shared folder) is for the local cluster test.
if [ "${PGBACKREST_REPO_TYPE:-s3}" = "posix" ]; then
  REPO="repo1-type=posix
repo1-path=/var/lib/pgbackrest"
else
  REPO="repo1-type=s3
repo1-path=/pgbackrest
repo1-s3-bucket=${BACKUP_BUCKET}
repo1-s3-region=${AWS_REGION}
repo1-s3-endpoint=s3.${AWS_REGION}.amazonaws.com
repo1-s3-key-type=auto"
fi

cat > /etc/pgbackrest/pgbackrest.conf <<CONF
[global]
${REPO}
# Keep everything needed to restore to any moment in the last 35 days.
repo1-retention-full-type=time
repo1-retention-full=35
process-max=2
archive-async=y
spool-path=/var/spool/pgbackrest
log-level-console=info
start-fast=y

[main]
pg1-path=/var/lib/postgresql/data/pgdata
pg1-socket-path=/var/run/postgresql
CONF

exec patroni /etc/patroni/base.yml
