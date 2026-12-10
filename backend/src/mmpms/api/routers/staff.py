"""The PMS (Patient Management System) API used by hospital staff."""

import uuid
from datetime import date, datetime, timedelta
from typing import Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from mmpms import audit, timeutil
from mmpms.api.deps import DbSession, current_staff, staff_with
from mmpms.api.schemas import (
    AppointmentOut,
    AuditEntryOut,
    CallTaskOut,
    CancelIn,
    ContactConsentOut,
    ContactOut,
    DepartmentOut,
    DoctorOut,
    InboxItemOut,
    MeOut,
    PatientCreateIn,
    PatientDetailOut,
    PatientSummaryOut,
    ReplyIn,
    RescheduleIn,
    SlotOut,
    StaffBookingIn,
    StaffConsentIn,
    StaffOut,
    TimelineItemOut,
)
from mmpms.api.views import staff_appointment
from mmpms.audit import Actor
from mmpms.auth import StaffPrincipal
from mmpms.config import get_settings
from mmpms.errors import BadRequest, Conflict, NotFound
from mmpms.models import (
    AccessGrant,
    Appointment,
    AuditLog,
    CallTask,
    ConsentEvent,
    ContactPoint,
    DataRequest,
    Department,
    Doctor,
    Message,
    MessageTemplate,
    Patient,
    PatientContact,
    StaffUser,
)
from mmpms.phone import InvalidPhone, mask_phone, normalize_phone
from mmpms.providers import ProviderError, get_whatsapp
from mmpms.roles import (
    MANAGE_APPOINTMENTS,
    MANAGE_STAFF,
    MERGE_PATIENTS,
    READ_AUDIT,
    RECORD_CONSENT,
    RECORD_OUTCOME,
    VIEW_PATIENTS,
    WORK_CALL_LIST,
    WORK_INBOX,
)
from mmpms.services import access, booking, consent, patients
from mmpms.services.booking import PatientDetails
from mmpms.services.templates import find_template, format_time, render

router = APIRouter(prefix="/api", tags=["staff"])

REPLY_WINDOW = timedelta(hours=24)


@router.get("/me", response_model=MeOut)
def me(principal: StaffPrincipal = Depends(current_staff)) -> MeOut:
    return MeOut(id=principal.id, email=principal.email, full_name=principal.full_name, role=principal.role,
                 branch_id=principal.branch_id)


# ------------------------------------------------------------------ reference data
@router.get("/departments", response_model=list[DepartmentOut])
def departments(_: StaffPrincipal = Depends(current_staff), db: Session = DbSession) -> list[Department]:
    return list(db.scalars(select(Department).order_by(Department.name)))


@router.get("/doctors", response_model=list[DoctorOut])
def doctors(department_id: uuid.UUID | None = None, _: StaffPrincipal = Depends(current_staff),
            db: Session = DbSession) -> list[Doctor]:
    query = select(Doctor).where(Doctor.is_active.is_(True)).order_by(Doctor.full_name)
    if department_id:
        query = query.where(Doctor.department_id == department_id)
    return list(db.scalars(query))


@router.get("/slots", response_model=list[SlotOut])
def slots(doctor_id: uuid.UUID, day: date, _: StaffPrincipal = Depends(staff_with(MANAGE_APPOINTMENTS)),
          db: Session = DbSession) -> list[SlotOut]:
    return [SlotOut(starts_at=s, local_time=format_time(s)) for s in booking.available_slots(db, doctor_id, day)]


# ------------------------------------------------------------------ patients
def _phones(db: Session, patient_id: uuid.UUID) -> list[str]:
    values = db.scalars(select(ContactPoint.value).join(PatientContact, PatientContact.contact_point_id ==
                                                        ContactPoint.id)
                        .where(PatientContact.patient_id == patient_id)).all()
    return [mask_phone(v) for v in values]


