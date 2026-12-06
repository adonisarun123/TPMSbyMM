"""Data-principal requests and grievances (DPDP Act), and correcting a patient's details.

Patients use /public/data-requests after proving their phone with an OTP. The grievance officer
works them at /api/data-requests. Desk staff can log one for a patient in front of them.
"""

import uuid
from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from mmpms import audit, timeutil
from mmpms.api.deps import DbSession, booking_session, staff_with
from mmpms.api.schemas import (
    DataRequestDecisionIn,
    DataRequestIn,
    PatientCorrectionIn,
    PhonePatientOut,
    PublicDataRequestOut,
    StaffDataRequestIn,
    StaffDataRequestOut,
)
from mmpms.audit import Actor
from mmpms.auth import BookingSession, StaffPrincipal
from mmpms.errors import BadRequest, NotFound
from mmpms.models import ContactPoint, DataRequest, Patient, PatientContact, StaffUser
from mmpms.phone import mask_phone
from mmpms.roles import CORRECT_PATIENTS, HANDLE_DATA_REQUESTS, LOG_DATA_REQUESTS
from mmpms.services import access, booking, data_requests

public_router = APIRouter(prefix="/public", tags=["public booking"])
staff_router = APIRouter(prefix="/api", tags=["staff"])


# ------------------------------------------------------------------ patients
def _public(db: Session, request: DataRequest) -> PublicDataRequestOut:
    patient = db.get(Patient, request.patient_id) if request.patient_id else None
    return PublicDataRequestOut(
        id=request.id, reference=request.reference, kind=request.kind, status=request.status,
        patient_name=patient.full_name if patient else None, received_at=request.received_at,
        due_at=request.due_at, resolution=request.resolution, resolved_at=request.resolved_at,
        data_available_until=data_requests.data_available_until(request),
    )


@public_router.get("/data-requests/patients", response_model=list[PhonePatientOut])
def phone_patients(session_: BookingSession = Depends(booking_session),
                   db: Session = DbSession) -> list[PhonePatientOut]:
    """The patients registered with this phone, to choose which one a request is about."""
    contact = booking.get_or_create_phone(db, session_.phone)
    rows = db.scalars(select(Patient).join(PatientContact, PatientContact.patient_id == Patient.id)
                      .where(PatientContact.contact_point_id == contact.id, Patient.merged_into_id.is_(None))
                      .order_by(Patient.full_name)).all()
    return [PhonePatientOut(id=p.id, full_name=p.full_name) for p in rows]


@public_router.get("/data-requests", response_model=list[PublicDataRequestOut])
def my_requests(session_: BookingSession = Depends(booking_session),
                db: Session = DbSession) -> list[PublicDataRequestOut]:
    contact = booking.get_or_create_phone(db, session_.phone)
    rows = db.scalars(select(DataRequest).where(DataRequest.contact_point_id == contact.id)
                      .order_by(DataRequest.received_at.desc()).limit(50)).all()
    return [_public(db, r) for r in rows]


@public_router.post("/data-requests", response_model=PublicDataRequestOut, status_code=201)
def raise_request(body: DataRequestIn, session_: BookingSession = Depends(booking_session),
                  db: Session = DbSession) -> PublicDataRequestOut:
    contact = booking.get_or_create_phone(db, session_.phone, verified=True)
    request = data_requests.raise_request(db, kind=body.kind, details=body.details, contact=contact,
                                          patient_id=body.patient_id, channel="web",
                                          actor=Actor.patient(body.patient_id))
    return _public(db, request)


@public_router.get("/data-requests/{request_id}/data")
def my_data(request_id: uuid.UUID, session_: BookingSession = Depends(booking_session),
            db: Session = DbSession) -> dict[str, Any]:
    contact = booking.get_or_create_phone(db, session_.phone)
    request = data_requests.released_access(db, contact, request_id)
    assert request.patient_id is not None  # access requests always name a patient
    summary = data_requests.access_summary(db, request.patient_id)
    audit.record(db, Actor.patient(request.patient_id), "data_request.data_viewed", entity_type="data_request",
                 entity_id=request.id, patient_id=request.patient_id)
    return summary


