"""Provider webhooks: delivery statuses and patients' WhatsApp replies.

The api only verifies, stores each event once (webhook_events) and queues it. The worker applies it here.
"""

import dataclasses
import logging
import uuid
from datetime import timedelta
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from mmpms import audit, timeutil
from mmpms.audit import Actor
from mmpms.db import session_scope
from mmpms.errors import DomainError
from mmpms.models import Appointment, ContactPoint, Message, Patient, PatientContact, ScheduledJob, WebhookEvent
from mmpms.providers import InboundEvent, ProviderError, StatusEvent, get_whatsapp
from mmpms.services import booking, calls, consent, reminders

log = logging.getLogger(__name__)
MAX_EVENT_ATTEMPTS = 5  # after this the sweep leaves a failing event alone and an alarm fires
# A report can arrive before the transaction that saved its message commits. Until it's this old,
# a report for a message we can't find is left for the sweep to try again, not dropped.
WAIT_FOR_MESSAGE = timedelta(minutes=5)

STATUS_RANK = {"queued": 0, "sent": 1, "delivered": 2, "read": 3}
FAILURES = ("failed", "undelivered")
STOP_WORDS = {"STOP", "UNSUBSCRIBE", "STOP ALL", "रोकें", "बंद", "बंद करें"}

REPLIES = {
    "stopped": {
        "en": "You will no longer get WhatsApp messages from us. Reply START or call the hospital to turn them "
              "back on.",
        "hi": "अब आपको हमारी ओर से WhatsApp संदेश नहीं मिलेंगे। इन्हें फिर से शुरू करने के लिए START लिखें या "
              "अस्पताल को कॉल करें।",
    },
    "started": {
        "en": "WhatsApp reminders are turned back on.",
        "hi": "WhatsApp रिमाइंडर फिर से शुरू कर दिए गए हैं।",
    },
    "confirmed": {
        "en": "Thank you, your appointment is confirmed.",
        "hi": "धन्यवाद, आपकी अपॉइंटमेंट की पुष्टि हो गई है।",
    },
    "changed": {
        "en": "This booking has changed since we wrote to you. Please call the hospital if you need help.",
        "hi": "हमारे संदेश के बाद इस बुकिंग में बदलाव हुआ है। मदद के लिए कृपया अस्पताल को कॉल करें।",
    },
    "reschedule": {
        "en": "Thanks, our team will call you to find a new time.",
        "hi": "धन्यवाद, नया समय तय करने के लिए हमारी टीम आपको कॉल करेगी।",
    },
}


# ------------------------------------------------------------------ storing (api side)
def store_events(session: Session, provider: str, events: list[StatusEvent | InboundEvent]) -> list[int]:
    """Save each event once. Returns IDs of newly stored events; repeats are ignored."""
    ids: list[int] = []
    for event in events:
        payload = {"kind": "status" if isinstance(event, StatusEvent) else "inbound", **dataclasses.asdict(event)}
        new_id = session.scalar(
            pg_insert(WebhookEvent)
            .values(provider=provider, event_key=event.event_key, payload=payload)
            .on_conflict_do_nothing(index_elements=["provider", "event_key"])
            .returning(WebhookEvent.id)
        )
        if new_id is not None:
            ids.append(new_id)
    return ids


# ------------------------------------------------------------------ applying (worker side)
def process_event(event_id: int) -> None:
    try:
        with session_scope() as session:
            row = session.get(WebhookEvent, event_id, with_for_update=True)
            if row is None or row.processed_at is not None:
                return
            data: dict[str, Any] = dict(row.payload)
            kind = data.pop("kind")
            channel = "sms" if row.provider.endswith("sms") else "whatsapp"
            if kind == "status":
                outcome = apply_status(session, channel, StatusEvent(**data))
                if outcome == "unknown message" and row.received_at > timeutil.now() - WAIT_FOR_MESSAGE:
                    return  # unprocessed and without an error: the sweep tries again in a minute or two
            elif kind == "call":
                calls.process_event(session, data["event"])
            else:
                handle_inbound(session, InboundEvent(**data))
            row.processed_at = timeutil.now()
    except Exception as exc:
        # Keep the error on the event for inspection; re-raise so the queue retries it.
        log.exception("webhook event %s failed", event_id)
        with session_scope() as session:
            attempts = session.scalar(
                update(WebhookEvent).where(WebhookEvent.id == event_id)
                .values(error=str(exc)[:500], attempts=WebhookEvent.attempts + 1)
                .returning(WebhookEvent.attempts))
        if attempts == MAX_EVENT_ATTEMPTS:
            # CloudWatch alarms on this phrase: someone needs to look at the event and fix or skip it.
            log.error("WEBHOOK_EVENT_GAVE_UP event=%s attempts=%s", event_id, attempts)
        raise