@router.get("/patients", response_model=list[PatientSummaryOut])
def search_patients(q: str = Query(min_length=2, max_length=80),
                    principal: StaffPrincipal = Depends(staff_with(VIEW_PATIENTS)),
                    db: Session = DbSession) -> list[PatientSummaryOut]:
    conditions = [Patient.mrn == q.strip().upper(), Patient.full_name.ilike(f"%{q.strip()}%")]
    try:
        phone = normalize_phone(q)
    except InvalidPhone:
        phone = None
    if phone:
        conditions.append(Patient.id.in_(
            select(PatientContact.patient_id).join(ContactPoint, ContactPoint.id == PatientContact.contact_point_id)
            .where(ContactPoint.value == phone)))
    rows = db.scalars(select(Patient).where(or_(*conditions), Patient.merged_into_id.is_(None))
                      .order_by(Patient.full_name).limit(25)).all()
    audit.record(db, Actor.staff(principal.id), "patient.searched", details={"results": len(rows)})
    return [PatientSummaryOut(id=p.id, mrn=p.mrn, full_name=p.full_name, date_of_birth=p.date_of_birth,
                              phones_masked=_phones(db, p.id),
                              restricted=access.is_restricted(db, principal, p.id)
                              and access.active_grant(db, principal.id, p.id) is None) for p in rows]


@router.post("/patients", response_model=PatientSummaryOut, status_code=201)
def create_patient(body: PatientCreateIn, principal: StaffPrincipal = Depends(staff_with(MANAGE_APPOINTMENTS)),
                   db: Session = DbSession) -> PatientSummaryOut:
    try:
        phone = normalize_phone(body.phone)
    except InvalidPhone as exc:
        raise BadRequest("enter a valid mobile number") from exc
    contact = booking.get_or_create_phone(db, phone)
    patient = booking.find_or_create_patient(
        db, contact, PatientDetails(body.full_name, body.date_of_birth, body.sex, body.preferred_language,
                                    body.relation), Actor.staff(principal.id))
    return PatientSummaryOut(id=patient.id, mrn=patient.mrn, full_name=patient.full_name,
                             date_of_birth=patient.date_of_birth, phones_masked=_phones(db, patient.id))


def _get_patient(db: Session, patient_id: uuid.UUID) -> Patient:
    patient = db.get(Patient, patient_id)
    if patient is None:
        raise NotFound("patient not found")
    if patient.merged_into_id:
        # The screen follows this to the record that was kept.
        raise Conflict(f"this record was merged into {patient.merged_into_id}", code="merged")
    return patient


@router.get("/patients/{patient_id}", response_model=PatientDetailOut)
def patient_detail(patient_id: uuid.UUID, principal: StaffPrincipal = Depends(staff_with(VIEW_PATIENTS)),
                   db: Session = DbSession) -> PatientDetailOut:
    patient = _get_patient(db, patient_id)
    grant_id = access.require_access(db, principal, patient.id)
    links = db.execute(select(PatientContact, ContactPoint).join(ContactPoint, ContactPoint.id ==
                                                                 PatientContact.contact_point_id)
                       .where(PatientContact.patient_id == patient.id)).all()
    contacts = []
    for link, contact in links:
        state = consent.current_state(db, contact.id)
        contacts.append(ContactOut(
            contact_point_id=contact.id, phone_masked=mask_phone(contact.value), relation=link.relation,
            is_primary=link.is_primary, verified=contact.verified_at is not None,
            consents=[ContactConsentOut(channel=c, purpose=p, action=a) for (c, p), a in sorted(state.items())],
        ))
    audit.record(db, Actor.staff(principal.id), "patient.viewed", entity_type="patient", entity_id=patient.id,
                 patient_id=patient.id, grant_id=grant_id)
    grant = db.get(AccessGrant, grant_id) if grant_id else None
    seconds_left = max(int((grant.expires_at - timeutil.now()).total_seconds()), 0) if grant else None
    return PatientDetailOut(id=patient.id, mrn=patient.mrn, full_name=patient.full_name,
                            date_of_birth=patient.date_of_birth, sex=patient.sex,
                            preferred_language=patient.preferred_language, contacts=contacts,
                            access_seconds_left=seconds_left)


