"""Scheduled jobs: booking confirmations, reminders, the SMS fallback and post-visit follow-ups.

Jobs are rows in scheduled_jobs, created in the same transaction as the appointment. Every minute
the scheduler sends a "tick"; the worker then claims due jobs with FOR UPDATE SKIP LOCKED, so two
workers never run the same job.
"""

import logging
import uuid
from datetime import datetime, time, timedelta
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from mmpms import audit, timeutil
from mmpms.audit import SYSTEM
from mmpms.config import get_settings
from mmpms.db import session_scope
from mmpms.errors import NotFound
from mmpms.models import Appointment, Call, CallTask, ContactPoint, Message, MessageTemplate, Patient, ScheduledJob
from mmpms.providers import ProviderError, get_sms, get_whatsapp
from mmpms.services import consent
from mmpms.services.templates import appointment_values, find_template, render

log = logging.getLogger(__name__)

ACTIVE = ("booked", "confirmed")
PURPOSE = "appointment_reminders"
MAX_ATTEMPTS = 5


# ------------------------------------------------------------------ planning
def _add_job(session: Session, kind: str, run_at: datetime, *, dedupe_key: str,
             appointment_id: uuid.UUID | None = None, message_id: uuid.UUID | None = None,
             payload: dict[str, Any] | None = None) -> None:
    session.execute(
        pg_insert(ScheduledJob)
        .values(kind=kind, run_at=run_at, appointment_id=appointment_id, message_id=message_id,
                payload=payload or {}, dedupe_key=dedupe_key, status="pending")
        .on_conflict_do_nothing(index_elements=["dedupe_key"])
    )


def plan_for_appointment(session: Session, appointment: Appointment) -> None:
    now = timeutil.now()
    stamp = appointment.starts_at.isoformat()
    _add_job(session, "booking_confirmation", now, appointment_id=appointment.id,
             dedupe_key=f"confirm:{appointment.id}:{stamp}")
    for hours in get_settings().reminder_offsets_hours:
        run_at = timeutil.pull_into_send_window(appointment.starts_at - timedelta(hours=hours))
        if run_at <= now + timedelta(minutes=5):
            continue
        _add_job(session, "send_reminder", run_at, appointment_id=appointment.id,
                 payload={"offset_hours": hours}, dedupe_key=f"reminder:{appointment.id}:{hours}:{stamp}")


def plan_follow_up(session: Session, appointment: Appointment) -> None:
    """After a visit: one follow-up message some days later, at 11:00, if follow-ups are on."""
    days = get_settings().follow_up_after_days
    if not days:
        return
    # Counted from the visit, not from when it was marked: the desk may record it days later.
    due_day = timeutil.to_local(appointment.starts_at).date() + timedelta(days=days)
    if due_day < timeutil.to_local(timeutil.now()).date():
        return  # marked so late that the follow-up would no longer be timely
    run_at = timeutil.next_window_start(timeutil.local_datetime(due_day, time(11, 0)))
    _add_job(session, "post_visit_follow_up", run_at, appointment_id=appointment.id,
             dedupe_key=f"followup:{appointment.id}")


def cancel_pending(session: Session, appointment_id: uuid.UUID, reason: str,
                   kinds: tuple[str, ...] = ("booking_confirmation", "send_reminder", "fallback_check",
                                             "voice_reminder")) -> None:
    cancelled = session.execute(
        update(ScheduledJob)
        .where(ScheduledJob.appointment_id == appointment_id, ScheduledJob.status == "pending",
               ScheduledJob.kind.in_(kinds))
        .values(status="cancelled", result=reason)
        .returning(ScheduledJob.kind, ScheduledJob.message_id)
    ).all()
    # A message whose SMS check was cancelled will never get one; don't leave it showing as waiting.
    waiting = [message_id for kind, message_id in cancelled if kind == "fallback_check" and message_id]
    if waiting:
        session.execute(update(Message).where(Message.id.in_(waiting), Message.fallback_state == "pending")
                        .values(fallback_state="not_needed"))


