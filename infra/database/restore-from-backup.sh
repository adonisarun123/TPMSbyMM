#!/bin/bash
# Disaster recovery bootstrap: restore the newest backup and replay all archived WAL.
# PostgreSQL then promotes itself at the end of the archive, and Patroni takes over.
set -euo pipefail
pgbackrest --stanza=main restore