@router.get("/patients/{patient_id}/timeline", response_model=list[TimelineItemOut])
def timeline(patient_id: uuid.UUID, principal: StaffPrincipal = Depends(staff_with(VIEW_PATIENTS)),
             db: Session = DbSession) -> list[TimelineItemOut]:
    patient = _get_patient(db, patient_id)
    grant_id = access.require_access(db, principal, patient.id)
    items: list[TimelineItemOut] = []
    for a in db.scalars(select(Appointment).where(Appointment.patient_id == patient.id)):
        doctor = db.get(Doctor, a.doctor_id)
        items.append(TimelineItemOut(at=a.created_at, kind="appointment",
                                     summary=f"Appointment with {doctor.full_name if doctor else 'doctor'} "
                                             f"({a.status})",
                                     details={"appointment_id": str(a.id), "starts_at": a.starts_at.isoformat(),
                                              "source": a.source}))
    for m in db.scalars(select(Message).where(Message.patient_id == patient.id)):
        verb = "Received" if m.direction == "inbound" else "Sent"
        template = db.get(MessageTemplate, m.template_id) if m.template_id else None
        what = f": {template.description or template.key.replace('_', ' ')}" if template else ""
        sender = db.get(StaffUser, m.sent_by_staff_id) if m.sent_by_staff_id else None
        by = f" by {sender.full_name}" if sender else ""
        items.append(TimelineItemOut(at=m.created_at, kind="message",
                                     summary=f"{verb} {m.channel.upper() if m.channel == 'sms' else 'WhatsApp'}"
                                             f"{what}{by} ({m.status})",
                                     details={"text": m.body_text, "button": m.button_payload,
                                              "fallback": m.fallback_state}))
    # Consent belongs to the phone, not the person: a STOP sent from a shared family phone changes
    # what this patient receives even when it was recorded against nobody or a relative.
    phones = select(PatientContact.contact_point_id).where(PatientContact.patient_id == patient.id)
    for e, value in db.execute(select(ConsentEvent, ContactPoint.value)
                               .join(ContactPoint, ContactPoint.id == ConsentEvent.contact_point_id)
                               .where(or_(ConsentEvent.patient_id == patient.id,
                                          ConsentEvent.contact_point_id.in_(phones)))):
        items.append(TimelineItemOut(at=e.created_at, kind="consent",
                                     summary=f"Consent {e.action}: {e.channel}, {e.purpose.replace('_', ' ')}",
                                     details={"source": e.source, "phone": mask_phone(value)}))
    for t in db.scalars(select(CallTask).where(CallTask.patient_id == patient.id)):
        items.append(TimelineItemOut(at=t.created_at, kind="call_task",
                                     summary=f"Call list: {t.reason.replace('_', ' ')} ({t.status})"))
    for r in db.scalars(select(DataRequest).where(DataRequest.patient_id == patient.id)):
        items.append(TimelineItemOut(at=r.received_at, kind="data_request",
                                     summary=f"Data request {r.reference}: {r.kind} ({r.status.replace('_', ' ')})",
                                     details={"channel": r.channel, "due_at": r.due_at.isoformat()}))
    audit.record(db, Actor.staff(principal.id), "patient.timeline_viewed", entity_type="patient",
                 entity_id=patient.id, patient_id=patient.id, grant_id=grant_id)
    return sorted(items, key=lambda i: i.at, reverse=True)


@router.post("/patients/{patient_id}/consents", response_model=list[ContactConsentOut])
def record_consent(patient_id: uuid.UUID, body: StaffConsentIn,
                   principal: StaffPrincipal = Depends(staff_with(RECORD_CONSENT)),
                   db: Session = DbSession) -> list[ContactConsentOut]:
    patient = _get_patient(db, patient_id)
    access.require_access(db, principal, patient.id)
    linked = db.get(PatientContact, (patient.id, body.contact_point_id))
    if linked is None:
        raise BadRequest("that phone number is not linked to this patient")
    consent.record(db, contact_point_id=body.contact_point_id, channel=body.channel, purpose=body.purpose,
                   action=body.action, source=body.source, actor=Actor.staff(principal.id), patient_id=patient.id,
                   given_by=body.given_by, staff_id=principal.id)
    state = consent.current_state(db, body.contact_point_id)
    return [ContactConsentOut(channel=c, purpose=p, action=a) for (c, p), a in sorted(state.items())]


# ------------------------------------------------------------------ appointments
@router.get("/appointments", response_model=list[AppointmentOut])
def list_appointments(day: date, doctor_id: uuid.UUID | None = None, status: str | None = None,
                      principal: StaffPrincipal = Depends(staff_with(VIEW_PATIENTS)),
                      db: Session = DbSession) -> list[AppointmentOut]:
    start = timeutil.local_datetime(day, datetime.min.time())
    query = select(Appointment).where(Appointment.starts_at >= start,
                                      Appointment.starts_at < start + timedelta(days=1))
    if doctor_id:
        query = query.where(Appointment.doctor_id == doctor_id)
    if status:
        query = query.where(Appointment.status == status)
    rows = [staff_appointment(db, a, principal) for a in db.scalars(query.order_by(Appointment.starts_at))]
    if doctor_id:
        # Asking for one doctor's list would name the department of every row, masked or not.
        rows = [row for row in rows if not row.restricted]
    return rows


