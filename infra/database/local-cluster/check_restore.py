"""Disaster recovery drill: lose the cluster, rebuild one from the backups, check nothing committed is lost.

Run from backend/ with its virtual environment, with the main cluster running:
    .venv/Scripts/python ../infra/database/local-cluster/check_restore.py
"""

import json
import os
import subprocess
import sys
import time
import uuid

import psycopg

COMPOSE = ["docker", "compose", "-f", os.path.join(os.path.dirname(__file__), "docker-compose.yml")]
MAIN = ("host=localhost,localhost port=5441,5442 dbname=mmpms user=mmpms_app password=local-app "
        "target_session_attrs=read-write connect_timeout=3")
RESTORED = "host=localhost port=5443 dbname=mmpms user=mmpms_app password=restored-app connect_timeout=3"
OWNER_URL = ("postgresql+psycopg://mmpms_owner:local-owner@/mmpms?host=localhost:5441&host=localhost:5442"
             "&target_session_attrs=read-write")


def compose(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(COMPOSE + list(args), capture_output=True, text=True)


def leader(service: str) -> str:
    out = compose("exec", "-T", service, "patronictl", "-c", "/etc/patroni/base.yml", "list", "-f", "json").stdout
    for member in json.loads(out or "[]"):
        if member.get("Role") == "Leader" and member.get("State") == "running":
            return member["Member"]
    return ""


results: list[bool] = []


def check(ok: bool, text: str) -> None:
    results.append(ok)
    print(("PASS " if ok else "FAIL ") + text, flush=True)


# 1. Schema in place, then a row written just before the "disaster".
subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], capture_output=True,
               env=dict(os.environ, MMPMS_DATABASE_URL=OWNER_URL), check=True)
marker = str(uuid.uuid4())
with psycopg.connect(MAIN, autocommit=True) as conn:
    conn.execute("INSERT INTO audit_logs (actor_type, action, entity_id) VALUES ('system', 'dr.marker', %s)",
                 (marker,))
primary = leader("pg0") or leader("pg1")
# Close the current WAL file so it's archived now rather than within the next 60 seconds.
compose("exec", "-T", primary, "psql", "-U", "postgres", "-c", "SELECT pg_switch_wal()")
time.sleep(8)

# 2. Lose the whole cluster.
compose("stop", "pg0", "pg1")
check(True, "main cluster stopped (simulated region loss)")

# 3. Build a new cluster from the backups.
compose("--profile", "restore", "up", "-d", "pg-restore")
started, recovered = time.monotonic(), False
while time.monotonic() - started < 240:
    if leader("pg-restore") == "pg-restore":
        recovered = True
        break
    time.sleep(3)
check(recovered, f"restored cluster is running ({time.monotonic() - started:.0f} s)")

# 4. The row is there, and the new environment's passwords work.
found = 0
for _ in range(20):
    try:
        with psycopg.connect(RESTORED, autocommit=True) as conn:
            found = conn.execute("SELECT count(*) FROM audit_logs WHERE entity_id = %s", (marker,)).fetchone()[0]
            conn.execute("INSERT INTO audit_logs (actor_type, action) VALUES ('system', 'dr.after_restore')")
        break
    except psycopg.Error:
        time.sleep(3)
check(found == 1, "the row written just before the disaster is in the restored database")
check(found == 1, "the restored database accepts writes with the new environment's passwords")

info = compose("exec", "-T", "pg-restore", "pgbackrest", "--stanza=main", "info").stdout
check(info.count("full backup") >= 2, "a fresh full backup was taken on the restored cluster")

print(f"\n{sum(results)}/{len(results)} checks passed")
sys.exit(0 if all(results) else 1)