def open_call_task(session: Session, appointment: Appointment, reason: str) -> None:
    session.execute(
        pg_insert(CallTask)
        .values(appointment_id=appointment.id, patient_id=appointment.patient_id, reason=reason, status="open")
        .on_conflict_do_nothing()
    )


# ------------------------------------------------------------------ sending
def _whatsapp(session: Session, appointment: Appointment, contact: ContactPoint, patient: Patient,
              key: str) -> str:
    now = timeutil.now()
    template = find_template(session, key, "whatsapp", patient.preferred_language)
    rendered = render(template, appointment_values(session, appointment, template.language))
    message = Message(direction="outbound", channel="whatsapp", contact_point_id=contact.id, patient_id=patient.id,
                      appointment_id=appointment.id, template_id=template.id, purpose=PURPOSE, status="queued",
                      variables=rendered.values, fallback_state="pending")
    session.add(message)
    session.flush()

    fallback_at = now + timedelta(minutes=get_settings().sms_fallback_minutes)
    try:
        result = get_whatsapp().send_template(contact.value, template.provider_template_id, template.language,
                                              rendered.ordered, [b["payload"] for b in template.buttons])
    except ProviderError as exc:
        message.status, message.error_code = "failed", exc.code
        fallback_at = now
        outcome = f"whatsapp failed ({exc.code}); sms fallback queued"
    else:
        message.status, message.provider_message_id = "sent", result.provider_message_id
        outcome = "whatsapp sent"
    _add_job(session, "fallback_check", fallback_at, appointment_id=appointment.id, message_id=message.id,
             dedupe_key=f"fallback:{message.id}")
    audit.record(session, SYSTEM, "message.sent", entity_type="message", entity_id=message.id,
                 patient_id=patient.id, details={"channel": "whatsapp", "template": key, "status": message.status})
    return outcome


def _sms(session: Session, appointment: Appointment, contact: ContactPoint, patient: Patient, key: str) -> str:
    template = find_template(session, key, "sms", patient.preferred_language)
    rendered = render(template, appointment_values(session, appointment, template.language))
    message = Message(direction="outbound", channel="sms", contact_point_id=contact.id, patient_id=patient.id,
                      appointment_id=appointment.id, template_id=template.id, purpose=PURPOSE, status="queued",
                      variables=rendered.values)
    session.add(message)
    session.flush()
    try:
        result = get_sms().send(contact.value, template.provider_template_id, rendered.text)
    except ProviderError as exc:
        message.status, message.error_code = "failed", exc.code
        open_call_task(session, appointment, "reminder_unreached")
        outcome = f"sms failed ({exc.code}); added to call list"
    else:
        message.status, message.provider_message_id = "sent", result.provider_message_id
        outcome = "sms sent"
    audit.record(session, SYSTEM, "message.sent", entity_type="message", entity_id=message.id,
                 patient_id=patient.id, details={"channel": "sms", "template": key, "status": message.status})
    return outcome


def _skip_reason(appointment: Appointment | None, kind: str) -> str | None:
    if appointment is None:
        return "appointment missing"
    if appointment.status not in ACTIVE:
        return f"appointment {appointment.status}"
    if appointment.starts_at <= timeutil.now():
        return "appointment has passed"
    if kind == "send_reminder" and appointment.status == "confirmed":
        return "already confirmed"
    return None


def _defer_to_window(job: ScheduledJob, appointment: Appointment) -> bool:
    """If outside sending hours, move the job to the next window. Returns False if that is too late."""
    next_start = timeutil.next_window_start(timeutil.now())
    if next_start < appointment.starts_at - timedelta(hours=1):
        job.run_at = next_start
        job.result = "waiting for sending hours"
        return True
    return False