@router.post("/appointments", response_model=AppointmentOut, status_code=201)
def create_appointment(body: StaffBookingIn, principal: StaffPrincipal = Depends(staff_with(MANAGE_APPOINTMENTS)),
                       db: Session = DbSession) -> AppointmentOut:
    patient = _get_patient(db, body.patient_id)
    contact = db.get(ContactPoint, body.contact_point_id)
    if contact is None or db.get(PatientContact, (patient.id, contact.id)) is None:
        raise BadRequest("that phone number is not linked to this patient")
    source = "desk" if principal.role == "FRONT_DESK" else "agent"
    appointment = booking.book(db, doctor_id=body.doctor_id, starts_at=body.starts_at, patient=patient,
                               contact=contact, source=source, actor=Actor.staff(principal.id),
                               staff_id=principal.id)
    return staff_appointment(db, appointment, principal)


@router.post("/appointments/{appointment_id}/confirm", response_model=AppointmentOut)
def confirm(appointment_id: uuid.UUID, principal: StaffPrincipal = Depends(staff_with(MANAGE_APPOINTMENTS)),
            db: Session = DbSession) -> AppointmentOut:
    appointment = booking.get_appointment(db, appointment_id, lock=True)
    booking.confirm(db, appointment, Actor.staff(principal.id), source="staff")
    return staff_appointment(db, appointment, principal)


@router.post("/appointments/{appointment_id}/cancel", response_model=AppointmentOut)
def cancel(appointment_id: uuid.UUID, body: CancelIn,
           principal: StaffPrincipal = Depends(staff_with(MANAGE_APPOINTMENTS)),
           db: Session = DbSession) -> AppointmentOut:
    appointment = booking.get_appointment(db, appointment_id, lock=True)
    booking.cancel(db, appointment, Actor.staff(principal.id), body.reason)
    return staff_appointment(db, appointment, principal)


@router.post("/appointments/{appointment_id}/reschedule", response_model=AppointmentOut)
def reschedule(appointment_id: uuid.UUID, body: RescheduleIn,
               principal: StaffPrincipal = Depends(staff_with(MANAGE_APPOINTMENTS)),
               db: Session = DbSession) -> AppointmentOut:
    appointment = booking.get_appointment(db, appointment_id, lock=True)
    booking.reschedule(db, appointment, body.starts_at, Actor.staff(principal.id))
    return staff_appointment(db, appointment, principal)


# ------------------------------------------------------------------ call list
@router.get("/call-tasks", response_model=list[CallTaskOut])
def call_tasks(status: str = "open", principal: StaffPrincipal = Depends(staff_with(WORK_CALL_LIST)),
               db: Session = DbSession) -> list[CallTaskOut]:
    out = []
    for task in db.scalars(select(CallTask).where(CallTask.status == status).order_by(CallTask.created_at)):
        patient = db.get(Patient, task.patient_id)
        appointment = db.get(Appointment, task.appointment_id) if task.appointment_id else None
        assert patient is not None
        out.append(CallTaskOut(id=task.id, reason=task.reason, status=task.status, created_at=task.created_at,
                               patient_id=patient.id, patient_name=patient.full_name, mrn=patient.mrn,
                               appointment=staff_appointment(db, appointment, principal) if appointment else None))
    return out


@router.post("/call-tasks/{task_id}/close", status_code=204)
def close_call_task(task_id: uuid.UUID, principal: StaffPrincipal = Depends(staff_with(WORK_CALL_LIST)),
                    db: Session = DbSession) -> None:
    task = db.get(CallTask, task_id, with_for_update=True)
    if task is None:
        raise NotFound("call task not found")
    if task.status == "open":
        task.status, task.closed_at, task.closed_by_staff_id = "done", timeutil.now(), principal.id
        audit.record(db, Actor.staff(principal.id), "call_task.closed", entity_type="call_task", entity_id=task.id,
                     patient_id=task.patient_id)


