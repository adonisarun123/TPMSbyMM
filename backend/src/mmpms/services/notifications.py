"""Messages staff send by hand, and the "doctor is running late" notice.

A manual send passes the same checks as an automated one: the patient has agreed to this purpose
on this channel, the template is an active approved version the sender's role may send, and its
values are only the ones the template allows (no free text). Each send is audited as
notification.sent_manual.

A delay notice goes to everyone whose appointment in one doctor's session is still ahead, by
WhatsApp or else SMS, following their consent and the versions active in their language. Staff
tied to a department can only send it for that department's doctors. A session gets at most one
notice every few minutes (delay_notice_gap_minutes), and the audit log records the counts.

A follow-up message sent by hand is always about a visit marked attended in the last 30 days,
whatever its wording shows.
"""

import uuid
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from mmpms import audit, timeutil
from mmpms.audit import Actor
from mmpms.auth import StaffPrincipal
from mmpms.config import get_settings
from mmpms.errors import BadRequest, Conflict, Forbidden, NotFound
from mmpms.models import (
    Appointment,
    ContactPoint,
    Department,
    Doctor,
    DoctorSchedule,
    Message,
    MessageBatch,
    MessageTemplate,
    Patient,
    PatientContact,
)
from mmpms.phone import mask_phone
from mmpms.providers import ProviderError, get_sms, get_whatsapp
from mmpms.services import access, booking, consent
from mmpms.services.templates import (
    NOT_SENT_BY_HAND,
    SYSTEM_TEMPLATES,
    Rendered,
    appointment_values,
    find_template,
    format_time,
    needs_appointment,
    patient_values,
    render,
)

CHANNELS = ("whatsapp", "sms")
CHANNEL_NAMES = {"whatsapp": "WhatsApp", "sms": "SMS"}
PURPOSE_NAMES = {"appointment_reminders": "appointment messages", "follow_up_care": "follow-up messages",
                 "service_updates": "service messages"}
DUPLICATE_WINDOW = timedelta(minutes=10)  # the same message to the same phone: refused within this
RECENT_VISITS = timedelta(days=30)  # visits a follow-up message can still be about


def deliver(session: Session, template: MessageTemplate, rendered: Rendered, contact: ContactPoint, *,
            patient_id: uuid.UUID | None, appointment_id: uuid.UUID | None, staff_id: uuid.UUID | None = None,
            batch_id: uuid.UUID | None = None) -> Message:
    """Send one approved template now. A provider error leaves the message marked failed."""
    message = Message(direction="outbound", channel=template.channel, contact_point_id=contact.id,
                      patient_id=patient_id, appointment_id=appointment_id, template_id=template.id,
                      purpose=template.purpose, status="queued", variables=rendered.values,
                      sent_by_staff_id=staff_id, batch_id=batch_id)
    session.add(message)
    session.flush()
    assert template.provider_template_id is not None  # an active version always has one
    try:
        if template.channel == "whatsapp":
            result = get_whatsapp().send_template(contact.value, template.provider_template_id, template.language,
                                                  rendered.ordered, [b["payload"] for b in template.buttons])
        else:
            result = get_sms().send(contact.value, template.provider_template_id, rendered.text)
    except ProviderError as exc:
        message.status, message.error_code = "failed", exc.code
    else:
        message.status, message.provider_message_id = "sent", result.provider_message_id
    return message


# ------------------------------------------------------------------ manual sends
def _patient(session: Session, patient_id: uuid.UUID) -> Patient:
    patient = session.get(Patient, patient_id)
    if patient is None:
        raise NotFound("patient not found")
    if patient.merged_into_id:
        raise Conflict(f"this record was merged into {patient.merged_into_id}", code="merged")
    return patient


def _consented(session: Session, contact_id: uuid.UUID) -> dict[str, list[str]]:
    state = consent.current_state(session, contact_id)
    return {purpose: [ch for ch in CHANNELS if state.get((ch, purpose)) == "granted"]
            for purpose in ("appointment_reminders", "follow_up_care")}


