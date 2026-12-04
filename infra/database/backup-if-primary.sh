#!/bin/bash
# Nightly backup on whichever node is the primary right now: a full backup on Sundays,
# a differential (changes since the last full) on other nights.
set -euo pipefail
if curl -sf -o /dev/null http://127.0.0.1:8008/primary; then
  if [ "$(date -u +%u)" = "7" ]; then type=full; else type=diff; fi
  pgbackrest --stanza=main --type="$type" backup
else
  echo "not the primary; skipping backup"
fi