# ------------------------------------------------------------------ WhatsApp inbox
@router.get("/inbox", response_model=list[InboxItemOut])
def inbox(_: StaffPrincipal = Depends(staff_with(WORK_INBOX)), db: Session = DbSession) -> list[InboxItemOut]:
    now = timeutil.now()
    items = []
    for m in db.scalars(select(Message).where(Message.needs_attention.is_(True)).order_by(Message.created_at)):
        contact = db.get(ContactPoint, m.contact_point_id)
        patient = db.get(Patient, m.patient_id) if m.patient_id else None
        assert contact is not None
        items.append(InboxItemOut(
            message_id=m.id, received_at=m.created_at, text=m.body_text, button_payload=m.button_payload,
            phone_masked=mask_phone(contact.value), patient_id=m.patient_id,
            patient_name=patient.full_name if patient else None, appointment_id=m.appointment_id,
            reply_window_open=_last_inbound(db, contact.id) > now - REPLY_WINDOW,
        ))
    return items


def _last_inbound(db: Session, contact_point_id: uuid.UUID) -> datetime:
    latest = db.scalar(select(Message.created_at).where(Message.contact_point_id == contact_point_id,
                                                        Message.direction == "inbound")
                       .order_by(Message.created_at.desc()).limit(1))
    return latest or datetime.min.replace(tzinfo=timeutil.now().tzinfo)


@router.post("/inbox/{message_id}/reply", status_code=204)
def reply(message_id: uuid.UUID, body: ReplyIn, principal: StaffPrincipal = Depends(staff_with(WORK_INBOX)),
          db: Session = DbSession) -> None:
    inbound = db.get(Message, message_id)
    if inbound is None or inbound.direction != "inbound":
        raise NotFound("message not found")
    if _last_inbound(db, inbound.contact_point_id) <= timeutil.now() - REPLY_WINDOW:
        raise Conflict("the 24-hour reply window has closed; send an approved template instead",
                       code="reply_window_closed")
    contact = db.get(ContactPoint, inbound.contact_point_id)
    assert contact is not None
    outbound = Message(direction="outbound", channel="whatsapp", contact_point_id=contact.id,
                       patient_id=inbound.patient_id, appointment_id=inbound.appointment_id,
                       purpose="service_updates", status="queued", body_text=body.text)
    db.add(outbound)
    try:
        result = get_whatsapp().send_text(contact.value, body.text)
    except ProviderError as exc:
        raise Conflict(f"WhatsApp did not accept the message ({exc.code})", code="send_failed") from exc
    outbound.status, outbound.provider_message_id = "sent", result.provider_message_id
    inbound.needs_attention, inbound.handled_at, inbound.handled_by_staff_id = False, timeutil.now(), principal.id
    audit.record(db, Actor.staff(principal.id), "message.replied", entity_type="message", entity_id=inbound.id,
                 patient_id=inbound.patient_id)


@router.post("/inbox/{message_id}/follow-up", status_code=204)
def follow_up(message_id: uuid.UUID, principal: StaffPrincipal = Depends(staff_with(WORK_INBOX)),
              db: Session = DbSession) -> None:
    """After the 24-hour window, only an approved template may be sent; this one invites a reply."""
    inbound = db.get(Message, message_id)
    if inbound is None or inbound.direction != "inbound":
        raise NotFound("message not found")
    if _last_inbound(db, inbound.contact_point_id) > timeutil.now() - REPLY_WINDOW:
        raise Conflict("the reply window is still open; reply normally", code="reply_window_open")
    latest = consent.current_state(db, inbound.contact_point_id).get(("whatsapp", "service_updates"))
    if latest == "withdrawn" or consent.current_state(db, inbound.contact_point_id).get(
            ("whatsapp", "appointment_reminders")) == "withdrawn":
        raise Conflict("this patient asked not to get WhatsApp messages", code="consent_withdrawn")
    contact = db.get(ContactPoint, inbound.contact_point_id)
    patient = db.get(Patient, inbound.patient_id) if inbound.patient_id else None
    assert contact is not None
    language = patient.preferred_language if patient else "en"
    template = find_template(db, "conversation_followup", "whatsapp", language)
    first_name = patient.full_name.split()[0] if patient else ("जी" if template.language == "hi" else "there")
    rendered = render(template, {"patient_first_name": first_name, "hospital_name": get_settings().hospital_name})
    outbound = Message(direction="outbound", channel="whatsapp", contact_point_id=contact.id,
                       patient_id=inbound.patient_id, template_id=template.id, purpose="service_updates",
                       status="queued", variables=rendered.values)
    db.add(outbound)
    try:
        result = get_whatsapp().send_template(contact.value, template.provider_template_id, template.language,
                                              rendered.ordered, [])
    except ProviderError as exc:
        raise Conflict(f"WhatsApp did not accept the message ({exc.code})", code="send_failed") from exc
    outbound.status, outbound.provider_message_id = "sent", result.provider_message_id
    inbound.needs_attention, inbound.handled_at, inbound.handled_by_staff_id = False, timeutil.now(), principal.id
    audit.record(db, Actor.staff(principal.id), "message.follow_up_sent", entity_type="message", entity_id=inbound.id,
                 patient_id=inbound.patient_id)