def _needs_appointment(template: MessageTemplate) -> bool:
    """A follow-up is always about a visit, whatever its wording uses; others only when they show one."""
    return template.purpose == "follow_up_care" or needs_appointment(template.variables)


def _allowed_for(purpose: str, appointment: Appointment) -> str | None:
    """Why this appointment can't be the subject of a message for this purpose, if it can't."""
    if purpose == "follow_up_care":
        if appointment.status != "completed":
            return "follow-up messages are only for visits that took place"
        if appointment.starts_at <= timeutil.now() - RECENT_VISITS:
            return f"follow-up messages are only for visits in the last {RECENT_VISITS.days} days"
    elif appointment.status not in booking.ACTIVE or appointment.starts_at <= timeutil.now():
        return "this appointment is no longer upcoming"
    return None


def options(session: Session, principal: StaffPrincipal, patient_id: uuid.UUID) -> dict[str, Any]:
    """What this member of staff can send this patient: phones and consents, templates, appointments."""
    patient = _patient(session, patient_id)
    access.require_access(session, principal, patient.id)
    contacts = []
    for link, contact in session.execute(
            select(PatientContact, ContactPoint).join(ContactPoint, ContactPoint.id == PatientContact.contact_point_id)
            .where(PatientContact.patient_id == patient.id).order_by(PatientContact.is_primary.desc())):
        contacts.append({"contact_point_id": contact.id, "phone_masked": mask_phone(contact.value),
                         "relation": link.relation, "consented": _consented(session, contact.id)})

    by_key: dict[str, dict[str, Any]] = {}
    rows = session.scalars(select(MessageTemplate).where(
        MessageTemplate.status == "active", MessageTemplate.send_roles.any(principal.role.value),
        MessageTemplate.key.not_in(NOT_SENT_BY_HAND)).order_by(MessageTemplate.key)).all()
    for row in rows:
        if row.language not in (patient.preferred_language, "en"):
            continue
        template = find_template(session, row.key, row.channel, patient.preferred_language)
        if principal.role not in template.send_roles:
            continue
        entry = by_key.setdefault(row.key, {"key": row.key, "description": template.description,
                                            "purpose": template.purpose, "channels": [],
                                            "needs_appointment": False})
        if row.channel not in entry["channels"]:
            entry["channels"].append(row.channel)
            entry["channels"].sort(key=CHANNELS.index)  # always WhatsApp first, whatever order rows come in
        entry["needs_appointment"] = entry["needs_appointment"] or _needs_appointment(template)
        if template.language == patient.preferred_language and template.description:
            entry["description"] = template.description

    now = timeutil.now()
    appointments = session.scalars(select(Appointment).where(
        Appointment.patient_id == patient.id,
        ((Appointment.status.in_(booking.ACTIVE)) & (Appointment.starts_at > now))
        | ((Appointment.status == "completed") & (Appointment.starts_at > now - RECENT_VISITS)))
        .order_by(Appointment.starts_at)).all()
    return {"language": patient.preferred_language, "contacts": contacts,
            "templates": sorted(by_key.values(), key=lambda t: t["key"]), "appointments": appointments}


@dataclass
class Prepared:
    patient: Patient
    contact: ContactPoint
    grant_id: uuid.UUID | None
    sends: list[tuple[MessageTemplate, Rendered, Appointment | None]] = field(default_factory=list)


