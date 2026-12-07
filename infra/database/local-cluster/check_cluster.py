"""Failover and permissions check for the local database cluster.

Run from backend/ with its virtual environment:
    .venv/Scripts/python ../infra/database/local-cluster/check_cluster.py
It uses the same two-server connection string the app uses on AWS.
"""

import os
import subprocess
import sys
import tempfile
import time
import uuid

import psycopg

COMPOSE = ["docker", "compose", "-f", os.path.join(os.path.dirname(__file__), "docker-compose.yml")]


def node_certificate(node: str) -> str:
    return subprocess.run(COMPOSE + ["exec", "-T", node, "cat", "/var/lib/postgresql/data/tls/server.crt"],
                          capture_output=True, text=True).stdout


def ca_file(name: str, pem: str) -> str:
    path = os.path.join(tempfile.gettempdir(), name)
    with open(path, "w", encoding="ascii") as f:
        f.write(pem)
    return path.replace(os.sep, "/")  # libpq reads backslashes in a connection string as escapes


# Each local node makes its own self-signed certificate, so the app trusts both (on AWS: one CA).
CA_BUNDLE = node_certificate("pg0") + node_certificate("pg1")
CA_FILE = ca_file("mmpms-local-cluster-ca.pem", CA_BUNDLE)
HOSTS = "host=localhost,localhost port=5441,5442"
APP = (f"{HOSTS} dbname=mmpms user=mmpms_app password=local-app target_session_attrs=read-write connect_timeout=3 "
       f"sslmode=verify-full sslrootcert={CA_FILE}")
OWNER_URL = ("postgresql+psycopg://mmpms_owner:local-owner@/mmpms?host=localhost:5441&host=localhost:5442"
             "&target_session_attrs=read-write&sslmode=verify-full")
APP_URL = OWNER_URL.replace("mmpms_owner:local-owner", "mmpms_app:local-app")
results: list[tuple[bool, str]] = []


def check(ok: bool, text: str) -> None:
    results.append((ok, text))
    print(("PASS " if ok else "FAIL ") + text, flush=True)


def leader() -> str:
    out = subprocess.run(COMPOSE + ["exec", "-T", "pg1", "patronictl", "-c", "/etc/patroni/base.yml", "list",
                                    "-f", "json"], capture_output=True, text=True).stdout
    import json
    for member in json.loads(out or "[]"):
        if member.get("Role") == "Leader" and member.get("State") == "running":
            return member["Member"]
    return ""


def run(cmd: list[str], env_url: str) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ, MMPMS_DATABASE_URL=env_url, MMPMS_DATABASE_CA_CERT=CA_BUNDLE)
    return subprocess.run(cmd, capture_output=True, text=True, env=env)


# 0. TLS: the app's connections are encrypted and check the server's certificate; nothing else gets in.
check("BEGIN CERTIFICATE" in CA_BUNDLE, "each node has a TLS certificate")
with psycopg.connect(APP, autocommit=True) as conn:
    tls = conn.execute("SELECT ssl, version FROM pg_stat_ssl WHERE pid = pg_backend_pid()").fetchone()
check(bool(tls and tls[0]), f"the app's connection is TLS ({tls[1] if tls else 'none'}), certificate verified")
for dsn, label in [
    (f"{HOSTS} dbname=mmpms user=mmpms_app password=local-app sslmode=disable connect_timeout=3",
     "an unencrypted connection is refused"),
    ("host=localhost port=5442 dbname=mmpms user=mmpms_app password=local-app connect_timeout=3 "
     f"sslmode=verify-full sslrootcert={ca_file('mmpms-pg0-only.pem', node_certificate('pg0'))}",
     "a server whose certificate the app doesn't trust is refused"),
]:
    try:
        psycopg.connect(dsn).close()
        check(False, label)
    except psycopg.OperationalError as exc:
        reason = str(exc)
        check("no encryption" in reason or "certificate verify failed" in reason, label)


# 1. Schema and seed data, as the owner and the app role respectively.
migrate = run([sys.executable, "-m", "alembic", "upgrade", "head"], OWNER_URL)
check(migrate.returncode == 0, "migrations run as mmpms_owner through the two-server URL")
if migrate.returncode:
    print(migrate.stderr[-2000:])
