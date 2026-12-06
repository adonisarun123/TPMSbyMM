"""Data-principal requests under the DPDP Act, and grievances.

Patients raise them on the booking website after proving their phone with an OTP; staff can log
one for a patient standing at the desk. The grievance officer (the AUDITOR role) takes each one
to a decision before its due date, writing a resolution the patient reads on the website. Every
change goes into the audit log.

Access requests: once the officer releases one, the phone that asked can view the data held
about that patient on the website for a limited time. The summary is built when it is opened,
so it is always current and no extra copy of the data is stored.

What the officer does for a correction or an erasure is in docs/runbooks/data-requests.md.
"""

import logging
import uuid
from datetime import timedelta
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from mmpms import audit, timeutil
from mmpms.audit import Actor
from mmpms.auth import StaffPrincipal
from mmpms.config import get_settings
from mmpms.errors import BadRequest, Conflict, Forbidden, NotFound, RateLimited
from mmpms.models import (
    Appointment,
    Call,
    ConsentEvent,
    ContactPoint,
    DataRequest,
    Department,
    Doctor,
    Message,
    MessageTemplate,
    Patient,
    PatientContact,
)
from mmpms.phone import mask_phone

log = logging.getLogger(__name__)

KINDS = ("access", "correction", "erasure", "grievance")
OPEN = ("open", "in_progress")
NEXT = {"open": ("in_progress", "done", "rejected"), "in_progress": ("done", "rejected")}


def _kept(session: Session, patient_id: uuid.UUID) -> Patient:
    patient = session.get(Patient, patient_id)
    if patient is not None and patient.merged_into_id:
        patient = session.get(Patient, patient.merged_into_id)
    if patient is None:
        raise NotFound("patient not found")
    return patient


def raise_request(session: Session, *, kind: str, details: str, contact: ContactPoint,
                  patient_id: uuid.UUID | None, channel: str, actor: Actor,
                  staff_id: uuid.UUID | None = None, grant_id: uuid.UUID | None = None) -> DataRequest:
    settings = get_settings()
    details = details.strip()
    if kind not in KINDS:
        raise BadRequest("choose what kind of request this is")
    if not 5 <= len(details) <= 2000:
        raise BadRequest("describe the request in a few words (up to 2000 characters)")
    if patient_id is not None:
        patient_id = _kept(session, patient_id).id
        if session.get(PatientContact, (patient_id, contact.id)) is None:
            raise Forbidden("that patient is not registered with this phone number")
    elif kind != "grievance":
        raise BadRequest("choose the patient this request is about")

    # One request at a time per phone, so two submissions at once can't both pass the limit.
    session.execute(select(ContactPoint.id).where(ContactPoint.id == contact.id).with_for_update())
    still_open = session.scalar(select(func.count()).select_from(DataRequest).where(
        DataRequest.contact_point_id == contact.id, DataRequest.status.in_(OPEN)))
    if still_open >= settings.data_request_open_limit:
        raise RateLimited("this phone number already has several open requests; we will reply to those first")

    now = timeutil.now()
    request = DataRequest(kind=kind, details=details, patient_id=patient_id, contact_point_id=contact.id,
                          channel=channel, received_at=now,
                          due_at=now + timedelta(days=settings.data_request_due_days),
                          raised_by_staff_id=staff_id)
    session.add(request)
    session.flush()
    audit.record(session, actor, "data_request.received", entity_type="data_request", entity_id=request.id,
                 patient_id=patient_id, grant_id=grant_id, details={"kind": kind, "channel": channel})
    return request


def decide(session: Session, principal: StaffPrincipal, request_id: uuid.UUID, status: str,
           resolution: str | None) -> DataRequest:
    request = session.get(DataRequest, request_id, with_for_update=True)
    if request is None:
        raise NotFound("request not found")
    if status not in NEXT.get(request.status, ()):
        raise Conflict(f"this request is {request.status.replace('_', ' ')} and can't be moved to "
                       f"{status.replace('_', ' ')}", code="request_closed")
    now = timeutil.now()
    if status in ("done", "rejected"):
        resolution = (resolution or "").strip()
        if not 5 <= len(resolution) <= 2000:
            raise BadRequest("write what was done, or why not; the patient will read it")
        request.resolution, request.resolved_at = resolution, now
    request.status, request.handled_by_staff_id = status, principal.id
    audit.record(session, Actor.staff(principal.id), "data_request.actioned", entity_type="data_request",
                 entity_id=request.id, patient_id=request.patient_id,
                 details={"kind": request.kind, "status": status, "late": now > request.due_at})
    return request