def prepare(session: Session, principal: StaffPrincipal, *, patient_id: uuid.UUID, contact_point_id: uuid.UUID,
            key: str, channels: list[str], appointment_id: uuid.UUID | None) -> Prepared:
    """Run every pre-send check and fill in the templates. Nothing is sent."""
    patient = _patient(session, patient_id)
    grant_id = access.require_access(session, principal, patient.id)
    if session.get(PatientContact, (patient.id, contact_point_id)) is None:
        raise BadRequest("that phone number is not linked to this patient")
    contact = session.get(ContactPoint, contact_point_id, with_for_update=True)
    assert contact is not None
    if not channels or len(set(channels)) != len(channels) or any(c not in CHANNELS for c in channels):
        raise BadRequest("choose WhatsApp, SMS or both")
    if key in NOT_SENT_BY_HAND:
        raise Forbidden("this message is only sent by the system")
    appointment = None
    if appointment_id is not None:
        appointment = session.get(Appointment, appointment_id)
        if appointment is None or appointment.patient_id != patient.id:
            raise BadRequest("that appointment is not this patient's")

    prepared = Prepared(patient, contact, grant_id)
    for channel in channels:
        try:
            template = find_template(session, key, channel, patient.preferred_language)
        except NotFound:
            raise BadRequest(f"there is no {CHANNEL_NAMES[channel]} version of this message") from None
        if principal.role not in template.send_roles:
            raise Forbidden("your role can't send this message")
        about = None
        if _needs_appointment(template):
            if appointment is None:
                raise BadRequest("choose the appointment this message is about")
            reason = _allowed_for(template.purpose, appointment)
            if reason:
                raise Conflict(reason, code="appointment_not_eligible")
            about = appointment
        if not consent.has_consent(session, contact.id, channel, template.purpose):
            raise Conflict(f"this phone hasn't agreed to {PURPOSE_NAMES.get(template.purpose, template.purpose)} "
                           f"by {CHANNEL_NAMES[channel]}", code="no_consent")
        values = patient_values(patient, template.language)
        if about is not None:
            values |= appointment_values(session, about, template.language)
        prepared.sends.append((template, render(template, values), about))
    return prepared


def send(session: Session, principal: StaffPrincipal, **request: Any) -> list[Message]:
    now = timeutil.now()
    if not timeutil.in_send_window(now):
        settings = get_settings()
        raise Conflict(f"messages can be sent between {settings.send_window_start:%H:%M} and "
                       f"{settings.send_window_end:%H:%M}", code="outside_sending_hours")
    prepared = prepare(session, principal, **request)  # locks the phone, so a double click can't send twice
    for template, _, about in prepared.sends:
        recent = session.scalar(select(Message.id).join(MessageTemplate, MessageTemplate.id == Message.template_id)
                                .where(Message.contact_point_id == prepared.contact.id,
                                       Message.channel == template.channel, MessageTemplate.key == template.key,
                                       Message.appointment_id.is_not_distinct_from(about.id if about else None),
                                       Message.created_at > now - DUPLICATE_WINDOW).limit(1))
        if recent is not None:
            raise Conflict(f"this message went to this phone by {CHANNEL_NAMES[template.channel]} in the last "
                           f"{int(DUPLICATE_WINDOW.total_seconds() // 60)} minutes", code="duplicate_send")
    sent = []
    for template, rendered, about in prepared.sends:
        message = deliver(session, template, rendered, prepared.contact, patient_id=prepared.patient.id,
                          appointment_id=about.id if about else None, staff_id=principal.id)
        audit.record(session, Actor.staff(principal.id), "notification.sent_manual", entity_type="message",
                     entity_id=message.id, patient_id=prepared.patient.id, grant_id=prepared.grant_id,
                     details={"template": template.key, "version": template.version, "channel": template.channel,
                              "status": message.status, "appointment_id": str(about.id) if about else None})
        sent.append(message)
    return sent


# ------------------------------------------------------------------ doctor running late
# Appointments outside today's schedule (it changed after they were booked) form one session with
# a fixed identity. Deriving it from the appointments would move it as each one passes, losing the
# panel's choice and the gap between notices. Assumes no schedule block starts at midnight.
OFF_SCHEDULE = (time(0, 0), time(23, 59))
DELAY_PURPOSE = SYSTEM_TEMPLATES["doctor_delay"][1]