def _run_appointment_message(session: Session, job: ScheduledJob) -> None:
    appointment = session.get(Appointment, job.appointment_id)
    reason = _skip_reason(appointment, job.kind)
    if reason:
        job.status, job.result = "skipped", reason
        return
    assert appointment is not None
    # Booking confirmations answer something the patient just did, so they go out at any hour.
    if job.kind == "send_reminder" and not timeutil.in_send_window(timeutil.now()):
        if not _defer_to_window(job, appointment):
            job.status, job.result = "skipped", "outside sending hours"
        return

    contact = session.get(ContactPoint, appointment.contact_point_id)
    patient = session.get(Patient, appointment.patient_id)
    assert contact is not None and patient is not None
    key = "booking_confirmation" if job.kind == "booking_confirmation" else "appointment_reminder"

    # WhatsApp first. Reminder calls only for patients who chose voice and don't use WhatsApp.
    if consent.has_consent(session, contact.id, "whatsapp", PURPOSE):
        job.status, job.result = "done", _whatsapp(session, appointment, contact, patient, key)
    elif job.kind == "send_reminder" and consent.has_consent(session, contact.id, "voice", PURPOSE):
        from mmpms.services.calls import start_voice_reminder  # imported here: calls depends on this module

        job.status, job.result = "done", start_voice_reminder(session, appointment, contact, patient, attempt=1)
    elif consent.has_consent(session, contact.id, "sms", PURPOSE):
        job.status, job.result = "done", _sms(session, appointment, contact, patient, key)
    else:
        job.status, job.result = "skipped", "no consent for whatsapp, voice or sms"


def send_sms_reminder(session: Session, appointment: Appointment) -> str:
    """Used when reminder calls go unanswered twice."""
    contact = session.get(ContactPoint, appointment.contact_point_id)
    patient = session.get(Patient, appointment.patient_id)
    assert contact is not None and patient is not None
    if consent.has_consent(session, contact.id, "sms", PURPOSE):
        return _sms(session, appointment, contact, patient, "appointment_reminder")
    open_call_task(session, appointment, "reminder_unreached")
    return "no sms consent; added to call list"


def _run_voice_retry(session: Session, job: ScheduledJob) -> None:
    appointment = session.get(Appointment, job.appointment_id)
    reason = _skip_reason(appointment, "send_reminder")
    if reason:
        job.status, job.result = "skipped", reason
        return
    assert appointment is not None
    if not timeutil.in_send_window(timeutil.now()):
        if not _defer_to_window(job, appointment):
            job.status, job.result = "done", send_sms_reminder(session, appointment)
        return
    contact = session.get(ContactPoint, appointment.contact_point_id)
    patient = session.get(Patient, appointment.patient_id)
    assert contact is not None and patient is not None
    if not consent.has_consent(session, contact.id, "voice", PURPOSE):
        job.status, job.result = "done", send_sms_reminder(session, appointment)
        return
    from mmpms.services.calls import start_voice_reminder

    attempt = int(job.payload.get("attempt", 2))
    job.status, job.result = "done", start_voice_reminder(session, appointment, contact, patient, attempt=attempt)


def _run_fallback(session: Session, job: ScheduledJob) -> None:
    message = session.get(Message, job.message_id, with_for_update=True)
    if message is None or message.fallback_state != "pending":
        job.status, job.result = "done", "fallback already handled"
        return
    if message.status in ("delivered", "read"):
        message.fallback_state = "not_needed"
        job.status, job.result = "done", "whatsapp delivered; no sms needed"
        return

    appointment = session.get(Appointment, message.appointment_id)
    reason = _skip_reason(appointment, "fallback_check")
    if reason:
        message.fallback_state = "not_needed"
        job.status, job.result = "skipped", reason
        return
    assert appointment is not None
    if not consent.has_consent(session, message.contact_point_id, "sms", PURPOSE):
        message.fallback_state = "not_needed"
        if message.status == "failed":
            open_call_task(session, appointment, "reminder_unreached")
        job.status, job.result = "skipped", "no sms consent"
        return
    if not timeutil.in_send_window(timeutil.now()):
        if not _defer_to_window(job, appointment):
            message.fallback_state = "not_needed"
            open_call_task(session, appointment, "reminder_unreached")
            job.status, job.result = "skipped", "outside sending hours; added to call list"
        return

    # Only one SMS can ever be sent for this message: the state moves pending -> sms_sent once.
    claimed = session.execute(
        update(Message).where(Message.id == message.id, Message.fallback_state == "pending")
        .values(fallback_state="sms_sent")
    ).rowcount
    if not claimed:
        job.status, job.result = "done", "fallback already handled"
        return
    template = session.get(MessageTemplate, message.template_id)
    contact = session.get(ContactPoint, message.contact_point_id)
    patient = session.get(Patient, appointment.patient_id)
    assert template is not None and contact is not None and patient is not None
    job.status, job.result = "done", _sms(session, appointment, contact, patient, template.key)


