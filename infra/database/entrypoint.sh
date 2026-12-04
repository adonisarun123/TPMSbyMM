#!/bin/bash
# Writes the pgBackRest settings from the environment, then hands over to Patroni.
set -euo pipefail

cat > /etc/pgbackrest/pgbackrest.conf <<CONF
[global]
repo1-type=s3
repo1-path=/pgbackrest
repo1-s3-bucket=${BACKUP_BUCKET}
repo1-s3-region=${AWS_REGION}
repo1-s3-endpoint=s3.${AWS_REGION}.amazonaws.com
repo1-s3-key-type=auto
repo1-retention-full=7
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