@dataclass
class ClinicSession:
    start: time
    end: time
    waiting: list[Appointment] = field(default_factory=list)
    off_schedule: bool = False


def _in_scope(principal: StaffPrincipal, doctor: Doctor) -> bool:
    return principal.department_id is None or principal.department_id == doctor.department_id


def _today_bounds() -> tuple[datetime, datetime]:
    today = timeutil.to_local(timeutil.now()).date()
    since = timeutil.local_datetime(today, time.min)
    return since, since + timedelta(days=1)


def _sessions(blocks: list[DoctorSchedule], waiting: list[Appointment]) -> list[ClinicSession]:
    """Today's sessions for one doctor (their schedule blocks), with the appointments still ahead in each."""
    sessions = [ClinicSession(b.start_time, b.end_time) for b in sorted(blocks, key=lambda b: b.start_time)]
    others: list[Appointment] = []
    for appointment in waiting:
        at = timeutil.to_local(appointment.starts_at).time()
        home = next((s for s in sessions if s.start <= at < s.end), None)
        (home.waiting if home else others).append(appointment)
    if others:
        sessions.append(ClinicSession(*OFF_SCHEDULE, others, off_schedule=True))
    return [s for s in sessions if s.waiting]


def _waiting(session: Session, doctor_ids: list[uuid.UUID]) -> dict[uuid.UUID, list[Appointment]]:
    since, until = _today_bounds()
    rows = session.scalars(select(Appointment).where(
        Appointment.doctor_id.in_(doctor_ids), Appointment.status.in_(booking.ACTIVE),
        Appointment.starts_at > timeutil.now(), Appointment.starts_at >= since, Appointment.starts_at < until)
        .order_by(Appointment.starts_at)).all()
    grouped: dict[uuid.UUID, list[Appointment]] = {}
    for row in rows:
        grouped.setdefault(row.doctor_id, []).append(row)
    return grouped


def _delay_template(session: Session, appointment: Appointment) -> MessageTemplate | None:
    """The delay notice by the first channel this phone agreed to that has an active version, if any."""
    patient = session.get(Patient, appointment.patient_id)
    assert patient is not None
    for channel in CHANNELS:
        if not consent.has_consent(session, appointment.contact_point_id, channel, DELAY_PURPOSE):
            continue
        try:
            return find_template(session, "doctor_delay", channel, patient.preferred_language)
        except NotFound:
            continue
    return None


def _last_batch(session: Session, doctor_id: uuid.UUID, start: time) -> MessageBatch | None:
    return session.scalars(select(MessageBatch).where(
        MessageBatch.doctor_id == doctor_id, MessageBatch.session_day == timeutil.to_local(timeutil.now()).date(),
        MessageBatch.session_start == start).order_by(MessageBatch.created_at.desc()).limit(1)).first()


def delay_overview(session: Session, principal: StaffPrincipal) -> list[dict[str, Any]]:
    """Doctors this member of staff can send a delay notice for, with today's sessions still to come."""
    weekday = timeutil.to_local(timeutil.now()).weekday()
    doctors = [d for d in session.scalars(select(Doctor).where(Doctor.is_active.is_(True))
                                          .order_by(Doctor.full_name)) if _in_scope(principal, d)]
    waiting = _waiting(session, [d.id for d in doctors])
    blocks: dict[uuid.UUID, list[DoctorSchedule]] = {}
    for block in session.scalars(select(DoctorSchedule).where(DoctorSchedule.weekday == weekday)):
        blocks.setdefault(block.doctor_id, []).append(block)
    result = []
    for doctor in doctors:
        sessions = _sessions(blocks.get(doctor.id, []), waiting.get(doctor.id, []))
        if not sessions:
            continue
        department = session.get(Department, doctor.department_id)
        assert department is not None
        rows = []
        for s in sessions:
            last = _last_batch(session, doctor.id, s.start)
            rows.append({
                "start": s.start, "end": s.end, "off_schedule": s.off_schedule, "waiting": len(s.waiting),
                "reachable": sum(1 for a in s.waiting if _delay_template(session, a) is not None),
                "last_notice": None if last is None else {"at": last.created_at, "delay_minutes": last.delay_minutes,
                                                          "sent": last.sent},
            })
        result.append({"doctor_id": doctor.id, "doctor_name": doctor.full_name,
                       "department_name": department.name, "sessions": rows})
    return result