def _run_follow_up(session: Session, job: ScheduledJob) -> None:
    """Consent is checked now, not when the visit was marked: a withdrawal stops it."""
    from mmpms.services.notifications import deliver  # imported here: notifications depends on booking

    appointment = session.get(Appointment, job.appointment_id)
    if appointment is None or appointment.status != "completed":
        job.status, job.result = "skipped", "the visit is not marked attended"
        return
    if not timeutil.in_send_window(timeutil.now()):
        job.run_at, job.result = timeutil.next_window_start(timeutil.now()), "waiting for sending hours"
        return
    contact = session.get(ContactPoint, appointment.contact_point_id)
    patient = session.get(Patient, appointment.patient_id)
    assert contact is not None and patient is not None
    consented = False
    for channel in ("whatsapp", "sms"):
        if not consent.has_consent(session, contact.id, channel, "follow_up_care"):
            continue
        consented = True
        try:
            template = find_template(session, "post_visit_followup", channel, patient.preferred_language)
        except NotFound:
            continue
        rendered = render(template, appointment_values(session, appointment, template.language))
        message = deliver(session, template, rendered, contact, patient_id=patient.id, appointment_id=appointment.id)
        audit.record(session, SYSTEM, "message.sent", entity_type="message", entity_id=message.id,
                     patient_id=patient.id, details={"channel": channel, "template": template.key,
                                                     "status": message.status})
        job.status, job.result = "done", f"{channel} {message.status}"
        return
    job.status, job.result = "skipped", ("no active follow-up template for the channels agreed to" if consented
                                         else "no follow-up consent")


def handle_job(session: Session, job: ScheduledJob) -> None:
    if job.kind in ("booking_confirmation", "send_reminder"):
        _run_appointment_message(session, job)
    elif job.kind == "fallback_check":
        _run_fallback(session, job)
    elif job.kind == "voice_reminder":
        _run_voice_retry(session, job)
    elif job.kind == "post_visit_follow_up":
        _run_follow_up(session, job)
    elif job.kind == "fetch_recording":
        from mmpms.services.calls import fetch_recording  # imported here: calls depends on this module

        fetch_recording(session, job)
    else:
        job.status, job.result = "failed", f"unknown job kind {job.kind}"


def run_due_jobs(limit: int = 200) -> int:
    """Run jobs that are due, one transaction per job. Returns how many were processed."""
    processed = 0
    while processed < limit:
        with session_scope() as session:
            now = timeutil.now()
            job = session.scalars(
                select(ScheduledJob)
                .where(ScheduledJob.status == "pending", ScheduledJob.run_at <= now)
                .order_by(ScheduledJob.run_at, ScheduledJob.id)
                .limit(1)
                .with_for_update(skip_locked=True)
            ).first()
            if job is None:
                break
            try:
                with session.begin_nested():
                    handle_job(session, job)
            except Exception as exc:  # noqa: BLE001 - one bad job must not stop the others
                log.exception("job %s failed", job.id)
                job.attempts += 1
                job.last_error = str(exc)[:500]
                if job.attempts >= MAX_ATTEMPTS:
                    job.status = "failed"
                    if job.call_id:
                        session.execute(update(Call).where(Call.id == job.call_id).values(recording_status="failed"))
                else:
                    job.run_at = now + timedelta(minutes=2 ** job.attempts)
        processed += 1
    return processed
