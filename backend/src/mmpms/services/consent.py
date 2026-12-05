"""Consent per contact point, channel and purpose. Events are only ever added, never changed."""

import uuid
from typing import Any

from sqlalchemy import select, text, update
from sqlalchemy.orm import Session

from mmpms import audit, timeutil
from mmpms.audit import Actor
from mmpms.errors import BadRequest
from mmpms.models import Appointment, ConsentEvent, ScheduledJob

CHANNELS = ("whatsapp", "sms", "voice", "email")
PURPOSES = ("appointment_reminders", "service_updates", "marketing", "follow_up_care")
REMINDER_CHANNELS = ("whatsapp", "sms")


def current_state(session: Session, contact_point_id: uuid.UUID) -> dict[tuple[str, str], str]:
    rows = session.execute(
        text("SELECT channel, purpose, action FROM current_consents WHERE contact_point_id = :cp"),
        {"cp": contact_point_id},
    ).all()
    return {(r.channel, r.purpose): r.action for r in rows}


def has_consent(session: Session, contact_point_id: uuid.UUID, channel: str, purpose: str) -> bool:
    latest = session.scalar(
        select(ConsentEvent.action)
        .where(ConsentEvent.contact_point_id == contact_point_id, ConsentEvent.channel == channel,
               ConsentEvent.purpose == purpose)
        .order_by(ConsentEvent.id.desc())
        .limit(1)
    )
    return latest == "granted"


def record(
    session: Session,
    *,
    contact_point_id: uuid.UUID,
    channel: str,
    purpose: str,
    action: str,
    source: str,
    actor: Actor,
    patient_id: uuid.UUID | None = None,
    given_by: str = "self",
    staff_id: uuid.UUID | None = None,
    notice_language: str | None = None,
    evidence: dict[str, Any] | None = None,
) -> ConsentEvent | None:
    """Add a consent event if it changes the current state. Returns None when nothing changed."""
    if channel not in CHANNELS or purpose not in PURPOSES or action not in ("granted", "withdrawn"):
        raise BadRequest("unknown consent channel, purpose or action")
    granted_now = has_consent(session, contact_point_id, channel, purpose)
    if (action == "granted") == granted_now:
        return None

    event = ConsentEvent(
        contact_point_id=contact_point_id, patient_id=patient_id, channel=channel, purpose=purpose,
        action=action, source=source, given_by=given_by, recorded_by_staff_id=staff_id,
        notice_language=notice_language, evidence=evidence or {},
    )
    session.add(event)
    session.flush()
    audit.record(
        session, actor, f"consent.{action}", entity_type="contact_point", entity_id=contact_point_id,
        patient_id=patient_id, details={"channel": channel, "purpose": purpose, "source": source},
    )

    if action == "withdrawn" and purpose == "appointment_reminders":
        _cancel_reminders_if_unreachable(session, contact_point_id)
    return event


def _cancel_reminders_if_unreachable(session: Session, contact_point_id: uuid.UUID) -> None:
    """Stop pending reminders when no reminder channel is left for this contact point."""
    if any(has_consent(session, contact_point_id, ch, "appointment_reminders") for ch in REMINDER_CHANNELS):
        return
    appointment_ids = select(Appointment.id).where(
        Appointment.contact_point_id == contact_point_id,
        Appointment.status.in_(("booked", "confirmed")),
        Appointment.starts_at > timeutil.now(),
    )
    session.execute(
        update(ScheduledJob)
        .where(ScheduledJob.appointment_id.in_(appointment_ids), ScheduledJob.status == "pending",
               ScheduledJob.kind.in_(("send_reminder", "booking_confirmation")))
        .values(status="cancelled", result="consent withdrawn")
    )