@dataclass
class DelayResult:
    batch: MessageBatch
    not_reached: list[str]  # appointment times (no patient details) for staff to phone instead
    failed: list[str]


def send_delay(session: Session, principal: StaffPrincipal, *, doctor_id: uuid.UUID, session_start: time,
               delay_minutes: int) -> DelayResult:
    # Locking the doctor makes two notices for the same session at once queue up behind each other.
    doctor = session.get(Doctor, doctor_id, with_for_update=True)
    if doctor is None:
        raise NotFound("doctor not found")
    if not _in_scope(principal, doctor):
        raise Forbidden("you can only send delay notices for your own department's doctors")
    if not 5 <= delay_minutes <= 240:
        raise BadRequest("the delay must be between 5 and 240 minutes")
    blocks = list(session.scalars(select(DoctorSchedule).where(
        DoctorSchedule.doctor_id == doctor.id,
        DoctorSchedule.weekday == timeutil.to_local(timeutil.now()).weekday())))
    match = next((s for s in _sessions(blocks, _waiting(session, [doctor.id]).get(doctor.id, []))
                  if s.start == session_start), None)
    if match is None:
        raise NotFound("no one is waiting in that session")

    now = timeutil.now()
    gap = timedelta(minutes=get_settings().delay_notice_gap_minutes)
    last = _last_batch(session, doctor.id, match.start)
    if last is not None and last.created_at > now - gap:
        wait = int((last.created_at + gap - now).total_seconds() // 60) + 1
        raise Conflict(f"this session was told about a delay at {format_time(last.created_at)}; you can send "
                       f"another in {wait} minutes", code="too_soon")

    batch = MessageBatch(kind="doctor_delay", doctor_id=doctor.id, session_day=timeutil.to_local(now).date(),
                         session_start=match.start, session_end=match.end, delay_minutes=delay_minutes,
                         sent_by_staff_id=principal.id, recipients=len(match.waiting), sent=0, not_reached=0,
                         failed=0)
    session.add(batch)
    session.flush()
    not_reached: list[str] = []
    failed: list[str] = []
    for appointment in match.waiting:
        at = format_time(appointment.starts_at)
        contact = session.get(ContactPoint, appointment.contact_point_id)
        assert contact is not None
        template = _delay_template(session, appointment)
        if template is None:
            batch.not_reached += 1
            not_reached.append(at)
            continue
        values = appointment_values(session, appointment, template.language) | {"delay_minutes": str(delay_minutes)}
        message = deliver(session, template, render(template, values), contact, patient_id=appointment.patient_id,
                          appointment_id=appointment.id, staff_id=principal.id, batch_id=batch.id)
        if message.status == "failed":
            batch.failed += 1
            failed.append(at)
        else:
            batch.sent += 1
    audit.record(session, Actor.staff(principal.id), "notification.bulk_sent", entity_type="doctor",
                 entity_id=doctor.id, details={
                     "batch_id": str(batch.id), "kind": "doctor_delay", "session_start": match.start.isoformat(),
                     "off_schedule": match.off_schedule,
                     "delay_minutes": delay_minutes, "recipients": batch.recipients, "sent": batch.sent,
                     "failed": batch.failed, "not_reached": batch.not_reached})
    return DelayResult(batch, not_reached, failed)