def data_available_until(request: DataRequest) -> Any:
    """When a released access request stops showing the data, or None if it shows nothing."""
    if request.kind != "access" or request.status != "done" or request.resolved_at is None:
        return None
    return request.resolved_at + timedelta(days=get_settings().data_access_download_days)


def released_access(session: Session, contact: ContactPoint, request_id: uuid.UUID) -> DataRequest:
    request = session.get(DataRequest, request_id)
    if request is None or request.contact_point_id != contact.id:
        raise NotFound("request not found")
    until = data_available_until(request)
    if until is None:
        raise Conflict("this data has not been released yet", code="not_released")
    if timeutil.now() > until:
        raise Conflict("this copy of your data has expired; you can ask again", code="expired")
    return request


def access_summary(session: Session, patient_id: uuid.UUID) -> dict[str, Any]:
    """Everything this system holds about one patient, in plain terms, for the patient to read."""
    patient = _kept(session, patient_id)
    phones = dict(session.execute(
        select(ContactPoint.id, ContactPoint.value).join(PatientContact, PatientContact.contact_point_id ==
                                                          ContactPoint.id)
        .where(PatientContact.patient_id == patient.id)).all())
    appointments = []
    for a, doctor, department in session.execute(
            select(Appointment, Doctor.full_name, Department.name)
            .join(Doctor, Doctor.id == Appointment.doctor_id)
            .join(Department, Department.id == Appointment.department_id)
            .where(Appointment.patient_id == patient.id).order_by(Appointment.starts_at)):
        appointments.append({"starts_at": a.starts_at.isoformat(), "doctor": doctor, "department": department,
                             "status": a.status, "booked_via": a.source})
    consents = [
        {"at": e.created_at.isoformat(), "phone": mask_phone(phones.get(e.contact_point_id, "")),
         "channel": e.channel, "purpose": e.purpose, "action": e.action, "source": e.source,
         "given_by": e.given_by}
        for e in session.scalars(select(ConsentEvent).where(or_(
            ConsentEvent.patient_id == patient.id, ConsentEvent.contact_point_id.in_(phones.keys())))
            .order_by(ConsentEvent.created_at))
    ]
    messages = [
        {"at": m.created_at.isoformat(), "direction": m.direction, "channel": m.channel, "purpose": m.purpose,
         "status": m.status, "about": key, "text": m.body_text}
        for m, key in session.execute(
            select(Message, MessageTemplate.key).outerjoin(MessageTemplate, MessageTemplate.id == Message.template_id)
            .where(Message.patient_id == patient.id).order_by(Message.created_at))
    ]
    calls = [
        {"at": c.started_at.isoformat(), "direction": c.direction, "purpose": c.purpose,
         "duration_seconds": c.duration_seconds, "recorded": c.recording_status == "stored"}
        for c in session.scalars(select(Call).where(Call.patient_id == patient.id).order_by(Call.started_at))
    ]
    return {
        "generated_at": timeutil.now().isoformat(),
        "hospital": get_settings().hospital_name,
        "patient": {"mrn": patient.mrn, "full_name": patient.full_name,
                    "date_of_birth": patient.date_of_birth.isoformat() if patient.date_of_birth else None,
                    "sex": patient.sex, "preferred_language": patient.preferred_language,
                    "registered_at": patient.created_at.isoformat()},
        "phones": [mask_phone(v) for v in phones.values()],
        "appointments": appointments,
        "consent_history": consents,
        "messages": messages,
        "calls": calls,
    }


def overdue(session: Session) -> list[DataRequest]:
    return list(session.scalars(select(DataRequest).where(
        DataRequest.status.in_(OPEN), DataRequest.due_at < timeutil.now()).order_by(DataRequest.due_at)))
