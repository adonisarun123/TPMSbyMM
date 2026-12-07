"""What the worker does with each queue message."""

import logging
import uuid
from datetime import timedelta
from typing import Any

from sqlalchemy import select

from mmpms import timeutil
from mmpms.db import session_scope
from mmpms.infra import get_audit_store
from mmpms.models import StaffUser, WebhookEvent
from mmpms.providers.factory import get_telephony
from mmpms.services import audit_export, calls, data_requests, messaging, presence, reminders, retention

log = logging.getLogger(__name__)
SWEEP_AFTER = timedelta(minutes=2)


def sweep_unprocessed_webhooks(limit: int = 100) -> int:
    """Safety net: process stored events whose queue message was lost."""
    with session_scope() as session:
        ids = session.scalars(
            select(WebhookEvent.id)
            .where(WebhookEvent.processed_at.is_(None), WebhookEvent.received_at < timeutil.now() - SWEEP_AFTER,
                   WebhookEvent.attempts < messaging.MAX_EVENT_ATTEMPTS)
            .order_by(WebhookEvent.id).limit(limit)
        ).all()
    done = 0
    for event_id in ids:
        try:
            messaging.process_event(event_id)
            done += 1
        except Exception:  # noqa: BLE001 - the error is saved on the event
            log.warning("webhook event %s still failing", event_id)
            continue
    return done


def dispatch(body: dict[str, Any]) -> None:
    kind = body.get("type")
    if kind == "tick":
        ran = reminders.run_due_jobs()
        swept = sweep_unprocessed_webhooks()
        try:
            agents = presence.sweep()
            with session_scope() as session:
                agents.update(calls.reconcile_stale(session))
        except Exception:  # noqa: BLE001 - a Valkey outage must not stop reminders
            log.exception("presence sweep failed")
            agents = {}
        if ran or swept or any(agents.get(k) for k in ("offline", "wrapped", "stale_calls", "freed_agents")):
            log.info("tick: %s jobs, %s swept webhook events, presence %s", ran, swept, agents)
    elif kind == "agent_availability":
        staff_id = uuid.UUID(body["staff_id"])
        # One update per agent at a time, each reading the agent's status inside the lock: two workers
        # handling a quick on-then-off can't finish in the wrong order, as the last to run reads the
        # latest status. (Exotel gets the status as it is now, not the one in the message.)
        with presence.valkey().lock(f"presence:exotel-lock:{staff_id}", timeout=90, blocking_timeout=60):
            with session_scope() as session:
                staff = session.get(StaffUser, staff_id)
                if staff is None:
                    return
                agent_id, phone, active = staff.telephony_agent_id, staff.phone, staff.is_active
            previous = body.get("previous_agent_id")
            if previous and previous != agent_id:
                # An admin changed the agent's Exotel user: the old one mustn't stay switched on.
                get_telephony().set_agent_available(previous, False)
            if agent_id:
                available = active and presence.get_status(staff_id) == "available"
                get_telephony().set_agent_available(agent_id, available, phone)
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
    elif kind == "retention":
        with session_scope() as session:
            retention.run(session)
    elif kind == "data_requests_due":
        with session_scope() as session:
            late = data_requests.overdue(session)
            for request in late:
                # CloudWatch alarms on this phrase: the grievance officer has missed a due date.
                log.error("DATA_REQUEST_OVERDUE reference=%s kind=%s due=%s", request.reference, request.kind,
                          request.due_at.isoformat())
        log.info("data requests checked: %s overdue", len(late))
    else:
        log.warning("ignoring unknown queue message type %r", kind)
