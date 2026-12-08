#!/bin/bash
# Nightly backup on whichever node is the primary right now: a full backup on Sundays,
# a differential (changes since the last full) on other nights.
#
# The result goes into the container's own log (PID 1's output), which Docker ships to CloudWatch:
# BACKUP_OK and BACKUP_FAILED drive the alarms (a failure at once; no BACKUP_OK for 26 hours).
set -uo pipefail

report() {
  echo "$1"
  echo "$1" > /proc/1/fd/1 2>/dev/null || true
}

if curl -sf -o /dev/null http://127.0.0.1:8008/primary; then
  if [ "$(date -u +%u)" = "7" ]; then type=full; else type=diff; fi
  if pgbackrest --stanza=main --type="$type" backup; then
    report "BACKUP_OK type=$type node=$(hostname)"
  else
    report "BACKUP_FAILED type=$type node=$(hostname)"
    exit 1
  fi
else
  echo "not the primary; skipping backup"
fi
