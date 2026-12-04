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

# Patroni removes PATRONI_* variables from the environment of the scripts it runs, so keep copies
# for post-bootstrap.sh (it resets passwords after a restore).
export MMPMS_SUPERUSER_PASSWORD="${PATRONI_SUPERUSER_PASSWORD:-}"
export MMPMS_REPLICATION_PASSWORD="${PATRONI_REPLICATION_PASSWORD:-}"

CONFIG=/etc/patroni/base.yml
if [ "${RESTORE_FROM_BACKUP:-false}" = "true" ]; then
  # Disaster recovery: build the new cluster from the backups instead of an empty database.
  CONFIG=/tmp/patroni.yml
  python3 - <<'PY'
import yaml
with open("/etc/patroni/base.yml") as f:
    config = yaml.safe_load(f)
config["bootstrap"]["method"] = "pgbackrest"
config["bootstrap"]["pgbackrest"] = {
    "command": "/usr/local/bin/restore-from-backup.sh",
    "keep_existing_recovery_conf": True,
    "no_params": True,
}
with open("/tmp/patroni.yml", "w") as f:
    yaml.safe_dump(config, f)
PY
fi

exec patroni "$CONFIG"
