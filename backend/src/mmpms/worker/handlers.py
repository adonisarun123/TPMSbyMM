"""What the worker does with each queue message."""

import logging
from datetime import timedelta
from typing import Any

from sqlalchemy import select

from mmpms import timeutil
from mmpms.db import session_scope
from mmpms.infra import get_audit_store
from mmpms.models import WebhookEvent
from mmpms.services import audit_export, messaging, reminders

log = logging.getLogger(__name__)
SWEEP_AFTER = timedelta(minutes=2)


def sweep_unprocessed_webhooks(limit: int = 100) -> int:
    """Safety net: process stored events whose queue message was lost."""
    with session_scope() as session:
        ids = session.scalars(
            select(WebhookEvent.id)
            .where(WebhookEvent.processed_at.is_(None), WebhookEvent.received_at < timeutil.now() - SWEEP_AFTER)
            .order_by(WebhookEvent.id).limit(limit)
        ).all()
    done = 0
    for event_id in ids:
        try:
            messaging.process_event(event_id)
            done += 1
        except Exception:  # noqa: BLE001 - the error is saved on the event
            log.warning("webhook event %s still failing; the next sweep retries it", event_id)
            continue
    return done


def dispatch(body: dict[str, Any]) -> None:
    kind = body.get("type")
    if kind == "tick":
        ran = reminders.run_due_jobs()
        swept = sweep_unprocessed_webhooks()
        if ran or swept:
            log.info("tick: %s jobs, %s swept webhook events", ran, swept)
    elif kind == "webhook_event":
        messaging.process_event(int(body["id"]))
    elif kind == "audit_export":
        batch = audit_export.export_next_batch(get_audit_store())
        if batch:
            log.info("audit batch %s sealed: %s rows", batch.batch_no, batch.row_count)
    elif kind == "audit_verify":
        report = audit_export.verify_chain(get_audit_store())
        if report.ok:
            log.info("audit chain verified: %s batches", report.batches_checked)
        else:
            # CloudWatch has a metric filter and alarm on this exact phrase.
            for problem in report.problems:
                log.error("AUDIT_CHAIN_PROBLEM %s", problem)
    else:
        log.warning("ignoring unknown queue message type %r", kind)