def apply_status(session: Session, channel: str, event: StatusEvent) -> str:
    message = session.scalars(
        select(Message).where(Message.channel == channel, Message.provider_message_id == event.provider_message_id)
        .with_for_update()
    ).first()
    if message is None:
        return "unknown message"

    new, current = event.status, message.status
    # Statuses only move forward, so a late "sent" can never overwrite "delivered".
    if current in FAILURES:
        return "already failed"
    if new in FAILURES:
        if STATUS_RANK.get(current, 0) > STATUS_RANK["sent"]:
            return "stale failure"
    elif new not in STATUS_RANK or STATUS_RANK[new] <= STATUS_RANK.get(current, -1):
        return "stale"

    message.status = new
    message.error_code = event.error_code if new in FAILURES else message.error_code

    if channel == "whatsapp" and new in ("delivered", "read"):
        session.execute(update(Message).where(Message.id == message.id, Message.fallback_state == "pending")
                        .values(fallback_state="not_needed"))
    elif channel == "whatsapp" and new in FAILURES:
        # Run the fallback check now instead of waiting for its timer.
        session.execute(update(ScheduledJob).where(ScheduledJob.message_id == message.id,
                                                   ScheduledJob.kind == "fallback_check",
                                                   ScheduledJob.status == "pending")
                        .values(run_at=timeutil.now()))
    elif channel == "sms" and new in FAILURES and message.appointment_id:
        appointment = session.get(Appointment, message.appointment_id)
        if appointment and appointment.status in booking.ACTIVE and appointment.starts_at > timeutil.now():
            reminders.open_call_task(session, appointment, "reminder_unreached")
    return f"status {new}"


def _reply(session: Session, contact: ContactPoint, patient_id: uuid.UUID | None,
           appointment_id: uuid.UUID | None, key: str, language: str) -> None:
    """A free-form reply. Allowed because the patient has just written to us (24-hour window)."""
    text = REPLIES[key].get(language) or REPLIES[key]["en"]
    message = Message(direction="outbound", channel="whatsapp", contact_point_id=contact.id, patient_id=patient_id,
                      appointment_id=appointment_id, purpose="service_updates", status="queued", body_text=text)
    session.add(message)
    try:
        result = get_whatsapp().send_text(contact.value, text)
    except ProviderError as exc:
        message.status, message.error_code = "failed", exc.code
    else:
        message.status, message.provider_message_id = "sent", result.provider_message_id


def handle_inbound(session: Session, event: InboundEvent) -> str:
    contact = booking.get_or_create_phone(session, event.from_phone)
    context = None
    if event.context_message_id:
        context = session.scalars(select(Message).where(
            Message.channel == "whatsapp", Message.provider_message_id == event.context_message_id)).first()

    patient_id = context.patient_id if context else None
    if patient_id is None:
        # Link to a patient only when exactly one is on this number; never guess on a shared phone.
        linked = session.scalars(select(PatientContact.patient_id)
                                 .where(PatientContact.contact_point_id == contact.id)).all()
        patient_id = linked[0] if len(linked) == 1 else None
    appointment_id = context.appointment_id if context else None
    patient = session.get(Patient, patient_id) if patient_id else None
    language = patient.preferred_language if patient else "en"

    inbound = Message(direction="inbound", channel="whatsapp", contact_point_id=contact.id, patient_id=patient_id,
                      appointment_id=appointment_id, status="received",
                      provider_message_id=event.provider_message_id, context_message_id=event.context_message_id,
                      body_text=event.text, button_payload=event.button_payload)
    session.add(inbound)
    actor = Actor.patient(patient_id)
    word = " ".join((event.text or "").split()).upper()
    payload = (event.button_payload or "").lower()

    if word in STOP_WORDS or payload == "stop":
        for purpose in consent.PURPOSES:
            consent.record(session, contact_point_id=contact.id, channel="whatsapp", purpose=purpose,
                           action="withdrawn", source="whatsapp", actor=actor, patient_id=patient_id,
                           evidence={"message_id": event.provider_message_id})
        _reply(session, contact, patient_id, appointment_id, "stopped", language)
        return "consent withdrawn"

    if word == "START":
        consent.record(session, contact_point_id=contact.id, channel="whatsapp", purpose="appointment_reminders",
                       action="granted", source="whatsapp", actor=actor, patient_id=patient_id,
                       evidence={"message_id": event.provider_message_id})
        _reply(session, contact, patient_id, appointment_id, "started", language)
        return "consent granted"

    appointment = session.get(Appointment, appointment_id, with_for_update=True) if appointment_id else None
    if payload == "confirm" and appointment is not None:
        try:
            booking.confirm(session, appointment, actor, source="whatsapp")
        except DomainError:
            _reply(session, contact, patient_id, appointment_id, "changed", language)
            return "appointment changed"
        _reply(session, contact, patient_id, appointment_id, "confirmed", language)
        return "appointment confirmed"

    if payload == "reschedule" and appointment is not None:
        reminders.open_call_task(session, appointment, "reschedule_request")
        inbound.needs_attention = True
        _reply(session, contact, patient_id, appointment_id, "reschedule", language)
        return "reschedule requested"

    inbound.needs_attention = True
    audit.record(session, actor, "message.received", entity_type="contact_point", entity_id=contact.id,
                 patient_id=patient_id, details={"channel": "whatsapp"})
    return "sent to agent inbox"
