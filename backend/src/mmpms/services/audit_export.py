"""Sealing the audit log into locked storage, and checking the seal.

Every 5 minutes the worker takes all audit rows written by transactions older than the oldest
transaction still open (pg_snapshot_xmin). Those transactions have all finished, so the batch is
complete; reading by row ID instead could skip a row from a slow transaction that commits late.

Each batch file is JSON Lines with sorted keys, so the same rows always give the same bytes. Its
SHA-256 covers the previous batch's hash too, so changing or removing any batch breaks the chain.
"""

import hashlib
import json
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from sqlalchemy import text

from mmpms import timeutil
from mmpms.db import session_scope
from mmpms.infra import BlobStore

GENESIS = "0" * 64
LOCK_KEY = 784512  # advisory lock: only one export runs at a time
STALE_AFTER = timedelta(minutes=15)


@dataclass(frozen=True)
class ExportedBatch:
    batch_no: int
    row_count: int
    sha256: str
    key: str


@dataclass(frozen=True)
class VerifyReport:
    batches_checked: int
    problems: list[str]

    @property
    def ok(self) -> bool:
        return not self.problems


def _canonical(rows: list[dict[str, Any]]) -> bytes:
    lines = [json.dumps(row, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str) for row in rows]
    return ("\n".join(lines) + "\n").encode("utf-8")


def chain_hash(prev_sha256: str, body: bytes) -> str:
    return hashlib.sha256(prev_sha256.encode("ascii") + b"\n" + body).hexdigest()


def export_next_batch(store: BlobStore) -> ExportedBatch | None:
    with session_scope() as session:
        if not session.scalar(text("SELECT pg_try_advisory_xact_lock(:k)"), {"k": LOCK_KEY}):
            return None
        horizon = session.scalar(text("SELECT pg_snapshot_xmin(pg_current_snapshot())::text"))
        last = session.execute(text(
            "SELECT batch_no, xid_to::text AS xid_to, sha256 FROM audit_exports ORDER BY batch_no DESC LIMIT 1"
        )).first()
        xid_from = last.xid_to if last else "0"
        prev = last.sha256 if last else GENESIS
        batch_no = (last.batch_no + 1) if last else 1

        result = session.execute(text(
            """
            SELECT id, occurred_at, txid::text AS txid, actor_type, actor_id, action, entity_type, entity_id,
                   patient_id, grant_id, ip, user_agent, details
              FROM audit_logs
             WHERE txid >= CAST(:xid_from AS xid8) AND txid < CAST(:horizon AS xid8)
             ORDER BY txid, id
            """
        ), {"xid_from": xid_from, "horizon": horizon})
        rows = [dict(r._mapping) for r in result]
        if not rows:
            return None

        for row in rows:
            row["occurred_at"] = row["occurred_at"].isoformat()
        body = _canonical(rows)
        digest = chain_hash(prev, body)
        day = timeutil.now().strftime("%Y/%m/%d")
        key = f"audit/{day}/batch-{batch_no:012d}.jsonl"
        # Write the file first. If saving the record below fails, the next run rebuilds the batch.
        version_id = store.put(key, body, "application/x-ndjson")

        session.execute(text(
            """
            INSERT INTO audit_exports (batch_no, xid_from, xid_to, row_count, first_id, last_id,
                                       sha256, prev_sha256, s3_key, s3_version_id, created_at)
            VALUES (:batch_no, CAST(:xid_from AS xid8), CAST(:xid_to AS xid8), :row_count, :first_id, :last_id,
                    :sha256, :prev, :key, :version_id, :created_at)
            """
        ), {
            "batch_no": batch_no, "xid_from": xid_from, "xid_to": horizon, "row_count": len(rows),
            "first_id": min(r["id"] for r in rows), "last_id": max(r["id"] for r in rows),
            "sha256": digest, "prev": prev, "key": key, "version_id": version_id, "created_at": timeutil.now(),
        })
        return ExportedBatch(batch_no, len(rows), digest, key)


SAMPLE_OLDER_BATCHES = 20  # already-verified batches re-read on each check, chosen at random