seed = run([sys.executable, "-m", "mmpms.seed"], APP_URL)
check(seed.returncode == 0, "seed data written as mmpms_app")
if seed.returncode:
    print(seed.stderr[-2000:])

# 2. The app role can't tamper with the audit log or the schema.
with psycopg.connect(APP, autocommit=True) as conn:
    conn.execute("INSERT INTO audit_logs (actor_type, action) VALUES ('system', 'cluster.check')")
    for statement, label in [
        ("UPDATE audit_logs SET action = 'x'", "update the audit log"),
        ("DELETE FROM consent_events", "delete consent history"),
        ("DROP TRIGGER audit_logs_append_only ON audit_logs", "drop the append-only trigger"),
        ("CREATE TABLE sneaky (id int)", "create tables"),
    ]:
        try:
            conn.execute(statement)
            check(False, f"mmpms_app cannot {label}")
        except psycopg.Error as exc:
            check("permission denied" in str(exc) or "must be owner" in str(exc), f"mmpms_app cannot {label}")

# 3. Failover: write a marker, stop the leader, then write again through the same URL.
marker = str(uuid.uuid4())
with psycopg.connect(APP, autocommit=True) as conn:
    conn.execute("INSERT INTO audit_logs (actor_type, action, entity_id) VALUES ('system', 'failover.before', %s)",
                 (marker,))
old_leader = leader()
check(old_leader in ("pg0", "pg1"), f"cluster has a leader ({old_leader})")
started = time.monotonic()
subprocess.run(COMPOSE + ["stop", old_leader], capture_output=True)

recovered = None
while time.monotonic() - started < 120:
    try:
        with psycopg.connect(APP, autocommit=True) as conn:
            conn.execute("INSERT INTO audit_logs (actor_type, action) VALUES ('system', 'failover.after')")
            found = conn.execute("SELECT count(*) FROM audit_logs WHERE entity_id = %s", (marker,)).fetchone()[0]
            recovered = time.monotonic() - started
            break
    except psycopg.Error:
        time.sleep(1)
check(recovered is not None, f"writes resume after the leader stops ({recovered:.0f} s)" if recovered else
      "writes resume after the leader stops")
check(recovered is not None and found == 1, "the row committed before the failover is still there")

# 4. The old leader rejoins as a replica.
subprocess.run(COMPOSE + ["start", old_leader], capture_output=True)
rejoined = False
for _ in range(40):
    time.sleep(3)
    out = subprocess.run(COMPOSE + ["exec", "-T", "pg1" if old_leader == "pg0" else "pg0", "patronictl", "-c",
                                    "/etc/patroni/base.yml", "list"], capture_output=True, text=True).stdout
    if any(old_leader in line and ("Standby" in line or "Replica" in line) and "streaming" in line
           for line in out.splitlines()):
        rejoined = True
        break
check(rejoined, f"{old_leader} rejoins as a replica")

# 5. Replication between the nodes is encrypted too.
streams = subprocess.run(COMPOSE + ["exec", "-T", "pg1" if old_leader == "pg0" else "pg0", "psql", "-U", "postgres",
                                    "-tAc", "SELECT count(*) FILTER (WHERE s.ssl) || '/' || count(*) "
                                    "FROM pg_stat_replication r JOIN pg_stat_ssl s USING (pid)"],
                         capture_output=True, text=True).stdout.strip()
check(streams == "1/1", f"replication to the replica is TLS ({streams} streams encrypted)")

# 6. Backups and WAL archive exist.
new_leader = "pg1" if old_leader == "pg0" else "pg0"
info = subprocess.run(COMPOSE + ["exec", "-T", new_leader, "pgbackrest", "--stanza=main", "info"],
                      capture_output=True, text=True).stdout
check("full backup" in info and "wal archive min/max" in info, "pgBackRest has a full backup and archived WAL")

print()
failed = [t for ok, t in results if not ok]
print(f"{len(results) - len(failed)}/{len(results)} checks passed")
sys.exit(1 if failed else 0)