# ------------------------------------------------------------------ staff
def _staff(db: Session, request: DataRequest) -> StaffDataRequestOut:
    patient = db.get(Patient, request.patient_id) if request.patient_id else None
    contact = db.get(ContactPoint, request.contact_point_id)
    link = db.get(PatientContact, (request.patient_id, request.contact_point_id)) if request.patient_id else None
    raised = db.get(StaffUser, request.raised_by_staff_id) if request.raised_by_staff_id else None
    handled = db.get(StaffUser, request.handled_by_staff_id) if request.handled_by_staff_id else None
    assert contact is not None
    return StaffDataRequestOut(
        id=request.id, reference=request.reference, kind=request.kind, status=request.status,
        channel=request.channel, details=request.details, received_at=request.received_at, due_at=request.due_at,
        overdue=request.status in data_requests.OPEN and request.due_at < timeutil.now(),
        patient_id=request.patient_id, patient_mrn=patient.mrn if patient else None,
        relation=link.relation if link else None, phone_masked=mask_phone(contact.value),
        raised_by=raised.full_name if raised else None, handled_by=handled.full_name if handled else None,
        resolution=request.resolution, resolved_at=request.resolved_at,
    )


@staff_router.get("/data-requests", response_model=list[StaffDataRequestOut])
def list_requests(state: str = "open", _: StaffPrincipal = Depends(staff_with(HANDLE_DATA_REQUESTS)),
                  db: Session = DbSession) -> list[StaffDataRequestOut]:
    if state not in ("open", "closed"):
        raise BadRequest("state must be open or closed")
    query = select(DataRequest)
    if state == "open":
        query = query.where(DataRequest.status.in_(data_requests.OPEN)).order_by(DataRequest.due_at)
    else:
        query = query.where(DataRequest.status.not_in(data_requests.OPEN)) \
            .order_by(DataRequest.resolved_at.desc()).limit(200)
    return [_staff(db, r) for r in db.scalars(query)]


@staff_router.post("/data-requests/{request_id}/decision", response_model=StaffDataRequestOut)
def decide(request_id: uuid.UUID, body: DataRequestDecisionIn,
           principal: StaffPrincipal = Depends(staff_with(HANDLE_DATA_REQUESTS)),
           db: Session = DbSession) -> StaffDataRequestOut:
    return _staff(db, data_requests.decide(db, principal, request_id, body.status, body.resolution))


@staff_router.post("/patients/{patient_id}/data-requests", response_model=StaffDataRequestOut, status_code=201)
def log_request(patient_id: uuid.UUID, body: StaffDataRequestIn,
                principal: StaffPrincipal = Depends(staff_with(LOG_DATA_REQUESTS)),
                db: Session = DbSession) -> StaffDataRequestOut:
    patient = db.get(Patient, patient_id)
    if patient is None:
        raise NotFound("patient not found")
    # Like opening the record: a restricted patient needs break-glass first.
    grant_id = access.require_access(db, principal, patient.merged_into_id or patient.id)
    contact = db.get(ContactPoint, body.contact_point_id)
    if contact is None:
        raise NotFound("phone number not found")
    request = data_requests.raise_request(db, kind=body.kind, details=body.details, contact=contact,
                                          patient_id=patient_id, channel="desk",
                                          actor=Actor.staff(principal.id), staff_id=principal.id, grant_id=grant_id)
    return _staff(db, request)


@staff_router.patch("/patients/{patient_id}", status_code=204)
def correct_patient(patient_id: uuid.UUID, body: PatientCorrectionIn,
                    principal: StaffPrincipal = Depends(staff_with(CORRECT_PATIENTS)),
                    db: Session = DbSession) -> None:
    patient = db.get(Patient, patient_id, with_for_update=True)
    if patient is None or patient.merged_into_id:
        raise NotFound("patient not found")
    grant_id = access.require_access(db, principal, patient.id)
    proposed = body.model_dump(exclude={"reason"}, exclude_none=True)
    if "full_name" in proposed:
        # Normalised before comparing, so spacing alone is no change and a blank name is refused.
        proposed["full_name"] = " ".join(proposed["full_name"].split())
        if len(proposed["full_name"]) < 2:
            raise BadRequest("enter the patient's full name")
    changes = {k: v for k, v in proposed.items() if getattr(patient, k) != v}
    if not changes:
        raise BadRequest("nothing to change")
    if "date_of_birth" in changes and changes["date_of_birth"] > timeutil.to_local(timeutil.now()).date():
        raise BadRequest("date of birth can't be in the future")
    for field, value in changes.items():
        setattr(patient, field, value)
    # Which fields changed and why; the old values stay out of the permanent audit log.
    audit.record(db, Actor.staff(principal.id), "patient.corrected", entity_type="patient", entity_id=patient.id,
                 patient_id=patient.id, grant_id=grant_id,
                 details={"fields": sorted(changes), "reason": body.reason.strip()})