def verify_chain(store: BlobStore) -> VerifyReport:
    """Check the chain, gaps and export delay, re-reading files only where it matters.

    The chain and gap checks use the database records, so they cover every batch each time. Files
    are re-read from storage for batches added since the last clean check, plus a random sample of
    older ones: Object Lock already stops those from changing, and the sample catches a lock that
    was set up wrongly without downloading the whole archive every day.
    """
    problems: list[str] = []
    with session_scope() as session:
        total, last_no = session.execute(text(
            "SELECT count(*), coalesce(max(batch_no), 0) FROM audit_exports"
        )).one()
        if total != last_no:
            missing = session.scalars(text(
                "SELECT n FROM generate_series(1, :last) AS n "
                "WHERE NOT EXISTS (SELECT 1 FROM audit_exports WHERE batch_no = n) ORDER BY n LIMIT 20"
            ), {"last": last_no}).all()
            problems.extend(f"batch {n} is missing" for n in missing)
        broken = session.scalars(text(
            """
            SELECT batch_no FROM (
                SELECT batch_no, prev_sha256, lag(sha256) OVER (ORDER BY batch_no) AS before
                  FROM audit_exports) AS chain
             WHERE prev_sha256 <> coalesce(before, :genesis)
             ORDER BY batch_no
            """
        ), {"genesis": GENESIS}).all()
        problems.extend(f"batch {n} does not follow the previous batch" for n in broken)

        checkpoint = session.execute(text(
            "SELECT last_batch_no, last_sha256 FROM audit_verify_state WHERE id = 1"
        )).first()
        verified_to = checkpoint.last_batch_no if checkpoint else 0
        if checkpoint:
            sealed = session.scalar(text("SELECT sha256 FROM audit_exports WHERE batch_no = :n"),
                                    {"n": checkpoint.last_batch_no})
            if sealed != checkpoint.last_sha256:
                problems.append(f"batch {checkpoint.last_batch_no} no longer matches the last clean check")

        columns = "SELECT batch_no, sha256, prev_sha256, s3_key, s3_version_id FROM audit_exports"
        to_read = session.execute(text(
            f"({columns} WHERE batch_no > :after) "  # noqa: S608 - fixed text, values are bound
            f"UNION ALL ({columns} WHERE batch_no <= :after ORDER BY random() LIMIT :sample) "
            "ORDER BY batch_no"
        ), {"after": verified_to, "sample": SAMPLE_OLDER_BATCHES}).all()
        for batch in to_read:
            try:
                body = store.get(batch.s3_key, batch.s3_version_id)
            except Exception:  # noqa: BLE001
                problems.append(f"batch {batch.batch_no} file is missing from storage")
            else:
                if chain_hash(batch.prev_sha256, body) != batch.sha256:
                    problems.append(f"batch {batch.batch_no} file does not match its hash")

        newest = to_read[-1] if to_read else None
        if not problems and newest is not None and newest.batch_no > verified_to:
            # Everything up to here is clean: the next check starts after it.
            session.execute(text(
                """
                INSERT INTO audit_verify_state (id, last_batch_no, last_sha256, verified_at)
                VALUES (1, :n, :sha, :at)
                ON CONFLICT (id) DO UPDATE
                   SET last_batch_no = EXCLUDED.last_batch_no, last_sha256 = EXCLUDED.last_sha256,
                       verified_at = EXCLUDED.verified_at
                """
            ), {"n": newest.batch_no, "sha": newest.sha256, "at": timeutil.now()})

        xid_from = session.scalar(text(
            "SELECT xid_to::text FROM audit_exports ORDER BY batch_no DESC LIMIT 1"
        )) or "0"
        waiting = session.scalar(text(
            "SELECT count(*) FROM audit_logs WHERE txid >= CAST(:x AS xid8) AND occurred_at < :cutoff"
        ), {"x": xid_from, "cutoff": timeutil.now() - STALE_AFTER})
        if waiting:
            problems.append(f"{waiting} audit entries are older than 15 minutes and not exported")
    return VerifyReport(len(to_read), problems)
