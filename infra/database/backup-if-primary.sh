#!/bin/bash
# Nightly full backup, taken only on whichever node is the primary right now.
set -euo pipefail
if curl -sf -o /dev/null http://127.0.0.1:8008/primary; then
  pgbackrest --stanza=main --type=full backup
else
  echo "not the primary; skipping backup"
fi
