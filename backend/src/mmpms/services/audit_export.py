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


def verify_chain(store: BlobStore) -> VerifyReport:
    """Recompute every batch from storage and check the chain, gaps and export delay."""
    problems: list[str] = []
    with session_scope() as session:
        batches = session.execute(text(
            "SELECT batch_no, xid_to::text AS xid_to, sha256, prev_sha256, s3_key, s3_version_id "
            "FROM audit_exports ORDER BY batch_no"
        )).all()
        prev, expected_no = GENESIS, 1
        for batch in batches:
            if batch.batch_no != expected_no:
                problems.append(f"batch {expected_no} is missing")
            if batch.prev_sha256 != prev:
                problems.append(f"batch {batch.batch_no} does not follow the previous batch")
            try:
                body = store.get(batch.s3_key, batch.s3_version_id)
            except Exception:  # noqa: BLE001
                problems.append(f"batch {batch.batch_no} file is missing from storage")
            else:
                if chain_hash(batch.prev_sha256, body) != batch.sha256:
                    problems.append(f"batch {batch.batch_no} file does not match its hash")
            prev, expected_no = batch.sha256, batch.batch_no + 1

        xid_from = batches[-1].xid_to if batches else "0"
        waiting = session.scalar(text(
            "SELECT count(*) FROM audit_logs WHERE txid >= CAST(:x AS xid8) AND occurred_at < :cutoff"
        ), {"x": xid_from, "cutoff": timeutil.now() - STALE_AFTER})
        if waiting:
            problems.append(f"{waiting} audit entries are older than 15 minutes and not exported")
    return VerifyReport(len(batches), problems)