@router.post("/inbox/{message_id}/done", status_code=204)
def mark_done(message_id: uuid.UUID, principal: StaffPrincipal = Depends(staff_with(WORK_INBOX)),
              db: Session = DbSession) -> None:
    message = db.get(Message, message_id)
    if message is None:
        raise NotFound("message not found")
    message.needs_attention, message.handled_at, message.handled_by_staff_id = False, timeutil.now(), principal.id
    audit.record(db, Actor.staff(principal.id), "message.handled", entity_type="message", entity_id=message.id,
                 patient_id=message.patient_id)


# ------------------------------------------------------------------ audit and staff
@router.get("/audit", response_model=list[AuditEntryOut])
def audit_log(patient_id: uuid.UUID | None = None, actor_id: str | None = None, action: str | None = None,
              limit: int = Query(default=100, le=500), principal: StaffPrincipal = Depends(staff_with(READ_AUDIT)),
              db: Session = DbSession) -> list[AuditEntryOut]:
    query = select(AuditLog).order_by(AuditLog.id.desc()).limit(limit)
    if patient_id:
        query = query.where(AuditLog.patient_id == patient_id)
    if actor_id:
        query = query.where(AuditLog.actor_id == actor_id)
    if action:
        query = query.where(AuditLog.action == action)
    rows = list(db.scalars(query))
    audit.record(db, Actor.staff(principal.id), "audit.searched",
                 details={"patient_id": str(patient_id) if patient_id else None, "results": len(rows)})
    staff_ids = set()
    for row in rows:
        if row.actor_type == "staff" and row.actor_id:
            try:
                staff_ids.add(uuid.UUID(row.actor_id))
            except ValueError:
                pass
    names = {str(i): name for i, name in db.execute(
        select(StaffUser.id, StaffUser.full_name).where(StaffUser.id.in_(staff_ids))).tuples()} if staff_ids else {}
    return [AuditEntryOut.model_validate(row).model_copy(
        update={"actor_name": names.get(row.actor_id) if row.actor_type == "staff" and row.actor_id else None})
        for row in rows]


@router.get("/staff", response_model=list[StaffOut])
def staff_list(_: StaffPrincipal = Depends(staff_with(MANAGE_STAFF)), db: Session = DbSession) -> list[StaffUser]:
    return list(db.scalars(select(StaffUser).order_by(StaffUser.full_name)))


# ------------------------------------------------------------------ front desk (phase 3)
class OutcomeIn(BaseModel):
    outcome: Literal["attended", "no_show"]


class MergeIn(BaseModel):
    into_patient_id: uuid.UUID


@router.post("/appointments/{appointment_id}/outcome", response_model=AppointmentOut)
def record_outcome(appointment_id: uuid.UUID, body: OutcomeIn,
                   principal: StaffPrincipal = Depends(staff_with(RECORD_OUTCOME)),
                   db: Session = DbSession) -> AppointmentOut:
    appointment = booking.get_appointment(db, appointment_id, lock=True)
    booking.record_outcome(db, appointment, Actor.staff(principal.id), principal.id, body.outcome)
    return staff_appointment(db, appointment, principal)


@router.post("/patients/{patient_id}/merge", response_model=PatientSummaryOut)
def merge_patient(patient_id: uuid.UUID, body: MergeIn, principal: StaffPrincipal = Depends(staff_with(MERGE_PATIENTS)),
                  db: Session = DbSession) -> PatientSummaryOut:
    kept = patients.merge(db, Actor.staff(principal.id), patient_id, body.into_patient_id)
    return PatientSummaryOut(id=kept.id, mrn=kept.mrn, full_name=kept.full_name, date_of_birth=kept.date_of_birth,
                             phones_masked=_phones(db, kept.id))
